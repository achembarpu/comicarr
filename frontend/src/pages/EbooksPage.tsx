import ImportEpubs from "@/components/ebooks/ImportEpubs";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { Link, useLocation } from "react-router-dom";
import { Plus, Settings, FolderInput } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import LibraryTabs from "@/components/series/LibraryTabs";
import PageShell from "@/components/layout/PageShell";
import PageHeader from "@/components/layout/PageHeader";
import EbookLibrary from "@/components/ebooks/EbookLibrary";
import { useLibrarySummary } from "@/hooks/useLibrarySummary";

export default function EbooksPage() {
  const { pathname } = useLocation();
  if (pathname === "/import/ebooks")
    return (
      <PageShell
        header={
          <PageHeader
            title={t`Import EPUB files`}
            actions={
              <Link
                className={buttonVariants({
                  variant: "outline",
                  size: "toolbar",
                })}
                to="/ebooks"
              >
                <Trans>Ebooks</Trans>
              </Link>
            }
          />
        }
      >
        <div className="px-4 md:px-8 pb-6">
          <ImportEpubs />
        </div>
      </PageShell>
    );
  if (pathname === "/wanted/ebooks")
    return (
      <PageShell scroll="own">
        <PageHeader
          title={t`Wanted ebooks`}
          actions={
            <Link
              className={buttonVariants({
                variant: "outline",
                size: "toolbar",
              })}
              to="/wanted"
            >
              <Trans>Wanted issues</Trans>
            </Link>
          }
        />
        <EbookLibrary scope="wanted" />
      </PageShell>
    );
  return <Library />;
}
function Library() {
  const summary = useLibrarySummary();
  return (
    <PageShell scroll="own">
      <PageHeader
        title={t`Library`}
        className="max-md:px-4 max-md:items-center"
        meta={<span className="max-md:hidden">{summary}</span>}
        actions={
          <>
            <Link
              className={buttonVariants({ variant: "ghost", size: "icon-sm" })}
              to="/settings?section=ebooks"
              title={t`Ebook settings`}
              aria-label={t`Ebook settings`}
            >
              <Settings />
            </Link>
            <Link
              className={buttonVariants({
                variant: "outline",
                size: "toolbar",
                className: "bg-surface-2",
              })}
              to="/import/ebooks"
              title={t`Import EPUB files`}
            >
              <FolderInput />
              <span className="max-md:sr-only">
                <Trans>Import EPUB files</Trans>
              </span>
            </Link>
            <Link
              className={buttonVariants({ size: "toolbar" })}
              to="/search?type=ebook"
            >
              <Plus />
              <Trans>Add ebook</Trans>
            </Link>
          </>
        }
      />
      <LibraryTabs />
      <EbookLibrary />
    </PageShell>
  );
}
