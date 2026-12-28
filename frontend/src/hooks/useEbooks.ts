import type { SearchResponse } from "./useSearch";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api";
import type { Work, Book } from "@/types/ebooks";
import type { SearchResult } from "@/types";
const API = "/api/ebooks";
const BOOKS = ["ebooks"];

export function useEbookCount() {
  return useEbooks(new URLSearchParams({ limit: "1" })).data?.total;
}

export function useEbooks(params: URLSearchParams, enabled = true) {
  const query = params.toString();
  return useQuery({
    queryKey: [...BOOKS, "list", query],
    enabled,
    queryFn: ({ signal }) =>
      apiRequest<{ items: Book[]; total: number; next_offset: number | null }>(
        "GET",
        API + "?" + query,
        undefined,
        signal,
      ),
    refetchInterval: ({ state }) =>
      state.data?.items.some(
        (book) => book.download && !book.download.needs_review,
      )
        ? 15000
        : false,
  });
}

export function useEbookSearch(
  q: string,
  author: string,
  sort: string,
  page: number,
  limit: number,
) {
  return useQuery({
    queryKey: ["ebook-discovery", q, author],
    enabled: !!q,
    queryFn: ({ signal }) =>
      apiRequest<Work[]>(
        "GET",
        API + "/search?" + new URLSearchParams({ q, author }),
        undefined,
        signal,
      ),
    select: (works): SearchResponse => {
      // Open Library returns one bounded set. Sort before slicing to keep pages stable.
      const ordered = [...works];
      const direction = sort.endsWith("_desc") ? -1 : 1;
      if (sort.startsWith("name_"))
        ordered.sort((a, b) => direction * a.title.localeCompare(b.title));
      if (sort.startsWith("year_"))
        ordered.sort((a, b) =>
          a.year && b.year
            ? direction * (a.year - b.year)
            : Number(!!b.year) - Number(!!a.year),
        );
      const offset = (page - 1) * limit;
      const results = ordered
        .slice(offset, offset + limit)
        .map((work): SearchResult => ({
          id: work.id,
          name: work.title,
          comicyear: work.year?.toString(),
          image: work.cover,
          metadata_source: "openlibrary",
          url: "https://openlibrary.org/works/" + work.id,
          in_library: work.in_library,
          ebook: work,
        }));
      return {
        results,
        pagination: {
          total: works.length,
          returned: results.length,
          limit,
          offset,
        },
      };
    },
  });
}
