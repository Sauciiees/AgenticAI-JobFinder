/* Job Finder frontend. Plain JS, no build step; talks to the FastAPI /api endpoints on the same origin. */
(() => {
  "use strict";

  // ============================================================
  // Small helpers
  // ============================================================
  const $ = (sel, root = document) => root.querySelector(sel);

  /** Build an element: h("div", { class: "x", onclick }, child, "text", ...). Strings are always text, never HTML. */
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v == null || v === false) continue;
        if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
        else if (k === "class") el.className = v;
        else if (k === "html") el.innerHTML = v; // only ever passed sanitized markdown
        else if (v === true) el.setAttribute(k, "");
        else el.setAttribute(k, v);
      }
    }
    for (const c of children.flat()) {
      if (c == null || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }
  const icon = (name, cls = "") => h("span", { class: `ms ${cls}`.trim(), "aria-hidden": "true" }, name);
  /** The Job Finder mark, "the seeker": a J with a head above it and two motion lines. */
  const logoMark = (cls = "who") => {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", cls);
    svg.setAttribute("aria-hidden", "true");
    const part = (tag, attrs) => {
      const el = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
      svg.append(el);
    };
    part("path", { class: "mk-j", d: "M13 9v6.5a5 5 0 0 1-10 0" });
    part("circle", { class: "mk-head", cx: "13", cy: "4.3", r: "2.3" });
    part("path", { class: "mk-lines", d: "M17.5 8.5h3.5M17.5 13h3.5" });
    return svg;
  };

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* private mode */ } },
  };

  let markdownReady = false;
  function renderMarkdown(text) {
    const src = String(text ?? "");
    if (window.marked && window.DOMPurify) {
      if (!markdownReady) {
        window.marked.setOptions({ gfm: true, breaks: true });
        window.DOMPurify.addHook("afterSanitizeAttributes", (node) => {
          if (node.tagName === "A") { node.setAttribute("target", "_blank"); node.setAttribute("rel", "noopener noreferrer"); }
        });
        markdownReady = true;
      }
      return h("div", { class: "md", html: window.DOMPurify.sanitize(window.marked.parse(src)) });
    }
    return h("div", { class: "md", style: "white-space:pre-wrap" }, src);
  }

  /** The agent sometimes returns "[{'type': 'text', 'text': ...}]" as a string; pull the text out. */
  function extractText(raw) {
    if (!raw) return "";
    if (Array.isArray(raw) && raw[0] && typeof raw[0] === "object" && "text" in raw[0]) return raw[0].text;
    if (typeof raw === "string") {
      const s = raw.trim();
      if (s.startsWith("[{")) {
        const m = s.match(/['"]text['"]\s*:\s*(['"])([\s\S]*?)\1\s*[,}]/);
        if (m) return m[2].replace(/\\n/g, "\n").replace(/\\'/g, "'").replace(/\\"/g, '"');
      }
      return raw;
    }
    return typeof raw === "object" ? JSON.stringify(raw, null, 2) : String(raw);
  }

  function initials(name) {
    const parts = String(name || "?").trim().split(/\s+/).filter(Boolean);
    return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
  }

  function logoEl(url, name) {
    const fallback = h("span", { class: "logo-fallback", "aria-hidden": "true" }, initials(name));
    const bad = !url || /ghost|static\.licdn|ui-avatars/.test(url);
    if (bad) return fallback;
    const img = h("img", { class: "logo", src: url, alt: "", loading: "lazy", referrerpolicy: "no-referrer" });
    img.addEventListener("error", () => img.replaceWith(fallback), { once: true });
    return img;
  }

  let toastTimer;
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), 3200);
  }

  function confirmDialog(title, body, okLabel = "Delete", { danger = true, cancelLabel = "Cancel" } = {}) {
    const d = $("#confirm");
    $("#confirm-title").textContent = title;
    $("#confirm-body").textContent = body;
    $("#confirm-ok").textContent = okLabel;
    $("#confirm-ok").className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
    d.querySelector('button[value="cancel"]').textContent = cancelLabel;
    d.returnValue = "";
    d.showModal();
    return new Promise((resolve) => d.addEventListener("close", () => resolve(d.returnValue === "ok"), { once: true }));
  }

  // ============================================================
  // API
  // ============================================================
  class ApiError extends Error {
    constructor(message, status, detail) { super(message); this.status = status; this.detail = detail; }
  }

  function readCookie(name) {
    const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
    return m ? decodeURIComponent(m[1]) : null;
  }

  // Paths whose 401 means "wrong credentials" or "not signed in yet", not "session expired".
  const NO_SIGNOUT_ON_401 = ["/api/login", "/api/me", "/api/logout"];

  async function api(method, path, body, { form = false, query } = {}) {
    const headers = {};
    // The login token is an httpOnly cookie the page can't read. Requests that change something
    // echo the readable CSRF cookie in a header, which another site can't do.
    if (!["GET", "HEAD"].includes(method)) {
      const csrf = readCookie("jf_csrf");
      if (csrf) headers["X-CSRF-Token"] = csrf;
    }
    let payload;
    if (form) payload = body;
    else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
    const url = query ? `${path}?${new URLSearchParams(query)}` : path;
    let res;
    try {
      res = await fetch(url, { method, headers, body: payload, credentials: "same-origin" });
    } catch {
      throw new ApiError("Can't reach the server. Check that the backend is running.", 0);
    }
    if (res.status === 401 && !NO_SIGNOUT_ON_401.includes(path)) {
      signOut("Your session expired. Sign in again.");
      throw new ApiError("Signed out", 401);
    }
    let data = null;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    if (!res.ok) {
      const detail = data && typeof data === "object" && data.detail ? data.detail : null;
      const message = typeof detail === "string" ? detail : detail?.message || `Request failed (${res.status}).`;
      throw new ApiError(message, res.status, detail);
    }
    return data;
  }

  // ============================================================
  // State
  // ============================================================
  const TIME_FILTERS = [
    { value: "qdr:d", label: "Past 24 hours" },
    { value: "qdr:w", label: "Past week" },
    { value: "qdr:m", label: "Past month" },
  ];
  const STATUS_OPTIONS = ["Applied", "Interviewed", "Pending", "Rejected", "Offer"];
  // Outcomes of real auto-apply that can be run again (kept in step with RETRYABLE in server.py).
  const RETRYABLE = new Set(["Needs your input", "Unconfirmed", "Skipped by you", "Not applied (run stopped)",
    "Not applied (AI unavailable)", "Not applied (auto-apply paused)", "Not applied (run limit)", "Sign-in needed",
    "Stopped by you", "Failed (stuck)", "Failed (error)", "Failed (max_steps_reached)"]);

  const state = {
    username: null,
    me: null,        // the signed-in user, from /api/me or login
    config: {},      // from /api/config: automation, turnstile_site_key, sentry_dsn, ...
    profile: null,
    sessions: [],
    sessionsLoaded: false,
    appsCount: null,
    timeFilter: store.get("jf-time") || "qdr:w",
    // chat
    chatId: null,
    history: [],
    pipeline: "idle",
    rawJobs: [],
    scoredJobs: [],
    assets: "",
    selected: new Set(),
    boards: null,    // job-board sign-in status, from /api/job-boards
    viewerUrl: null, // in Docker: the user's own browser view (viewer.html), when /api/config says browser_view
    busy: null,      // label while an agent call is running
    chatError: null, // { message, retry }
    pending: null,   // user message shown while waiting
  };

  // ============================================================
  // Auth view
  // ============================================================
  let authMode = "signin";
  function setAuthMode(mode) {
    authMode = mode;
    const up = mode === "signup";
    $("#auth-title").textContent = up ? "Create your account" : "Sign in";
    $("#auth-submit").textContent = up ? "Create account" : "Sign in";
    $("#auth-confirm-field").hidden = !up;
    $("#auth-pass-hint").hidden = !up;
    $("#auth-pass").autocomplete = up ? "new-password" : "current-password";
    $("#auth-switch-text").textContent = up ? "Already have an account?" : "New here?";
    $("#auth-switch").textContent = up ? "Sign in" : "Create an account";
    $("#auth-error").hidden = true;
    for (const i of $("#auth-form").querySelectorAll("input")) i.removeAttribute("aria-invalid");
  }

  function authError(msg, field) {
    const e = $("#auth-error");
    e.textContent = msg;
    e.hidden = false;
    $("#auth-ok").hidden = true;
    if (field) { field.setAttribute("aria-invalid", "true"); field.focus(); }
  }

  async function onAuthSubmit(ev) {
    ev.preventDefault();
    const user = $("#auth-user"), pass = $("#auth-pass"), confirm = $("#auth-confirm");
    for (const i of [user, pass, confirm]) i.removeAttribute("aria-invalid");
    $("#auth-error").hidden = true;
    const username = user.value.trim();
    if (!username) return authError("Enter a username.", user);
    if (!pass.value) return authError("Enter a password.", pass);

    const btn = $("#auth-submit");
    btn.disabled = true;
    try {
      if (authMode === "signup") {
        if (pass.value.length < 8) return authError("Use at least 8 characters for the password.", pass);
        if (pass.value !== confirm.value) return authError("The passwords don't match.", confirm);
        await api("POST", "/api/signup", { username, password: pass.value, turnstile_token: turnstile.token() });
        turnstile.reset();
      }
      const data = await api("POST", "/api/login", { username, password: pass.value });
      pass.value = confirm.value = "";
      signedIn(data);
    } catch (e) {
      turnstile.reset();
      authError(e.status === 401 ? "That username and password don't match." : e.message, e.status === 401 ? pass : null);
    } finally {
      btn.disabled = false;
    }
  }

  async function startGuest() {
    const btn = $("#guest-btn");
    btn.disabled = true;
    $("#auth-error").hidden = true;
    try {
      const data = await api("POST", "/api/guest", { turnstile_token: turnstile.token() });
      signedIn(data);
    } catch (e) {
      turnstile.reset();
      authError(e.message);
    } finally {
      btn.disabled = false;
    }
  }

  function signedIn(me) {
    state.me = me;
    state.username = me.username;
    startApp();
  }

  // Cloudflare Turnstile ("I'm human" check), only when the server has a site key.
  const turnstile = {
    widget: null,
    value: null,
    token() { return this.value; },
    reset() {
      this.value = null;
      if (this.widget !== null && window.turnstile) window.turnstile.reset(this.widget);
    },
    mount(siteKey) {
      if (!siteKey || this.widget !== null) return;
      const box = $("#turnstile");
      box.hidden = false;
      const render = () => {
        this.widget = window.turnstile.render(box, {
          sitekey: siteKey,
          callback: (t) => { this.value = t; },
          "expired-callback": () => { this.value = null; },
        });
      };
      window.onTurnstileLoad = render;
      const sc = document.createElement("script");
      sc.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=onTurnstileLoad";
      sc.async = true;
      document.head.append(sc);
    },
  };

  function signOut(message, { remote = false, notice = null } = {}) {
    if (remote) api("POST", "/api/logout").catch(() => {});
    Object.assign(state, { username: null, me: null, profile: null, sessions: [], sessionsLoaded: false, chatId: null, history: [], pipeline: "idle", busy: null });
    $("#shell").hidden = true;
    $("#auth").hidden = false;
    setAuthMode("signin");
    if (message) authError(message);
    if (notice) { const ok = $("#auth-ok"); ok.textContent = notice; ok.hidden = false; }
    $("#guest-banner").hidden = true;
    turnstile.mount(state.config.turnstile_site_key);
    turnstile.reset();
    if (location.hash) history.replaceState(null, "", location.pathname);
    $("#auth-user").focus();
  }

  // ============================================================
  // Shell: rail, theme, chat list
  // ============================================================
  const THEMES = ["system", "light", "dark"];
  function applyTheme(t) {
    if (t === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", t);
    $("#theme-label").textContent = `Theme: ${t}`;
    $("#theme-icon").textContent = t === "dark" ? "dark_mode" : t === "light" ? "light_mode" : "contrast";
    $("#theme-toggle").setAttribute("aria-label", `Theme: ${t}. Switch theme`);
  }

  const isPhone = () => matchMedia("(max-width: 960px)").matches;
  function openRail(open) {
    const rail = $("#rail");
    rail.classList.toggle("is-open", open);
    $("#scrim").hidden = !open;
    $("#rail-open").setAttribute("aria-expanded", String(open));
    if (open) $("#new-chat").focus();
  }

  function renderAvatar() {
    const name = state.profile?.full_name || state.username || "";
    $("#avatar").textContent = initials(name).slice(0, 1);
    $("#avatar").title = name;
  }

  function renderAppsCount() {
    const c = $("#apps-count");
    c.hidden = !state.appsCount;
    c.textContent = state.appsCount || "";
  }

  let openMenu = null;
  function closeMenu() {
    if (!openMenu) return;
    openMenu.menu.remove();
    openMenu.trigger.setAttribute("aria-expanded", "false");
    openMenu = null;
  }
  function showMenu(trigger, items, cls) {
    if (openMenu?.trigger === trigger) return closeMenu();
    closeMenu();
    const menu = h("ul", { class: `menu ${cls}`, role: "menu" },
      items.map((it) => h("li", { role: "none" },
        h("button", {
          type: "button", role: it.checked === undefined ? "menuitem" : "menuitemradio",
          "aria-checked": it.checked === undefined ? null : String(it.checked),
          class: it.danger ? "danger" : null,
          onclick: () => { closeMenu(); it.action(); },
        }, it.icon ? icon(it.icon) : null, it.label, it.checked !== undefined ? icon("check", "check") : null))));
    trigger.parentElement.append(menu);
    trigger.setAttribute("aria-expanded", "true");
    openMenu = { trigger, menu };
    menu.querySelector("button")?.focus();
    menu.addEventListener("keydown", (e) => {
      const btns = [...menu.querySelectorAll("button")];
      const i = btns.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); btns[(i + 1) % btns.length].focus(); }
      if (e.key === "ArrowUp") { e.preventDefault(); btns[(i - 1 + btns.length) % btns.length].focus(); }
      if (e.key === "Escape") { closeMenu(); trigger.focus(); }
      if (e.key === "Tab") closeMenu();
    });
  }
  document.addEventListener("click", (e) => {
    if (openMenu && !openMenu.menu.contains(e.target) && !openMenu.trigger.contains(e.target)) closeMenu();
  });

  function renderChatList() {
    const list = $("#chat-list");
    list.replaceChildren();
    $("#chat-list-empty").hidden = !state.sessionsLoaded || state.sessions.length > 0;
    for (const s of state.sessions) {
      const active = s.session_id === state.chatId && route().name === "chat";
      const more = h("button", {
        class: "icon-btn chat-more", type: "button", "aria-haspopup": "menu", "aria-expanded": "false",
        "aria-label": `Options for ${s.title}`,
      }, icon("more_vert"));
      const li = h("li", { class: `chat-item menu-anchor${active ? " is-active" : ""}` },
        h("a", { class: "chat-link", href: `#/chat/${s.session_id}`, title: s.title, "aria-current": active ? "page" : null }, s.title),
        more);
      more.addEventListener("click", () => showMenu(more, [
        { label: "Rename", icon: "edit", action: () => startRename(li, s) },
        { label: "Delete", icon: "delete", danger: true, action: () => deleteChat(s) },
      ], "menu-right"));
      list.append(li);
    }
  }

  function startRename(li, s) {
    const input = h("input", { class: "chat-rename", value: s.title, "aria-label": "Chat name", maxlength: "80" });
    li.replaceChildren(input);
    input.focus();
    input.select();
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const title = input.value.trim();
      if (save && title && title !== s.title) {
        try {
          await api("PUT", `/api/chat-sessions/${s.session_id}`, { title });
          s.title = title;
        } catch (e) { toast(e.message); }
      }
      renderChatList();
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") finish(true);
      if (e.key === "Escape") finish(false);
    });
    input.addEventListener("blur", () => finish(true));
  }

  async function deleteChat(s) {
    const ok = await confirmDialog("Delete chat?", `"${s.title}" and its search results will be removed. Applications you already logged stay in Applications.`);
    if (!ok) return;
    try {
      await api("DELETE", `/api/chat-sessions/${s.session_id}`);
      state.sessions = state.sessions.filter((x) => x.session_id !== s.session_id);
      if (state.chatId === s.session_id) location.hash = "#/chat";
      renderChatList();
      toast("Chat deleted");
    } catch (e) { toast(e.message); }
  }

  async function loadSessions() {
    try {
      state.sessions = await api("GET", "/api/chat-sessions");
    } catch { /* the list just stays as it was */ }
    state.sessionsLoaded = true;
    renderChatList();
    if (route().name === "chat" && state.chatId) {
      const s = state.sessions.find((x) => x.session_id === state.chatId);
      if (s) document.title = `${s.title} · Job Finder`;
    }
  }

  async function loadProfile() {
    try { state.profile = await api("GET", "/api/profile"); } catch { state.profile = state.profile || {}; }
    renderAvatar();
    return state.profile;
  }

  async function loadAppsCount() {
    try { state.appsCount = (await api("GET", "/api/applications")).length; } catch { /* leave it */ }
    renderAppsCount();
  }

  // ============================================================
  // Job-board sign-in (the auto-apply agent never logs in for the user)
  // ============================================================
  async function loadBoards() {
    try { state.boards = await api("GET", "/api/job-boards"); } catch { state.boards = state.boards || []; }
    return state.boards;
  }

  function boardForUrl(url) {
    let host = "";
    try { host = new URL(url).hostname.toLowerCase(); } catch { return null; }
    return (state.boards || []).find((b) => b.hosts.some((h) => host === h || host.endsWith(`.${h}`))) || null;
  }

  /** Boards the given jobs are on that the user hasn't signed in to yet. */
  function boardsMissing(jobs) {
    const out = [];
    for (const j of jobs) {
      const b = boardForUrl(j.link);
      if (b && !b.signed_in && !out.includes(b)) out.push(b);
    }
    return out;
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  /** Real auto-apply and job-board sign-in: the browser build, and on the public site registered accounts only. */
  function canAutomate() {
    return !!state.config.automation && !state.config.automation_paused
      && !(state.config.automation_needs_account && state.me?.is_guest);
  }

  /** Opens the board's sign-in window and waits for the user. Resolves to true when signed in.
   *  In Docker the window is on the user's own virtual screen, shown in the browser view tab. */
  async function signInBoard(board, btn, note, doneBtn) {
    btn.disabled = true;
    // Open the tab in the click itself so the popup isn't blocked.
    const view = state.viewerUrl ? window.open(state.viewerUrl, "jobfinder-browser") : null;
    let saidDone = false;
    try {
      await api("POST", `/api/job-boards/${board.key}/sign-in`);
      note.textContent = state.viewerUrl
        ? (board.can_verify
          ? `${board.name} is open in the browser view tab. Sign in there and it closes by itself.`
          : `${board.name} is open in the browser view tab. Sign in there, then choose "I've signed in".`)
        : (board.can_verify
          ? `A ${board.name} window opened on this computer. Sign in there and it closes by itself.`
          : `A ${board.name} window opened on this computer. Sign in there, then close the window or choose "I've signed in".`);
      if (doneBtn) {
        doneBtn.hidden = false;
        doneBtn.onclick = () => { saidDone = true; doneBtn.disabled = true; api("POST", `/api/job-boards/${board.key}/sign-in/done`).catch(() => {}); };
      }
      let task;
      for (;;) {
        await sleep(2000);
        task = await api("GET", `/api/job-boards/${board.key}/sign-in`);
        if (task.state !== "running") break;
      }
      if (task.state === "error") throw new ApiError(task.error || "The sign-in window closed unexpectedly.", 500);
      let ok = task.result?.signed_in;
      if (ok === null || ok === undefined) {
        ok = saidDone || await confirmDialog(`Did you sign in to ${board.name}?`,
          "The agent will apply with that account. Choose No if you closed the window before signing in.",
          "Yes, I'm signed in", { danger: false, cancelLabel: "No" });
        await api("POST", `/api/job-boards/${board.key}/confirm`, { signed_in: ok });
      }
      await loadBoards();
      note.textContent = ok ? "" : `No ${board.name} sign-in was saved. Try again and finish signing in before closing the window.`;
      if (ok) toast(`Signed in to ${board.name}`);
      return ok;
    } catch (e) {
      if (view && !view.closed && e.status !== 401) view.close();
      if (e.status !== 401) note.textContent = e.message;
      return false;
    } finally {
      btn.disabled = false;
      if (doneBtn) { doneBtn.hidden = true; doneBtn.disabled = false; }
    }
  }

  function boardRow(board, onChange) {
    const note = h("p", { class: "hint", role: "status" });
    const btn = h("button", { class: `btn ${board.signed_in ? "btn-outline" : "btn-primary"}`, type: "button" },
      board.signed_in ? "Sign in again" : `Sign in to ${board.name}`);
    const doneBtn = h("button", { class: "btn btn-outline", type: "button", hidden: true }, "I've signed in");
    btn.addEventListener("click", async () => { if (await signInBoard(board, btn, note, doneBtn)) onChange(); });
    const when = board.updated_at ? formatDate(board.updated_at) : "";
    return h("li", { class: "board-row" },
      h("div", { class: "board-main" },
        h("span", { class: "board-name" }, board.name),
        h("span", { class: `board-state${board.signed_in ? " ok" : ""}` },
          board.signed_in ? icon("check_circle", "fill") : null,
          board.signed_in ? `Signed in${when ? ` · ${when}` : ""}` : "Not signed in"),
        note),
      h("div", { class: "board-actions" }, doneBtn, btn));
  }

  // ============================================================
  // Router
  // ============================================================
  function route() {
    const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
    if (parts[0] === "profile") return { name: "profile" };
    if (parts[0] === "applications") return { name: "applications" };
    return { name: "chat", id: parts[0] === "chat" ? parts[1] || null : null };
  }

  function setNavCurrent(name) {
    for (const a of document.querySelectorAll("[data-nav]")) {
      if (a.dataset.nav === name) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
  }

  async function onRoute() {
    closeMenu();
    if (isPhone()) openRail(false);
    const r = route();
    setNavCurrent(r.name);
    renderChatList();
    if (r.name === "profile") { document.title = "Profile · Job Finder"; return renderProfile(); }
    if (r.name === "applications") { document.title = "Applications · Job Finder"; return renderApplications(); }
    await openChat(r.id);
  }

  // ============================================================
  // Chat
  // ============================================================
  const view = () => $("#view");

  async function openChat(id) {
    if (state.busy && id === state.chatId) return renderChat();
    runTicket++;
    Object.assign(state, {
      chatId: id, history: [], pipeline: "idle", rawJobs: [], scoredJobs: [], assets: "",
      selected: new Set(), chatError: null, pending: null, busy: null,
    });
    const s = state.sessions.find((x) => x.session_id === id);
    document.title = `${s ? s.title : "New chat"} · Job Finder`;
    renderChatList();
    if (!id) return renderChat();
    renderChat({ loading: true });
    try {
      const data = await api("GET", `/api/chat-sessions/${id}/history`);
      if (state.chatId !== id) return;
      applyHistory(data);
    } catch (e) {
      if (state.chatId !== id) return;
      if (e.status === 404) { location.hash = "#/chat"; return; }
      state.chatError = { message: `Couldn't load this chat. ${e.message}`, retry: () => openChat(id) };
    }
    renderChat();
  }

  function applyHistory(data) {
    state.history = data.history || [];
    state.pipeline = data.status || "idle";
    state.rawJobs = data.raw_jobs || [];
    state.scoredJobs = data.scored_jobs || [];
    state.assets = data.tailored_assets || "";
    state.selected = new Set();
  }

  function firstName() {
    const full = state.profile?.full_name;
    return (full ? full.split(/\s+/)[0] : state.username) || "there";
  }

  function suggestions() {
    const p = state.profile || {};
    const titles = (p.preferred_job_titles || "").split(",").map((s) => s.trim()).filter(Boolean);
    const places = (p.preferred_locations || "").split(",").map((s) => s.trim()).filter(Boolean);
    const where = places[0] ? ` in ${places[0]}` : "";
    const out = [];
    for (const t of titles.slice(0, 2)) out.push({ text: `Find ${t} roles${where} posted this week`, icon: "travel_explore" });
    if (titles.length < 2) out.push({ text: `Find entry-level data and AI jobs${where}`, icon: "travel_explore" });
    out.push({ text: `Find internships${where} that match my skills`, icon: "school" });
    out.push({ text: "Which skills should I add to get more matches?", icon: "lightbulb" });
    return out.slice(0, 4);
  }

  function profileGaps() {
    const p = state.profile || {};
    const gaps = [];
    if (!p.cv_filename) gaps.push("upload your CV");
    if (!p.preferred_job_titles) gaps.push("add the roles you want");
    return gaps;
  }

  function renderGreeting() {
    const gaps = profileGaps();
    return h("section", { class: "greeting", "aria-labelledby": "greet" },
      h("h1", { id: "greet" }, `Hello, ${firstName()}`),
      h("p", { class: "greet-sub" }, "Which jobs should I find?"),
      h("div", { class: "suggestions" },
        suggestions().map((s) => h("button", {
          class: "suggestion", type: "button",
          onclick: () => send(s.text),
        }, h("span", null, s.text), icon(s.icon)))),
      gaps.length ? h("p", { class: "setup-note" },
        icon("info"),
        h("span", null, `For better matches, ${gaps.join(" and ")}.`),
        h("a", { href: "#/profile" }, "Open profile")) : null);
  }

  function renderMessage(m) {
    if (m.role === "user") return h("div", { class: "msg msg-user" }, h("div", { class: "bubble" }, m.content));
    return h("div", { class: "msg msg-ai" }, logoMark(), h("div", { class: "body" }, renderMarkdown(m.content)));
  }

  function jobRow(job, idx) {
    const checked = state.selected.has(idx);
    const id = `job-${idx}`;
    const cb = h("input", {
      type: "checkbox", id, checked, "aria-describedby": `${id}-meta`,
      "aria-label": `Select ${job.title || "this job"} at ${job.company || "unknown company"}`,
    });
    const label = h("label", { class: `job${checked ? " is-selected" : ""}`, for: id },
      cb,
      logoEl(job.logo_url, job.company),
      h("div", { class: "job-main" },
        h("span", { class: "job-title" }, job.title || "Untitled role"),
        h("span", { class: "job-meta", id: `${id}-meta` },
          h("span", null, job.company || "Unknown company"),
          job.location ? h("span", null, job.location) : null,
          job.date ? h("span", null, job.date) : null,
          job.platform ? h("span", null, job.platform) : null),
        job.snippet ? h("span", { class: "job-snippet" }, job.snippet) : null),
      job.link ? h("a", {
        class: "icon-btn job-open", href: job.link, target: "_blank", rel: "noopener noreferrer",
        "aria-label": `Open ${job.title || "job"} at ${job.company || "company"} in a new tab`,
        onclick: (e) => e.stopPropagation(),
      }, icon("open_in_new")) : h("span"));
    cb.addEventListener("change", () => {
      if (cb.checked) state.selected.add(idx); else state.selected.delete(idx);
      label.classList.toggle("is-selected", cb.checked);
      updatePickerCount();
    });
    return h("li", null, label);
  }

  function updatePickerCount() {
    const n = state.selected.size, total = state.rawJobs.length;
    const cont = $("#pick-continue");
    if (!cont) return;
    cont.disabled = n === 0 || !!state.busy;
    cont.textContent = n ? `Continue with ${n} ${n === 1 ? "job" : "jobs"}` : "Select jobs to continue";
    $("#pick-count").textContent = `${n} of ${total} selected`;
    $("#pick-all").textContent = n === total ? "Clear selection" : "Select all";
  }

  function renderPicker() {
    const jobs = state.rawJobs;
    if (!jobs.length) {
      return h("section", { class: "block" },
        h("div", { class: "empty" },
          h("p", null, "No jobs came back for that search. Try a broader title, another location or a longer time range."),
          h("button", { class: "btn btn-outline", type: "button", onclick: cancelPipeline }, "Start a new search")));
    }
    const all = h("button", { class: "btn btn-text-only", id: "pick-all", type: "button" }, "Select all");
    all.addEventListener("click", () => {
      state.selected = state.selected.size === jobs.length ? new Set() : new Set(jobs.map((_, i) => i));
      renderChat({ keepScroll: true });
    });
    const block = h("section", { class: "block", "aria-labelledby": "pick-title" },
      h("div", { class: "block-head" },
        h("h2", { id: "pick-title" }, `I found ${jobs.length} ${jobs.length === 1 ? "job" : "jobs"}. Pick the ones to apply for.`),
        h("p", null, "Your agents will score each one against your CV and draft a cover letter.")),
      h("ul", { class: "job-list" }, jobs.map(jobRow)),
      h("div", { class: "block-actions" },
        all,
        h("span", { class: "sel-count num", id: "pick-count" }),
        h("span", { class: "gap" }),
        h("button", { class: "btn btn-text-only", type: "button", onclick: cancelPipeline }, "Cancel"),
        h("button", { class: "btn btn-primary", id: "pick-continue", type: "button", onclick: submitSelection })));
    queueMicrotask(updatePickerCount);
    return block;
  }

  function matchClass(score) {
    const n = parseFloat(score);
    if (isNaN(n)) return "low";
    return n >= 75 ? "high" : n >= 50 ? "mid" : "low";
  }

  function renderSignInGate(missing) {
    const names = missing.map((b) => b.name).join(" and ");
    return h("div", { class: "signin-gate", role: "region", "aria-labelledby": "gate-title" },
      h("div", { class: "signin-gate-head" },
        icon("lock"),
        h("div", null,
          h("h3", { id: "gate-title" }, `Sign in to ${names} first`),
          h("p", null, "The agent applies with your own account and never signs in for you. You only need to do this once."))),
      h("ul", { class: "boards" }, missing.map((b) => boardRow(b, () => renderChat({ keepScroll: true })))));
  }

  function renderReview() {
    const jobs = state.scoredJobs;
    const n = jobs.length;
    const live = canAutomate();
    if (live && state.boards === null) loadBoards().then(() => { if (state.pipeline === "paused_for_review") renderChat({ keepScroll: true }); });
    const missing = live && state.boards ? boardsMissing(jobs) : [];
    const blocked = live && (state.boards === null || missing.length > 0);
    return h("section", { class: "block", "aria-labelledby": "review-title" },
      h("div", { class: "block-head" },
        h("h2", { id: "review-title" }, `Review ${n} ${n === 1 ? "application" : "applications"} before I apply`),
        live
          ? h("p", null, "Check the match notes and the drafted materials. Nothing is submitted until you approve.")
          : h("p", null, "This demo runs auto-apply as a dry run: the agent plans each application and fills in the answers, but submits nothing.",
              state.config.demo_video_url ? [" ", h("a", { href: state.config.demo_video_url, target: "_blank", rel: "noopener noreferrer" }, "Watch the real thing")] : null)),
      n ? h("ul", { class: "score-list" }, jobs.map((j) => h("li", { class: "score" },
        logoEl(j.logo_url, j.company),
        h("div", { class: "job-main" },
          h("span", { class: "job-title" },
            j.link ? h("a", { href: j.link, target: "_blank", rel: "noopener noreferrer" }, j.title || "Untitled role") : (j.title || "Untitled role")),
          h("span", { class: "job-meta" }, h("span", null, j.company || "Unknown company")),
          j.details ? h("p", { class: "score-why" }, j.details) : null),
        j.match_score != null && j.match_score !== ""
          ? h("span", { class: `match num ${matchClass(j.match_score)}` }, `${String(j.match_score).replace(/%$/, "")}% match`)
          : null))) : null,
      state.assets ? h("details", { class: "assets" },
        h("summary", null, icon("description"), "Cover letters and resume bullets", icon("expand_more")),
        renderMarkdown(extractText(state.assets))) : null,
      missing.length ? renderSignInGate(missing) : null,
      h("div", { class: "block-actions" },
        h("span", { class: "gap" }),
        h("button", { class: "btn btn-text-only", type: "button", onclick: cancelPipeline }, "Don't apply"),
        h("button", { class: "btn btn-primary", type: "button", disabled: !!state.busy || !n || blocked, onclick: approve },
          icon(live ? "send" : "science"), live ? `Approve and apply${n > 1 ? ` to ${n}` : ""}` : "Run the dry run")));
  }

  function renderComposer() {
    const ta = h("textarea", {
      id: "prompt", rows: "1", placeholder: "Search for jobs or ask a question",
      "aria-label": "Message", disabled: !!state.busy,
    });
    const sendBtn = h("button", { class: "send", type: "submit", "aria-label": "Send", disabled: true }, icon("arrow_upward"));
    const sync = () => {
      ta.style.height = "auto";
      ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`;
      sendBtn.disabled = !ta.value.trim() || !!state.busy;
    };
    ta.addEventListener("input", sync);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    });
    const tf = TIME_FILTERS.find((t) => t.value === state.timeFilter) || TIME_FILTERS[1];
    const chip = h("button", { class: "chip", type: "button", "aria-haspopup": "menu", "aria-expanded": "false", "aria-label": `Job posting date: ${tf.label}` },
      icon("calendar_today"), tf.label, icon("arrow_drop_down"));
    chip.addEventListener("click", () => showMenu(chip, TIME_FILTERS.map((t) => ({
      label: t.label, checked: t.value === state.timeFilter,
      action: () => {
        state.timeFilter = t.value;
        store.set("jf-time", t.value);
        chip.replaceChildren(icon("calendar_today"), t.label, icon("arrow_drop_down"));
        chip.setAttribute("aria-label", `Job posting date: ${t.label}`);
        chip.focus();
      },
    })), "menu-up"));
    const form = h("form", { class: "composer" },
      ta,
      h("div", { class: "composer-row" },
        h("div", { class: "menu-anchor" }, chip),
        h("span", { class: "gap" }),
        sendBtn));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = ta.value.trim();
      if (!text || state.busy) return;
      send(text);
    });
    const runs = state.me && state.me.runs_left != null
      ? ` · ${state.me.runs_left} of ${state.me.runs_per_day} agent runs left today` : "";
    return h("div", { class: "composer-wrap" }, form,
      h("p", { class: "disclaimer", id: "disclaimer" }, `Job Finder can make mistakes. Check each listing before you apply.${runs}`));
  }

  function renderChat({ loading = false, keepScroll = false } = {}) {
    const v = view();
    const prevScroll = v.scrollTop;
    const focusedPrompt = document.activeElement?.id === "prompt";
    const draft = $("#prompt")?.value || "";
    const thread = h("div", { class: "thread", id: "thread", "aria-live": "polite", "aria-busy": String(!!state.busy || loading) });

    const title = state.sessions.find((s) => s.session_id === state.chatId)?.title || "New chat";
    document.title = `${title} · Job Finder`;
    const empty = !state.history.length && !state.pending && !loading;
    if (empty && state.pipeline === "idle") thread.append(renderGreeting());
    else thread.append(h("h1", { class: "sr-only" }, title));

    if (loading) {
      thread.append(h("div", { class: "msg msg-user" }, h("span", { class: "skeleton", style: "width:240px;height:46px;border-radius:24px" })));
      thread.append(h("div", { class: "msg msg-ai" }, logoMark(),
        h("div", { class: "body", style: "display:grid;gap:10px" },
          h("span", { class: "skeleton", style: "width:90%;height:16px" }),
          h("span", { class: "skeleton", style: "width:70%;height:16px" }),
          h("span", { class: "skeleton", style: "width:80%;height:16px" }))));
    }

    for (const m of state.history) thread.append(renderMessage(m));
    if (state.pending) thread.append(renderMessage({ role: "user", content: state.pending }));

    if (!state.busy) {
      if (state.pipeline === "paused_for_selection") thread.append(renderPicker());
      else if (state.pipeline === "paused_for_review") thread.append(renderReview());
    }

    if (state.busy) {
      // While auto-apply runs in Docker, offer the live view so CAPTCHAs can be solved there.
      const watch = state.viewerUrl && state.busy.startsWith("Applying")
        ? h("a", { href: state.viewerUrl, target: "jobfinder-browser", rel: "noopener" }, "Watch the browser")
        : null;
      const stop = state.applying
        ? h("button", { class: "btn btn-text-only", type: "button", disabled: state.stopping, onclick: stopApply },
          icon("stop_circle"), state.stopping ? "Stopping after this step…" : "Stop")
        : null;
      thread.append(h("div", { class: "thinking", role: "status" }, logoMark(),
        h("span", { class: "thinking-col" }, h("span", { class: "thinking-text" }, state.busy),
          state.applying ? h("span", { class: "thinking-sub", id: "apply-progress" }, state.progressText || "") : null),
        watch, stop));
      if (state.applying && state.needsYou) thread.append(renderNeedsYou(state.needsYou));
    }
    if (state.chatError) {
      thread.append(h("div", { class: "msg msg-ai is-error" }, logoMark(),
        h("div", { class: "body", style: "display:grid;gap:8px;justify-items:start" },
          h("p", { class: "err-line" }, icon("error"), state.chatError.message),
          state.chatError.retry ? h("button", { class: "btn btn-outline", type: "button", onclick: state.chatError.retry }, icon("refresh"), "Try again") : null)));
    }

    const composer = renderComposer();
    v.replaceChildren(h("section", { class: "chat" }, thread, composer));
    const ta = $("#prompt");
    if (draft && !state.busy) { ta.value = draft; ta.dispatchEvent(new Event("input")); }
    if (keepScroll) v.scrollTop = prevScroll;
    else v.scrollTop = v.scrollHeight;
    if (focusedPrompt || (!keepScroll && !state.busy && !isPhone())) ta.focus({ preventScroll: true });
  }

  async function ensureSession() {
    if (state.chatId) return state.chatId;
    const s = await api("POST", "/api/chat-sessions", { title: "New Chat" });
    state.chatId = s.session_id;
    state.sessions.unshift({ session_id: s.session_id, title: s.title, created_at: "" });
    history.replaceState(null, "", `#/chat/${s.session_id}`);
    renderChatList();
    return s.session_id;
  }

  async function refreshHistory() {
    const id = state.chatId;
    const data = await api("GET", `/api/chat-sessions/${id}/history`);
    if (state.chatId === id) applyHistory(data);
  }

  // Each agent call gets a ticket; switching chats issues a new one, so a late reply never lands in the wrong chat.
  let runTicket = 0;
  async function runAgent(label, fn, retry) {
    state.busy = label;
    state.chatError = null;
    renderChat();
    const ticket = ++runTicket;
    try {
      await fn();
    } catch (e) {
      if (e.status === 401) return;
      if (ticket === runTicket) {
        const message = e.status >= 500 ? `The agent ran into a problem and stopped. Server said: ${e.message}` : e.message;
        state.chatError = { message, retry };
      }
    } finally {
      if (ticket === runTicket) {
        state.busy = null;
        if (!state.chatError) state.pending = null; // keep the unanswered message on screen beside its error
        renderChat();
      }
    }
  }

  async function send(text) {
    state.pending = text;
    await runAgent("Searching and thinking…", async () => {
      const id = await ensureSession();
      try {
        await api("POST", "/api/job-finder/start", { session_id: id, query: text, time_filter: state.timeFilter });
        await refreshHistory();
      } finally {
        loadSessions(); // the backend renames a new chat after its first message, even when the agent then fails
        refreshMe();
      }
    }, () => send(text));
  }

  async function submitSelection() {
    const indices = [...state.selected].sort((a, b) => a - b);
    if (!indices.length) return;
    await runAgent(`Scoring ${indices.length} ${indices.length === 1 ? "job" : "jobs"} and drafting your application…`, async () => {
      const data = await api("POST", "/api/job-finder/select-jobs", { session_id: state.chatId, selected_indices: indices });
      await refreshHistory();
      if (data?.status === "paused_for_review") {
        state.pipeline = "paused_for_review";
        state.scoredJobs = data.scored_jobs || state.scoredJobs;
        state.assets = data.tailored_assets || state.assets;
      }
    }, submitSelection);
  }

  /** Applies a polled run status: the progress line, and the "Agent needs you" card when it changes
   *  (redrawn only then, so a half-typed answer isn't wiped by the next poll). */
  function followRun(task, redraw) {
    state.progressText = task.progress || "";
    const el = document.getElementById("apply-progress");
    if (el) el.textContent = state.progressText;
    const next = task.needs_you || null;
    if ((next?.id || null) !== (state.needsYou?.id || null)) {
      state.needsYou = next;
      redraw();
    }
  }

  function minutesLeft(seconds) {
    const m = Math.max(1, Math.round((seconds || 0) / 60));
    return `${m} ${m === 1 ? "minute" : "minutes"}`;
  }

  /** The "Agent needs you" card: a question, the review before submitting, or a CAPTCHA. */
  function renderNeedsYou(req) {
    const where = [req.job?.title, req.job?.company].filter(Boolean).join(" at ");
    const status = h("p", { class: "hint", role: "status" });
    const buttons = [];
    const send = async (action, answer, btn) => {
      buttons.forEach((b) => { b.disabled = true; });
      status.textContent = action === "write" ? "Writing your answer…" : "Sending…";
      try {
        await api("POST", "/api/job-finder/needs-you", { id: req.id, action, answer });
        status.textContent = action === "submit" ? "Submitting…" : action === "skip" ? "Skipping this job…" : "Thanks. The agent is carrying on.";
      } catch (e) {
        status.textContent = e.message;
        buttons.forEach((b) => { b.disabled = false; });
      }
    };
    const btn = (label, cls, action, getAnswer) => {
      const b = h("button", { class: `btn ${cls}`, type: "button" }, label);
      b.addEventListener("click", () => send(action, getAnswer ? getAnswer() : null, b));
      buttons.push(b);
      return b;
    };
    let body;
    if (req.kind === "question") {
      const writing = req.question_kind === "writing";
      const input = h(writing ? "textarea" : "input", { id: `ny-${req.id}`, rows: writing ? "5" : null, autocomplete: "off" });
      const answerBtn = btn("Answer", "btn-primary", "answer", () => input.value);
      input.addEventListener("keydown", (e) => { if (!writing && e.key === "Enter") { e.preventDefault(); answerBtn.click(); } });
      body = [
        h("label", { class: "ny-q", for: `ny-${req.id}` }, req.question),
        input,
        h("p", { class: "hint" }, writing
          ? "Answer it yourself, or let the agent write it from your profile and this job ad. Either way it's saved for this company in Profile → Application answers."
          : "The agent never guesses facts like this. Your answer is saved in Profile → Application answers for next time."),
        h("div", { class: "block-actions" }, h("span", { class: "gap" }),
          btn("Skip this job", "btn-text-only", "skip"),
          writing ? btn("Write it for me", "btn-outline", "write") : null,
          answerBtn),
      ];
      setTimeout(() => input.focus({ preventScroll: true }), 0);
    } else if (req.kind === "review") {
      body = [
        h("p", null, "Everything is filled in. Check it, then submit. Nothing is sent until you do."),
        req.screenshot ? h("img", { class: "ny-shot", src: req.screenshot, alt: `The filled-in application for ${where}` }) : null,
        req.answers?.length ? h("dl", { class: "ny-answers" }, req.answers.flatMap((a) => [
          h("dt", null, a.label, a.ai_written ? h("span", { class: "chip-ai", title: "Only you see this label. The employer just sees your answer." }, "AI-written") : null),
          h("dd", null, a.value)])) : null,
        h("div", { class: "block-actions" }, h("span", { class: "gap" }),
          btn("Don't submit", "btn-text-only", "skip"),
          btn("Submit application", "btn-primary", "submit")),
      ];
    } else {
      body = [
        h("p", null, req.message || "Solve the CAPTCHA in your browser window, then press Continue."),
        h("div", { class: "block-actions" },
          state.viewerUrl ? h("a", { class: "btn btn-outline", href: state.viewerUrl, target: "jobfinder-browser", rel: "noopener" }, "Open the browser") : null,
          h("span", { class: "gap" }),
          btn("Skip this job", "btn-text-only", "skip"),
          btn("Continue", "btn-primary", "continue")),
      ];
    }
    return h("section", { class: "block needs-you", "aria-labelledby": `ny-title-${req.id}` },
      h("div", { class: "block-head" },
        h("h2", { id: `ny-title-${req.id}` }, icon("front_hand"), "Agent needs you"),
        h("p", null, `${where}. If nobody answers within ${minutesLeft(req.seconds_left)}, this job is skipped and marked "Needs your input" so you can retry it later.`)),
      ...body, status);
  }

  /** The Stop button: the agent finishes its current step, then stops. */
  async function stopApply() {
    state.stopping = true;
    renderChat({ keepScroll: true });
    try {
      await api("POST", "/api/job-finder/apply-stop");
    } catch (e) {
      state.stopping = false;
      toast(e.message);
      renderChat({ keepScroll: true });
    }
  }

  async function approve() {
    const jobs = state.scoredJobs;
    const live = canAutomate();
    const label = live
      ? `Applying to ${jobs.length} ${jobs.length === 1 ? "job" : "jobs"}. This can take a few minutes…`
      : `Planning ${jobs.length} ${jobs.length === 1 ? "application" : "applications"} (dry run)…`;
    await runAgent(label, async () => {
      const chatId = state.chatId;
      let outcome = null;
      try {
        const r = await api("POST", "/api/job-finder/resume", { session_id: chatId, feedback: "approve", jobs });
        // Real auto-apply runs in the background (it takes minutes): wait for it here.
        if (r?.status === "running") {
          state.applying = true;
          state.stopping = false;
          renderChat({ keepScroll: true });
          try {
            for (;;) {
              await sleep(3000);
              const task = await api("GET", `/api/job-finder/apply-status/${encodeURIComponent(chatId)}`);
              if (task.state === "error") throw new ApiError(task.error || "Auto-apply stopped unexpectedly.", 500);
              if (task.state !== "running") { outcome = task.result; break; }
              followRun(task, () => renderChat({ keepScroll: true }));
            }
          } finally {
            state.applying = false;
            state.stopping = false;
            state.needsYou = null;
            state.progressText = "";
          }
        }
      } catch (e) {
        // The server refuses until the user has signed in to each board; show the sign-in step instead.
        if (e.status === 409 && e.detail?.boards) { await loadBoards(); toast(e.message); return; }
        throw e;
      }
      await refreshHistory();
      if (live) loadBoards(); // an expired session is marked signed-out by the agent
      state.pipeline = "idle";
      await loadAppsCount();
      refreshMe();
      if (!live) toast("Dry run finished. Nothing was submitted.");
      else if (outcome) {
        // Say plainly when something was skipped; the details are in the chat message.
        const notes = [`${outcome.submitted} of ${outcome.total} submitted`];
        if (outcome.already_applied) notes.push(`${outcome.already_applied} skipped (already applied)`);
        if (outcome.stopped === "stopped") notes.push("stopped by you");
        else if (outcome.stopped === "paused_by_owner") notes.push("paused by the site owner");
        else if (outcome.stopped === "ai_unavailable") notes.push("AI service unavailable");
        toast(notes.join(" · "));
      }
    }, approve);
  }

  function cancelPipeline() {
    state.pipeline = "idle";
    state.selected = new Set();
    renderChat();
  }

  // ============================================================
  // Profile
  // ============================================================
  const PROFILE_FIELDS = [
    ["full_name", "your name"], ["email", "email"], ["university", "university"], ["degree", "degree"],
    ["gpa", "GPA"], ["skills", "skills"], ["work_experience", "experience"], ["cv_filename", "CV"],
    ["preferred_job_titles", "roles you want"], ["preferred_locations", "locations"],
  ];

  function field(id, label, value, opts = {}) {
    const { type = "text", placeholder, textarea, hint, ...rest } = opts;
    const attrs = { id, name: id, placeholder, "aria-describedby": hint ? `${id}-hint` : null, ...rest };
    const input = textarea
      ? h("textarea", { ...attrs, rows: textarea }, value ?? "")
      : h("input", { ...attrs, type, value: value ?? "" });
    return h("div", { class: "field" },
      h("label", { for: id }, label),
      input,
      hint ? h("p", { class: "hint", id: `${id}-hint` }, hint) : null);
  }

  function section(title, desc, ...content) {
    return h("section", { class: "setting", "aria-labelledby": `sec-${title.replace(/\W+/g, "-")}` },
      h("div", { class: "setting-label" }, h("h2", { id: `sec-${title.replace(/\W+/g, "-")}` }, title), h("p", null, desc)),
      h("div", { class: "setting-panel" }, ...content));
  }

  function renderProgress(p) {
    const filled = PROFILE_FIELDS.filter(([k]) => p[k]).length;
    const missing = PROFILE_FIELDS.filter(([k]) => !p[k]).map(([, l]) => l);
    const pct = Math.round((filled / PROFILE_FIELDS.length) * 100);
    return h("div", { class: "progress", id: "progress" },
      h("div", { class: "progress-row" },
        h("strong", null, "Profile strength"),
        h("span", { class: "num" }, `${filled} of ${PROFILE_FIELDS.length} filled`)),
      h("div", { class: "bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct), "aria-label": "Profile strength" },
        h("span", { style: `width:${pct}%` })),
      h("p", { class: "progress-missing" }, missing.length ? `Still missing: ${missing.join(", ")}.` : "Complete. Your agents have everything they need."));
  }

  async function renderProfile() {
    const v = view();
    v.replaceChildren(h("div", { class: "page" },
      h("header", { class: "page-head" }, h("div", null, h("h1", null, "Profile"), h("p", null, "Your agents use this to choose, score and tailor applications."))),
      h("div", { class: "progress" }, h("span", { class: "skeleton", style: "width:40%;height:16px" }), h("span", { class: "skeleton", style: "height:6px" }))));
    v.scrollTop = 0;

    let p;
    try { p = await api("GET", "/api/profile"); state.profile = p; renderAvatar(); }
    catch (e) {
      if (e.status === 401) return;
      v.querySelector(".progress").replaceWith(h("div", { class: "inline-error" }, icon("error"),
        h("span", null, `Couldn't load your profile. ${e.message}`), h("span", { class: "gap" }),
        h("button", { class: "btn btn-text-only", type: "button", onclick: renderProfile }, "Try again")));
      return;
    }
    if (route().name !== "profile") return;

    const form = h("form", { class: "settings", id: "profile-form", novalidate: true },
      section("About you", "How employers will reach you.",
        field("full_name", "Full name", p.full_name, { autocomplete: "name" }),
        h("div", { class: "grid-2" },
          field("email", "Email", p.email, { type: "email", autocomplete: "email" }),
          field("phone", "Phone", p.phone, { type: "tel", autocomplete: "tel", placeholder: "+66 81 234 5678" }))),
      section("Education", "Used to match graduate and entry-level roles.",
        field("university", "University", p.university, { placeholder: "Chulalongkorn University" }),
        field("degree", "Degree", p.degree, { placeholder: "B.Sc. Computer Science" }),
        h("div", { class: "grid-2" },
          field("gpa", "GPA", p.gpa, { type: "number", min: "0", max: "4", step: "0.01", inputmode: "decimal", hint: "Out of 4.00. Leave empty to skip." }),
          field("graduation_year", "Graduation year", p.graduation_year, { type: "number", min: "2000", max: "2035", step: "1", inputmode: "numeric" }))),
      section("Skills and experience", "The scoring agent compares these with each job description.",
        field("skills", "Skills", p.skills, { textarea: 3, placeholder: "Python, SQL, PyTorch, LangChain, Docker", hint: "Separate skills with commas." }),
        field("work_experience", "Experience", p.work_experience, { textarea: 5, placeholder: "Internships, jobs and projects, with what you did and the result." })),
      section("Links", "Added to applications that ask for them.",
        h("div", { class: "grid-2" },
          field("linkedin_url", "LinkedIn", p.linkedin_url, { type: "url", placeholder: "https://linkedin.com/in/you" }),
          field("github_url", "GitHub", p.github_url, { type: "url", placeholder: "https://github.com/you" }))),
      section("What you're looking for", "Your agents search for these when you don't say otherwise.",
        field("preferred_job_titles", "Roles", p.preferred_job_titles, { placeholder: "Data Scientist, ML Engineer", hint: "Separate roles with commas." }),
        field("preferred_locations", "Locations", p.preferred_locations, { placeholder: "Bangkok, Remote", hint: "Separate locations with commas." })),
      h("div", { class: "save-bar" },
        h("span", { class: "save-state", id: "save-state", role: "status" }),
        h("button", { class: "btn btn-primary", type: "submit", id: "save-btn" }, "Save changes")));

    form.addEventListener("input", () => { $("#save-state").className = "save-state"; $("#save-state").textContent = "Unsaved changes"; });
    form.addEventListener("submit", saveProfile);

    v.replaceChildren(h("div", { class: "page" },
      h("header", { class: "page-head" }, h("div", null, h("h1", null, "Profile"), h("p", null, "Your agents use this to choose, score and tailor applications."))),
      renderProgress(p),
      h("div", { class: "settings" }, renderCvSection(p), canAutomate() ? renderBoardsSection() : renderLockedBoardsSection(),
        state.me?.is_guest ? null : renderAnswersSection()),
      form,
      state.me?.is_owner ? h("div", { class: "settings" }, renderOwnerSection()) : null,
      h("div", { class: "settings" }, renderDangerSection())));
  }

  /** Answers the agent saved from you (expected salary, "why us" texts), to view, edit or delete. */
  function renderAnswersSection() {
    const list = h("ul", { class: "answers" }, h("li", null, h("span", { class: "skeleton", style: "width:50%;height:16px" })));
    const draw = (rows) => {
      if (!rows.length) {
        list.replaceChildren(h("li", { class: "hint" }, "None yet. When the agent needs something that isn't in your profile, it asks you, and your answer is kept here."));
        return;
      }
      list.replaceChildren(...rows.map((r) => {
        const area = h("textarea", { rows: r.kind === "writing" ? "4" : "1", "aria-label": `Answer to: ${r.question}` }, r.answer);
        area.value = r.answer;
        const save = h("button", { class: "btn btn-outline btn-sm", type: "button", disabled: true }, "Save");
        area.addEventListener("input", () => { save.disabled = area.value.trim() === r.answer; });
        save.addEventListener("click", async () => {
          save.disabled = true;
          try { await api("PUT", `/api/answers/${r.id}`, { answer: area.value }); r.answer = area.value.trim(); r.ai_written = false; toast("Answer saved"); load(); }
          catch (e) { toast(e.message); save.disabled = false; }
        });
        const del = h("button", { class: "icon-btn", type: "button", "aria-label": `Delete the answer to: ${r.question}` }, icon("delete"));
        del.addEventListener("click", async () => {
          try { await api("DELETE", `/api/answers/${r.id}`); toast("Answer deleted"); load(); } catch (e) { toast(e.message); }
        });
        return h("li", { class: "answer" },
          h("div", { class: "answer-head" },
            h("span", { class: "answer-q" }, r.question),
            r.company ? h("span", { class: "chip" }, `Only for ${r.company}`) : null,
            r.ai_written ? h("span", { class: "chip-ai", title: "Only you see this label." }, "AI-written") : null,
            h("span", { class: "gap" }), del),
          area, h("div", { class: "answer-actions" }, save));
      }));
    };
    const load = () => api("GET", "/api/answers").then(draw).catch((e) => list.replaceChildren(h("li", { class: "hint" }, e.message)));
    load();
    return h("section", { class: "setting", "aria-labelledby": "sec-answers" },
      h("div", { class: "setting-label" },
        h("h2", { id: "sec-answers" }, "Application answers"),
        h("p", null, "What you told the agent while it applied. It reuses these instead of asking again, and never makes facts up. Deleted with your account.")),
      h("div", { class: "setting-panel" }, list));
  }

  /** Only for the site owner: the off switch for real auto-apply on the public site. */
  function renderOwnerSection() {
    const status = h("p", { class: "hint", role: "status" }, "Loading…");
    const btn = h("button", { class: "btn btn-outline", type: "button", disabled: true }, "…");
    let paused = false;
    const draw = (s) => {
      paused = !!s.paused;
      status.textContent = !s.applies
        ? "This build is local, so the switch has no effect here. It applies on the public site."
        : paused ? "Paused: everyone gets the dry run. Runs that were going stopped at their next step."
          : "On: signed-in users can auto-apply for real.";
      btn.textContent = paused ? "Turn real auto-apply back on" : "Pause real auto-apply for everyone";
      btn.className = `btn ${paused ? "btn-primary" : "btn-danger"}`;
      btn.disabled = false;
    };
    api("GET", "/api/admin/auto-apply").then(draw).catch((e) => { status.textContent = e.message; });
    btn.addEventListener("click", async () => {
      if (!paused) {
        const ok = await confirmDialog("Pause real auto-apply?",
          "Everyone gets the dry run until you turn it back on. Runs that are going stop after their current step.", "Pause it");
        if (!ok) return;
      }
      btn.disabled = true;
      try {
        draw(await api("PUT", "/api/admin/auto-apply", { paused: !paused }));
      } catch (e) {
        status.textContent = e.message;
        btn.disabled = false;
      }
    });
    const stats = h("div", { class: "owner-stats" }, h("span", { class: "skeleton", style: "width:50%;height:16px" }));
    const pct = (r) => (r == null ? "–" : `${Math.round(r * 100)}%`);
    const NAMES = { unconfirmed: "Unconfirmed", stuck: "Stuck", stuck_looping: "Stuck (looping)", error: "Error",
      max_steps_reached: "Ran out of steps", ai_unavailable: "AI unavailable", needs_input: "Needed the user",
      captcha_timeout: "CAPTCHA not solved", login_required: "Sign-in needed", skipped_by_user: "Skipped by user",
      not_started: "Not started", stopped: "Stopped", paused_by_owner: "Paused by you", completed: "Completed" };
    api("GET", "/api/admin/stats").then((d) => {
      if (!d.runs) { stats.replaceChildren(h("p", { class: "hint" }, "No real auto-apply runs in the last 14 days.")); return; }
      const table = (head, rows) => h("table", { class: "stats-table" },
        h("thead", null, h("tr", null, head.map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", null, rows.map((r) => h("tr", null, r.map((c) => h("td", null, c))))));
      stats.replaceChildren(
        h("p", { class: "stats-head num" }, `Last ${d.days} days: ${d.runs} runs, ${d.jobs} jobs, ${d.submitted} submitted · success rate ${pct(d.success_rate)} · ${d.model_calls} model calls`),
        h("h3", null, "Per day"),
        table(["Day", "Runs", "Jobs", "Success", "Model calls"], d.per_day.map((x) => [x.day, x.runs, x.jobs, pct(x.success_rate), x.model_calls])),
        d.not_submitted.length ? [h("h3", null, "Why jobs didn't go through"),
          table(["Reason", "Jobs"], d.not_submitted.map(([k, n]) => [NAMES[k] || k, n]))] : null,
        h("h3", null, "By model and prompt version"),
        table(["Version", "Jobs", "Success"], d.by_version.map((x) => [x.version, x.jobs, pct(x.success_rate)])),
        h("p", { class: "hint" }, "Success rate counts only jobs the agent really tried. Sentry warns you if it drops sharply."));
    }).catch((e) => stats.replaceChildren(h("p", { class: "hint" }, e.message)));
    return h("section", { class: "setting", "aria-labelledby": "sec-owner" },
      h("div", { class: "setting-label" },
        h("h2", { id: "sec-owner" }, "Site owner"),
        h("p", null, "Only you see this. The off switch stops real auto-apply on the public site at once, without a redeploy.")),
      h("div", { class: "setting-panel" }, btn, status, stats));
  }

  function renderBoardsSection() {
    const list = h("ul", { class: "boards" }, h("li", { class: "board-row" }, h("span", { class: "skeleton", style: "width:40%;height:16px" })));
    const draw = () => list.replaceChildren(...(state.boards || []).map((b) => boardRow(b, draw)));
    loadBoards().then(draw);
    return h("section", { class: "setting", "aria-labelledby": "sec-boards" },
      h("div", { class: "setting-label" },
        h("h2", { id: "sec-boards" }, "Job board sign-in"),
        h("p", null, state.viewerUrl
          ? "Sign in once on each site you want to auto-apply on. The agent uses these sessions and never logs in for you. The site opens in a private browser view that only you can see."
          : "Sign in once on each site you want to auto-apply on. The agent uses these sessions and never logs in for you. The window opens on the computer running Job Finder.")),
      h("div", { class: "setting-panel" }, list));
  }

  /** Without the browser build (or as a guest on the public site), job-board sign-in is shown but locked (the API refuses it too). */
  function renderLockedBoardsSection() {
    const boards = ["LinkedIn", "JobsDB", "JobBKK", "JobTopGun"];
    const video = state.config.demo_video_url;
    if (state.config.automation && state.config.automation_paused) {
      return h("section", { class: "setting", "aria-labelledby": "sec-boards" },
        h("div", { class: "setting-label" },
          h("h2", { id: "sec-boards" }, "Job board sign-in"),
          h("p", null, "Real auto-apply is paused by the site owner right now. Everything else works, and auto-apply runs as a dry run until it's back.")),
        h("div", { class: "setting-panel" },
          h("ul", { class: "boards boards-locked" }, boards.map((name) =>
            h("li", { class: "board-row" },
              h("div", { class: "board-main" },
                h("span", { class: "board-name" }, name),
                h("span", { class: "board-state" }, icon("pause_circle"), "Paused")),
              h("button", { class: "btn btn-outline", type: "button", disabled: true, "aria-disabled": "true" }, `Sign in to ${name}`))))));
    }
    if (state.config.automation) {
      return h("section", { class: "setting", "aria-labelledby": "sec-boards" },
        h("div", { class: "setting-label" },
          h("h2", { id: "sec-boards" }, "Job board sign-in"),
          h("p", null, "Real auto-apply needs your own account. Guests can try everything else, and auto-apply runs as a dry run.")),
        h("div", { class: "setting-panel" },
          h("ul", { class: "boards boards-locked" }, boards.map((name) =>
            h("li", { class: "board-row" },
              h("div", { class: "board-main" },
                h("span", { class: "board-name" }, name),
                h("span", { class: "board-state" }, icon("lock"), "Needs an account")),
              h("button", { class: "btn btn-outline", type: "button", disabled: true, "aria-disabled": "true" }, `Sign in to ${name}`))))));
    }
    return h("section", { class: "setting", "aria-labelledby": "sec-boards" },
      h("div", { class: "setting-label" },
        h("h2", { id: "sec-boards" }, "Job board sign-in"),
        h("p", null, "Real auto-apply isn't available right now: it runs while the owner's auto-apply computer is online (or in the local build), where you sign in once on each board and the agent applies with those sessions. Until then, auto-apply runs as a dry run.",
          video ? [" ", h("a", { href: video, target: "_blank", rel: "noopener noreferrer" }, "Watch it apply for real")] : null)),
      h("div", { class: "setting-panel" },
        h("ul", { class: "boards boards-locked" }, boards.map((name) =>
          h("li", { class: "board-row" },
            h("div", { class: "board-main" },
              h("span", { class: "board-name" }, name),
              h("span", { class: "board-state" }, icon("lock"), "Not available right now")),
            h("button", { class: "btn btn-outline", type: "button", disabled: true, "aria-disabled": "true" }, `Sign in to ${name}`))))));
  }

  function renderDangerSection() {
    const guest = !!state.me?.is_guest;
    const status = h("p", { class: "hint", role: "status" });
    const pw = guest ? null : h("input", { type: "password", id: "delete-pw", autocomplete: "current-password", "aria-describedby": "delete-hint" });
    const btn = h("button", { class: "btn btn-danger", type: "button" }, "Delete my account");
    btn.addEventListener("click", async () => {
      if (pw && !pw.value) { status.textContent = "Enter your password to confirm."; pw.focus(); return; }
      const ok = await confirmDialog("Delete your account?",
        "Your profile, CV, chats and logged applications are deleted for good. This can't be undone.", "Delete everything");
      if (!ok) return;
      btn.disabled = true;
      try {
        await api("DELETE", "/api/account", { password: pw ? pw.value : null });
        signOut(null, { notice: "Your account and all its data were deleted." });
      } catch (e) {
        status.textContent = e.message;
        btn.disabled = false;
      }
    });
    return h("section", { class: "setting", "aria-labelledby": "sec-danger" },
      h("div", { class: "setting-label" },
        h("h2", { id: "sec-danger" }, "Your data"),
        h("p", null, guest
          ? "This guest account and everything in it are deleted automatically 24 hours after you started."
          : "CVs and chats are deleted automatically after 30 days. You can delete everything now.")),
      h("div", { class: "setting-panel" },
        pw ? h("div", { class: "field" }, h("label", { for: "delete-pw" }, "Password"), pw,
          h("p", { class: "hint", id: "delete-hint" }, "Needed to confirm it's you.")) : null,
        btn, status));
  }

  async function saveProfile(e) {
    e.preventDefault();
    const f = e.currentTarget;
    const val = (k) => f.elements[k].value.trim() || null;
    const gpaRaw = val("gpa");
    const gpa = gpaRaw == null ? null : Number(gpaRaw);
    if (gpa != null && (isNaN(gpa) || gpa < 0 || gpa > 4)) {
      f.elements.gpa.setAttribute("aria-invalid", "true");
      f.elements.gpa.focus();
      $("#save-state").textContent = "GPA must be between 0.00 and 4.00.";
      return;
    }
    f.elements.gpa.removeAttribute("aria-invalid");
    const year = val("graduation_year");
    const payload = {
      full_name: val("full_name"), email: val("email"), phone: val("phone"),
      university: val("university"), degree: val("degree"),
      gpa: gpa || null, graduation_year: year ? parseInt(year, 10) : null,
      skills: val("skills"), work_experience: val("work_experience"),
      linkedin_url: val("linkedin_url"), github_url: val("github_url"),
      preferred_job_titles: val("preferred_job_titles"), preferred_locations: val("preferred_locations"),
    };
    const btn = $("#save-btn"), st = $("#save-state");
    btn.disabled = true;
    st.className = "save-state";
    st.textContent = "Saving…";
    try {
      await api("PUT", "/api/profile", payload);
      Object.assign(state.profile, payload);
      renderAvatar();
      $("#progress").replaceWith(renderProgress(state.profile));
      st.className = "save-state ok";
      st.replaceChildren(icon("check_circle"), "Saved");
    } catch (err) {
      st.textContent = `Couldn't save. ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  }

  function renderCvSection(p) {
    const wrap = h("div", { class: "setting-panel", id: "cv-panel" });
    const draw = () => {
      wrap.replaceChildren();
      const name = p.cv_filename;
      if (name) {
        wrap.append(h("div", { class: "cv-file" },
          icon(/\.docx$/i.test(name) ? "article" : "picture_as_pdf"),
          h("span", { class: "name", title: name }, name),
          h("button", {
            class: "btn btn-text-only", type: "button",
            onclick: async () => {
              const ok = await confirmDialog("Remove CV?", `${name} will be deleted and your agents will stop using it for matching.`, "Remove");
              if (!ok) return;
              try {
                await api("DELETE", "/api/profile/cv");
                p.cv_filename = null;
                draw();
                $("#progress").replaceWith(renderProgress(p));
                toast("CV removed");
              } catch (e) { toast(e.message); }
            },
          }, "Remove")));
      }
      const input = h("input", { type: "file", accept: ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document", id: "cv-input", "aria-describedby": "cv-hint" });
      const maxMb = state.config.max_cv_mb || 5;
      const status = h("p", { class: "hint", id: "cv-hint" }, `PDF or Word (.docx), up to ${maxMb} MB. Uploading replaces the current CV.`);
      const drop = h("label", { class: "drop", for: "cv-input" },
        icon("upload_file"),
        h("strong", null, name ? "Upload a new CV" : "Upload your CV"),
        h("span", null, "Drop a PDF or .docx here or click to choose one"),
        input);
      const upload = async (file) => {
        if (!file) return;
        if (!/\.(pdf|docx)$/i.test(file.name)) {
          status.textContent = "Choose a PDF or Word (.docx) file.";
          return;
        }
        if (file.size > maxMb * 1024 * 1024) {
          status.textContent = `That file is larger than ${maxMb} MB.`;
          return;
        }
        drop.style.pointerEvents = "none";
        status.textContent = `Uploading and reading ${file.name}…`;
        const fd = new FormData();
        fd.append("file", file, file.name);
        try {
          await api("POST", "/api/upload-resume", fd, { form: true });
          p.cv_filename = file.name;
          draw();
          $("#progress").replaceWith(renderProgress(p));
          toast("CV uploaded and processed");
        } catch (e) {
          status.textContent = `Upload failed. ${e.message}`;
          drop.style.pointerEvents = "";
        }
      };
      input.addEventListener("change", () => upload(input.files[0]));
      drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("is-over"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
      drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("is-over"); upload(e.dataTransfer.files[0]); });
      wrap.append(drop, status);
    };
    draw();
    return h("section", { class: "setting", "aria-labelledby": "sec-cv" },
      h("div", { class: "setting-label" }, h("h2", { id: "sec-cv" }, "CV"), h("p", null, "Read once and stored so your agents can quote your real experience.")),
      wrap);
  }

  // ============================================================
  // Applications
  // ============================================================
  let appsFilter = "All";

  function statusTone(s) {
    const v = String(s || "").toLowerCase();
    if (v === "offer") return "positive";
    if (v === "interviewed") return "info";
    if (v === "pending" || v.includes("manual") || v.includes("sign-in") || v.includes("needs your input") || v === "unconfirmed") return "warning";
    if (v === "rejected" || v.startsWith("failed")) return "negative";
    return "neutral";
  }

  function formatDate(ts) {
    if (!ts) return "";
    const d = new Date(ts.replace(" ", "T"));
    if (isNaN(d)) return ts;
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  }

  async function renderApplications() {
    const v = view();
    const head = (count) => h("header", { class: "page-head" },
      h("div", null, h("h1", null, "Applications"),
        h("p", { class: "num" }, !count ? "Every job you approved, and where it stands." : `${count} ${count === 1 ? "application" : "applications"}. Update the status as you hear back.`)),
      h("a", { class: "btn btn-outline", href: "#/chat" }, icon("travel_explore"), "Find more jobs"));
    v.replaceChildren(h("div", { class: "page" }, head(null),
      h("ul", { class: "apps" }, [0, 1, 2].map(() => h("li", { class: "app-row" },
        h("span", { class: "skeleton", style: "width:40px;height:40px;border-radius:10px" }),
        h("div", { class: "app-main" }, h("span", { class: "skeleton", style: "width:50%;height:16px" }), h("span", { class: "skeleton", style: "width:30%;height:13px;margin-top:6px" })),
        h("span", { class: "skeleton", style: "width:120px;height:34px;border-radius:999px" }), h("span"))))));
    v.scrollTop = 0;

    let apps;
    try { apps = await api("GET", "/api/applications"); }
    catch (e) {
      if (e.status === 401) return;
      v.querySelector(".apps").replaceWith(h("div", { class: "inline-error" }, icon("error"),
        h("span", null, `Couldn't load applications. ${e.message}`), h("span", { class: "gap" }),
        h("button", { class: "btn btn-text-only", type: "button", onclick: renderApplications }, "Try again")));
      return;
    }
    if (route().name !== "applications") return;
    drawApplications(apps, head);
  }

  /** Draws the list from data already loaded, so a status change or delete updates counts without a refetch. */
  function drawApplications(apps, head, focusId) {
    state.appsCount = apps.length;
    renderAppsCount();

    const redraw = (id) => drawApplications(apps, head, id);
    const page = h("div", { class: "page" }, head(apps.length));
    if (!apps.length) {
      page.append(h("div", { class: "empty" },
        h("p", null, "No applications yet. Search for jobs, pick the ones you like and approve them, and they'll be tracked here."),
        h("a", { class: "btn btn-primary", href: "#/chat" }, "Find jobs")));
      return view().replaceChildren(page);
    }

    const counts = { All: apps.length };
    for (const a of apps) counts[a.status] = (counts[a.status] || 0) + 1;
    if (!counts[appsFilter]) appsFilter = "All";
    const filters = h("div", { class: "filters", role: "group", "aria-label": "Filter by status" },
      Object.entries(counts).map(([name, n]) => h("button", {
        class: "filter", type: "button", id: `filter-${name.replace(/\W+/g, "-")}`, "aria-pressed": String(name === appsFilter),
        onclick: (e) => { appsFilter = name; redraw(e.currentTarget.id); },
      }, name, h("span", { class: "n" }, n))));

    const list = h("ul", { class: "apps" });
    for (const a of apps.filter((x) => appsFilter === "All" || x.status === appsFilter)) list.append(appRow(a, apps, redraw));
    page.append(filters, list);
    view().replaceChildren(page);
    if (focusId) document.getElementById(focusId)?.focus();
  }

  function appRow(a, all, redraw) {
    const opts = STATUS_OPTIONS.includes(a.status) ? STATUS_OPTIONS : [...STATUS_OPTIONS, a.status];
    const select = h("select", { id: `status-${a.id}`, class: `st-${statusTone(a.status)}`, "aria-label": `Status for ${a.job_title} at ${a.company}` },
      opts.map((o) => h("option", { value: o, selected: o === a.status }, o)));
    select.addEventListener("change", async () => {
      const prev = a.status, next = select.value;
      select.className = `st-${statusTone(next)}`;
      try {
        await api("PUT", `/api/applications/${a.id}/status`, { status: next });
        a.status = next;
        toast(`Marked as ${next}`);
        redraw(appsFilter === "All" ? select.id : "filter-All");
      } catch (e) {
        select.value = prev;
        select.className = `st-${statusTone(prev)}`;
        toast(`Couldn't update the status. ${e.message}`);
      }
    });

    const preview = extractText(a.assets_preview);
    const assetsId = `assets-${a.id}`;
    const assets = h("div", { class: "app-assets", id: assetsId, hidden: true }, preview ? renderMarkdown(preview) : null);
    const toggle = preview ? h("button", {
      class: "icon-btn", type: "button", "aria-expanded": "false", "aria-controls": assetsId,
      "aria-label": `Show the drafted materials for ${a.job_title}`,
    }, icon("description")) : null;
    toggle?.addEventListener("click", () => {
      const open = assets.hidden;
      assets.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
    });

    // The agent's step log and screenshots (real auto-apply), loaded when opened.
    const logId = `log-${a.id}`;
    const logBox = h("div", { class: "app-log", id: logId, hidden: true });
    const logBtn = a.has_log ? h("button", {
      class: "icon-btn", type: "button", "aria-expanded": "false", "aria-controls": logId,
      "aria-label": `Show what the agent did on ${a.job_title}`, title: "What the agent did",
    }, icon("list_alt")) : null;
    logBtn?.addEventListener("click", async () => {
      const open = logBox.hidden;
      logBox.hidden = !open;
      logBtn.setAttribute("aria-expanded", String(open));
      if (!open || logBox.dataset.loaded) return;
      logBox.replaceChildren(h("span", { class: "skeleton", style: "width:60%;height:14px" }));
      try {
        const d = await api("GET", `/api/applications/${a.id}/log`);
        logBox.dataset.loaded = "1";
        logBox.replaceChildren(...[
          d.screenshots.length ? h("div", { class: "app-shots" }, d.screenshots.map((sh) => h("figure", null,
            h("a", { href: `/api/applications/${a.id}/screenshots/${sh.n}`, target: "_blank", rel: "noopener" },
              h("img", { src: `/api/applications/${a.id}/screenshots/${sh.n}`, alt: `${sh.label}: ${a.job_title}`, loading: "lazy" })),
            h("figcaption", null, sh.label)))) : null,
          h("ol", { class: "app-steps" }, d.log.map((line) => h("li", null, line))),
          h("p", { class: "hint" }, "Screenshots are deleted after 30 days.")].filter(Boolean));
      } catch (e) { logBox.replaceChildren(h("p", { class: "hint" }, e.message)); }
    });

    const retryable = a.job_link && canAutomate() && RETRYABLE.has(a.status);
    const retryBox = h("div", { class: "app-retry" });
    if (a.open_questions?.length) retryBox.append(h("p", { class: "hint" }, `Needs: ${a.open_questions.join("; ")}`));
    const retryBtn = retryable ? h("button", { class: "btn btn-outline btn-sm", type: "button" }, icon("replay"), "Retry") : null;
    retryBtn?.addEventListener("click", async () => {
      retryBtn.disabled = true;
      const note = h("p", { class: "hint", role: "status" }, "Applying in your browser window…");
      retryBox.replaceChildren(note);
      try {
        await api("POST", `/api/applications/${a.id}/retry`);
        let shown = null;
        for (;;) {
          await sleep(3000);
          const t = await api("GET", `/api/applications/${a.id}/retry`);
          if (t.state === "error") throw new ApiError(t.error || "The retry stopped unexpectedly.", 500);
          if (t.state !== "running") { toast(t.result?.status ? `${a.job_title}: ${t.result.status}` : "Done"); break; }
          note.textContent = t.progress || "Applying in your browser window…";
          if ((t.needs_you?.id || null) !== (shown?.id || null)) {
            shown = t.needs_you || null;
            retryBox.querySelector(".needs-you")?.remove();
            if (shown) retryBox.append(renderNeedsYou(shown));
          }
        }
        renderApplications();
      } catch (e) {
        if (e.status === 409 && e.detail?.boards) { toast(e.message); location.hash = "#/profile"; return; }
        retryBox.replaceChildren(h("p", { class: "hint" }, e.message));
        retryBtn.disabled = false;
      }
    });
    if (retryBtn) retryBox.append(retryBtn);

    const del = h("button", { class: "icon-btn", type: "button", "aria-label": `Delete ${a.job_title} at ${a.company}` }, icon("delete"));
    del.addEventListener("click", async () => {
      const ok = await confirmDialog("Delete application?", `${a.job_title} at ${a.company} will be removed from your tracker. This doesn't withdraw it from the employer.`);
      if (!ok) return;
      try {
        await api("DELETE", `/api/applications/${a.id}`);
        all.splice(all.indexOf(a), 1);
        toast("Application deleted");
        redraw("filter-All");
      } catch (e) { toast(e.message); }
    });

    return h("li", null,
      h("div", { class: "app-row" },
        logoEl(a.logo_url, a.company),
        h("div", { class: "app-main" },
          h("span", { class: "app-title", title: a.job_title }, a.job_title),
          h("span", { class: "app-meta" }, [a.company, formatDate(a.timestamp)].filter(Boolean).join(" · "))),
        h("div", { class: "app-status" }, select, icon("expand_more")),
        h("div", { class: "app-actions" }, logBtn, toggle, del)),
      retryBox.childNodes.length ? retryBox : null,
      assets, logBox);
  }

  // ============================================================
  // Boot
  // ============================================================
  async function refreshMe() {
    try {
      state.me = await api("GET", "/api/me");
      const d = $("#disclaimer");
      if (d && state.me.runs_left != null) {
        d.textContent = `Job Finder can make mistakes. Check each listing before you apply. · ${state.me.runs_left} of ${state.me.runs_per_day} agent runs left today`;
      }
    } catch { /* keep what we have */ }
  }

  function renderGuestBanner() {
    const b = $("#guest-banner");
    if (!state.me?.is_guest) { b.hidden = true; return; }
    b.hidden = false;
    b.replaceChildren(icon("info"),
      h("span", null, "You're exploring a guest demo. Everything here is deleted after 24 hours."),
      h("button", { class: "btn-text", type: "button", onclick: () => signOut(null, { remote: true }) }, "Create your own account"));
  }

  function startApp() {
    $("#auth").hidden = true;
    $("#shell").hidden = false;
    renderAvatar();
    renderGuestBanner();
    state.viewerUrl = state.config.browser_view ? "/viewer.html" : null;
    Promise.all([loadProfile(), loadSessions(), loadAppsCount()]).then(() => {
      // Redraw the greeting with the user's name once the profile is in (new chat only).
      if (route().name === "chat" && !state.chatId && !state.busy && !state.pending) renderChat();
    });
    onRoute();
  }

  function boot() {
    // Auth view
    $("#auth-form").addEventListener("submit", onAuthSubmit);
    $("#auth-switch").addEventListener("click", () => { setAuthMode(authMode === "signin" ? "signup" : "signin"); $("#auth-user").focus(); });

    // Shell
    let theme = store.get("jf-theme") || "system";
    applyTheme(theme);
    $("#theme-toggle").addEventListener("click", () => {
      theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
      store.set("jf-theme", theme === "system" ? null : theme);
      applyTheme(theme);
    });
    const syncRailToggle = () => {
      const collapsed = document.documentElement.getAttribute("data-rail") === "collapsed";
      $("#rail-toggle").setAttribute("aria-expanded", String(!collapsed));
      $("#rail-toggle").setAttribute("aria-label", collapsed ? "Expand menu" : "Collapse menu");
    };
    syncRailToggle();
    $("#rail-toggle").addEventListener("click", () => {
      const collapsed = document.documentElement.getAttribute("data-rail") !== "collapsed";
      if (collapsed) document.documentElement.setAttribute("data-rail", "collapsed");
      else document.documentElement.removeAttribute("data-rail");
      store.set("jf-rail", collapsed ? "collapsed" : null);
      syncRailToggle();
    });
    $("#rail-open").addEventListener("click", () => openRail(true));
    $("#scrim").addEventListener("click", () => openRail(false));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#rail").classList.contains("is-open")) { openRail(false); $("#rail-open").focus(); } });
    $("#sign-out").addEventListener("click", () => signOut(null, { remote: true }));
    $("#guest-btn").addEventListener("click", startGuest);
    $("#new-chat").addEventListener("click", (e) => {
      // Clicking New chat while already on a new chat should still reset it.
      if (route().name === "chat" && !route().id) { e.preventDefault(); openChat(null); if (isPhone()) openRail(false); }
    });
    window.addEventListener("hashchange", () => { if (state.me) onRoute(); });

    loadAndStart();
  }

  // The free API host sleeps when idle and takes up to a minute to wake. Show that instead of a blank page.
  async function waitForServer() {
    const wake = $("#waking");
    const timer = setTimeout(() => { wake.hidden = false; }, 1200);
    const started = Date.now();
    try {
      for (;;) {
        try {
          const res = await fetch("/api/health", { cache: "no-store", credentials: "same-origin" });
          if (res.ok) return true;
        } catch { /* not up yet */ }
        if (Date.now() - started > 120000) return false;
        $("#waking-elapsed").textContent = `${Math.round((Date.now() - started) / 1000)} s`;
        await new Promise((r) => setTimeout(r, 2500));
      }
    } finally {
      clearTimeout(timer);
      wake.hidden = true;
    }
  }

  function initSentry(dsn, environment) {
    if (!dsn) return;
    const sc = document.createElement("script");
    sc.src = "https://browser.sentry-cdn.com/8.33.0/bundle.min.js";
    sc.crossOrigin = "anonymous";
    sc.onload = () => window.Sentry?.init({ dsn, environment, sendDefaultPii: false });
    document.head.append(sc);
  }

  async function loadAndStart() {
    if (!(await waitForServer())) {
      $("#auth").hidden = false;
      setAuthMode("signin");
      authError("The server didn't respond. Please refresh the page in a minute.");
      return;
    }
    try { state.config = (await api("GET", "/api/config")) || {}; } catch { state.config = {}; }
    initSentry(state.config.sentry_dsn, state.config.environment);
    try {
      signedIn(await api("GET", "/api/me"));
    } catch {
      $("#auth").hidden = false;
      setAuthMode("signin");
      turnstile.mount(state.config.turnstile_site_key);
      $("#auth-user").focus();
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
