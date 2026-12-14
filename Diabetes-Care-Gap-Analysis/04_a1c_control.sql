-- =====================================================================
-- 04_a1c_control.sql
-- Question: Is each living diabetic's blood sugar under control,
-- based on their MOST RECENT HbA1c result?
--
-- Groups (HEDIS-style):  under 7% = at goal,  7-9% = above goal,
--                        over 9% = poor control
-- ROW_NUMBER() picks each patient's latest test (rn = 1).
--
-- Result (57 living diabetics):
--   At goal (<7%)       50
--   Above goal (7-9%)    7
--   Poor control (>9%)   0
-- =====================================================================

WITH ranked AS (
  SELECT o.patient, o.obs_date, o.obs_value::NUMERIC AS a1c,
   ROW_NUMBER() OVER (PARTITION BY o.patient ORDER BY o.obs_date DESC) AS rn
  FROM observations o
  WHERE o.code = '4548-4'
)
SELECT
  CASE WHEN r.a1c > 9 THEN 'Poor control (>9%)'
  	   WHEN r.a1c >= 7 THEN 'Above goal (7-9%)'
	   ELSE 'At goal (<7%)' END AS control_group,
  COUNT(*) AS patients
FROM ranked r
JOIN patients p ON p.patient_id = r.patient
WHERE r.rn = 1 AND p.deathdate IS NULL
	AND r.patient IN (SELECT patient FROM conditions WHERE description = 'Diabetes')
GROUP BY control_group;
