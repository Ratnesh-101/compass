"""Compass - Career Copilot live-QA follow-ups: prepare gate, missing-item message, print sections."""

import uuid

import pytest
from httpx import AsyncClient

from backend.memory.career import list_resumes
from backend.memory.radar import upsert_opportunity
from backend.models_career import ResumeContent, ResumeOut
from backend.services.career_flow import incomplete_profile_message, missing_for_prepare
from backend.services.career_resume import generate_resume_html

NO_EDUCATION = {
    "full_name": "Gate Tester",
    "email": "gate@example.com",
    "skills": ["Python", "React"],
}


def _headers() -> dict:
    return {"x-user-id": f"gate-{uuid.uuid4().hex[:8]}@compass.internal"}


async def _opp() -> int:
    return await upsert_opportunity("Gate Corp", "UI Intern", f"https://gate.test/careers/{uuid.uuid4().hex}")


def test_message_names_only_the_missing_items():
    assert incomplete_profile_message(["education"]) == "Add your education in My resume."
    assert incomplete_profile_message(["education", "skills"]) == "Add your education and skills in My resume."
    assert incomplete_profile_message(["name", "education", "skills"]) == "Add your name, education and skills in My resume."
    assert incomplete_profile_message(missing_for_prepare(None)).startswith("Upload your resume first")


def test_missing_for_prepare_checks_each_item():
    content = ResumeContent(**NO_EDUCATION)
    assert missing_for_prepare(content) == ["education"]
    content = ResumeContent(full_name="A", email="not-an-email", skills=[])
    assert missing_for_prepare(content) == ["email", "education", "skills"]


@pytest.mark.asyncio
async def test_single_prepare_blocks_before_creating_anything(client: AsyncClient):
    headers = _headers()
    assert (await client.put("/api/career/resumes/master", headers=headers, json=NO_EDUCATION)).status_code == 200
    opp_id = await _opp()

    resp = await client.post("/api/career/applications/prepare", headers=headers, params={"opportunity_id": opp_id})

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Add your education in My resume."
    apps = (await client.get("/api/career/applications", headers=headers)).json()
    assert not any(a.get("opportunity_id") == opp_id for a in apps)
    tailored = [r for r in await list_resumes(headers["x-user-id"]) if not r.is_master]
    assert tailored == []


@pytest.mark.asyncio
async def test_top_matches_message_names_only_missing_items(client: AsyncClient):
    headers = _headers()
    assert (await client.put("/api/career/resumes/master", headers=headers, json=NO_EDUCATION)).status_code == 200

    resp = await client.post("/api/career/auto-prepare", headers=headers, params={"scope": "top_matches"})

    body = resp.json()
    assert body["status"] == "incomplete_profile"
    assert body["message"] == "Add your education in My resume."


def test_print_view_omits_empty_projects_and_education():
    resume = ResumeOut(id=1, user_id="u", title="R", content=ResumeContent(**NO_EDUCATION))
    html_out = generate_resume_html(resume)
    assert "None specified" not in html_out
    assert "<h2>Projects</h2>" not in html_out
    assert "<h2>Education</h2>" not in html_out
    assert "<h2>Technical Skills</h2>" in html_out
