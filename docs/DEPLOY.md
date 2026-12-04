# Deploying the public demo (free)

Three free accounts: **Neon** (database), **Render** (the API) and **Cloudflare** (the web page).
About 30 minutes. Keep a Notepad file open to collect the values marked **(save)**, and never
commit it or paste it into chats.

## 1. Database: Neon

1. Sign up at https://neon.tech and create a project named `jobfinder`, region **Singapore**.
2. **Connect** → turn **Pooled connection** on → copy the line starting `postgresql://` and ending
   `?sslmode=require` → `DATABASE_URL` **(save)**.

The app creates its tables, turns on pgvector, and stores uploaded CVs in this database by itself.

## 2. API: Render

1. Sign up at https://render.com with your GitHub account, and allow it to see the
   `AgenticAI-JobFinder` repository.
2. **New +** → **Blueprint** → choose the repository → **Connect**.
3. Render reads `render.yaml` and asks for two values:
   - `DATABASE_URL`: the Neon line from step 1
   - `GOOGLE_API_KEY`: your Gemini key
4. **Apply**. The first build takes 5–10 minutes. It's done when the service shows **Live**.
5. Open the service and **(save)**:
   - the URL at the top, e.g. `https://jobfinder-api.onrender.com`
   - **Environment** → the value of `PROXY_SHARED_SECRET` (click the eye icon)
6. Check it: open `<your Render URL>/api/health` in a browser. It should say the API is online.
   Other addresses answer *Not found*. That's on purpose: the API only accepts requests from
   your web page.

Render deploys the `main` branch, and only after CI passes. If Render says
`autoDeployTrigger` is unknown, delete that line from `render.yaml`, then pick *Settings → Build &
Deploy → Auto-Deploy → After CI Checks Pass* in the dashboard.

## 3. Web page: Cloudflare (Worker)

Cloudflare now creates a **Worker** when you connect a repository (the page shows *Version ID*,
*Traffic %* and *Edit code*). The repository is set up for that: `wrangler.jsonc` serves
`frontend/` and `worker/index.js` forwards `/api/*` to Render.

1. Sign up at https://dash.cloudflare.com.
2. **Workers & Pages** → **Create** → **Import a repository** → choose the repository.
   - **Project name:** `agenticai-jobfinder`. It must match `"name"` in `wrangler.jsonc`;
     change that line if you pick another name.
   - **Build command:** leave empty. **Deploy command:** `npx wrangler deploy` (the default).
3. Worker → **Settings** → **Build** → **Branch control**: set the production branch to
   `main`.
4. Worker → **Settings** → **Variables and Secrets** → **Add**, type **Secret**, for both:
   - `API_ORIGIN` = your Render URL (no `/` at the end)
   - `PROXY_SHARED_SECRET` = the value from Render
5. Push any commit (or retry the latest build) so it deploys. Your address is under **Settings →
   Domains & Routes**, ending in `.workers.dev`. The first visit may show "Waking up the server"
   for up to a minute.

*Classic Cloudflare Pages also works* (the repository keeps `functions/api/` for it): production
branch `main`, no build command, output directory `frontend`, and the same two
variables.

**That's the demo online.** Share the `workers.dev` (or `pages.dev`) link.

## 4. Optional: real auto-apply on the public site (runs on your computer)

The public site normally runs auto-apply as a dry run, because Render's free server is too small
for a real browser. Your own computer can do the real thing for every visitor with an account:
while it's on, job-board sign-in, auto-apply and the live browser view go to it; when it's off,
the site quietly falls back to the dry run. Guests always get the dry run.

What visitors get: each person signs in to LinkedIn, JobsDB, JobBKK or JobTopGun in a **private
browser view** inside the site (nobody else can see it), and the agent applies with that account.

**Before you turn this on**, know what it means:
- Visitors' browsing during sign-in and auto-apply comes **from your home internet connection**.
  Sign-in windows can only open the job board itself (and Google, Facebook, Apple or Microsoft
  sign-in). During auto-apply the browser can follow the job's own links.
- Their job-board sessions (cookies) are **stored on your computer** (a Docker volume), and
  applications go out under **their** accounts. Tell your users, and follow each board's terms.
