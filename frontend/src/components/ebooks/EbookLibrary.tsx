import { ph, plural, t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Download } from "lucide-react";
import { apiRequest } from "@/lib/api";
import { useDebounce } from "@/hooks/use-debounce";
import type { Book } from "@/types/ebooks";
import { useEbooks } from "@/hooks/useEbooks";
import { libraryGrid } from "@/lib/libraryView";
import { FilterChip } from "@/components/series/SeriesFilters";
import { LibraryView, SortHeader } from "@/components/series/LibraryControls";
import { DataTableFooter } from "@/components/data-table/DataTableFooter";
import { GRID_LIST_HEADER } from "@/components/data-table/gridColumns";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import EmptyState from "@/components/ui/EmptyState";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import FilterField from "@/components/ui/FilterField";
import { Skeleton } from "@/components/ui/skeleton";
import { EbookCover, EbookStatus } from "./EbookDisplay";

export default function EbookLibrary({
  scope,
}: {
  scope?: "downloading" | "wanted";
}) {
  const [params, setParams] = useSearchParams();
  const grid = libraryGrid(params.get("layout"));
  const limit = grid ? 24 : 20;
  const page = Math.max(1, parseInt(params.get("page") ?? "1") || 1);
  const offset = (page - 1) * limit;
  const filter = scope ?? params.get("status") ?? "all";
  const monitor = params.get("monitor") ?? "all";
  const sort = params.get("sort") === "authors" ? "authors" : "title";
  const desc = params.get("desc") === "true";
  const query = params.get("q") ?? "";
  const term = useDebounce(query.trim(), 200);
  const request = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
    sort,
    desc: String(desc),
    q: term,
  });
  if (["available", "wanted", "downloading"].includes(filter))
    request.set(filter, "true");
  if (monitor !== "all") request.set("monitored", String(monitor === "active"));
  const books = useEbooks(request);
  const rows = books.data?.items ?? [];
  const total = books.data?.total ?? rows.length;
  const pageCount = Math.max(page, Math.ceil(total / limit));
  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    next.delete("page");
    for (const [key, value] of Object.entries(changes)) {
      if (value === "" || (key !== "q" && value === "all")) next.delete(key);
      else next.set(key, value);
    }
    setParams(next, { replace: true });
  }
  const toggleSort = (key: string) =>
    update({ sort: key, desc: String(key === sort && !desc) });
  return (
    <div className="flex flex-col flex-1 min-h-0 pt-4">
      <div className="shrink-0 flex flex-wrap items-center gap-2 px-4 md:px-8 pb-3">
        <div className="w-full sm:w-[240px]">
          <FilterField
            widthCap="full"
            shortcut="/"
            type="search"
            maxLength={250}
            placeholder={t`Filter ebooks`}
            aria-label={t`Filter ebooks`}
            value={query}
            onChange={(event) => update({ q: event.target.value })}
            loading={books.isFetching}
          />
        </div>
        {!scope && (
          <FilterChip
            label={t`Status`}
            active={filter !== "all"}
            value={filter}
            onValueChange={(status) => update({ status })}
            options={[
              { value: "all", label: t`All` },
              { value: "wanted", label: t`Wanted` },
              { value: "available", label: t`Available` },
              { value: "downloading", label: t`Tracked downloads` },
            ]}
          />
        )}
        <FilterChip
          label={t`Monitoring`}
          active={monitor !== "all"}
          value={monitor}
          onValueChange={(monitor) => update({ monitor })}
          options={[
            { value: "all", label: t`All` },
            { value: "active", label: t`Active` },
            { value: "paused", label: t`Paused` },
          ]}
        />
        {grid && (
          <FilterChip
            label={t`Sort`}
            active={sort !== "title" || desc}
            value={sort + (desc ? "_desc" : "_asc")}
            onValueChange={(value) =>
              update({
                sort: value.startsWith("title") ? "title" : "authors",
                desc: String(value.endsWith("_desc")),
              })
            }
            options={[
              { value: "title_asc", label: t`Title (A-Z)` },
              { value: "title_desc", label: t`Title (Z-A)` },
              { value: "authors_asc", label: t`Author (A-Z)` },
              { value: "authors_desc", label: t`Author (Z-A)` },
            ]}
          />
        )}
        <span className="order-3 ms-auto mono-meta">
          {books.data && plural(total, { one: "# ebook", other: "# ebooks" })}
        </span>
        <LibraryView
          isGridView={grid}
          onChange={(layout) => update({ layout })}
        />
      </div>
      <div
        key={request.toString()}
        className="flex-1 min-h-0 overflow-auto px-4 md:px-8 pb-6"
      >
        {books.error && (
          <ErrorDisplay
            error={books.error}
            isRetrying={books.isFetching}
            onRetry={() => void books.refetch()}
          />
        )}
        {books.isPending && (
          <div className="space-y-2">
            {[1, 2, 3, 4].map((key) => (
              <Skeleton key={key} className="h-16" />
            ))}
          </div>
        )}
        {books.data && !rows.length && (
          <EmptyState
            variant="custom"
            title={
              scope === "downloading"
                ? t`No tracked downloads`
                : scope === "wanted"
                  ? t`No wanted ebooks`
                  : filter !== "all" || term || monitor !== "all" || page > 1
                    ? t`No ebooks match these filters.`
                    : t`Your ebook library is empty`
            }
            description={
              filter === "available" && total
                ? t`Some imported files are missing on disk.`
                : t`Search by title, author or ISBN, or import an EPUB.`
            }
            action={{ label: t`Find ebooks`, to: "/search?type=ebook" }}
          />
        )}
        {rows.length > 0 &&
          (grid ? (
            <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-7 pt-1">
              {rows.map((book) => (
                <Link
                  className="group min-w-0 rounded-md focus-visible:ring-2 focus-visible:ring-ring"
                  to={"/ebooks/" + book.id}
                  key={book.id}
                >
                  <EbookCover book={book} />
                  <h3
                    className="truncate mt-2 text-[13px] font-medium"
                    title={book.title}
                  >
                    {book.title}
                  </h3>
                  <p className="truncate text-[13px] text-foreground-2 mb-1">
                    {book.authors.join(", ")}
                  </p>
                  <EbookStatus book={book} />
                </Link>
              ))}
            </div>
          ) : (
            <BookRows
              rows={rows}
              sort={sort}
              desc={desc}
              toggleSort={toggleSort}
            />
          ))}
      </div>
      {books.data && (
        <DataTableFooter
          start={rows.length ? offset + 1 : 0}
          end={rows.length ? offset + rows.length : 0}
          total={total}
          page={page}
          pageCount={pageCount}
          onPrevPage={() =>
            update({
              page: String(
                Math.min(page - 1, Math.max(1, Math.ceil(total / limit))),
              ),
            })
          }
          onNextPage={() => update({ page: String(page + 1) })}
        />
      )}
    </div>
  );
}

