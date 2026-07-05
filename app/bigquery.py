"""BigQuery-backed crowd forecast store.

Attraction metadata and hourly crowd forecasts are persisted to BigQuery so the
Gemini agent queries a real data warehouse instead of computing everything
in-process. The synthetic formula in data.py still generates the numbers (no
live sensor feed exists yet) but acts as the seeding/ETL step, matching how a
production pipeline (e.g. fed by Google Maps Popular Times) would populate the
same tables.

Falls back to the local synthetic engine if BigQuery is unreachable or
unconfigured, so the app keeps working without GCP credentials.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
DATASET = os.environ.get("BQ_DATASET", "traveltonpulse")
LOCATION = os.environ.get("BQ_LOCATION", "US")

ATTRACTIONS_TABLE = "attractions"
FORECAST_TABLE = "crowd_forecast"
SEED_WINDOW_DAYS = 10  # today -1 .. today +8

_client = None
_ready = False


def enabled() -> bool:
    return bool(PROJECT)


def _get_client():
    global _client
    if _client is None:
        from google.cloud import bigquery
        _client = bigquery.Client(project=PROJECT)
    return _client


def _table_ref(table: str) -> str:
    return f"{PROJECT}.{DATASET}.{table}"


def ensure_schema() -> None:
    """Idempotently create the dataset and tables if they don't exist."""
    global _ready
    if not enabled() or _ready:
        return
    from google.cloud import bigquery

    client = _get_client()
    dataset_id = f"{PROJECT}.{DATASET}"
    try:
        client.get_dataset(dataset_id)
    except Exception:
        ds = bigquery.Dataset(dataset_id)
        ds.location = LOCATION
        client.create_dataset(ds, exists_ok=True)

    attractions_schema = [
        bigquery.SchemaField("id", "STRING", mode="REQUIRED"),
        bigquery.SchemaField("name", "STRING", mode="REQUIRED"),
        bigquery.SchemaField("category", "STRING"),
        bigquery.SchemaField("ward", "STRING"),
        bigquery.SchemaField("lat", "FLOAT64"),
        bigquery.SchemaField("lng", "FLOAT64"),
        bigquery.SchemaField("capacity_index", "INT64"),
        bigquery.SchemaField("avg_visit_min", "INT64"),
        bigquery.SchemaField("tier", "STRING"),
        bigquery.SchemaField("description", "STRING"),
        bigquery.SchemaField("tags", "STRING", mode="REPEATED"),
    ]
    forecast_schema = [
        bigquery.SchemaField("attraction_id", "STRING", mode="REQUIRED"),
        bigquery.SchemaField("forecast_date", "DATE", mode="REQUIRED"),
        bigquery.SchemaField("hour", "INT64", mode="REQUIRED"),
        bigquery.SchemaField("predicted_crowd_index", "INT64"),
        bigquery.SchemaField("confidence_low", "INT64"),
        bigquery.SchemaField("confidence_high", "INT64"),
        bigquery.SchemaField("crowd_label", "STRING"),
        bigquery.SchemaField("generated_at", "TIMESTAMP"),
    ]

    for table_name, schema in ((ATTRACTIONS_TABLE, attractions_schema), (FORECAST_TABLE, forecast_schema)):
        table_id = _table_ref(table_name)
        try:
            client.get_table(table_id)
        except Exception:
            table = bigquery.Table(table_id, schema=schema)
            if table_name == FORECAST_TABLE:
                table.time_partitioning = bigquery.TimePartitioning(field="forecast_date")
            client.create_table(table, exists_ok=True)

    _ready = True


def seed_attractions(attractions: list[dict]) -> None:
    """Upsert attraction metadata into BigQuery."""
    ensure_schema()
    client = _get_client()
    rows = [
        {
            "id": a["id"], "name": a["name"], "category": a["category"], "ward": a["ward"],
            "lat": a["lat"], "lng": a["lng"], "capacity_index": a["capacity_index"],
            "avg_visit_min": a["avg_visit_min"], "tier": a["tier"],
            "description": a["description"], "tags": a["tags"],
        }
        for a in attractions
    ]
    client.query(f"DELETE FROM `{_table_ref(ATTRACTIONS_TABLE)}` WHERE TRUE").result()
    errors = client.insert_rows_json(_table_ref(ATTRACTIONS_TABLE), rows)
    if errors:
        raise RuntimeError(f"BigQuery insert errors: {errors}")


def seed_forecast_window(get_forecast_fn, attractions: list[dict], center: date | None = None) -> int:
    """Generate and load forecast rows for a rolling date window using the
    synthetic engine (get_forecast_fn), skipping dates already seeded."""
    ensure_schema()
    client = _get_client()
    center = center or date.today()
    start = center - timedelta(days=1)
    dates = [start + timedelta(days=i) for i in range(SEED_WINDOW_DAYS)]

    existing = client.query(
        f"SELECT DISTINCT forecast_date FROM `{_table_ref(FORECAST_TABLE)}` "
        f"WHERE forecast_date BETWEEN @start AND @end",
        job_config=_qc(start=start, end=dates[-1]),
    ).result()
    seeded_dates = {row.forecast_date for row in existing}

    rows = []
    for d in dates:
        if d in seeded_dates:
            continue
        for a in attractions:
            for r in get_forecast_fn(a["id"], d):
                rows.append({
                    "attraction_id": a["id"], "forecast_date": d.isoformat(), "hour": r["hour"],
                    "predicted_crowd_index": r["predicted_crowd_index"],
                    "confidence_low": r["confidence_low"], "confidence_high": r["confidence_high"],
                    "crowd_label": r["crowd_label"], "generated_at": None,
                })
    if rows:
        errors = client.insert_rows_json(_table_ref(FORECAST_TABLE), rows)
        if errors:
            raise RuntimeError(f"BigQuery insert errors: {errors}")
    return len(rows)


def _qc(**params):
    from google.cloud import bigquery
    query_params = []
    for k, v in params.items():
        if isinstance(v, date):
            query_params.append(bigquery.ScalarQueryParameter(k, "DATE", v.isoformat()))
        else:
            query_params.append(bigquery.ScalarQueryParameter(k, "STRING", str(v)))
    return bigquery.QueryJobConfig(query_parameters=query_params)


def get_forecast(attraction_id: str, target_date: date) -> list[dict] | None:
    """Query hourly forecast rows for one attraction/date from BigQuery.
    Returns None (caller should fall back to local synthetic generation) if
    BigQuery is unconfigured, unreachable, or has no rows for this date."""
    if not enabled():
        return None
    try:
        ensure_schema()
        client = _get_client()
        rows = list(client.query(
            f"SELECT hour, predicted_crowd_index, confidence_low, confidence_high, crowd_label "
            f"FROM `{_table_ref(FORECAST_TABLE)}` "
            f"WHERE attraction_id = @aid AND forecast_date = @d ORDER BY hour",
            job_config=_qc(aid=attraction_id, d=target_date),
        ).result())
        if not rows:
            return None
        return [dict(r) for r in rows]
    except Exception:
        return None
