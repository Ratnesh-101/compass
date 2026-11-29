"""Regression tests for the career/radar live-verification round (graduation month, junk listings,
resume parse leftovers, tailored export details, claim checks)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from backend.models_career import ResumeContent, ResumeEducationItem, ResumeExperienceItem
from backend.models_radar import UserOpportunityProfileIn
from backend.services import claim_verifier as cv
from backend.services.career_profile_derive import resume_facts
from backend.services.career_resume import (
    generate_resume_docx,
    generate_resume_html,
    parse_grad_month,
    parse_uploaded_resume_text,
    tailor_resume_for_opportunity,
    with_master_extra_details,
)
from backend.services.radar_aggregator import is_aggregator_listing, is_aggregator_url, is_junk_page, is_junk_title

_RESUME = """Jane Doe
jane@example.com

EDUCATION
Example Institute of Technology (Aug 2023 - May 2027)
B.Tech in Computer Science, CGPA 8.4/10

EXPERIENCE
Software Intern, Zorvanthique Quantum Robotics Pvt Ltd (May 2025 - Jul 2025)
- Built a parser

SKILLS
Python, SQL
"""


# A. graduation month comes from the END of the range
@pytest.mark.parametrize(
    "text,month",
    [
        ("Aug 2023 - May 2027", 5),
        ("B.Tech, Aug 2023 to May 2027", 5),
        ("Expected May 2027", 5),
        ("Aug 2023 - Present", 6),
        ("2023-2027", 6),
    ],
)
def test_grad_month_is_from_range_end(text, month):
    assert parse_grad_month(text) == month


def test_parsed_resume_reports_end_month_and_clean_institution():
    content = parse_uploaded_resume_text(_RESUME)
    edu = content.education[0]
    assert edu.institution == "Example Institute of Technology"  # no stray "(" (H)
    assert (edu.start_year, edu.end_year) == (2023, 2027)
    assert content.evidence_notes["grad_month_1"] == "5"
    assert resume_facts(content)["grad_month"] == 5


# H. no stray "(" in the company, and the internship keeps its dates
def test_company_has_no_stray_parenthesis_and_dates_are_kept():
    content = parse_uploaded_resume_text(_RESUME)
    entries = content.experience + content.internships
    assert len(entries) == 1
    item = entries[0]
    assert item.company == "Zorvanthique Quantum Robotics Pvt Ltd"
    assert (item.start_date, item.end_date) == ("May 2025", "Jul 2025")
    assert "(" not in item.company and ")" not in item.company


def test_year_range_in_parentheses_leaves_no_bracket_on_institution():
    content = parse_uploaded_resume_text(
        "Jane Doe\njane@example.com\n\nEDUCATION\nOther University (2021 - 2025)\nB.Tech in Computer Science\n"
    )
    assert content.education[0].institution == "Other University"


# B. a new profile has no graduation month
def test_new_profile_has_no_graduation_month():
    assert UserOpportunityProfileIn().grad_month is None


# C. junk pages are not listings
@pytest.mark.parametrize(
    "url",
    [
        "https://in.indeed.com/q-software-intern-jobs.html",
        "https://www.merriam-webster.com/dictionary/apply",
        "https://www.va.gov/education/how-to-apply/",
        "https://www.depaul.edu/apply/",
        "https://www.quora.com/How-do-I-apply-for-an-internship",
        "https://www.linkedin.com/posts/someone_hiring-interns-activity-123",
        "https://medium.com/@x/how-to-get-an-internship-1a2b",
    ],
)
def test_junk_urls_are_excluded(url):
    assert is_aggregator_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/123456",
        "https://in.indeed.com/viewjob?jk=abc",
        "https://boards.greenhouse.io/acme/jobs/123",
        "https://careers.acme.com/jobs/456",
        "https://notmerriam-webster.com.evil.example/jobs/1",  # hostname is parsed, not substring-matched
    ],
)
def test_real_postings_are_kept(url):
    assert not is_aggregator_url(url)


@pytest.mark.parametrize("title", ["?", "", "   ", "...", "Page 5 of 6", "page 12 of 40 results"])
def test_junk_titles(title):
    assert is_junk_title(title)
    assert is_aggregator_listing(SimpleNamespace(role_title=title, official_application_url="https://x.example/job/1", canonical_url=None))


def test_normal_title_is_not_junk():
    assert not is_junk_title("Software Engineering Intern")
    assert is_junk_page("Software Intern", "https://www.quora.com/q") is True
    assert is_junk_page("Software Intern", "https://careers.acme.com/jobs/1") is False


# F. tailored resume exports carry Portfolio, Work authorization and Notice period
def _master() -> ResumeContent:
    return ResumeContent(
        full_name="Jane Doe",
        email="jane@example.com",
        skills=["Python"],
        education=[ResumeEducationItem(institution="Example Institute", degree="B.Tech", end_year=2027)],
        experience=[ResumeExperienceItem(company="Acme", role_title="Intern")],
        relevant_links=["https://jane.example.dev"],
        evidence_notes={"work_authorization": "India", "notice_period": "Immediate", "grad_month_1": "5"},
    )


def _opp():
    return SimpleNamespace(
        id=1, company_name="Acme", role_title="Intern", description="Python SQL", requirements=None, category="software",
        location="Remote", opportunity_type="internship",
    )


def test_tailored_resume_carries_master_details():
    tailored, _report, _status = tailor_resume_for_opportunity(_master(), _opp())
    assert tailored.relevant_links == ["https://jane.example.dev"]
    assert tailored.evidence_notes == {"work_authorization": "India", "notice_period": "Immediate"}


def test_older_tailored_resume_gets_master_details_at_export():
    old = ResumeContent(full_name="Jane Doe", email="jane@example.com")
    merged = with_master_extra_details(old, _master())
    assert merged.relevant_links == ["https://jane.example.dev"]
    assert merged.evidence_notes["notice_period"] == "Immediate"
    assert old.relevant_links == []  # the stored resume is not mutated
    resume = SimpleNamespace(id=2, title="Jane - Acme", content=merged, is_master=False, opportunity_id=1)
    html = generate_resume_html(resume, None)
    for text in ("Portfolio", "https://jane.example.dev", "Work authorization", "Notice period", "Immediate"):
        assert text in html
    assert generate_resume_docx(resume, None)[:2] == b"PK"


# I. fact checks
def test_personal_award_is_own_work_not_web_checked():
    assert cv.is_personal_award("Won hostel contest")
    assert not cv.is_personal_award("Smart India Hackathon 2024 national winner")
    content = ResumeContent(full_name="Jane", email="j@example.com", awards=["Won hostel contest"])
    assert [c for c in cv.extract_claims(content) if c["kind"] == "award"] == []
    assert cv.has_self_reported_content(content)


def test_daily_limit_message_is_shown_once_not_per_row():
    from backend.services.tavily_messages import TAVILY_LIMIT_MESSAGE

    class Limited(Exception):
        status_code = 429

    async def search(**_kw):
        raise Limited()

    content = ResumeContent(
        full_name="Jane", email="j@example.com",
        education=[ResumeEducationItem(institution="Example University", degree="B.Tech")],
        certifications=["Certified Widget Maker"],
        experience=[ResumeExperienceItem(company="Acme Corp", role_title="Intern")],
    )
    report = asyncio.run(cv.verify_claims(content, search=search, concurrency=1))
    assert report.notice == TAVILY_LIMIT_MESSAGE
    assert all(TAVILY_LIMIT_MESSAGE not in c.note for c in report.checks)
    assert any(c.note == "Could not check this online." for c in report.checks)
