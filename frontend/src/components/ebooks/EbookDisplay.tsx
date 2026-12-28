import { t } from "@lingui/core/macro";
import { useState } from "react";
import { BookOpen } from "lucide-react";
import { StatusDot } from "@/components/ui/status-dot";
import type { Book } from "@/types/ebooks";
import type { Tone } from "@/lib/tone";

export function EbookCover({
  book,
  small = false,
}: {
  book: Book;
  small?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <div
      className={`relative flex shrink-0 overflow-hidden rounded-md bg-surface-2 items-center justify-center ${small ? "h-14 w-10" : "aspect-[2/3] w-full"}`}
    >
      {book.has_cover && !failed ? (
        <img
          className="w-full h-full object-cover transition-transform group-hover:scale-[1.03]"
          src={"/api/ebooks/" + book.id + "/cover"}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      ) : (
        <BookOpen
          className={
            small
              ? "size-4 text-muted-foreground"
              : "size-8 text-muted-foreground"
          }
        />
      )}
      {!small && book.available && (
        <span className="absolute inset-x-0 bottom-0 h-[3px] bg-status-downloaded" />
      )}
    </div>
  );
}

export function EbookStatus({ book }: { book: Book }) {
  const [label, tone]: [string, Tone] = book.available
    ? [t`Available`, "downloaded"]
    : book.download
      ? book.download.needs_review
        ? [t`Needs review`, "error"]
        : [t`Downloading`, "in-flight"]
      : book.wanted
        ? [t`Wanted`, "wanted"]
        : [t`Unrequested`, "muted"];
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
      <span className="inline-flex items-center gap-1.5">
        <StatusDot tone={tone} />
        {label}
      </span>
      {!book.monitored && (
        <span className="text-muted-foreground">{t`Paused`}</span>
      )}
    </div>
  );
}
