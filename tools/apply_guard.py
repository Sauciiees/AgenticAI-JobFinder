"""
Rule guard for the auto-apply agent
===================================
Sits between the vision model and the browser. Every action the model picks is checked here
before it runs, and the browser itself refuses to go where an application never needs to:

- payment pages (fake job ads sometimes ask for a "registration fee")
- downloads (the agent only ever uploads the applicant's CV)
- links that leave the browser (mailto:, tel:, app links)

A refused action isn't run; the model is told why and picks something else. Rules here are plain
code, so a page that talks the model into something still can't make it happen.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

POINT_SCALE = 1000
MAX_VALUE_CHARS = 2000

ACTIONS = {"click", "type", "select", "upload", "scroll_down", "scroll_up",
           "captcha", "login_required", "done", "stuck", "ask_user", "ready_to_submit"}
POINTED = {"click", "type", "select", "upload", "ready_to_submit"}

# Hosts that only take payments. Matched on the host and its subdomains.
PAYMENT_HOSTS = (
    "paypal.com", "paypal.me", "checkout.stripe.com", "buy.stripe.com", "pay.google.com",
    "squareup.com", "square.link", "checkout.square.site", "paddle.com", "2checkout.com",
    "omise.co", "2c2p.com", "payoneer.com", "wise.com", "westernunion.com", "moneygram.com",
    "venmo.com", "cash.app", "skrill.com", "payu.com", "razorpay.com", "checkout.com",
)
PAYMENT_PATH = re.compile(r"/(checkout|payment|payments|pay|billing|purchase|cart)(/|$|\?)", re.I)
WEB_SCHEMES = {"http", "https"}
INTERNAL_SCHEMES = {"about", "blob", "data"}  # pages the browser makes itself; never leave the browser

# Clicks on these are refused: an application never asks for money.
PAYMENT_WORDS = re.compile(
    r"\b(pay( now)?|payment|checkout|purchase|buy( now)?|add to cart|credit card|debit card|"
    r"card number|cvv|cvc|registration fee|application fee|processing fee|deposit|top ?up|wire transfer)\b", re.I)
# The final submit: with the review step on, clicking it directly is refused ("ready_to_submit" instead).
SUBMIT_WORDS = re.compile(r"\b(submit|send)( (my|your|the))?( application| applications| cv| resume)?\b|"
                          r"\b(finish|complete) (my |your |the )?application\b|ส่งใบสมัคร|ยืนยันการสมัคร", re.I)
# Typing into these is refused too.
CARD_FIELDS = re.compile(r"\b(card number|credit card|debit card|cvv|cvc|expiry date|security code|iban|"
                         r"bank account|routing number|swift)\b", re.I)


def blocked_url(url: str) -> str:
    """Why the browser may not go to this URL, or "" when it may."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return "That link is malformed."
    scheme = parts.scheme.lower()
    if scheme in INTERNAL_SCHEMES or not scheme:
        return ""
    if scheme not in WEB_SCHEMES:
        return f"Links that open outside the browser ({scheme}:) are not allowed."
    host = (parts.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in PAYMENT_HOSTS) or PAYMENT_PATH.search(parts.path or "/"):
        return "That leads to a payment page. Job applications never need a payment, so it's not allowed."
    return ""


def check_action(action: dict, review_before_submit: bool = False) -> str:
    """Why this action may not run, or "" when it may. The model is shown the reason."""
    kind = action.get("action")
    if kind not in ACTIONS:
        return f"Unknown action {kind!r}. Use one of: {', '.join(sorted(ACTIONS))}."
    if kind in POINTED:
        point = action.get("point")
        if not (isinstance(point, (list, tuple)) and len(point) == 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point)):
            return f'"{kind}" needs "point": [y, x] with two numbers.'
        if not all(0 <= v <= POINT_SCALE for v in point):
            return f'"point" must be inside the screenshot: both numbers between 0 and {POINT_SCALE}.'
    value = action.get("value")
    if value is not None and len(str(value)) > MAX_VALUE_CHARS:
        return f'"value" is too long (over {MAX_VALUE_CHARS} characters).'
    if kind in ("type", "select") and not str(value or "").strip():
        return f'"{kind}" needs a "value".'
    target = str(action.get("target") or "")
    if kind == "click" and PAYMENT_WORDS.search(target):
        return "Payments are not allowed: job applications never ask for money. If this is the only way on, use \"stuck\"."
    if kind == "click" and review_before_submit and SUBMIT_WORDS.search(target):
        return ("Don't click the final submit button yourself: respond \"ready_to_submit\" with its point, and the "
                "applicant reviews the application first.")
    if kind == "ask_user" and not str(action.get("question") or "").strip():
        return '"ask_user" needs a "question".'
    if kind in ("type", "select") and CARD_FIELDS.search(target):
        return "Entering card or bank details is not allowed. Use \"stuck\" if the form requires it."
    return ""


def install(context, on_block: Callable[[str], None]) -> None:
    """Makes a Playwright browser context refuse payment pages, non-web links and downloads.

    on_block(reason) is called whenever something is refused, so the agent loop can tell the model.
    """
    def route(r) -> None:
        request = r.request
        reason = blocked_url(request.url) if request.is_navigation_request() else ""
        if reason:
            on_block(reason)
            r.abort("blockedbyclient")
        else:
            r.continue_()

    def watch_page(page) -> None:
        def cancel(download) -> None:
            on_block("Downloading files is not allowed. The agent only uploads your CV.")
            try:
                download.cancel()
            except Exception:
                pass
        page.on("download", cancel)

    context.route("**/*", route)
    for page in context.pages:
        watch_page(page)
    context.on("page", watch_page)
