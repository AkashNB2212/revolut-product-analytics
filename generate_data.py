#!/usr/bin/env python3
"""
generate_data.py — Synthetic Data Generator for Revolut-like Neobank Analytics
================================================================================
Generates 5 deliberately messy datasets simulating a fintech product analytics
pipeline. Built-in data quality issues mirror real-world ingestion challenges:
  • NULL fields, duplicate IDs, bot traffic
  • Late-arriving settlement data, session timeouts
  • Weighted categorical distributions

Outputs (written to ./data/):
  1. dim_users.csv          — 5 000 user dimension records
  2. fact_kyc_attempts.csv  — KYC verification attempts (Poisson-distributed)
  3. raw_events.jsonl       — 30 000+ product events (JSON Lines)
  4. fact_transactions.csv  — 50 000+ financial transactions
  5. dim_products.csv       — 10 product dimension records

Usage:
    python generate_data.py

Reproducibility: numpy seed=42, random seed=42
Date range:      2026-02-01 → 2026-07-31
"""

import os
import json
import uuid
import random
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from faker import Faker

# ============================================================================
# CONFIGURATION
# ============================================================================

SEED = 42
np.random.seed(SEED)
random.seed(SEED)
fake = Faker()
Faker.seed(SEED)

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(DATA_DIR, exist_ok=True)

# Date boundaries
DATE_START = datetime(2026, 2, 1)
DATE_END = datetime(2026, 7, 31)
DATE_RANGE_DAYS = (DATE_END - DATE_START).days  # 180 days

# User counts
NUM_USERS = 5000
DUPLICATE_USER_PCT = 0.03       # 3% duplicate user_ids
NULL_DEVICE_PCT = 0.08          # 8% NULL device_type

# KYC config
KYC_POISSON_LAMBDA = 2.3
BOT_USER_PCT = 0.02             # 2% bot users with 50+ attempts in 1 hour

# Events config
TARGET_EVENTS = 30000
MISSING_PROPERTIES_PCT = 0.05   # 5% missing event properties
SESSION_TIMEOUT_PCT = 0.03      # 3% session timeout duplicates

# Transactions config
TARGET_TRANSACTIONS = 50000
NULL_MERCHANT_PCT = 0.15        # 15% NULL merchant_category
LATE_SETTLEMENT_PCT = 0.20      # 20% have settlement 1-3 days late
DUPLICATE_TXN_PCT = 0.01        # 1% duplicate transaction_ids

# Country weights
COUNTRIES_WEIGHTED = {
    "UK": 0.40,
    "Germany": 0.07, "France": 0.07, "Spain": 0.06, "Netherlands": 0.05,  # EU = 25%
    "US": 0.15,
    "Singapore": 0.10,
    "Japan": 0.03, "Australia": 0.04, "Brazil": 0.03,  # Other = 10%
}
COUNTRY_NAMES = list(COUNTRIES_WEIGHTED.keys())
COUNTRY_WEIGHTS = list(COUNTRIES_WEIGHTED.values())

# Plan weights
PLAN_TYPES = ["Standard", "Premium", "Metal"]
PLAN_WEIGHTS = [0.85, 0.12, 0.03]

# Acquisition channels
CHANNELS = ["organic_search", "paid_social", "referral", "app_store", "influencer", "tv_campaign"]

# Device types
DEVICE_TYPES = ["iOS", "Android", "Web"]

# KYC statuses
KYC_STATUSES = ["success", "failed_document_unclear", "failed_expired_id", "timeout"]
KYC_STATUS_WEIGHTS = [0.55, 0.20, 0.15, 0.10]

# Event names (ordered by typical funnel position)
EVENT_NAMES = [
    "app_open", "signup_start", "signup_complete",
    "kyc_start", "kyc_complete",
    "first_topup", "first_transaction",
    "vault_create", "crypto_view", "premium_upgrade_complete",
]

