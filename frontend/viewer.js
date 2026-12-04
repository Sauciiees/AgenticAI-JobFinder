// Your own browser window (job-board sign-in, auto-apply, CAPTCHAs), shown with noVNC.
// The window runs on a private virtual screen in the Job Finder server; the API only ever connects
// this page to the screen of the signed-in user (see /api/browser-view/ws in server.py).
const $ = (id) => document.getElementById(id);
const statusEl = $("viewer-status");
const purposeEl = $("viewer-purpose");
const doneBtn = $("viewer-done");
const stopBtn = $("viewer-stop");
const screenEl = $("viewer-screen");

let RFB = null;
let rfb = null;
let board = null;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readCookie(name) {
  const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return m ? decodeURIComponent(m[1]) : "";
}

async function viewStatus() {
  const res = await fetch("/api/browser-view/status", { credentials: "same-origin" });
  if (res.status === 401) throw new Error("signed-out");
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}

function setStatus(text) { statusEl.textContent = text; }

async function loadClient() {
  if (RFB) return RFB;
  ({ default: RFB } = await import("/api/browser-view/novnc/core/rfb.js"));
  return RFB;
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  rfb = new RFB(screenEl, `${proto}://${location.host}/api/browser-view/ws`, { wsProtocols: ["binary"] });
  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.focusOnClick = true;
  rfb.addEventListener("connect", () => { setStatus("Connected"); rfb.focus(); });
  rfb.addEventListener("disconnect", () => { rfb = null; watch(); });
}

/** Waits for a window to be open, connects, and reconnects whenever a new one opens. */
async function watch() {
  for (;;) {
    let s;
    try {
      s = await viewStatus();
    } catch (e) {
      if (e.message === "signed-out") { setStatus("You're signed out. Sign in to Job Finder, then open this again."); return; }
      setStatus("Can't reach the browser right now. Retrying…");
      await sleep(4000);
      continue;
    }
    if (!s.enabled) { setStatus("This build opens browser windows on the server's own desktop, not here."); return; }
    board = s.sign_in_board;
    doneBtn.hidden = !board;
    doneBtn.disabled = false;
    stopBtn.hidden = !(s.active && s.purpose === "Applying to jobs");
    stopBtn.disabled = false;
    stopBtn.textContent = "Stop applying";
    if (s.active) {
      purposeEl.textContent = s.purpose || "Your browser";
      document.title = `${s.purpose || "Your browser"} · Job Finder`;
      setStatus("Connecting…");
      try {
        await loadClient();
      } catch {
        setStatus("Couldn't load the browser view. Reload the page to try again.");
        return;
      }
      connect();
      return;
    }
    purposeEl.textContent = "Your browser";
    setStatus("No browser window is open. It appears here when you sign in to a job board or the agent starts applying.");
    await sleep(2500);
  }
}

doneBtn.addEventListener("click", async () => {
  if (!board) return;
  doneBtn.disabled = true;
  setStatus("Closing the window…");
  try {
    await fetch(`/api/job-boards/${encodeURIComponent(board)}/sign-in/done`, {
      method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": readCookie("jf_csrf") },
    });
  } catch { /* the window closes on its own after 15 minutes */ }
});

// The Stop button: the agent finishes its current step, then stops (jobs already submitted stay logged).
stopBtn.addEventListener("click", async () => {
  stopBtn.disabled = true;
  stopBtn.textContent = "Stopping after this step…";
  try {
    const res = await fetch("/api/job-finder/apply-stop", {
      method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": readCookie("jf_csrf") },
    });
    if (!res.ok) { stopBtn.textContent = "Nothing to stop"; }
  } catch {
    stopBtn.disabled = false;
    stopBtn.textContent = "Stop applying";
  }
});

watch();
