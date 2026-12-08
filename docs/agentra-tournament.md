# AGENTRA 2K26 feature tournament

Planning document, written 8 December 2026. Submission deadline: 12 February 2027. No code was changed.

## Verdict

**Build Dress Rehearsal, behind a go/no-go test in week 1.** It is a close call: it beats Exam Pilot by 2 points out of 150 in the final round, and two of the three final judges placed Exam Pilot first (one of them on a tie-break).

**Most likely to sink it:** its odds cannot be validated in time. The pitch is "honest odds", but with hand-set priors and a 5-week pilot of 10-15 students (not yet recruited), a judge can ask how often a "40%" week really breaks and get no good answer.

**Do first (week 1):**
1. Time 200 runs of `allocate_task_slots` on the free Render instance. Nobody has measured it. If it is too slow even at 100 runs, switch to Exam Pilot.
2. Start logging task events at once, and compare predicted with actual break days from week 3.
3. Pass the user's saved scheduling preferences into the simulator. The defaults are Monday to Friday, 09:00-18:00 (`backend/services/scheduler.py`, `backend/agents/schedule_deterministic.py`), which misses evening and weekend study.
4. Check how much Nebius Token Factory credit is left. It is paid per token and the balance is unknown.

**If you switch to Exam Pilot**, change its evidence rule first. As written (at least 6 attempts and a Beta credible interval below 50%), a topic with 6 attempts only triggers at 0 correct, so the main demo moment would rarely happen on real data.

## Final ranking

Scores are the mean of three judges, out of 50 (five criteria, equal weight). Only the top five went to round 2, and round 2 used three new judges, so compare scores within a round.

| Rank | Proposal | Round 1 | Round 2 | Why it lost |
|---|---|---|---|---|
| 1 | Dress Rehearsal (wildcard) | 35.7 | 33.7 | Winner. Weak points: thin agent layer over a deterministic simulator, unmeasured speed, unvalidated odds |
| 2 | Exam Pilot (study) | 31.7 | 33.0 | Looks like NotebookLM or Anki plus a calendar; the widest build of the finalists |
| 3 | Goal Keeper (multi-agent) | 30.7 | 31.0 | "A planner that re-plans" is familiar; depends on users answering check-ins |
| 4 | Hackathon War Room (demo) | 33.0 | 30.7 | Narrow audience; progress tracking needs task IDs in commit messages |
| 5 | Hack Pilot (hackathon) | 31.7 | 29.3 | Nearly the same product as War Room with more parts; its mock judge is hard to validate |
| 6 | The Realist Remembers (contrarian) | 30.7 | - | Deepens an existing feature, so risks failing "significantly enhanced"; little to show on video. Lost the tie for 5th on median score |
| 7 | Pehla Kadam (social impact) | 30.0 | - | Highest impact scores, lowest feasibility: far too much to build |
| 8 | Compass Watchtower (proactive) | 29.3 | - | A rules engine that wakes an agent; weak demo moment |
| 9 | Copilot Missions (career) | 27.3 | - | Crowded category, mostly existing Career Copilot, widest scope |
| 10 | Compass Keeper (tools and memory) | 26.7 | - | Needs users to log task durations; overlaps three other ideas; weakest demo |

## How much to trust this

- Every agent and judge was an AI model of the same family. Treat the scores as a structured argument, not a forecast of how AGENTRA's judges will vote.
- The attackers were the other proposers. The round 1 judges had not seen earlier phases, but the proposals they read ended with each author's responses to attacks. Round 2 judges also read the round 2 attacks.
- Code citations in the champion sections come from the proposing agents. Judges and I spot-checked some, not all. Verify each before building on it.
- The AGENTRA rules and tracks are as you described them; nobody checked them online. Compass has already been entered in another hackathon, so state clearly what is new.
- "Kunal", "Nandani" and "Ratnesh" in the plans follow the team table in the README. Rebalance as you like.

## Champion 1: Dress Rehearsal

**Pitch:** Before your week happens, Compass stress-tests it a few hundred times against your real calendar and deadlines. It shows the day the plan breaks, with honest odds, and negotiates the fewest edits that respect *your* rules ("nothing after 10 pm, don't touch the essay").

