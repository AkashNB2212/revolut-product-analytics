-- =============================================================================
-- analysis_queries.sql
-- Revolut Product Analytics — 5 Core Analytical Queries
-- =============================================================================
-- Database: revolut_analytics.db (SQLite)
-- Tables:   dim_users, fact_kyc_attempts, kyc_latest, raw_events,
--           fact_transactions, dim_products
--
-- Conventions:
--   • CTEs over subqueries for readability and reuse
--   • Window functions for sequencing, ranking, and sessionization
--   • All percentages rounded to 2 decimal places
--   • Bot users (is_bot = 1) excluded unless stated otherwise
-- =============================================================================


-- ─────────────────────────────────────────────────────────────────────────────
-- QUERY 1: SESSIONIZED ACTIVATION FUNNEL
-- ─────────────────────────────────────────────────────────────────────────────
--
-- PRODUCT QUESTION:
--   What percentage of users complete each activation milestone, and where
--   is the biggest drop-off in the signup → first transaction funnel?
--
-- METHODOLOGY:
--   1. Pull all funnel-relevant events from raw_events, excluding bots via
--      a semi-join to kyc_latest (is_bot = 0).
--   2. Sessionize using LAG() with a 30-minute inactivity window.  A new
--      session starts whenever the gap between consecutive events for the
--      same user exceeds 30 minutes.
--   3. For the funnel, we care about whether a user EVER reached a stage,
--      not whether they did so in a single session.  The sessionization is
--      applied to provide session context, but the funnel counts unique
--      users who fired each event at least once.
--   4. Conversion rates are calculated from the signup_complete base,
--      giving a true "of those who signed up, how many reached X" view.
--   5. Stage-to-stage drop-off is also shown so PMs can spot the single
--      worst transition.
-- ─────────────────────────────────────────────────────────────────────────────

WITH non_bot_users AS (
    -- Gate: only users whose latest KYC record is NOT flagged as bot
    SELECT user_id
    FROM   kyc_latest
    WHERE  is_bot = 0
),

funnel_events AS (
    -- Filter to the 5 funnel stages, bot-free
    SELECT
        e.user_id,
        e.event_name,
        e.timestamp                                     AS event_ts,
        LAG(e.timestamp) OVER (
            PARTITION BY e.user_id
            ORDER BY     e.timestamp
        )                                               AS prev_event_ts
    FROM   raw_events e
    INNER JOIN non_bot_users nb ON nb.user_id = e.user_id
    WHERE  e.event_name IN (
        'signup_complete',
        'kyc_complete',
        'first_topup',
        'first_transaction',
        'premium_upgrade_complete'
    )
),

sessionized AS (
    -- Assign session boundaries: new session when gap > 30 min
    SELECT
        *,
        CASE
            WHEN prev_event_ts IS NULL THEN 1
            WHEN (JULIANDAY(event_ts) - JULIANDAY(prev_event_ts)) * 24 * 60 > 30
                THEN 1
            ELSE 0
        END AS is_new_session
    FROM funnel_events
),

sessions_numbered AS (
    -- Running sum of is_new_session gives a session_id per user
    SELECT
        *,
        SUM(is_new_session) OVER (
            PARTITION BY user_id
            ORDER BY     event_ts
        ) AS session_id
    FROM sessionized
),

stage_users AS (
    -- Distinct users per funnel stage (ever reached, across any session)
    SELECT
        event_name,
        COUNT(DISTINCT user_id) AS user_count
    FROM   sessions_numbered
    GROUP BY event_name
),

signup_base AS (
    SELECT user_count AS base
    FROM   stage_users
    WHERE  event_name = 'signup_complete'
),

funnel_ordered AS (
    -- Impose the canonical funnel ordering
    SELECT
        s.event_name                                              AS stage_name,
        CASE s.event_name
            WHEN 'signup_complete'           THEN 1
            WHEN 'kyc_complete'              THEN 2
            WHEN 'first_topup'               THEN 3
            WHEN 'first_transaction'         THEN 4
            WHEN 'premium_upgrade_complete'  THEN 5
        END                                                       AS stage_order,
        s.user_count,
        sb.base                                                   AS signup_users,
        ROUND(s.user_count * 100.0 / sb.base, 2)                 AS pct_of_signup,
        LAG(s.user_count) OVER (
            ORDER BY CASE s.event_name
                WHEN 'signup_complete'           THEN 1
                WHEN 'kyc_complete'              THEN 2
                WHEN 'first_topup'               THEN 3
                WHEN 'first_transaction'         THEN 4
                WHEN 'premium_upgrade_complete'  THEN 5
            END
        )                                                         AS prev_stage_users
    FROM stage_users s
    CROSS JOIN signup_base sb
)

