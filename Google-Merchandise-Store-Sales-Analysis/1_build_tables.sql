-- GA4 E-commerce Analysis: builds 6 small tables from Google's public demo store data.
-- Data: Google Merchandise Store, 1 Nov 2020 to 31 Jan 2021. Run in BigQuery (US location).

-- 0. Make the folder (dataset) that holds the tables, if it isn't there yet.
CREATE SCHEMA IF NOT EXISTS ga4_analysis OPTIONS (location = 'US');

-- 1. CLEAN ORDERS: one row per real order.
--    Leaves out purchases with no order ID (missing or "(not set)") and keeps
--    one copy of any order that was recorded more than once.
CREATE OR REPLACE TABLE ga4_analysis.clean_orders AS
SELECT
  ecommerce.transaction_id AS order_id,
  PARSE_DATE('%Y%m%d', event_date) AS date,
  user_pseudo_id,
  ecommerce.purchase_revenue AS revenue,
  items
FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
WHERE event_name = 'purchase'
  AND ecommerce.transaction_id IS NOT NULL
  AND ecommerce.transaction_id != '(not set)'
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY ecommerce.transaction_id
  ORDER BY IF(ecommerce.purchase_revenue IS NULL, 1, 0), event_timestamp
) = 1;

-- 2. DAILY SUMMARY: visitors, visits, orders and revenue for each day.
CREATE OR REPLACE TABLE ga4_analysis.daily_summary AS
WITH traffic AS (
  SELECT
    PARSE_DATE('%Y%m%d', event_date) AS date,
    COUNT(DISTINCT user_pseudo_id) AS users,
    COUNT(DISTINCT CONCAT(user_pseudo_id, '-', CAST(
      (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'ga_session_id') AS STRING))) AS sessions
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  GROUP BY date
),
sales AS (
  SELECT date, COUNT(*) AS orders, SUM(revenue) AS revenue
  FROM ga4_analysis.clean_orders
  GROUP BY date
)
SELECT
  traffic.date,
  traffic.users,
  traffic.sessions,
  IFNULL(sales.orders, 0) AS orders,
  IFNULL(sales.revenue, 0) AS revenue
FROM traffic
LEFT JOIN sales ON traffic.date = sales.date;

-- 3. TOTALS: one row for the whole 3 months.
--    Needed because adding up daily users would count returning visitors twice.
CREATE OR REPLACE TABLE ga4_analysis.totals AS
SELECT
  traffic.users,
  traffic.sessions,
  sales.orders,
  sales.buyers,
  sales.revenue,
  sales.orders_missing_revenue
FROM (
  SELECT
    COUNT(DISTINCT user_pseudo_id) AS users,
    COUNT(DISTINCT CONCAT(user_pseudo_id, '-', CAST(
      (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'ga_session_id') AS STRING))) AS sessions
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
) AS traffic
CROSS JOIN (
  SELECT
    COUNT(*) AS orders,
    COUNT(DISTINCT user_pseudo_id) AS buyers,
    SUM(revenue) AS revenue,
    COUNTIF(revenue IS NULL) AS orders_missing_revenue
  FROM ga4_analysis.clean_orders
) AS sales;

-- 4. FUNNEL: how many visitors reached each step.
--    To count at a step, a visitor must also have done every step before it
--    at some point in the 3 months.
CREATE OR REPLACE TABLE ga4_analysis.funnel AS
WITH visitor AS (
  SELECT
    user_pseudo_id,
    COUNTIF(event_name = 'view_item') > 0 AS viewed,
    COUNTIF(event_name = 'add_to_cart') > 0 AS added,
    COUNTIF(event_name = 'begin_checkout') > 0 AS checkout,
    COUNTIF(event_name = 'purchase') > 0 AS bought
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  GROUP BY user_pseudo_id
)
SELECT '1. Viewed a product' AS step, COUNTIF(viewed) AS users FROM visitor
UNION ALL
SELECT '2. Added to cart', COUNTIF(viewed AND added) FROM visitor
UNION ALL
SELECT '3. Began checkout', COUNTIF(viewed AND added AND checkout) FROM visitor
UNION ALL
SELECT '4. Purchased', COUNTIF(viewed AND added AND checkout AND bought) FROM visitor;

-- 5. TOP PRODUCTS: units and revenue for each product, from clean orders only.
CREATE OR REPLACE TABLE ga4_analysis.top_products AS
SELECT
  item.item_name AS product,
  SUM(item.quantity) AS units_sold,
  SUM(item.item_revenue) AS revenue
FROM ga4_analysis.clean_orders, UNNEST(items) AS item
GROUP BY product;

-- 6. SOURCE AND DEVICE: which channels and devices bring buyers.
--    Each visitor is counted once, under the first source and device we saw.
CREATE OR REPLACE TABLE ga4_analysis.source_device AS
WITH visitor AS (
  SELECT
    user_pseudo_id,
    ARRAY_AGG(traffic_source.medium IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS medium,
    ARRAY_AGG(device.category IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS device,
    COUNTIF(event_name = 'purchase') > 0 AS bought
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  GROUP BY user_pseudo_id
)
SELECT
  IFNULL(medium, '(unknown)') AS medium,
  IFNULL(device, '(unknown)') AS device,
  COUNT(*) AS users,
  COUNTIF(bought) AS buyers
FROM visitor
GROUP BY 1, 2;
