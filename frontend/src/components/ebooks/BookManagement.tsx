import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";
import { apiRequest } from "@/lib/api";

export interface EditableEbook {
  id: string;
  title: string;
  authors: string[];
  available: boolean;
  has_cover?: boolean;
  has_custom_cover?: boolean;
  language?: string | null;
  description?: string | null;
  identifiers?: string[];
  edition: {
    title: string;
    isbn: string | null;
    publisher: string | null;
    published: string | null;
  } | null;
}

function useLibraryRefresh() {
  const cache = useQueryClient();
  return () =>
    Promise.all([
      cache.invalidateQueries({ queryKey: ["ebooks"] }),
      cache.invalidateQueries({ queryKey: ["ebook-discovery"] }),
    ]);
}

export default function BookManagement({
  book,
  disabled,
}: {
  book: EditableEbook;
  disabled: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const refresh = useLibraryRefresh();
  const { addToast } = useToast();
  const url = "/api/ebooks/" + book.id;
  const cover = useMutation({
    mutationFn: (file?: File) => {
      if (!file) return apiRequest("DELETE", url + "/cover");
      const data = new FormData();
      data.set("file", file);
      return apiRequest("PUT", url + "/cover", data);
    },
    onSuccess: async () => {
      await refresh();
      addToast({ type: "success", title: t`Cover updated` });
    },
  });
  const remove = useMutation({
    mutationFn: () => apiRequest<{ archive: string | null }>("DELETE", url),
    onSuccess: async (result) => {
      setRemoving(false);
      await refresh();
      const archive = result.archive;
      addToast({
        type: "success",
        title: t`Ebook removed`,
        description: archive
          ? t`Recovery copy saved at ${archive}.`
          : undefined,
      });
    },
  });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="outline"
          aria-expanded={editing}
          disabled={disabled}
          onClick={() => setEditing(!editing)}
        >
          <Trans>Edit metadata</Trans>
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={disabled || remove.isPending}
          onClick={() => setRemoving(true)}
        >
          <Trans>Remove book</Trans>
        </Button>
      </div>
      {Boolean(book.identifiers?.length) && (
        <p className="break-all text-sm text-muted-foreground">
          <Trans>Embedded identifiers</Trans> · {book.identifiers?.join(" · ")}
        </p>
      )}
      {editing && (
        <MetadataForm book={book} onSaved={() => setEditing(false)} />
      )}
      <label className="block space-y-1 text-sm">
        <Trans>Replace cover</Trans>
        <Input
          type="file"
          accept="image/jpeg,image/png,image/webp,image/gif"
          disabled={cover.isPending}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) cover.mutate(file);
          }}
        />
      </label>
      {(book.has_custom_cover || (book.available && !book.has_cover)) && (
        <Button
          size="sm"
          variant="outline"
          disabled={cover.isPending}
          onClick={() => cover.mutate(undefined)}
        >
          <Trans>Restore embedded cover</Trans>
        </Button>
      )}
      {cover.error && <ErrorDisplay error={cover.error} />}
      <Dialog open={removing} onOpenChange={setRemoving}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              <Trans>Remove this ebook?</Trans>
            </DialogTitle>
            <DialogDescription>
              {book.available
                ? t`Comicarr keeps a recovery copy of the EPUB in the removed-books folder.`
                : t`This removes the request from your ebook library.`}
            </DialogDescription>
          </DialogHeader>
          {remove.error && <ErrorDisplay error={remove.error} />}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">
                <Trans>Cancel</Trans>
              </Button>
            </DialogClose>
            <Button
              variant="destructive"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
            >
              <Trans>Remove book</Trans>
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function MetadataForm({
  book,
  onSaved,
}: {
  book: EditableEbook;
  onSaved: () => void;
}) {
  const [values, setValues] = useState({
    title: book.title,
    authors: book.authors.join("\n"),
    description: book.description ?? "",
    language: book.language ?? "",
    edition_title: book.edition?.title ?? "",
    isbn: book.edition?.isbn ?? "",
    publisher: book.edition?.publisher ?? "",
    published: book.edition?.published ?? "",
  });
  const refresh = useLibraryRefresh();
  const { addToast } = useToast();
  const save = useMutation({
    mutationFn: () =>
      apiRequest("PUT", "/api/ebooks/" + book.id + "/metadata", {
        ...values,
        authors: values.authors
          .split("\n")
          .map((author) => author.trim())
          .filter(Boolean),
      }),
    onSuccess: async () => {
      await refresh();
      onSaved();
      addToast({ type: "success", title: t`Ebook metadata saved` });
    },
  });
  return (
    <form
      className="grid gap-3 md:grid-cols-2"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      {(
        [
          ["title", t`Title`, 500],
          ["language", t`Language`, 64],
          ["edition_title", t`Edition title`, 500],
          ["isbn", t`ISBN`, 64],
          ["publisher", t`Publisher`, 500],
          ["published", t`Publication date`, 100],
        ] as const
      ).map(([field, label, maxLength]) => (
        <label key={field} className="block space-y-1 text-sm">
          {label}
          <Input
            value={values[field]}
            maxLength={maxLength}
            required={field === "title"}
            onChange={(event) =>
              setValues({ ...values, [field]: event.target.value })
            }
          />
        </label>
      ))}
      <label className="block space-y-1 text-sm">
        <Trans>Authors, one per line</Trans>
        <Textarea
          value={values.authors}
          maxLength={8031}
          onChange={(event) =>
            setValues({ ...values, authors: event.target.value })
          }
        />
      </label>
      <label className="block space-y-1 text-sm">
        <Trans>Description</Trans>
        <Textarea
          value={values.description}
          maxLength={10000}
          onChange={(event) =>
            setValues({ ...values, description: event.target.value })
          }
        />
      </label>
      <Button
        type="submit"
        className="justify-self-start"
        disabled={save.isPending}
      >
        <Trans>Save metadata</Trans>
      </Button>
      {save.error && <ErrorDisplay error={save.error} />}
    </form>
  );
}

export function LocalEbookRequest() {
  const [expanded, setExpanded] = useState(false);
  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  const [isbn, setIsbn] = useState("");
  const refresh = useLibraryRefresh();
  const { addToast } = useToast();
  const save = useMutation({
    mutationFn: () =>
      apiRequest("POST", "/api/ebooks/local", {
        title,
        authors: author.trim() ? [author.trim()] : [],
        isbn,
      }),
    onSuccess: async () => {
      setTitle("");
      setAuthor("");
      setIsbn("");
      setExpanded(false);
      await refresh();
      addToast({ type: "success", title: t`Ebook requested` });
    },
  });
  return (
    <div className="space-y-3">
      <Button
        size="sm"
        variant="outline"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <Trans>Create a local request</Trans>
      </Button>
      {expanded && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate();
          }}
        >
          <label className="block space-y-1 text-sm">
            <Trans>Title</Trans>
            <Input
              required
              value={title}
              maxLength={500}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label className="block space-y-1 text-sm">
            <Trans>Author</Trans>
            <Input
              value={author}
              maxLength={250}
              onChange={(event) => setAuthor(event.target.value)}
            />
          </label>
          <label className="block space-y-1 text-sm">
            <Trans>ISBN</Trans>
            <Input
              value={isbn}
              maxLength={64}
              onChange={(event) => setIsbn(event.target.value)}
            />
          </label>
          <Button type="submit" disabled={!title.trim() || save.isPending}>
            <Trans>Request ebook</Trans>
          </Button>
        </form>
      )}
      {save.error && <ErrorDisplay error={save.error} />}
    </div>
  );
}
