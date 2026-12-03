# Scraper test fixture provenance

All snapshots were captured on 2026-11-25 unless noted. Sensitive query
parameters and credentials are not stored here.

| Fixture | Real source | Notes |
| --- | --- | --- |
| `k3.xml` | https://web.archive.org/web/20240507103125id_/http://download.k3.de/OpenData/Open_Data_Veranstaltungen_von_k3_stadtfuehrungen_FMPXMLRESULT.xml | Archived 200 response (Wayback timestamp `20240507103125`). The live URL is now 404. Trimmed from the 66 MB original to the metadata, the April 2025 `PRODUCT`/`DATABASE` header, and four real rows: `45791` (English, filtered), `50211` (Hamburg, filtered), `50943` and `51370` (Münster/German). |
| `digitalhub_events.json` | https://www.digitalhub.ms/api/events?api_token=089d362b33ef053d7fcd241d823d27d1 | Public sample token from https://www.digitalhub.ms/api. Trimmed to the first four real events. |
| `peng_impro.ics` | https://www.yesticket.org/ical/peng-impro.ics | Live 200 response. Full calendar kept. |
| `datenportal_events.json` | Pending user-provided snapshot | `https://www.datenportal-muensterland.de/api/v1/events` returns 401 without Basic-auth credentials. The corresponding test is skipped until a real response is added. |

The original live URLs remain in the spider source code; these files are only
offline inputs for regression tests and should not be regenerated from synthetic
data without updating this file.
