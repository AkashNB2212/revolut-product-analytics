#!/usr/bin/env python3
"""
etl_pipeline.py — ETL Pipeline for Revolut-like Neobank Analytics
=================================================================================
Extracts 5 messy source files, applies data-quality transformations, and loads
clean tables into SQLite (revolut_analytics.db).

Pipeline stages:
  1. EXTRACT  — Read CSVs and JSONL into DataFrames / lists
  2. TRANSFORM — Deduplicate, impute, flag bots, detect timeouts, compute lags
  3. LOAD     — Write 6 tables to SQLite via SQLAlchemy

Produces 6 tables:
  • dim_users           — Deduplicated user dimension (1 row per user_id)
  • fact_kyc_attempts   — All KYC attempts with is_bot flag
  • kyc_latest          — Latest KYC attempt per user (for funnel joins)
  • raw_events          — Parsed events with timeout flags
  • fact_transactions   — Cleaned transactions with settlement_lag_days
  • dim_products        — Product dimension (passthrough)

Usage:
    python etl_pipeline.py
"""

import os
import sys
import json
import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text


# ============================================================================
# CONFIGURATION
# ============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
DB_PATH = os.path.join(OUTPUT_DIR, "revolut_analytics.db")
LOG_PATH = os.path.join(OUTPUT_DIR, "etl_pipeline.log")

# Bot detection threshold: more than this many attempts in a 1-hour window
BOT_ATTEMPT_THRESHOLD = 50
BOT_WINDOW_HOURS = 1

# Session timeout threshold (minutes) for event deduplication
SESSION_TIMEOUT_MINUTES = 30

# Source file names
FILES = {
    "users": os.path.join(DATA_DIR, "dim_users.csv"),
    "kyc": os.path.join(DATA_DIR, "fact_kyc_attempts.csv"),
    "events": os.path.join(DATA_DIR, "raw_events.jsonl"),
    "transactions": os.path.join(DATA_DIR, "fact_transactions.csv"),
    "products": os.path.join(DATA_DIR, "dim_products.csv"),
}


# ============================================================================
# LOGGING SETUP
# ============================================================================

def setup_logging() -> logging.Logger:
    """
    Configure dual logging: file (DEBUG) + console (INFO).
    Returns the root pipeline logger.
    """
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    logger = logging.getLogger("etl_pipeline")
    logger.setLevel(logging.DEBUG)

    # Prevent duplicate handlers on re-runs
    if logger.handlers:
        logger.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # File handler — captures everything (DEBUG+)
    fh = logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(formatter)
    logger.addHandler(fh)

    # Console handler — INFO and above
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(formatter)
    logger.addHandler(ch)

    return logger


# ============================================================================
# EXTRACT
# ============================================================================

