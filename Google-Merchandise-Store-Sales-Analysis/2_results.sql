-- Puts every result into one short list, so it can be copied in one go.
SELECT section, line FROM (
  SELECT 1 AS n, 'totals' AS section, 0.0 AS sort, FORMAT('users=%d | sessions=%d | orders=%d | buyers=%d | revenue=%.2f | orders_missing_revenue=%d',
    users, sessions, orders, buyers, IFNULL(revenue, 0), orders_missing_revenue) AS line
  FROM ga4_analysis.totals
  UNION ALL
  SELECT 2, 'funnel', CAST(-users AS FLOAT64), FORMAT('%s = %d', step, users)
  FROM ga4_analysis.funnel
  UNION ALL
  SELECT 3, 'product', -revenue, line FROM (
    SELECT IFNULL(revenue, 0) AS revenue, FORMAT('%s | units=%d | revenue=%.2f', IFNULL(product, '(none)'), IFNULL(units_sold, 0), IFNULL(revenue, 0)) AS line
    FROM ga4_analysis.top_products ORDER BY revenue DESC LIMIT 12)
  UNION ALL
  SELECT 4, 'source_device', CAST(-users AS FLOAT64), FORMAT('%s | %s | users=%d | buyers=%d', medium, device, users, buyers)
  FROM ga4_analysis.source_device
  UNION ALL
  SELECT 5, 'week', CAST(UNIX_DATE(week) AS FLOAT64), FORMAT('%s | days=%d | sessions=%d | orders=%d | revenue=%.2f', CAST(week AS STRING), days, sessions, orders, revenue)
  FROM (
    SELECT DATE_TRUNC(date, WEEK(MONDAY)) AS week, COUNT(*) AS days, SUM(sessions) AS sessions, SUM(orders) AS orders, SUM(revenue) AS revenue
    FROM ga4_analysis.daily_summary GROUP BY week)
  UNION ALL
  SELECT 6, 'best_day', -revenue, line FROM (
    SELECT revenue, FORMAT('%s | users=%d | orders=%d | revenue=%.2f', CAST(date AS STRING), users, orders, revenue) AS line
    FROM ga4_analysis.daily_summary ORDER BY revenue DESC LIMIT 5)
)
ORDER BY n, sort;