SELECT
    stage_order,
    stage_name,
    user_count,
    signup_users,
    pct_of_signup                                                 AS conversion_from_signup_pct,
    CASE
        WHEN prev_stage_users IS NOT NULL
        THEN ROUND(user_count * 100.0 / prev_stage_users, 2)
        ELSE 100.00
    END                                                           AS stage_to_stage_pct,
    CASE
        WHEN prev_stage_users IS NOT NULL
        THEN prev_stage_users - user_count
        ELSE 0
    END                                                           AS users_dropped
FROM   funnel_ordered
ORDER BY stage_order;


-- ─────────────────────────────────────────────────────────────────────────────
-- QUERY 2: FEATURE SEQUENCING & PREMIUM CONVERSION
-- ─────────────────────────────────────────────────────────────────────────────
--
-- PRODUCT QUESTION:
--   Which feature-adoption paths most strongly predict premium conversion?
--   If a user tries Vaults first and then Crypto, are they more or less
--   likely to upgrade than someone who does Crypto → FX Exchange?
--
-- METHODOLOGY:
--   1. Identify "feature" events: vault_create, crypto_view, first_topup,
--      first_transaction, premium_upgrade_complete.  These represent
--      meaningful product engagement beyond onboarding.
--   2. Rank each user's feature events chronologically using ROW_NUMBER().
--   3. Extract the 1st, 2nd, and 3rd features adopted per user.
--   4. Self-join 1st→2nd to form feature pairs (paths).
--   5. For each path, calculate premium conversion rate by joining to
--      dim_users.plan_type.
--   6. Filter to paths with >30 users for statistical relevance.
--   7. Include average days between 1st and 2nd feature adoption.
-- ─────────────────────────────────────────────────────────────────────────────

WITH feature_events AS (
    -- Feature-engagement events only, excluding bots
    SELECT
        e.user_id,
        e.event_name,
        e.timestamp AS event_ts
    FROM   raw_events e
    INNER JOIN kyc_latest k ON k.user_id = e.user_id AND k.is_bot = 0
    WHERE  e.event_name IN (
        'vault_create',
        'crypto_view',
        'first_topup',
        'first_transaction',
        'premium_upgrade_complete'
    )
),

feature_ranked AS (
    -- Rank features per user by time of first occurrence
    SELECT
        user_id,
        event_name,
        event_ts,
        ROW_NUMBER() OVER (
            PARTITION BY user_id
            ORDER BY     event_ts
        ) AS feature_order
    FROM (
        -- Deduplicate: keep earliest occurrence of each event per user
        SELECT
            user_id,
            event_name,
            MIN(event_ts) AS event_ts
        FROM   feature_events
        GROUP BY user_id, event_name
    )
),

feature_pivoted AS (
    -- Pivot first 3 features into columns
    SELECT
        user_id,
        MAX(CASE WHEN feature_order = 1 THEN event_name END) AS feature_1,
        MAX(CASE WHEN feature_order = 1 THEN event_ts   END) AS feature_1_ts,
        MAX(CASE WHEN feature_order = 2 THEN event_name END) AS feature_2,
        MAX(CASE WHEN feature_order = 2 THEN event_ts   END) AS feature_2_ts,
        MAX(CASE WHEN feature_order = 3 THEN event_name END) AS feature_3,
        MAX(CASE WHEN feature_order = 3 THEN event_ts   END) AS feature_3_ts
    FROM   feature_ranked
    WHERE  feature_order <= 3
    GROUP BY user_id
),

