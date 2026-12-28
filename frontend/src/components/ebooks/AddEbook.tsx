import { ph, t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api";
import { Button, buttonVariants } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import { Link } from "react-router-dom";
import { Plus } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select";
import type { Work, Book, Edition } from "@/types/ebooks";
const API = "/api/ebooks";
const BOOKS = ["ebooks"];

export default function AddEbook({
  work,
  className,
}: {
  work: Work;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  if (work.in_library)
    return (
      <Link
        className={buttonVariants({
          variant: "outline",
          size: "sm",
          className,
        })}
        to={"/ebooks/" + work.id}
      >
        <Trans>Open</Trans>
      </Link>
    );
  return (
    <>
      <Button
        size="sm"
        className={className}
        aria-label={t`Add ${ph({ name: work.title })}`}
        onClick={() => setOpen(true)}
      >
        <Plus />
        <Trans>Add</Trans>
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{work.title}</DialogTitle>
            <DialogDescription>{work.authors.join(", ")}</DialogDescription>
          </DialogHeader>
          <RequestForm work={work} />
        </DialogContent>
      </Dialog>
    </>
  );
}
function RequestForm({ work }: { work: Work }) {
  const cache = useQueryClient();
  const { title } = work;

  const [edition, setEdition] = useState(work.edition?.id ?? "");
  const editions = useQuery({
    queryKey: ["ebook-editions", work.id],
    queryFn: () => apiRequest<Edition[]>("GET", API + "/editions/" + work.id),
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
    <>
      <Select
        value={edition || "any"}
        onValueChange={(value) => setEdition(value === "any" ? "" : value)}
      >
        <SelectTrigger aria-label={t`Edition for ${title}`} className="min-w-0">
          <SelectValue className="truncate">
            {(id: string) => {
              const item = options.find((option) => option.id === id);
              return item ? editionLabel(item) : t`Any matching edition`;
            }}
          </SelectValue>
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="any">{t`Any matching edition`}</SelectItem>
          {options.map((item) => (
            <SelectItem key={item.id} value={item.id}>
              {editionLabel(item)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {editions.isFetching && (
        <span role="status">
          <Trans>Loading editions…</Trans>
        </span>
      )}
      <Button disabled={add.isPending} onClick={() => add.mutate()}>
        <Trans>Request ebook</Trans>
      </Button>
      {editions.error && (
        <ErrorDisplay
          error={editions.error}
          onRetry={() => void editions.refetch()}
          isRetrying={editions.isFetching}
        />
      )}
      {add.error && <ErrorDisplay error={add.error} />}
    </>
  );
}

function editionLabel(item: Edition) {
  return [item.title, item.publisher, item.published, item.isbn]
    .filter(Boolean)
    .join(" · ");
}
