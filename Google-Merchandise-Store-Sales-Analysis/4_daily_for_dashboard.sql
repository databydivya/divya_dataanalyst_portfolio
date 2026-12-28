-- Daily numbers for the dashboard, with purchases that had no order ID shown separately.
SELECT
  d.date, d.users, d.sessions, d.orders, d.revenue,
  IFNULL(n.purchases, 0) AS purchases_no_id,
  IFNULL(n.revenue, 0) AS revenue_no_id
FROM ga4_analysis.daily_summary AS d
LEFT JOIN (
  SELECT
    PARSE_DATE('%Y%m%d', event_date) AS date,
    COUNT(*) AS purchases,
    SUM(ecommerce.purchase_revenue) AS revenue
  FROM `bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`
  WHERE event_name = 'purchase'
    AND IFNULL(ecommerce.transaction_id, '(not set)') = '(not set)'
  GROUP BY date
) AS n ON d.date = n.date
ORDER BY d.date;
