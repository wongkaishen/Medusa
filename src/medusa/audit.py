"""Append-only JSONL audit log."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock


class AuditLog:
    """Append-only JSONL writer. Thread-safe via a single lock."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def append(self, row: dict) -> None:
        """Append one row, adding `timestamp` if absent."""
        if "timestamp" not in row:
            row["timestamp"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        line = json.dumps(row, separators=(",", ":")) + "\n"
        with self._lock, self.path.open("a") as f:
            f.write(line)
