"""Playwright-backed browser automation with AI DOM navigation."""
from medusa.browser.captcha import CaptchaInfo, CaptchaManualRequired
from medusa.browser.dom_navigator import AiDomNavigator
from medusa.browser.engine import BrowserEngine

__all__ = ["BrowserEngine", "AiDomNavigator", "CaptchaInfo", "CaptchaManualRequired"]