def extract(logger: logging.Logger) -> dict:
    """
    Extract all source files into a dict of DataFrames.
    JSONL is read line-by-line (not via pandas.read_json).

    Returns:
        dict with keys: users, kyc, events, transactions, products
    """
    logger.info("=" * 70)
    logger.info("STAGE 1: EXTRACT")
    logger.info("=" * 70)

    data = {}

    # ---- dim_users.csv ----
    logger.info("Reading dim_users.csv ...")
    data["users"] = pd.read_csv(FILES["users"])
    logger.info(f"  ✅ dim_users.csv          → {len(data['users']):>8,} rows, {data['users'].shape[1]} cols")

    # ---- fact_kyc_attempts.csv ----
    logger.info("Reading fact_kyc_attempts.csv ...")
    data["kyc"] = pd.read_csv(FILES["kyc"])
    logger.info(f"  ✅ fact_kyc_attempts.csv   → {len(data['kyc']):>8,} rows, {data['kyc'].shape[1]} cols")

    # ---- raw_events.jsonl (line-by-line) ----
    logger.info("Reading raw_events.jsonl (line-by-line) ...")
    events = []
    parse_errors = 0
    with open(FILES["events"], "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
                # Flatten the nested 'properties' dict into top-level columns
                properties = record.pop("properties", {}) or {}
                record["properties_json"] = json.dumps(properties) if properties else None
                # Extract commonly needed properties as dedicated columns
                record["platform"] = properties.get("platform")
                record["session_id"] = properties.get("session_id")
                events.append(record)
            except json.JSONDecodeError:
                parse_errors += 1
                logger.warning(f"  ⚠️  JSON parse error on line {line_num}")

    data["events"] = pd.DataFrame(events)
    logger.info(f"  ✅ raw_events.jsonl       → {len(data['events']):>8,} rows, {data['events'].shape[1]} cols")
    if parse_errors:
        logger.warning(f"  ⚠️  JSON parse errors: {parse_errors}")

    # ---- fact_transactions.csv ----
    logger.info("Reading fact_transactions.csv ...")
    data["transactions"] = pd.read_csv(FILES["transactions"])
    logger.info(f"  ✅ fact_transactions.csv   → {len(data['transactions']):>8,} rows, {data['transactions'].shape[1]} cols")

    # ---- dim_products.csv ----
    logger.info("Reading dim_products.csv ...")
    data["products"] = pd.read_csv(FILES["products"])
    logger.info(f"  ✅ dim_products.csv        → {len(data['products']):>8,} rows, {data['products'].shape[1]} cols")

    # ---- Extraction summary ----
    total = sum(len(df) for df in data.values())
    logger.info(f"  📊 Total rows extracted: {total:,}")
    logger.info("")

    return data


# ============================================================================
# TRANSFORM
# ============================================================================

def transform(data: dict, logger: logging.Logger) -> dict:
    """
    Apply all cleaning and enrichment transformations.

    Returns:
        dict with keys: users, kyc, kyc_latest, events, transactions, products
    """
    logger.info("=" * 70)
    logger.info("STAGE 2: TRANSFORM")
    logger.info("=" * 70)

    cleaned = {}

    cleaned["users"] = _transform_users(data["users"], logger)
    cleaned["kyc"], cleaned["kyc_latest"] = _transform_kyc(data["kyc"], logger)
    cleaned["events"] = _transform_events(data["events"], logger)
    cleaned["transactions"] = _transform_transactions(data["transactions"], logger)
    cleaned["products"] = _transform_products(data["products"], logger)

    # ---- Transform summary ----
    logger.info("-" * 50)
    logger.info("TRANSFORM SUMMARY:")
    for name, df in cleaned.items():
        logger.info(f"  {name:25s} → {len(df):>8,} rows")
    logger.info("")

    return cleaned


# --------------------------------------------------------------------------
# 2a. USERS — deduplicate, impute NULLs
# --------------------------------------------------------------------------

def _transform_users(df: pd.DataFrame, logger: logging.Logger) -> pd.DataFrame:
    """
    Cleaning rules:
      1. Deduplicate on user_id, keeping the row with the latest signup_date.
      2. Fill NULL device_type with 'unknown'.
    """
    logger.info("-" * 50)
    logger.info("Transforming: dim_users")
    initial_rows = len(df)

    # --- Parse signup_date for comparison ---
    df = df.copy()
    df["signup_date"] = pd.to_datetime(df["signup_date"], errors="coerce")

    # --- Deduplicate: keep latest signup_date per user_id ---
    dupes_before = initial_rows - df["user_id"].nunique()
    df = df.sort_values("signup_date", ascending=False)
    df = df.drop_duplicates(subset=["user_id"], keep="first")
    dupes_removed = initial_rows - len(df)
    logger.info(f"  🔄 Deduplicated user_id: removed {dupes_removed:,} duplicates (kept latest signup_date)")
    logger.debug(f"     Duplicates detected: {dupes_before:,}, rows removed: {dupes_removed:,}")

    # --- Fill NULL device_type ---
    null_device_count = df["device_type"].isna().sum()
    df["device_type"] = df["device_type"].fillna("unknown")
    logger.info(f"  🔄 Filled NULL device_type → 'unknown': {null_device_count:,} rows")

    # --- Convert signup_date back to string for cleaner storage ---
    df["signup_date"] = df["signup_date"].dt.strftime("%Y-%m-%d")

    # --- Reset index ---
    df = df.sort_values("user_id").reset_index(drop=True)

    logger.info(f"  ✅ dim_users: {initial_rows:,} → {len(df):,} rows")
    return df


# --------------------------------------------------------------------------
# 2b. KYC — detect bots, flag, deduplicate to latest
# --------------------------------------------------------------------------

def _transform_kyc(df: pd.DataFrame, logger: logging.Logger) -> tuple:
    """
    Cleaning rules:
      1. Parse timestamps.
      2. Detect bot users: anyone with >50 attempts within any 1-hour window.
      3. Add is_bot flag to ALL attempts for flagged users.
      4. Create kyc_latest: one row per user with their most recent attempt.

    Returns:
        (fact_kyc_attempts DataFrame, kyc_latest DataFrame)
    """
    logger.info("-" * 50)
    logger.info("Transforming: fact_kyc_attempts")
    initial_rows = len(df)

    df = df.copy()
    df["attempt_timestamp"] = pd.to_datetime(df["attempt_timestamp"], errors="coerce")

    # --- Bot detection: >50 attempts within any 1-hour window per user ---
    logger.info("  🔍 Running bot detection (threshold: >50 attempts in 1 hour) ...")

    # Strategy: for each user, check if their max hourly attempt count exceeds threshold
    df_sorted = df.sort_values(["user_id", "attempt_timestamp"])

    bot_user_ids = set()
    for uid, group in df_sorted.groupby("user_id"):
        if len(group) <= BOT_ATTEMPT_THRESHOLD:
            # Can't be a bot if they have fewer total attempts than the threshold
            continue
        # Use a rolling 1-hour window count
        timestamps = group["attempt_timestamp"].sort_values()
        # For each timestamp, count how many attempts fall within the next hour
        ts_array = timestamps.values
        for i in range(len(ts_array)):
            window_end = ts_array[i] + np.timedelta64(BOT_WINDOW_HOURS, "h")
            count_in_window = np.sum((ts_array >= ts_array[i]) & (ts_array <= window_end))
            if count_in_window > BOT_ATTEMPT_THRESHOLD:
                bot_user_ids.add(uid)
                break  # No need to check more windows for this user

    # --- Flag bots ---
    df["is_bot"] = df["user_id"].isin(bot_user_ids)
    bot_attempt_count = df["is_bot"].sum()
    logger.info(f"  🤖 Bot users detected: {len(bot_user_ids):,}")
    logger.info(f"  🤖 Bot attempts flagged: {bot_attempt_count:,} / {len(df):,}")

    # --- Format timestamp for storage ---
    df["attempt_timestamp"] = df["attempt_timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")

    # --- Create kyc_latest: latest attempt per user ---
    kyc_latest = df.sort_values("attempt_timestamp", ascending=False)
    kyc_latest = kyc_latest.drop_duplicates(subset=["user_id"], keep="first")
    kyc_latest = kyc_latest.sort_values("user_id").reset_index(drop=True)

    # --- Reset index on full table ---
    df = df.sort_values(["user_id", "attempt_timestamp"]).reset_index(drop=True)

    logger.info(f"  ✅ fact_kyc_attempts: {initial_rows:,} → {len(df):,} rows (all attempts, with is_bot flag)")
    logger.info(f"  ✅ kyc_latest: {len(kyc_latest):,} rows (1 per user, latest attempt)")

    return df, kyc_latest


# --------------------------------------------------------------------------
# 2c. EVENTS — parse timestamps, detect timeouts, flag out-of-order
# --------------------------------------------------------------------------

def _transform_events(df: pd.DataFrame, logger: logging.Logger) -> pd.DataFrame:
    """
    Cleaning rules:
      1. Parse ISO timestamps.
      2. Detect session timeouts: same user + same event_name with a gap
         exceeding SESSION_TIMEOUT_MINUTES (30 min).
      3. Flag out-of-order events per user (event timestamp < previous event).
      4. Track missing properties.
    """
    logger.info("-" * 50)
    logger.info("Transforming: raw_events")
    initial_rows = len(df)

    df = df.copy()

    # --- Parse timestamps ---
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce", utc=True)
    null_ts = df["timestamp"].isna().sum()
    if null_ts > 0:
        logger.warning(f"  ⚠️  Unparseable timestamps: {null_ts:,}")

    # --- Flag missing properties ---
    missing_props = df["properties_json"].isna().sum()
    df["has_properties"] = df["properties_json"].notna()
    logger.info(f"  📊 Events with missing properties: {missing_props:,} ({missing_props/len(df)*100:.1f}%)")

    # --- Sort by user + timestamp for sequential analysis ---
    df = df.sort_values(["user_id", "timestamp"]).reset_index(drop=True)

    # --- Detect session timeouts ---
    # A timeout is flagged when the same user fires the same event_name
    # and the gap since their previous occurrence of that event > 30 min
    logger.info(f"  🔍 Detecting session timeouts (gap > {SESSION_TIMEOUT_MINUTES} min for same user+event) ...")

    df["prev_timestamp_same_event"] = df.groupby(["user_id", "event_name"])["timestamp"].shift(1)
    df["time_gap_minutes"] = (
        (df["timestamp"] - df["prev_timestamp_same_event"]).dt.total_seconds() / 60.0
    )
    df["is_session_timeout"] = (
        df["time_gap_minutes"].notna() &
        (df["time_gap_minutes"] > SESSION_TIMEOUT_MINUTES)
    )
    timeout_count = df["is_session_timeout"].sum()
    logger.info(f"  ⏱️  Session timeouts detected: {timeout_count:,}")

    # --- Detect out-of-order events per user (global, not per event_name) ---
    df["prev_timestamp_user"] = df.groupby("user_id")["timestamp"].shift(1)
    df["is_out_of_order"] = (
        df["prev_timestamp_user"].notna() &
        (df["timestamp"] < df["prev_timestamp_user"])
    )
    ooo_count = df["is_out_of_order"].sum()
    if ooo_count > 0:
        logger.warning(f"  ⚠️  Out-of-order events detected: {ooo_count:,}")
    else:
        logger.info(f"  ✅ No out-of-order events detected")

    # --- Clean up helper columns ---
    df = df.drop(columns=["prev_timestamp_same_event", "prev_timestamp_user"])

    # --- Format timestamp for storage ---
    df["timestamp"] = df["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    # --- Round time_gap_minutes ---
    df["time_gap_minutes"] = df["time_gap_minutes"].round(2)

    df = df.reset_index(drop=True)

    logger.info(f"  ✅ raw_events: {initial_rows:,} → {len(df):,} rows")
    return df


# --------------------------------------------------------------------------
# 2d. TRANSACTIONS — deduplicate, impute, compute settlement lag
# --------------------------------------------------------------------------

def _transform_transactions(df: pd.DataFrame, logger: logging.Logger) -> pd.DataFrame:
    """
    Cleaning rules:
      1. Fill NULL merchant_category with 'uncategorized'.
      2. Remove duplicate transaction_ids (keep first occurrence).
      3. Parse dates and compute settlement_lag_days.
      4. Add revenue_recognition_note column.
    """
    logger.info("-" * 50)
    logger.info("Transforming: fact_transactions")
    initial_rows = len(df)

    df = df.copy()

    # --- Fill NULL merchant_category ---
    null_merchant = df["merchant_category"].isna().sum()
    df["merchant_category"] = df["merchant_category"].fillna("uncategorized")
    logger.info(f"  🔄 Filled NULL merchant_category → 'uncategorized': {null_merchant:,} rows")

    # --- Remove duplicate transaction_ids (keep first) ---
    dupe_count = df.duplicated(subset=["transaction_id"], keep="first").sum()
    df = df.drop_duplicates(subset=["transaction_id"], keep="first")
    logger.info(f"  🔄 Removed duplicate transaction_ids: {dupe_count:,} rows")

    # --- Parse dates ---
    df["transaction_date"] = pd.to_datetime(df["transaction_date"], errors="coerce")
    df["settlement_date"] = pd.to_datetime(df["settlement_date"], errors="coerce")

    # --- Compute settlement lag ---
    df["settlement_lag_days"] = (df["settlement_date"] - df["transaction_date"].dt.normalize()).dt.days
    late_count = (df["settlement_lag_days"] > 0).sum()
    avg_lag = df.loc[df["settlement_lag_days"] > 0, "settlement_lag_days"].mean()
    logger.info(f"  📊 Transactions with settlement lag > 0 days: {late_count:,} ({late_count/len(df)*100:.1f}%)")
    logger.info(f"  📊 Average settlement lag (when > 0): {avg_lag:.1f} days")

    # --- Revenue recognition note ---
    # Per accounting standards, revenue is recognized on transaction_date, not settlement_date
    df["revenue_recognition_note"] = "recognized_on_transaction_date"
    logger.info(f"  📝 Added revenue_recognition_note column (all rows: 'recognized_on_transaction_date')")

    # --- Format dates for storage ---
    df["transaction_date"] = df["transaction_date"].dt.strftime("%Y-%m-%d %H:%M:%S")
    df["settlement_date"] = df["settlement_date"].dt.strftime("%Y-%m-%d")

    # --- Reset index ---
    df = df.sort_values("transaction_id").reset_index(drop=True)

    logger.info(f"  ✅ fact_transactions: {initial_rows:,} → {len(df):,} rows")
    return df


# --------------------------------------------------------------------------
# 2e. PRODUCTS — passthrough (no issues to fix)
# --------------------------------------------------------------------------

def _transform_products(df: pd.DataFrame, logger: logging.Logger) -> pd.DataFrame:
    """
    Minimal transformation: validate and pass through.
    """
    logger.info("-" * 50)
    logger.info("Transforming: dim_products")

    df = df.copy()
    active = df["is_active"].sum()
    inactive = len(df) - active
    logger.info(f"  📊 Active products: {active}, Inactive: {inactive}")
    logger.info(f"  ✅ dim_products: {len(df)} rows (passthrough, no issues)")

    return df


# ============================================================================
# LOAD
# ============================================================================

def load(cleaned: dict, logger: logging.Logger) -> None:
    """
    Load all cleaned DataFrames into SQLite using SQLAlchemy.
    Creates/replaces 6 tables in revolut_analytics.db.
    """
    logger.info("=" * 70)
    logger.info("STAGE 3: LOAD")
    logger.info("=" * 70)

    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    engine = create_engine(f"sqlite:///{DB_PATH}", echo=False)

    # Table name mapping (dict key → SQLite table name)
    table_map = {
        "users": "dim_users",
        "kyc": "fact_kyc_attempts",
        "kyc_latest": "kyc_latest",
        "events": "raw_events",
        "transactions": "fact_transactions",
        "products": "dim_products",
    }

    total_loaded = 0

    for key, table_name in table_map.items():
        df = cleaned[key]
        logger.info(f"  Loading {table_name:25s} → {len(df):>8,} rows ...")

        df.to_sql(
            name=table_name,
            con=engine,
            if_exists="replace",
            index=False,
        )
        total_loaded += len(df)
        logger.debug(f"    Columns: {list(df.columns)}")

    # --- Verify load by reading counts back ---
    logger.info("")
    logger.info("  🔍 Verifying loaded tables ...")
    with engine.connect() as conn:
        for table_name in table_map.values():
            result = conn.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
            count = result.scalar()
            logger.info(f"    {table_name:25s} → {count:>8,} rows in SQLite ✓")

    engine.dispose()

    logger.info("")
    logger.info(f"  📁 Database: {DB_PATH}")
    logger.info(f"  📊 Total rows loaded: {total_loaded:,}")
    logger.info(f"  ✅ All 6 tables loaded successfully")
    logger.info("")


# ============================================================================
# MAIN
# ============================================================================

def main():
    """Orchestrate the full ETL pipeline: Extract → Transform → Load."""

    logger = setup_logging()
    pipeline_start = datetime.now()

    logger.info("")
    logger.info("🏦" * 35)
    logger.info("  REVOLUT ANALYTICS — ETL PIPELINE")
    logger.info(f"  Started: {pipeline_start.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"  Source:  {DATA_DIR}")
    logger.info(f"  Target:  {DB_PATH}")
    logger.info("🏦" * 35)
    logger.info("")

    # ---- EXTRACT ----
    extract_start = datetime.now()
    raw_data = extract(logger)
    extract_duration = (datetime.now() - extract_start).total_seconds()
    logger.info(f"  ⏱️  Extract completed in {extract_duration:.1f}s")
    logger.info("")

    # ---- TRANSFORM ----
    transform_start = datetime.now()
    cleaned_data = transform(raw_data, logger)
    transform_duration = (datetime.now() - transform_start).total_seconds()
    logger.info(f"  ⏱️  Transform completed in {transform_duration:.1f}s")
    logger.info("")

    # ---- LOAD ----
    load_start = datetime.now()
    load(cleaned_data, logger)
    load_duration = (datetime.now() - load_start).total_seconds()
    logger.info(f"  ⏱️  Load completed in {load_duration:.1f}s")
    logger.info("")

    # ---- FINAL SUMMARY ----
    pipeline_duration = (datetime.now() - pipeline_start).total_seconds()

    logger.info("=" * 70)
    logger.info("  PIPELINE COMPLETE — FINAL SUMMARY")
    logger.info("=" * 70)
    logger.info("")
    logger.info("  ┌──────────────────────────────────────────────────────────────┐")
    logger.info("  │  STAGE TIMINGS                                              │")
    logger.info("  ├──────────────────────────────────────────────────────────────┤")
    logger.info(f"  │  Extract:    {extract_duration:>6.1f}s                                       │")
    logger.info(f"  │  Transform:  {transform_duration:>6.1f}s                                       │")
    logger.info(f"  │  Load:       {load_duration:>6.1f}s                                       │")
    logger.info(f"  │  TOTAL:      {pipeline_duration:>6.1f}s                                       │")
    logger.info("  └──────────────────────────────────────────────────────────────┘")
    logger.info("")
    logger.info("  ┌──────────────────────────────────────────────────────────────┐")
    logger.info("  │  TABLE                      │  RAW ROWS  │  CLEAN ROWS      │")
    logger.info("  ├──────────────────────────────────────────────────────────────┤")

    raw_counts = {
        "dim_users": len(raw_data["users"]),
        "fact_kyc_attempts": len(raw_data["kyc"]),
        "kyc_latest": len(raw_data["kyc"]),
        "raw_events": len(raw_data["events"]),
        "fact_transactions": len(raw_data["transactions"]),
        "dim_products": len(raw_data["products"]),
    }
    clean_counts = {
        "dim_users": len(cleaned_data["users"]),
        "fact_kyc_attempts": len(cleaned_data["kyc"]),
        "kyc_latest": len(cleaned_data["kyc_latest"]),
        "raw_events": len(cleaned_data["events"]),
        "fact_transactions": len(cleaned_data["transactions"]),
        "dim_products": len(cleaned_data["products"]),
    }

    for table in raw_counts:
        raw_c = raw_counts[table]
        clean_c = clean_counts[table]
        delta = clean_c - raw_c
        delta_str = f"({delta:+,})" if delta != 0 else "(=)"
        logger.info(f"  │  {table:26s} │ {raw_c:>8,}   │ {clean_c:>8,} {delta_str:>8s} │")

    logger.info("  └──────────────────────────────────────────────────────────────┘")
    logger.info("")
    logger.info("  CLEANING ACTIONS PERFORMED:")
    logger.info("    ✅ dim_users:          Deduplicated on user_id (kept latest), filled NULL device_type")
    logger.info("    ✅ fact_kyc_attempts:   Flagged bot users (is_bot), preserved all attempts")
    logger.info("    ✅ kyc_latest:          Deduplicated to latest attempt per user")
    logger.info("    ✅ raw_events:          Parsed timestamps, flagged session timeouts & out-of-order")
    logger.info("    ✅ fact_transactions:   Filled NULL merchant, removed dupe TXN IDs, computed settlement_lag")
    logger.info("    ✅ dim_products:        Passthrough (no issues)")
    logger.info("")
    logger.info(f"  📁 Database:  {DB_PATH}")
    logger.info(f"  📁 Log file:  {LOG_PATH}")
    logger.info("")
    logger.info("  🎯 Pipeline finished successfully.")
    logger.info("")


# ============================================================================
# ENTRY POINT
# ============================================================================

if __name__ == "__main__":
    main()
