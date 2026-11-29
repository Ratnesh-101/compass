"""Compass - job-posting boilerplate filters and summary percent (Rubrik Software Engineer (UI) QA case)."""

from backend.models_career import ResumeContent
from backend.models_radar import OpportunityOut, OpportunityStatus
from backend.services.career_job_filters import clean_skill_item, display_percent, is_boilerplate_line
from backend.services.career_job_match import analyze_job_and_match, parse_job_skill_lists

RUBRIK_LIKE = """Software Engineer (UI)
About the role
You will build the UI for our data security platform.
Required skills:
Strong knowledge of JavaScript, TypeScript, including data structures, algorithms and tools
Experience with React
Nice to have:
GraphQL, Docker
Minimum eligibility criteria
CGPA 8 and above
No active backlogs
Follow us on [LinkedIn], [X (formerly Twitter)], [Instagram], [Rubrik.com].
Rubrik is an Equal Opportunity Employer. We consider all applicants without regard to race,
color, religion, sex, sexual orientation, gender identity, national origin, or disability.
"""

JUNK = (
    "tools", "including data structures", "x (formerly twitter)]", "instagram]", "rubrik.com]",
    "color", "religion", "cgpa 8", "above", "minimum eligibility criteria", "linkedin", "instagram",
)


def _lower(items):
    return [s.lower() for s in items]


def test_rubrik_posting_keeps_real_skills_and_drops_boilerplate():
    required, nice = parse_job_skill_lists(RUBRIK_LIKE)
    req, nic = _lower(required), _lower(nice)
    for skill in ("javascript", "typescript", "data structures", "algorithms", "react"):
        assert skill in req, (skill, required)
    assert nic == ["graphql", "docker"], nice
    for junk in JUNK:
        assert junk not in req and junk not in nic, (junk, required, nice)
    assert not any("]" in s or "[" in s for s in required + nice)


def test_clean_skill_item_rules():
    assert clean_skill_item("including data structures") == "data structures"
    assert clean_skill_item("such as Python") == "Python"
    for junk in ("tools", "Instagram]", "Rubrik.com]", "X (formerly Twitter", "https://x.com/rubrik",
                 "Minimum eligibility criteria", "Basic qualifications", "color, religion", "CGPA 8"):
        assert clean_skill_item(junk) is None, junk
    for ok in ("Node.js", "ASP.NET", "Socket.io", "C++", "CI/CD", "REST APIs"):
        assert clean_skill_item(ok) == ok


def test_boilerplate_line_does_not_flag_race_conditions():
    assert is_boilerplate_line("We are an equal opportunity employer")
    assert not is_boilerplate_line("Debugging race conditions in Go services")


def test_display_percent_rounds_half_up_like_the_badge():
    assert display_percent(12.5) == 13
    assert display_percent(12.4) == 12
    assert display_percent(99.0) == 99
    assert display_percent(-1) == 0


def test_summary_percent_matches_badge_rounding():
    text = "Requirements:\nPython, Go, Rust, Java, Kafka, Redis, Docker, Terraform\n"
    opp = OpportunityOut(
        id=1, company_name="Rubrik", normalized_company="rubrik", role_title="SWE", description=text,
        canonical_url="https://rubrik.example/jobs/1", current_status=OpportunityStatus.OPEN_CONFIRMED,
    )
    master = ResumeContent(full_name="A B", email="a@b.co", skills=["Python"])
    report = analyze_job_and_match(opportunity=opp, master=master)
    assert report.match_score == 12.5
    assert "Skill overlap estimate: 13%" in report.summary_verdict
