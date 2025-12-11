#!/usr/bin/env python3
# load.py
"""
Load transformed CSV into Supabase table in batches.

- Reads: data/staged/air_quality_transformed.csv
- Batches: default 200 (override with BATCH_SIZE env)
- NaN -> NULL (None)
- Datetime -> ISO strings
- Retries failed batches 2 times (total attempts = 3)
- Prints summary of inserted rows
"""

import os
import time
import json
from typing import List, Dict, Any
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
SUPABASE_TABLE = os.getenv("SUPABASE_TABLE", "air_quality_data")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", 200))

STAGED_CSV = Path("data/staged/air_quality_transformed.csv")

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    # prefer return minimal to speed up inserts; change to return=representation if you want rows back
    "Prefer": "return=minimal"
}

REST_URL = f"{SUPABASE_URL.rstrip('/')}/rest/v1/{SUPABASE_TABLE}"


def df_to_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Convert DataFrame to list of dicts, NaN->None, datetimes -> ISO strings"""
    df2 = df.copy()

    # Ensure columns expected by table exist; subset if extra columns present
    expected_cols = [
        "city", "time", "pm10", "pm2_5", "carbon_monoxide",
        "nitrogen_dioxide", "sulphur_dioxide", "ozone", "uv_index",
        "AQI_Category", "severity_score", "Risk_Level", "hour"
    ]

    # Some CSVs may use slightly different column names; normalize
    # Map transform.py column names to DB column names:
    col_rename = {
        "AQI_Category": "aqi_category",
        "Risk_Level": "risk_flag",
        "severity_score": "severity_score",
        "pm2_5": "pm2_5",
        "city": "city",
        "time": "time",
        "pm10": "pm10",
        "carbon_monoxide": "carbon_monoxide",
        "nitrogen_dioxide": "nitrogen_dioxide",
        "sulphur_dioxide": "sulphur_dioxide",
        "ozone": "ozone",
        "uv_index": "uv_index",
        "hour": "hour"
    }

    # Apply rename for consistency
    df2 = df2.rename(columns=col_rename)

    # Convert datetimes to ISO strings
    if "time" in df2.columns:
        df2["time"] = pd.to_datetime(df2["time"], errors="coerce")
        df2["time"] = df2["time"].apply(lambda x: x.isoformat() if pd.notnull(x) else None)

    # Replace NaN with None
    df2 = df2.where(pd.notnull(df2), None)

    # Only keep columns that exist in the df2
    final_cols = [c for c in col_rename.values() if c in df2.columns]

    records = df2[final_cols].to_dict(orient="records")
    return records


def chunk_records(records: List[Dict[str, Any]], size: int):
    for i in range(0, len(records), size):
        yield records[i : i + size]


def insert_batch(batch: List[Dict[str, Any]]) -> requests.Response:
    """Insert a batch via Supabase REST (PostgREST)"""
    resp = requests.post(REST_URL, headers=HEADERS, json=batch, timeout=30)
    return resp


def load():
    if not STAGED_CSV.exists():
        print("ERROR: staged CSV not found:", STAGED_CSV)
        return

    df = pd.read_csv(STAGED_CSV)
    print(f"Loaded staged CSV with {len(df)} rows.")

    records = df_to_records(df)
    total = len(records)
    print(f"Converted to {total} records. Inserting in batches of {BATCH_SIZE}...")

    inserted = 0
    failed_batches = 0

    for idx, batch in enumerate(chunk_records(records, BATCH_SIZE), start=1):
        attempts = 0
        success = False
        while attempts < 3 and not success:
            attempts += 1
            try:
                resp = insert_batch(batch)
            except Exception as e:
                print(f"[Batch {idx}] Network error on attempt {attempts}: {e}")
                time.sleep(2 ** attempts)
                continue

            if resp.status_code in (201, 204):
                # 201 Created or 204 No Content (if return=minimal)
                inserted += len(batch)
                success = True
                print(f"[Batch {idx}] inserted {len(batch)} rows (attempt {attempts}).")
            else:
                # Failed: print error and retry
                print(f"[Batch {idx}] failed attempt {attempts}: status={resp.status_code} body={resp.text}")
                time.sleep(2 ** attempts)

        if not success:
            print(f"[Batch {idx}] failed after 3 attempts. Skipping batch.")
            failed_batches += 1

    print("\n=== LOAD SUMMARY ===")
    print(f"Total rows in CSV: {total}")
    print(f"Total rows inserted: {inserted}")
    print(f"Failed batches: {failed_batches}")


if __name__ == "__main__":
    load()
