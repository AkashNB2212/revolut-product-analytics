#!/usr/bin/env python3
"""
Revolut Product Analytics Dashboard
====================================
A 5-tab Streamlit dashboard connected to revolut_analytics.db.

Tabs:
  1. 📊 Executive Summary   — KPIs, WAU trend, country & channel breakdowns
  2. 🔍 Funnel Explorer      — Dynamic activation funnel with cohort filters
  3. 👤 User Journey Detective — Per-user chronological timeline
  4. 🔄 Feature Sequencing    — Feature-pair adoption → premium conversion
  5. 💰 Revenue Breakdown     — Monthly revenue by product line

Run:
    cd dashboard && streamlit run app.py
"""

import os
import sys
import textwrap

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import create_engine, text

# ============================================================================
# DATABASE CONNECTION
# ============================================================================

# Resolve path: dashboard/app.py → ../output/revolut_analytics.db
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_DB_PATH = os.path.join(_THIS_DIR, "..", "output", "revolut_analytics.db")
_DB_PATH = os.path.normpath(_DB_PATH)

if not os.path.exists(_DB_PATH):
    st.error(f"Database not found at `{_DB_PATH}`. Run `python etl_pipeline.py` first.")
    st.stop()

ENGINE = create_engine(f"sqlite:///{_DB_PATH}", echo=False)

# ============================================================================
# DESIGN TOKENS
# ============================================================================

# Revolut-inspired palette
COLORS = {
    "primary": "#0066FF",
    "secondary": "#6C63FF",
    "accent": "#00D09C",
    "warning": "#FF9F43",
    "danger": "#FF6B6B",
    "text": "#1A1A2E",
    "muted": "#8892A0",
    "surface": "#F7F8FA",
    "card_bg": "#FFFFFF",
}

# Chart color sequence
COLOR_SEQ = ["#0066FF", "#6C63FF", "#00D09C", "#FF9F43", "#FF6B6B", "#36A2EB", "#9966FF", "#FF6384"]

# Plotly layout defaults
PLOTLY_LAYOUT = dict(
    font=dict(family="Inter, system-ui, sans-serif", color=COLORS["text"]),
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=40, r=20, t=50, b=40),
    hoverlabel=dict(bgcolor="white", font_size=13),
)


# ============================================================================
# PAGE CONFIG & CUSTOM CSS
# ============================================================================