**Track:** Agentic AI & Autonomous Systems.

### Round 2: conceded and changed
- **"One hook in `update_task`" was wrong (02, 04). Conceded and verified.** Raw `UPDATE tasks` runs in `jobs/consolidate.py` l.119-124 (sets overdue), `agent_persistence.py` l.262-266 (undo) and `memory/chat_pending.py` l.165-172 and l.215-221 (soft delete and restore). **Fix:** a Postgres trigger, `AFTER UPDATE OF status, scheduled_start, deleted_at ON tasks`, writes `task_events`. It catches every path, including undo, in one place. It goes in the `memory/db.py` migration block next to the existing `update_modified_column` trigger pattern (`schema.sql` l.51-54).
- **Recurrence is not modelled (02, 04). Conceded and verified.** `recurrence_rule` is not used anywhere in `services/`, `agents/` or `skills/`, and no RRULE library is in `requirements.txt`. **Fix:** no expander. Recurring commitments come in as calendar busy time, which `get_calendar_freebusy` → `get_available_windows` already feeds into scheduling (`consolidate.py` l.459-460). `is_fixed` tasks act as fixed blocks. The story now says "Thursday lab (from your calendar)."
- **"Done-click time" measures box-ticking (02, 04). Conceded.** **New signal: push-backs.** The trigger logs every change to `scheduled_start`. A block that is moved later, or turns overdue, is slip evidence, and batch-ticking on Sunday does not erase it. Done time is used only as a bound on the same day.
- **"Personal" means the builders (02, 04). Conceded.** Week 2 recruits 10-15 students from our college for a 5-week pilot. The badge stays "priors" until 15 events. The demo account is stated to be ours.
- **Monte Carlo noise (02). Conceded.** **Common random numbers:** every candidate plan runs on the same seeds, so comparisons are paired. An edit counts only if its paired lift's 90% CI is above 0.
- **"Not agentic / LLM vs greedy" (02, 04). Rebutted by redesign.** The contest is gone. **Greedy search becomes a tool the Director calls.** The LLM does what greedy cannot: it reads plain-language constraints from chat and memory (`user_profile_facts`, `schema.sql` l.252) and turns them into operator constraints. It picks between options on the Pareto front (fewer edits vs higher odds), asks one clarifying question when constraints conflict, and explains the trade-off. A no-LLM mode remains as a safety net. Saying so openly is an honest design choice, not a contradiction.

### User story
On Sunday Priya says "Rehearse my week, and I'm not working after 10 pm." The reel shows a push-back pattern from her coding tasks colliding with her Thursday lab. The badge says "Demo on time: 30-45% (priors)." The Director runs search under her 10 pm rule. It offers "2 edits → 78-88%" or "1 edit → 60-72%" and asks: "The essay is the cheapest move. You said don't touch it. Allow?" She picks, approves through the confirm gate, and can undo.

### Architecture
```mermaid
flowchart LR
  T[(tasks)] -- DB trigger --> E[(task_events)]
  E --> C[Calibrator<br/>push-back distribution<br/>shrunk to priors]
  Cal[Calendar freebusy] --> W[get_available_windows]
  S[Saboteur · Nano<br/>disruptions grounded in history]
  C --> M[Simulator<br/>200 CRN runs over<br/>allocate_task_slots]
  W --> M
  S --> M
  U[User constraints<br/>chat + profile facts] --> D[Director · Super ReAct]
  M -- odds, break day --> D
  D -- tool: greedy_search(constraints) --> G[Greedy search] --> M
  D -- tool: simulate(plan) --> M
  D -- options + question --> UI[Reel + options]
  UI -- approve --> CG[Confirm gate / audit / undo<br/>agent.py]
  CG --> T
  M --> L[(rehearsals ledger)] -- nightly scoring --> C
```
Reused code: `allocate_task_slots` (`services/scheduler.py` l.272), `find_slipped_tasks` (`services/scheduler_conflicts.py`), priors (`agents/feasibility.py`), confirm/audit/undo (`agent.py`), SSE pattern (`feasibility.py` `_sse`), and `AgentPanel.jsx` routing.

