from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from backend.models_radar import EligibilityClassification as E, OpportunityOut, UserOpportunityProfileIn
from backend.services.radar_aggregator import is_aggregator_listing, is_aggregator_title, is_aggregator_url
from backend.services.radar_quality import evaluate_listing_eligibility, refine_listings


def _opp(oid, title, url="https://careers.acme.com/jobs/1", company="Acme", **kw):
    base = dict(id=oid, company_name=company, normalized_company=company.lower(), role_title=title, canonical_url=url, official_application_url=url,
                current_status="OPEN_CONFIRMED", country="India", location="Bengaluru, India", is_india_eligible=True,
                work_arrangement="onsite", category="software", employer_type="startup", sources=[])
    base.update(kw)
    return OpportunityOut(**base)


PROFILE = UserOpportunityProfileIn(skills=["Python"], degree="B.Tech CSE", academic_year=3, grad_year=2027, country_of_residence="India")


@pytest.mark.parametrize("title", [
    "Glassdoor | 453 startup internships jobs in India",
    "LinkedIn | Internship Software Jobs in India (1,000+ open)",
    "ISTI Portal | Internships",
])
def test_board_titles_detected(title):
    assert is_aggregator_title(title)


@pytest.mark.parametrize("title", ["Software Engineer Intern", "Research Intern", "Frontend Intern", "Data Science Internship"])
def test_real_titles_kept(title):
    assert not is_aggregator_title(title)


@pytest.mark.parametrize("url", [
    "https://www.instagram.com/p/abc123/",
    "https://www.linkedin.com/jobs/search/?keywords=intern",
    "https://in.indeed.com/jobs?q=intern",
    "https://www.glassdoor.co.in/Job/india-internship-jobs-SRCH_IL.0,5_IN115.htm",
    "https://www.facebook.com/groups/1/posts/2",
])
def test_board_urls_detected(url):
    assert is_aggregator_url(url)


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/jobs/view/123456/",
    "https://careers.acme.com/jobs/1",
    "https://evil.com/instagram.com/jobs",       # substring in path must not count
    "https://notinstagram.com/p/1",
    "",
])
def test_real_urls_kept(url):
    assert not is_aggregator_url(url)


def test_refine_drops_aggregators_by_default_and_can_keep_them():
    real = _opp(1, "Software Engineer Intern")
    board = _opp(2, "Glassdoor | 453 startup internships jobs", url="https://www.glassdoor.com/Job/x-jobs-SRCH.htm", company="Glassdoor")
    insta = _opp(3, "Hiring interns", url="https://www.instagram.com/p/xyz/", company="Someone")
    assert [o.id for o in refine_listings([real, board, insta])] == [1]
    kept = refine_listings([real, board, insta], drop_aggregators=False)
    assert {o.id for o in kept} == {1, 2, 3}
    assert is_aggregator_listing(board) and not is_aggregator_listing(real)


@pytest.mark.parametrize("title", ["Talent Acquisition Intern", "HR Intern", "Payroll Trainee", "Content Writing Intern"])
def test_non_technical_roles_never_match_for_technical_profile(title):
    cls, expl, _ = evaluate_listing_eligibility(_opp(1, title), PROFILE)
    assert cls not in (E.ELIGIBLE, E.POTENTIAL_MATCH)


def test_technical_role_with_unstated_requirements_is_possible_match():
    for title in ("Research Intern", "Frontend Intern", "Software Engineer Intern"):
        cls, _, _ = evaluate_listing_eligibility(_opp(1, title), PROFILE)
        assert cls == E.POTENTIAL_MATCH, title


@pytest.mark.asyncio
async def test_every_tab_gives_the_same_label(monkeypatch):
    from backend.memory import radar as mem
    from backend.routers import radar as router

    def items():
        return [_opp(1, "Talent Acquisition Intern"), _opp(2, "Research Intern"), _opp(3, "Frontend Intern")]

    monkeypatch.setattr(router, "_get_or_create_user_id", lambda request: "u1")
    monkeypatch.setattr(router, "get_user_opportunity_profile", AsyncMock(return_value=PROFILE))
    monkeypatch.setattr(router, "get_all_opportunities", AsyncMock(return_value=(items(), 3)))
    resp = await router.list_opportunities_endpoint(
        request=SimpleNamespace(), status=None, category=None, employer_type=None, work_arrangement=None,
        country=None, search=None, india_only=True, verified_only=False, recent_24h=False, page=1, page_size=20,
    )
    all_tab = {o.id: (o.eligibility_classification, o.eligibility_explanation) for o in resp.opportunities}
    open_tab = {o.id: (o.eligibility_classification, o.eligibility_explanation) for o in (mem._enrich_opportunity(i, PROFILE) for i in items())}
    assert all_tab == open_tab
    assert all_tab[1][0] not in (E.ELIGIBLE, E.POTENTIAL_MATCH)
    assert all_tab[2][0] == E.POTENTIAL_MATCH and all_tab[3][0] == E.POTENTIAL_MATCH


@pytest.mark.asyncio
async def test_all_listings_hides_boards_unless_show_unverified(monkeypatch):
    from backend.routers import radar as router

    board = _opp(2, "Glassdoor | 453 startup internships jobs", url="https://www.glassdoor.com/Job/x-jobs-SRCH.htm", company="Glassdoor")
    real = _opp(1, "Software Engineer Intern")
    monkeypatch.setattr(router, "_get_or_create_user_id", lambda request: "u1")
    monkeypatch.setattr(router, "get_user_opportunity_profile", AsyncMock(return_value=PROFILE))
    kw = dict(request=SimpleNamespace(), status=None, category=None, employer_type=None, work_arrangement=None,
              country=None, search=None, india_only=True, verified_only=False, recent_24h=False, page=1, page_size=20)
    monkeypatch.setattr(router, "get_all_opportunities", AsyncMock(return_value=([board, real], 2)))
    default = await router.list_opportunities_endpoint(**kw)
    assert [o.id for o in default.opportunities] == [1]
    shown = await router.list_opportunities_endpoint(show_unverified=True, **kw)
    assert [o.id for o in shown.opportunities] == [1, 2]




@pytest.mark.asyncio
async def test_total_and_has_more_describe_what_can_be_paged(monkeypatch):
    """The DB total counts hidden aggregator pages; Load more must not promise pages that come back empty."""
    from backend.routers import radar as router

    boards = [_opp(100 + i, f"Glassdoor | {i} startup internships jobs", url=f"https://www.glassdoor.com/Job/x{i}-jobs-SRCH.htm",
                   company=f"Glassdoor{i}") for i in range(30)]
    real = [_opp(i, "Software Engineer Intern", url=f"https://careers.acme.com/jobs/{i}", company=f"Acme{i}") for i in range(1, 6)]
    monkeypatch.setattr(router, "_get_or_create_user_id", lambda request: "u1")
    monkeypatch.setattr(router, "get_user_opportunity_profile", AsyncMock(return_value=PROFILE))
    monkeypatch.setattr(router, "get_all_opportunities", AsyncMock(return_value=(boards + real, 35)))
    kw = dict(request=SimpleNamespace(), status=None, category=None, employer_type=None, work_arrangement=None,
              country=None, search=None, india_only=True, verified_only=False, recent_24h=False, page_size=20)
    first = await router.list_opportunities_endpoint(page=1, **kw)
    assert len(first.opportunities) == 5
    assert first.total == 5
    assert first.has_more is False