paths_with_conversion AS (
    -- Join to dim_users for plan_type to determine premium conversion
    SELECT
        fp.feature_1                                          AS first_feature,
        fp.feature_2                                          AS second_feature,
        fp.feature_3                                          AS third_feature,
        u.plan_type,
        CASE
            WHEN u.plan_type IN ('Premium', 'Metal') THEN 1
            ELSE 0
        END                                                   AS is_premium,
        ROUND(
            JULIANDAY(fp.feature_2_ts) - JULIANDAY(fp.feature_1_ts), 1
        )                                                     AS days_1_to_2
    FROM   feature_pivoted fp
    INNER JOIN dim_users u ON u.user_id = fp.user_id
    WHERE  fp.feature_2 IS NOT NULL  -- must have at least 2 features
)

SELECT
    first_feature,
    second_feature,
    COUNT(*)                                                  AS path_users,
    SUM(is_premium)                                           AS premium_users,
    ROUND(SUM(is_premium) * 100.0 / COUNT(*), 2)             AS premium_conversion_pct,
    ROUND(AVG(days_1_to_2), 1)                                AS avg_days_between_features,
    -- Show most common 3rd feature for this path
    (
        SELECT   third_feature
        FROM     paths_with_conversion sub
        WHERE    sub.first_feature  = paths_with_conversion.first_feature
        AND      sub.second_feature = paths_with_conversion.second_feature
        AND      sub.third_feature IS NOT NULL
        GROUP BY third_feature
        ORDER BY COUNT(*) DESC
        LIMIT    1
    )                                                         AS most_common_third_feature
FROM   paths_with_conversion
GROUP BY first_feature, second_feature
HAVING COUNT(*) > 30
ORDER BY premium_conversion_pct DESC, path_users DESC;


-- ─────────────────────────────────────────────────────────────────────────────
-- QUERY 3: WEEKLY COHORT RETENTION WITH SURVIVAL CURVES
-- ─────────────────────────────────────────────────────────────────────────────
--
-- PRODUCT QUESTION:
--   How does user retention evolve over 12 weeks?  Are recent cohorts
--   retaining better or worse than earlier ones?  Where does the retention
--   curve flatten (indicating a "sticky" core)?
--
-- METHODOLOGY:
--   1. Assign each user to a weekly cohort based on their signup_date
--      (ISO week via strftime('%W')).
--   2. For weeks 0–12 after signup, check whether the user made ANY
--      transaction (presence = retained).
--   3. Week 0 = the signup week itself, so retention_pct should be ≤100%.
--   4. The output is a "survival curve" — retention at each week, not
--      just whether they came back in any future week.
--   5. Cohort size is constant (all users who signed up that week),
--      giving clean denominators.
-- ─────────────────────────────────────────────────────────────────────────────

WITH user_cohorts AS (
    -- Assign each user to the Monday of their signup week
    SELECT
        user_id,
        signup_date,
        -- SQLite: date of Monday of the ISO week
        DATE(signup_date, 'weekday 0', '-6 days') AS cohort_week
    FROM dim_users
),

cohort_sizes AS (
    SELECT
        cohort_week,
        COUNT(*) AS cohort_size
    FROM   user_cohorts
    GROUP BY cohort_week
),

-- Generate week offsets 0–12
week_series(week_number) AS (
    SELECT 0
    UNION ALL SELECT week_number + 1 FROM week_series WHERE week_number < 12
),

user_activity AS (
    -- For each user, find the weeks (offset from signup) where they transacted
    SELECT DISTINCT
        uc.user_id,
        uc.cohort_week,
        -- Week offset: difference in days / 7, floored
        CAST(
            (JULIANDAY(DATE(t.transaction_date)) - JULIANDAY(uc.signup_date)) / 7
            AS INTEGER
        ) AS activity_week_offset
    FROM   user_cohorts uc
    INNER JOIN fact_transactions t ON t.user_id = uc.user_id
    WHERE  t.status = 'completed'
),

retention_matrix AS (
    -- Cross join cohorts × week offsets, then count active users
    SELECT
        cs.cohort_week,
        cs.cohort_size,
        ws.week_number,
        COUNT(DISTINCT ua.user_id) AS active_users
    FROM   cohort_sizes cs
    CROSS JOIN week_series ws
    LEFT JOIN user_activity ua
        ON  ua.cohort_week         = cs.cohort_week
        AND ua.activity_week_offset = ws.week_number
    GROUP BY cs.cohort_week, cs.cohort_size, ws.week_number
)

