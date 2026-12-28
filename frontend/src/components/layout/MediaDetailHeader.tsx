import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { ChevronLeft, BookOpen } from "lucide-react";
import KindBadge from "@/components/ui/KindBadge";
import { useIsMobile } from "@/hooks/use-mobile";

interface Props {
  title: string;
  kind: string;
  coverSrc?: string | null;
  description?: string | null;
  backTo: string;
  source: ReactNode;
  metadata: ReactNode;
  links?: ReactNode;
  actions: ReactNode;
  progress: ReactNode;
}

export default function MediaDetailHeader({
  title,
  kind,
  coverSrc,
  description,
  backTo,
  source,
  metadata,
  links,
  actions,
  progress,
}: Props) {
  const isMobile = useIsMobile();
  return (
    <>
      {/* Blurred cover wash: the series' own colors, kept faint. */}
      {coverSrc && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-[300px] opacity-[0.16] dark:opacity-25"
          style={{
            backgroundImage: `url(${coverSrc})`,
            backgroundSize: "cover",
            backgroundPosition: "center 30%",
            filter: "blur(48px) saturate(1.2)",
            maskImage: "linear-gradient(to bottom, black, transparent)",
          }}
        />
      )}

      <div className="relative px-4 pt-4 md:px-8 md:pt-5">
        <nav
          aria-label={t`Breadcrumb`}
          className="mb-4 flex items-center gap-2 text-[13px] text-foreground-2 md:mb-5"
        >
          <Link
            to={backTo}
            className="inline-flex items-center gap-1 hover:text-foreground max-md:text-[15px]"
          >
            <ChevronLeft
              className="size-5 -ms-1 md:hidden"
              aria-hidden="true"
            />
            <Trans>Library</Trans>
          </Link>
          <span className="text-muted-foreground max-md:hidden">/</span>
          <span className="truncate text-foreground max-md:hidden">
            {title}
          </span>
          <span className="mono-meta ms-auto hidden shrink-0 sm:inline">
            {source}
          </span>
        </nav>

        <div className="grid grid-cols-[96px_minmax(0,1fr)] items-end gap-4 md:flex md:flex-row md:items-start md:gap-5">
          <div className="aspect-[2/3] w-24 shrink-0 overflow-hidden rounded-md bg-surface-2 shadow-sm">
            {coverSrc ? (
              <img
                src={coverSrc}
                alt={title}
                className="h-full w-full object-cover"
                onError={(event) => {
                  event.currentTarget.style.display = "none";
                }}
              />
            ) : (
              <BookOpen className="mx-auto h-full w-7 text-muted-foreground" />
            )}
          </div>

          <div className="min-w-0 flex-1 pt-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="break-words text-[22px] font-semibold leading-tight tracking-[-0.02em] md:text-[28px]">
                {title}
              </h1>
              <KindBadge kind={kind} />
            </div>

            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-foreground-2">
              {metadata}
            </div>

            {description && !isMobile && (
              <p
                className="mt-2 max-h-40 max-w-[640px] overflow-y-auto text-[13px] leading-relaxed text-foreground-2"
                data-testid="series-description"
              >
                {description}
              </p>
            )}

            {links}
          </div>

          {description && isMobile && (
            <p className="col-span-2 line-clamp-3 text-[13px] leading-relaxed text-foreground-2">
              {description}
            </p>
          )}
          <div className="col-span-2 flex shrink-0 flex-wrap items-center gap-2 md:pt-12 md:max-w-[45%]">
            {actions}
          </div>
        </div>

        {progress}
      </div>
    </>
  );
}