# Transaction types
TXN_TYPES = ["card_payment", "p2p_transfer", "fx_exchange", "crypto_buy", "crypto_sell", "topup"]
TXN_TYPE_WEIGHTS = [0.40, 0.20, 0.15, 0.10, 0.05, 0.10]

# Merchant categories (for card_payment type)
MERCHANT_CATEGORIES = [
    "groceries", "restaurants", "transportation", "entertainment",
    "shopping", "travel", "utilities", "healthcare", "education", "subscriptions",
]

# Currencies
CURRENCIES = ["GBP", "EUR", "USD", "SGD", "JPY", "AUD", "BRL", "CHF"]
CURRENCY_WEIGHTS = [0.35, 0.25, 0.20, 0.10, 0.03, 0.03, 0.02, 0.02]

# Transaction statuses
TXN_STATUSES = ["completed", "pending", "declined", "reversed"]
TXN_STATUS_WEIGHTS = [0.85, 0.07, 0.05, 0.03]


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def random_datetime(start: datetime, end: datetime) -> datetime:
    """Return a random datetime between start and end (inclusive)."""
    delta = end - start
    random_seconds = random.randint(0, int(delta.total_seconds()))
    return start + timedelta(seconds=random_seconds)


def generate_uuid() -> str:
    """Generate a deterministic-ish UUID-style ID."""
    return str(uuid.uuid4())


def print_section(title: str) -> None:
    """Pretty-print a section header."""
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def print_quality_warning(icon: str, message: str) -> None:
    """Print a data quality warning."""
    print(f"  ⚠️  {icon} {message}")


# ============================================================================
# FILE 1: dim_users.csv — User Dimension Table
# ============================================================================

def generate_dim_users() -> pd.DataFrame:
    """
    Generate 5000 user records with deliberate messiness:
      - 8% NULL device_type
      - 3% duplicate user_ids
      - Weighted country and plan distributions
    """
    print_section("FILE 1: dim_users.csv")

    records = []
    for i in range(NUM_USERS):
        user_id = f"USR-{i+1:06d}"
        signup_date = random_datetime(DATE_START, DATE_END).strftime("%Y-%m-%d")
        country = np.random.choice(COUNTRY_NAMES, p=COUNTRY_WEIGHTS)
        channel = random.choice(CHANNELS)
        device = random.choice(DEVICE_TYPES)
        plan = np.random.choice(PLAN_TYPES, p=PLAN_WEIGHTS)

        records.append({
            "user_id": user_id,
            "signup_date": signup_date,
            "country": country,
            "acquisition_channel": channel,
            "device_type": device,
            "plan_type": plan,
        })

    df = pd.DataFrame(records)

    # --- Inject 8% NULL device_type ---
    null_mask = np.random.random(len(df)) < NULL_DEVICE_PCT
    null_count = null_mask.sum()
    df.loc[null_mask, "device_type"] = np.nan

    # --- Inject 3% duplicate user_ids (copy random rows, keep their user_id) ---
    num_dupes = int(len(df) * DUPLICATE_USER_PCT)
    dupe_indices = np.random.choice(df.index, size=num_dupes, replace=False)
    dupe_rows = df.loc[dupe_indices].copy()
    # Slightly alter signup_date to simulate re-registration attempts
    dupe_rows["signup_date"] = dupe_rows["signup_date"].apply(
        lambda d: (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=random.randint(1, 14))).strftime("%Y-%m-%d")
    )
    df = pd.concat([df, dupe_rows], ignore_index=True)

    # Shuffle to spread duplicates throughout the file
    df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)

    # --- Save ---
    path = os.path.join(DATA_DIR, "dim_users.csv")
    df.to_csv(path, index=False)

    # --- Report ---
    print(f"  ✅ Rows written: {len(df):,}")
    print(f"  📊 Unique user_ids: {df['user_id'].nunique():,}")
    print_quality_warning("NULL", f"device_type NULLs: {null_count} ({null_count/len(df)*100:.1f}%)")
    print_quality_warning("DUPE", f"Duplicate user_id rows: {num_dupes} ({num_dupes/len(df)*100:.1f}%)")
    print(f"  📊 Country distribution (top 5):")
    for country, pct in df["country"].value_counts(normalize=True).head(5).items():
        print(f"       {country:>15s}: {pct*100:5.1f}%")
    print(f"  📊 Plan distribution:")
    for plan, pct in df["plan_type"].value_counts(normalize=True).items():
        print(f"       {plan:>15s}: {pct*100:5.1f}%")

    return df


