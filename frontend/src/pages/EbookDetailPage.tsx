import { Link, useParams, useNavigate } from "react-router-dom";
import { ArrowLeft, Download, Upload } from "lucide-react";
import { useState } from "react";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import PageShell from "@/components/layout/PageShell";
import BookManagement from "@/components/ebooks/BookManagement";
import { EbookCover, EbookStatus } from "@/components/ebooks/EbookDisplay";
import type { Book } from "@/types/ebooks";
import { Checkbox } from "@/components/ui/checkbox";
import { Button, buttonVariants } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";

import { apiRequest } from "@/lib/api";

const API = "/api/ebooks";
const BOOKS = ["ebooks"];

interface Release {
  id: string;
  title: string;
  protocol: string;
  indexer: string;
  seeders: number;
  eligible: boolean;
  size: number;
}

export default function EbookDetailPage() {
  const { bookId } = useParams();
  const book = useQuery({
    queryKey: [...BOOKS, "detail", bookId],
    queryFn: ({ signal }) =>
      apiRequest<Book>("GET", API + "/" + bookId, undefined, signal),
    refetchInterval: ({ state }) =>
      state.data?.download && !state.data.download.needs_review ? 15000 : false,
  });
  return (
    <PageShell>
      <div className="px-4 md:px-8 py-6 space-y-6">
        <Link
          to="/ebooks"
          className="inline-flex items-center gap-2 text-sm text-foreground-2 hover:text-foreground"
        >
          <ArrowLeft className="size-4" />
          <Trans>Ebooks</Trans>
        </Link>
        {book.error && (
          <ErrorDisplay
            error={book.error}
            onRetry={() => void book.refetch()}
            isRetrying={book.isFetching}
          />
        )}
        {book.isLoading && (
          <p role="status">
            <Trans>Loading ebook…</Trans>
          </p>
        )}
        {book.data && <LibraryBook key={bookId} book={book.data} />}
      </div>
    </PageShell>
  );
}
function LibraryBook({ book }: { book: Book }) {
  const url = API + "/" + book.id;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const [releaseSearch, setReleaseSearch] = useState(false);
  const [clear, setClear] = useState(false);
  const releases = useQuery({
    queryKey: ["ebook-releases", book.id],
    queryFn: () => apiRequest<Release[]>("GET", url + "/releases"),
    enabled: releaseSearch,
  });
  const change = useMutation({
    mutationFn: (command: {
      method: "PATCH" | "POST" | "DELETE";
      path?: string;
      body?: object;
    }) =>
      apiRequest<Book>(
        command.method,
        url + (command.path ?? ""),
        command.body,
      ),
    onSettled: () => cache.invalidateQueries({ queryKey: BOOKS }),
  });

  return (
    <div className="flex flex-col sm:flex-row gap-6">
      <div className="w-32 md:w-52 shrink-0">
        <EbookCover book={book} />
      </div>
      <div className="min-w-0 flex-1 max-w-3xl space-y-5">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight break-words">
            {book.title}
          </h1>
          <p className="text-foreground-2">{book.authors.join(", ")}</p>
          <EbookStatus book={book} />
          {book.description && (
            <p className="text-sm break-words whitespace-pre-line">
              {book.description}
            </p>
          )}
        </div>
        {book.available && (
          <a
            className={buttonVariants({ variant: "outline", size: "sm" })}
            href={url + "/file"}
          >
            <Download />
            <Trans>EPUB</Trans>
          </a>
        )}
        {book.message && (
          <p role="status" className="text-sm text-muted-foreground">
            {book.message}
          </p>
        )}
        <div className="space-y-4 border-t pt-4">
          {book.edition && (
            <p className="text-sm">
              {[
                book.edition.title,
                book.edition.publisher,
                book.edition.published,
                book.edition.isbn,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <label className="flex items-center gap-2 text-sm">
              <Checkbox
                checked={book.monitored}
                disabled={change.isPending}
                onCheckedChange={(checked) =>
                  change.mutate({
                    method: "PATCH",
                    body: { monitored: checked },
                  })
                }
              />
              <Trans>Monitor</Trans>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox
                checked={book.wanted}
                disabled={book.available || change.isPending}
                onCheckedChange={(checked) =>
                  change.mutate({
                    method: "PATCH",
                    body: { wanted: checked },
                  })
                }
              />
              <Trans>Wanted</Trans>
            </label>
          </div>
          {book.download && (
            <p className="break-all text-sm">{book.download.title}</p>
          )}
          <div className="flex flex-wrap gap-2">
            {book.download ? (
              <>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ method: "POST", path: "/check" })
                  }
                >
                  <Trans>Check download</Trans>
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={change.isPending}
                  onClick={() => setClear(!clear)}
                  aria-expanded={clear}
                >
                  <Trans>Clear tracking</Trans>
                </Button>
              </>
            ) : (
              !book.available && (
                <>
                  <Button
                    size="sm"
                    disabled={change.isPending}
                    onClick={() =>
                      change.mutate({ method: "POST", path: "/grab", body: {} })
                    }
                  >
                    <Trans>Find and download</Trans>
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={releases.isFetching}
                    onClick={() =>
                      releaseSearch
                        ? void releases.refetch()
                        : setReleaseSearch(true)
                    }
                  >
                    <Trans>Search releases</Trans>
                  </Button>
                </>
              )
            )}
            {!book.available && (
              <label
                className={buttonVariants({
                  variant: "outline",
                  size: "sm",
                  className:
                    "cursor-pointer focus-within:ring-2 focus-within:ring-ring",
                })}
              >
                <Upload />
                <Trans>Import an EPUB</Trans>
                <input
                  className="sr-only"
                  type="file"
                  accept=".epub,application/epub+zip"
                  disabled={change.isPending}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    if (!file) return;
                    const body = new FormData();
                    body.set("file", file);
                    change.mutate({ method: "POST", path: "/import", body });
                    event.target.value = "";
                  }}
                />
              </label>
            )}
          </div>
          {clear && book.download && (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Trans>
                Clear tracking after checking or removing the job in the
                download client.
              </Trans>
              <Button
                variant="outline"
                size="sm"
                disabled={change.isPending}
                onClick={() => {
                  setClear(false);
                  change.mutate({ method: "DELETE", path: "/download" });
                }}
              >
                <Trans>Confirm clear</Trans>
              </Button>
            </div>
          )}
          <BookManagement
            onRemoved={() => navigate("/ebooks", { replace: true })}
            book={book}
            disabled={Boolean(book.download) || change.isPending}
          />
          {change.isPending && (
            <p role="status">
              <Trans>Updating book…</Trans>
            </p>
          )}
          {change.error && <ErrorDisplay error={change.error} />}
          {releases.error && <ErrorDisplay error={releases.error} />}
          {releaseSearch && !book.available && !book.download && (
            <ul className="divide-y">
              {releases.isFetching && (
                <li role="status">
                  <Trans>Searching indexers…</Trans>
                </li>
              )}
              {releases.data?.length === 0 && (
                <li>
                  <Trans>No matching EPUB releases.</Trans>
                </li>
              )}
              {releases.data?.map((release) => (
                <li
                  key={release.id}
                  className="flex items-center justify-between gap-3 py-2"
                >
                  <div className="min-w-0 break-words text-sm">
                    <p>{release.title}</p>
                    {!release.eligible && (
                      <p className="text-muted-foreground">
                        <Trans>
                          Review edition or format before downloading.
                        </Trans>
                      </p>
                    )}
                    <p className="text-muted-foreground">
                      {release.indexer} ·{" "}
                      {release.protocol === "torrent" ? t`Torrent` : t`Usenet`}
                      {release.protocol === "torrent"
                        ? ` · ${release.seeders}`
                        : ""}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={change.isPending}
                    onClick={() =>
                      change.mutate({
                        method: "POST",
                        path: "/grab",
                        body: { release_id: release.id },
                      })
                    }
                  >
                    <Trans>Download</Trans>
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
