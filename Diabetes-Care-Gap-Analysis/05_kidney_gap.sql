-- =====================================================================
-- 05_kidney_gap.sql
-- Question: Did each living diabetic get BOTH kidney tests in the last
-- 12 months? Diabetes is a leading cause of kidney disease, so this
-- follows the HEDIS KED idea (eGFR + urine albumin-creatinine ratio).
-- =====================================================================

-- Step 1: find the kidney test codes.
-- Result: eGFR = 33914-3, urine ACR = 14959-1.
-- (1751-7 is serum albumin, a different test, so I left it out.)
SELECT description, code, COUNT(*) AS records
FROM observations
WHERE description ILIKE '%glomerular%'
	OR description ILIKE '%albumin%'
GROUP BY description, code;

-- Step 2: each living diabetic's latest date for each test,
-- then flag anyone missing one.
-- Result: 55 had both tests, 2 have a gap.
WITH diabetes AS (
  SELECT DISTINCT c.patient
  FROM conditions c
  JOIN patients p ON p.patient_id = c.patient
  WHERE c.description = 'Diabetes'
    AND p.deathdate IS NULL
),
end_date AS (
  SELECT MAX(obs_date) AS max_date FROM observations
),
kidney AS (
  SELECT patient,
  	MAX(CASE WHEN code = '33914-3' THEN obs_date END) AS last_egfr,
	MAX(CASE WHEN code = '14959-1' THEN obs_date END) AS last_uacr
  FROM observations
  WHERE code IN('33914-3', '14959-1')
  GROUP BY patient
)
SELECT
  CASE WHEN k.last_egfr >= e.max_date - INTERVAL '12 months' AND k.last_uacr >= e.max_date - INTERVAL '12 months' THEN 'Both tests done'
    ELSE 'Gap: missing a test'
  END AS kidney_status,
  COUNT(*) AS patients
FROM diabetes d
CROSS JOIN end_date e
LEFT JOIN kidney k ON k.patient = d.patient
GROUP BY kidney_status;

-- Step 3: list the patients with a kidney gap so they can be followed up.
-- Result: 2 patients, and neither has EVER had either test
-- (both dates come back empty). Both are women under 45.
WITH diabetics AS (
  SELECT DISTINCT c.patient
  FROM conditions c
  JOIN patients p ON p.patient_id = c.patient
  WHERE c.description = 'Diabetes'
    AND p.deathdate IS NULL
),
end_date AS (
  SELECT MAX(obs_date) AS max_date FROM observations
),
kidney AS (
  SELECT patient,
         MAX(CASE WHEN code = '33914-3' THEN obs_date END) AS last_egfr,
         MAX(CASE WHEN code = '14959-1' THEN obs_date END) AS last_uacr
  FROM observations
  WHERE code IN ('33914-3', '14959-1')
  GROUP BY patient
)
SELECT d.patient, k.last_egfr, k.last_uacr
FROM diabetics d
CROSS JOIN end_date e
LEFT JOIN kidney k ON k.patient = d.patient
WHERE k.patient IS NULL
   OR NOT (k.last_egfr >= e.max_date - INTERVAL '12 months'
       AND k.last_uacr >= e.max_date - INTERVAL '12 months');