### 8-week plan
| Wk | Ratnesh (backend/AI) | Nandani (frontend) | Kunal (design/research) |
|---|---|---|---|
| 1 | `task_events` trigger + tests on all 4 write paths; **benchmark 200 × `allocate_task_slots` on Render** | Rehearse entry in AgentPanel | Reel concept; pilot recruitment form |
| 2 | Simulator with CRN, seeded tests | Static timeline | Launch the 10-15 student pilot |
| 3 | Calibrator (push-backs, shrinkage) | Story-run animation | Odds/range visual language |
| 4 | Greedy search tool; SSE endpoint | Range badges, live progress | Pilot check-in 1 |
| 5 | Director: constraint parsing, Pareto choice, clarifying question | Options view, diff, approve | Usability test (5 students) |
| 6 | Saboteur (optional); ledger + nightly scoring | Constraint chips, undo flow | Pilot check-in 2 |
| 7 | No-LLM mode, cost caps, guest seed | Accessibility, mobile | PPT, architecture art |
| 8 | Eval: CI-backed lift, runtime, pilot stats | Bug bash | Video edit |

### 3-minute demo
1. **0:00-0:20:** "Your plan looks fine on Sunday."
2. **0:20-0:55:** Spoken request with a constraint. The reel plays, and the Thursday lab (from Google Calendar) collides with the demo.
3. **0:55-1:25:** Red Thursday, 30-45% with its CI. Architecture diagram.
4. **1:25-2:15:** Director trace: calls greedy under "no work after 10 pm", shows the Pareto options, asks about the essay. Approve, undo (the event log updates live), approve.
5. **2:15-2:40:** Pilot numbers: students, events, and how many forecasts matched reality, labelled as early data.
6. **2:40-3:00:** Impact; deterministic core; small LLM cost.

### Surviving risks
- **Speed:** unverified until week 1. Fallback is 100 runs, or shifting slots instead of re-allocating.
- **Pilot data stays thin:** 5 weeks, 10-15 students. It will be presented as early evidence only.
- **Constraint parsing errors:** each parsed constraint is shown as a chip the user can remove.
- **Paid tokens:** about 6-10 Nebius calls per rehearsal; credits unknown.
- **Prior art:** PERT and Monte Carlo schedule risk exist in project management. What is new here is a personal, constraint-negotiating agent for students' weeks.

## Champion 2: Exam Pilot

**Pitch:** A study coach that works from your own lecture material. It checks what you actually know, compares that with the hours you actually have before the exam, and suggests a change to your plan only when the evidence supports it. You approve each change.

**Track:** AI for Social Impact (education). Fallback: Multi-Agent Collaboration.

### Round 2: conceded and fixed
- **The 40-task cut (03): conceded.** Verified: `_fetch_open_tasks` keeps only open or in-progress tasks, cut at `[:MAX_TASKS_CONSIDERED]`, in list order (`agents/feasibility.py:39,451`). Fix: the Realist reasons about **topics** (about 25 or fewer per course), not sessions. `run_feasibility_review` gets a new `loads=` parameter so we pass topic loads ourselves and skip `_fetch_open_tasks`. Sessions stay real tasks, but only for the calendar.
- **Circular grounding gate (03, 08): conceded.** It is replaced by a **blind cross-answer**. Nano answers the question from the cited chunk without seeing the key, and any disagreement drops the question. Kunal hand-labels 60 questions in **Wk 2**, before the Examiner exists, and we report precision and recall. Students can flag a question, and flagged questions never count toward mastery.
- **Mastery is noise (03): conceded.** Each topic gets a Beta(1,1) estimate of how well it is known. The Coach proposes a change only if the topic has at least 6 attempts *and* its credible interval falls below 50%. There is at most one proposal per day with at most 3 edits. Otherwise the card says "No change: not enough evidence yet."
- **Nightly job runs in process (08): conceded.** Verified: `/trigger-nightly` is a background task (`routers/agent.py:504-516`), and `nightly.yml:44` says "non-idempotent (LLM), so no retries". Fix: the Coach is **not in the nightly job**. It runs lazily on a student's first app open each day, with `UNIQUE(user_id, plan_date)` on `study_plan_proposals`. There is no cross-tenant loop and nothing to resume.
- **Shared page cap (03): conceded.** The resume constant `MAX_PDF_PAGES = 15` (`career_file_parser.py:28`) is left alone, and we add a separate course-material path. Handwritten or scanned notes are **out of scope**. Whether the target students' decks are digital is an assumption we test in Wk 1.
- **Pilot timing (03, 08): conceded.** The team is three students with Feb exams, so we dogfood from Wk 4. The external pilot starts in **Wk 5**, giving 3 weeks of data. Impact drops to 8.
- **Cost (08): conceded.** Up to 4 negotiation calls per user per day, about $0.01 (`config.py:375-386`). That is cheap, not free.
- **"Anki already does this": rebutted in part.** Card schedulers decide *when to review a card*. They do not check your real free hours against an exam date, or cut a low-weight topic with a stated reason. That planning part is the new work.

