# EPUB library

Open **Library → Ebooks → Add ebook** or select **Ebooks** in the main
search results. Enter a title, author or ISBN. The book button in the sidebar
search goes straight to ebook results. Use **⌘K** or **Ctrl+K** to find a
book in your library or start an Open Library search.

Choose **Add** to review editions. An ISBN search preselects the matching
edition. You can also request any matching edition. New requests start
monitored and wanted.

Use **Grid** or **List** in the library. Filter by title, author, ISBN,
status or monitoring. Select rows to pause or resume monitoring together.
Open a title to manage the book or download its EPUB. **Wanted → Ebooks**
shows wanted requests. **Activity → Ebooks** shows tracked downloads,
including those that need review.

A book marked wanted and monitored is eligible for automatic search when that
setting is enabled. Changing either flag leaves an existing download tracked.

## Configure an isolated library

1. Create dedicated ebook library and completed-download directories. Both
   must be visible to Comicarr as absolute paths. Give Comicarr write access to
   the library and read access to completed downloads. Keep both directories
   separate from one another and from existing comic and manga roots. Comicarr
   publishes within the library using a hard link or the filesystem's atomic
   no-replace rename. An isolated ARM64 container on the Mac mini's exFAT
   mount returned `ENOTSUP` for hard links and supported exclusive rename for
   both vacant and occupied destinations.
2. Save the existing Prowlarr URL and API key in Comicarr and enable Prowlarr.
   Enable book indexers in Prowlarr. The ebook search uses the aggregate
   Newznab/Torznab-backed Prowlarr API and its own categories, defaulting to
   Books/Ebook `7020`. Set comma-separated category IDs in **Ebook settings**
   if an indexer uses a different book category.
3. Save the qBittorrent and SABnzbd connections in Comicarr. Create the
   `comicarr-ebooks` category in each client you use. Route both categories to
   separate subdirectories of the ebook completed-download directory. Use
   identical absolute completed paths in the client and Comicarr containers.
   Give the SABnzbd category unpacking and its own job subdirectories. Disable
   a processing script for the ebook category and retain completed SAB history
   until Comicarr imports the book. Keep qBittorrent downloads available through
   the import and apply the indexer's seeding policy in qBittorrent.
4. Save the library directory, completed-download directory and acquisition
   preferences in **Settings → Ebooks**. Try **Search releases**
   for a test request before enabling automatic search. **Find and download**
   submits the first eligible match in protocol preference order. With torrents
   preferred and Usenet enabled, the search tries Usenet when it cannot submit
   a viable seeded torrent. Known torrent hashes are deduplicated across
   indexers. A release with an ambiguous title, format or edition is available
   for manual review. An unconfirmed submission stays tracked so a response
   timeout cannot start a second job. A client-reported failure or an invalid
   download needs review before another grab.
5. For a local file, open **Import an EPUB** on its request. For a
   client download, use **Check download** or let the scheduled sweep check it
   every three minutes. The sweep checks up to four due downloads and up to
   three wanted requests. Each wanted request is searched again after 12 hours. Toggling **Wanted** back on
   resets the search delay.

Automatic grabs require an EPUB label and a confident title and author match
or the selected ISBN. Imports validate the ZIP, EPUB package, reading order,
checksums and book identity. A conflicting embedded ISBN fails when an edition
is selected. If the file supplies no ISBN, Comicarr checks title and author.
EPUBs with encrypted or obfuscated resources require a supported unencrypted
copy. The import limit is 100 MiB compressed and 512 MiB expanded. Client
import requires exactly one matching EPUB. Comicarr copies it into
`<library>/<Open Library work ID>.epub` and verifies the copy before it records
the import. It leaves the source available for seeding or retention. Use the
interface or OPDS to download a title-named copy.

## Recover an import

- If the completed path is inaccessible, fix the shared mount and use
  **Check download**. Transient mount or client errors are retried after
  30 minutes. The client must report a path inside the completed root.
- A failed download, corrupt EPUB or job missing from the client for 15 minutes
  goes to **Needs review**. Use **Check download** to retry after fixing the
  cause, or clear tracking after inspecting the client.
- If the job contains several matching EPUBs, choose one in the UI with
  **Import an EPUB**. A successful manual import clears local job tracking.
- If the client acknowledged a job after Comicarr lost its response,
  reconciliation can recover the same qBittorrent hash and job tag or the
  same SABnzbd identifier or exact job name in category history.
