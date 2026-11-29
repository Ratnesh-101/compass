"""Radar ranking demotes non-technical roles for technical profiles; Eligible matches counts by id."""
from backend.models_radar import (
    EligibilityClassification as EC,
    OpportunityOut,
    OpportunityStatus,
    UserOpportunityProfileIn,
)
from backend.services.radar_quality import (
    count_eligible_matches,
    is_non_technical_role,
    is_technical_profile,
    profile_country_of,
    recommendation_rank_key,
)
from backend.skills.handlers import radar as radar_handler
from backend.services import radar_quality


def _opp(idx, role, cls):
    return OpportunityOut(
        id=idx, company_name=f"Co{idx}", normalized_company=f"co{idx}", role_title=role, category="general",
        canonical_url=f"https://example.com/{idx}", current_status=OpportunityStatus.OPEN_CONFIRMED,
        country="India", is_india_eligible=True, eligibility_classification=cls,
    )


CSE = UserOpportunityProfileIn(degree="CSE", skills=["React", "Python", "TypeScript"])


def test_technical_profile_detection():
    assert is_technical_profile(CSE)
    assert is_technical_profile(UserOpportunityProfileIn(degree="B.Tech CSE"))
    assert not is_technical_profile(UserOpportunityProfileIn(degree="BBA"))
    assert not is_technical_profile(None)


def test_non_technical_titles():
    for title in ("Talent Acquisition Intern", "Payroll Trainee", "HR Intern", "Marketing Intern"):
        assert is_non_technical_role(title), title
    for title in ("Software Engineer Intern", "Data Science Intern", "Frontend Developer Intern"):
        assert not is_non_technical_role(title), title


def test_eligible_hr_roles_rank_below_technical_roles():
    items = [
        _opp(1, "Talent Acquisition Intern", EC.ELIGIBLE),
        _opp(2, "Payroll Trainee", EC.ELIGIBLE),
        _opp(3, "Software Engineer Intern", EC.INSUFFICIENT_INFORMATION),
        _opp(4, "Frontend Developer Intern", EC.POTENTIAL_MATCH),
    ]
    country = profile_country_of(CSE)
    ranked = sorted(items, key=lambda o: recommendation_rank_key(o, CSE, country))
    assert [o.id for o in ranked][:2] == [4, 3]
    assert {o.id for o in ranked[2:]} == {1, 2}


def test_non_technical_profile_keeps_old_order():
    bba = UserOpportunityProfileIn(degree="BBA")
    items = [_opp(1, "Software Engineer Intern", EC.POTENTIAL_MATCH), _opp(2, "HR Intern", EC.ELIGIBLE)]
    ranked = sorted(items, key=lambda o: recommendation_rank_key(o, bba, "india"))
    assert [o.id for o in ranked] == [2, 1]


def test_chat_scoring_and_radar_share_the_same_non_tech_list():
    assert radar_handler._NON_TECH_RE is radar_quality.NON_TECH_ROLE_RE


def test_eligible_matches_counts_distinct_eligible_and_possible_cards():
    recommended = [_opp(1, "SWE Intern", EC.ELIGIBLE), _opp(2, "ML Intern", EC.POTENTIAL_MATCH)]
    open_now = [_opp(1, "SWE Intern", EC.ELIGIBLE), _opp(3, "Web Intern", EC.ELIGIBLE)]
    assert count_eligible_matches(recommended, open_now) == 3
    # an eligible card on the Open Now list counts even when the recommended list is empty
    assert count_eligible_matches([], open_now) == 2
    assert count_eligible_matches([], []) == 0