# ============================================================================
# FILE 2: fact_kyc_attempts.csv — KYC Verification Attempts
# ============================================================================

def generate_fact_kyc(user_ids: list) -> pd.DataFrame:
    """
    Generate KYC attempt records with:
      - Poisson-distributed attempts per user (lambda=2.3)
      - 2% bot users with 50+ attempts crammed into 1 hour
      - Realistic status distribution with failure reasons
    """
    print_section("FILE 2: fact_kyc_attempts.csv")

    unique_users = list(set(user_ids))
    num_bot_users = int(len(unique_users) * BOT_USER_PCT)
    bot_users = set(np.random.choice(unique_users, size=num_bot_users, replace=False))

    records = []
    attempt_counter = 0

    for uid in unique_users:
        if uid in bot_users:
            # --- Bot users: 50-120 attempts within a 1-hour window ---
            num_attempts = random.randint(50, 120)
            base_time = random_datetime(DATE_START, DATE_END)
            for j in range(num_attempts):
                attempt_counter += 1
                ts = base_time + timedelta(seconds=random.randint(0, 3600))
                status = np.random.choice(KYC_STATUSES, p=KYC_STATUS_WEIGHTS)
                failure_reason = status if status != "success" else np.nan
                records.append({
                    "user_id": uid,
                    "attempt_id": f"KYC-{attempt_counter:08d}",
                    "attempt_timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "status": status,
                    "failure_reason": failure_reason,
                })
        else:
            # --- Normal users: Poisson-distributed attempts ---
            num_attempts = max(1, np.random.poisson(KYC_POISSON_LAMBDA))
            base_date = random_datetime(DATE_START, DATE_END)
            for j in range(num_attempts):
                attempt_counter += 1
                # Spread attempts over days (retry pattern)
                ts = base_date + timedelta(
                    days=random.randint(0, 7),
                    hours=random.randint(6, 22),
                    minutes=random.randint(0, 59),
                )
                status = np.random.choice(KYC_STATUSES, p=KYC_STATUS_WEIGHTS)
                failure_reason = status if status != "success" else np.nan
                records.append({
                    "user_id": uid,
                    "attempt_id": f"KYC-{attempt_counter:08d}",
                    "attempt_timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "status": status,
                    "failure_reason": failure_reason,
                })

    df = pd.DataFrame(records)
    df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)

    # --- Save ---
    path = os.path.join(DATA_DIR, "fact_kyc_attempts.csv")
    df.to_csv(path, index=False)

    # --- Report ---
    bot_attempts = df[df["user_id"].isin(bot_users)]
    print(f"  ✅ Rows written: {len(df):,}")
    print(f"  📊 Unique users with KYC attempts: {df['user_id'].nunique():,}")
    print(f"  📊 Avg attempts/user (non-bot): {df[~df['user_id'].isin(bot_users)].groupby('user_id').size().mean():.1f}")
    print_quality_warning("BOT", f"Bot users: {num_bot_users} with {len(bot_attempts):,} total attempts")
    print(f"  📊 Status distribution:")
    for status, pct in df["status"].value_counts(normalize=True).items():
        print(f"       {status:>25s}: {pct*100:5.1f}%")

    return df


# ============================================================================
# FILE 3: raw_events.jsonl — Product Analytics Events (JSON Lines)
# ============================================================================

