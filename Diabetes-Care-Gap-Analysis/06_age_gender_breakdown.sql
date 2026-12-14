-- =====================================================================
-- 06_age_gender_breakdown.sql
-- Question: Which groups of patients are falling behind?
-- Combines both measures (A1c above goal, kidney test gap) and splits
-- the 57 living diabetics by age group and gender.
--
-- Result:
--   age_group   gender  patients  above_a1c_goal  kidney_gap
--   Under 45    F         8          2              2
--   Under 45    M         4          2              0
--   45-64       F        15          0              0
--   45-64       M        16          2              0
--   65+         F         3          0              0
--   65+         M        11          1              0
--
-- Takeaway: under-45s fall behind. 4 of 12 (33%) are above their A1c
-- goal, versus 3 of 45 (7%) aged 45+. Both kidney gaps are young women.
-- =====================================================================

WITH end_date AS (
  SELECT MAX(obs_date) AS max_date FROM observations
),
diabetics AS (
  SELECT DISTINCT p.patient_id, p.gender, p.birthdate
  FROM conditions c
  JOIN patients p ON p.patient_id = c.patient
  WHERE c.description = 'Diabetes'
    AND p.deathdate IS NULL
),
last_a1c AS (
  SELECT patient, obs_value::numeric AS a1c
  FROM (
    SELECT patient, obs_value,
           ROW_NUMBER() OVER (PARTITION BY patient ORDER BY obs_date DESC) AS rn
    FROM observations
    WHERE code = '4548-4'
  ) x
  WHERE rn = 1
),
kidney AS (
  SELECT patient,
         MAX(CASE WHEN code = '33914-3' THEN obs_date END) AS last_egfr,
         MAX(CASE WHEN code = '14959-1' THEN obs_date END) AS last_uacr
  FROM observations
  WHERE code IN ('33914-3', '14959-1')
  GROUP BY patient
)
SELECT
  CASE
    WHEN DATE_PART('year', AGE(e.max_date, d.birthdate)) < 45 THEN '1. Under 45'
    WHEN DATE_PART('year', AGE(e.max_date, d.birthdate)) < 65 THEN '2. 45-64'
    ELSE '3. 65+'
  END AS age_group,
  d.gender,
  COUNT(*) AS patients,
  SUM(CASE WHEN a.a1c >= 7 THEN 1 ELSE 0 END) AS above_a1c_goal,
  SUM(CASE WHEN k.last_egfr >= e.max_date - INTERVAL '12 months'
            AND k.last_uacr >= e.max_date - INTERVAL '12 months'
           THEN 0 ELSE 1 END) AS kidney_gap
FROM diabetics d
CROSS JOIN end_date e
LEFT JOIN last_a1c a ON a.patient = d.patient_id
LEFT JOIN kidney k ON k.patient = d.patient_id
GROUP BY age_group, d.gender
ORDER BY age_group, d.gender;