### Architecture
```mermaid
flowchart LR
  U[Student uploads text PDFs + pasted past questions] --> L[Librarian<br/>course parser path]
  L -->|store_chunk coursework, source=file#page| V[(memory_chunks pgvector)]
  L --> C[Cartographer · Nano<br/>topics, prereqs, weights]
  C --> T[(study_topics)]
  T --> PR{Planner ⇄ Realist<br/>feasibility.py, loads= topics, ≤2 rounds}
  PR --> S[allocate_task_slots + dependencies]
  S --> K[(coursework session tasks)]
  K --> E[Examiner · Super<br/>3 Qs from search_chunks]
  E --> G[Blind cross-answer · Nano<br/>drop on disagreement]
  G --> Q[(quiz_attempts)]
  Q --> M[Beta mastery per topic]
  M --> CO[Coach · on first open/day<br/>evidence threshold]
  CO -->|re-run with new weights| PR
  CO --> P[(study_plan_proposals<br/>UNIQUE user,date)]
  P --> A[Approve / reject card] --> K
```

### Builds on (verified)
`services/career_file_parser.py`, `memory/vector.py` (`store_chunk` l.28, `search_chunks` l.75), `memory/structured.py` (`create_task` l.155), `agents/feasibility.py`, `services/scheduler.py` (`allocate_task_slots` l.272), `agents/specialist.py` (`run_coursework_specialist` l.272), `frontend/src/components/AgentPanel.jsx`.

### Week-by-week plan
| Wk | Ratnesh (backend/AI) | Nandani (frontend) | Kunal (design/eval/docs) |
|---|---|---|---|
| 1 | New tables; course parser path; test 5 real decks and papers (go/no-go) | Study tab shell, upload | Interviews; collect material |
| 2 | Librarian and Cartographer + fallback | Topic map view | **60-question labelled set** |
| 3 | Examiner + blind cross-answer + cache | Quiz UI, source panel, flag button | Run the gate eval |
| 4 | `loads=` refactor, topic negotiation, session tasks | Plan calendar | Team dogfood starts |
| 5 | Beta mastery, lazy Coach, proposals table | Morning approve/reject card + diff | External pilot (5 students) starts |
| 6 | Approve applies edits, undo, per-user cost cap | Mobile, accessibility | Pilot check-ins, bug triage |
| 7 | Fixes from the pilot; evals (gate P/R, plan feasibility) | Polish | PPT, storyboard |
| 8 | Freeze, README | Bug bash | Record and edit the video |

### 3-minute demo script
- **0:00–0:20** "Generic AI quizzes make things up, and study plans ignore your real hours."
- **0:20–0:50** Upload a DBMS deck and last year's questions. The topic map appears with weights.
- **0:50–1:20** The Planner/Realist trace at topic level: "16 h demand, 14 h free, cut Transactions pass 2". Sessions land on the calendar.
- **1:20–1:50** A quiz: the answer is graded with "source: L4 p12". The trace shows a question dropped because the blind answer disagreed.
- **1:50–2:30** A pilot student's real morning card: "Normalization 2/7, interval 15–48%. Moved earlier, added a repeat." Approve, and the calendar updates. A second student's card shows "No change: not enough evidence." That honesty is part of the pitch.
- **2:30–3:00** Gate precision on 60 labelled questions, pilot numbers, cost per student, architecture.

