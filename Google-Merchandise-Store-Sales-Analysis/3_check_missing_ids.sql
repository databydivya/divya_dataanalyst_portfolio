-- Data quality check: in which weeks were purchases recorded without an order ID?
SELECT
  DATE_TRUNC(PARSE_DATE('%Y%m%d', event_date), WEEK(MONDAY)) AS week,
  COUNT(*) AS purchase_events,
  COUNTIF(IFNULL(ecommerce.transaction_id, '(not set)') = '(not set)') AS no_order_id,
  COUNTIF(ecommerce.purchase_revenue IS NULL) AS no_revenue,
  ROUND(SUM(IF(IFNULL(ecommerce.transaction_id, '(not set)') = '(not set)', ecommerce.purchase_revenue, 0)), 2) AS revenue_without_id
FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
WHERE event_name = 'purchase'
GROUP BY week
ORDER BY week;
