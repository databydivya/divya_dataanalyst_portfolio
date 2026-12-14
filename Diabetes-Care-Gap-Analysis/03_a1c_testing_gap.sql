-- =====================================================================
-- 03_a1c_testing_gap.sql
-- Question: Which living diabetics have NOT had an HbA1c test in the
-- last 12 months? (A standard diabetes care measure.)
--
-- "Last 12 months" is counted back from the latest date in the data,
-- since Synthea data doesn't end on today's date.
--
-- Result: all 57 living diabetics are up to date. No testing gap.
-- So I moved on to whether their results are actually under control.
-- =====================================================================

WITH date_end AS (
  SELECT MAX(obs_date) AS end_date
  FROM observations
),
last_test AS (
  SELECT c.patient, MAX(o.obs_date) AS last_a1c_date
  FROM conditions c
  LEFT JOIN observations o
   ON o.patient = c.patient AND
  o.code = '4548-4'
  WHERE c.description = 'Diabetes'
  GROUP BY c.patient
)
SELECT
   CASE WHEN l.last_a1c_date >= d.end_date - INTERVAL '12 months' THEN 'Up to date'
   ELSE 'Care gap'
   END AS status, COUNT(*) AS patients
FROM last_test l
JOIN patients p ON p.patient_id = l.patient
CROSS JOIN date_end d
WHERE p.deathdate IS NULL
GROUP BY status;
