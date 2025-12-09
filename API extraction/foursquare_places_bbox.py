#!/usr/bin/env python3
"""
Query the Foursquare OS Places dataset via the Iceberg catalog using DuckDB.
Defaults to the same (slightly reduced) Lucerne-area bbox used by the Flickr/Wikimedia scripts.
Access token is loaded from environment variable FSQ_ACCESS_TOKEN or secrets.json (fsq_access_token).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

# Shared defaults with other scripts
BBOX = (7.82, 46.72, 8.80, 47.38)  # min_lon, min_lat, max_lon, max_lat
SECRETS_FILE = Path(__file__).resolve().parent / "secrets.json"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
OUTPUT_CSV = OUTPUT_DIR / f"os_places_{RUN_TIMESTAMP}.csv"
DUCKDB_FILE = Path(__file__).resolve().parent / "fsq_os_places.duckdb"


def load_secret(name: str) -> str | None:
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


def resolve_token() -> str:
    env_token = os.getenv("FSQ_ACCESS_TOKEN")
    if env_token:
        return env_token.strip()
    token = load_secret("fsq_access_token")
    if token:
        return token
    raise ValueError(
        "FSQ_ACCESS_TOKEN is required. Set env var FSQ_ACCESS_TOKEN or add fsq_access_token to secrets.json."
    )


def main() -> None:
    access_token = resolve_token()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Connect to DuckDB (file-based)
    con = duckdb.connect(DUCKDB_FILE)

    # Install & load required extensions
    con.execute("INSTALL httpfs;")
    con.execute("LOAD httpfs;")
    con.execute("INSTALL iceberg;")
    con.execute("LOAD iceberg;")

    # Create Iceberg secret with your token
    con.execute(
        """
        CREATE OR REPLACE SECRET iceberg_secret (
            TYPE ICEBERG,
            TOKEN ?
        );
        """,
        [access_token],
    )

    # Attach the Foursquare Places Iceberg catalog
    con.execute(
        """
        ATTACH 'places' AS places (
            TYPE iceberg,
            SECRET iceberg_secret,
            ENDPOINT 'https://catalog.h3-hub.foursquare.com/iceberg'
        );
        """
    )

    # Optional: list tables to confirm connectivity
    tables_df = con.execute(
        """
        SELECT table_schema, table_name
        FROM information_schema.tables
        WHERE table_catalog = 'places';
        """
    ).df()
    print("Available tables in the 'places' catalog:")
    print(tables_df)

    min_lon, min_lat, max_lon, max_lat = BBOX
    print("\nUsing bbox (aligned with Flickr/Wikimedia):")
    print(f"  lon: [{min_lon:.6f}, {max_lon:.6f}]")
    print(f"  lat: [{min_lat:.6f}, {max_lat:.6f}]")

    query = """
        SELECT *
        FROM places.datasets.places_os
        WHERE latitude BETWEEN ? AND ?
          AND longitude BETWEEN ? AND ?
    """

    df = con.execute(query, [min_lat, max_lat, min_lon, max_lon]).df()

    print(f"\nNumber of places found in bbox: {len(df)}")

    df.to_csv(OUTPUT_CSV, index=False)
    print(f"Data saved to: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
