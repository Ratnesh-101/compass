# <img src="frontend/public/logo.png" alt="Compass logo" width="28" height="28" valign="middle" /> Compass

> **Your one AI that remembers every hackathon, repo, and deadline — so you don't have to.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB.svg?logo=react&logoColor=black)](https://react.dev/)
[![Vite 8](https://img.shields.io/badge/Vite-8-646CFF.svg?logo=vite&logoColor=white)](https://vitejs.dev/)
[![CI](https://github.com/Ratnesh-101/compass/actions/workflows/ci.yml/badge.svg)](https://github.com/Ratnesh-101/compass/actions/workflows/ci.yml)
[![NVIDIA Nemotron-3](https://img.shields.io/badge/NVIDIA-Nemotron--3-76B900.svg?logo=nvidia&logoColor=white)](https://build.nvidia.com/)
[![Neon pgvector](https://img.shields.io/badge/Neon-pgvector%20HNSW-336791.svg?logo=postgresql&logoColor=white)](https://neon.tech/)
[![Tavily](https://img.shields.io/badge/Tavily-Web%20Intelligence-4A90E2.svg)](https://tavily.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-compass--farmlytics.vercel.app-success.svg?logo=vercel&logoColor=white)](https://compass-farmlytics.vercel.app)

**[Live app](https://compass-farmlytics.vercel.app)** · **[Demo video](https://youtu.be/TSO7xV_5ZHw)** · [![MIT License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) · [API health](https://compass-backend-qryu-vcfv.onrender.com/health) · [Demo script](docs/demo_script.md)

Compass is a persistent-memory AI copilot that bridges your tasks, hackathon deadlines, coursework, code context, and career pipeline into one unified, agent-driven workspace. Instead of serving as a stateless chat prompt, Compass reasons across all your work domains, queries live web sources, validates candidate eligibility, tailors verifiable resumes, and halts at strict human confirmation gates before mutating data, and prepares applications for you to review and submit yourself.

### Try it as a judge

Open the [live app](https://compass-farmlytics.vercel.app); no signup, login or API key is needed. On first load the browser silently requests an anonymous guest session from `POST /api/guest/session` (an HMAC-signed token kept in a cookie and local storage) and everything you create is isolated to that guest. The backend runs on a free Render instance that sleeps when idle, so the first request after a quiet period can take 30 to 60 seconds; the app shows a "Waking Compass up" message while it wakes. Guest access is rate-limited (30 new guest sessions per IP per hour and 1,000 per day across the site, 5 Tavily credits per guest per day; all are configurable) and guest data is kept for 30 days. Things to try: ask the chat *"What is the official submission deadline for the Nebius x NVIDIA AI Hackathon?"* (when memory has no answer, chat falls back to a Tavily web search; this needs `TAVILY_ENABLED=true` and a key, and uses part of the guest's daily Tavily credits), add a task in chat and confirm the preview card before it is saved (typing `undo` reverts a confirmed add), or open the Career tab. The demo-persona seeding endpoint (`POST /api/demo/seed-persona`) is disabled unless `ENABLE_DEMO_SEEDING` is true or `ENVIRONMENT` is `development`, so it is off on a production host that sets neither.

## Built with NVIDIA Nemotron on Nebius Token Factory

All LLM inference and embeddings in Compass go through **Nebius Token Factory** using the OpenAI-compatible API (`NEBIUS_BASE_URL`, default `https://api.tokenfactory.nebius.com/v1/`). Model IDs are configurable in `backend/config.py` and the table below lists the defaults and where each is called (verified against the code).

| Model | What it does in Compass | Called from |
| :--- | :--- | :--- |
| `nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B` (`ROUTER_MODEL`) | Intent routing with native function calling on each chat turn; answers from the specialist agents | `route_message()` in `backend/router.py`; `_synthesize_specialist_response()` in `backend/agents/specialist.py` |
| `nvidia/nemotron-3-super-120b-a12b` (`SKILL_MODEL`, `REASONING_MODEL`) | ReAct agent steps, the plan critic, and the Planner role in feasibility triage | `backend/agent.py` (reasoning loop), `backend/agent_critic.py`, `backend/agents/feasibility.py` |
| `nvidia/Nemotron-3-Ultra-550b-a55b` (`SYNTHESIS_MODEL`) | Forced final synthesis for long agent runs, daily and cross-domain summaries, and the adversarial Realist role in feasibility triage | `backend/agent_synthesis.py`, `summarize_across_domains` in `backend/skills/handlers/context.py`, `backend/agents/feasibility.py` |
| `Qwen/Qwen3-Embedding-8B` (`EMBEDDING_MODEL`) | 768-dimension embeddings for the pgvector memory store | `get_embedding()` in `backend/services/embeddings.py`, used by `backend/memory/vector.py` |

### Where Token Factory helped

- **One endpoint for everything.** Chat completions, tool/function calling, SSE streaming and embeddings all use one OpenAI-compatible base URL and one API key, so the backend uses the stock `openai` SDK with no provider-specific code.
- **Swapping tiers per call.** The model is a per-call argument, so each step picks the smallest model that fits: Nano for routing, Super for multi-step reasoning, Ultra only for synthesis. Changing a tier is an environment variable, not a code change.
- **Cost visibility.** Per-call token usage is priced in `backend/config.py` (per 1M tokens: Nano $0.06 in / $0.24 out, Super $0.30 / $0.90, Ultra $0.80 / $2.40, Qwen embedding $0.02 in) and recorded for the public `/api/telemetry` summary.

### Other Nebius services

Compass uses **only Token Factory** from Nebius in production. The backend is deployed on Render, the frontend on Vercel and the database on Neon. `deploy/serverless_endpoint.yaml` and `deploy/serverless_job.yaml` are Nebius Serverless Endpoint and Job manifests we prepared, but they are **not deployed or active**, and `deploy/postgres_cluster.md` is a plan, not a running cluster.

### Tavily integration

Tavily powers three skills, registered in `backend/skills/schemas_web.py` and implemented in `backend/skills/handlers/web.py`. Tavily tools only run when `TAVILY_ENABLED=true` and `TAVILY_API_KEY` is set.

| Skill | Behavior | Implementation |
| :--- | :--- | :--- |
| `search_web` | Live search, forced by the agent loop (`backend/agent.py`) after the model abstains with `[ABSTAIN]`; results are fenced as untrusted content | `handle_search_web` in `backend/skills/handlers/web.py`; client in `backend/services/tavily.py` |
| `ingest_url` | Extracts a page, chunks and embeds it into vector memory; **confirmation-gated** and undoable | `handle_ingest_url` in `backend/skills/handlers/web.py` |
| `verify_deadline` | Compares a stored deadline against live web sources to flag drift | `handle_verify_deadline` in `backend/skills/handlers/web.py`; logic in `backend/services/tavily_deadline.py` |

## Key Features

- **Eligibility mapping:** Matches candidate skills, education and graduation timelines against job requirements with deterministic, rule-based explanations.
- **Gap analysis:** Turns an "Ineligible" result into a list of the specific missing qualifications and suggested next steps.
- **Company intelligence briefs:** Researches target employers via Tavily with 24-hour caching and a dedicated credit sub-budget.
- **ATS parsing simulation (estimate):** Estimates keyword gaps and formatting concerns in a resume.
- **Hiring radar:** Uses historical cycle data to forecast likely internship windows, labeled as predictions.

> **Note for Judges**: Please evaluate using the live deployment at [compass-farmlytics.vercel.app](https://compass-farmlytics.vercel.app) with the live backend at [compass-backend-qryu-vcfv.onrender.com](https://compass-backend-qryu-vcfv.onrender.com). The live environment runs with full Nebius, Neon, and Tavily integrations. Local setup requires configured API keys and PostgreSQL with pgvector.

---

## Why Compass?

Modern developers and students work across fragmented environments that do not communicate with each other:

| Environment | What It Handles | What It Misses |
| :--- | :--- | :--- |
| **Standard LLM Chat** | Ephemeral question answering | Zero persistence; forgotten context on every new session |
| **Notion / Linear** | Static task lists & tickets | Incapable of reasoning across domains, estimating cognitive feasibility, or executing multi-step agent actions |
| **Google Calendar** | Hourly time slots | Unaware of code context, technical backlog, or real task complexity |
| **Job Boards / ATS** | Public listings & applications | Detached from candidate verified skills, factual projects, and academic eligibility |

**Compass connects these contexts through persistent memory, model routing, and an autonomous agent.** When you ask *"What should I focus on tonight given my hackathon submission on Friday and my pending coursework?"*, Compass queries your structured database, retrieves relevant code and coursework notes via semantic search tools, calculates calendar feasibility, and produces an actionable plan — asking for your approval before modifying any record.

---

## System Architecture

Compass pairs a FastAPI backend with a React 19 frontend, persistent Neon PostgreSQL database with `pgvector`, a 3-tier model hierarchy on Nebius Token Factory, and Tavily real-time web intelligence:

```mermaid
graph TD
    User["User (React 19 Web App / Typer Terminal CLI)"] -->|Vercel Edge HMAC Proxy| Router["FastAPI Backend (Nemotron-3 Nano 30B Router)"]
    
    Router -->|Conversational Tasks| ReAct["Autonomous ReAct Agent Loop"]
    Router -->|Domain Specialists| Specialists["Specialist Team (Coursework, Research, Calendar, Memory)"]
    Router -->|Career Copilot| Career["Career Copilot Engine (Radar, Resume Studio, Application Center)"]

    ReAct -->|Multi-Step Reasoning| Super["Nemotron-3 Super 120B"]
    ReAct -->|Deep Web Research| Tavily["Tavily Async Intelligence (Search, Extract, Authority Check)"]
    ReAct -->|Capacity Arithmetic| Feasibility["Deterministic Feasibility Engine"]
    
    ReAct -->|State Mutation| ConfirmGate{"Human Confirmation Gate"}
    ConfirmGate -->|User Rejects| Abort["Cancel Mutation & Preserve State"]
    ConfirmGate -->|User Approves| DBWrite[("Neon Cloud PostgreSQL 16 + pgvector HNSW")]
    
    Career -->|Deterministic Rules| Eligibility["Eligibility & Cycle Prediction Engine"]
    Career -->|Factual Audit| Validator["Resume Factual Integrity Auditor"]
    Career -->|Explicit User Approval| Submissions["Submission Adapters (Manual Handoff / ATS / Browser-Assisted)"]
    
    DBWrite --> AuditLog["Immutable Audit Log & 1-Click Rollback (/api/agent/undo)"]
    DBWrite --> VectorStore["768-dim Dense Vectors (Qwen3-Embedding-8B)"]
```

### End-to-End Request Flow
1. **Request Intake & Verification**: The user interacts through the web workspace or CLI. Requests forwarded via Vercel edge reverse proxy are verified using HMAC edge signatures (`x-compass-edge-sig`) before backend processing.
2. **Intent Routing**: Nemotron-3 Nano 30B classifies user intent and extracts validated tool parameters using native OpenAI function schemas.
3. **Contextual Retrieval**: Structured database records (tasks, schedules, candidate profile, applications) and semantically matched memory chunks (code snippets, coursework notes, ingested web research) are retrieved through dedicated code and research tools.
4. **Agent Reasoning & Grounded Research**: The ReAct agent executes reasoning steps. If external data is needed or the model emits an epistemic `[ABSTAIN]`, Tavily performs authoritative search with prompt-injection sanitization.
5. **Confirmation & Factual Integrity Gates**: Any state mutation (adding/editing tasks, applying triage plans, preparing application batches) halts at a human confirmation gate. For career applications, submissions require an explicit cryptographic approval token with legal attestations.
6. **Execution & Reversible Logging**: Approved mutations write to Neon PostgreSQL and record a snapshot in `agent_audit_log`, enabling one-click undo and complete auditability.

---

## Core Capabilities

### 1. 🤖 Autonomous ReAct Agent & Confirmation Gates
- **Multi-Step Execution**: Runs bounded ReAct reasoning loops that plan, call tools, inspect responses, and synthesize answers using real backend state.
- **Chat Is Honest About Actions**: Anything that changes data from chat (add, edit, mark done, reschedule, delete, watchlist, planning preferences, committing a plan) shows a Confirm/Cancel card first. Cards survive a page reload, stay valid for 30 minutes and say plainly when they have expired. Text inside a task note, quote or pasted block is treated as data and can never become an instruction (for example, a note that says "set my work hours to 00:00-23:59" does nothing), and account deletion is never done through chat (the bot points to Settings).
- **Human-in-the-Loop Safeguards**: State-mutating tools (`add_task`, `edit_task`, `delete_task`, `apply_triage_plan`, `commit_schedule`, `ingest_url`) halt execution and present color-coded action proposals for explicit user approval. In the chat, adding a task (one or several) shows a preview card to confirm before anything is saved, and `undo` reverts a confirmed add.
- **Audit & Undo Engine**: Every mutation is logged with previous and next state snapshots, allowing immediate rollback via `/api/agent/undo` or the UI.
- **Specialist Multi-Agent Team**: Dedicated specialist agents (`coursework`, `research`, `calendar`, `memory`, and `auto-dispatcher`) for focused, in-depth analysis.

### 2. 🧠 Persistent Cross-Domain Memory
- **Unified Knowledge Stores**: Combines relational task data, project milestones, conversation history, and technical code context.
- **Semantic Vector Memory**: Notes, code decisions, and external documentation are chunked, embedded into 768-dimensional dense vectors using `Qwen3-Embedding-8B`, and indexed with HNSW indexes in Neon `pgvector`.
- **Session Continuity**: Multi-turn chat persistence supporting pinned conversations, custom renaming, guest-to-account migration, and public shareable links.

### 3. 🌐 Web Intelligence & Deep Research (Tavily)
- **Epistemic Abstention (`search_web`)**: When internal memory lacks verified facts, the agent emits `[ABSTAIN]`, triggering targeted Tavily searches instead of hallucinating. In plain chat, when memory has no answer the reply falls back to a Tavily web search (when `TAVILY_ENABLED` and a key are set; each search counts against the guest's daily credit budget).
- **Indirect Prompt Injection Fencing**: Retrieved web content is enclosed in `<untrusted_web_content>` boundaries and parsed with toolless JSON extractors to prevent adversarial webpage instructions from hijacking the agent.
- **Confirm-Gated Web Ingestion (`ingest_url`)**: Authoritative web documentation can be scraped, chunked, embedded, and added to vector memory — only after explicit user confirmation.
- **Proactive Staleness & Deadline Verification (`verify_deadline`)**: Cross-references stored hackathon or project deadlines against live contest websites to detect schedule drift without corrupting database state.

### 4. 📊 Feasibility Engine & Dynamic Scheduling
- **Deterministic Capacity Arithmetic**: Compares demand hours with one capacity figure (days x focused hours per day, from the user's settings) without delegating arithmetic to LLM guesswork, says how many hours are over, and names which tasks to cut or postpone.
- **Deterministic "Plan my week"**: The plan is built directly from the scheduler, with no model-written prose. Blocks stay inside the saved work hours and days, end before each task's due time, use each task's stored duration and are spread over the week, in the user's time zone. Every open task is either placed or listed under "Could not place" with the reason, and the Confirm card commits exactly the blocks that are shown.
- **Automated Triage Generation**: When work is mathematically infeasible, produces a triage proposal categorizing tasks into *Keep*, *Defer*, or *Drop*.
- **Google Calendar (optional)**: With Google OAuth configured, reads free/busy to place work slots and creates calendar events for scheduled tasks; ICS export is available without it.

### 5. 🎯 Career Copilot (5th Navigation Tab)
A comprehensive system for internship discovery, verified eligibility analysis, truthful resume tailoring, and guided application handoff:

#### A. Internship Radar (`/career` → Radar)
- **Multi-Source Sourced Opportunities**: Collects openings across AI/ML, Software Engineering, Backend, Systems, and Data Science from several sources, with duplicate listings merged. A listing counts as verified only when its page was actually fetched, and many listings have no published deadline.
- **Deterministic Eligibility Classification**: Rigorously evaluates candidate university degree, academic year (e.g., 2nd or 3rd-year B.Tech), expected graduation year, country, and work authorization against published job requirements. Produces explainable outcomes: `ELIGIBLE`, `POTENTIAL_MATCH`, `INELIGIBLE`, or `INSUFFICIENT_INFORMATION`. "Confirmed eligible" needs at least one real requirement check; otherwise the result is a potential match. Treat all outcomes as estimates.
- **Hiring Cycle Forecasting**: Distinguishes **Open Confirmed**, **Upcoming Confirmed**, and **Predicted** recruitment cycles based on empirical historical data, preventing statistical forecasts from masquerading as open applications.

#### B. Resume Studio (`/career` → Resume Studio)
- **Master Resume Repository**: Central single-source-of-truth candidate profile capturing verified education, skills, technical projects, work experience, certifications, and achievements.
- **Truthful Role Tailoring**: Emphasizes and reorders existing verified skills and relevant projects to match job descriptions. **Strict rule:** Never manufactures qualifications, invents projects, or inflates credentials. Genuine skill gaps are surfaced explicitly.
- **Factual Integrity Report Card**: Tailored drafts are compared against the master profile. Any claim, skill, or project not found in verified candidate data is flagged as an `unsupported_claim`, failing validation and blocking the resume from being marked application-ready.
- **Printable ATS Export**: Generates clean, accessible, and ATS-compliant HTML/PDF-ready export documents.

#### C. Application Center (`/career` → Application Center)
- **Pipeline Tracking**: End-to-end lifecycle management from `SAVED` to `READY_FOR_REVIEW`, `READY_FOR_APPROVAL`, `SUBMITTED`, `INTERVIEW`, and `OFFER_RECEIVED`.
- **Structured Answer Prefill**: Frequently requested application responses (degree, university, graduation year, work authorization declarations) are populated strictly from verified candidate profile data with provenance.
- **Frozen Batch Review & Explicit User Approval Gate**:
  - Applications are snapshotted into immutable batches for unified candidate review.
  - Submissions are hard-blocked at the backend unless the candidate explicitly verifies: (1) factual accuracy attestation, (2) work-authorization confirmation, and (3) legal declarations acceptance.
  - Generates verifiable approval tokens.
- **Modular Submission Adapters**:
  - `ManualHandoffAdapter`: Produces a complete one-click application kit (pre-filled answers, tailored resume, direct official portal URL, step-by-step checklist) for standard job boards and custom portals.
  - `AtsEndpointAdapter`: Declarative capabilities for Greenhouse and Lever job board APIs (with automated fallback to manual handoff when applicant enterprise API keys are absent).
  - `BrowserAssistedAdapter`: Pre-fills verified application fields while keeping final submission execution in user hands.

---

## Week Rehearsal

**Week Rehearsal** (`/rehearsal` in the sidebar and mobile nav) stress-tests your upcoming 7 days before the week happens, identifies the most likely day your deadlines break, and negotiates minimal schedule fixes within your rules. Full module diagram and 3-minute walkthrough: **[docs/rehearsal.md](docs/rehearsal.md)**.

- **What it does:** Runs Monte Carlo scheduling simulations over your open/in-progress tasks, prerequisite dependencies, saved working hours, and calendar free/busy blocks. Shows a 90% confidence interval for meeting all deadlines, a day-by-day break-day timeline (`Play the week`), per-task miss probabilities, constraint-respecting fix options (`Explore Fixes`), transactional confirm-gated edits with one-click `Undo`, and a `How accurate have we been?` ledger that scores stored forecasts once deadlines pass. If you have no open tasks yet, the empty state offers **Load a sample week** (`POST /api/rehearsal/sample`), which seeds 6 clearly labelled demo tasks with dependencies that can be cleared via the standard `Reset demo` banner.
- **How the odds are made:** Runs 200 deterministic simulations (`DEFAULT_REHEARSAL_RUNS`, max 500) over `allocate_task_slots`. Each run perturbs task durations using per-domain Triangular `(low, mode, high)` multipliers via Common Random Numbers (SHA-256 of `(seed, run_index, task_key)`), splits long tasks into dependency-chained chunks (up to 120 minutes), and computes a 90% Wilson score interval (`wilson_90`) and `most_likely_break_day`. Fix search (`backend/services/rehearsal_search.py`) uses the same CRN seeds to test up to 3 edits (`postpone_task`, `add_evening_block`, `add_weekend_day`) and keeps edits with a positive paired-lift 90% CI lower bound (or reduced unmet-task count). Plain-language rules are parsed deterministically first (`backend/services/rehearsal_director.py`); a sentence stating study hours ("I study 8pm to 11pm and weekends", `backend/services/rehearsal_hours.py`) is returned as `hours_proposal` and only saved to scheduling preferences after the student confirms it (no windows past midnight: such ranges are offered as ending at 23:59, with a note), with an optional bounded `SKILL_MODEL` fallback only for unparsed fragments (`REHEARSAL_LLM_ENABLED`).
- **Hand-set priors:** Until at least `15` of a caller's tasks have an outcome in `task_events` (finished on time, or slipped: rescheduled later, marked overdue, or completed after its deadline; repeated events on one task count once) (via the Postgres trigger `trg_tasks_log_event`), duration-overrun distributions use **hand-set priors** (`DEFAULT_DOMAIN_OVERRUN_PRIORS` in `backend/services/rehearsal_sim.py` and `PRIOR_SLIP_RATES` in `backend/services/rehearsal_calibration.py`) and are explicitly labelled on screen as **typical overruns, not your history yet**. At 15+ such tasks, Beta-Binomial shrinkage (`BETA_PRIOR_STRENGTH = 8.0`) adapts the priors to your history. Accuracy scoring withholds Brier scores and calibration buckets until `20` resolved task predictions (`MIN_CALIBRATION_PREDICTIONS = 20`) have passed their deadlines without being moved or deleted.
- **Privacy:** All `/api/rehearsal/*` routes require caller authentication (user session or isolated HMAC guest token) and strictly scope tasks, events, preferences, forecasts, edits, and undos to the caller (`scope_owner`, `owns_task`). Foreign `protected_task_ids` are ignored, extra `user_id` fields are rejected (`422`), and cross-identity mutations return `404`/`403`. Guest forecasts support migration (`guest_migration_log`), deletion (`DELETE /api/guest/data`), and retention pruning (`GUEST_RETENTION_DAYS`). When `REHEARSAL_LLM_ENABLED=true`, only unparsed rule fragments and truncated task titles (treated as untrusted data) are sent to `SKILL_MODEL`.
- **Limits:** Evaluates up to `40` open/in-progress movable tasks (`MAX_REHEARSAL_TASKS`) over a `7`-day horizon, up to `500` runs; tasks without stored durations use effort heuristics; `recurrence_rule` is not expanded internally (recurring events enter as calendar free/busy blocks); greedy search is capped at `3` edits, `4,000` simulation runs, and `8.0` seconds; and the optional LLM rule fallback is disabled when `REHEARSAL_LLM_ENABLED=false`, when `NEBIUS_API_KEY` is missing/placeholder, when `COMPASS_KILL_SWITCH_ACTIVE=true`, or when daily per-identity caps (`MAX_DAILY_GUEST_MODEL_CALLS` / `MAX_DAILY_USER_MODEL_CALLS`) are reached.

---

## AI Model Routing

Requests are routed across a 3-tier model hierarchy plus an embedding model, all on **Nebius Token Factory**. The model table, with the exact file and function that calls each model, is in [Built with NVIDIA Nemotron on Nebius Token Factory](#built-with-nvidia-nemotron-on-nebius-token-factory) above.

In short: Nemotron-3 Nano handles routing and specialist answers, Super handles multi-step agent reasoning, and Ultra is used only for synthesis. Many requests are answered directly from PostgreSQL after routing, without a large-model call. Per-call token usage and cost are recorded (see `backend/services/usage.py`) and summarized at `GET /api/telemetry`.

---

## Technology Stack

| Layer | Technologies | Role in System |
| :--- | :--- | :--- |
| **Frontend UI** | React 19 (`^19.3.1`), Vite 8 (`^8.3.4`), Lucide Icons, Vanilla CSS | Responsive client with dark/light themes, real-time SSE streaming, and mobile navigation |
| **Edge Reverse Proxy** | Vercel Edge Middleware (`@vercel/edge`) | Same-origin API rewrites and HMAC request signature enforcement |
| **Backend API** | FastAPI (`0.162.0`), Python 3.12, Uvicorn, Pydantic 2 | Asynchronous REST API, ReAct agent loop, and SSE streaming endpoints |
| **Database** | PostgreSQL 16, `pgvector`, HNSW Indexing on **Neon Cloud** | Relational state storage, vector semantic search, and audit trail tables |
| **Model Hosting** | **Nebius Token Factory** | OpenAI-compatible inference and embeddings for the Nemotron-3 and Qwen3 models (see above) |
| **Web Research** | **Tavily Async API** (`tavily-python`) | Authoritative domain searching, full-page extraction, and deadline staleness detection |
| **Terminal Client** | Python Typer (`cli/assistant_cli.py`), Rich | Interactive terminal REPL, task logging, and CLI agent control |
| **Security & Auth** | Python `cryptography`, HMAC-SHA256, JWT | OAuth token encryption, session hashing, guest session minting, and SSRF filtering |

---

## Project Structure

```
compass/
├── backend/
│   ├── main.py                  # FastAPI application entrypoint & lifespan management
│   ├── config.py                # Environment settings & production secret validation
│   ├── router.py                # Nemotron-3 Nano intent router & OpenAI function dispatcher
│   ├── agent.py                 # Multi-step ReAct agent loop & confirmation gating
│   ├── models_career.py         # Career Copilot schemas (resumes, applications, batches)
│   ├── models_radar.py          # Internship Radar schemas (opportunities, eligibility, cycles)
│   ├── agents/
│   │   ├── specialist.py        # Specialist multi-agent system (Coursework, Research, Calendar, Memory)
│   │   └── feasibility.py       # Deterministic capacity & triage calculation engine
│   ├── memory/
│   │   ├── db.py                # Database pool lifecycle & schema migrations
│   │   ├── career.py            # Career Copilot persistence with non-blocking in-memory fallbacks
│   │   ├── radar.py             # Opportunity index, watchlist, and candidate profile storage
│   │   ├── structured.py        # Relational task, project, and session SQL operations
│   │   └── vector.py            # pgvector HNSW similarity search
│   ├── routers/
│   │   ├── career.py            # Resume Studio & Application Center API endpoints
│   │   ├── radar.py             # Internship Radar search, filters, & watchlist endpoints
│   │   ├── tasks.py             # Structured task CRUD & domain filtering
│   │   ├── chat.py              # Conversational chat & SSE streaming
│   │   └── calendar.py          # Google Calendar sync & ICS export
│   ├── services/
│   │   ├── career_resume.py     # Truthful resume tailoring & strict factual integrity auditor
│   │   ├── career_submission.py # Submission adapter router, explicit approval gate, & manual handoff kit
│   │   ├── radar_eligibility.py # Deterministic eligibility evaluation engine
│   │   ├── radar_prediction.py  # Historical hiring cycle forecasting
│   │   ├── radar_verifier.py   # HTTP & Tavily live verification with prompt-injection fencing
│   │   └── tavily_pipeline.py   # Deep research pipeline, query decomposition, & evidence ledger
│   └── skills/                  # Registered tool schemas and execution handlers (incl. Tavily web skills)
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── CareerCopilot.jsx     # Master coordinator for Radar, Resumes, Applications, & Profile
│   │   │   ├── InternshipRadar.jsx   # Opportunity search, multi-facet filters, & prediction badges
│   │   │   ├── career/
│   │   │   │   ├── ResumeStudio.jsx      # Master editor, factual audit report cards, & ATS HTML export
│   │   │   │   └── ApplicationCenter.jsx # Pipeline tracker, batch approval modal, & handoff kits
│   │   │   ├── Dashboard.jsx         # System overview & telemetry stats
│   │   │   ├── Timeline.jsx          # Multi-domain chronologically sorted task feed
│   │   │   ├── CalendarView.jsx      # Schedule & calendar availability interface
│   │   │   └── CompassPanel.jsx      # AI Assistant chat & agent planner traces
│   │   ├── api/
│   │   │   ├── careerApi.js          # Client SDK for Career Copilot endpoints
│   │   │   ├── radarApi.js           # Client SDK for Internship Radar endpoints
│   │   │   └── client.js             # General API client for tasks, memory, and chat
│   │   └── App.jsx                   # Root layout, navigation, and mobile drawer handling
│   ├── package.json
│   └── vite.config.js
├── cli/
│   └── assistant_cli.py         # Typer + Rich terminal client
├── tests/                       # 3,976 automated tests across 293 test files
│   ├── test_career_copilot.py   # Resume validation, batch gates, & career endpoints
│   ├── test_internship_radar.py # Eligibility rules, cycle forecasting, & radar endpoints
│   ├── test_security_hardening.py# SSRF defenses, HMAC signatures, & IDOR boundaries
│   └── test_demo_flow.py        # End-to-end task, timeline, and persona workflows
├── docs/                        # In-depth architectural & deployment documentation
├── verification/                # Verified browser UI execution screenshots
├── run_local.bat                # Windows one-click local dev launcher
├── run_local.sh                 # Linux / macOS local dev launcher
└── docker-compose.yml           # Full stack local containerization
```

---

## Quick Start

### Prerequisites
- **Python 3.12** (CI and the Docker image use 3.12; the code targets 3.11 or newer)
- **Node.js 20+** and `npm` (the Dockerfile and CI use Node 20)
- **PostgreSQL 16** with `pgvector` extension (or a free cloud database from [Neon](https://neon.tech))
- **Nebius Token Factory API Key** ([nebius.com](https://nebius.com/))
- **Tavily API Key** ([tavily.com](https://tavily.com/)) *(Optional — web search tools stay off unless `TAVILY_ENABLED=true` and a key are set)*

### 1. Clone & Configure Environment
```bash
git clone https://github.com/Ratnesh-101/compass.git
cd compass

# Copy environment template
cp .env.example .env
```
Edit `.env` to set `NEBIUS_API_KEY`, `AUTH_TOKEN`, and `DATABASE_URL`, and add `ENVIRONMENT=development` for local work (the default is `production`, which is stricter about secrets and identity headers). Every variable is described in the [Environment Variables Reference](#environment-variables-reference).

### 2. Install Backend & CLI
```bash
# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install backend dependencies
pip install -r backend/requirements.txt

# Install terminal CLI in editable mode
pip install -e ./cli
```

### 3. Install Frontend Dependencies
```bash
cd frontend
npm install
cd ..
```

### 4. Run Locally

**Option A — Automated Launch Scripts:**
```bash
# Windows
run_local.bat

# Linux / macOS
chmod +x run_local.sh && ./run_local.sh

# Docker Compose (local pgvector PostgreSQL + backend on :8000 + frontend on :5173)
docker compose up
```

**Option B — Manual Launch (Separate Terminals):**
```bash
# Terminal 1: Backend API (port 8000); on Windows PowerShell use $env:ENVIRONMENT="development"
ENVIRONMENT=development python -m uvicorn backend.main:app --port 8000 --reload

# Terminal 2: Frontend Client (port 5173)
cd frontend
npm run dev
```

Visit **[http://localhost:5173](http://localhost:5173)** in your browser. Visitors receive an isolated anonymous guest session automatically; no login is required. `run_local.sh` and `run_local.bat` install dependencies, create `.env` from `.env.example` if missing, and start both servers with `ENVIRONMENT=development`; the Docker Compose backend uses `AUTH_TOKEN=dev-token` unless overridden and runs with the default `ENVIRONMENT=production`.

### 5. Using the Terminal CLI
```bash
# Check dashboard overview & pending tasks
compass status

# Ask a grounded question
compass ask "What hackathon milestones are due within the next 48 hours?"

# Add a task with domain tag and due date
compass add "Finalize transformer benchmark" --domain code --due 2026-10-30 --priority high

# Log code context into vector memory
compass log "Integrated 768-dim Qwen dense embeddings into Neon pgvector" --domain code

# Run the autonomous planning agent
compass agent "Propose a triage schedule for coursework and hackathons"
```

---

## Environment Variables Reference

| Variable | Required? | Scope | Purpose | Example / Guidance |
| :--- | :---: | :---: | :--- | :--- |
| `ENVIRONMENT` | No | Backend | Runtime mode: `development`, `test`, or `production` (default). Set to `development` locally | `development` |
| `NEBIUS_API_KEY` | **Yes** | Backend | Authenticates inference requests to Nebius Token Factory | `your_nebius_api_key_here` |
| `AUTH_TOKEN` | **Yes** | Backend | Master administrative bearer token | `generate_secure_random_token_here` |
| `DATABASE_URL` | **Yes** | Backend | Neon PostgreSQL connection URI with SSL mode | `postgresql://user:pass@host/db?sslmode=require` |
| `DATABASE_URL_UNPOOLED` | No | Backend | Direct (non-pooled) connection string, used where a pooler is unsuitable | same format as `DATABASE_URL` |
| `TEST_DATABASE_URL` | Tests | Backend | Local Postgres used by pytest; must differ from `DATABASE_URL` and be on an allow-listed host (default allow-list: `localhost`) | `postgresql://user:pass@localhost:5432/compass_test` |
| `NEBIUS_BASE_URL` | No | Backend | Nebius Token Factory base API endpoint | `https://api.tokenfactory.nebius.com/v1/` |
| `ROUTER_MODEL` | No | Backend | Model identifier for intent routing | `nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B` |
| `SKILL_MODEL` | No | Backend | Model identifier for ReAct & specialist reasoning | `nvidia/nemotron-3-super-120b-a12b` |
| `REASONING_MODEL` | No | Backend | Model for the ReAct reasoning loop (defaults to the Super model) | `nvidia/nemotron-3-super-120b-a12b` |
| `SYNTHESIS_MODEL` | No | Backend | Model identifier for multi-domain synthesis | `nvidia/Nemotron-3-Ultra-550b-a55b` |
| `EMBEDDING_MODEL` | No | Backend | Model identifier for dense vector embeddings | `Qwen/Qwen3-Embedding-8B` |
| `EMBEDDING_DIMENSION` | No | Backend | Dimensionality of embeddings in pgvector table | `768` |
| `TAVILY_API_KEY` | Optional | Backend | API key for Tavily live web intelligence | `tvly-your_key_here` |
| `TAVILY_ENABLED` | Optional | Backend | Master flag for Tavily tools; **defaults to `false`** in `backend/config.py`, so set `true` together with a key | `true` or `false` |
| `TAVILY_ABSTAIN_FIRST` | No | Backend | Search memory first and escalate to the web only after an abstention (default `true`) | `true` |
| `GUEST_MINT_HOURLY_IP_LIMIT` / `GLOBAL_DAILY_MINT_CAP` | No | Backend | New anonymous guest sessions allowed per IP per hour (default `30`) and across the whole site per day (default `1000`); 429 once exceeded | `30` / `1000` |
| `GLOBAL_DAILY_TAVILY_CREDIT_CAP` | No | Backend | Total Tavily credits per UTC day for everyone (default `28`, sized for Tavily's free tier of 1,000 credits per month; guests together may use `TAVILY_GUEST_GLOBAL_SHARE`, default 40%). The day resets at 05:30 IST | `28` |
| `TAVILY_DAILY_GUEST_CREDITS` / `TAVILY_DAILY_USER_CREDITS` | No | Backend | Per-identity daily Tavily credit limits (defaults `5` / `10`). The background Radar verifier has its own `RADAR_TAVILY_DAILY_CAP` (default `3`); its other checks use direct HTTP | `5` / `10` |
| `ENABLE_DEMO_SEEDING` | No | Backend | Allows the demo-persona seeding endpoint outside `development` (default `false`; keep it off in production) | `false` |
| `REHEARSAL_LLM_ENABLED` | No | Backend | Enables optional bounded `SKILL_MODEL` fallback for unparsed plain-language rules in Week Rehearsal (default `true`; deterministic parser still runs when `false`) | `true` |
| `LOG_LEVEL` / `PORT` | No | Backend | Log verbosity (default `INFO`) and listen port (default `8000`) | `INFO` / `8000` |
| `EDGE_HMAC_SECRET` | Production | Both | Shared HMAC secret between Vercel edge proxy and Render | Generate via `openssl rand -hex 32` |
| `TOKEN_ENCRYPTION_KEY` | Production | Backend | 32-byte key for AES encryption of stored OAuth secrets | Generate via `openssl rand -hex 32` |
| `GUEST_SIGNING_SECRET` | Production | Backend | Cryptographic secret for signing guest session JWTs | Generate via `openssl rand -hex 32` |
| `GOOGLE_CLIENT_ID` | Optional | Backend | Google OAuth Client ID for Calendar integration | `your_client_id.apps.googleusercontent.com` |
| `GOOGLE_CLIENT_SECRET`| Optional | Backend | Google OAuth Client Secret for Calendar integration | `your_client_secret_here` |
| `GOOGLE_REDIRECT_URI` | Optional | Backend | OAuth callback URL (defaults to the production Vercel URL; override locally) | `http://localhost:5173/api/calendar/callback` |

> 🔒 **Security Notice:** All API keys and secrets belong exclusively in backend environment configuration. Secrets are never exposed to the Vite browser bundle.

---

## Conversational Career Workflows

Compass's ReAct agent natively orchestrates Career Copilot operations from natural language within the `/compass` assistant chat:

```
User: "Find open AI/ML internships in India that accept 2nd or 3rd-year B.Tech students."
Compass: Calls `query_internship_radar` with category='ai_ml', country='India', academic_year=2.
         Returns confirmed openings, verified deadlines, and explains eligibility matches.

User: "Tailor my resume for the Anthropic ML Research Intern role."
Compass: Calls `tailor_resume` with opportunity_id=101.
         Reorders verified candidate skills and projects to match job requirements.
         Flags any unverified requirements as skill gaps without fabricating claims.
         Produces a structured validation report and ATS-ready export link.

User: "Prepare applications for my top three saved internships."
Compass: Calls `prepare_application` for each listing.
         Prefills university, degree, and work-authorization declarations from verified profile data.
         Attaches tailored resume versions and transitions applications to READY_FOR_REVIEW.

User: "Submit the approved application batch."
Compass: Calls `submit_approved_application_batch`.
         Verifies explicit user approval token and attestations.
         Executes verified manual handoff packages or API submissions and reports confirmation results.
```

---

## Operations Notes

- **Nightly job**: consolidation (overdue flags, memory dedupe, summaries, slipped-task re-plan, Radar re-verification) runs outside the request path. `POST /api/agent/trigger-nightly` starts it as a background task and returns `202`; `GET /api/agent/trigger-nightly/status` shows progress; `python -m backend.jobs.nightly` runs it as a standalone process for a cron job. The scheduled run is 02:00 IST. Details: `docs/nightly-job.md`.
- **Web search refusals are explained**: when a Tavily search is refused, the reply says why (daily limit reached and it resets at 05:30 IST; busy for guest sessions; temporarily unavailable) and the server logs `tavily denied reason=...` (no secrets) so an operator can tell a spent allowance from an outage.
- **Cold starts**: a sleeping free Render instance can take 30 to 60 seconds on the first request; the chat shows a "server may be waking up" hint.
- **CI**: backend lint (Ruff), file-size and route-table checks, the pytest suite on Postgres, the frontend build, and ESLint errors (the frontend job fails on any error).

## Testing & Quality Assurance

Compass has **3,976 automated tests** in 293 test files (`pytest --collect-only -q`) covering unit logic, integration paths, security hardening, and user workflows. Tests run only against a local PostgreSQL: set `TEST_DATABASE_URL` to a localhost database that differs from `DATABASE_URL`, otherwise pytest refuses to start.

```bash
export TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/compass_test
export ENVIRONMENT=test
```



```bash
# Run the complete test suite
pytest -v

# Run Career Copilot & Internship Radar tests
pytest tests/test_career_copilot.py tests/test_internship_radar.py -v

# Run Security Hardening tests (SSRF, HMAC signatures, IDOR isolation)
pytest tests/test_security_hardening.py -v

# Run Tavily Deep Research & Epistemic Abstention tests
pytest tests/test_tavily.py tests/test_tavily_deep.py tests/test_tavily_abstain.py -v

# Run End-to-End Demo Workflows & Model Check tests
pytest tests/test_demo_flow.py tests/test_model_check.py -v
```

### Frontend Compilation Check
```bash
cd frontend
npm run build
```
Frontend unit tests use Node's built-in runner: `cd frontend && node --test tests/*.test.mjs`.

---

## 🧭 Compass CLI

Compass includes a full-featured terminal CLI (`compass`) for interacting with tasks, memory, chat, triage, and administrative maintenance directly from your terminal.

### Installation & Packaging
```bash
pip install -e cli/
compass --version
# Compass CLI 0.1.0
```

### Authentication & Guest Isolation
- **`compass login`**: Obtains an isolated cryptographic guest session via `POST /api/guest/session` or saves an existing session token (`--token <token>`). Tokens are stored in `~/.compass/credentials.json` with owner-only filesystem permissions (Windows ACL / POSIX 0600) and masked when displayed.
- **Default Base URL**: `http://localhost:8000`. Configure a custom endpoint via `compass login --url <url>` or `compass config --url <url>`. When connected to a remote production host, a visible `Connected to <host>` banner is displayed.
- **Admin Commands**: Commands under `compass admin ...` require the master `AUTH_TOKEN`, passed explicitly via `--token` or the `AUTH_TOKEN` environment variable. Master tokens are never stored to disk by default.

### Key Commands
```bash
# Obtain guest session
compass login

# Task Management (isolated per caller identity)
compass tasks                              # List current tasks
compass add "Fix CLI formatting" --domain code # Add a task with domain & priority

# Memory & Status
compass status                             # Full terminal dashboard across domains
compass log "Memory summary" --domain code # Log vector memory chunk (768-dim)
compass projects                           # List tracked projects

# Conversational & Agent Workflows
compass ask "What deadlines do I have?"    # One-shot question with live token streaming
compass chat                               # Interactive REPL with clean Ctrl+C handling (code 130)
compass triage --days 5 --hours 4          # Interactive feasibility triage session
compass agent "Plan sprint tasks"          # ReAct agent loop with confirmation gates

# Admin Maintenance (requires master AUTH_TOKEN)
compass admin usage --token <AUTH_TOKEN>   # Token consumption & cost breakdown
compass admin-undo --run-id <run_id>       # Revert last state mutation
```

---

## Production Deployment

Compass is deployed using continuous integration and deployment pipelines targeting provider-native cloud environments:

- **Frontend (Vercel)**: Deployed as a single-page application at [compass-farmlytics.vercel.app](https://compass-farmlytics.vercel.app). Employs edge middleware to sign forwarded client IP headers with `EDGE_HMAC_SECRET` and proxies `/api/*` traffic to the backend.
- **Backend API (Render)**: Deployed as a Dockerized web service on Render with health checks at `/health`. Enforces strict production fail-closed security for database connections and API secret validation.
- **Database (Neon Cloud)**: Serverless PostgreSQL 16 with `pgvector` extension and automated schema migrations managed in `backend/memory/db.py`.

For comprehensive deployment topologies, zero-downtime database migration procedures, and rollback runbooks, see **[docs/deployment.md](docs/deployment.md)**.

---

## Security Model & User Controls

1. **Human Confirmation Gates**: State-mutating actions halt and request explicit user confirmation before touching the database.
2. **Strict Factual Resume Integrity**: Resume Studio enforces factual consistency against the candidate's master profile. It will never invent jobs, fabricate skills, or forge numerical achievements.
3. **Explicit Batch Submission Gating**: No external application can be submitted without an immutable batch snapshot, verified candidate attestations, and a cryptographically generated approval token.
4. **SSRF & Network Fencing**: Internal IP ranges (e.g. `127.0.0.1`, `169.254.169.254`, `10.0.0.0/8`, IPv6 local loopbacks) and unsafe URL protocols are blocked from web scraping tools.
5. **Multi-Tenant User Isolation**: Every database query and cache lookup enforces strict `user_id` scoping to prevent Insecure Direct Object References (IDOR).
6. **Graceful Degradation**: If external APIs or database pools experience transient downtime, non-blocking in-memory layers maintain core application availability without hanging.
7. **Environment Mode & Impersonation Prevention**: `ENVIRONMENT` must be explicitly set to `development` for local testing. In `production` or when unset, unauthenticated header impersonation (`x-user-id`) is rejected with HTTP 403, and unverified stale cookies (`compass_user_id`) return HTTP 401 with `Set-Cookie` expiration headers.
8. **Demo Persona Seeding Gate**: The Judge Persona seeding endpoint (`POST /api/demo/seed-persona`) is strictly guarded. It is rejected with HTTP 403 unless `ENABLE_DEMO_SEEDING=true` or `ENVIRONMENT=development`, so neither may be set on a production host.

---

## Known Limitations

- **Free-tier cold start**: The backend runs on a free Render instance that sleeps when idle. The first request after a quiet period can take 30 to 60 seconds, and the app shows a "Waking Compass up" message meanwhile.
- **Compass does not submit applications for you**: It prepares the tailored resume, pre-filled answers and a checklist; you apply on the employer's own site. The approval gate and attestations apply to that handoff.
- **Listing deadlines are often unknown**: Most discovered internship listings have no published close date, so many show as rolling or unconfirmed.
- **Eligibility is an estimate**: Results come from comparing your profile to the requirements a listing publishes. Missing or unpublished requirements lower confidence, and the employer's own posting is the authority.

- **ATS Enterprise Key Requirement**: Public job board integrations (e.g., Greenhouse, Lever) permit open listing discovery and detail ingestion. Direct programmatic application submission requires enterprise employer API keys; for candidate submissions, Compass safely generates complete one-click manual handoff packages.
- **Anti-Bot & CAPTCHA Boundaries**: Compass respects destination access restrictions and anti-bot protections. Portals utilizing interactive CAPTCHAs are handled via browser-assisted form pre-fill rather than fragile automated bypasses.
- **Predictive Cycle Estimation**: Upcoming hiring cycle projections are statistical estimates derived from historical announcement dates and are explicitly labeled as predictions rather than confirmed openings.

---

## Documentation Index

- **[Architecture & Memory Schema](docs/architecture.md)** — Deep dive into request routing, vector memory, and database schemas
- **[Deployment & Production Runbooks](docs/deployment.md)** — CI/CD architecture, edge HMAC configurations, and rollback guides
- **[Security Architecture & Threat Model](docs/security.md)** — SSRF defenses, audit logs, and IDOR isolation policies
- **[Testing & Test Suite Breakdown](docs/testing.md)** — Test runner configurations and suite coverage
- **[API Contract & Specifications](docs/api_contract.md)** — OpenAPI endpoint specifications
- **[Walkthrough & Demo Script](docs/demo_script.md)** — Step-by-step video recording guide
- **[Week Rehearsal Guide](docs/rehearsal.md)** — Real module architecture and 3-minute Week Rehearsal demo script
- **[Contributing Guidelines](CONTRIBUTING.md)** — Local development setup and coding standards
- **[Nebius Platform Feedback](NEBIUS_PLATFORM_FEEDBACK.md)** — Developer experience feedback on Token Factory and the Nemotron models
- **[Hackathon Submission Kit](SUBMISSION_KIT.md)** — Submission details and Tavily integration justification

---

## Hackathon Submission

**Track**: Best Apps and Agents — Nebius × NVIDIA Global AI Hackathon 2026

**Special Category Highlights**:
- *Best Use of Tavily ($3,000)* — Abstain-then-search grounding, deadline staleness verification, confirmation-gated URL ingestion, and prompt-injection fencing.
- *Most Valuable Feedback Award* — Developer experience feedback on Token Factory and the Nemotron models, documented in [NEBIUS_PLATFORM_FEEDBACK.md](NEBIUS_PLATFORM_FEEDBACK.md).

---

## Team

| Member | Role | Primary Contributions |
| :--- | :--- | :--- |
| **Ratnesh Singh** | Backend, AI & integration lead | FastAPI backend, DB schema and migrations, tiered Nemotron routing on Nebius Token Factory, ReAct agent and confirmation gate, Tavily tools, Career Copilot, deployment (Render, Vercel, Neon), terminal CLI |
| **Nandani** | Frontend engineering | Web dashboard, chat interface and streaming UI, specialist agent panel, chat management and share links |
| **Kunal** | Frontend design | Timeline and calendar UI, mobile responsiveness, design tokens and UI polish |

---

## License

This project is licensed under the [MIT License](LICENSE).
