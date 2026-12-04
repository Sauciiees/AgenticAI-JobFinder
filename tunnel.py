"""Public auto-apply: tells the public site where this computer is.

docker-compose.public.yml runs a Cloudflare quick tunnel next to this server. Its https address
changes on every start, so a background thread reads it from cloudflared's metrics endpoint and
stores it in the shared database (app_settings.automation_origin). The API on Render hands it to
the web app's Worker (GET /internal/automation-origin), which then sends sign-in, auto-apply and
the browser view here while this computer answers.
"""

from __future__ import annotations

import re
import threading
import time
import traceback

import httpx

import config

SETTING_KEY = "automation_origin"
TUNNEL_HOST = re.compile(r"^[a-z0-9-]+\.trycloudflare\.com$")
CHECK_EVERY_S = 30
REWRITE_EVERY_S = 6 * 3600  # refresh the row now and then, in case it was cleared


def quick_tunnel_origin(metrics_url: str) -> str | None:
    """The quick tunnel's https address from cloudflared's metrics server, once it's up."""
    try:
        res = httpx.get(metrics_url.rstrip("/") + "/quicktunnel", timeout=5)
        host = (res.json() or {}).get("hostname", "") if res.status_code == 200 else ""
    except (httpx.HTTPError, ValueError):
        return None
    host = str(host).strip().lower()
    return f"https://{host}" if TUNNEL_HOST.match(host) else None


def store_origin(origin: str) -> None:
    from database import SessionLocal, utcnow
    from models import AppSetting

    with SessionLocal() as db:
        row = db.get(AppSetting, SETTING_KEY)
        if row is None:
            db.add(AppSetting(key=SETTING_KEY, value=origin, updated_at=utcnow()))
        else:
            row.value = origin
            row.updated_at = utcnow()
        db.commit()


def read_origin() -> str | None:
    from database import SessionLocal
    from models import AppSetting

    with SessionLocal() as db:
        row = db.get(AppSetting, SETTING_KEY)
        return row.value if row else None


def _loop() -> None:
    last, written_at = None, 0.0
    while True:
        try:
            origin = quick_tunnel_origin(config.TUNNEL_METRICS_URL)
            if origin and (origin != last or time.time() - written_at > REWRITE_EVERY_S):
                store_origin(origin)
                print(f"Public auto-apply: registered {origin}")
                last, written_at = origin, time.time()
        except Exception:
            print("Tunnel registration failed:\n" + traceback.format_exc())
        time.sleep(CHECK_EVERY_S)


def start_registration() -> None:
    """Starts the registration thread when this server runs behind a quick tunnel."""
    if config.TUNNEL_METRICS_URL and config.ENABLE_BROWSER_AUTOMATION:
        threading.Thread(target=_loop, name="tunnel-registration", daemon=True).start()
