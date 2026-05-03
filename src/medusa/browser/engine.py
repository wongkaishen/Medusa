"""Playwright browser engine with optional stealth patching."""
from __future__ import annotations

from typing import Any

from playwright.async_api import async_playwright, Browser, Page


# JS that collects visible interactive elements into a compact list.
_DOM_SNAPSHOT_JS = """() => {
    const els = [...document.querySelectorAll(
        'input:not([type=hidden]), textarea, button, select'
    )].filter(el => {
        if (el.offsetParent === null) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }).slice(0, 60);

    return els.map((el, i) => {
        const a = {};
        ['id','name','type','aria-label','placeholder','value','role'].forEach(k => {
            const v = el.getAttribute(k);
            if (v) a[k] = v.slice(0, 80);
        });
        return {
            idx: i + 1,
            tag: el.tagName.toLowerCase(),
            attrs: a,
            text: (el.textContent || '').trim().slice(0, 60),
        };
    });
}"""


class BrowserEngine:
    """Async context manager wrapping a Playwright Chromium browser."""

    def __init__(self, *, headless: bool = True, stealth: bool = True):
        self.headless = headless
        self.stealth = stealth
        self._playwright = None
        self._browser: Browser | None = None
        self.page: Page | None = None

    async def __aenter__(self) -> "BrowserEngine":
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=self.headless)
        self.page = await self._browser.new_page()
        if self.stealth:
            from playwright_stealth import Stealth
            await Stealth().apply_stealth_async(self.page)
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def navigate(self, url: str, *, timeout: int = 30_000) -> None:
        await self.page.goto(url, wait_until="domcontentloaded", timeout=timeout)

    async def dom_snapshot(self) -> str:
        """Return a compact numbered list of visible interactive elements."""
        elements: list[dict] = await self.page.evaluate(_DOM_SNAPSHOT_JS)
        lines: list[str] = []
        for el in elements:
            attr_parts = [f'{k}="{v}"' for k, v in el["attrs"].items()]
            if el["text"] and el["text"] not in (el["attrs"].get("value", ""),):
                attr_parts.append(f'text="{el["text"]}"')
            body = ", ".join(attr_parts) if attr_parts else "(no attributes)"
            lines.append(f"[{el['idx']}] {el['tag']}: {body}")
        return "\n".join(lines)

    async def click_selector(self, selector: str, *, timeout: int = 10_000) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout)
        await self.page.click(selector)

    async def fill_selector(self, selector: str, text: str, *, timeout: int = 10_000) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout)
        await self.page.fill(selector, text)

    async def press_key(self, key: str) -> None:
        await self.page.keyboard.press(key)

    async def title(self) -> str:
        return await self.page.title()
