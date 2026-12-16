import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiRequest, errorText } from "@/lib/api";

interface Match {
  id: string;
  title: string;
  authors: string[];
  isbn: string | null;
  available: boolean;
}

interface Preview {
  sha256: string;
  title: string;
  authors: string[];
  isbns: string[];
  language: string;
  matches: Match[];
  suggested_id: string | null;
  exact_id: string | null;
}

interface ImportRow {
  id: number;
  file: File;
  review?: Preview;
  choice: string;
  selected: boolean;
  error?: string;
  imported?: string;
}

const API = "/api/ebooks/files";

function upload(file: File) {
  const data = new FormData();
  data.set("file", file);
  return data;
}

export default function ImportEpubs() {
  const [rows, setRows] = useState<ImportRow[]>([]);
  const nextId = useRef(0);
  const cache = useQueryClient();
  const patch = (id: number, values: Partial<ImportRow>) =>
    setRows((current) =>
      current.map((row) => (row.id === id ? { ...row, ...values } : row)),
    );

  const preview = useMutation({
    mutationFn: async (chosen: ImportRow[]) => {
      for (const { id, file } of chosen) {
        try {
          const review = await apiRequest<Preview>(
            "POST",
            API + "/preview",
            upload(file),
          );
          const choice =
            review.suggested_id ?? (review.matches.length ? "" : "new");
          patch(id, {
            review,
            choice,
            selected: Boolean(choice && !review.exact_id),
            error: undefined,
          });
        } catch (error) {
          patch(id, { error: errorText(error), selected: false });
        }
      }
    },
  });
  const ingest = useMutation({
    mutationFn: async (chosen: ImportRow[]) => {
      for (const row of chosen) {
        if (!row.review) continue;
        const data = upload(row.file);
        data.set("sha256", row.review.sha256);
        if (row.choice === "separate") data.set("separate", "true");
        else if (row.choice !== "new") data.set("book_id", row.choice);
        try {
          const result = await apiRequest<{
            duplicate: boolean;
            book: { title: string };
          }>("POST", API + "/import", data);
          patch(row.id, {
            imported: result.duplicate ? t`Already in library` : t`Imported`,
            selected: false,
            error: undefined,
          });
        } catch (error) {
          patch(row.id, { error: errorText(error) });
        }
      }
    },
    onSettled: async () => {
      await cache.invalidateQueries({ queryKey: ["ebooks"] });
      await cache.invalidateQueries({ queryKey: ["ebook-discovery"] });
    },
  });
  const busy = preview.isPending || ingest.isPending;
  const eligible = rows.filter(
    (row) =>
      row.selected && row.choice && !row.imported && !row.review?.exact_id,
  );

  return (
    <section className="space-y-4">
      <label className="block max-w-lg space-y-2 text-sm">
        <Trans>Choose up to 12 EPUB files to review</Trans>
        <Input
          type="file"
          accept=".epub,application/epub+zip"
          multiple
          disabled={busy}
          onChange={(event) => {
            const chosen = Array.from(event.target.files ?? []);
            event.target.value = "";
            if (chosen.length > 12) {
              setRows([]);
              preview.mutate([]);
              event.target.setCustomValidity(
                t`Choose 12 files or fewer per batch.`,
              );
              event.target.reportValidity();
              return;
            }
            event.target.setCustomValidity("");
            if (!chosen.length) return;
            const selections = chosen.map((file) => ({
              id: nextId.current++,
              file,
              choice: "",
              selected: false,
            }));
            setRows(selections);
            preview.mutate(selections);
          }}
        />
      </label>
      {(preview.error || ingest.error) && (
        <ErrorDisplay error={preview.error ?? ingest.error} />
      )}
      {busy && (
        <p role="status">
          {preview.isPending
            ? t`Reading EPUB metadata…`
            : t`Importing selected EPUBs…`}
        </p>
      )}
      {rows.length > 0 && (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>
                  <Trans>Import</Trans>
                </TableHead>
                <TableHead>
                  <Trans>EPUB</Trans>
                </TableHead>
                <TableHead>
                  <Trans>Library match</Trans>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => {
                const complete = row.imported || row.review?.exact_id;
                const fileName = row.file.name;
                return (
                  <TableRow key={row.id}>
                    <TableCell>
                      <input
                        type="checkbox"
                        aria-label={t`Select ${fileName}`}
                        checked={row.selected}
                        disabled={busy || !row.choice || Boolean(complete)}
                        onChange={(event) =>
                          patch(row.id, { selected: event.target.checked })
                        }
                      />
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      <p className="font-medium">
                        {row.review?.title ?? row.file.name}
                      </p>
                      <p className="text-muted-foreground">
                        {row.review
                          ? [...row.review.authors, ...row.review.isbns].join(
                              " · ",
                            )
                          : null}
                      </p>
                      {row.error && <p role="alert">{row.error}</p>}
                    </TableCell>
                    <TableCell>
                      {complete ? (
                        <span>{row.imported ?? t`Already in library`}</span>
                      ) : row.review ? (
                        <select
                          aria-label={t`Library match`}
                          value={row.choice}
                          disabled={busy}
                          className="max-w-64 rounded-md border bg-background p-2 text-sm"
                          onChange={(event) =>
                            patch(row.id, {
                              choice: event.target.value,
                              selected: Boolean(event.target.value),
                            })
                          }
                        >
                          <option value="">{t`Review match`}</option>
                          {row.review.matches.map((match) => (
                            <option key={match.id} value={match.id}>
                              {[
                                match.title,
                                match.authors.join(", "),
                                match.isbn,
                                match.available ? t`Has EPUB` : null,
                              ]
                                .filter(Boolean)
                                .join(" · ")}
                            </option>
                          ))}
                          {row.review.matches.length ? (
                            <option value="separate">{t`Keep as a separate book`}</option>
                          ) : (
                            <option value="new">{t`Create a book from EPUB metadata`}</option>
                          )}
                        </select>
                      ) : (
                        row.error && (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={busy}
                            onClick={() => preview.mutate([row])}
                          >
                            <Trans>Retry preview</Trans>
                          </Button>
                        )
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <Button
            disabled={busy || !eligible.length}
            onClick={() => ingest.mutate(eligible)}
          >
            <Trans>Import selected EPUBs</Trans>
          </Button>
        </>
      )}
    </section>
  );
}
