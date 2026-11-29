"""Eligible matches count, label consistency, default-view demotion, degree text and plan timezone label."""
from datetime import datetime, timezone

from backend.models_radar import (
    EligibilityClassification as EC,
    OpportunityOut,
    OpportunityStatus,
    UserOpportunityProfileIn,
)
from backend.services import chat_plan_week as cpw
from backend.services.radar_profile_parse import format_degree
from backend.services.radar_quality import (
    apply_role_relevance,
    count_eligible_matches,
    is_technical_role,
    role_fit_weight,
)

CSE = UserOpportunityProfileIn(degree="B.Tech CSE", skills=["React", "Python", "TypeScript"])
BBA = UserOpportunityProfileIn(degree="BBA")


def _opp(idx, role, cls, category="general"):
    return OpportunityOut(
        id=idx, company_name=f"Co{idx}", normalized_company=f"co{idx}", role_title=role, category=category,
        canonical_url=f"https://example.com/{idx}", current_status=OpportunityStatus.OPEN_CONFIRMED,
        country="India", is_india_eligible=True, eligibility_classification=cls,
    )


def test_counter_counts_possible_matches_not_only_eligible():
    cards = [
        _opp(1, "Frontend Developer Intern", EC.POTENTIAL_MATCH),
        _opp(2, "Software Engineer Intern", EC.ELIGIBLE),
        _opp(3, "Operations Intern", EC.INSUFFICIENT_INFORMATION),
        _opp(4, "Backend Engineer Intern", EC.INELIGIBLE),
    ]
    assert count_eligible_matches(cards, profile=CSE) == 2


def test_counter_equals_cards_with_eligible_or_possible_label_for_relevant_roles():
    cards = [
        _opp(1, "Talent Acquisition Intern", EC.POTENTIAL_MATCH),
        _opp(2, "Python Developer Intern", EC.POTENTIAL_MATCH),
        _opp(3, "Data Engineer Intern", EC.ELIGIBLE),
        _opp(4, "HR Intern", EC.ELIGIBLE),
    ]
    assert count_eligible_matches(cards, cards, profile=CSE) == 2
    # a profile that is not technical keeps counting every eligible or possible card
    assert count_eligible_matches(cards, profile=BBA) == 4


def test_hr_role_never_gets_a_better_label_than_a_technical_role():
    hr = apply_role_relevance(EC.POTENTIAL_MATCH, "Possible match: x", "Talent Acquisition Intern", CSE)
    hr_eligible = apply_role_relevance(EC.ELIGIBLE, "Confirmed", "Payroll Trainee", CSE)
    tech = apply_role_relevance(EC.INSUFFICIENT_INFORMATION, "unknown", "Frontend Developer Intern", CSE)
    assert hr[0] == hr_eligible[0] == EC.INSUFFICIENT_INFORMATION
    assert tech[0] == EC.POTENTIAL_MATCH
    assert "Possible match" in tech[1]


def test_unconfirmed_stays_its_own_state_for_unclear_roles_and_other_profiles():
    assert apply_role_relevance(EC.INSUFFICIENT_INFORMATION, "e", "Operations Intern", CSE)[0] == EC.INSUFFICIENT_INFORMATION
    assert apply_role_relevance(EC.INSUFFICIENT_INFORMATION, "e", "Frontend Developer Intern", BBA)[0] == EC.INSUFFICIENT_INFORMATION
    assert apply_role_relevance(EC.INELIGIBLE, "e", "Frontend Developer Intern", CSE)[0] == EC.INELIGIBLE
    assert not is_technical_role("Talent Acquisition Intern")


def test_default_view_sort_demotes_hr_but_keeps_stored_order_otherwise():
    items = [
        _opp(1, "Talent Acquisition Intern", EC.POTENTIAL_MATCH),
        _opp(2, "HR Onboarding Intern", EC.POTENTIAL_MATCH),
        _opp(3, "Software Engineer Intern", EC.POTENTIAL_MATCH),
        _opp(4, "Cloud Platform Intern", EC.POTENTIAL_MATCH),
    ]
    ranked = sorted(items, key=lambda o: role_fit_weight(o, CSE))
    assert [o.id for o in ranked] == [3, 4, 1, 2]
    assert [o.id for o in sorted(items, key=lambda o: role_fit_weight(o, BBA))] == [1, 2, 3, 4]
    prefers_hr = UserOpportunityProfileIn(degree="CSE", skills=["Python"], preferred_roles=["talent"])
    assert role_fit_weight(items[0], prefers_hr) == 0


def test_degree_text_does_not_repeat_the_field():
    assert format_degree("B.Tech in Computer Science and Engineering", "Computer Science") == (
        "B.Tech in Computer Science and Engineering"
    )
    assert format_degree("B.Tech Computer Science & Engineering", "Computer Science and Engineering") == (
        "B.Tech Computer Science & Engineering"
    )
    assert format_degree("B.Tech", "Computer Science") == "B.Tech in Computer Science"


def test_plan_reply_shows_canonical_kolkata_zone_name():
    scheduled = [{
        "task_id": 1, "title": "Finish report",
        "scheduled_start": "2025-01-07T03:30:00+00:00", "scheduled_end": "2025-01-07T04:30:00+00:00",
    }]
    now = datetime(2025, 1, 6, 12, 0, tzinfo=timezone.utc)
    plan = cpw.build_week_plan(scheduled, [], [{"id": 1, "title": "Finish report"}], "Asia/Calcutta", {}, now=now)
    assert "Asia/Calcutta" not in plan["text"]
    assert "Asia/Kolkata (IST)" in plan["text"]