- Each open browser takes about 400 MB of memory; `MAX_BROWSER_SCREENS` (default 2) caps how
  many people can use one at once. Others are asked to try again in a few minutes.
- The browser can't open files on your computer or Chrome's settings pages, and it never sees the
  server's keys.

Setup (about 10 minutes, Docker Desktop must be installed and running):

1. In the project folder, copy `.env.public.example` to `.env.public` and fill in the three values
   from Render → your service → **Environment**: `DATABASE_URL`, `JWT_SECRET_KEY`,
   `PROXY_SHARED_SECRET`. Keep your normal `.env` (it has `GOOGLE_API_KEY`).
2. Start it:
   ```
   docker compose -f docker-compose.yml -f docker-compose.public.yml up -d --build
   ```
   This runs the full build and a Cloudflare **quick tunnel** (no Cloudflare account or domain
   needed). The tunnel's address changes on every start; the app stores it in the database, and
   your Worker finds it there within a minute.
3. Make sure Render and the Worker run this version of the code (push to `main`, let both
   deploy). The Worker needs no new settings.
4. Check it: sign in on the public site with a real account (not a guest) → **Profile** →
   *Job board sign-in* shows **Sign in to …** buttons. Click one: a new tab shows your private
   browser view with the board's sign-in page.

To stop: `docker compose -f docker-compose.yml -f docker-compose.public.yml down`. The site
falls back to the dry run within about 20 seconds.

**Off switch, without touching your computer.** Set `OWNER_USERNAMES` to your Job Finder username
on Render (and in `.env.public`). Your Profile page then has a *Site owner* section with
**Pause real auto-apply for everyone**: the site gives everyone the dry run at once, and runs
that are going stop after their current step. Each user also has a **Stop** button while the agent
applies for them.

**What the agent may do.** A rule guard checks every action the model picks before it runs
(`tools/apply_guard.py`): it never pays, never downloads, never follows mailto/tel/app links, never
types card or bank details, and never applies to a job it already applied to. Every run is saved
(`agent_runs` table) with its model, prompt version, model calls and the outcome of each job.

**Logs:** `docker compose logs -f backend` shows `Public auto-apply: registered https://….trycloudflare.com`
once the tunnel is up.

**A fixed address instead (optional).** If you have a domain on Cloudflare, create a named tunnel
(Zero Trust → Networks → Tunnels) pointing at `http://backend:8000`, and set the Worker variable
`AUTOMATION_ORIGIN` to its https address. The Worker then skips the database lookup.

## Optional extras (add any time on Render → Environment; it redeploys by itself)

| Add | What it gives you | Where to get it |
|---|---|---|
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | "I'm human" check on sign-up and guest accounts (recommended once you share the link widely) | Cloudflare → Turnstile → Add widget, hostname `<name>.pages.dev` |
| `SENTRY_DSN`, `SENTRY_FRONTEND_DSN` | Error alerts | https://sentry.io, one Python and one Browser project |
| `DEMO_VIDEO_URL` | A "watch the real thing" link next to the dry run | Your video link |
| `OWNER_USERNAMES` | The *Site owner* controls in your Profile: the off switch for real auto-apply | Your Job Finder username |

**Retention.** Old data (guests after 24 hours, CVs and idle chats after 30 days) is deleted every
time the API starts, and the free instance restarts after each idle period. For a fixed daily run
as well, add GitHub repository secret `CLEANUP_SECRET` (from Render) and variable `API_URL` (your
Render URL). GitHub only runs that schedule from the repository's default branch.

**Storing CVs in a bucket instead.** On Render set `STORAGE_BACKEND=s3`, plus `S3_BUCKET`,
`S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY` from Cloudflare R2 or Supabase
Storage.

## Checklist

- [ ] `https://<name>.pages.dev` loads, and "Try it as a guest" works
- [ ] A search returns LinkedIn jobs
- [ ] `<Render URL>/api/config` says *Not found* (direct calls are blocked)
- [ ] Add the Pages link at the top of `README.md`
- [ ] Optional (part 4): with your computer's public auto-apply running, Profile shows working
      *Sign in to …* buttons for a registered account, and the browser view tab connects
