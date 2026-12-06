// Cloudflare Worker entry point (see wrangler.jsonc).
// /api/* is forwarded to the API on Render by the same code the Pages Function uses; everything
// else is the static web app from frontend/.
//
// Public auto-apply (optional, docs/DEPLOY.md part 4): the owner's computer runs the full build
// with a browser (docker-compose.public.yml) behind a Cloudflare quick tunnel and stores the
// tunnel's address in the shared database. While that computer answers, job-board sign-in,
// auto-apply and the browser view go to it; otherwise everything goes to Render, where auto-apply
// is a dry run.
//
// Settings > Variables and Secrets:
//   API_ORIGIN           the Render API, e.g. https://jobfinder-api.onrender.com
//   PROXY_SHARED_SECRET  the same value as on Render (and in the computer's .env.public)
//   AUTOMATION_ORIGIN    optional: a fixed address for the auto-apply computer (a named tunnel);
//                        without it, the address is looked up on Render
import { proxyTo } from "../functions/api/[[path]].js";

// Requests the auto-apply computer answers when it's online.
const AUTOMATION_PATHS = [
  "/api/config",
  "/api/job-boards",
  "/api/browser-view",
  "/api/job-finder/resume",
  "/api/job-finder/apply-status",
  "/api/job-finder/apply-stop",
  "/api/job-finder/needs-you",
];
// Retrying one application runs the agent too.
const AUTOMATION_PATTERNS = [/^\/api\/applications\/\d+\/retry$/];
const isAutomationPath = (p) => AUTOMATION_PATHS.some((a) => p === a || p.startsWith(`${a}/`))
  || AUTOMATION_PATTERNS.some((r) => r.test(p));

const TUNNEL_HOST = /^[a-z0-9-]+\.trycloudflare\.com$/;
const ORIGIN_CACHE_MS = 60_000;
const HEALTH_CACHE_MS = 20_000;

// Per-isolate caches, so most requests skip the lookup and the health check.
let originCache = { value: null, at: 0 };
let healthCache = { origin: null, ok: false, at: 0 };

/** The auto-apply computer's registered address, asked of the API on Render (cached for a minute). */
async function registeredOrigin(env) {
  if (env.AUTOMATION_ORIGIN) return env.AUTOMATION_ORIGIN;
  if (!env.API_ORIGIN || !env.PROXY_SHARED_SECRET) return null;
  if (Date.now() - originCache.at < ORIGIN_CACHE_MS) return originCache.value;
  let value = null;
  try {
    const res = await fetch(new URL("/internal/automation-origin", env.API_ORIGIN), {
      headers: { "X-Proxy-Secret": env.PROXY_SHARED_SECRET },
      // Render's free server may be asleep: don't hold the visitor's request for it.
      signal: AbortSignal.timeout(5000),
    });
    const origin = res.ok ? (await res.json()).origin : null;
    if (origin && TUNNEL_HOST.test(new URL(origin).hostname)) value = new URL(origin).origin;
  } catch { /* unknown for now: use Render */ }
  originCache = { value, at: Date.now() };
  return value;
}

/** The auto-apply computer's address when it's up and answering, else null. */
async function automationOrigin(env) {
  const origin = await registeredOrigin(env);
  if (!origin) return null;
  if (healthCache.origin === origin && Date.now() - healthCache.at < HEALTH_CACHE_MS) {
    return healthCache.ok ? origin : null;
  }
  let ok = false;
  try {
    const res = await fetch(new URL("/api/health", origin), { signal: AbortSignal.timeout(4000) });
    ok = res.ok;
  } catch { ok = false; }
  healthCache = { origin, ok, at: Date.now() };
  return ok ? origin : null;
}

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    if (pathname === "/api" || pathname.startsWith("/api/")) {
      if (isAutomationPath(pathname)) {
        const origin = await automationOrigin(env);
        if (origin) return proxyTo(request, env, origin);
      }
      return proxyTo(request, env, env.API_ORIGIN);
    }
    return env.ASSETS.fetch(request);
  },
};
