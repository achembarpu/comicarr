import { t } from "@lingui/core/macro";
import {
  ChevronDown,
  ChevronUp,
  ChevronsUpDown,
  LayoutGrid,
  LayoutList,
} from "lucide-react";
import { SEGMENTED_GROUP, SEGMENTED_ITEM } from "@/lib/segmented";
import { LIBRARY_VIEW_KEY } from "@/lib/libraryView";
export function LibraryView({
  isGridView,
  onChange,
}: {
  isGridView: boolean;
  onChange: (value: "list" | "grid") => void;
}) {
  return (
    <div
      role="group"
      aria-label={t`View`}
      className={`order-4 shrink-0 ${SEGMENTED_GROUP}`}
    >
      {(
        [
          ["grid", t`Grid`, LayoutGrid, t`Grid view`],
          ["list", t`List`, LayoutList, t`List view`],
        ] as const
      ).map(([value, label, Icon, viewLabel]) => {
        const pressed = value === "grid" ? isGridView : !isGridView;
        return (
          <button
            key={value}
            type="button"
            onClick={() => {
              try {
                localStorage.setItem(LIBRARY_VIEW_KEY, value);
              } catch {
                // Blocked storage must not stop the view change.
              }
              onChange(value);
            }}
            className={SEGMENTED_ITEM}
            aria-label={viewLabel}
            aria-pressed={pressed}
          >
            <Icon className="size-3.5" aria-hidden="true" />
            {label}
          </button>
        );
      })}
    </div>
  );
}
interface SortHeaderProps {
  label: string;
  active: boolean;
  desc: boolean | "" | undefined;
  onClick: () => void;
  align?: "left" | "right";
}

export function SortHeader({
  label,
  active,
  desc,
  onClick,
  align = "left",
}: SortHeaderProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`group/sort inline-flex items-center gap-1 uppercase tracking-[0.04em] hover:text-foreground ${
        align === "right" ? "flex-row-reverse" : ""
      } ${active ? "text-foreground" : ""}`}
    >
      <span>{label}</span>
      {active ? (
        desc ? (
          <ChevronDown className="w-3 h-3" aria-hidden />
        ) : (
          <ChevronUp className="w-3 h-3" aria-hidden />
        )
      ) : (
        <ChevronsUpDown
          className="w-3 h-3 opacity-0 transition-opacity group-hover/sort:opacity-60"
          aria-hidden
        />
      )}
    </button>
  );
}
