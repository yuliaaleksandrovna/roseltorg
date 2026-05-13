#!/usr/bin/env python3
"""
Loads the dataset file into the PostgreSQL `procurement` table.

Behaviour:
  - If the table already has rows → exits immediately (idempotent).
  - Reads the raw file with pandas (sep=";"), drops unnamed/junk columns,
    converts types, then bulk-inserts via psycopg2.
  - Works on a temp copy of the file; the original bind-mounted file
    is read-only and stays untouched in the repo.
"""

import os
import shutil
import tempfile
import time
from pathlib import Path

import pandas as pd
import psycopg2
import psycopg2.extras

# ── Config ────────────────────────────────────────────────────────────────────

DATASET_PATH = Path(os.getenv("DATASET_PATH", "/data/dataset"))

DB = dict(
    host=os.environ["POSTGRES_HOST"],
    port=int(os.environ.get("POSTGRES_PORT", 5432)),
    dbname=os.environ["POSTGRES_DB"],
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
)

# ── Helpers ───────────────────────────────────────────────────────────────────


def wait_for_db(retries: int = 30) -> psycopg2.extensions.connection:
    for attempt in range(retries):
        try:
            return psycopg2.connect(**DB)
        except psycopg2.OperationalError:
            print(f"  DB not ready, retry {attempt + 1}/{retries}…")
            time.sleep(1)
    raise RuntimeError("Could not connect to PostgreSQL.")


def wait_for_table(conn, table: str = "procurement", retries: int = 60) -> None:
    """Block until Alembic migrations have created the table."""
    for i in range(retries):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT EXISTS ("
                "  SELECT 1 FROM information_schema.tables"
                "  WHERE table_schema = 'public' AND table_name = %s"
                ")",
                (table,),
            )
            if cur.fetchone()[0]:
                return
        print(f"  Waiting for table '{table}' (migrations in progress)… {i + 1}/{retries}")
        time.sleep(1)
    raise RuntimeError(f"Table '{table}' did not appear after {retries}s — migrations failed?")


def already_loaded(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM procurement LIMIT 1)")
        return cur.fetchone()[0]


def load(conn, path: Path) -> int:
    df = pd.read_csv(path, sep=";", low_memory=False)

    # Drop unnamed / all-NaN columns
    df = df.loc[:, ~df.columns.str.contains(r"^Unnamed", na=False)]
    df = df.dropna(axis=1, how="all")

    # Normalise column names to match the model
    df.columns = [c.strip().lower() for c in df.columns]

    # Coerce types
    if "publish_date" in df.columns:
        df["publish_date"] = pd.to_datetime(df["publish_date"], errors="coerce")
    if "lot_number" in df.columns:
        df["lot_number"] = pd.to_numeric(df["lot_number"], errors="coerce").astype(
            "Int64"
        )

    columns = [
        "platform_brief",
        "publish_date",
        "platform_number",
        "lot_number",
        "pn_lot",
        "procedure_name",
        "lot_subject",
        "unit_name",
        "unit_okpd_code",
        "tags",
    ]
    # Keep only columns that exist in the dataframe
    insert_cols = [c for c in columns if c in df.columns]

    def to_python(v):
        """Convert any numpy scalar or pandas NA to a psycopg2-safe Python value."""
        try:
            if pd.isna(v):
                return None
        except (TypeError, ValueError):
            pass
        if hasattr(v, "item"):   # numpy scalar → Python native int/float/bool
            return v.item()
        return v

    rows = [
        tuple(to_python(v) for v in row)
        for row in df[insert_cols].itertuples(index=False, name=None)
    ]

    sql = (
        f"INSERT INTO procurement ({', '.join(insert_cols)}) "
        f"VALUES ({', '.join(['%s'] * len(insert_cols))})"
    )

    with conn.cursor() as cur:
        psycopg2.extras.execute_batch(cur, sql, rows, page_size=500)
    conn.commit()
    return len(rows)


# ── Main ──────────────────────────────────────────────────────────────────────


def main() -> None:
    if not DATASET_PATH.exists():
        raise FileNotFoundError(
            f"Dataset not found at {DATASET_PATH}. "
            "Make sure the file is present and the volume is mounted."
        )

    print("Connecting to database…")
    conn = wait_for_db()

    try:
        print("Waiting for migrations…")
        wait_for_table(conn)

        if already_loaded(conn):
            print("Data already loaded — nothing to do.")
            return

        # Work on a temp copy so we can delete it without touching the repo file
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp) / DATASET_PATH.name
            shutil.copy2(DATASET_PATH, tmp_path)
            print(f"Copied dataset to temp: {tmp_path}")

            print("Loading into PostgreSQL…")
            n = load(conn, tmp_path)

            # tmp_path is removed automatically when the context exits
            print(f"Deleted temp copy. Done — {n} rows inserted.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
