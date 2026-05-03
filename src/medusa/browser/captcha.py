"""CapSolver-backed CAPTCHA detection, solving, and manual-fallback.

Flow inside navigate():
  1. detect()         — JS probes the DOM for known CAPTCHA widgets.
  2. _create_task()   — POST /createTask to CapSolver with type + sitekey.
  3. _poll_result()   — POST /getTaskResult every 3 s until status=="ready".
  4. _inject_token()  — Write the token into the page and trigger the callback.
  5. Re-run detect(). If CAPTCHA is gone → done. If still present → retry.
  After max_retries consecutive failures, raise CaptchaManualRequired so the
  TUI can ask the user to solve it by hand.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import requests

if TYPE_CHECKING:
    from playwright.async_api import Page

log = logging.getLogger(__name__)

CAPSOLVER_BASE  = "https://api.capsolver.com"
_POLL_INTERVAL  = 3    # seconds between getTaskResult polls
_POLL_TIMEOUT   = 120  # seconds before giving up on a single attempt


# ── CAPTCHA type → CapSolver proxyless task type ──────────────────────────────

_TASK_TYPES: dict[str, str] = {
    "recaptcha_v2": "ReCaptchaV2TaskProxyLess",
    "recaptcha_v3": "ReCaptchaV3TaskProxyLess",
    "hcaptcha":     "HCaptchaTaskProxyLess",
    "turnstile":    "AntiTurnstileTaskProxyLess",
}

_TYPE_LABELS: dict[str, str] = {
    "recaptcha_v2": "reCAPTCHA v2",
    "recaptcha_v3": "reCAPTCHA v3",
    "hcaptcha":     "hCaptcha",
    "turnstile":    "Cloudflare Turnstile",
}


# ── Detection ─────────────────────────────────────────────────────────────────

_DETECT_JS = """() => {
    // reCAPTCHA v2 — explicit widget
    const rc2el = document.querySelector('.g-recaptcha[data-sitekey]');
    if (rc2el) return { type: 'recaptcha_v2', sitekey: rc2el.getAttribute('data-sitekey') };
    if (document.querySelector('iframe[src*="recaptcha"]')) {
        const sk = (document.querySelector('[data-sitekey]') || {}).getAttribute;
        return { type: 'recaptcha_v2', sitekey: sk ? sk('data-sitekey') : null };
    }

    // hCaptcha
    const hcel = document.querySelector('.h-captcha[data-sitekey]');
    if (hcel) return { type: 'hcaptcha', sitekey: hcel.getAttribute('data-sitekey') };
    if (document.querySelector('iframe[src*="hcaptcha.com"]'))
        return { type: 'hcaptcha', sitekey: null };

    // Cloudflare Turnstile
    const cfel = document.querySelector('.cf-turnstile[data-sitekey]');
    if (cfel) return { type: 'turnstile', sitekey: cfel.getAttribute('data-sitekey') };
    if (document.querySelector('iframe[src*="challenges.cloudflare.com"]'))
        return { type: 'turnstile', sitekey: null };

    // reCAPTCHA v3 (invisible badge)
    if (document.querySelector('.grecaptcha-badge'))
        return { type: 'recaptcha_v3', sitekey: null };

    return null;
}"""


# ── Token injection scripts ───────────────────────────────────────────────────

_INJECT_RC2 = """(token) => {
    const el = document.getElementById('g-recaptcha-response');
    if (el) { el.innerHTML = token; el.style.display = 'block'; }
    try {
        Object.values(window.___grecaptcha_cfg?.clients ?? {}).forEach(c => {
            const cb = (c.l || c.i || {}).callback;
            if (typeof cb === 'function') cb(token);
        });
    } catch(_) {}
}"""

_INJECT_HC = """(token) => {
    const el = document.querySelector('[name="h-captcha-response"]');
    if (el) el.value = token;
}"""

_INJECT_CF = """(token) => {
    const el = document.querySelector('[name="cf-turnstile-response"]');
    if (el) el.value = token;
}"""

_INJECT_RC3 = """(token) => {
    const el = document.getElementById('g-recaptcha-response');
    if (el) el.innerHTML = token;
}"""

_INJECT_MAP = {
    "recaptcha_v2": _INJECT_RC2,
    "recaptcha_v3": _INJECT_RC3,
    "hcaptcha":     _INJECT_HC,
    "turnstile":    _INJECT_CF,
}


# ── Public data types ─────────────────────────────────────────────────────────

@dataclass
class CaptchaInfo:
    captcha_type: str   # recaptcha_v2 | recaptcha_v3 | hcaptcha | turnstile
    site_key: str | None
    page_url: str

    @property
    def label(self) -> str:
        return _TYPE_LABELS.get(self.captcha_type, self.captcha_type)


class CaptchaManualRequired(Exception):
    """Raised when CapSolver exhausts all retries without solving the CAPTCHA."""
    def __init__(self, info: CaptchaInfo, attempts: int):
        self.info = info
        self.attempts = attempts
        super().__init__(
            f"CapSolver failed {attempts}x on {info.label} at {info.page_url}"
        )


# ── Core async API ────────────────────────────────────────────────────────────

async def detect(page: "Page") -> CaptchaInfo | None:
    """Return a CaptchaInfo if the page has a recognisable CAPTCHA, else None."""
    try:
        result = await page.evaluate(_DETECT_JS)
        if not result:
            return None
        return CaptchaInfo(
            captcha_type=result["type"],
            site_key=result.get("sitekey"),
            page_url=page.url,
        )
    except Exception:
        return None


def _create_task(api_key: str, info: CaptchaInfo) -> str:
    """Submit a task to CapSolver and return its taskId."""
    task_type = _TASK_TYPES.get(info.captcha_type, "ReCaptchaV2TaskProxyLess")
    payload = {
        "clientKey": api_key,
        "task": {
            "type": task_type,
            "websiteURL": info.page_url,
            "websiteKey": info.site_key or "",
        },
    }
    resp = requests.post(f"{CAPSOLVER_BASE}/createTask", json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if data.get("errorId") != 0:
        raise RuntimeError(f"createTask: {data.get('errorDescription', data)}")
    return data["taskId"]


def _poll_result(api_key: str, task_id: str) -> str:
    """Poll getTaskResult until ready; return the solution token."""
    deadline = time.monotonic() + _POLL_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(_POLL_INTERVAL)
        resp = requests.post(
            f"{CAPSOLVER_BASE}/getTaskResult",
            json={"clientKey": api_key, "taskId": task_id},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errorId") != 0:
            raise RuntimeError(f"getTaskResult: {data.get('errorDescription', data)}")
        if data.get("status") == "ready":
            sol = data.get("solution", {})
            token = (
                sol.get("gRecaptchaResponse")
                or sol.get("token")
                or sol.get("userAgent", "")
            )
            if not token:
                raise RuntimeError("solution payload had no usable token field")
            return token
    raise TimeoutError(f"CapSolver task {task_id} did not finish in {_POLL_TIMEOUT}s")


async def _inject(page: "Page", info: CaptchaInfo, token: str) -> None:
    script = _INJECT_MAP.get(info.captcha_type, _INJECT_RC2)
    await page.evaluate(script, token)
    await page.wait_for_timeout(1_500)  # let the page react to the injected token


async def solve(
    page: "Page",
    api_key: str,
    *,
    max_retries: int = 3,
) -> bool:
    """Auto-solve the CAPTCHA on *page* using CapSolver.

    Returns True immediately if no CAPTCHA is present.
    Returns True once a solve attempt succeeds (CAPTCHA widget gone after injection).
    Raises CaptchaManualRequired after *max_retries* consecutive failures so the
    caller can surface a manual-solving prompt to the user.
    """
    info = await detect(page)
    if info is None:
        return True  # nothing to solve

    log.info("CAPTCHA detected: %s (sitekey=%s) at %s", info.label, info.site_key, info.page_url)

    for attempt in range(1, max_retries + 1):
        try:
            log.info("CapSolver attempt %d/%d …", attempt, max_retries)
            task_id = await asyncio.to_thread(_create_task, api_key, info)
            log.debug("CapSolver taskId=%s", task_id)
            token = await asyncio.to_thread(_poll_result, api_key, task_id)
            await _inject(page, info, token)
            if await detect(page) is None:
                log.info("CAPTCHA solved on attempt %d", attempt)
                return True
            log.warning("CAPTCHA still present after injection (attempt %d)", attempt)
        except Exception as exc:
            log.warning("CapSolver attempt %d/%d failed: %s", attempt, max_retries, exc)

    raise CaptchaManualRequired(info, max_retries)
