# Diabetes Care Gaps: Which patients are falling behind on recommended care?

## The business question

Health plans and clinics are scored on HEDIS diabetes measures, and those scores feed into quality ratings and bonus payments. A missed test or an uncontrolled A1c isn't only a health risk for the patient. It also costs the organization money.

So the practical question is simple: **which diabetic patients are missing recommended care, and who should the care team call first?**

## The data

- **Source:** [Synthea](https://synthea.mitre.org/downloads) synthetic EHR data, 1K-patient sample (1,171 patients). The data is fake, so there's no privacy risk, but it's built to look like real medical records.
- **Tables used:** `patients`, `conditions`, `observations`
- **Tools:** PostgreSQL in pgAdmin for all the analysis, Google Sheets for the chart

## How I approached it

1. **Found the diabetic patients.** I used diagnosis description = `Diabetes` and left out prediabetes, since the care measures are for people already diagnosed. That gave 76 patients.
2. **Removed deceased patients.** 19 of the 76 had a death date, which left **57 living diabetics**. Some of the oldest A1c dates (one from 1971) turned out to belong to these patients, which is how I spotted the issue.
3. **Picked a "today".** Synthea data stops at a fixed point, so I used the latest observation date in the dataset as today and looked back 12 months from there.
4. **Matched lab codes (LOINC):**
   - HbA1c: `4548-4`
   - eGFR (kidney function): `33914-3`
   - Urine albumin-creatinine ratio: `14959-1`
5. **Built three measures, loosely based on HEDIS:**
   - **A1c testing:** did the patient have an A1c test in the last 12 months?
   - **A1c control:** is their most recent A1c below 7% (at goal), 7 to 9% (above goal) or over 9% (poor control)? I used `ROW_NUMBER()` to pick each patient's latest result.
   - **Kidney health evaluation:** did they get *both* an eGFR and a urine ACR test in the last 12 months? This mirrors the HEDIS KED measure, which needs both.
6. **Split the results by age group and gender** to see where the gaps cluster.

## Findings

**A1c testing:** All 57 patients had an A1c test in the last year. No gap here.

**A1c control:** 50 patients are at goal (under 7%), 7 are above goal (7 to 9%), and none are in poor control (over 9%).

**Kidney testing:** 55 patients had both tests in the last 12 months. The other 2 have no kidney test anywhere in their record, not even an old one.

**Where the gaps are:**

| Age group | Gender | Patients | Above A1c goal | Missing kidney tests |
|---|---|---|---|---|
| Under 45 | F | 8 | 2 | 2 |
| Under 45 | M | 4 | 2 | 0 |
| 45-64 | F | 15 | 0 | 0 |
| 45-64 | M | 16 | 2 | 0 |
| 65+ | F | 3 | 0 | 0 |
| 65+ | M | 11 | 1 | 0 |

The younger group stands out. **33% of diabetics under 45 are above their A1c goal (4 of 12), compared with 7% of those 45 and older (3 of 45).** Both patients missing kidney tests are women under 45.

![Percent of patients above A1c goal by age group and gender](a1c_chart.png)

## Recommendation

If I were handing this to a care team, I'd say:

1. **Call the 2 patients with no kidney screening first.** Neither test shows up anywhere in their record, and it's the easiest gap to close: one lab order.
2. **Focus diabetes outreach on patients under 45.** They're the group most likely to be above their A1c goal. Older patients seem to be getting more regular attention, maybe because they see their doctor more often for other conditions.

## Limitations

- This is synthetic data, and the sample is small (57 patients, only 12 under 45). The age pattern is something to watch, not proof.
- I used a single diagnosis description to find diabetics. Real HEDIS rules use claims, pharmacy data and a longer list of codes.
- "Today" is the dataset's last observation date, not the real current date.
- The A1c goal of 7% is a common general target. Real goals can be set differently for each patient.

## Files

| File | What it does |
|---|---|
| `01_create_tables.sql` | Creates the `patients`, `conditions` and `observations` tables |
| `02_explore_diabetes.sql` | Looks at the diabetes diagnoses and counts patients |
| `03_a1c_testing_gap.sql` | Checks who had an A1c test in the last 12 months |
| `04_a1c_control.sql` | Groups patients by their latest A1c result |
| `05_kidney_gap.sql` | Checks who had both kidney tests in the last 12 months |
| `06_age_gender_breakdown.sql` | Splits both measures by age group and gender |
| `a1c_chart.png` | Chart of the share of patients above A1c goal |
