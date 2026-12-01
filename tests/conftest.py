"""
Compass — Pytest Configuration & Test Fixtures.
"""

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlparse
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport

_project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_project_root))

# Suppress harmless GC teardown warnings when loops close before unexhausted generators
def _quiet_unraisablehook(unraisable):
    if unraisable.exc_value and "Event loop is closed" in str(unraisable.exc_value):
        return
    if hasattr(sys, "__unraisablehook__"):
        sys.__unraisablehook__(unraisable)

sys.unraisablehook = _quiet_unraisablehook

from dotenv import load_dotenv
load_dotenv()

# Capture pre-override production DATABASE_URL
_ORIGINAL_PROD_DB_URL = os.environ.get("DATABASE_URL", "").strip()

test_db_url = os.environ.get("TEST_DATABASE_URL", "").strip()

# Set DATABASE_URL and ENVIRONMENT before importing backend
if test_db_url:
    os.environ["DATABASE_URL"] = test_db_url
os.environ["ENVIRONMENT"] = "test"
os.environ["AUTH_TOKEN"] = "compass-test-auth-token"
os.environ.setdefault("OPENAI_API_KEY", "mock-openai-key")
os.environ.setdefault("NEBIUS_API_KEY", "mock-nebius-key")
os.environ.setdefault("TAVILY_API_KEY", "mock-tavily-key")

from backend.main import app
from backend.config import get_settings, PROTECTED_DB_HOSTS

settings = get_settings()
settings.ENVIRONMENT = "test"
settings.AUTH_TOKEN = "compass-test-auth-token"
if test_db_url:
    settings.DATABASE_URL = test_db_url


def validate_test_db_guard(
    test_url: str,
    prod_url: str,
    prod_marker: str = None,
) -> None:
    """Validate positive separation between test and production databases.
    Aborts via pytest.exit if test_url is missing, invalid, identical to prod_url,
    or if either matches PROTECTED_DB_HOSTS.
    """
    if not test_url:
        pytest.exit(
            "ABORTED: TEST_DATABASE_URL environment variable is not set. Refusing to run tests against default or production database.",
            returncode=1,
        )

    parsed_test = urlparse(test_url)
    test_hostname = (parsed_test.hostname or "").lower()
    test_db = (parsed_test.path or "").strip("/").lower()

    if not test_hostname:
        pytest.exit(
            "ABORTED: TEST_DATABASE_URL lacks a valid hostname. Refusing to run tests.",
            returncode=1,
        )

    if prod_marker and prod_marker.lower() in test_hostname:
        pytest.exit(
            f"ABORTED: TEST_DATABASE_URL contains production marker '{prod_marker}'. Refusing to run tests.",
            returncode=1,
        )

    if any(h in test_hostname for h in PROTECTED_DB_HOSTS):
        pytest.exit(
            f"ABORTED: TEST_DATABASE_URL targets protected production host '{test_hostname}'. Refusing to run tests.",
            returncode=1,
        )

    if prod_url:
        parsed_prod = urlparse(prod_url)
        prod_hostname = (parsed_prod.hostname or "").lower()
        prod_db = (parsed_prod.path or "").strip("/").lower()

        if any(h in prod_hostname for h in PROTECTED_DB_HOSTS):
            pytest.exit(
                f"ABORTED: Pre-override DATABASE_URL targets protected production host '{prod_hostname}'. Refusing to run tests.",
                returncode=1,
            )

        if test_url == prod_url or (prod_hostname and test_hostname == prod_hostname and test_db == prod_db):
            pytest.exit(
                "ABORTED: TEST_DATABASE_URL targets the identical host and database as DATABASE_URL. DATABASE_URL (dev) and TEST_DATABASE_URL must be different Neon branches (e.g., ci-test). Refusing to run tests.",
                returncode=1,
            )


def pytest_configure(config):
    """Guard against executing test runs against production database."""
    validate_test_db_guard(test_db_url, _ORIGINAL_PROD_DB_URL)


