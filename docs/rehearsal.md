# Week Rehearsal (Dress Rehearsal)

Week Rehearsal stress-tests the next 7 days of your open and in-progress tasks against your saved scheduling preferences, Google Calendar free/busy blocks, and prerequisite task dependencies. Only tasks due on or before the 7th day (overdue included) count toward the odds and the break day; tasks with no deadline or a later one are still scheduled after them as time allows and are listed as "Not due this week", never as a miss. It reports honest odds with a 90% Wilson score confidence interval, highlights the most likely break day, searches for minimal constraint-respecting fixes, applies approved edits transactionally with one-click undo, and scores past forecasts once deadlines pass.

## Architecture (Real Modules)

```mermaid
flowchart LR
  UI["RehearsalView.jsx + Rehearsal* components"] --> API["frontend/src/api/rehearsalApi.js"]
  API --> Router["backend/routers/rehearsal.py"]
  API --> MutRouter["backend/routers/rehearsal_mutations.py"]

  MutRouter -->|POST /sample| Sample["rehearsal_sample.py"]
  Sample --> TasksDB[("tasks + task_dependencies")]

  TasksDB -->|trg_tasks_log_event| Events[("task_events (task_events.py)")]
  Events --> Calib["rehearsal_calibration.py (Beta shrinkage >= 15 tasks with an outcome; else priors)"]
  Cal["calendar.py (get_calendar_freebusy)"] --> Win["scheduler.py (get_available_windows)"]

  Router -->|POST /run & /options| Sim["rehearsal_sim.py (200 CRN runs over allocate_task_slots)"]
  Calib --> Sim
  Win --> Sim

  Router -->|POST /options rules_text| Dir["rehearsal_director.py (deterministic parser)"]
  Dir -->|unparsed fragments only| DirLLM["rehearsal_director_llm.py (SKILL_MODEL, REHEARSAL_LLM_ENABLED)"]
  Dir --> Search["rehearsal_search.py (greedy search <= 3 edits)"]
  DirLLM --> Search
  Search --> Sim

  MutRouter -->|POST /apply & /undo| Apply["rehearsal_apply.py (transactional re-validation)"]
  Apply --> TasksDB
  Apply --> Audit[("agent_audit_log (agent_persistence.py)")]

  Router -->|upsert forecast| Ledger[("rehearsals (memory/rehearsals.py)")]
  Router -->|GET /history| Score["rehearsal_scoring.py (Brier score >= 20 resolved predictions)"]
  Nightly["jobs/consolidate.py"] --> Score
  Ledger --> Score
  GuestLife["rehearsals_guest.py"] --> Ledger
```

### Module Inventory
- **Frontend UI:** `frontend/src/components/RehearsalView.jsx`, `frontend/src/components/rehearsal/` (`RehearsalSummaryCards.jsx`, `RehearsalTimeline.jsx`, `RehearsalRiskList.jsx`, `RehearsalOptionsPanel.jsx`, `RehearsalRulesBar.jsx`, `RehearsalApplyDialog.jsx`, `RehearsalAccuracySection.jsx`, `useRehearsalRulesState.js`), `frontend/src/api/rehearsalApi.js`, `frontend/src/utils/rehearsal.js`, `frontend/src/utils/rehearsalDirector.js`, `frontend/src/utils/rehearsalHistory.js`.
- **Routers:** `backend/routers/rehearsal.py` (`/run`, `/history`, `/options`), `backend/routers/rehearsal_mutations.py` (`/apply`, `/undo`, `/sample`).
- **Services:** `backend/services/rehearsal_sim.py`, `backend/services/rehearsal_calibration.py`, `backend/services/rehearsal_search.py`, `backend/services/rehearsal_director.py`, `backend/services/rehearsal_director_llm.py`, `backend/services/rehearsal_apply.py`, `backend/services/rehearsal_scoring.py`, `backend/services/rehearsal_sample.py`.
- **Storage & Scoring Jobs:** `backend/memory/task_events.py`, `backend/memory/rehearsals.py`, `backend/memory/rehearsals_guest.py`, `backend/jobs/consolidate.py`.

