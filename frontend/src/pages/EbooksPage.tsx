import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { BookOpen, Download, Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import BookManagement, {
  LocalEbookRequest,
  type EditableEbook,
} from "@/components/ebooks/BookManagement";
import ImportEpubs from "@/components/ebooks/ImportEpubs";
import PageHeader from "@/components/layout/PageHeader";
import LibraryTabs from "@/components/series/LibraryTabs";
import { Button, buttonVariants } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import { Input } from "@/components/ui/input";
import { useDebounce } from "@/hooks/use-debounce";
import { apiRequest } from "@/lib/api";

const API = "/api/ebooks";
const BOOKS = ["ebooks"];

interface Edition {
  id: string;
  title: string;
  isbn: string | null;
  publisher: string | null;
  published: string | null;
}

interface Work {
  id: string;
  title: string;
  authors: string[];
  edition: Edition | null;
  cover?: string;
  year?: number;
  in_library?: boolean;
}

interface Book extends EditableEbook {
  monitored: boolean;
  wanted: boolean;
  available: boolean;
  message: string | null;
  download: { title: string; protocol: string; needs_review: boolean } | null;
}

interface Release {
  id: string;
  title: string;
  protocol: string;
  indexer: string;
  seeders: number;
  eligible: boolean;
  size: number;
}

interface Settings {
  root: string;
  download_root: string;
  categories: string;
  descriptor_hosts?: string;
  torrent_first: boolean;
  usenet: boolean;
  automatic: boolean;
}

export default function EbooksPage() {
  const [view, setView] = useState<
    "books" | "discover" | "settings" | "import"
  >("books");
  const [filter, setFilter] = useState<"all" | "wanted" | "available">("all");
  const [query, setQuery] = useState("");
  const filterQuery = useDebounce(query.trim(), 250);
  const books = useInfiniteQuery({
    queryKey: [...BOOKS, filter, filterQuery],
    initialPageParam: 0,
    enabled: view === "books",
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams({
        offset: String(pageParam),
        q: filterQuery,
      });
      if (filter !== "all") params.set(filter, "true");
      return apiRequest<{ items: Book[]; next_offset: number | null }>(
        "GET",
        API + "?" + params,
        undefined,
        signal,
      );
    },
    getNextPageParam: (last) => last.next_offset,
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) =>
        page.items.some((book) => book.download && !book.download.needs_review),
      )
        ? 15000
        : false,
  });
  const displayed = books.data?.pages.flatMap((page) => page.items);

  return (
    <div className="page-transition flex h-full min-h-0 flex-col">
      <PageHeader title={t`Library`} />
      <LibraryTabs />
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 md:px-8">
        <div className="mx-auto max-w-5xl space-y-5">
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label={t`Ebook views`}
          >
            <Button
              variant={view === "books" ? "default" : "outline"}
              aria-pressed={view === "books"}
              onClick={() => setView("books")}
            >
              <BookOpen />
              <Trans>My ebooks</Trans>
            </Button>
            <Button
              variant={view === "discover" ? "default" : "outline"}
              aria-pressed={view === "discover"}
              onClick={() => setView("discover")}
            >
              <Search />
              <Trans>Find ebooks</Trans>
            </Button>
            <Button
              variant={view === "import" ? "default" : "outline"}
              aria-pressed={view === "import"}
              onClick={() => setView("import")}
            >
              <Trans>Import EPUB files</Trans>
            </Button>
            <Button
              variant={view === "settings" ? "default" : "outline"}
              aria-pressed={view === "settings"}
              onClick={() => setView("settings")}
            >
              <Trans>Ebook settings</Trans>
            </Button>
          </div>
          {view === "discover" && <Discover />}
          {view === "settings" && <EbookSettings />}
          {view === "import" && <ImportEpubs />}
          {view === "books" && (
            <>
              <div className="flex flex-wrap gap-2">
                <Input
                  type="search"
                  value={query}
                  maxLength={250}
                  onChange={(event) => setQuery(event.target.value)}
                  aria-label={t`Filter my ebooks`}
                  placeholder={t`Title, author or ISBN`}
                  className="max-w-sm"
                />
                <select
                  className="rounded-md border bg-background px-3 text-sm"
                  aria-label={t`Library filter`}
                  value={filter}
                  onChange={(event) =>
                    setFilter(event.target.value as typeof filter)
                  }
                >
                  <option value="all">{t`All ebooks`}</option>
                  <option value="wanted">{t`Wanted`}</option>
                  <option value="available">{t`Available`}</option>
                </select>
              </div>
              {books.error && (
                <ErrorDisplay
                  error={books.error}
                  onRetry={() => void books.refetch()}
                  isRetrying={books.isFetching}
                />
              )}
              {books.isPending && (
                <p role="status">
                  <Trans>Loading ebooks…</Trans>
                </p>
              )}
              {displayed?.length === 0 && (
                <p className="text-sm text-muted-foreground">
                  {filter !== "all" || filterQuery
                    ? t`No ebooks match these filters.`
                    : t`Find an ebook to add it to your library.`}
                </p>
              )}
              <ul className="divide-y border-y">
                {displayed?.map((book) => (
                  <LibraryBook key={book.id} book={book} />
                ))}
              </ul>
              {books.hasNextPage && (
                <Button
                  variant="outline"
                  disabled={books.isFetchingNextPage}
                  onClick={() => void books.fetchNextPage()}
                >
                  <Trans>Load more</Trans>
                </Button>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Discover() {
  const [query, setQuery] = useState("");
  const [author, setAuthor] = useState("");
  const [submitted, setSubmitted] = useState("");
  const results = useQuery({
    queryKey: ["ebook-discovery", submitted],
    queryFn: ({ signal }) =>
      apiRequest<Work[]>(
        "GET",
        API + "/search?" + submitted,
        undefined,
        signal,
      ),
    enabled: Boolean(submitted),
  });
  function search(event: FormEvent) {
    event.preventDefault();
    const params = new URLSearchParams({
      q: query.trim(),
      author: author.trim(),
    }).toString();
    if (submitted === params) void results.refetch();
    else setSubmitted(params);
  }
  return (
    <section className="space-y-4">
      <form className="flex flex-wrap items-end gap-3" onSubmit={search}>
        <label className="min-w-40 flex-1 space-y-1 text-sm">
          <Trans>Title, author or ISBN</Trans>
          <Input
            required
            maxLength={250}
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <label className="min-w-32 flex-1 space-y-1 text-sm">
          <Trans>Filter by author</Trans>
          <Input
            maxLength={250}
            value={author}
            onChange={(event) => setAuthor(event.target.value)}
          />
        </label>
        <Button type="submit" disabled={!query.trim() || results.isFetching}>
          <Search />
          <Trans>Search Open Library</Trans>
        </Button>
      </form>
      <LocalEbookRequest />
      {results.isFetching && (
        <p role="status">
          <Trans>Searching Open Library…</Trans>
        </p>
      )}
      {results.error && (
        <ErrorDisplay
          error={results.error}
          onRetry={() => void results.refetch()}
          isRetrying={results.isFetching}
        />
      )}
      {results.data?.length === 0 && (
        <p>
          <Trans>No books matched your search.</Trans>
        </p>
      )}
      <ul className="divide-y border-y">
        {results.data?.map((work) => (
          <DiscoveryBook
            key={work.id + (work.edition?.id ?? "")}
            work={work}
            added={Boolean(work.in_library)}
          />
        ))}
      </ul>
    </section>
  );
}

function DiscoveryBook({ work, added }: { work: Work; added: boolean }) {
  const cache = useQueryClient();
  const { title } = work;
  const [pick, setPick] = useState(false);
  const [edition, setEdition] = useState(work.edition?.id ?? "");
  const editions = useQuery({
    queryKey: ["ebook-editions", work.id],
    queryFn: () => apiRequest<Edition[]>("GET", API + "/editions/" + work.id),
    enabled: pick,
  });
  const add = useMutation({
    mutationFn: () =>
      apiRequest<Book>("POST", API, {
        id: work.id,
        edition_id: edition || null,
      }),
    onSuccess: async () => {
      cache.setQueriesData<Work[]>({ queryKey: ["ebook-discovery"] }, (works) =>
        works?.map((result) =>
          result.id === work.id ? { ...result, in_library: true } : result,
        ),
      );
      await cache.invalidateQueries({ queryKey: BOOKS });
    },
  });
  const options = [
    ...(work.edition ? [work.edition] : []),
    ...(editions.data ?? []).filter((item) => item.id !== work.edition?.id),
  ];
  return (
    <li className="flex gap-4 py-4">
      {work.cover && (
        <img
          className="h-24 w-16 rounded-sm object-cover"
          src={work.cover}
          loading="lazy"
          alt=""
        />
      )}
      <div className="min-w-0 flex-1 space-y-2">
        <h2 className="font-semibold">{work.title}</h2>
        <p className="text-sm text-muted-foreground">
          {[...work.authors, work.year].filter(Boolean).join(" · ")}
        </p>
        {added ? (
          <p className="text-sm">
            <Trans>In your library</Trans>
          </p>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            {pick || work.edition ? (
              <select
                aria-label={t`Edition for ${title}`}
                className="max-w-full rounded-md border bg-background px-2 py-1 text-sm"
                value={edition}
                onChange={(event) => setEdition(event.target.value)}
              >
                <option value="">{t`Any matching edition`}</option>
                {options.map((item) => (
                  <option key={item.id} value={item.id}>
                    {[item.title, item.publisher, item.published, item.isbn]
                      .filter(Boolean)
                      .join(" · ")}
                  </option>
                ))}
              </select>
            ) : null}
            {!pick && (
              <Button variant="outline" size="sm" onClick={() => setPick(true)}>
                <Trans>Choose edition</Trans>
              </Button>
            )}
            {editions.isFetching && (
              <span role="status">
                <Trans>Loading editions…</Trans>
              </span>
            )}
            <Button
              size="sm"
              disabled={add.isPending}
              onClick={() => add.mutate()}
            >
              <Trans>Request ebook</Trans>
            </Button>
          </div>
        )}
        {editions.error && (
          <ErrorDisplay
            error={editions.error}
            onRetry={() => void editions.refetch()}
            isRetrying={editions.isFetching}
          />
        )}
        {add.error && <ErrorDisplay error={add.error} />}
      </div>
    </li>
  );
}

function LibraryBook({ book }: { book: Book }) {
  const url = API + "/" + book.id;
  const cache = useQueryClient();
  const [expanded, setExpanded] = useState(false);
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
  const status = book.available
    ? t`Available`
    : book.download
      ? book.download.needs_review
        ? t`Needs review`
        : t`Downloading`
      : book.wanted
        ? t`Wanted`
        : t`Unrequested`;
  return (
    <li className="space-y-3 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          {book.has_cover && (
            <img
              src={url + "/cover"}
              loading="lazy"
              alt=""
              className="h-20 w-14 rounded-sm object-cover"
            />
          )}
          <div className="min-w-0">
            <h2 className="font-semibold">{book.title}</h2>
            <p className="text-sm text-muted-foreground">
              {book.authors.join(", ")}
            </p>
            <p className="mt-1 text-sm">
              {status}
              {!book.monitored && (
                <>
                  {" "}
                  · <Trans>Monitoring paused</Trans>
                </>
              )}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {book.available && (
            <a
              className={buttonVariants({ variant: "outline", size: "sm" })}
              href={url + "/file"}
            >
              <Download />
              <Trans>EPUB</Trans>
            </a>
          )}
          <Button
            size="sm"
            variant="outline"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            <Trans>Manage</Trans>
          </Button>
        </div>
      </div>
      {book.message && (
        <p role="status" className="text-sm text-muted-foreground">
          {book.message}
        </p>
      )}
      {expanded && (
        <div className="space-y-3 rounded-md border bg-card p-3">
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
              <input
                type="checkbox"
                checked={book.monitored}
                disabled={change.isPending}
                onChange={(event) =>
                  change.mutate({
                    method: "PATCH",
                    body: { monitored: event.target.checked },
                  })
                }
              />
              <Trans>Monitor</Trans>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={book.wanted}
                disabled={book.available || change.isPending}
                onChange={(event) =>
                  change.mutate({
                    method: "PATCH",
                    body: { wanted: event.target.checked },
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
          {!book.available && (
            <label className="block space-y-1 text-sm">
              <Trans>Import an EPUB</Trans>
              <Input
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
          <BookManagement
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
      )}
    </li>
  );
}

function EbookSettings() {
  const settings = useQuery({
    queryKey: ["ebook-settings"],
    queryFn: () => apiRequest<Settings>("GET", API + "/settings"),
  });
  if (settings.error)
    return (
      <ErrorDisplay
        error={settings.error}
        onRetry={() => void settings.refetch()}
        isRetrying={settings.isFetching}
      />
    );
  if (!settings.data)
    return (
      <p role="status">
        <Trans>Loading ebook settings…</Trans>
      </p>
    );
  return <SettingsForm initial={settings.data} />;
}

function SettingsForm({ initial }: { initial: Settings }) {
  const cache = useQueryClient();
  const [values, setValues] = useState(initial);
  const save = useMutation({
    mutationFn: () => apiRequest<Settings>("PUT", API + "/settings", values),
    onSuccess: (next) => {
      setValues(next);
      cache.setQueryData(["ebook-settings"], next);
      void cache.invalidateQueries({ queryKey: BOOKS });
    },
  });
  return (
    <form
      className="max-w-xl space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <p className="text-sm text-muted-foreground">
        <Trans>
          Ebooks use the Prowlarr, qBittorrent and SABnzbd connections in
          Comicarr settings.
        </Trans>
      </p>
      {(
        [
          ["root", t`Ebook library directory`],
          ["download_root", t`Completed download directory`],
          ["categories", t`Prowlarr ebook categories`],
          ["descriptor_hosts", t`Trusted descriptor hosts`],
        ] as const
      ).map(([field, label]) => (
        <label key={field} className="block space-y-1 text-sm">
          {label}
          <Input
            value={values[field] ?? ""}
            required={field === "categories"}
            onChange={(event) =>
              setValues({ ...values, [field]: event.target.value })
            }
          />
        </label>
      ))}
      {(
        [
          ["torrent_first", t`Prefer torrents`],
          ["usenet", t`Enable Usenet downloads`],
          ["automatic", t`Automatically search monitored wanted ebooks`],
        ] as const
      ).map(([field, label]) => (
        <label key={field} className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={values[field]}
            onChange={(event) =>
              setValues({ ...values, [field]: event.target.checked })
            }
          />
          {label}
        </label>
      ))}
      <Button type="submit" disabled={save.isPending}>
        <Trans>Save settings</Trans>
      </Button>
      {save.isSuccess && (
        <p role="status">
          <Trans>Ebook settings saved.</Trans>
        </p>
      )}
      {save.error && <ErrorDisplay error={save.error} />}
    </form>
  );
}
