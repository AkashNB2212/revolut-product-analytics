# 🏦 Revolut Product Analytics

**End-to-end product analytics for a neobank — from messy raw data to boardroom-ready insights.**

This project simulates a realistic Revolut-style analytics workflow: synthetic data generation with deliberate quality issues, an ETL pipeline that cleans and loads to SQLite, advanced SQL analysis, an interactive Streamlit dashboard, and a business insights memo with a fully designed A/B test.

---

## 🏗️ Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                        DATA PIPELINE                             │
│                                                                  │
│  generate_data.py       etl_pipeline.py       analysis_queries   │
│  ┌───────────┐         ┌──────────────┐       ┌──────────────┐  │
│  │  Faker /  │  CSV/   │   Extract    │       │  5 Advanced  │  │
│  │  NumPy    │──JSONL──│   Transform  │──SQL──│  Analytical  │  │
│  │  Synth.   │         │   Load       │       │  Queries     │  │
│  └───────────┘         └──────┬───────┘       └──────────────┘  │
│       │                       │                       │          │
│    /data/              revolut_analytics.db            │          │
│    5 source files      (SQLite, 6 tables)             │          │
│                               │                       │          │
│                    ┌──────────┴───────────┐            │          │
│                    │  Streamlit Dashboard │◄───────────┘          │
│                    │  5 interactive tabs  │                       │
│                    └──────────────────────┘                       │
│                               │                                  │
│                         INSIGHTS.md                              │
│                    Business memo + A/B test                       │
└──────────────────────────────────────────────────────────────────┘
```

---

## ⚙️ Tech Stack

| Layer | Technology |
|---|---|
| **Language** | Python 3.11 |
| **Data Generation** | Faker, NumPy, Pandas |
| **ETL & Database** | Pandas, SQLAlchemy, SQLite |
| **SQL Analysis** | CTEs, window functions (LAG, ROW_NUMBER, SUM OVER) |
| **Dashboard** | Streamlit, Plotly Express |
| **Version Control** | Git |

---

## 🚀 Quick Start

```bash
# 1. Clone and set up
git clone https://github.com/AkashNB2212/revolut-product-analytics.git
cd revolut-product-analytics
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# 2. Generate data and run ETL
python generate_data.py        # → creates 5 files in /data (106K+ rows)
python etl_pipeline.py         # → cleans and loads to output/revolut_analytics.db

# 3. Launch dashboard
cd dashboard && streamlit run app.py
```

Open **http://localhost:8501** in your browser.

---

## 📂 Project Structure

```
revolut-product-analytics/
│
├── generate_data.py          # Synthetic data generator (5 source files, 106K+ rows)
├── etl_pipeline.py           # Extract → Transform → Load pipeline with logging
├── analysis_queries.sql      # 5 production-grade analytical SQL queries
├── requirements.txt          # Python dependencies
├── INSIGHTS.md               # Business insights memo with A/B test design
├── README.md
├── .gitignore
│
├── data/                     # Generated source files (messy, pre-ETL)
│   ├── dim_users.csv              # 5,150 rows (3% duplicate IDs, 8% NULL device)
│   ├── fact_kyc_attempts.csv      # 20,452 rows (100 bot users, 8,750 bot attempts)
│   ├── raw_events.jsonl           # 30,725 events (5% missing props, session timeouts)
│   ├── fact_transactions.csv      # 50,469 rows (1% dupe TXNs, 15% NULL merchant)
│   └── dim_products.csv           # 10 products
│
├── output/                   # ETL outputs
│   ├── revolut_analytics.db       # Clean SQLite database (6 tables)
│   └── etl_pipeline.log          # Full pipeline execution log
│
├── dashboard/                # Streamlit dashboard
│   └── app.py                     # 5-tab interactive dashboard
│
└── images/                   # Dashboard screenshots
    └── ...
```

---

## 📊 SQL Highlights

The `analysis_queries.sql` file contains 5 advanced queries demonstrating:

| # | Query | Techniques Used |
|---|---|---|
| 1 | **Sessionized Activation Funnel** | `LAG()` window function, session detection (30-min gap), multi-stage funnel |
| 2 | **Feature Sequencing & Premium Conversion** | `ROW_NUMBER()`, self-join on feature pairs, conditional aggregation |
| 3 | **Weekly Cohort Retention** | Recursive CTE for week series, survival curve via `CROSS JOIN`, `JULIANDAY()` math |
| 4 | **Revenue Attribution** | `CASE WHEN` fee schedules, subscription × user-count cross join, ASC 606 recognition |
| 5 | **User Journey Detective** | `UNION ALL` across 3 tables, parameterized `:user_id`, `ROW_NUMBER()` timeline |

---

## 🖥️ Dashboard Tabs

| Tab | Description |
|---|---|
| 📊 **Executive Summary** | KPI cards (MAU, ARPU, Churn, Premium %), WAU trend, country & channel charts |
| 🔍 **Funnel Explorer** | Dynamic funnel with cohort/channel/deposit filters, conversion-by-country table |
| 👤 **User Journey Detective** | Per-user color-coded timeline (events 🟢, KYC 🟡, transactions 🔵) |
| 🔄 **Feature Sequencing** | Heatmap of feature pairs → premium conversion %, country filter |
| 💰 **Revenue Breakdown** | Stacked area chart by product line, revenue data table, recognition policy note |

### Screenshots

> _Add screenshots to the `/images` folder and uncomment below:_

<!--
![Executive Summary](images/executive_summary.png)
![Funnel Explorer](images/funnel_explorer.png)
![User Journey](images/user_journey.png)
-->

---

## 🔑 Key Findings

1. **The Activation Cliff** — 82% of users who complete KYC but don't top up in the same session never return. Recommendation: pre-fund $2 "Instant Balance" upon KYC (projected 15% lift in activation).

2. **Vault Retention Signal** — Users who create a Vault in week 1 show 2.3× higher 90-day retention. Recommendation: post-KYC Vault nudge with $5 match (+8pp retention), validated via A/B test.

3. **FX → Premium Gateway** — FX users convert to Premium at 4× the rate of card-only users. Recommendation: offer 1 free FX transaction after 5th card payment (projected 165 new Premium subs/month).

📄 Full analysis with A/B test design: [`INSIGHTS.md`](INSIGHTS.md)

---

## 🧪 Data Quality Issues (Intentional)

The synthetic data includes **deliberate messiness** to simulate real-world challenges:

| Issue | File | Handling in ETL |
|---|---|---|
| 7.7% NULL `device_type` | `dim_users.csv` | Imputed as `'unknown'` |
| 3% duplicate `user_id` | `dim_users.csv` | Deduplicated (kept latest `signup_date`) |
| 2% bot users (50+ KYC/hour) | `fact_kyc_attempts.csv` | Flagged with `is_bot` column |
| 5% missing event properties | `raw_events.jsonl` | Tracked via `has_properties` flag |
| 1% duplicate `transaction_id` | `fact_transactions.csv` | Removed (kept first occurrence) |
| 19.9% late settlements | `fact_transactions.csv` | `settlement_lag_days` computed; revenue on `transaction_date` |

---

## 👤 Author

**Akash Nileem Borgohain**

- 🔗 [LinkedIn](https://www.linkedin.com/in/akash-nileem-borgohain-3247b5310/)
- 📧 akashnileemborgohain412@gmail.com

---

## 📜 License

This project is for educational and portfolio demonstration purposes. The data is entirely synthetic — no real user data is used.
