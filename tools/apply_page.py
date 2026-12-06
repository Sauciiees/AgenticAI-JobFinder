"""
What the auto-apply agent reads from the page, besides the screenshot
=====================================================================
- page_fields(): the visible form fields and buttons as text (label, required, current value and
  where they are on the screenshot). It tells the model which fields are still empty and lets it
  remember what it filled, which a screenshot alone does badly. Read-only: nothing is changed in
  the page.
- page_text(): the visible text, for checking that an application really went through.
- compress(): a small JPEG of a screenshot, for the user's review card and the Applications page.
"""

from __future__ import annotations

import io

POINT_SCALE = 1000
MAX_FIELDS = 40

# Runs in the page and only reads it. Returns visible, enabled-or-not controls with their centre
# point on the 0-1000 grid the model uses ([y, x]).
_FIELDS_JS = r"""
(maxFields) => {
  const W = window.innerWidth, H = window.innerHeight;
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 120);
  const labelOf = (el) => {
    if (el.labels && el.labels.length) return clean([...el.labels].map((l) => l.innerText).join(" "));
    const by = el.getAttribute("aria-labelledby");
    if (by) return clean(by.split(/\s+/).map((id) => document.getElementById(id)?.innerText || "").join(" "));
    return clean(el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.getAttribute("name")
                 || el.getAttribute("title") || (el.closest("label")?.innerText) || "");
  };
  const out = [];
  const sel = "input:not([type=hidden]), textarea, select, button, [role=button], a[href], [role=combobox], [contenteditable=true]";
  for (const el of document.querySelectorAll(sel)) {
    if (out.length >= maxFields) break;
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const fileInput = el.tagName === "INPUT" && el.type === "file";
    // Real file inputs are often hidden behind a styled button: keep them, they matter.
    if (!fileInput && (r.width < 2 || r.height < 2 || style.visibility === "hidden" || style.display === "none")) continue;
    if (!fileInput && (r.bottom < 0 || r.top > H || r.right < 0 || r.left > W)) continue;
    const tag = el.tagName.toLowerCase();
    const type = tag === "input" ? (el.type || "text") : tag === "a" ? "link" : el.getAttribute("role") || tag;
    // Links only when they act like buttons (the model needs to see "Pay fee" links too, to avoid them).
    if (type === "link" && !/btn|button/i.test(el.className || "")
        && !/apply|next|continue|submit|review|upload|download|pay|fee|sign|log ?in|สมัคร|ถัดไป/i.test(el.innerText || "")) continue;
    let value = "";
    if (type === "password") value = el.value ? "(filled)" : "";
    else if (type === "file") value = el.files && el.files.length ? el.files[0].name : "";
    else if (type === "checkbox" || type === "radio") value = el.checked ? "checked" : "";
    else if (tag === "select") value = clean(el.selectedOptions[0]?.innerText || "");
    else if (tag === "input" || tag === "textarea") value = clean(el.value);
    else if (el.isContentEditable) value = clean(el.innerText);
    const text = ["button", "link"].includes(type) || el.getAttribute("role") === "button" ? clean(el.innerText || el.value) : "";
    const cx = Math.min(Math.max((r.left + r.width / 2) / W, 0), 1), cy = Math.min(Math.max((r.top + r.height / 2) / H, 0), 1);
    out.push({
      type, label: labelOf(el) || text, text, value,
      required: !!(el.required || el.getAttribute("aria-required") === "true"),
      disabled: !!(el.disabled || el.getAttribute("aria-disabled") === "true"),
      options: tag === "select" ? [...el.options].slice(0, 12).map((o) => clean(o.innerText)) : undefined,
      point: fileInput && (r.width < 2 || r.height < 2) ? null : [Math.round(cy * 1000), Math.round(cx * 1000)],
    });
  }
  return out;
}
"""


def page_fields(page) -> list[dict]:
    """The visible form fields and buttons, or [] when the page can't be read (e.g. mid-navigation)."""
    try:
        fields = page.evaluate(_FIELDS_JS, MAX_FIELDS)
        return fields if isinstance(fields, list) else []
    except Exception:
        return []


def describe_fields(fields: list[dict]) -> str:
    """The fields as short lines for the model's prompt."""
    lines = []
    for f in fields:
        kind = f.get("type", "?")
        name = f.get("label") or f.get("text") or "(no label)"
        bits = [f"{kind} \"{name[:80]}\""]
        if f.get("required"):
            bits.append("required")
        if f.get("disabled"):
            bits.append("disabled")
        if kind not in ("button", "submit", "link"):
            bits.append(f"value=\"{f.get('value', '')[:60]}\"" if f.get("value") else "EMPTY")
        if f.get("options"):
            bits.append("options: " + ", ".join(o for o in f["options"] if o)[:150])
        if f.get("point"):
            bits.append(f"at {f['point']}")
        lines.append("- " + ", ".join(bits))
    return "\n".join(lines) or "(no form fields found; rely on the screenshot)"


def page_text(page, limit: int = 4000) -> str:
    try:
        return (page.inner_text("body", timeout=3000) or "")[:limit]
    except Exception:
        return ""


def compress(png: bytes, width: int = 960, quality: int = 60) -> bytes:
    """A small JPEG (about 40-80 KB) of a PNG screenshot."""
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGB")
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()
