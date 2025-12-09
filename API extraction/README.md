# API extraction scripts

Utilities to pull geotagged photos and metadata within a bounding box.
Outputs are written to the `output/` folder in this directory (gitignored).

## Setup

```
pip install -r requirements.txt
```

## Secrets

Create a `secrets.json` file in this folder (gitignored) with your keys:
```
{
  "flickr_api_key": "YOUR_FLICKR_KEY",
  "foursquare_api_key": "YOUR_FOURSQUARE_KEY",
  "fsq_access_token": "YOUR_FSQ_DATASET_ACCESS_TOKEN"
}
```
Each script checks flags first, then environment variables, then `secrets.json`.

## Flickr

```
export FLICKR_API_KEY=YOUR_KEY
python flickr_bbox.py --bbox "-122.45,37.70,-122.35,37.80" --pages 2 --per-page 200
# Writes: output/flickr.json and output/flickr.geojson (override with --output/--geojson)
```

Flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat
- `--tags` comma-separated Flickr tags to filter
- `--pages` number of result pages to pull (default 1)
- `--per-page` photos per page (default 250)
- `--place-details` also resolve Flickr place metadata
- `--geojson` path to write a GeoJSON point layer (default: output/flickr.geojson)
- `--output` path to write the raw JSON (default: output/flickr.json)
- API key sources (priority): env `FLICKR_API_KEY`, then `secrets.json` (`flickr_api_key`).

## Wikimedia Commons

```
# Plug-and-play: default bbox matches the Flickr script (Lucerne area, slightly reduced), polite User-Agent set:
python wikimedia_commons_bbox.py
# Default pulls everything in the bbox (use --limit N only if you want to cap it).
# Writes: output/commons_<timestamp>.json and output/commons_<timestamp>.geojson (override with --output/--geojson)
# You can start with smaller tiles via --max-tile-deg (default 0.04) if areas are very dense.

# Override bbox if needed:
python wikimedia_commons_bbox.py --bbox "-122.45,37.70,-122.35,37.80" --limit 100
```

Flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default: matches Flickr bbox around Lucerne, slightly reduced)
- `--limit` max files to fetch (`0` = no limit, default 0 to fetch all)
- `--max-tile-deg` starting tile size in degrees (default 0.04; lower to avoid 500-result caps in dense areas)
- `--user-agent` optional custom User-Agent header (Wikimedia prefers a descriptive one)
- The script auto-tiles large bboxes to avoid Commons "Bounding box is too big" errors, recurses on big tiles, follows API continuations per tile, and prints tile progress.
- `--geojson` path to write a GeoJSON point layer (default: output/commons.geojson)
- `--output` path to write the raw JSON (default: output/commons.json)

## Foursquare Places (Places API v3)

1) Grab a free Places API key from https://location.foursquare.com/developer/ (FOURSQUARE_API_KEY).  
2) Run:
```
export FOURSQUARE_API_KEY=YOUR_KEY
python foursquare_places_bbox.py --bbox "-122.45,37.70,-122.35,37.80" --radius-m 400 --limit-per-call 50 --query cafe
# Writes: output/foursquare_<timestamp>.json and output/foursquare_<timestamp>.geojson
```

Flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default: Lucerne bbox used by other scripts)
- `--radius-m` search radius per grid point (default 400 m; smaller radius reduces risk of truncation)
- `--grid-step-m` spacing between grid points (default radius * 1.6)
- `--limit-per-call` max results per API call (Foursquare cap: 50)
- `--query` optional free-text filter; `--categories` accepts comma-separated category IDs
- `--max-results` overall cap (0 = no cap)
- `--fields` fields passed to the API (default includes geocodes/location for GeoJSON)
- API key sources (priority): `--api-key`, env `FOURSQUARE_API_KEY`, then `secrets.json` (`foursquare_api_key`).

Notes:
- Foursquare search returns up to `limit` results per call. If a tile is dense and returns the full limit, the script reports it as possibly truncated; shrink `--radius-m` or `--grid-step-m` and rerun for denser coverage.
- The “Places Premium (Sample)” dataset linked on their site usually requires filling out their form; this script targets the self-serve Places API which is available on the free tier.

## Foursquare OS Places dataset (Iceberg via DuckDB)

```
python foursquare_places_bbox.py
# Uses the shared (slightly reduced) Lucerne bbox and writes output/os_places_<timestamp>.csv
```
- Token sources (priority): env `FSQ_ACCESS_TOKEN`, then `secrets.json` (`fsq_access_token`).
- Requires DuckDB + Iceberg/httpfs extensions (auto-installed/loaded by the script).