SELECT
    cohort_week,
    week_number,
    cohort_size,
    active_users,
    ROUND(active_users * 100.0 / cohort_size, 2) AS retention_pct,
    -- Show the week-over-week drop from the previous week
    active_users - LAG(active_users) OVER (
        PARTITION BY cohort_week
        ORDER BY     week_number
    )                                              AS wow_change
FROM   retention_matrix
ORDER BY cohort_week, week_number;


-- ─────────────────────────────────────────────────────────────────────────────
-- QUERY 4: REVENUE ATTRIBUTION BY PRODUCT LINE
-- ─────────────────────────────────────────────────────────────────────────────
--
-- PRODUCT QUESTION:
--   What is our estimated monthly revenue breakdown by product line?
--   How much comes from transactional fees vs. subscriptions?
--
-- METHODOLOGY:
--   Revenue is ESTIMATED using industry-standard fee structures:
--     • FX Exchange:    0.50% markup on transaction amount
--     • Card Payment:   0.20% interchange on transaction amount
--     • Crypto Buy/Sell: 1.50% spread on transaction amount
--     • Topup:          $0 (no direct revenue, enables other products)
--     • P2P Transfer:   $0 (free tier feature, drives engagement)
--
--   Subscription revenue uses monthly plan prices:
--     • Standard: $0.00 / month
--     • Premium:  $6.99 / month
--     • Metal:   $12.99 / month
--
--   REVENUE RECOGNITION: Revenue is recognized on transaction_date, NOT
--   settlement_date.  Rationale: under ASC 606 / IFRS 15, performance
--   obligation is satisfied when the service is delivered (the moment of
--   the exchange / payment), regardless of when cash settles.  The
--   settlement_lag_days column is preserved for treasury / cash-flow
--   forecasting but does NOT shift revenue timing.
--
--   Only 'completed' transactions generate revenue.
-- ─────────────────────────────────────────────────────────────────────────────

WITH monthly_txn_revenue AS (
    -- Transactional revenue: apply fee schedules by type
    -- Revenue recognized on transaction_date (not settlement_date)
    SELECT
        STRFTIME('%Y-%m', transaction_date) AS month,

        -- FX Exchange revenue: 0.5% markup
        SUM(CASE WHEN type = 'fx_exchange'
            THEN amount * 0.005 ELSE 0 END)     AS fx_revenue,

        -- Card interchange: 0.2%
        SUM(CASE WHEN type = 'card_payment'
            THEN amount * 0.002 ELSE 0 END)     AS interchange_revenue,

        -- Crypto spread: 1.5% (both buy and sell)
        SUM(CASE WHEN type IN ('crypto_buy', 'crypto_sell')
            THEN amount * 0.015 ELSE 0 END)     AS crypto_revenue,

        -- Stock commission: 0.1%
        -- Note: 'stock_buy' is not in current data but included for
        -- forward-compatibility as the product launches
        SUM(CASE WHEN type = 'stock_buy'
            THEN amount * 0.001 ELSE 0 END)     AS stock_revenue,

        -- Total transactional volume (for context)
        SUM(amount)                              AS total_volume,
        COUNT(*)                                 AS txn_count

    FROM   fact_transactions
    WHERE  status = 'completed'
    GROUP BY STRFTIME('%Y-%m', transaction_date)
),

monthly_subscription_revenue AS (
    -- Subscription revenue: count active users per plan per month
    -- A user is "active in a month" if their signup_date is on or before
    -- the last day of that month (they were a member during that month)
    SELECT
        m.month,
        SUM(CASE
            WHEN u.plan_type = 'Premium' THEN 6.99
            WHEN u.plan_type = 'Metal'   THEN 12.99
            ELSE 0.00
        END) AS subscription_revenue,
        COUNT(*)                                 AS active_subscribers,
        SUM(CASE WHEN u.plan_type = 'Premium' THEN 1 ELSE 0 END) AS premium_count,
        SUM(CASE WHEN u.plan_type = 'Metal'   THEN 1 ELSE 0 END) AS metal_count
    FROM (
        SELECT DISTINCT STRFTIME('%Y-%m', transaction_date) AS month
        FROM   fact_transactions
    ) m
    CROSS JOIN dim_users u
    WHERE  u.signup_date <= DATE(m.month || '-01', '+1 month', '-1 day')
    GROUP BY m.month
)

