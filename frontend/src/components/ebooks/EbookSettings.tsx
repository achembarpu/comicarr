import { Checkbox } from "@/components/ui/checkbox";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api";
import { Button } from "@/components/ui/button";
import ErrorDisplay from "@/components/ui/ErrorDisplay";
import { Input } from "@/components/ui/input";
const API = "/api/ebooks";
const BOOKS = ["ebooks"];
interface Settings {
  root: string;
  download_root: string;
  categories: string;
  descriptor_hosts?: string;
  torrent_first: boolean;
  usenet: boolean;
  automatic: boolean;
}

export default function EbookSettings() {
  const settings = useQuery({
    queryKey: ["ebook-settings"],
    queryFn: () => apiRequest<Settings>("GET", API + "/settings"),
  });
  if (settings.error)
    return (
      <ErrorDisplay
        error={settings.error}
        onRetry={() => void settings.refetch()}
        isRetrying={settings.isFetching}
      />
    );
  if (!settings.data)
    return (
      <p role="status">
        <Trans>Loading ebook settings…</Trans>
      </p>
    );
  return <SettingsForm initial={settings.data} />;
}

function SettingsForm({ initial }: { initial: Settings }) {
  const cache = useQueryClient();
  const [values, setValues] = useState(initial);
  const save = useMutation({
    mutationFn: () => apiRequest<Settings>("PUT", API + "/settings", values),
    onSuccess: (next) => {
      setValues(next);
      cache.setQueryData(["ebook-settings"], next);
      void cache.invalidateQueries({ queryKey: BOOKS });
    },
  });
  return (
    <form
      className="max-w-xl space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <h2 className="text-lg font-semibold">
        <Trans>Ebooks</Trans>
      </h2>
      <p className="text-sm text-muted-foreground">
        <Trans>
          Ebooks use the Prowlarr, qBittorrent and SABnzbd connections in
          Comicarr settings.
        </Trans>
      </p>
      {(
        [
          ["root", t`Ebook library directory`],
          ["download_root", t`Completed download directory`],
          ["categories", t`Prowlarr ebook categories`],
          ["descriptor_hosts", t`Trusted descriptor hosts`],
        ] as const
      ).map(([field, label]) => (
        <label key={field} className="block space-y-1 text-sm">
          {label}
          <Input
            value={values[field] ?? ""}
            required={field === "categories"}
            onChange={(event) =>
              setValues({ ...values, [field]: event.target.value })
            }
          />
        </label>
      ))}
      {(
        [
          ["torrent_first", t`Prefer torrents`],
          ["usenet", t`Enable Usenet downloads`],
          ["automatic", t`Automatically search monitored wanted ebooks`],
        ] as const
      ).map(([field, label]) => (
        <label key={field} className="flex items-center gap-2 text-sm">
          <Checkbox
            checked={values[field]}
            onCheckedChange={(checked) =>
              setValues({ ...values, [field]: checked })
            }
          />
          {label}
        </label>
      ))}
      <Button type="submit" disabled={save.isPending}>
        <Trans>Save settings</Trans>
      </Button>
      {save.isSuccess && (
        <p role="status">
          <Trans>Ebook settings saved.</Trans>
        </p>
      )}
      {save.error && <ErrorDisplay error={save.error} />}
    </form>
  );
}
