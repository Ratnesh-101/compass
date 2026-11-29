"""Education lines in an uploaded resume become one entry per institution+degree block."""
import pytest

from backend.memory.radar import derive_profile_from_master_resume
from backend.models_career import ResumeEducationItem
from backend.services.career_profile_derive import resume_facts
from backend.services.career_resume import parse_uploaded_resume_text
from backend.services.career_resume_parse_fixes import merge_split_education_items

INST = "Example Institute of Technology"
DEG = "B.Tech in Computer Science and Engineering"


def _resume(*edu_lines: str) -> str:
    return "Jane Doe\njane@example.com\n\nEducation\n" + "\n".join(edu_lines) + "\n\nSkills\nPython\n"


CASES = {
    "institution_then_degree": [f"{INST}, Pune", f"{DEG} | 2024 - May 2028"],
    "degree_then_institution": [f"{DEG} | 2024 - May 2028", f"{INST}, Pune"],
    "same_line_comma": [f"{INST}, Pune, {DEG}, 2024 - May 2028"],
    "same_line_pipe": [f"{INST} | {DEG} | 2024 - May 2028 | CGPA 8.4/10"],
    "same_line_dash": [f"{INST} - {DEG} - 2024 - May 2028"],
    "with_cgpa_line": [f"{INST}, Pune", f"{DEG} | 2024 - May 2028", "CGPA: 8.4/10"],
    "degree_first_with_cgpa": [f"{DEG} | 2024 - May 2028", "CGPA: 8.4/10", f"{INST}, Pune"],
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_one_entry_with_real_institution_and_degree(name):
    content = parse_uploaded_resume_text(_resume(*CASES[name]))
    assert len(content.education) == 1
    e = content.education[0]
    assert e.institution.startswith(INST)
    assert e.degree == DEG
    assert e.institution != e.degree
    assert (e.start_year, e.end_year) == (2024, 2028)


@pytest.mark.parametrize("name", sorted(CASES))
def test_degree_and_may_graduation_reach_the_profile(name):
    content = parse_uploaded_resume_text(_resume(*CASES[name]))
    facts = resume_facts(content)
    assert facts["grad_month"] == 5 and facts["grad_year"] == 2028
    profile = derive_profile_from_master_resume(content)
    assert profile.degree == "B.Tech"
    assert profile.degree_specialization == "Computer Science and Engineering"
    assert profile.university.startswith(INST)
    assert profile.grad_month == 5 and profile.grad_year == 2028


def test_no_month_keeps_the_default():
    content = parse_uploaded_resume_text(_resume(f"{INST}, Pune", f"{DEG} | 2024 - 2028"))
    assert resume_facts(content)["grad_month"] is None
    assert derive_profile_from_master_resume(content).grad_month == 6


def test_degree_only_line_is_not_used_as_institution():
    content = parse_uploaded_resume_text(_resume(f"{DEG} | 2024 - 2028"))
    assert len(content.education) == 1
    assert content.education[0].degree == DEG
    assert content.education[0].institution == ""


def test_two_real_degrees_stay_separate():
    content = parse_uploaded_resume_text(
        _resume(f"{INST}, Pune", f"{DEG} | 2024 - May 2028", "City Junior College | HSC | 2022 - 2024")
    )
    assert len(content.education) == 2


def test_merge_helper_joins_both_orders():
    inst = ResumeEducationItem(institution=INST, degree="")
    deg = ResumeEducationItem(institution=DEG, degree=DEG, end_year=2028)
    for items in ([inst, deg], [deg.model_copy(), inst.model_copy()]):
        merged = merge_split_education_items([i.model_copy() for i in items])
        assert len(merged) == 1
        assert merged[0].institution == INST and merged[0].degree == DEG and merged[0].end_year == 2028
