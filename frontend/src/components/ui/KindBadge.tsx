import { t } from "@lingui/core/macro";
import { Badge } from "@/components/ui/badge";

/** Unknown series kinds default to comic. */
export default function KindBadge({
  kind,
  className,
}: {
  kind?: string | null;
  className?: string;
}) {
  return (
    <Badge className={className}>
      {kind === "ebook" ? t`Ebook` : kind === "manga" ? t`Manga` : t`Comic`}
    </Badge>
  );
}
