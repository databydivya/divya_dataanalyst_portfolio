-- =====================================================================
-- 02_explore_diabetes.sql
-- Question: Who has diabetes, and how is the HbA1c test recorded?
-- =====================================================================

-- How many patients have each diabetes-related diagnosis?
-- Result: the main diagnosis is labelled 'Diabetes' (76 patients).
-- After removing deceased patients, 57 living diabetics remain.
SELECT description, COUNT(DISTINCT(patient)) AS patients
FROM conditions
WHERE description ILIKE '%diabetes%'
GROUP BY description
ORDER BY patients DESC;

-- How is the HbA1c test named and coded?
-- Result: LOINC code 4548-4 (about 4,500 test records).
SELECT description, code, COUNT(*) AS records
FROM observations
WHERE description ILIKE '%a1c%'
GROUP BY description, code;

-- Each diabetic patient's most recent HbA1c test date.
-- Patients with very old dates (e.g. 1971) turned out to be deceased,
-- which is why the next step brings in the patients table.
SELECT c.patient, MAX(o.obs_date) AS last_a1c_date
FROM conditions c
LEFT JOIN observations o
  ON o.patient = c.patient
 AND o.code = '4548-4'
WHERE c.description = 'Diabetes'
GROUP BY c.patient
ORDER BY last_a1c_date;