---

## 3-Minute Demo Script

> **Setup:** Open Compass in the browser (anonymous guest session starts automatically) and navigate to **Rehearsal** in the left sidebar (or bottom mobile bar). For a clean walkthrough, start with an account or fresh guest session that has zero open tasks.

1. **0:00 – 0:30 | Empty State & Sample Week (`Load a sample week`)**
   - On the **Week Rehearsal** page, point out the idle card explaining that Compass runs 200 deterministic simulations using a **prior-based estimate** of task overruns until 15 tasks have an outcome (finished on time or slipped, including completed after the deadline).
   - Click **Load a sample week** (or click **Rehearse my week** first to show the **No open tasks to rehearse** empty state, then click **Load a sample week**).
   - `POST /api/rehearsal/sample` creates 6 clearly labelled sample tasks with 4 dependency edges for the caller only, activates the **Demo data** banner (`Reset demo`), and automatically runs the first 200-run rehearsal.

2. **0:30 – 1:10 | Odds, Break Day, and Day-by-Day Playback**
   - Point out the two summary cards: **All deadlines met** (showing the 90% Wilson score range and the **`prior-based estimate`** badge — honest about starting from hand-set priors) and **Break day outlook** (highlighting the failing day and probability).
   - Click **Play the week** in **Sample 7-Day Timeline** to step through the 7 days and stop automatically on the break day (use **Pause** / **Resume** / **Replay** / **Show full week** to inspect blocks).
   - Scroll briefly past **Task Risk Breakdown** to show per-task miss probabilities sorted highest risk first.

3. **1:10 – 2:10 | Plain-Language Rules, Pareto Fixes, Confirm Gate, and Undo**
   - Under **Explore Fixes → Your rules**, type `nothing after 10 pm, no weekends, don't move End-to-end demo rehearsal` in **Tell it your rules** and click **Apply rules** (or **Find fixes**).
   - Show the checkable rule chips (`Nothing after 22:00`, `No weekends`, `Don't move "Sample: End-to-end demo rehearsal & deck"`). Click a chip's `×` button or toggle **Weekends allowed** / **Postponing allowed** / **Latest finish time** to show how changing a rule marks options stale (`Your rules changed — select Find fixes to refresh these options`).
   - Click **Find fixes** and inspect the candidate option cards (showing edit count, lift, before/after odds, and *"Preview only — nothing is applied yet"*).
   - Click **Apply this fix** on a card to open the **Confirm schedule changes** modal, review the exact diff lines (plus the saved-preferences warning if an evening/weekend edit is included), and click **Confirm and apply**.
   - Once applied and re-simulated with higher odds, click **Undo** in the confirmation banner to restore the exact prior task dates and preferences and re-run the simulation.

4. **2:10 – 2:40 | Forecast Ledger & Honesty (`How accurate have we been?`)**
   - Scroll to **How accurate have we been?** and click **Refresh**.
   - Show the **Recent stored forecasts (at most one per local day)** table with today's forecast marked `Pending deadlines` and the **Not enough data yet** card explaining that Brier score and calibration buckets are withheld until 20 resolved task predictions pass their deadlines without being moved or deleted.

5. **2:40 – 3:00 | Cost Controls, Privacy, and Clean Reset**
   - Explain that the simulation, calibration, and greedy fix search are 100% deterministic Python with zero LLM calls; the only optional LLM call (`REHEARSAL_LLM_ENABLED`) handles unparsed rule fragments with strict Pydantic validation, tightening-only constraints, no-key fallback, and per-identity daily caps.
   - Click **Reset demo** in the **Demo data** banner to clear the 6 sample tasks cleanly from your workspace.
