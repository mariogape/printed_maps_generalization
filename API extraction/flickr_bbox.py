#!/usr/bin/env python3
"""
Fetch Flickr photos and optional place details within a bounding box.

Usage:
  python flickr_bbox.py
Configuration:
  Adjust the constants below (BBOX, TAGS, MAX_PAGES, PER_PAGE, PLACE_DETAILS, OUTPUT_PATH, GEOJSON_PATH).
Environment (optional):
  FLICKR_API_KEY may be set; the script also looks for flickr_api_key in secrets.json.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

FLICKR_ENDPOINT = "https://api.flickr.com/services/rest/"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
SECRETS_FILE = Path(__file__).resolve().parent / "secrets.json"
RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

# Script configuration (edit as needed)
BBOX: Tuple[float, float, float, float] = (
    7.82,
    46.72,
    8.80,
    47.38,
)  # Lucerne-area bbox (slightly reduced)
TAGS: List[str] | str = []  # e.g. ["map", "historic"] or "map,historic"
MAX_PAGES: Optional[int] = None  # None = fetch all pages available
PER_PAGE = 500
PLACE_DETAILS = True
OUTPUT_PATH = OUTPUT_DIR / f"flickr_{RUN_TIMESTAMP}.json"
GEOJSON_PATH = OUTPUT_DIR / f"flickr_{RUN_TIMESTAMP}.geojson"


def load_secret(name: str) -> Optional[str]:
    if not SECRETS_FILE.exists():
        return None
    try:
        with open(SECRETS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        value = data.get(name)
        if isinstance(value, str):
            return value.strip()
    except json.JSONDecodeError:
        print(f"Warning: could not parse {SECRETS_FILE}", file=sys.stderr)
    return None


def validate_bbox(bbox: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    min_lon, min_lat, max_lon, max_lat = bbox
    if not (-180 <= min_lon <= 180 and -180 <= max_lon <= 180):
        raise ValueError("longitude must be between -180 and 180")
    if not (-90 <= min_lat <= 90 and -90 <= max_lat <= 90):
        raise ValueError("latitude must be between -90 and 90")
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError("bbox must be ordered as min_lon,min_lat,max_lon,max_lat")
    return bbox


def normalize_tags(raw_tags: List[str] | str) -> List[str]:
    if isinstance(raw_tags, str):
        parts = raw_tags.split(",")
    else:
        parts = list(raw_tags)
    return [t.strip() for t in parts if t and t.strip()]


def choose_url(photo: Dict[str, str]) -> str | None:
    for key in ("url_o", "url_l", "url_c", "url_m", "url_s"):
        url = photo.get(key)
        if url:
            return url
    return None


def normalize_photo(photo: Dict[str, str]) -> Dict[str, object]:
    tags = photo.get("tags", "")
    tag_list = tags.split() if tags else []
    lat = float(photo["latitude"]) if photo.get("latitude") else None
    lon = float(photo["longitude"]) if photo.get("longitude") else None
    return {
        "id": photo.get("id"),
        "title": photo.get("title"),
        "owner": photo.get("owner"),
        "ownername": photo.get("ownername"),
        "datetaken": photo.get("datetaken"),
        "tags": tag_list,
        "latitude": lat,
        "longitude": lon,
        "place_id": photo.get("place_id"),
        "woeid": photo.get("woeid"),
        "accuracy": photo.get("accuracy"),
        "license": photo.get("license"),
        "page_url": f"https://www.flickr.com/photos/{photo.get('owner')}/{photo.get('id')}",
        "image_url": choose_url(photo),
    }


def fetch_places(api_key: str, place_ids: Iterable[str]) -> Dict[str, Dict[str, object]]:
    """Fetch place metadata for the provided place_ids."""
    info: Dict[str, Dict[str, object]] = {}
    for place_id in place_ids:
        params = {
            "method": "flickr.places.getInfo",
            "api_key": api_key,
            "place_id": place_id,
            "format": "json",
            "nojsoncallback": 1,
        }
        resp = requests.get(FLICKR_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if data.get("stat") != "ok" or "place" not in data:
            continue
        place = data["place"]
        lat = float(place["latitude"]) if place.get("latitude") else None
        lon = float(place["longitude"]) if place.get("longitude") else None
        info[place_id] = {
            "place_id": place.get("place_id"),
            "woeid": place.get("woeid"),
            "name": place.get("name"),
            "timezone": place.get("timezone"),
            "latitude": lat,
            "longitude": lon,
            "place_url": place.get("place_url"),
        }
    return info


def fetch_photos(
    api_key: str,
    bbox: Tuple[float, float, float, float],
    tags: List[str],
    max_pages: Optional[int],
    per_page: int,
    place_details: bool,
) -> Dict[str, object]:
    min_lon, min_lat, max_lon, max_lat = bbox
    photos: List[Dict[str, object]] = []
    extras = (
        "geo,date_taken,owner_name,place_url,place_id,url_o,url_l,url_c,url_m,url_s,"
        "tags,license,accuracy"
    )
    base_params = {
        "method": "flickr.photos.search",
        "api_key": api_key,
        "bbox": f"{min_lon},{min_lat},{max_lon},{max_lat}",
        "has_geo": 1,
        "format": "json",
        "nojsoncallback": 1,
        "extras": extras,
        "content_type": 1,
        "per_page": per_page,
        "tag_mode": "all",
    }
    if tags:
        base_params["tags"] = ",".join(tags)

    total_pages_reported: Optional[int] = None
    max_pages_seen = 0
    page = 1
    while True:
        params = dict(base_params, page=page)
        resp = requests.get(FLICKR_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("stat") != "ok":
            message = payload.get("message", "Flickr API error")
            raise RuntimeError(message)
        page_info = payload.get("photos", {})
        batch = page_info.get("photo", [])
        batch_count = len(batch)
        pages_value = page_info.get("pages")
        if total_pages_reported is None and pages_value is not None:
            total_pages_reported = pages_value
        if pages_value is not None:
            max_pages_seen = max(max_pages_seen, pages_value)
        display_pages = max(
            max_pages_seen or 0,
            total_pages_reported or 0,
            pages_value or 0,
        ) or None
        total_so_far = len(photos) + batch_count
        print(
            f"Fetched page {page}/{display_pages or '?'}: +{batch_count} photos (total {total_so_far})",
            flush=True,
        )
        for photo in batch:
            photos.append(normalize_photo(photo))
        if max_pages is not None and page >= max_pages:
            break
        target_pages = max_pages_seen or (page_info.get("pages") or 0)
        if target_pages and page >= target_pages:
            break
        if not batch:
            break
        page += 1

    places: Dict[str, Dict[str, object]] = {}
    if place_details:
        place_ids = {p["place_id"] for p in photos if p.get("place_id")}
        if place_ids:
            print(f"Resolving place details for {len(place_ids)} unique place_ids...", flush=True)
            places = fetch_places(api_key, place_ids)
            print(f"Resolved {len(places)} places.", flush=True)

    return {"bbox": bbox, "count": len(photos), "photos": photos, "places": places}


def to_geojson(photos: List[Dict[str, object]], bbox: Tuple[float, float, float, float]) -> Dict[str, object]:
    features = []
    for p in photos:
        lat = p.get("latitude")
        lon = p.get("longitude")
        if lat is None or lon is None:
            continue
        props = {k: v for k, v in p.items() if k not in ("latitude", "longitude")}
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )
    return {
        "type": "FeatureCollection",
        "bbox": bbox,
        "features": features,
    }


def main() -> None:
    api_key = os.getenv("FLICKR_API_KEY") or load_secret("flickr_api_key")
    if not api_key:
        sys.exit(
            "FLICKR_API_KEY environment variable or flickr_api_key in secrets.json is required."
        )
    if PER_PAGE < 1 or PER_PAGE > 500:
        sys.exit("per-page must be between 1 and 500")
    bbox = validate_bbox(BBOX)
    tag_list = normalize_tags(TAGS)
    print(
        f"Fetching Flickr photos for bbox {bbox} with tags {tag_list or 'none'} "
        f"(per_page={PER_PAGE}, max_pages={MAX_PAGES or 'all'})",
        flush=True,
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUTPUT_PATH:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if GEOJSON_PATH:
        GEOJSON_PATH.parent.mkdir(parents=True, exist_ok=True)

    result = fetch_photos(
        api_key=api_key,
        bbox=bbox,
        tags=tag_list,
        max_pages=MAX_PAGES,
        per_page=PER_PAGE,
        place_details=PLACE_DETAILS,
    )

    if GEOJSON_PATH:
        geojson = to_geojson(result["photos"], bbox=bbox)
        with open(GEOJSON_PATH, "w", encoding="utf-8") as fh:
            json.dump(geojson, fh, indent=2)
        print(f"Wrote {len(geojson['features'])} features to {GEOJSON_PATH}")

    if OUTPUT_PATH:
        with open(OUTPUT_PATH, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"Wrote {len(result['photos'])} photos to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
