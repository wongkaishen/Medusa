"""TUI review screen -- selection logic via Textual's Pilot."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from textual.app import App

from medusa.cognitive.validator import ValidationResult, ValidatorRow
from medusa.tui.screens.review import ReviewScreen


def _row(mid: str, sender: str = "x@y", subject: str = "s") -> ValidatorRow:
    return ValidatorRow(
        id=mid, sender=sender, subject=subject, snippet="",
        header_unsub="yes", source="heuristic",
        slm_confidence=None, slm_reason=None,
    )


class _Harness(App):
    def __init__(self, validation, queue):
        super().__init__()
        self.validation = validation
        self.queue = queue
        self.submitted: list[str] | None = None

    def on_mount(self) -> None:
        self.push_screen(
            ReviewScreen(self.validation, self.queue, write_cap=50)
        )

    def submit_selection(self, ids: list[str]) -> None:
        self.submitted = ids
        self.exit()


@pytest.mark.asyncio
async def test_review_commit_all_default():
    queue = [_row("a"), _row("b"), _row("c")]
    validation = ValidationResult(approved=["a", "b", "c"], rejected=[])
    app = _Harness(validation, queue)
    async with app.run_test() as pilot:
        await pilot.press("c")
        await pilot.pause()
    assert app.submitted == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_review_toggle_then_commit():
    queue = [_row("a"), _row("b"), _row("c")]
    validation = ValidationResult(approved=["a", "b", "c"], rejected=[])
    app = _Harness(validation, queue)
    async with app.run_test() as pilot:
        # Cursor starts at row 0 ("a"); toggle it off, then commit.
        await pilot.press("space")
        await pilot.press("c")
        await pilot.pause()
    assert app.submitted == ["b", "c"]


@pytest.mark.asyncio
async def test_review_select_none_then_commit_yields_empty():
    queue = [_row("a"), _row("b")]
    validation = ValidationResult(approved=["a", "b"], rejected=[])
    app = _Harness(validation, queue)
    async with app.run_test() as pilot:
        await pilot.press("n")
        await pilot.press("c")
        await pilot.pause()
    assert app.submitted == []


@pytest.mark.asyncio
async def test_review_cancel_yields_empty():
    queue = [_row("a")]
    validation = ValidationResult(approved=["a"], rejected=[])
    app = _Harness(validation, queue)
    async with app.run_test() as pilot:
        await pilot.press("escape")
        await pilot.pause()
    assert app.submitted == []