st.set_page_config(
    page_title="Revolut Analytics",
    page_icon="🏦",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

    /* Global */
    html, body, [class*="css"] {
        font-family: 'Inter', system-ui, -apple-system, sans-serif;
    }
    .main .block-container {
        padding-top: 2rem;
        max-width: 1400px;
    }

    /* Metric cards */
    [data-testid="stMetric"] {
        background: linear-gradient(135deg, #FFFFFF 0%, #F7F8FA 100%);
        border: 1px solid #E8ECF1;
        border-radius: 16px;
        padding: 1.2rem 1.5rem;
        box-shadow: 0 2px 12px rgba(0,0,0,0.04);
        transition: transform 0.2s ease, box-shadow 0.2s ease;
    }
    [data-testid="stMetric"]:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba(0,102,255,0.10);
    }
    [data-testid="stMetricLabel"] {
        font-weight: 600 !important;
        color: #8892A0 !important;
        font-size: 0.85rem !important;
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }
    [data-testid="stMetricValue"] {
        font-weight: 800 !important;
        color: #1A1A2E !important;
        font-size: 1.8rem !important;
    }

    /* Sidebar */
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #0A0E27 0%, #131842 100%);
    }
    [data-testid="stSidebar"] * {
        color: #E0E4EC !important;
    }
    [data-testid="stSidebar"] .stRadio label {
        font-weight: 500;
        padding: 0.4rem 0;
    }

    /* Tabs */
    .stTabs [data-baseweb="tab-list"] {
        gap: 0.5rem;
        border-bottom: 2px solid #E8ECF1;
    }
    .stTabs [data-baseweb="tab"] {
        font-weight: 600;
        font-size: 0.95rem;
        padding: 0.7rem 1.2rem;
        border-radius: 8px 8px 0 0;
    }
    .stTabs [aria-selected="true"] {
        background: linear-gradient(135deg, #0066FF11, #6C63FF11);
        border-bottom: 3px solid #0066FF;
    }

    /* Timeline card styles */
    .timeline-event { border-left: 4px solid #00D09C; padding: 0.6rem 1rem; margin-bottom: 0.5rem; background: #F0FFF8; border-radius: 0 8px 8px 0; }
    .timeline-kyc   { border-left: 4px solid #FF9F43; padding: 0.6rem 1rem; margin-bottom: 0.5rem; background: #FFF8F0; border-radius: 0 8px 8px 0; }
    .timeline-txn   { border-left: 4px solid #0066FF; padding: 0.6rem 1rem; margin-bottom: 0.5rem; background: #F0F6FF; border-radius: 0 8px 8px 0; }

    /* Insight box */
    .insight-box {
        background: linear-gradient(135deg, #0066FF08, #6C63FF12);
        border: 1px solid #0066FF30;
        border-radius: 12px;
        padding: 1.2rem 1.5rem;
        margin: 1rem 0;
    }
    .insight-box h4 { margin: 0 0 0.5rem 0; color: #0066FF; }

    /* Section headers */
    .section-header {
        font-size: 1.1rem;
        font-weight: 700;
        color: #1A1A2E;
        margin: 1.5rem 0 0.8rem 0;
        padding-bottom: 0.4rem;
        border-bottom: 2px solid #0066FF20;
    }

    /* Hide default Streamlit footer */
    footer { visibility: hidden; }
</style>
""", unsafe_allow_html=True)


# ============================================================================
# CACHED QUERY HELPERS
# ============================================================================

@st.cache_data(ttl=300, show_spinner=False)
def run_query(sql: str, params: dict = None) -> pd.DataFrame:
    """Execute a SQL query and return a DataFrame. Cached for 5 minutes."""
    try:
        with ENGINE.connect() as conn:
            df = pd.read_sql(text(sql), conn, params=params or {})
        return df
    except Exception as e:
        st.error(f"Query failed: {e}")
        return pd.DataFrame()


def make_chart(fig):
    """Apply consistent Plotly layout."""
    fig.update_layout(**PLOTLY_LAYOUT)
    fig.update_xaxes(showgrid=True, gridcolor="rgba(232,236,241,0.13)", gridwidth=1)
    fig.update_yaxes(showgrid=True, gridcolor="rgba(232,236,241,0.27)", gridwidth=1)
    return fig


# ============================================================================
# SIDEBAR
# ============================================================================

with st.sidebar:
    st.markdown("""
    <div style="text-align:center; padding: 1rem 0 1.5rem 0;">
        <h1 style="font-size:1.7rem; font-weight:800; margin:0;
                    background: linear-gradient(135deg, #0066FF, #6C63FF);
                    -webkit-background-clip: text; -webkit-text-fill-color: transparent;">
            🏦 Revolut Analytics
        </h1>
        <p style="font-size:0.8rem; color:#8892A0 !important; margin-top:0.3rem;">
            Product Intelligence Dashboard
        </p>
    </div>
    """, unsafe_allow_html=True)

    st.divider()

    # Navigation
    tab_selection = st.radio(
        "Navigate",
        [
            "📊 Executive Summary",
            "🔍 Funnel Explorer",
            "👤 User Journey Detective",
            "🔄 Feature Sequencing",
            "💰 Revenue Breakdown",
        ],
        label_visibility="collapsed",
    )

    st.divider()

    # Database info
    db_size_mb = os.path.getsize(_DB_PATH) / (1024 * 1024)
    st.caption(f"📁 DB: `revolut_analytics.db`")
    st.caption(f"💾 Size: {db_size_mb:.1f} MB")
    st.caption(f"📅 Data: Feb–Jul 2026")


# ============================================================================
# TAB 1: EXECUTIVE SUMMARY
# ============================================================================

if tab_selection == "📊 Executive Summary":
    st.markdown("## 📊 Executive Summary")
    st.caption("Key performance indicators and user distribution overview")

    with st.spinner("Loading metrics..."):
        # ── KPI 1: MAU ──
        df_mau = run_query("""
            SELECT COUNT(DISTINCT user_id) AS mau
            FROM fact_transactions
            WHERE transaction_date >= DATE('now', '-30 days')
              AND status = 'completed'
        """)

        # ── KPI 2: ARPU ──
        df_arpu = run_query("""
            WITH txn_rev AS (
                SELECT
                    SUM(CASE WHEN type = 'fx_exchange' THEN amount * 0.005 ELSE 0 END)
                  + SUM(CASE WHEN type = 'card_payment' THEN amount * 0.002 ELSE 0 END)
                  + SUM(CASE WHEN type IN ('crypto_buy','crypto_sell') THEN amount * 0.015 ELSE 0 END)
                    AS txn_revenue
                FROM fact_transactions
                WHERE status = 'completed'
            ),
            sub_rev AS (
                SELECT SUM(CASE
                    WHEN plan_type = 'Premium' THEN 6.99 * 6
                    WHEN plan_type = 'Metal' THEN 12.99 * 6
                    ELSE 0 END) AS sub_revenue
                FROM dim_users
            ),
            user_count AS (
                SELECT COUNT(DISTINCT user_id) AS total_users FROM dim_users
            )
            SELECT
                ROUND((t.txn_revenue + s.sub_revenue) / u.total_users, 2) AS arpu
            FROM txn_rev t, sub_rev s, user_count u
        """)

        # ── KPI 3: Churn Rate ──
        df_churn = run_query("""
            WITH active_last_30 AS (
                SELECT DISTINCT user_id
                FROM fact_transactions
                WHERE transaction_date >= DATE('now', '-30 days')
                  AND status = 'completed'
            )
            SELECT
                ROUND(
                    (SELECT COUNT(*) FROM dim_users WHERE user_id NOT IN (SELECT user_id FROM active_last_30))
                    * 100.0 / (SELECT COUNT(*) FROM dim_users)
                , 1) AS churn_rate
        """)

        # ── KPI 4: Premium Conversion ──
        df_premium = run_query("""
            SELECT
                ROUND(
                    SUM(CASE WHEN plan_type IN ('Premium', 'Metal') THEN 1 ELSE 0 END)
                    * 100.0 / COUNT(*)
                , 1) AS premium_pct
            FROM dim_users
        """)

    # ── Render KPI Cards ──
    k1, k2, k3, k4 = st.columns(4)
    mau_val = int(df_mau["mau"].iloc[0]) if not df_mau.empty else 0
    arpu_val = float(df_arpu["arpu"].iloc[0]) if not df_arpu.empty else 0
    churn_val = float(df_churn["churn_rate"].iloc[0]) if not df_churn.empty else 0
    prem_val = float(df_premium["premium_pct"].iloc[0]) if not df_premium.empty else 0

    k1.metric("Monthly Active Users", f"{mau_val:,}", help="Unique users with ≥1 completed txn in last 30 days")
    k2.metric("ARPU (6-month)", f"${arpu_val:.2f}", help="Avg revenue per user over the 6-month period")
    k3.metric("Churn Rate", f"{churn_val}%", delta=f"-{churn_val}%", delta_color="inverse", help="Users with 0 txns in last 30 days")
    k4.metric("Premium Conversion", f"{prem_val}%", help="Premium + Metal as % of all users")

    st.markdown("---")

    # ── Weekly Active Users Trend ──
    col_wau, col_country = st.columns([3, 2])

    with col_wau:
        st.markdown('<p class="section-header">📈 Weekly Active Users</p>', unsafe_allow_html=True)
        df_wau = run_query("""
            SELECT
                DATE(transaction_date, 'weekday 0', '-6 days') AS week,
                COUNT(DISTINCT user_id) AS wau
            FROM fact_transactions
            WHERE status = 'completed'
            GROUP BY week
            ORDER BY week
        """)
        if not df_wau.empty:
            fig_wau = px.area(
                df_wau, x="week", y="wau",
                labels={"week": "Week", "wau": "Active Users"},
                color_discrete_sequence=[COLORS["primary"]],
            )
            fig_wau.update_traces(
                fill="tozeroy",
                fillcolor="rgba(0,102,255,0.08)",
                line=dict(width=3),
            )
            fig_wau.update_layout(height=360)
            st.plotly_chart(make_chart(fig_wau), use_container_width=True)

    with col_country:
        st.markdown('<p class="section-header">🌍 Users by Country</p>', unsafe_allow_html=True)
        df_country = run_query("""
            SELECT country, COUNT(*) AS users
            FROM dim_users
            GROUP BY country
            ORDER BY users DESC
        """)
        if not df_country.empty:
            fig_country = px.bar(
                df_country, x="users", y="country",
                orientation="h",
                color="users",
                color_continuous_scale=["#E8ECF1", COLORS["primary"]],
                labels={"users": "Users", "country": ""},
            )
            fig_country.update_layout(
                height=360,
                showlegend=False,
                coloraxis_showscale=False,
                yaxis=dict(categoryorder="total ascending"),
            )
            fig_country.update_traces(
                texttemplate="%{x:,}", textposition="outside",
                marker_line_width=0,
            )
            st.plotly_chart(make_chart(fig_country), use_container_width=True)

    # ── Acquisition Channel ──
    st.markdown('<p class="section-header">📣 Users by Acquisition Channel</p>', unsafe_allow_html=True)
    df_channel = run_query("""
        SELECT acquisition_channel, COUNT(*) AS users
        FROM dim_users
        GROUP BY acquisition_channel
        ORDER BY users DESC
    """)
    if not df_channel.empty:
        fig_chan = px.bar(
            df_channel, x="acquisition_channel", y="users",
            color="acquisition_channel",
            color_discrete_sequence=COLOR_SEQ,
            labels={"acquisition_channel": "Channel", "users": "Users"},
        )
        fig_chan.update_traces(
            texttemplate="%{y:,}", textposition="outside",
            marker_line_width=0,
        )
        fig_chan.update_layout(height=340, showlegend=False)
        st.plotly_chart(make_chart(fig_chan), use_container_width=True)


# ============================================================================
# TAB 2: FUNNEL EXPLORER
# ============================================================================

elif tab_selection == "🔍 Funnel Explorer":
    st.markdown("## 🔍 Funnel Explorer")
    st.caption("Analyze activation funnel conversion by cohort, channel, and deposit size")

    # ── Filters ──
    f1, f2, f3 = st.columns(3)

    with f1:
        cohort_months = run_query("""
            SELECT DISTINCT STRFTIME('%Y-%m', signup_date) AS m
            FROM dim_users ORDER BY m
        """)
        month_options = ["All"] + cohort_months["m"].tolist() if not cohort_months.empty else ["All"]
        selected_month = st.selectbox("📅 Cohort Month", month_options)

    with f2:
        organic_only = st.toggle("🌱 Organic Only", value=False)

    with f3:
        min_deposit = st.slider("💵 Min First Deposit ($)", 0, 500, 0, step=10)

    # ── Build Funnel ──
    with st.spinner("Building funnel..."):
        # Build WHERE clause dynamically
        user_filters = []
        if selected_month != "All":
            user_filters.append(f"STRFTIME('%Y-%m', u.signup_date) = '{selected_month}'")
        if organic_only:
            user_filters.append("u.acquisition_channel = 'organic_search'")

        user_where = " AND ".join(user_filters) if user_filters else "1=1"

        deposit_filter = ""
        if min_deposit > 0:
            deposit_filter = f"""
                AND (e.event_name != 'first_topup'
                     OR CAST(JSON_EXTRACT(e.properties_json, '$.amount') AS REAL) >= {min_deposit}
                     OR e.properties_json IS NULL)
            """

        funnel_sql = f"""
            WITH eligible_users AS (
                SELECT u.user_id
                FROM dim_users u
                WHERE {user_where}
            ),
            funnel_events AS (
                SELECT e.user_id, e.event_name
                FROM raw_events e
                INNER JOIN eligible_users eu ON eu.user_id = e.user_id
                INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
                WHERE e.event_name IN (
                    'signup_complete', 'kyc_complete', 'first_topup',
                    'first_transaction', 'premium_upgrade_complete'
                )
                {deposit_filter}
            ),
            stage_counts AS (
                SELECT event_name, COUNT(DISTINCT user_id) AS users
                FROM funnel_events
                GROUP BY event_name
            ),
            base AS (
                SELECT users AS signup_users FROM stage_counts
                WHERE event_name = 'signup_complete'
            )
            SELECT
                CASE event_name
                    WHEN 'signup_complete' THEN 1
                    WHEN 'kyc_complete' THEN 2
                    WHEN 'first_topup' THEN 3
                    WHEN 'first_transaction' THEN 4
                    WHEN 'premium_upgrade_complete' THEN 5
                END AS stage_order,
                CASE event_name
                    WHEN 'signup_complete' THEN 'Signup'
                    WHEN 'kyc_complete' THEN 'KYC Complete'
                    WHEN 'first_topup' THEN 'First Topup'
                    WHEN 'first_transaction' THEN 'First Transaction'
                    WHEN 'premium_upgrade_complete' THEN 'Premium Upgrade'
                END AS stage,
                users,
                ROUND(users * 100.0 / b.signup_users, 1) AS conversion_pct
            FROM stage_counts
            CROSS JOIN base b
            ORDER BY stage_order
        """
        df_funnel = run_query(funnel_sql)

    if not df_funnel.empty and len(df_funnel) > 0:
        fig_funnel = go.Figure()

        # Gradient colors for funnel bars
        funnel_colors = ["#0066FF", "#4D8FFF", "#00D09C", "#36A2EB", "#6C63FF"]
        bar_colors = funnel_colors[:len(df_funnel)]

        fig_funnel.add_trace(go.Bar(
            x=df_funnel["stage"],
            y=df_funnel["users"],
            marker_color=bar_colors,
            marker_line_width=0,
            text=[f"{r['users']:,}<br><b>{r['conversion_pct']}%</b>" for _, r in df_funnel.iterrows()],
            textposition="outside",
            textfont=dict(size=13, family="Inter"),
        ))

        fig_funnel.update_layout(
            height=420,
            yaxis_title="Users",
            xaxis_title="",
            title=dict(
                text=f"Activation Funnel · {selected_month if selected_month != 'All' else 'All Cohorts'}"
                     + (" · Organic" if organic_only else "")
                     + (f" · Min ${min_deposit}" if min_deposit > 0 else ""),
                font=dict(size=15, color=COLORS["text"]),
            ),
        )
        st.plotly_chart(make_chart(fig_funnel), use_container_width=True)

        # ── Conversion by Country Table ──
        st.markdown('<p class="section-header">🌍 Conversion by Country</p>', unsafe_allow_html=True)

        country_funnel_sql = f"""
            WITH eligible_users AS (
                SELECT u.user_id, u.country
                FROM dim_users u
                WHERE {user_where}
            ),
            signups AS (
                SELECT eu.country, COUNT(DISTINCT e.user_id) AS signup_users
                FROM raw_events e
                INNER JOIN eligible_users eu ON eu.user_id = e.user_id
                INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
                WHERE e.event_name = 'signup_complete'
                GROUP BY eu.country
            ),
            txns AS (
                SELECT eu.country, COUNT(DISTINCT e.user_id) AS txn_users
                FROM raw_events e
                INNER JOIN eligible_users eu ON eu.user_id = e.user_id
                INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
                WHERE e.event_name = 'first_transaction'
                GROUP BY eu.country
            ),
            premium AS (
                SELECT eu.country, COUNT(DISTINCT e.user_id) AS prem_users
                FROM raw_events e
                INNER JOIN eligible_users eu ON eu.user_id = e.user_id
                INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
                WHERE e.event_name = 'premium_upgrade_complete'
                GROUP BY eu.country
            )
            SELECT
                s.country,
                s.signup_users,
                COALESCE(t.txn_users, 0) AS first_txn_users,
                ROUND(COALESCE(t.txn_users, 0) * 100.0 / s.signup_users, 1) AS txn_conversion_pct,
                COALESCE(p.prem_users, 0) AS premium_users,
                ROUND(COALESCE(p.prem_users, 0) * 100.0 / s.signup_users, 1) AS premium_conversion_pct
            FROM signups s
            LEFT JOIN txns t ON t.country = s.country
            LEFT JOIN premium p ON p.country = s.country
            ORDER BY s.signup_users DESC
        """
        df_country_funnel = run_query(country_funnel_sql)
        if not df_country_funnel.empty:
            st.dataframe(
                df_country_funnel.style.format({
                    "txn_conversion_pct": "{:.1f}%",
                    "premium_conversion_pct": "{:.1f}%",
                }),
                use_container_width=True,
                hide_index=True,
            )
    else:
        st.warning("No data found for the selected filters.")


# ============================================================================
# TAB 3: USER JOURNEY DETECTIVE
# ============================================================================

elif tab_selection == "👤 User Journey Detective":
    st.markdown("## 👤 User Journey Detective")
    st.caption("Enter a User ID to see their complete chronological journey across all systems")

    user_id_input = st.text_input(
        "🔎 Enter User ID",
        value="USR-000042",
        placeholder="e.g. USR-000042",
    )

    if user_id_input:
        with st.spinner(f"Loading journey for {user_id_input}..."):
            # ── User Profile ──
            df_profile = run_query("""
                SELECT user_id, signup_date, country, acquisition_channel,
                       device_type, plan_type
                FROM dim_users
                WHERE user_id = :uid
            """, {"uid": user_id_input})

            if df_profile.empty:
                st.error(f"User `{user_id_input}` not found in dim_users.")
                st.stop()

            p = df_profile.iloc[0]

            # Profile card
            st.markdown("---")
            pc1, pc2, pc3, pc4, pc5 = st.columns(5)
            pc1.metric("Country", p["country"])
            pc2.metric("Plan", p["plan_type"])
            pc3.metric("Signup", p["signup_date"])
            pc4.metric("Channel", str(p["acquisition_channel"]).replace("_", " ").title())
            pc5.metric("Device", p["device_type"])
            st.markdown("---")

            # ── Journey Timeline ──
            df_journey = run_query("""
                WITH journey AS (
                    SELECT
                        'event' AS record_type,
                        event_name AS detail,
                        timestamp AS occurred_at,
                        NULL AS amount,
                        NULL AS currency,
                        NULL AS extra
                    FROM raw_events
                    WHERE user_id = :uid

                    UNION ALL

                    SELECT
                        'kyc_attempt' AS record_type,
                        'KYC: ' || status AS detail,
                        attempt_timestamp AS occurred_at,
                        NULL AS amount,
                        NULL AS currency,
                        failure_reason AS extra
                    FROM fact_kyc_attempts
                    WHERE user_id = :uid

                    UNION ALL

                    SELECT
                        'transaction' AS record_type,
                        type AS detail,
                        transaction_date AS occurred_at,
                        amount,
                        currency,
                        merchant_category AS extra
                    FROM fact_transactions
                    WHERE user_id = :uid
                )
                SELECT *, ROW_NUMBER() OVER (ORDER BY occurred_at) AS step
                FROM journey
                ORDER BY occurred_at
            """, {"uid": user_id_input})

            if df_journey.empty:
                st.info("No journey events found for this user.")
            else:
                st.markdown(f"**{len(df_journey)} events** in journey timeline")

                # Legend
                st.markdown(
                    "🟢 Product Event &nbsp;&nbsp; 🟡 KYC Attempt &nbsp;&nbsp; 🔵 Transaction",
                    unsafe_allow_html=True,
                )

                for _, row in df_journey.iterrows():
                    rtype = row["record_type"]
                    step = int(row["step"])

                    if rtype == "event":
                        icon = "🟢"
                        css_class = "timeline-event"
                        desc = f"**{row['detail']}**"
                    elif rtype == "kyc_attempt":
                        icon = "🟡"
                        css_class = "timeline-kyc"
                        status_str = row["detail"]
                        extra = f" — _{row['extra']}_" if row["extra"] else ""
                        desc = f"**{status_str}**{extra}"
                    else:
                        icon = "🔵"
                        css_class = "timeline-txn"
                        amt = f"{row['amount']:.2f}" if row["amount"] else "—"
                        cur = row["currency"] or ""
                        cat = f" · {row['extra']}" if row["extra"] and row["extra"] != "uncategorized" else ""
                        desc = f"**{row['detail']}** — `{amt} {cur}`{cat}"

                    ts_display = str(row["occurred_at"])[:19]

                    st.markdown(
                        f'<div class="{css_class}">'
                        f'<span style="color:#8892A0;font-size:0.78rem;">Step {step} · {ts_display}</span><br>'
                        f'{icon} {desc}'
                        f'</div>',
                        unsafe_allow_html=True,
                    )


# ============================================================================
# TAB 4: FEATURE SEQUENCING
# ============================================================================

elif tab_selection == "🔄 Feature Sequencing":
    st.markdown("## 🔄 Feature Sequencing & Premium Conversion")
    st.markdown("""
    <div class="insight-box">
        <h4>💡 What is Feature Sequencing?</h4>
        <p style="margin:0; color:#444;">
            This analysis identifies which <b>feature-adoption paths</b> predict premium conversion.
            We track which product feature a user adopts first, second, and third — then measure
            the premium upgrade rate for each path. Paths with higher conversion reveal natural
            upsell opportunities for product and growth teams.
        </p>
    </div>
    """, unsafe_allow_html=True)

    # ── Country Filter ──
    countries_list = run_query("SELECT DISTINCT country FROM dim_users ORDER BY country")
    country_options = ["All Countries"] + (countries_list["country"].tolist() if not countries_list.empty else [])
    selected_country = st.selectbox("🌍 Filter by Country", country_options)

    country_clause = ""
    if selected_country != "All Countries":
        country_clause = f"AND u.country = '{selected_country}'"

    with st.spinner("Analyzing feature sequences..."):
        df_seq = run_query(f"""
            WITH feature_events AS (
                SELECT e.user_id, e.event_name, e.timestamp AS event_ts
                FROM raw_events e
                INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
                INNER JOIN dim_users u ON u.user_id = e.user_id
                WHERE e.event_name IN (
                    'vault_create', 'crypto_view', 'first_topup',
                    'first_transaction', 'premium_upgrade_complete'
                )
                {country_clause.replace('u.country', 'u.country')}
            ),
            feature_ranked AS (
                SELECT user_id, event_name, event_ts,
                    ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_ts) AS feature_order
                FROM (
                    SELECT user_id, event_name, MIN(event_ts) AS event_ts
                    FROM feature_events
                    GROUP BY user_id, event_name
                )
            ),
            feature_pivoted AS (
                SELECT user_id,
                    MAX(CASE WHEN feature_order = 1 THEN event_name END) AS feature_1,
                    MAX(CASE WHEN feature_order = 2 THEN event_name END) AS feature_2
                FROM feature_ranked
                WHERE feature_order <= 2
                GROUP BY user_id
            ),
            paths AS (
                SELECT
                    fp.feature_1 AS first_feature,
                    fp.feature_2 AS second_feature,
                    u.plan_type,
                    CASE WHEN u.plan_type IN ('Premium', 'Metal') THEN 1 ELSE 0 END AS is_premium
                FROM feature_pivoted fp
                INNER JOIN dim_users u ON u.user_id = fp.user_id
                WHERE fp.feature_2 IS NOT NULL
            )
            SELECT
                first_feature,
                second_feature,
                COUNT(*) AS user_count,
                SUM(is_premium) AS premium_users,
                ROUND(SUM(is_premium) * 100.0 / COUNT(*), 1) AS premium_conversion_pct
            FROM paths
            GROUP BY first_feature, second_feature
            HAVING COUNT(*) > 10
            ORDER BY user_count DESC
            LIMIT 15
        """)

    if not df_seq.empty:
        # ── Highlight top converter ──
        top_row = df_seq.loc[df_seq["premium_conversion_pct"].idxmax()]
        st.markdown(f"""
        <div class="insight-box">
            <h4>🏆 Highest Premium Conversion Path</h4>
            <p style="margin:0; font-size:1.1rem; color:#1A1A2E;">
                <b>{top_row['first_feature']}</b> → <b>{top_row['second_feature']}</b>
                &nbsp;=&nbsp; <span style="color:#00D09C; font-weight:700;">{top_row['premium_conversion_pct']}%</span>
                premium conversion ({int(top_row['premium_users'])} of {int(top_row['user_count'])} users)
            </p>
        </div>
        """, unsafe_allow_html=True)

        # ── Heatmap: feature pairs ──
        st.markdown('<p class="section-header">Feature Pair Heatmap — Premium Conversion %</p>',
                    unsafe_allow_html=True)

        heatmap_data = df_seq.pivot_table(
            index="first_feature",
            columns="second_feature",
            values="premium_conversion_pct",
            aggfunc="first",
        ).fillna(0)

        fig_heat = px.imshow(
            heatmap_data,
            text_auto=".1f",
            color_continuous_scale=["#F7F8FA", "#0066FF", "#6C63FF"],
            labels=dict(x="Second Feature", y="First Feature", color="Conv. %"),
            aspect="auto",
        )
        fig_heat.update_layout(height=420)
        st.plotly_chart(make_chart(fig_heat), use_container_width=True)

        # ── Data Table ──
        st.markdown('<p class="section-header">📊 Feature Pair Details</p>', unsafe_allow_html=True)
        display_df = df_seq.copy()
        display_df.columns = ["First Feature", "Second Feature", "Users", "Premium Users", "Premium Conv. %"]
        st.dataframe(
            display_df.style.format({"Premium Conv. %": "{:.1f}%"})
                      .background_gradient(subset=["Premium Conv. %"], cmap="Blues"),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.warning("Not enough data for the selected country filter.")


# ============================================================================
# TAB 5: REVENUE BREAKDOWN
# ============================================================================

elif tab_selection == "💰 Revenue Breakdown":
    st.markdown("## 💰 Revenue Breakdown")
    st.caption("Monthly revenue attribution by product line")

    # Revenue recognition note
    st.info(
        "📝 **Revenue Recognition Policy**: Revenue is recognized on `transaction_date`, not "
        "`settlement_date`. Under ASC 606 / IFRS 15, performance obligation is satisfied at "
        "the moment of the exchange or payment. The `settlement_lag_days` column is preserved "
        "for treasury cash-flow forecasting only."
    )

    with st.spinner("Calculating revenue..."):
        df_rev = run_query("""
            WITH monthly_txn AS (
                SELECT
                    STRFTIME('%Y-%m', transaction_date) AS month,
                    SUM(CASE WHEN type = 'fx_exchange' THEN amount * 0.005 ELSE 0 END) AS fx_revenue,
                    SUM(CASE WHEN type = 'card_payment' THEN amount * 0.002 ELSE 0 END) AS interchange_revenue,
                    SUM(CASE WHEN type IN ('crypto_buy','crypto_sell') THEN amount * 0.015 ELSE 0 END) AS crypto_revenue,
                    COUNT(*) AS txn_count,
                    SUM(amount) AS total_volume
                FROM fact_transactions
                WHERE status = 'completed'
                GROUP BY STRFTIME('%Y-%m', transaction_date)
            ),
            monthly_sub AS (
                SELECT
                    m.month,
                    SUM(CASE
                        WHEN u.plan_type = 'Premium' THEN 6.99
                        WHEN u.plan_type = 'Metal' THEN 12.99
                        ELSE 0 END) AS subscription_revenue
                FROM (SELECT DISTINCT STRFTIME('%Y-%m', transaction_date) AS month
                      FROM fact_transactions) m
                CROSS JOIN dim_users u
                WHERE u.signup_date <= DATE(m.month || '-01', '+1 month', '-1 day')
                GROUP BY m.month
            )
            SELECT
                t.month,
                ROUND(t.fx_revenue, 2) AS fx_revenue,
                ROUND(t.interchange_revenue, 2) AS interchange_revenue,
                ROUND(t.crypto_revenue, 2) AS crypto_revenue,
                ROUND(s.subscription_revenue, 2) AS subscription_revenue,
                ROUND(t.fx_revenue + t.interchange_revenue + t.crypto_revenue
                      + s.subscription_revenue, 2) AS total_revenue,
                t.txn_count,
                ROUND(t.total_volume, 2) AS total_volume
            FROM monthly_txn t
            LEFT JOIN monthly_sub s ON s.month = t.month
            ORDER BY t.month
        """)

    if not df_rev.empty:
        # ── KPI Row ──
        total_rev = df_rev["total_revenue"].sum()
        # Find fastest growing line: compare last month to first month
        rev_lines = ["fx_revenue", "interchange_revenue", "crypto_revenue", "subscription_revenue"]
        if len(df_rev) >= 2:
            growth_rates = {}
            for line in rev_lines:
                first_val = df_rev[line].iloc[0]
                last_val = df_rev[line].iloc[-2] if len(df_rev) > 2 else df_rev[line].iloc[-1]
                if first_val > 0:
                    growth_rates[line] = (last_val - first_val) / first_val * 100
                else:
                    growth_rates[line] = 0
            fastest = max(growth_rates, key=growth_rates.get)
            fastest_name = fastest.replace("_revenue", "").replace("_", " ").title()
            fastest_growth = growth_rates[fastest]
        else:
            fastest_name = "N/A"
            fastest_growth = 0

        rk1, rk2, rk3 = st.columns(3)
        rk1.metric("Total Revenue (All Months)", f"${total_rev:,.2f}")
        rk2.metric("Fastest Growing Line", fastest_name, delta=f"+{fastest_growth:.0f}%")
        rk3.metric("Avg Monthly Revenue", f"${total_rev / max(len(df_rev), 1):,.2f}")

        st.markdown("---")

        # ── Stacked Area Chart ──
        st.markdown('<p class="section-header">📈 Revenue by Product Line (Monthly)</p>',
                    unsafe_allow_html=True)

        df_melted = df_rev.melt(
            id_vars=["month"],
            value_vars=["fx_revenue", "interchange_revenue", "crypto_revenue", "subscription_revenue"],
            var_name="revenue_line",
            value_name="revenue",
        )
        # Clean labels
        label_map = {
            "fx_revenue": "FX Exchange (0.5%)",
            "interchange_revenue": "Card Interchange (0.2%)",
            "crypto_revenue": "Crypto Spread (1.5%)",
            "subscription_revenue": "Subscriptions",
        }
        df_melted["revenue_line"] = df_melted["revenue_line"].map(label_map)

        fig_rev = px.area(
            df_melted,
            x="month",
            y="revenue",
            color="revenue_line",
            color_discrete_sequence=["#0066FF", "#00D09C", "#6C63FF", "#FF9F43"],
            labels={"month": "Month", "revenue": "Revenue ($)", "revenue_line": "Product Line"},
            groupnorm=None,
        )
        fig_rev.update_layout(
            height=440,
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.02,
                xanchor="right",
                x=1,
                font=dict(size=12),
            ),
        )
        fig_rev.update_traces(line=dict(width=2))
        st.plotly_chart(make_chart(fig_rev), use_container_width=True)

        # ── Revenue Data Table ──
        st.markdown('<p class="section-header">📋 Monthly Revenue Details</p>', unsafe_allow_html=True)
        display_rev = df_rev.copy()
        display_rev.columns = [
            "Month", "FX Revenue", "Interchange", "Crypto Revenue",
            "Subscriptions", "Total Revenue", "Txn Count", "Volume"
        ]
        st.dataframe(
            display_rev.style.format({
                "FX Revenue": "${:,.2f}",
                "Interchange": "${:,.2f}",
                "Crypto Revenue": "${:,.2f}",
                "Subscriptions": "${:,.2f}",
                "Total Revenue": "${:,.2f}",
                "Volume": "${:,.0f}",
                "Txn Count": "{:,}",
            }).background_gradient(subset=["Total Revenue"], cmap="Greens"),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.warning("No revenue data available.")


# ============================================================================
# FOOTER
# ============================================================================

st.markdown("---")
st.markdown(
    '<p style="text-align:center; color:#8892A0; font-size:0.78rem;">'
    '🏦 Revolut Product Analytics Dashboard · Built with Streamlit + Plotly + SQLite'
    '</p>',
    unsafe_allow_html=True,
)


# ============================================================================
# ENTRY POINT
# ============================================================================

if __name__ == "__main__":
    pass