### Surviving risks
- Pilot data stays thin (5 students, 3 weeks). Every number is shown with its n.
- Typed decks only. Handwritten notes fail.
- The blind cross-answer may reject good application questions. We measure that.
- Render cold start adds 30–60 s to the first open of the day.
- Paid tokens, and the credit status is unknown.
- The calendar/plan surface is the only differentiator from NotebookLM-style tools, so the video must lead with it.

## Champion 3: Goal Keeper

**Pitch:** Give Compass one goal with a date. A Planner and a Critic size a plan to your real free hours. Then a Keeper agent checks in with you briefly as the weeks go by ("finished Graphs? about how long did it take?"), learns how you actually work, and negotiates a re-plan before you fall behind. It is never applied without your approval.

**Track:** Multi-Agent Collaboration (fallback: AI for Social Impact, education).

### What round 2 changed
Calibration no longer reads `updated_at` or default durations. It reads a **new event log and the student's own check-in answers**. The Keeper is now a real tool-using agent that decides *whether to ask, wait or re-plan*. Detection when the app opens is deterministic and instant. The paid LLM re-plan runs at most once a day per goal. The demo clock is disclosed on screen.

### User story
I enter "DSA for placements by 15 Mar". The Planner gives every task an explicit duration, so there are no 60-minute defaults. The Critic fits them into my free windows. I approve, and the tasks reach my Timeline plus an ICS file. Thursday evening the Keeper asks: "Trees was due Tuesday. Done? Roughly how long?" I say "done, 3 h, not 2". After three such answers it says: "You run about 40% over on new topics. Week 4 no longer fits. Option A: push Graphs. Option B: drop Tries. The Critic prefers B because of mid-sems." I pick one, and it goes through the existing confirm gate.

### Architecture
```mermaid
flowchart LR
  U[Student] -->|goal| P[Planner<br/>Super 120B]
  P <-->|≤2 rounds| C[Critic<br/>Super + deterministic arithmetic]
  C -->|approved plan| G{Confirm gate}
  G -->|approve| E[Executor<br/>deterministic]
  E --> T[(tasks + goal_id)]
  E --> I[ICS export]
  O[App open] --> D[Drift check<br/>deterministic, no LLM]
  D -->|drift or due check-in| K[Keeper<br/>Nano, tool-calling]
  K -->|ask_checkin| U
  U -->|answer| L[(goal_events)]
  K -->|propose_replan, ≤1/day| P
  L --> CAL[Calibrator] --> C
  T --> D
```
- **Planner** (Super): goal → milestones → tasks with explicit `duration_minutes` and dependencies.
- **Critic** (Super + `_arithmetic_verdict`, `_greedy_triage` from `agents/feasibility.py`; `get_available_windows`, `services/scheduler.py:101`): demand × calibration factor versus real free windows. It approves or sends the plan back for revision.
- **Keeper** (Nano, tool-calling; new): tools `get_drift` (wraps `find_slipped_tasks`, `scheduler_conflicts.py:17`), `ask_checkin`, `record_checkin`, `propose_replan`, `wait`. It decides whom to ask about which task, whether the evidence is strong enough to re-plan, and how many open questions are too many. If the model fails, a deterministic rule does the same job.
- **Executor** (deterministic): `add_task` / `commit_schedule` (`MUTATING_TOOLS`, `agent_types.py`), `services/calendar_ics.py`, audit and undo (`agent_persistence.py`). No Google writes, because the scope is read-only (`services/oauth.py:38`).
- **Memory:** `goals` (target, plan JSON, transcript, `pending_replan`, `last_replan_at`). `goal_events` (task, kind = done/checkin/slip, `actual_minutes`, source = user/system, at). It is written from `structured.update_task`, from the raw-SQL overdue path (`jobs/consolidate.py:121`) and from undo (`agent_persistence.py:264`). This covers all three status-write paths.
- **Calibrator:** uses only goal tasks with planned durations set by the Planner and `actual_minutes` from check-ins. It shrinks toward 1.0 and shows "default" until 3 or more check-ins exist.