@pytest_asyncio.fixture
async def client():
    """Async HTTP client fixture configured against the FastAPI app instance."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", timeout=10.0) as ac:
        yield ac
    import asyncio
    await asyncio.sleep(0.05)


@pytest.fixture(autouse=True)
def _offline_tolerant_ssrf_dns(monkeypatch):
    """Keep radar verifier tests hermetic: unresolvable hostnames are tolerated, IP literals and
    internal hostnames are still blocked by the real SSRF validator."""
    import httpx
    from backend.services import radar_verifier, security

    real_is_safe_url = security.is_safe_url

    def tolerant_is_safe_url(url):
        ok, reason = real_is_safe_url(url)
        if not ok and "Could not resolve" in reason:
            return True, ""
        return ok, reason

    async def offline_fetch(url, *args, **kwargs):
        # The verifier's pinned-IP fetch must never touch the network in tests; tests that
        # exercise a fetch result patch `radar_verifier.safe_http_get_with_url` themselves.
        raise httpx.ConnectError("network access is disabled in tests")

    monkeypatch.setattr(radar_verifier, "is_safe_url", tolerant_is_safe_url, raising=False)
    monkeypatch.setattr(radar_verifier, "safe_http_get_with_url", offline_fetch, raising=False)


@pytest.fixture
def auth_headers(monkeypatch):
    """Valid authorization bearer header fixture."""
    token = settings.AUTH_TOKEN or "compass-test-auth-token"
    monkeypatch.setattr(settings, "AUTH_TOKEN", token)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(autouse=True)
async def test_db_lifecycle():
    """Clean up test state after each test only if a database pool is already active."""
    yield
    try:
        from backend.dependencies import _rate_store, _agent_rate_store
        _rate_store.clear()
        _agent_rate_store.clear()
    except Exception:
        pass
    try:
        from backend.services.rate_limiter import _MEM_BUCKETS
        _MEM_BUCKETS.clear()
    except Exception:
        pass
    try:
        os.environ["ENVIRONMENT"] = "test"
        settings.ENVIRONMENT = "test"
    except Exception:
        pass
    try:
        from backend.memory import db
        if db._pool is not None:
            async with db._pool.acquire(timeout=5.0) as conn:
                await conn.execute("""
                    DELETE FROM user_profile_facts WHERE user_id LIKE 'alice_%' OR user_id LIKE 'bob_%' OR user_id LIKE 'carol_%' OR user_id LIKE 'david_%' OR user_id LIKE 'test_%' OR user_id LIKE '%@example.com';
                    DELETE FROM parked_thoughts WHERE user_id LIKE 'alice_%' OR user_id LIKE 'bob_%' OR user_id LIKE 'carol_%' OR user_id LIKE 'david_%' OR user_id LIKE 'test_%' OR user_id LIKE '%@example.com';
                    DELETE FROM rate_limit_buckets;
                    DELETE FROM guest_mint_log;
                    DELETE FROM agent_runs WHERE id LIKE 'test_%' OR id LIKE 'run_%';
                    DELETE FROM pending_actions WHERE run_id LIKE 'test_%' OR run_id LIKE 'run_%';
                """)
    except Exception:
        pass
    # Each test runs on its own event loop. Close the pool on that loop before it goes away, or its
    # connections linger until garbage collection and exhaust Postgres' max_connections late in the run.
    try:
        from backend.memory import db
        if db._pool is not None:
            pool, db._pool = db._pool, None
            await asyncio.wait_for(pool.close(), timeout=5.0)
    except Exception:
        pass


def pytest_sessionfinish(session, exitstatus):
    """Safely terminate asyncpg connection pool once when the entire test session finishes."""
    import asyncio
    try:
        from backend.memory.db import close_pool
        loop = asyncio.new_event_loop()
        loop.run_until_complete(close_pool())
        loop.close()
    except Exception:
        pass






# The company job-board source does real HTTP; keep it (and the rows it would ingest) out of every test.
@pytest.fixture(autouse=True)
def _no_live_company_boards(monkeypatch):
    try:
        import backend.services.radar_ats as radar_ats
    except ImportError:
        return

    async def _none(*_args, **_kwargs):
        return []

    monkeypatch.setattr(radar_ats, "fetch_ats_opportunities", _none)

    # Same for the extra India sources (Oracle Recruiting Cloud, Amazon Jobs, official programme records).
    try:
        import backend.services.radar_india_extra as radar_india_extra
    except ImportError:
        return
    monkeypatch.setattr(radar_india_extra, "fetch_extra_india_opportunities", _none)


# Reset career_github module-level state so tests don't leak rate-limit/cache state.
@pytest.fixture(autouse=True)
def _reset_github_intel_module_state():
    def _reset():
        try:
            import backend.services.career_github as cg
        except ImportError:
            return
        if hasattr(cg, "_RATE_LIMIT_RESET_AT"):
            cg._RATE_LIMIT_RESET_AT = 0.0
        cache = getattr(cg, "_ANALYSIS_CACHE", None)
        if cache is not None:
            cache.clear()

    _reset()
    yield
    _reset()
