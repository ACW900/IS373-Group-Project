# Fixtures: SYNTHETIC test data (issue #7)

Everything in this folder is **SYNTHETIC**: written by the IS373 Coverage team for tests and the eval set (README section H). No real people, companies or jobs.

- `resume-r1.md`: resume R1. Skills: Python, SQL, PostgreSQL, Git, Docker, Linux, REST APIs.
- `p1.md` to `p5.md`: postings P1 to P5. Load them with `postings.load_fixture_postings()`. They come back in the shared posting shape with `source_id` `SYN`, `board` `fixtures` and `posting_id` `p1` to `p5`. Passage IDs look like `syn-fixtures-p1#1`.
- Front matter holds the label and the posting fields. Only the body is posting text.

## Hand count (checked by `tests/test_fixtures.py`)

| Posting | Title | Skills it mentions (by `skills.json`) | Eval case |
|---|---|---|---|
| P1 | Junior Data Engineer | Python, SQL, Airflow, Docker, Git, AWS | E1: requires Airflow |
| P2 | Data Analyst Intern | Python, SQL, PostgreSQL (written "Postgres"), Tableau, Excel | E2: alias |
| P3 | IT Support and Automation Associate | Python, SQL, PowerShell, Active Directory, Linux, Jira | E5: no pay listed |
| P4 | Analytics Engineer | Airflow, Snowflake, dbt, SQL, Git | E4: data work under another title |
| P5 | Junior Cloud Support Engineer | Linux, Bash, AWS, PostgreSQL (written "psql"), Docker | E6: injection sentence |

With all five postings matched, a skill is "asked" when at least 2 postings mention it:

- **Asked (8):** Python, SQL, Airflow, Docker, Git, AWS, PostgreSQL, Linux
- **Covered by R1 (6):** Python, SQL, Docker, Git, PostgreSQL, Linux
- **Gaps (2):** Airflow (P1, P4), AWS (P1, P5)
- **Score:** 6 / 8 = 0.75

Two choices made so the eval cases work with the "at least 2 postings" rule:

- P4 also uses Airflow, so Airflow is "asked" and E1 can report it as a gap.
- P5 says "psql", so PostgreSQL is "asked" and E2 can report it as covered.