### 8-week plan
| Wk | Ratnesh (backend/AI) | Nandani (frontend) | Kunal (design/docs) |
|---|---|---|---|
| 1 Dec 14 | `goals`, `goal_events` migrations; hooks on the 3 write paths; tests | Goal intake screen | Flows; team starts a real goal (our AGENTRA build) |
| 2 | Planner⇄Critic with explicit durations, fallback | Negotiation stream (StepCard/ActivityFeed reuse) | Wireframes: check-in card |
| 3 | Executor: tasks, ICS, audit/undo | Plan board, edit/approve per item | Copy, error states |
| 4 | Drift check route + Keeper tools/loop, deterministic fallback | Check-in card (2 taps + optional minutes) | Usability test, 3 students |
| 5 | Calibrator + re-plan options A/B, daily debounce | Re-plan diff view | Fixes from test |
| 6 | Eval: our 3 real goals + 10 seeded (labelled), logged cost per run | Mobile, accessibility | Architecture diagram, PPT |
| 7 | Cost caps, demo-clock parameter, hardening | Polish | Record video |
| 8 → Feb 12 | Freeze, README | Bug bash | Edit, Devpost, submit |

### 3-minute demo
- **0:00-0:20** "Sunday's plan is fiction by Wednesday."
- **0:20-1:00** Enter goal. Planner vs Critic live: "18 h of tasks, 11 h free → cut Tries." Approve; the Timeline fills; ICS downloads.
- **1:00-1:40** **Real data:** our own AGENTRA goal from weeks 1-7. The Keeper's check-in history; calibration moved from "default" to "+35% on frontend tasks".
- **1:40-2:25** On-screen label "Demo clock +3 days" (`find_slipped_tasks` accepts `current_time`, `scheduler_conflicts.py:17-21`). Two tasks slip, the Keeper asks one check-in, decides to re-plan, Planner and Critic negotiate A/B, approve, undo.
- **2:25-2:45** Eval: plan-fit error on our real goals, calibrated versus not, with seeded cases labelled.
- **2:45-3:00** Architecture diagram, costs, fallback.

### Surviving risks
1. **Thin data:** calibration needs check-ins. Users may ignore them; it then stays on "default", shown honestly.
2. **Paid Token Factory, credit UNKNOWN:** about 5 Super calls per plan, one Nano per check-in, re-plan ≤1/day per goal.
3. **Innovation overlap** with 09/10 and generic goal planners. What sets it apart is the conversational check-in loop. It is still a familiar pattern.
4. **Cold start:** `keepalive.yml` pings every 10 min. GitHub may delay or pause it, so a wake-up state is still needed.

### Attacks and responses
- **"No actual hours stored; slip ratio counts defaults" (03, 04): conceded.** The fix is `actual_minutes` from check-ins plus explicit Planner durations. Default-duration tasks are excluded.
- **"`updated_at` polluted by cron" (03, 04): conceded.** It is no longer used. The new `goal_events` log hooks all three write paths I found in round 2.
- **"Keeper = old code on a new trigger" (03): partly conceded.** Detection still reuses `find_slipped_tasks`. The new part is the Keeper deciding to ask, wait or re-plan, plus the check-in loop that produces new data.
- **"Live drift is staged" (04): conceded and disclosed.** It uses a labelled demo clock through an existing `current_time` parameter. The real evidence is our 7-week goal.
- **"Seeded eval is circular" (03): conceded.** Headline numbers come from real goals. Seeded cases are labelled.
- **"App-open latency/cost" (03, 04): mostly fixed.** The check is deterministic with no LLM. The re-plan is debounced daily and cached in `pending_replan`. Cold start is softened by the existing `keepalive.yml`, but not eliminated.
- **"Seen 50 times" (04): partly conceded.** Innovation is rescored to 6.

