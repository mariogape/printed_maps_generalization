#!/usr/bin/env python3
"""
Fetch Wikimedia Commons files with coordinates inside a bounding box.

Usage:
  python wikimedia_commons_bbox.py --limit 100
  # Uses default bbox aligned with the Flickr script (Lucerne area, slightly reduced). Override with --bbox if needed.
  python wikimedia_commons_bbox.py --bbox "8.11,46.92,8.51,47.18" --limit 100
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
BBOX = (7.82, 46.72, 8.80, 47.38)  # Align with current Flickr bbox (slightly reduced Lucerne bbox)
DEFAULT_USER_AGENT = "commons-bbox-script/0.1 (https://github.com/printed_maps_generalization)"
DEFAULT_LIMIT = 0  # 0 = no cap; fetch everything inside the bbox by default
MAX_TILE_DEG = 0.04  # starting tile width/height in degrees; can be overridden via CLI
MIN_TILE_DEG = 0.005  # smallest tile size before giving up on a "toobig" tile (smaller to reduce truncation)
MAX_RETRIES = 3
RETRY_DELAY = 2.0
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
GGS_REQUEST_LIMIT = 500  # per-request cap (API will clamp to 50 for non-bot users)


def parse_bbox(raw: str) -> Tuple[float, float, float, float]:
    parts = raw.split(",")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("bbox must be min_lon,min_lat,max_lon,max_lat")
    try:
        min_lon, min_lat, max_lon, max_lat = [float(x) for x in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("bbox must be numeric") from exc
    if not (-180 <= min_lon <= 180 and -180 <= max_lon <= 180):
        raise argparse.ArgumentTypeError("longitude must be between -180 and 180")
    if not (-90 <= min_lat <= 90 and -90 <= max_lat <= 90):
        raise argparse.ArgumentTypeError("latitude must be between -90 and 90")
    if min_lon >= max_lon or min_lat >= max_lat:
        raise argparse.ArgumentTypeError("bbox must be ordered as min_lon,min_lat,max_lon,max_lat")
    return min_lon, min_lat, max_lon, max_lat


def simplify_extmetadata(extmetadata: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    simplified: Dict[str, str] = {}
    for key, value in extmetadata.items():
        if isinstance(value, dict) and "value" in value:
            simplified[key] = value.get("value")
        else:
            simplified[key] = str(value)
    return simplified


def normalize_page(page: Dict[str, object]) -> Dict[str, object]:
    coords = page.get("coordinates", [])
    coord = coords[0] if coords else {}
    imageinfo = page.get("imageinfo", [{}])
    info = imageinfo[0] if imageinfo else {}
    extmetadata_raw = info.get("extmetadata") or {}
    extmetadata = simplify_extmetadata(extmetadata_raw)
    categories = [cat.get("title") for cat in page.get("categories", []) if cat.get("title")]
    datetaken = (
        extmetadata.get("DateTimeOriginal")
        or extmetadata.get("DateTime")
        or extmetadata.get("DateTimeDigitized")
        or info.get("timestamp")
    )
    return {
        "pageid": page.get("pageid"),
        "title": page.get("title"),
        "latitude": coord.get("lat"),
        "longitude": coord.get("lon"),
        "dim": coord.get("dim"),
        "globe": coord.get("globe"),
        "categories": categories,
        "datetaken": datetaken,
        "image": {
            "url": info.get("url"),
            "descriptionurl": info.get("descriptionurl"),
            "mime": info.get("mime"),
            "timestamp": info.get("timestamp"),
            "user": info.get("user"),
        },
        "extmetadata": extmetadata,
    }


def to_geojson(files: List[Dict[str, object]], bbox: Tuple[float, float, float, float]) -> Dict[str, object]:
    features: List[Dict[str, object]] = []
    for f in files:
        lat = f.get("latitude")
        lon = f.get("longitude")
        if lat is None or lon is None:
            continue
        props = {k: v for k, v in f.items() if k not in ("latitude", "longitude")}
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )
    return {"type": "FeatureCollection", "bbox": bbox, "features": features}


def tile_bbox(bbox: Tuple[float, float, float, float], max_deg: float) -> List[Tuple[float, float, float, float]]:
    """Split bbox into smaller tiles no larger than max_deg in width/height."""
    min_lon, min_lat, max_lon, max_lat = bbox
    lon_span = max_lon - min_lon
    lat_span = max_lat - min_lat
    lon_steps = max(1, int((lon_span + max_deg - 1e-12) // max_deg) + 1)
    lat_steps = max(1, int((lat_span + max_deg - 1e-12) // max_deg) + 1)
    lon_step = lon_span / lon_steps
    lat_step = lat_span / lat_steps
    tiles: List[Tuple[float, float, float, float]] = []
    for i in range(lat_steps):
        for j in range(lon_steps):
            tile_min_lon = min_lon + j * lon_step
            tile_max_lon = min(tile_min_lon + lon_step, max_lon)
            tile_min_lat = min_lat + i * lat_step
            tile_max_lat = min(tile_min_lat + lat_step, max_lat)
            tiles.append((tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat))
    return tiles


def subdivide_tile(tile: Tuple[float, float, float, float]) -> List[Tuple[float, float, float, float]]:
    min_lon, min_lat, max_lon, max_lat = tile
    mid_lon = (min_lon + max_lon) / 2
    mid_lat = (min_lat + max_lat) / 2
    return [
        (min_lon, min_lat, mid_lon, mid_lat),
        (mid_lon, min_lat, max_lon, mid_lat),
        (min_lon, mid_lat, mid_lon, max_lat),
        (mid_lon, mid_lat, max_lon, max_lat),
    ]


def fetch_tile(
    bbox: Tuple[float, float, float, float],
    limit: Optional[int],
    user_agent: str,
) -> Tuple[List[Dict[str, object]], bool]:
    min_lon, min_lat, max_lon, max_lat = bbox
    ggsbbox = f"{max_lat}|{min_lon}|{min_lat}|{max_lon}"
    params = {
        "action": "query",
        "format": "json",
        "generator": "geosearch",
        "ggsbbox": ggsbbox,
        "ggsnamespace": 6,
        "ggslimit": GGS_REQUEST_LIMIT,
        "prop": "imageinfo|coordinates|categories",
        "iiprop": "timestamp|user|url|mime|extmetadata|size",
        "iilimit": 1,
        "cllimit": 50,
        "colimit": 50,
    }
    collected: List[Dict[str, object]] = []
    cont: Dict[str, str] = {}
    saw_continue = False
    truncated = False

    while limit is None or len(collected) < limit:
        batch_params = dict(params, **cont)
        if limit is not None:
            batch_params["ggslimit"] = min(GGS_REQUEST_LIMIT, limit - len(collected))
        data: Optional[Dict[str, object]] = None
        for attempt in range(MAX_RETRIES):
            try:
                resp = requests.get(
                    COMMONS_API,
                    params=batch_params,
                    timeout=30,
                    headers={"User-Agent": user_agent},
                )
                resp.raise_for_status()
                data = resp.json()
            except requests.exceptions.ReadTimeout:
                if attempt < MAX_RETRIES - 1:
                    print(
                        f"Read timeout on tile {bbox}, attempt {attempt + 1}/{MAX_RETRIES}; retrying...",
                        flush=True,
                    )
                    time.sleep(RETRY_DELAY * (attempt + 1))
                    continue
                raise

            if "error" in data:
                code = data["error"].get("code")
                if code == "toobig":
                    raise ValueError("bbox tile too big for Commons API")
                if code in {"cirrussearch-too-busy-error", "cirrussearch-backend-error"}:
                    if attempt < MAX_RETRIES - 1:
                        print(
                            f"API backend busy for tile {bbox} ({code}), attempt {attempt + 1}/{MAX_RETRIES}; retrying...",
                            flush=True,
                        )
                        time.sleep(RETRY_DELAY * (attempt + 1))
                        continue
                    print(
                        f"API backend still failing for tile {bbox} ({code}); subdividing...",
                        flush=True,
                    )
                    raise ValueError("backend busy, retry smaller tile")
                raise RuntimeError(data["error"])
            break

        if data is None:
            raise RuntimeError(f"Failed to fetch tile {bbox} after {MAX_RETRIES} attempts")
        pages = data.get("query", {}).get("pages", {})
        for page in pages.values():
            collected.append(normalize_page(page))
            if limit is not None and len(collected) >= limit:
                break
        if "continue" not in data:
            break
        saw_continue = True
        cont = data["continue"]

    # If we hit the per-request cap without any continuation token, assume truncation and force subdivision.
    if (
        limit is None
        and not saw_continue
        and len(collected) >= GGS_REQUEST_LIMIT
        and (max_lon - min_lon) > MIN_TILE_DEG
        and (max_lat - min_lat) > MIN_TILE_DEG
    ):
        print(
            f"Tile likely truncated at {GGS_REQUEST_LIMIT} results; subdividing {bbox}",
            flush=True,
        )
        truncated = True

    return collected, truncated


def fetch_commons(
    bbox: Tuple[float, float, float, float],
    limit: Optional[int],
    user_agent: str,
    max_tile_deg: float,
) -> Dict[str, object]:
    collected: List[Dict[str, object]] = []
    seen_pageids: set[int] = set()
    tiles = tile_bbox(bbox, max_tile_deg)
    stack: List[Tuple[float, float, float, float]] = list(tiles)

    while stack and (limit is None or len(collected) < limit):
        tile = stack.pop()
        remaining: Optional[int] = None if limit is None else limit - len(collected)
        before_tile = len(collected)
        try:
            batch, truncated = fetch_tile(tile, remaining, user_agent=user_agent)
        except ValueError:
            # Tile still too big; subdivide until below MIN_TILE_DEG or success.
            min_lon, min_lat, max_lon, max_lat = tile
            if (max_lon - min_lon) <= MIN_TILE_DEG and (max_lat - min_lat) <= MIN_TILE_DEG:
                print(
                    f"Skipping tile {tile} (too big and at min size); collected {len(collected)} so far",
                    flush=True,
                )
                continue
            stack.extend(subdivide_tile(tile))
            continue

        if truncated:
            min_lon, min_lat, max_lon, max_lat = tile
            if (max_lon - min_lon) <= MIN_TILE_DEG and (max_lat - min_lat) <= MIN_TILE_DEG:
                print(
                    f"Tile likely truncated at cap and already at min size; keeping {len(batch)} results (tile={tile})",
                    flush=True,
                )
            else:
                stack.extend(subdivide_tile(tile))
                continue

        for page in batch:
            pid = page.get("pageid")
            if pid is not None and pid in seen_pageids:
                continue
            if pid is not None:
                seen_pageids.add(pid)
            collected.append(page)
            if limit is not None and len(collected) >= limit:
                break
        added = len(collected) - before_tile
        print(
            f"Tile done: +{added} new (tile={tile}), total={len(collected)}, tiles remaining={len(stack)}",
            flush=True,
        )

    return {"bbox": bbox, "count": len(collected), "files": collected}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pull Wikimedia Commons files with coordinates inside a bounding box."
    )
    parser.add_argument(
        "--bbox",
        type=parse_bbox,
        default=BBOX,
        help="min_lon,min_lat,max_lon,max_lat (default: matches Flickr bbox around Lucerne)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Max number of files to return (0 = no limit; default: {DEFAULT_LIMIT} = fetch all).",
    )
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="Custom User-Agent header for the request (default set).",
    )
    parser.add_argument(
        "--max-tile-deg",
        type=float,
        default=MAX_TILE_DEG,
        help=(
            "Starting tile size in degrees; smaller values start with finer tiles to avoid 500-result caps "
            f"(default: {MAX_TILE_DEG})."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_DIR / f"commons_{RUN_TIMESTAMP}.json",
        help="Path to write JSON output (default: output/commons_<timestamp>.json).",
    )
    parser.add_argument(
        "--geojson",
        type=Path,
        default=OUTPUT_DIR / f"commons_{RUN_TIMESTAMP}.geojson",
        help="Path to write GeoJSON point layer (default: output/commons_<timestamp>.geojson).",
    )

    args = parser.parse_args()
    if args.limit < 0:
        sys.exit("limit must be >= 0")
    if args.max_tile_deg <= 0:
        sys.exit("max-tile-deg must be > 0")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.geojson:
        args.geojson.parent.mkdir(parents=True, exist_ok=True)

    limit_val: Optional[int] = None if args.limit == 0 else args.limit
    result = fetch_commons(
        bbox=args.bbox,
        limit=limit_val,
        user_agent=args.user_agent,
        max_tile_deg=args.max_tile_deg,
    )

    if args.geojson:
        geojson = to_geojson(result["files"], bbox=args.bbox)
        with open(args.geojson, "w", encoding="utf-8") as fh:
            json.dump(geojson, fh, indent=2)
        print(f"Wrote {len(geojson['features'])} features to {args.geojson}")

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"Wrote {len(result['files'])} files to {args.output}")
    else:
        json.dump(result, sys.stdout, indent=2)


if __name__ == "__main__":
    main()
