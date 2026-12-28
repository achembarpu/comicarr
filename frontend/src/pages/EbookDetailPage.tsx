import { useParams, useNavigate } from "react-router-dom";
import {
  Download,
  Upload,
  Search,
  RefreshCw,
  MoreHorizontal,
  ExternalLink,
  Pause,
  Play,
  Settings,
  FileText,
} from "lucide-react";
import { useState } from "react";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import PageShell from "@/components/layout/PageShell";
import BookManagement from "@/components/ebooks/BookManagement";
import { EbookStatus } from "@/components/ebooks/EbookDisplay";
import type { Book } from "@/types/ebooks";
import { Checkbox } from "@/components/ui/checkbox";
import { Button, buttonVariants } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";

import MediaDetailHeader from "@/components/layout/MediaDetailHeader";
import { Tab, TabRow } from "@/components/layout/PageHeader";
import {
  RouteError,
  RouteLoading,
  RouteNotFound,
} from "@/components/layout/RouteState";
import { Skeleton } from "@/components/ui/skeleton";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu";
import { formatDate, formatBytes } from "@/lib/intl";
import { isNotFoundError, apiRequest } from "@/lib/api";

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

  if (book.error && isNotFoundError(book.error))
    return (
      <RouteNotFound
        title={t`Ebook not found`}
        description={t`This book is no longer in the library.`}
        links={[{ label: t`Ebooks`, to: "/ebooks" }]}
      />
    );
  if (book.error && !book.data)
    return (
      <RouteError
        title={t`Ebook`}
        message={t`Unable to load ebook`}
        error={book.error}
        isRetrying={book.isFetching}
        onRetry={() => void book.refetch()}
      />
    );
  if (!book.data)
    return (
      <RouteLoading title={t`Ebook`}>
        <Skeleton className="h-36" />
      </RouteLoading>
    );
  return (
    <PageShell>
      <LibraryBook
        key={bookId}
        book={book.data}
        refresh={() => void book.refetch()}
        refreshing={book.isFetching}
        error={book.error}
      />
    </PageShell>
  );
}
function LibraryBook({
  book,
  refresh,
  refreshing,
  error,
}: {
  book: Book;
  refresh: () => void;
  refreshing: boolean;
  error: Error | null;
}) {
  const url = API + "/" + book.id;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const [tab, setTab] = useState<"edition" | "settings">("edition");
  const [releaseSearch, setReleaseSearch] = useState(false);
  const [clear, setClear] = useState(false);
  const releases = useQuery({
    queryKey: ["ebook-releases", book.id],
    queryFn: () => apiRequest<Release[]>("GET", url + "/releases"),
    enabled: releaseSearch && !book.available && !book.download,
    refetchOnWindowFocus: false,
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

  const edition = book.edition;
  const remote = book.id.startsWith("OL");
  const acquired =
    book.available && book.imported_at
      ? formatDate(new Date(book.imported_at), { dateStyle: "medium" })
      : null;
  return (
    <>
      <div className="relative shrink-0 overflow-hidden">
        <MediaDetailHeader
          title={book.title}
          kind="ebook"
          backTo="/ebooks"
          coverSrc={book.has_cover ? url + "/cover" : null}
          description={book.description}
          source={remote ? book.id : t`Local ebook`}
          metadata={
            <>
              <EbookStatus book={book} />
              <span>
                {[
                  book.authors.join(", "),
                  edition?.publisher,
                  edition?.published,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
              <span className="font-mono text-xs text-foreground">
                <Trans>EPUB</Trans>
              </span>
            </>
          }
          links={
            remote && (
              <div className="mt-2">
                <a
                  href={"https://openlibrary.org/works/" + book.id}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-foreground-2 hover:underline"
                >
                  <Trans>View on Open Library</Trans>
                  <ExternalLink className="size-3" />
                </a>
              </div>
            )
          }
          actions={
            <>
              {book.available ? (
                <a
                  className={buttonVariants({ size: "toolbar" })}
                  href={url + "/file"}
                >
                  <Download />
                  <Trans>Download EPUB</Trans>
                </a>
              ) : book.download ? (
                <Button
                  size="toolbar"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ method: "POST", path: "/check" })
                  }
                >
                  <RefreshCw />
                  <Trans>Check download</Trans>
                </Button>
              ) : (
                <Button
                  size="toolbar"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ method: "POST", path: "/grab", body: {} })
                  }
                >
                  <Search />
                  <Trans>Find and download</Trans>
                </Button>
              )}
              <Button
                size="toolbar"
                className="bg-surface-2"
                variant="outline"
                disabled={refreshing}
                onClick={refresh}
              >
                <RefreshCw className={refreshing ? "animate-spin" : ""} />
                <Trans>Refresh</Trans>
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={t`More ebook actions`}
                    >
                      <MoreHorizontal />
                    </Button>
                  }
                />
                <DropdownMenuContent align="end" className="min-w-52">
                  <DropdownMenuItem
                    disabled={change.isPending}
                    onClick={() =>
                      change.mutate({
                        method: "PATCH",
                        body: { monitored: !book.monitored },
                      })
                    }
                  >
                    {book.monitored ? <Pause /> : <Play />}
                    {book.monitored
                      ? t`Pause monitoring`
                      : t`Resume monitoring`}
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => setTab("settings")}>
                    <Settings />
                    <Trans>Manage ebook</Trans>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          }
          progress={
            <div
              className="mt-5 h-1 overflow-hidden rounded-full bg-surface-3"
              aria-hidden="true"
            >
              <div
                className={
                  book.available
                    ? "h-full bg-status-downloaded"
                    : book.download
                      ? "h-full bg-in-flight"
                      : book.wanted
                        ? "h-full bg-status-wanted"
                        : ""
                }
              />
            </div>
          }
        />
        <div className="relative mt-4">
          <TabRow ariaLabel={t`Ebook sections`}>
            <Tab
              label={t`Edition`}
              active={tab === "edition"}
              onClick={() => setTab("edition")}
            />
            <Tab
              label={t`Settings`}
              active={tab === "settings"}
              onClick={() => setTab("settings")}
            />
          </TabRow>
        </div>
      </div>
      <div className="space-y-4 px-4 py-4 md:px-8">
        {error && (
          <ErrorDisplay
            error={error}
            onRetry={refresh}
            isRetrying={refreshing}
          />
        )}
        {change.error && <ErrorDisplay error={change.error} />}
        {change.isPending && (
          <p className="text-sm" role="status">
            <Trans>Updating book…</Trans>
          </p>
        )}
        {book.message && (
          <p role="status" className="text-sm text-foreground-2 break-words">
            {book.message}
          </p>
        )}
        {tab === "settings" ? (
          <div className="max-w-3xl space-y-4">
            <h2 className="font-semibold">
              <Trans>Metadata and cover</Trans>
            </h2>
            <BookManagement
              onRemoved={() => navigate("/ebooks", { replace: true })}
              book={book}
              disabled={Boolean(book.download) || change.isPending}
            />
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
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

              <div className="flex flex-wrap items-center gap-2">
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
                        change.mutate({
                          method: "POST",
                          path: "/import",
                          body,
                        });
                        event.target.value = "";
                      }}
                    />
                  </label>
                )}

                {!book.available && !book.download && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={change.isPending || releases.isFetching}
                    onClick={() =>
                      releaseSearch
                        ? void releases.refetch()
                        : setReleaseSearch(true)
                    }
                  >
                    <Search />
                    <Trans>Search releases</Trans>
                  </Button>
                )}
                {book.download && (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={change.isPending}
                    onClick={() => setClear(!clear)}
                    aria-expanded={clear}
                  >
                    <Trans>Clear tracking</Trans>
                  </Button>
                )}
              </div>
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

            <div className="flex items-start gap-3 border-y border-border-subtle py-4 text-[13px]">
              <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1 break-words">
                <p className="font-medium">{edition?.title || book.title}</p>
                <p className="text-foreground-2">
                  {[
                    edition?.publisher,
                    edition?.published,
                    book.language,
                    edition?.isbn ? "ISBN " + edition.isbn : null,
                  ]
                    .filter(Boolean)
                    .join(" · ") || t`Any matching edition`}
                </p>
                {book.download && (
                  <p className="mt-1 break-all text-foreground-2">
                    {book.download.title}
                  </p>
                )}
                {acquired && (
                  <p className="mt-1 text-foreground-2">{t`Imported ${acquired}`}</p>
                )}
              </div>
              <EbookStatus book={book} />
            </div>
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
                        {release.protocol === "torrent"
                          ? t`Torrent`
                          : t`Usenet`}
                        {release.size > 0 && " · " + formatBytes(release.size)}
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
          </>
        )}
      </div>
    </>
  );
}
