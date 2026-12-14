-- =====================================================================
-- 01_create_tables.sql
-- Diabetes care gaps project | Synthea 1K synthetic EHR | PostgreSQL
--
-- What this does: creates the three tables I need (conditions,
-- observations, patients) and checks the row counts after loading.
--
-- How I loaded the data: Synthea CSV files imported into each table
-- with pgAdmin's Import/Export tool (Format: csv, Header: on).
-- You could also use psql:
--   \copy conditions FROM 'conditions.csv' WITH (FORMAT csv, HEADER true);
-- Note: I renamed a few columns so they don't clash with SQL keywords
-- (e.g. DATE -> obs_date, VALUE -> obs_value, Id -> patient_id).
-- =====================================================================

-- Diagnoses: one row per condition per patient
CREATE TABLE conditions (
	start_date DATE,
	stop_date DATE,
	patient VARCHAR(50),
	encounter VARCHAR(50),
	code VARCHAR(50),
	description TEXT
);

SELECT COUNT(*) FROM conditions;   -- 8,376 rows

-- Lab results and vitals: one row per measurement
CREATE TABLE observations (
	obs_date DATE,
	patient VARCHAR(50),
	encounter VARCHAR(50),
	code VARCHAR(50),
	description TEXT,
	obs_value TEXT,
	units VARCHAR(50),
	obs_type VARCHAR(50)
);

SELECT COUNT(*) FROM observations;   -- 299,697 rows

-- Patient demographics, including birth and death dates
CREATE TABLE patients(
	patient_id VARCHAR(50),
	birthdate DATE,
	deathdate DATE,
	ssn VARCHAR(50),
	drivers VARCHAR(50),
	passport VARCHAR(50),
	prefix VARCHAR(50),
	first_name VARCHAR(50),
	last_name VARCHAR(50),
	suffix VARCHAR(50),
	maiden VARCHAR(50),
	marital VARCHAR(50),
	race VARCHAR(50),
	ethnicity VARCHAR(50),
	gender VARCHAR(50),
	birthplace TEXT,
	address TEXT,
	city VARCHAR(50),
	patient_state VARCHAR(50),
	county VARCHAR(50),
	zip VARCHAR(50),
	lat NUMERIC,
	lon NUMERIC,
	healthcare_expenses NUMERIC,
	healthcare_coverage NUMERIC
);

SELECT COUNT(*) FROM patients;   -- 1,171 rows