SELECT
    t.month,
    ROUND(t.fx_revenue, 2)                            AS fx_revenue,
    ROUND(t.interchange_revenue, 2)                   AS interchange_revenue,
    ROUND(t.crypto_revenue, 2)                        AS crypto_revenue,
    ROUND(t.stock_revenue, 2)                         AS stock_revenue,
    ROUND(s.subscription_revenue, 2)                  AS subscription_revenue,
    ROUND(
        t.fx_revenue
        + t.interchange_revenue
        + t.crypto_revenue
        + t.stock_revenue
        + s.subscription_revenue, 2
    )                                                 AS total_revenue,
    t.txn_count,
    t.total_volume                                    AS total_txn_volume,
    s.premium_count,
    s.metal_count,
    -- Revenue mix percentages
    ROUND(t.fx_revenue * 100.0 / NULLIF(
        t.fx_revenue + t.interchange_revenue + t.crypto_revenue
        + t.stock_revenue + s.subscription_revenue, 0
    ), 1)                                             AS fx_pct_of_total,
    ROUND(s.subscription_revenue * 100.0 / NULLIF(
        t.fx_revenue + t.interchange_revenue + t.crypto_revenue
        + t.stock_revenue + s.subscription_revenue, 0
    ), 1)                                             AS subscription_pct_of_total
FROM   monthly_txn_revenue t
LEFT JOIN monthly_subscription_revenue s ON s.month = t.month
ORDER BY t.month;


-- ─────────────────────────────────────────────────────────────────────────────
-- QUERY 5: USER JOURNEY DETECTIVE (Parameterized)
-- ─────────────────────────────────────────────────────────────────────────────
--
-- PRODUCT QUESTION:
--   For a specific user, show me every touchpoint across all systems —
--   events, KYC attempts, and transactions — in chronological order.
--   This powers the "User Journey Detective" panel in the dashboard.
--
-- METHODOLOGY:
--   1. UNION ALL three record sources into a single timeline.
--   2. Each source maps to a common schema:
--        record_type  — which system produced the record
--        detail       — human-readable description of what happened
--        occurred_at  — ISO timestamp for chronological ordering
--   3. Parameterized via :user_id (SQLite named parameter).
--      When running from Python/Streamlit: pass {"user_id": "USR-000042"}.
--      For ad-hoc testing, replace :user_id with a literal string.
--   4. Results ordered by occurred_at so the journey reads top-to-bottom.
-- ─────────────────────────────────────────────────────────────────────────────

WITH journey AS (
    -- ── Product Events ──
    SELECT
        'event'                                               AS record_type,
        event_name
            || CASE
                WHEN is_session_timeout = 1 THEN ' [SESSION_TIMEOUT]'
                ELSE ''
               END                                            AS detail,
        timestamp                                             AS occurred_at
    FROM   raw_events
    WHERE  user_id = :user_id

    UNION ALL

    -- ── KYC Attempts ──
    SELECT
        'kyc_attempt'                                         AS record_type,
        'KYC ' || status
            || COALESCE(' (' || failure_reason || ')', '')
            || CASE WHEN is_bot = 1 THEN ' [BOT_FLAGGED]' ELSE '' END
                                                              AS detail,
        attempt_timestamp                                     AS occurred_at
    FROM   fact_kyc_attempts
    WHERE  user_id = :user_id

    UNION ALL

    -- ── Transactions ──
    SELECT
        'transaction'                                         AS record_type,
        type || ' '
            || PRINTF('%.2f', amount) || ' ' || currency
            || ' → ' || status
            || CASE
                WHEN merchant_category != 'uncategorized'
                THEN ' [' || merchant_category || ']'
                ELSE ''
               END
            || CASE
                WHEN settlement_lag_days > 0
                THEN ' (settled +' || settlement_lag_days || 'd)'
                ELSE ''
               END                                            AS detail,
        transaction_date                                      AS occurred_at
    FROM   fact_transactions
    WHERE  user_id = :user_id
)

SELECT
    record_type,
    detail,
    occurred_at,
    -- Running event number for the user's journey
    ROW_NUMBER() OVER (ORDER BY occurred_at)                  AS journey_step
FROM   journey
ORDER BY occurred_at, record_type;
