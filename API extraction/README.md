# API extraction scripts

Utilities to pull geotagged photos/places within a bounding box. Everything is plug-and-play with sensible defaults; outputs go to `output/` (gitignored).

## Prerequisites & setup
- Python 3.10+ recommended.
- Install deps:
  ```
  pip install -r requirements.txt
  ```
- Working directory: `API extraction/`.

## Secrets (API keys/tokens)
Store keys in `API extraction/secrets.json` (gitignored). Example schema:
```
{
  "flickr_api_key": "YOUR_FLICKR_KEY",
  "foursquare_api_key": "YOUR_FOURSQUARE_KEY",
  "google_places_api_key": "YOUR_GOOGLE_PLACES_KEY",
  "fsq_access_token": "YOUR_FSQ_DATASET_ACCESS_TOKEN"
}
```
Key lookup order per script: CLI flag (if supported) → env var → `secrets.json`. Keep real keys out of commits.

Where to get keys:
- Flickr: https://www.flickr.com/services/api/misc.api_keys.html
- Google Places API (Nearby Search): enable Places API + billing in Google Cloud, create an API key.
- Foursquare Places (self-serve Places API v3): https://location.foursquare.com/developer/ (not used by scripts here, but key field kept).
- Foursquare OS Places (Iceberg token): from your Foursquare Data/OS Places access (FSQ_ACCESS_TOKEN).

## Script overview
- `flickr_bbox.py`: Flickr photo search within a bbox; optional place metadata; writes JSON + GeoJSON.
- `wikimedia_commons_bbox.py`: Wikimedia Commons files in a bbox with auto-tiling; writes JSON + GeoJSON.
- `foursquare_places_bbox.py`: Foursquare OS Places via DuckDB/Iceberg; writes CSV.
- `google_places_api.py`: Google Places Nearby Search; single point or bbox grid with paging, dedupe, popularity sort; writes CSV.

---

## Flickr (`flickr_bbox.py`)
How it works: calls `flickr.photos.search` over a bbox, paginates until limit, optionally fetches place details, normalizes to JSON and GeoJSON.

Run (default Lucerne bbox, outputs timestamped):
```
export FLICKR_API_KEY=YOUR_KEY   # or set in secrets.json
python flickr_bbox.py
```
Common flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default Lucerne)
- `--tags` comma-separated tags to filter
- `--pages` max pages (default all)
- `--per-page` photos per page (default 250)
- `--place-details` include Flickr place metadata
- `--geojson` path for GeoJSON (default: output/flickr_<ts>.geojson)
- `--output` path for raw JSON (default: output/flickr_<ts>.json)
Key sources: env `FLICKR_API_KEY` → `secrets.json` (`flickr_api_key`).

## Wikimedia Commons (`wikimedia_commons_bbox.py`)
How it works: tiles the bbox to respect Commons limits, follows continuations, retries busy/backoff, normalizes pages, outputs JSON + GeoJSON.

Run (default Lucerne bbox):
```
python wikimedia_commons_bbox.py
```
Common flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default Lucerne)
- `--limit` cap items (`0` = no cap, default 0)
- `--max-tile-deg` starting tile size (default 0.04 deg)
- `--user-agent` custom UA (Commons prefers descriptive UA)
- `--geojson` path (default: output/commons_<ts>.geojson)
- `--output` path (default: output/commons_<ts>.json)
No credentials required.

## Foursquare OS Places via DuckDB/Iceberg (`foursquare_places_bbox.py`)
How it works: connects to the OS Places Iceberg catalog via DuckDB, filters by bbox, writes CSV.

Run (default Lucerne bbox):
```
export FSQ_ACCESS_TOKEN=YOUR_TOKEN   # or set in secrets.json
python foursquare_places_bbox.py
```
Notes:
- Bbox is fixed in the script (Lucerne); adjust `BBOX` constant if needed.
- Requires DuckDB extensions httpfs + iceberg (auto-installed/loaded).
Token sources: env `FSQ_ACCESS_TOKEN` → `secrets.json` (`fsq_access_token`).

## Google Places Nearby Search v1 (`google_places_api.py`)
How it works:
- Default mode: grid over bbox (Lucerne) with circle queries.
- Grid spacing: `grid_step_m` (default radius * 1.4); converts to degrees and lays a rectangular lattice of centers.
- Each grid point: Nearby Search with `radius_m`, paging up to `--pages` (20 results/page cap).
- Deduplication: by `place_id` (fallback name+coords), keeping the highest `user_rating_count` then `rating`.
- Sorting: by popularity (user_rating_count, then rating). Optional `--top-n` to keep only the top unique places.
- Outputs CSV with `place_id,name,lat,lng,rating,user_rating_count,address`.

Run with defaults (grid over Lucerne, churches, radius 1200 m):
```
export GOOGLE_PLACES_API_KEY=YOUR_KEY   # or set in secrets.json
python google_places_api.py
```
Examples:
- Grid (default bbox): `python google_places_api.py --pages 3 --top-n 20`
- Single point: `python google_places_api.py --no-bbox --lat 47.0505 --lng 8.30635 --radius-m 1200 --pages 2`

Key flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default Lucerne grid); `--no-bbox` to use a single point with `--lat/--lng`
- `--radius-m` search radius (<= 50000); default 1200
- `--grid-step-m` grid spacing (default radius * 1.4) when using bbox
- `--type` place type (includedTypes), default `church`
- `--max-results` per page (1–20), `--pages` per grid point (API typically tops at ~60 per point)
- `--rank` POPULARITY|DISTANCE
- `--top-n` keep only top N unique places after dedupe (0 = keep all)
- `--sleep-s` pause between grid calls
- `--output` custom CSV path (default: output/google_places_<mode>_<ts>.csv)
Key sources: `--api-key` → env `GOOGLE_PLACES_API_KEY` → `secrets.json` (`google_places_api_key`).
Windows/PowerShell: quote the path due to spaces, e.g. `python "API extraction/google_places_api.py"`.

## Outputs
All outputs land in `API extraction/output/` (created automatically). Filenames include timestamps to avoid clobbering.

## Troubleshooting
- Missing keys: ensure `secrets.json` matches the schema or set env vars.
- Google paging stuck at 20: Places caps 20 per page; increase `--pages` and ensure `radius-m`/`grid-step-m` cover the area; dense overlap still dedupes to unique places.
- Commons “too big” errors: lower `--max-tile-deg`.
- Foursquare OS Places: ensure DuckDB can install/load extensions (internet access required).
