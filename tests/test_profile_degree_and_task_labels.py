"""Saved profile degree/branch/month and deterministic task labels."""
from backend.memory.radar import derive_profile_from_master_resume
from backend.services.education_normalize import normalize_specialization, split_degree_and_branch
from backend.services.radar_profile_parse import format_degree
from backend.services.task_labels import (
    domain_from_text,
    priority_from_text,
    relabel_single,
    resolve_domain,
    resolve_priority,
)


def _resume(edu, notes=None):
    return {
        "education": [edu],
        "skills": ["Python"],
        "evidence_notes": notes or {},
    }


def test_degree_level_and_branch_are_split():
    level, branch = split_degree_and_branch("B.Tech in Computer Science and Engineering", "Computer Science")
    assert level == "B.Tech"
    assert branch == "Computer Science and Engineering"


def test_cse_variants_normalise_the_same_way():
    for text in ("CSE", "Computer Science & Engineering", "computer science and engineering"):
        assert normalize_specialization(text) == "Computer Science and Engineering"
    assert split_degree_and_branch("B.Tech (CSE)", None) == ("B.Tech", "Computer Science and Engineering")
    assert split_degree_and_branch("B.Tech", "Computer Science") == ("B.Tech", "Computer Science")


def test_degree_with_unknown_level_is_kept():
    assert split_degree_and_branch("Diploma in Design", None) == ("Diploma in Design", None)


def test_saved_profile_stores_level_and_full_branch_and_shows_it_once():
    p = derive_profile_from_master_resume(_resume({
        "institution": "XYZ University",
        "degree": "B.Tech in Computer Science and Engineering",
        "field_of_study": "Computer Science",
        "start_year": 2024,
        "end_year": 2028,
    }))
    assert p.degree == "B.Tech"
    assert p.degree_specialization == "Computer Science and Engineering"
    shown = format_degree(p.degree, p.degree_specialization)
    assert shown == "B.Tech in Computer Science and Engineering"
    assert shown.count("Computer Science") == 1


def test_stated_graduation_month_is_kept_and_missing_year_leaves_month_unset():
    with_month = derive_profile_from_master_resume(_resume(
        {"institution": "XYZ", "degree": "B.Tech", "end_year": 2028}, {"grad_month_1": "5"}))
    assert with_month.grad_month == 5
    no_year = derive_profile_from_master_resume(_resume({"institution": "XYZ", "degree": "B.Tech"}))
    assert no_year.grad_year is None
    assert no_year.grad_month is None


def test_priority_needs_urgency_words():
    assert priority_from_text("Finish report due tomorrow 5pm") is None
    assert resolve_priority("Finish report due tomorrow 5pm") == "medium"
    assert resolve_priority("finish the report asap") == "urgent"
    assert resolve_priority("submit immediately") == "urgent"
    assert resolve_priority("this is important") == "high"
    assert resolve_priority("high priority: call vendor") == "high"
    assert resolve_priority("jaldi karo") == "urgent"
    assert resolve_priority("zaroori kaam") == "high"
    assert resolve_priority("do it whenever") == "low"
    assert resolve_priority("low priority cleanup") == "low"
    assert resolve_priority("this is not urgent") == "medium"


def test_explicit_priority_wins():
    assert resolve_priority("lab report asap", explicit="low") == "low"
    assert resolve_priority("task priority: high") == "high"


def test_domain_rules_and_model_fallback():
    assert domain_from_text("DBMS lab record") == "coursework"
    assert domain_from_text("Finish report due tomorrow 5pm") == "coursework"
    assert domain_from_text("hackathon demo video") == "hackathon"
    assert domain_from_text("fix bug and deploy") == "code"
    assert domain_from_text("call mom") is None
    assert resolve_domain("call mom", "code") == "code"  # model used only when no rule matches
    assert resolve_domain("call mom", None) == "general"
    assert resolve_domain("study for exam", "code") == "coursework"  # a rule is never overridden by the model
    assert resolve_domain("study for exam", "code", explicit="general") == "general"


def test_same_input_gets_the_same_labels_whatever_the_model_guessed():
    msg = "add task Finish report due tomorrow 5pm"
    a = relabel_single({"title": "Finish report", "domain": "general", "priority": "urgent"}, msg)
    b = relabel_single({"title": "Finish report", "domain": "code", "priority": "low"}, msg)
    assert (a["domain"], a["priority"]) == (b["domain"], b["priority"]) == ("coursework", "medium")
