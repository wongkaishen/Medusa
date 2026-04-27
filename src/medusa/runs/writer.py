"""Per-run artefact persistence under ~/.medusa/runs/<run_id>/."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path


class RunWriter:
    def __init__(self, *, state_dir: Path, run_id: str | None = None):
        self.run_id = run_id or self._make_run_id()
        self.run_dir = Path(state_dir) / "runs" / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _make_run_id() -> str:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%S")
        return f"{ts}_{uuid.uuid4().hex[:6]}"

    def write_plan(self, plan: dict) -> None:
        (self.run_dir / "plan.json").write_text(json.dumps(plan, indent=2, default=str))

    def append_classification(self, row: dict) -> None:
        with (self.run_dir / "classifications.jsonl").open("a") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def append_commit(self, row: dict) -> None:
        with (self.run_dir / "commits.jsonl").open("a") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def write_report(self, markdown: str) -> None:
        (self.run_dir / "report.md").write_text(markdown)

    def write_validation(self, payload: dict) -> None:
        (self.run_dir / "validation.json").write_text(
            json.dumps(payload, indent=2, default=str)
        )
