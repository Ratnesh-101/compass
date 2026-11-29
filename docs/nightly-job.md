# Nightly consolidation job

The nightly job flags overdue tasks, prunes duplicate memory chunks, archives stale conversations,
runs the proactive briefing, checks slipped schedules and syncs the opportunity radar.

## Triggering it

`POST /api/agent/trigger-nightly` (Bearer `NIGHTLY_JOB_TOKEN` or `AUTH_TOKEN`) starts the job as a
background task in the web process and returns **202** at once:

```json
{"status": "accepted", "consolidation": {"status": "running", "started_at": "...", "finished_at": null, "result": null, "error": null}}
```

If a run is already in progress in that process, the response is `{"status": "already_running", ...}`.
`GET /api/agent/trigger-nightly/status` (same auth) returns the latest state: `idle`, `running`,
`completed` or `failed`, plus the consolidation report in `result`. State is per process and is lost on restart.
A database advisory lock still prevents two consolidations from overlapping across processes.

The job yields to the event loop between stages and offloads CPU-bound scheduling to a thread, so it
should no longer stall chat requests on the same instance.

## Running it outside the web process

```
python -m backend.jobs.nightly
```

This creates its own database pool, runs the consolidation once and exits with code 1 if the run failed
(including a failed radar sync). Use it as the command of a Render cron job (same environment variables as
the web service, for example `DATABASE_URL`, `NEBIUS_API_KEY`) so the work leaves the web instance entirely.
`python -m backend.jobs.consolidate --dry-run` remains available for a report-only run.
No Render configuration or secret is changed by this repository.

## Render free-tier cold starts

The free Render web service sleeps when idle. The first request after a quiet period can take 30 to 60
seconds. The frontend shows "Waking up the server" on the dashboard, and the chat shows a "Still connecting"
hint after 12 seconds without a server event. A GitHub Actions or cron call to `/api/agent/trigger-nightly`
also wakes the service, then returns 202 straight away.

## Web search limit message

When the daily Tavily credit limit is reached, chat, Career Copilot and deadline verification all use the one
message in `backend/services/tavily_messages.py` (`TAVILY_LIMIT_MESSAGE`). Verdicts of `COULD_NOT_CHECK`
with reason `budget` carry it in `summary`.