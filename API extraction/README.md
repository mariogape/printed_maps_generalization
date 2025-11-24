# API extraction scripts

Utilities to pull geotagged photos and metadata within a bounding box.
Outputs are written to the `output/` folder in this directory (gitignored).

## Setup

```
pip install -r requirements.txt
```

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

## Wikimedia Commons

```
# Plug-and-play: default bbox ~15 km around Lucerne, polite User-Agent set:
python wikimedia_commons_bbox.py
# Writes: output/commons.json and output/commons.geojson (override with --output/--geojson)

# Override bbox if needed:
python wikimedia_commons_bbox.py --bbox "-122.45,37.70,-122.35,37.80" --limit 100
```

Flags:
- `--bbox` min_lon,min_lat,max_lon,max_lat (default: ~15 km around Lucerne)
- `--limit` max files to fetch (`0` = no limit, default 0)
- `--user-agent` optional custom User-Agent header (Wikimedia prefers a descriptive one)
- The script auto-tiles large bboxes to avoid Commons "Bounding box is too big" errors, recurses on big tiles, follows API continuations per tile, and prints tile progress.
- `--geojson` path to write a GeoJSON point layer (default: output/commons.geojson)
- `--output` path to write the raw JSON (default: output/commons.json)