const columns =
  "grid-cols-[20px_40px_minmax(0,1fr)_auto] md:grid-cols-[20px_40px_minmax(0,2fr)_minmax(0,1fr)_160px_36px] gap-3";
function BookRows({
  rows,
  sort,
  desc,
  toggleSort,
}: {
  rows: Book[];
  sort: string;
  desc: boolean;
  toggleSort: (key: string) => void;
}) {
  const [ids, setIds] = useState<string[]>([]);
  const selected = rows.filter((book) => ids.includes(book.id));
  const cache = useQueryClient();
  const change = useMutation({
    mutationFn: async (monitored: boolean) => {
      for (const book of selected)
        await apiRequest("PATCH", "/api/ebooks/" + book.id, { monitored });
    },
    onSuccess: () => setIds([]),
    onSettled: () => cache.invalidateQueries({ queryKey: ["ebooks"] }),
  });
  return (
    <>
      {selected.length > 0 && (
        <div className="flex flex-wrap gap-2 items-center py-2 text-sm">
          <span>
            {plural(selected.length, {
              one: "# selected",
              other: "# selected",
            })}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={change.isPending}
            onClick={() => change.mutate(false)}
          >
            <Pause />
            <Trans>Pause</Trans>
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={change.isPending}
            onClick={() => change.mutate(true)}
          >
            <Play />
            <Trans>Resume</Trans>
          </Button>
        </div>
      )}
      {change.error && <ErrorDisplay error={change.error} />}
      <div className={`${GRID_LIST_HEADER} ${columns}`}>
        <Checkbox
          disabled={change.isPending}
          aria-label={t`Select all ebooks on page`}
          checked={
            selected.length === rows.length
              ? true
              : selected.length
                ? "indeterminate"
                : false
          }
          onCheckedChange={(checked) =>
            setIds(checked ? rows.map((book) => book.id) : [])
          }
        />
        <span />
        <SortHeader
          label={t`Title`}
          active={sort === "title"}
          desc={desc}
          onClick={() => toggleSort("title")}
        />
        <div className="max-md:hidden">
          <SortHeader
            label={t`Author`}
            active={sort === "authors"}
            desc={desc}
            onClick={() => toggleSort("authors")}
          />
        </div>
        <span className="max-md:hidden">
          <Trans>Status</Trans>
        </span>
      </div>
      {rows.map((book) => (
        <div
          key={book.id}
          className={`relative isolate grid ${columns} items-center px-2 py-2 border-b border-border-subtle hover:bg-surface-2 text-[13px]`}
        >
          <Checkbox
            className="relative z-10"
            disabled={change.isPending}
            aria-label={t`Select ${ph({ title: book.title })}`}
            checked={ids.includes(book.id)}
            onCheckedChange={(checked) =>
              setIds(
                checked
                  ? [...ids, book.id]
                  : ids.filter((id) => id !== book.id),
              )
            }
          />
          <EbookCover book={book} small />
          <div className="min-w-0">
            <Link
              className="block truncate text-sm font-medium after:absolute after:inset-0"
              to={"/ebooks/" + book.id}
            >
              {book.title}
            </Link>
            <p className="md:hidden truncate text-foreground-2">
              {book.authors.join(", ")}
            </p>
            <div className="md:hidden">
              <EbookStatus book={book} />
            </div>
            {book.edition && (
              <p className="max-md:hidden truncate text-foreground-2">
                {[
                  book.edition.publisher,
                  book.edition.published,
                  book.edition.isbn,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            )}
          </div>
          <span className="max-md:hidden truncate text-foreground-2">
            {book.authors.join(", ")}
          </span>
          <div className="max-md:hidden">
            <EbookStatus book={book} />
          </div>
          {book.available && (
            <a
              className={buttonVariants({
                size: "icon-sm",
                variant: "ghost",
                className: "relative",
              })}
              href={"/api/ebooks/" + book.id + "/file"}
              aria-label={t`Download ${ph({ title: book.title })}`}
            >
              <Download />
            </a>
          )}
        </div>
      ))}
    </>
  );
}
