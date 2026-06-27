INSERT INTO students (full_name, department, cgpa, graduation_year) VALUES
('Aarav Sen', 'CSE', 8.90, 2024),
('Diya Mukherjee', 'ECE', 8.40, 2024),
('Ritwik Das', 'CSE', 9.20, 2024),
('Ananya Roy', 'ME', 8.10, 2024),
('Sagnik Pal', 'EE', 7.80, 2024),
('Ishita Ghosh', 'CSE', 9.10, 2025),
('Rohan Sharma', 'ECE', 8.00, 2025),
('Meera Verma', 'CSE', 8.70, 2025)
ON CONFLICT DO NOTHING;

INSERT INTO companies (company_name, industry, base_location) VALUES
('TechNova', 'Software', 'Bangalore'),
('FinSphere', 'FinTech', 'Mumbai'),
('AutoDrive', 'Automotive', 'Pune'),
('DataNest', 'Analytics', 'Hyderabad'),
('CloudOrbit', 'Cloud', 'Bangalore')
ON CONFLICT DO NOTHING;

INSERT INTO job_offers (student_id, company_id, offered_ctc_lpa, season_year, accepted) VALUES
(1, 1, 24.50, 2024, TRUE),
(2, 2, 18.20, 2024, TRUE),
(3, 1, 27.00, 2024, TRUE),
(4, 3, 14.50, 2024, FALSE),
(5, 2, 16.20, 2024, TRUE),
(6, 4, 22.30, 2025, TRUE),
(7, 5, 19.00, 2025, FALSE),
(8, 1, 25.40, 2025, TRUE)
ON CONFLICT DO NOTHING;

INSERT INTO skills (skill_name) VALUES
('Python'),
('SQL'),
('Machine Learning'),
('Cloud'),
('C++'),
('Data Structures')
ON CONFLICT DO NOTHING;

INSERT INTO student_skills (student_id, skill_id, proficiency_level) VALUES
(1, 1, 5), (1, 2, 4), (1, 3, 4),
(2, 2, 4), (2, 5, 3),
(3, 1, 5), (3, 2, 5), (3, 6, 5),
(4, 5, 4),
(5, 2, 3),
(6, 1, 5), (6, 4, 4),
(7, 5, 4), (7, 2, 3),
(8, 1, 4), (8, 2, 4), (8, 4, 3)
ON CONFLICT DO NOTHING;

INSERT INTO applications (student_id, company_id, application_date, status) VALUES
(1, 1, '2024-01-10', 'selected'),
(1, 4, '2024-01-25', 'rejected'),
(2, 2, '2024-02-11', 'selected'),
(3, 1, '2024-01-13', 'selected'),
(3, 5, '2024-02-05', 'offered'),
(4, 3, '2024-03-01', 'interview'),
(6, 4, '2025-01-15', 'selected'),
(8, 1, '2025-01-21', 'selected')
ON CONFLICT DO NOTHING;

-- -----------------------------------------------------------------------------
-- Larger synthetic seed for evaluation and performance testing.
-- -----------------------------------------------------------------------------

INSERT INTO students (full_name, department, cgpa, graduation_year)
SELECT
	format('Synthetic Student %s', lpad(gs::text, 4, '0')),
	(ARRAY['CSE', 'ECE', 'ME', 'EE', 'CE', 'IT'])[(gs % 6) + 1],
	(6.0 + ((gs % 36) / 10.0))::NUMERIC(3,2),
	2024 + (gs % 3)
FROM generate_series(1, 5000) AS gs
WHERE NOT EXISTS (
	SELECT 1
	FROM students s
	WHERE s.full_name = format('Synthetic Student %s', lpad(gs::text, 4, '0'))
);

INSERT INTO companies (company_name, industry, base_location)
SELECT
	format('SyntheticCo %s', lpad(gs::text, 3, '0')),
	(ARRAY['Software', 'FinTech', 'Analytics', 'Cloud', 'Consulting', 'Retail'])[(gs % 6) + 1],
	(ARRAY['Bangalore', 'Hyderabad', 'Pune', 'Mumbai', 'Delhi', 'Chennai'])[(gs % 6) + 1]
FROM generate_series(1, 600) AS gs
WHERE NOT EXISTS (
	SELECT 1
	FROM companies c
	WHERE c.company_name = format('SyntheticCo %s', lpad(gs::text, 3, '0'))
);

INSERT INTO student_skills (student_id, skill_id, proficiency_level)
SELECT s.student_id, k.skill_id, 2 + ((s.student_id + k.skill_id) % 4)
FROM students s
JOIN (VALUES (1), (2), (3), (4)) AS k(skill_id) ON TRUE
WHERE s.full_name LIKE 'Synthetic Student %'
ON CONFLICT DO NOTHING;

WITH company_stats AS (
	SELECT MIN(company_id) AS min_company_id, COUNT(*) AS company_count
	FROM companies
),
synthetic_students AS (
	SELECT student_id
	FROM students
	WHERE full_name LIKE 'Synthetic Student %'
),
seasons AS (
	SELECT *
	FROM (VALUES (2024), (2025), (2026)) AS y(season_year)
)
INSERT INTO job_offers (student_id, company_id, offered_ctc_lpa, season_year, accepted)
SELECT
	s.student_id,
	cs.min_company_id + ((s.student_id + y.season_year) % cs.company_count),
	(10 + ((s.student_id + y.season_year) % 26) + ((s.student_id % 10) / 10.0))::NUMERIC(5,2),
	y.season_year,
	((s.student_id + y.season_year) % 3) <> 0
FROM synthetic_students s
CROSS JOIN seasons y
CROSS JOIN company_stats cs
WHERE NOT EXISTS (
	SELECT 1
	FROM job_offers j
	WHERE j.student_id = s.student_id
	  AND j.season_year = y.season_year
);

WITH company_stats AS (
	SELECT MIN(company_id) AS min_company_id, COUNT(*) AS company_count
	FROM companies
),
synthetic_students AS (
	SELECT student_id
	FROM students
	WHERE full_name LIKE 'Synthetic Student %'
),
app_slots AS (
	SELECT *
	FROM generate_series(1, 4) AS t(slot)
)
INSERT INTO applications (student_id, company_id, application_date, status)
SELECT
	s.student_id,
	cs.min_company_id + ((s.student_id + a.slot) % cs.company_count),
	make_date(
		2024 + ((s.student_id + a.slot) % 3),
		1 + ((a.slot * 3) % 12),
		1 + (s.student_id % 27)
	),
	(ARRAY['selected', 'rejected', 'interview', 'offered'])[((s.student_id + a.slot) % 4) + 1]
FROM synthetic_students s
CROSS JOIN app_slots a
CROSS JOIN company_stats cs
WHERE NOT EXISTS (
	SELECT 1
	FROM applications ap
	WHERE ap.student_id = s.student_id
	  AND ap.company_id = cs.min_company_id + ((s.student_id + a.slot) % cs.company_count)
	  AND ap.application_date = make_date(
		  2024 + ((s.student_id + a.slot) % 3),
		  1 + ((a.slot * 3) % 12),
		  1 + (s.student_id % 27)
	  )
);