- If Comicarr stopped after installing a verified file, retry the same import.
  Byte-identical files can be adopted on retry. A different existing file is
  kept and the book reports the conflict. If an abrupt process exit left a
  hidden `.OL…-….part` file, remove it when Comicarr's ebook imports are idle.
- **Clear tracking** is for a failed or abandoned job after you inspect it in
  the client. Check the original job before starting another download.
- After restoring a missing library file, reimport the same EPUB to verify it.
  To request a replacement from the indexers, turn **Wanted** back on.

## Add the catalog to XPoint

Enable OPDS in Comicarr, set an OPDS username and password, and add
`https://<comicarr-host>/opds/` to the reader. Include the configured HTTP root
prefix if you use one. Open **Ebooks** in the catalog or enter the direct feed
at `/opds/ebooks`. Imported books have same-origin EPUB links ending in
`.epub`, served as `application/epub+zip` with Basic authentication.
The catalog and book downloads use the same credentials. The EPUB endpoint
supports HEAD and byte ranges.

To qualify a Picco installation, use a test book and a reader-reachable HTTPS
endpoint. Open the catalog, select **Ebooks**, download the test book and open
its first chapter on the device. Source-level verification used the
`dev/picco` OPDS client and Free-Ink SDK from XPoint commit `813694f6`. The
host client consumed Comicarr's Atom responses, selected the EPUB link and
carried Basic credentials to the same-origin download. The physical reader
and deployment remain separate verification steps.

## Run the local checks

From the checkout, run `uv sync --extra dev` and install the locked npm
dependencies at the repository root and in `frontend/`. Run:

```sh
uv run pytest tests/integration/test_ebooks.py tests/integration/test_opds_reader_apps.py
npm run lint
npm --prefix frontend run typecheck
npm --prefix frontend run test:run
npm --prefix frontend run build
```

The ebook tests create isolated SQLite databases and synthetic EPUBs and mock
Open Library, Prowlarr, qBittorrent and SABnzbd. They exercise acquisition,
validation, download recovery, OPDS authentication, and delivery through the
registered application routes.

[Open Library Search API](https://openlibrary.org/dev/docs/api/search)

[SABnzbd API reference](https://sabnzbd.org/wiki/advanced/api)

## Bring EPUB files into Comicarr

Open **Library → Ebooks → Import EPUB files**, choose up to 12 files, and
review the embedded metadata and proposed matches. Select the rows to copy
and choose **Import selected EPUBs**. If an EPUB supplies no reliable match,
Comicarr creates a local book from the title, authors and identifiers in the
file. This works with Open Library offline. To use an Open Library record,
request the work first, then preview the EPUB again and select the match.

Re-uploading byte-identical content returns the existing book. A different
file cannot replace an attached EPUB. Review the match or explicitly keep
the file as a separate book. If the bytes change after preview, preview the
new file before importing. The workflow accepts ordinary EPUB uploads and
keeps the original files untouched. A previous library does not need to be
mounted in Comicarr. Compare the downloaded EPUBs against the originals
before retiring that library.

## Maintain the library

Use **Add ebook → Create a local request** when a title is missing from Open
Library. A title, author and optional ISBN are enough to track it. Use
**Edit metadata** to correct its catalogue title, authors, language,
description or edition. These edits preserve the original EPUB bytes.

Comicarr takes its cover from the EPUB when one is present. Use
**Replace cover** to upload artwork or **Restore embedded cover** to clear
the replacement and read the artwork from the EPUB again. OPDS clients can
browse the same covers and search the ebook catalogue by title, author or
identifier.

**Remove book** clears its catalogue entry and preserves any managed EPUB
under `.removed/` in the ebook library. The recovery path appears after the
operation. To restore it, select a copy of that EPUB with **Import EPUB files**.
Finish or clear any active download before removing or editing a book.

## Trusted descriptor hosts

Prowlarr requires direct descriptor delivery for Usenet indexers that support
its Redirect option. In **Ebook settings**, set **Trusted descriptor hosts**
(`descriptor_hosts` in the API) to the exact comma-separated HTTPS hostnames
used to serve those NZBs or torrent descriptors. Use names only, with no
scheme, port, wildcard, or API key. Comicarr checks that a trusted name
resolves to public IP addresses, connects to a checked address using the
original TLS hostname, and fetches at most 5 MiB. It sends no Comicarr or
Prowlarr authentication headers to the provider and rejects further HTTP
redirects from the provider. Allow outbound HTTPS to the listed hosts if
Comicarr runs behind an egress policy.

[Prowlarr indexer validation](https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Indexers/IndexerController.cs) · [Servarr indexer settings](https://wiki.servarr.com/prowlarr/indexers)
