"""Career follow-ups from live QA: requirement extraction junk, 'Good to have' split, no double verdicts."""
from backend.models_career import ResumeContent
from backend.models_radar import OpportunityOut, OpportunityStatus
from backend.services.career_job_filters import clean_skill_item, is_requirement_fragment
from backend.services.career_job_match import (
    analyze_job_and_match,
    extract_job_sections,
    parse_job_skill_lists,
)

JD = """Frontend Intern
Requirements:
Strong foundation in Computer Science fundamentals including data structures, algorithms
Fluency in HTML
Experience developing
Hands-on with related web technologies
Good to have:
Knowledge of Docker
Exposure to cloud platforms such as AWS and
Responsibilities:
Build features with the team
"""


def _opp(desc: str) -> OpportunityOut:
    return OpportunityOut(
        id=1, company_name="Acme", normalized_company="acme", role_title="Frontend Intern", category="swe",
        description=desc,
        canonical_url="https://acme.example/1", current_status=OpportunityStatus.OPEN_CONFIRMED,
    )


def test_junk_items_are_not_skills():
    assert clean_skill_item("developing") is None
    assert clean_skill_item("related web technologies") is None
    assert clean_skill_item("Fluency in HTML") == "HTML"
    assert clean_skill_item("experience with") is None


def test_fragment_detection():
    assert is_requirement_fragment("developing")
    assert is_requirement_fragment("Exposure to cloud platforms such as AWS and")
    assert not is_requirement_fragment("Strong foundation in data structures")


def test_good_to_have_heading_is_split_into_preferred():
    sec = extract_job_sections(JD)
    assert any("Docker" in p for p in sec["preferred"])
    assert not any("good to have" in m.lower() for m in sec["mandatory"])
    assert not any("Docker" in m for m in sec["mandatory"])
    assert all("developing" != m.lower() for m in sec["mandatory"])
    assert not any(m.lower().endswith(" and") for m in sec["preferred"] + sec["mandatory"])


def test_required_skills_have_no_junk():
    required, nice = parse_job_skill_lists(JD)
    low = {s.lower() for s in required}
    assert "developing" not in low and "related web technologies" not in low
    assert "html" in low
    assert "docker" in {s.lower() for s in nice}


def test_sentence_is_scored_by_its_parts():
    master = ResumeContent(full_name="A B", skills=["Python"])
    report = analyze_job_and_match(_opp(JD), master)
    assert "algorithms" in {s.lower() for s in report.missing_skills}
    sentence = [m for m in report.matches if m.category == "qualification" and "foundation" in m.requirement.lower()]
    assert sentence, "sentence requirement should be reported"
    assert all(m.match_status != "supported" for m in sentence)
    supported = {m.requirement.lower() for m in report.matches if m.match_status == "supported"}
    missing = {m.requirement.lower() for m in report.matches if m.match_status == "missing_evidence"}
    assert not supported & missing
    assert report.match_score < 100
