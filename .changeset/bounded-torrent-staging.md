---
"comicarr": patch
---

Local qBittorrent imports now copy completed comic archives only while Comicarr processes a release. Duplicate and cancelled queue entries no longer leave full copies behind. Processing failures release the temporary files and keep the original torrent available for seeding.