def generate_raw_events(user_ids: list) -> int:
    """
    Generate 30000+ product events as JSON Lines with:
      - ~5% missing event properties
      - Session timeout simulation (same event repeated 3 days apart)
      - Realistic funnel-based event distribution
    """
    print_section("FILE 3: raw_events.jsonl")

    unique_users = list(set(user_ids))
    path = os.path.join(DATA_DIR, "raw_events.jsonl")

    # Event weights: top-of-funnel events are more frequent
    event_weights = [0.25, 0.12, 0.10, 0.10, 0.08, 0.10, 0.10, 0.05, 0.07, 0.03]

    total_events = 0
    missing_props_count = 0
    timeout_dupes_count = 0

    with open(path, "w") as f:
        # Generate enough events to exceed 30000
        events_per_user = max(6, TARGET_EVENTS // len(unique_users))

        for uid in unique_users:
            num_events = np.random.poisson(events_per_user)
            num_events = max(1, num_events)
            base_date = random_datetime(DATE_START, DATE_END)

            for _ in range(num_events):
                event_name = np.random.choice(EVENT_NAMES, p=event_weights)
                ts = base_date + timedelta(
                    days=random.randint(0, 30),
                    hours=random.randint(0, 23),
                    minutes=random.randint(0, 59),
                    seconds=random.randint(0, 59),
                )

                # Build event properties based on event type
                properties = _build_event_properties(event_name)

                # --- Inject ~5% missing properties ---
                if random.random() < MISSING_PROPERTIES_PCT and properties:
                    keys_to_remove = random.sample(
                        list(properties.keys()),
                        k=min(random.randint(1, 2), len(properties))
                    )
                    for k in keys_to_remove:
                        del properties[k]
                    missing_props_count += 1

                event = {
                    "event_id": generate_uuid(),
                    "user_id": uid,
                    "event_name": event_name,
                    "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "properties": properties,
                }
                f.write(json.dumps(event) + "\n")
                total_events += 1

                # --- Session timeout simulation: ~3% chance of duplicate 3 days later ---
                if random.random() < SESSION_TIMEOUT_PCT:
                    timeout_ts = ts + timedelta(days=3, seconds=random.randint(0, 300))
                    timeout_event = {
                        "event_id": generate_uuid(),
                        "user_id": uid,
                        "event_name": event_name,
                        "timestamp": timeout_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "properties": properties,  # Same properties = exact duplicate content
                    }
                    f.write(json.dumps(timeout_event) + "\n")
                    total_events += 1
                    timeout_dupes_count += 1

    # --- Report ---
    print(f"  ✅ Events written: {total_events:,}")
    print(f"  📊 Unique users with events: {len(unique_users):,}")
    print_quality_warning("NULL", f"Events with missing properties: {missing_props_count:,} ({missing_props_count/total_events*100:.1f}%)")
    print_quality_warning("TIMEOUT", f"Session timeout duplicates: {timeout_dupes_count:,} ({timeout_dupes_count/total_events*100:.1f}%)")

    return total_events


def _build_event_properties(event_name: str) -> dict:
    """Build realistic properties dict for a given event type."""
    props = {
        "session_id": generate_uuid()[:8],
        "platform": random.choice(["iOS", "Android", "Web"]),
    }

    if event_name == "app_open":
        props["app_version"] = random.choice(["9.1.0", "9.2.1", "9.3.0", "10.0.0-beta"])
        props["os_version"] = random.choice(["iOS 18.2", "Android 15", "Windows 11", "macOS 15"])

    elif event_name in ("signup_start", "signup_complete"):
        props["referral_code"] = fake.bothify("REV-####-??").upper() if random.random() > 0.7 else None
        props["signup_method"] = random.choice(["email", "google_sso", "apple_sso"])

    elif event_name in ("kyc_start", "kyc_complete"):
        props["document_type"] = random.choice(["passport", "drivers_license", "national_id"])
        props["selfie_taken"] = random.choice([True, False])

    elif event_name == "first_topup":
        props["amount"] = round(random.uniform(10, 500), 2)
        props["currency"] = random.choice(["GBP", "EUR", "USD"])
        props["method"] = random.choice(["bank_transfer", "debit_card", "apple_pay", "google_pay"])

    elif event_name == "first_transaction":
        props["amount"] = round(random.uniform(1, 200), 2)
        props["currency"] = random.choice(["GBP", "EUR", "USD"])
        props["merchant"] = fake.company()

    elif event_name == "vault_create":
        props["vault_name"] = random.choice(["Holiday Fund", "Emergency", "New Car", "Savings", "Wedding"])
        props["target_amount"] = random.choice([500, 1000, 2500, 5000, 10000])

    elif event_name == "crypto_view":
        props["coin"] = random.choice(["BTC", "ETH", "SOL", "DOGE", "ADA", "XRP"])
        props["action"] = random.choice(["view_chart", "view_details", "view_news"])

    elif event_name == "premium_upgrade_complete":
        props["from_plan"] = "Standard"
        props["to_plan"] = random.choice(["Premium", "Metal"])
        props["annual_billing"] = random.choice([True, False])

    return props


# ============================================================================
# FILE 4: fact_transactions.csv — Financial Transactions
# ============================================================================

def generate_fact_transactions(user_ids: list) -> pd.DataFrame:
    """
    Generate 50000+ transaction records with:
      - 15% NULL merchant_category
      - 20% late settlement dates (1-3 days after transaction_date)
      - 1% duplicate transaction_ids
      - Realistic amount distributions by transaction type
    """
    print_section("FILE 4: fact_transactions.csv")

    unique_users = list(set(user_ids))
    records = []
    txn_counter = 0

    # Each user gets a variable number of transactions
    txns_per_user = max(10, TARGET_TRANSACTIONS // len(unique_users))

    for uid in unique_users:
        num_txns = max(1, np.random.poisson(txns_per_user))
        user_base_date = random_datetime(DATE_START, DATE_END)

        for _ in range(num_txns):
            txn_counter += 1
            txn_type = np.random.choice(TXN_TYPES, p=TXN_TYPE_WEIGHTS)
            txn_date = user_base_date + timedelta(
                days=random.randint(0, 60),
                hours=random.randint(0, 23),
                minutes=random.randint(0, 59),
            )

            # Amount distribution varies by type
            amount = _generate_amount(txn_type)

            currency = np.random.choice(CURRENCIES, p=CURRENCY_WEIGHTS)
            status = np.random.choice(TXN_STATUSES, p=TXN_STATUS_WEIGHTS)

            # Merchant category: only for card_payment type, with 15% NULL
            if txn_type == "card_payment":
                if random.random() < NULL_MERCHANT_PCT:
                    merchant_cat = np.nan
                else:
                    merchant_cat = random.choice(MERCHANT_CATEGORIES)
            else:
                merchant_cat = np.nan  # Non-card transactions don't have merchant category

            # Settlement date: same day for most, 1-3 days late for 20%
            if random.random() < LATE_SETTLEMENT_PCT:
                settlement_date = (txn_date + timedelta(days=random.randint(1, 3))).strftime("%Y-%m-%d")
            else:
                settlement_date = txn_date.strftime("%Y-%m-%d")

            records.append({
                "transaction_id": f"TXN-{txn_counter:08d}",
                "user_id": uid,
                "transaction_date": txn_date.strftime("%Y-%m-%d %H:%M:%S"),
                "settlement_date": settlement_date,
                "type": txn_type,
                "amount": amount,
                "currency": currency,
                "merchant_category": merchant_cat,
                "status": status,
            })

    df = pd.DataFrame(records)

    # --- Inject 1% duplicate transaction_ids ---
    num_dupes = int(len(df) * DUPLICATE_TXN_PCT)
    dupe_indices = np.random.choice(df.index, size=num_dupes, replace=False)
    dupe_rows = df.loc[dupe_indices].copy()
    # Slightly alter the timestamp to simulate double-charge
    dupe_rows["transaction_date"] = dupe_rows["transaction_date"].apply(
        lambda d: (datetime.strptime(d, "%Y-%m-%d %H:%M:%S") + timedelta(seconds=random.randint(1, 30))).strftime("%Y-%m-%d %H:%M:%S")
    )
    df = pd.concat([df, dupe_rows], ignore_index=True)

    # Shuffle
    df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)

    # --- Save ---
    path = os.path.join(DATA_DIR, "fact_transactions.csv")
    df.to_csv(path, index=False)

    # --- Report ---
    card_payments = df[df["type"] == "card_payment"]
    card_null_merchant = card_payments["merchant_category"].isna().sum()
    late_settlements = (df["settlement_date"] != df["transaction_date"].str[:10]).sum()

    print(f"  ✅ Rows written: {len(df):,}")
    print(f"  📊 Unique transaction_ids: {df['transaction_id'].nunique():,}")
    print(f"  📊 Unique users: {df['user_id'].nunique():,}")
    print_quality_warning("NULL", f"NULL merchant_category (card payments): {card_null_merchant:,} / {len(card_payments):,} ({card_null_merchant/max(1,len(card_payments))*100:.1f}%)")
    print_quality_warning("LATE", f"Late settlement rows: {late_settlements:,} ({late_settlements/len(df)*100:.1f}%)")
    print_quality_warning("DUPE", f"Duplicate transaction_id rows: {num_dupes:,} ({num_dupes/len(df)*100:.1f}%)")
    print(f"  📊 Transaction type distribution:")
    for t, pct in df["type"].value_counts(normalize=True).items():
        print(f"       {t:>20s}: {pct*100:5.1f}%")
    print(f"  📊 Avg amount: £{df['amount'].mean():.2f}  |  Median: £{df['amount'].median():.2f}")

    return df


def _generate_amount(txn_type: str) -> float:
    """Generate a realistic transaction amount based on type."""
    if txn_type == "card_payment":
        # Log-normal: mostly small purchases, occasional big ones
        return round(np.random.lognormal(mean=2.5, sigma=1.2), 2)
    elif txn_type == "p2p_transfer":
        return round(np.random.lognormal(mean=3.0, sigma=1.0), 2)
    elif txn_type == "fx_exchange":
        return round(np.random.lognormal(mean=4.0, sigma=1.5), 2)
    elif txn_type in ("crypto_buy", "crypto_sell"):
        return round(np.random.lognormal(mean=3.5, sigma=1.8), 2)
    elif txn_type == "topup":
        # Topups tend to be round numbers
        return float(random.choice([10, 20, 25, 50, 100, 200, 250, 500, 1000]))
    else:
        return round(random.uniform(1, 500), 2)


# ============================================================================
# FILE 5: dim_products.csv — Product Dimension Table
# ============================================================================

def generate_dim_products() -> pd.DataFrame:
    """
    Generate a static product dimension table with 10 Revolut-like products.
    """
    print_section("FILE 5: dim_products.csv")

    products = [
        {"product_id": "PROD-001", "product_name": "Vaults",              "category": "savings",    "launch_date": "2026-02-01", "is_active": True},
        {"product_id": "PROD-002", "product_name": "Crypto Trading",      "category": "investing",  "launch_date": "2026-02-01", "is_active": True},
        {"product_id": "PROD-003", "product_name": "Stock Trading",       "category": "investing",  "launch_date": "2026-03-15", "is_active": True},
        {"product_id": "PROD-004", "product_name": "FX Exchange",         "category": "payments",   "launch_date": "2026-02-01", "is_active": True},
        {"product_id": "PROD-005", "product_name": "Disposable Cards",    "category": "security",   "launch_date": "2026-02-01", "is_active": True},
        {"product_id": "PROD-006", "product_name": "Budgeting Tool",      "category": "finance",    "launch_date": "2026-04-01", "is_active": True},
        {"product_id": "PROD-007", "product_name": "Rewards",             "category": "loyalty",    "launch_date": "2026-05-10", "is_active": True},
        {"product_id": "PROD-008", "product_name": "Lounge Access",       "category": "lifestyle",  "launch_date": "2026-02-01", "is_active": False},
        {"product_id": "PROD-009", "product_name": "Travel Insurance",    "category": "insurance",  "launch_date": "2026-03-01", "is_active": True},
        {"product_id": "PROD-010", "product_name": "Metal Card",          "category": "premium",    "launch_date": "2026-02-01", "is_active": True},
    ]

    df = pd.DataFrame(products)

    # --- Save ---
    path = os.path.join(DATA_DIR, "dim_products.csv")
    df.to_csv(path, index=False)

    # --- Report ---
    print(f"  ✅ Rows written: {len(df):,}")
    print(f"  📊 Active products: {df['is_active'].sum()}")
    print(f"  📊 Categories: {', '.join(df['category'].unique())}")

    return df


# ============================================================================
# MAIN ORCHESTRATOR
# ============================================================================

def main():
    print("\n" + "🏦" * 35)
    print("  REVOLUT ANALYTICS — SYNTHETIC DATA GENERATOR")
    print("  Seed: 42  |  Date range: 2026-02-01 → 2026-07-31")
    print("  Output directory:", DATA_DIR)
    print("🏦" * 35)

    # --- Generate all datasets ---
    df_users = generate_dim_users()
    user_ids = df_users["user_id"].tolist()

    df_kyc = generate_fact_kyc(user_ids)
    num_events = generate_raw_events(user_ids)
    df_txns = generate_fact_transactions(user_ids)
    df_products = generate_dim_products()

    # --- Final summary ---
    print_section("GENERATION COMPLETE — SUMMARY")
    print(f"  📁 Output directory: {DATA_DIR}")
    print(f"  ┌─────────────────────────────────┬──────────────┐")
    print(f"  │ File                            │ Rows         │")
    print(f"  ├─────────────────────────────────┼──────────────┤")
    print(f"  │ dim_users.csv                   │ {len(df_users):>12,} │")
    print(f"  │ fact_kyc_attempts.csv            │ {len(df_kyc):>12,} │")
    print(f"  │ raw_events.jsonl                │ {num_events:>12,} │")
    print(f"  │ fact_transactions.csv            │ {len(df_txns):>12,} │")
    print(f"  │ dim_products.csv                │ {len(df_products):>12,} │")
    print(f"  └─────────────────────────────────┴──────────────┘")

    total_rows = len(df_users) + len(df_kyc) + num_events + len(df_txns) + len(df_products)
    print(f"\n  🎯 Total records generated: {total_rows:,}")

    print(f"\n  ⚠️  DATA QUALITY ISSUES INJECTED (by design):")
    print(f"      • dim_users:         {NULL_DEVICE_PCT*100:.0f}% NULL device, {DUPLICATE_USER_PCT*100:.0f}% dupe IDs")
    print(f"      • fact_kyc_attempts:  {BOT_USER_PCT*100:.0f}% bot users (50+ attempts/hour)")
    print(f"      • raw_events:        {MISSING_PROPERTIES_PCT*100:.0f}% missing props, {SESSION_TIMEOUT_PCT*100:.0f}% session timeouts")
    print(f"      • fact_transactions:  {NULL_MERCHANT_PCT*100:.0f}% NULL merchant, {DUPLICATE_TXN_PCT*100:.0f}% dupe TXN IDs, {LATE_SETTLEMENT_PCT*100:.0f}% late settlement")
    print(f"\n  ✅ All files saved to: {DATA_DIR}/")
    print()


if __name__ == "__main__":
    main()
