# Job Finder: an agentic AI job search assistant

[![CI](https://github.com/Sauciiees/AgenticAI-JobFinder/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Sauciiees/AgenticAI-JobFinder/actions/workflows/ci.yml?query=branch%3Amain)

A multi-agent assistant that searches four Thai job boards (LinkedIn, JobsDB, JobBKK, JobTopGun), scores each role against your CV, drafts a
tailored cover letter and resume bullets, and signs in to the boards and applies in a real browser (in the local full build, or
on the public site while the owner's computer is online). A rule guard checks every step the agent takes, and it asks you
whenever it needs something it doesn't know.
Built with **LangGraph**, **Gemini**, **FastAPI** and **Postgres + pgvector**.

**Live demo:** https://agenticai-jobfinder.saucesage009.workers.dev. Click **Try it as a guest** for a ready-made
account with a sample CV. **Auto-apply video:** _add your video link here_.

| Sign in or try as a guest | Live jobs from the boards |
|---|---|
| ![Sign-in page with a "Try it as a guest" button](docs/screenshots/1-sign-in.jpg) | ![Job picker listing live Data Analyst roles](docs/screenshots/3-job-picker.jpg) |
| **Scored against your CV, with tailored materials** | **Auto-apply dry run in the demo** |
| ![Review step with match scores and resume bullets](docs/screenshots/4-review.jpg) | ![Dry-run plan with the form answers the agent would submit](docs/screenshots/5-dry-run.jpg) |

## How it works

The agent is a LangGraph state machine with human checkpoints: you pick the jobs, you approve
the drafted application, and during auto-apply the agent stops to ask you anything that isn't in
your profile and (on the public site) shows you the filled form before the final Submit.

```mermaid
flowchart LR
    U([You]) --> R{Router}
    R -- question --> C[Career advisor chat]
    R -- job search --> S[Discovery agent<br/>LinkedIn, JobsDB, JobBKK, JobTopGun]
    S --> P[[You pick jobs]]
    P --> M[Matching agent<br/>scores each job vs. CV]
    M --> T[Tailoring agent<br/>cover letter + bullets]
    T --> A[[You approve]]
    A --> X{Mode}
    X -- browser available --> B[Auto-apply agent<br/>Playwright + Gemini vision]
    X -- no browser --> D[Dry run<br/>plans steps and answers]
    B <-.-> N[[Agent needs you<br/>questions, review before submit]]
    B --> L[(Applications log<br/>step log, screenshots, Retry)]
    D --> L
```

CV text is split into chunks and embedded with Gemini. The matching and tailoring agents retrieve
the chunks most relevant to each job (pgvector cosine search) so they quote your real experience;
a CV under 8,000 characters is used whole. Jobs are scored in parallel batches of three.

## Guardrails on the auto-apply agent

The model only proposes actions; a harness around it decides what actually runs.

| Guard | What it does |
|---|---|
| Rule guard (`tools/apply_guard.py`) | Checks every action before it runs: never pays, downloads, follows mailto/tel/app links, types card or bank details, or clicks Submit before the review |
| Browser blocks | Payment pages and downloads are blocked in the browser itself, and Chrome policy blocks external app links |
| No duplicates | Never applies to a job it already applied to |
| Never invents facts | Anything not in your profile (salary, visa, notice period) is asked on an **Agent needs you** card. "Write it for me" is offered only for writing questions; your answers are saved for next time. No answer in 10 minutes: the job is skipped as *Needs your input* |
| Review before submit | Shows a screenshot and every answer before the final click (always on for the public site) |
| Submission check | A job counts as applied only if the page confirms it; otherwise it's logged *Unconfirmed* |
| Working memory and loop detection | The agent reads the form's fields as text, remembers what it filled and what failed, and stops if it repeats itself |
| Untrusted job ads | Ad text is cleaned and marked as data, so instructions hidden in an ad are ignored |
| Checked model output | JSON answers are checked against a schema, retried once, then dropped with a notice |
| Stop and off switch | Every user has a **Stop** button; the site owner can pause real auto-apply for everyone |
| Records and alerts | Every run is saved with its model, prompt version and outcomes; the owner's stats page shows the success rate, and Sentry warns when it drops sharply |
| Practice forms | `practice_forms/` holds fake job forms (multi-page, questions, a hidden prompt injection, a payment trap, a fake success page) the agent is tested against in CI |

## Architecture

```mermaid
flowchart LR
    Browser -->|HTTPS, one site| Worker[Cloudflare Worker<br/>static web app]
    Worker -->|/api/* + shared secret| API[FastAPI on Render<br/>slim image, free tier]
    Worker -.->|sign-in, auto-apply,<br/>when online| PC[Owner's computer<br/>full build + browser<br/>via quick tunnel]
    PC --> PG
    API --> PG[(Neon Postgres<br/>users, chats, pgvector,<br/>LangGraph checkpoints)]
    PG -.- CV[(CVs in Postgres<br/>or a private bucket)]
    API --> Gemini[Gemini API]
    API --> Boards[Job boards<br/>scraped over HTTP]
    GH[GitHub Actions] -->|CI on every PR| API
    GH -->|daily cleanup| API
    API -.-> Sentry
```

| Concern | How it's handled |
|---|---|
| Auth | bcrypt passwords, JWT in an `httpOnly`, `Secure`, `SameSite=Strict` cookie, CSRF double-submit, per-user token key (logout signs out everywhere) |
| Abuse | Cloudflare Turnstile on sign-up and guests; rate limits and daily quotas counted in Postgres (10 agent runs per user, 60 overall) |
| Privacy | CVs stored privately (in Postgres, or a private bucket with short-lived signed links), never as public files; guests deleted after 24 h, CVs and idle chats after 30 days; one-click account deletion |
| Hardening | The API only answers requests from the proxy; CSP and security headers; uploads checked by content (PDF/DOCX), size-capped, parsed before storing |
| Reliability | Alembic migrations run before each start; deploys only after CI passes; Sentry on both ends; "waking up" screen for the free tier's cold start |
| Cost | $0: Render, Neon and Cloudflare free tiers (Turnstile, Sentry optional). The API uses about 150 MB of Render's 512 MB |

## Two builds from one codebase

The **local full build is the complete product**. The public demo is the same code with
browser automation switched off (`ENABLE_BROWSER_AUTOMATION`), so anyone can try it safely
without handing over job-board logins.

| Feature | Local full build | Public demo | Public demo + your computer online |
|---|---|---|---|
| Search LinkedIn, JobsDB, JobBKK, JobTopGun | ✅ | ✅ | ✅ |
| Match scores, cover letters, resume bullets from your CV | ✅ | ✅ | ✅ |
| Career-advice chat over your CV | ✅ | ✅ | ✅ |
| Job-board sign-in (Profile) | ✅ Sign in once per board in a real browser window | 🔒 Shown but locked | ✅ Accounts sign in in a private browser view; 🔒 guests |
| Auto-apply | ✅ **Real**: Playwright + Gemini vision fill and submit the form | Dry run: plans the steps and answers, submits nothing | ✅ **Real** for accounts (up to 5 jobs a run); dry run for guests |
| Daily quotas | Off | 10 agent runs per user, 60 overall | Same as the demo |
| Where your data lives | Your machine only (SQLite or local Postgres) | Neon Postgres, guests deleted after 24 h | Neon; job-board sessions on your computer |

- **Local full build** (`python scripts/dev.py --automation`, or `backend.dockerfile` +
  `docker compose`, where each user's browser windows show in a private browser view in the app):
  job-board sign-in in a visible browser and real auto-apply. Job-board sessions are kept per user
  under `browser_profile/` and never leave the machine.
- **Public demo** (`api.dockerfile`): no browser. All four boards' search pages and job pages
  are scraped over plain HTTP; auto-apply runs as a dry run; the sign-in endpoints return 404.
- **Public demo + your computer** (`docker-compose.public.yml`): your computer runs the full
  build behind a Cloudflare quick tunnel and shares the public database. While it's on, the
  site's Worker sends sign-in, auto-apply and the browser view to it, so visitors with an account
  get the real thing; when it's off, the site falls back to the dry run. See
  [DEPLOY.md part 4](docs/DEPLOY.md#4-optional-real-auto-apply-on-the-public-site-runs-on-your-computer).

## Run it locally

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env            # then fill in GOOGLE_API_KEY and JWT_SECRET_KEY
python scripts/dev.py             # http://localhost:8000, demo mode, SQLite
```

Full build with job-board sign-in and real auto-apply, without Docker (the sign-in and
auto-apply windows open on your desktop):

```bash
pip install -r requirements-automation.txt
playwright install chromium
python scripts/dev.py --automation
```

Or the same full build in Docker:

```bash
docker compose up --build         # http://localhost:8000 (the browser view opens from the app)
```

See [docs/TESTING.md](docs/TESTING.md) for a walkthrough and [docs/DEPLOY.md](docs/DEPLOY.md) to
put it online for free.

## Tests

```bash
pytest                            # SQLite
TEST_POSTGRES=1 pytest            # embedded Postgres 16 + pgvector, no Docker needed
ruff check . && mypy
python scripts/eval_apply_agent.py   # success rate on the practice forms with real Gemini
```

185 tests cover auth and CSRF, rate limits and quotas, uploads, data isolation between users,
retention, the proxy checks, the whole agent pipeline with a fake LLM, and the auto-apply
guardrails. CI runs them on SQLite and on a pgvector Postgres container, and runs the real
auto-apply loop in Chromium against the practice forms with a scripted model.

## Project layout

```
server.py            FastAPI app: auth, agent endpoints, guests, quotas, retention
agent/               LangGraph graph, agent nodes, CV parsing, vector store
tools/               job-board search, scraping, Playwright auto-apply and its rule guard
run_control.py       Stop button, owner off switch, the "Agent needs you" card
saved_answers.py     your answers to application questions, reused next time
agent_stats.py       owner stats and the success-rate alert
practice_forms/      fake job forms the agent is tested on;  scripts/eval_apply_agent.py
config.py            every setting, from the environment
models.py            SQLAlchemy models;  migrations/  Alembic
auth.py limits.py retention.py storage.py demo.py
frontend/            the web app (vanilla JS)
worker/ functions/   Cloudflare Worker: serves the app, sends /api to Render or the owner's computer
api.dockerfile       slim public image;  backend.dockerfile  full local image
render.yaml          Render blueprint;  .github/workflows  CI and daily cleanup
```

## Notes

- LinkedIn's terms forbid automated applying, and other boards have their own terms. Real
  auto-apply runs only in the local build or on the owner's computer, under each user's own
  job-board account; users should check each board's terms.
- The demo persona "Alex Demo" and the sample applications are fictional.
