# Changelog

## Unreleased

**Fixed**

- Text that is only a number, `true` or `false` (a layer titled `2024`, a postcode `53211`, a keyword) is read back as text. GeoServer's JSON has it as a number, so `plan` showed the same change after every `apply`, and `import` failed or wrote files that don't validate.
- `import` leaves out a metadata link that has no URL, which its own files didn't validate with, and says so for a service's.
- On GeoServer 2.28, `plan` and `apply` work when the files give a workspace that isn't there yet `Settings` of its own. GeoServer answered with an error (HTTP 500).
- A layer's or group's metadata link can have any `standard`, as GeoServer takes any: `import` wrote files that didn't validate for one the list lacked, such as `Other`.

## 0.4.0

**Added**

- GeoServer 3.0.3's in-memory tile cache: `Settings` `global.memoryCache` turns it on and sets it up, and a layer's or group's `cache.memoryCached` puts its tiles in it. `import` writes both back. On an older GeoServer `plan` shows them as `!` and leaves them out.

## 0.3.1

**Fixed**

- GeoServer 3.0.3's default REST rule (`/**` for `GET`, `HEAD` and `OPTIONS`) is known as GeoServer's own. `apply --prune` removed it in a project that manages security, and `import --security` wrote it out as an `AccessRule` that didn't validate.
- An `AccessRule`'s `rest.methods` can have `OPTIONS`.
- A server that answers 503 with a long `Retry-After` is asked again after 30 seconds at most, not after as long as it says (an hour, for some).
- SLD 1.1 styles, as QGIS writes them, are sent to GeoServer as SLD 1.1.

## 0.3.0

A release for GeoServer installed on a server, whose files aren't on a `/data` volume.

**Upgrading from 0.2.0**

- Nothing to change: a Project without `geoserver.files` keeps file stores under `/data`, as before.

**Added**

- Project `geoserver.files`: the folder a Store's relative `path` is under, as GeoServer sees it. `/data` (the default), any folder (`/srv/gis`, `D:/GIS`), or `data`, relative to GeoServer's own data directory, as its web UI writes it (`file:data/...`). File blob stores follow it too.
- A Store's `path` can be absolute (`/mnt/share/roads.gpkg`, `D:/GIS Data/dem.tif`), and may have spaces.
- `import` writes file stores outside `/data` back: relative to `geoserver.files` when under it, else absolute. It used to leave them out.

**Fixed**

- A GeoPackage in GeoServer's data directory is given as `file:data/x.gpkg`: GeoServer doesn't find `data/x.gpkg` there.

**Testing**

- The standard GeoServer e2e jobs fall back to the last good run's copies of the extensions when a download server is down (build.geoserver.org was down for a day), and a half-downloaded extension zip is fetched again rather than resumed.

## 0.2.0

A release about running `apply` safely in production.

**Upgrading from 0.1.0**

- Each store with a login shows one `credentials: (not recorded yet)` change on its first `plan`. One `apply` records it.
- `plan` and `apply` exit 1, not 2, when the files are invalid or a Secret is missing. 2 now only means "there are changes".
- `apply --prune` stops before deleting more than 10 things; pass `--max-deletes N` to allow more.
- `apply` takes a lock in GeoServer's data directory (`configops/apply.lock`). A second apply exits 1 unless it is given `--lock-wait`.
- `apply` no longer recalculates a layer's bounds or reseeds its tiles on unrelated changes. Run `configops refresh` after loading new data.
- The example drift CronJob runs `plan --fail-on-unmanaged`.
- `docs/kubernetes/Dockerfile` builds from a configops version (`CONFIGOPS_VERSION`), not `latest`.

**Fixed**

- A layer with `enabled: false` was switched on by every apply.
- Access rules were applied after the layers they protect. They now come first, and are removed last.
- A layer with `attributes` could be served with every column while its list was being set.
- Materialized views, and tables the database login can't see, were never published.
- A layer whose table was briefly missing was taken out of its groups.
- Moving a layer to another store failed when a group held it.
- A store password changed in the Secret was never applied.
- `plan` printed WMS/WMTS header values, authentication keys, auth provider passwords, S3 access key IDs, and keys in store URLs.
- Raw tracebacks on database errors, unreadable files and non-JSON answers.

**Added**

- `plan --digest` and `apply --expect`, to apply exactly the plan that was reviewed.
- `plan --fail-on-unmanaged`, so a user, role or rule added in the web UI fails a drift check.
- `{ secret, key }` for passwords in auth provider and other security object configs.
- `validate` catches duplicate YAML keys, styles GeoServer couldn't parse, and a Store named after a schema configops already uses.
- `CONFIGOPS_TIMEOUT`, `CONFIGOPS_GEOSERVER_CLOUD`, `CONFIGOPS_DEBUG`, and `sslmode` in the database Secret.
- The image installs pinned, hash-checked dependencies; GitHub Actions are pinned to commit SHAs.

**Known limitations**

- `apply` is not a transaction: if it stops part-way, what it changed stays, and running it again finishes.
- A new layer is enabled for one request before configops switches it off; an `AccessRule` covers that moment.
- A store password changed in the web UI is not detected.
- The apply lock can, rarely, be taken by two applies started within the same half second.
