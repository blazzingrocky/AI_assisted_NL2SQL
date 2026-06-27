CREATE TABLE IF NOT EXISTS students (
    student_id SERIAL PRIMARY KEY,
    full_name TEXT NOT NULL,
    department TEXT NOT NULL,
    cgpa NUMERIC(3,2) NOT NULL,
    graduation_year INT NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
    company_id SERIAL PRIMARY KEY,
    company_name TEXT NOT NULL,
    industry TEXT NOT NULL,
    base_location TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_offers (
    offer_id SERIAL PRIMARY KEY,
    student_id INT NOT NULL REFERENCES students(student_id),
    company_id INT NOT NULL REFERENCES companies(company_id),
    offered_ctc_lpa NUMERIC(5,2) NOT NULL,
    season_year INT NOT NULL,
    accepted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS skills (
    skill_id SERIAL PRIMARY KEY,
    skill_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS student_skills (
    student_id INT NOT NULL REFERENCES students(student_id),
    skill_id INT NOT NULL REFERENCES skills(skill_id),
    proficiency_level INT NOT NULL CHECK (proficiency_level BETWEEN 1 AND 5),
    PRIMARY KEY (student_id, skill_id)
);

CREATE TABLE IF NOT EXISTS applications (
    application_id SERIAL PRIMARY KEY,
    student_id INT NOT NULL REFERENCES students(student_id),
    company_id INT NOT NULL REFERENCES companies(company_id),
    application_date DATE NOT NULL,
    status TEXT NOT NULL
);
