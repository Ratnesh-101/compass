"""Career Copilot fixes: exports carry portfolio/work authorization/notice period,
radar rows expose the user's Career application, and the match verdict explains its numbers."""
import io

from backend.models_career import ResumeContent, ResumeOut, ResumeEducationItem
from backend.models_radar import OpportunityOut, OpportunityStatus
from backend.services.career_job_match import analyze_job_and_match
from backend.services.career_resume import (
    generate_resume_docx,
    generate_resume_html,
    resume_extra_details,
)
from backend.services.radar_quality import merge_duplicates


def _content(**kw) -> ResumeContent:
    base = dict(
        full_name="Asha Rao",
        email="asha@example.com",
        education=[ResumeEducationItem(institution="IIT Madras", degree="B.Tech", end_year=2026)],
        skills=["Python", "SQL"],
        relevant_links=["https://asha.dev/portfolio"],
        evidence_notes={"work_authorization": "Authorised to work in India", "notice_period": "Immediately available"},
    )
    base.update(kw)
    return ResumeContent(**base)


def _opp(opp_id=1, **kw) -> OpportunityOut:
    base = dict(
        id=opp_id,
        company_name="Acme",
        normalized_company="Acme",
        role_title="Backend Intern",
        opportunity_type="internship",
        category="software_engineering",
        canonical_url=f"https://acme.example/jobs/{opp_id}",
        current_status=OpportunityStatus.OPEN_CONFIRMED,
    )
    base.update(kw)
    return OpportunityOut(**base)


def test_extra_details_lists_portfolio_auth_and_notice():
    details = resume_extra_details(_content())
    assert ("Portfolio", "https://asha.dev/portfolio", True) in details
    assert ("Work authorization", "Authorised to work in India", False) in details
    assert ("Notice period", "Immediately available", False) in details


def test_extra_details_skips_blank_and_duplicate_links():
    c = _content(relevant_links=[], evidence_notes={})
    assert resume_extra_details(c) == []
    c = _content(github_or_portfolio="https://asha.dev/portfolio", evidence_notes={})
    assert resume_extra_details(c) == []


def test_html_export_includes_extra_details():
    html_out = generate_resume_html(ResumeOut(id=1, user_id="u", title="R", content=_content()))
    assert "https://asha.dev/portfolio" in html_out
    assert "Work authorization: Authorised to work in India" in html_out
    assert "Notice period: Immediately available" in html_out


def test_docx_export_includes_extra_details():
    import docx

    data = generate_resume_docx(ResumeOut(id=1, user_id="u", title="R", content=_content()))
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    assert "Portfolio: https://asha.dev/portfolio" in text
    assert "Work authorization: Authorised to work in India" in text
    assert "Notice period: Immediately available" in text


def test_merge_duplicates_keeps_career_application_of_any_row():
    plain = _opp(1)
    prepared = _opp(2, career_application_id=77, career_application_status="PREPARING", career_application_opportunity_id=2)
    merged = merge_duplicates([plain, prepared])
    assert merged.career_application_id == 77
    assert merged.career_application_status == "PREPARING"
    assert merged.career_application_opportunity_id == 2
    # The row that owns the application is the one shown, so opening it never makes a second application.
    assert merged.id == 2


def test_merge_duplicates_without_application_leaves_fields_empty():
    merged = merge_duplicates([_opp(1), _opp(2)])
    assert merged.career_application_id is None


def test_verdict_explains_count_versus_percentage():
    master = _content(skills=["Python", "SQL", "Docker"], projects=[], relevant_links=[], evidence_notes={})
    opp = _opp(description="Requirements:\n- Python\n- SQL\n- Docker\n- Kubernetes\n- Go\n")
    report = analyze_job_and_match(opp, master)
    assert "required skills shown)" in report.summary_verdict
    assert " of " in report.summary_verdict
