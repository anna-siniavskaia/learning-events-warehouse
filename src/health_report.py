"""Emit a machine-readable health snapshot for the learning event pipeline."""

from __future__ import annotations

import json
import os


def collect_health(
    mysql_connection,
    pg_connection,
    *,
    max_ingestion_lag: int = 0,
    max_mart_lag: int = 0,
) -> dict[str, object]:
    if max_ingestion_lag < 0 or max_mart_lag < 0:
        raise ValueError("lag limits must be non-negative")

    with pg_connection.cursor() as cursor:
        cursor.execute(
            "SELECT last_source_id FROM etl.watermarks WHERE pipeline_name = %s",
            ("learning_events",),
        )
        ingestion_state = cursor.fetchone()
        cursor.execute(
            "SELECT last_source_id FROM mart.refresh_state WHERE model_name = %s",
            ("learning_events",),
        )
        mart_state = cursor.fetchone()

        if ingestion_state is None or mart_state is None:
            raise RuntimeError("pipeline or mart watermark is missing")
        ingestion_watermark = int(ingestion_state[0])
        mart_watermark = int(mart_state[0])

        cursor.execute(
            "SELECT count(*), coalesce(max(source_id), 0), "
            "count(CASE WHEN source_id > %s THEN 1 END) FROM raw.learning_events",
            (mart_watermark,),
        )
        raw_count, raw_max_id, mart_lag = map(int, cursor.fetchone())
        cursor.execute("SELECT count(*), coalesce(max(source_id), 0) FROM mart.fct_learning_event")
        fact_count, fact_max_id = map(int, cursor.fetchone())

    with mysql_connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*), coalesce(max(source_id), 0), "
            "count(CASE WHEN source_id > %s THEN 1 END) FROM learning_events",
            (ingestion_watermark,),
        )
        source_count, source_max_id, ingestion_lag = map(int, cursor.fetchone())

    issues: list[str] = []
    if source_count < raw_count or raw_count < fact_count:
        issues.append("event counts are not monotonic across pipeline layers")
    if source_max_id < raw_max_id or raw_max_id < fact_max_id:
        issues.append("maximum source IDs are not monotonic across pipeline layers")
    if ingestion_watermark != raw_max_id:
        issues.append("ingestion watermark does not match the raw maximum source ID")
    if mart_watermark != fact_max_id:
        issues.append("mart watermark does not match the fact maximum source ID")
    if source_count - raw_count != ingestion_lag:
        issues.append("source-to-raw count gap does not match ingestion lag")
    if raw_count - fact_count != mart_lag:
        issues.append("raw-to-fact count gap does not match mart lag")
    if ingestion_lag > max_ingestion_lag:
        issues.append("ingestion lag exceeds its SLO")
    if mart_lag > max_mart_lag:
        issues.append("mart lag exceeds its SLO")

    healthy = not issues
    return {
        "status": "healthy" if healthy else "degraded",
        "healthy": healthy,
        "issues": issues,
        "source_events": source_count,
        "raw_events": raw_count,
        "fact_events": fact_count,
        "source_max_id": source_max_id,
        "raw_max_id": raw_max_id,
        "fact_max_id": fact_max_id,
        "ingestion_watermark": ingestion_watermark,
        "mart_watermark": mart_watermark,
        "ingestion_lag": ingestion_lag,
        "mart_lag": mart_lag,
        "max_ingestion_lag": max_ingestion_lag,
        "max_mart_lag": max_mart_lag,
    }


def main() -> None:
    import pymysql
    import psycopg

    mysql_connection = pymysql.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "pipeline"),
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE", "learning"),
    )
    pg_connection = psycopg.connect(os.environ["POSTGRES_DSN"])
    try:
        pg_connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        report = collect_health(
            mysql_connection,
            pg_connection,
            max_ingestion_lag=int(os.getenv("MAX_INGESTION_LAG", "0")),
            max_mart_lag=int(os.getenv("MAX_MART_LAG", "0")),
        )
    finally:
        mysql_connection.close()
        pg_connection.close()
    print(json.dumps(report, sort_keys=True))
    if not report["healthy"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
