import json
import pytest

from backend.services import radar_india_extra as x

# Bound at import time: the autouse conftest fixture replaces the module attribute during tests.
_real_fetch_extra = x.fetch_extra_india_opportunities

ORACLE = {"items": [{"requisitionList": [
    {"Id": "161771", "Title": "Intern Bachelors AI", "PostedDate": "2026-11-12",
     "PrimaryLocation": "Bengaluru, Karnataka, India", "PrimaryLocationCountry": "IN"},
    {"Id": "160043", "Title": "Internship Manufacturing Engineering Technician", "PostedDate": "2026-10-22",
     "PrimaryLocation": "Toronto, Canada", "PrimaryLocationCountry": "CA"},
    {"Id": "161000", "Title": "Senior Software Engineer", "PostedDate": "2026-11-01",
     "PrimaryLocation": "Hyderabad, Telangana, India", "PrimaryLocationCountry": "IN"},
    {"Id": "../evil", "Title": "Intern Hardware", "PrimaryLocation": "Pune, India", "PrimaryLocationCountry": "IN"},
    {"Id": "", "Title": "Intern No Id", "PrimaryLocation": "Pune, India", "PrimaryLocationCountry": "IN"},
]}]}

AMAZON = {"hits": 3, "jobs": [
    {"title": "Financial Analyst Intern", "location": "IN, KA, Bengaluru", "job_path": "/en/jobs/10498382/financial-analyst-intern",
     "posted_date": "August 11, 2026"},
    {"title": "Area Manager", "location": "IN, KA, Bengaluru", "job_path": "/en/jobs/10602991/area-manager"},
    {"title": "Software Dev Intern", "location": "IE, D, Dublin", "job_path": "/en/jobs/1/sde-intern"},
    {"title": "Bad Path Intern", "location": "IN, KA, Bengaluru", "job_path": "https://evil.example/x"},
]}


def test_oracle_keeps_only_india_interns_with_safe_ids():
    out = x.parse_oracle_hcm(ORACLE, "Honeywell", "ibqbjb.fa.ocs.oraclecloud.com", "CX_1")
    assert [o["role_title"] for o in out] == ["Intern Bachelors AI"]
    o = out[0]
    assert o["official_application_url"] == "https://ibqbjb.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/161771"
    assert o["company_name"] == "Honeywell" and o["country"] == "India" and o["is_india_eligible"] is True


def test_oracle_rejects_foreign_hosts_and_bad_payloads():
    assert x.parse_oracle_hcm(ORACLE, "X", "evil.example.com", "CX_1") == []
    assert x.parse_oracle_hcm({}, "X", "a.oraclecloud.com", "CX_1") == []
    assert x.parse_oracle_hcm({"items": []}, "X", "a.oraclecloud.com", "CX_1") == []
    assert x.parse_oracle_hcm(None, "X", "a.oraclecloud.com", "CX_1") == []


def test_amazon_keeps_only_india_interns_on_amazon_jobs():
    out = x.parse_amazon(AMAZON)
    assert [o["role_title"] for o in out] == ["Financial Analyst Intern"]
    assert out[0]["official_application_url"] == "https://www.amazon.jobs/en/jobs/10498382/financial-analyst-intern"
    assert x.parse_amazon({}) == [] and x.parse_amazon(None) == []


def test_programmes_have_required_fields_and_official_urls():
    progs = x.programme_opportunities()
    assert len(progs) >= 2
    for p in progs:
        for key in ("company_name", "role_title", "canonical_url", "official_application_url", "current_status",
                    "opportunity_type", "employer_type", "category"):
            assert p.get(key) is not None or key == "x"
        assert p["official_application_url"].startswith("https://")
        assert p["application_url_checked"] is False


@pytest.mark.asyncio
async def test_fetchers_never_raise_when_the_network_fails(monkeypatch):
    async def boom(url, timeout=10.0, **kw):
        raise OSError("network down")

    monkeypatch.setattr(x, "safe_http_get", boom)
    assert await x.fetch_oracle_hcm_opportunities() == []
    assert await x.fetch_amazon_opportunities() == []
    assert len(await _real_fetch_extra()) == len(x.programme_opportunities())


@pytest.mark.asyncio
async def test_oracle_pagination_stops_after_a_short_page(monkeypatch):
    calls = []

    async def fake(url, timeout=10.0, **kw):
        calls.append(url)
        return 200, json.dumps(ORACLE), {}

    monkeypatch.setattr(x, "safe_http_get", fake)
    out = await x.fetch_oracle_hcm_opportunities()
    assert len(calls) == 1 and len(out) == 1
