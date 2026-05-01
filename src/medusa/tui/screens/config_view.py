"""Editable view of the active medusa.toml configuration.

Edits buffer in the form. Press `s` to validate + persist (atomic write through
`save_config`). Escape with unsaved edits prompts to discard. After a successful
save the App's in-memory `medusa_config` is also updated, so the next run uses
the new values without a restart.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, Select, Static

from medusa.config import EDITABLE_FIELDS, MedusaConfig, load_config, save_config


@dataclass
class _FieldSpec:
    section: str
    key: str
    label: str
    kind: str  # "int" | "float" | "str" | "bool" | "select"
    choices: tuple[str, ...] = ()


_FIELDS: list[_FieldSpec] = [
    _FieldSpec("scan",    "window",              "scan.window",              "str"),
    _FieldSpec("scan",    "max_messages",        "scan.max_messages",        "int"),
    _FieldSpec("scan",    "classify_batch_size", "scan.classify_batch_size", "int"),
    _FieldSpec("caps",    "max_writes_per_run",  "caps.max_writes_per_run",  "int"),
    _FieldSpec("caps",    "validator_batch_max", "caps.validator_batch_max", "int"),
    _FieldSpec("slm",     "provider",            "slm.provider",             "select", ("ollama",)),
    _FieldSpec("slm",     "model",               "slm.model",                "str"),
    _FieldSpec("slm",     "base_url",            "slm.base_url",             "str"),
    _FieldSpec("slm",     "confidence_floor",    "slm.confidence_floor",     "float"),
    _FieldSpec("big_llm", "provider",            "big_llm.provider",         "select", ("google", "anthropic", "openai")),
    _FieldSpec("big_llm", "model",               "big_llm.model",            "str"),
    _FieldSpec("options", "rfc8058_unsubscribe", "options.rfc8058_unsubscribe", "bool"),
]


def _widget_id(section: str, key: str) -> str:
    return f"cfg-{section}-{key}".replace("_", "-")


def _coerce(kind: str, raw: Any) -> Any:
    """Convert widget output into the type Pydantic expects. Raises ValueError on failure."""
    if kind == "int":
        return int(str(raw).strip())
    if kind == "float":
        return float(str(raw).strip())
    if kind == "bool":
        return bool(raw)
    return str(raw).strip()


class _DiscardConfirmModal(ModalScreen[bool]):
    """Yes/No prompt shown when escaping with unsaved edits."""

    BINDINGS = [
        Binding("y", "yes", "Discard"),
        Binding("n", "no", "Keep"),
        Binding("escape", "no", "Keep"),
    ]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("[b]Unsaved changes[/b]", id="confirm-title"),
            Static("Discard unsaved configuration edits?", id="confirm-body"),
            Horizontal(
                Button("Discard", id="btn-yes", variant="error"),
                Button("Keep editing", id="btn-no", variant="primary"),
                id="confirm-buttons",
            ),
            id="confirm-modal",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-yes":
            self.dismiss(True)
        elif event.button.id == "btn-no":
            self.dismiss(False)

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class ConfigViewScreen(Screen):
    """Editable form over the in-scope MedusaConfig fields."""

    BINDINGS = [
        Binding("s", "save", "Save"),
        Binding("escape", "back", "Back"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._dirty = False
        self._status_msg = ""
        self._status_kind = "info"  # "info" | "ok" | "error"

    def compose(self) -> ComposeResult:
        yield Header()
        body: list = [
            Static("[b]Configuration[/b]"),
            Static(
                "[dim]Edits are buffered. Press [b]s[/b] to save to medusa.toml. "
                "Lists and paths are read-only here -- edit medusa.toml directly.[/dim]"
            ),
            Static("", id="cfg-status"),
        ]
        # Group fields by section
        last_section: str | None = None
        for spec in _FIELDS:
            if spec.section != last_section:
                body.append(Static(f"\n[b cyan]\\[{spec.section}][/b cyan]"))
                last_section = spec.section
            body.append(self._row(spec))

        # Read-only display of fields excluded from this iteration
        body.append(Static("\n[b cyan]\\[heuristics][/b cyan]   [dim](read-only)[/dim]"))
        body.append(Static("", id="cfg-readonly-heuristics"))
        body.append(Static("\n[b cyan]\\[paths][/b cyan]   [dim](read-only)[/dim]"))
        body.append(Static("", id="cfg-readonly-paths"))

        body.append(Static("\n[dim]s=save  esc=back[/dim]"))
        yield VerticalScroll(*body, id="config-root")
        yield Footer()

    # ----- helpers -----

    def _row(self, spec: _FieldSpec):
        wid = _widget_id(spec.section, spec.key)
        cfg = self.app.medusa_config
        current = getattr(getattr(cfg, spec.section), spec.key)
        label = Static(f"  {spec.key:<22}", classes="cfg-label")
        if spec.kind == "bool":
            widget = Checkbox(value=bool(current), id=wid)
        elif spec.kind == "select":
            opts = [(c, c) for c in spec.choices]
            widget = Select(opts, value=str(current), id=wid, allow_blank=False)
        else:
            widget = Input(value=str(current), id=wid)
        return Horizontal(label, widget, classes="cfg-row")

    def on_mount(self) -> None:
        cfg = self.app.medusa_config
        self.query_one("#cfg-readonly-heuristics", Static).update(
            f"  bulk_sender_domains = {json.dumps(cfg.heuristics.bulk_sender_domains)}"
        )
        self.query_one("#cfg-readonly-paths", Static).update(
            f"  state_dir = {cfg.paths.state_dir}"
        )

    # ----- dirty tracking -----

    def on_input_changed(self, event: Input.Changed) -> None:
        self._mark_dirty()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self._mark_dirty()

    def on_select_changed(self, event: Select.Changed) -> None:
        self._mark_dirty()

    def _mark_dirty(self) -> None:
        if not self._dirty:
            self._dirty = True
            self._status_msg = "[yellow]unsaved changes[/yellow]"
            self._status_kind = "info"
            self._refresh_status()

    def _refresh_status(self) -> None:
        try:
            self.query_one("#cfg-status", Static).update(self._status_msg)
        except Exception:
            pass

    # ----- actions -----

    def action_save(self) -> None:
        try:
            new_cfg = self._build_config_from_form()
        except (ValueError, ValidationError) as e:
            self._status_msg = f"[red]Invalid:[/red] {self._format_error(e)}"
            self._refresh_status()
            return

        try:
            cfg_path = Path.cwd() / "medusa.toml"
            save_config(new_cfg, cfg_path)
        except OSError as e:
            self._status_msg = f"[red]Write failed:[/red] {e}"
            self._refresh_status()
            return

        # Reload from disk so in-memory cfg picks up exactly what was written
        # (including non-editable fields that this screen left untouched).
        self.app.medusa_config = load_config()
        self._dirty = False
        self._status_msg = "[green]Saved.[/green]"
        self._refresh_status()

    def action_back(self) -> None:
        if not self._dirty:
            self.app.pop_screen()
            return

        def after(discard: bool | None) -> None:
            if discard:
                self.app.pop_screen()

        self.app.push_screen(_DiscardConfirmModal(), after)

    # ----- helpers -----

    def _build_config_from_form(self) -> MedusaConfig:
        """Read every form widget into a dict and validate via Pydantic."""
        # Start from the current full config so non-editable sections survive.
        data = self.app.medusa_config.model_dump(mode="json")
        for spec in _FIELDS:
            wid = _widget_id(spec.section, spec.key)
            widget = self.query_one(f"#{wid}")
            if isinstance(widget, Checkbox):
                raw: Any = widget.value
            elif isinstance(widget, Select):
                raw = widget.value
            else:
                raw = widget.value  # type: ignore[attr-defined]
            try:
                value = _coerce(spec.kind, raw)
            except ValueError as e:
                raise ValueError(f"{spec.label}: {e}") from e
            data.setdefault(spec.section, {})[spec.key] = value
        return MedusaConfig.model_validate(data)

    @staticmethod
    def _format_error(err: Exception) -> str:
        if isinstance(err, ValidationError):
            errs = err.errors()
            if errs:
                first = errs[0]
                loc = ".".join(str(x) for x in first.get("loc", []))
                return f"{loc} -- {first.get('msg', '')}"
            return str(err)
        return str(err)


# Ensure EDITABLE_FIELDS is consistent with what the form lists. If a future
# edit forgets to update one place, this raises at import time.
_form_fields = {(s.section, s.key) for s in _FIELDS}
_config_fields = {(sec, k) for sec, keys in EDITABLE_FIELDS.items() for k in keys}
assert _form_fields == _config_fields, (
    f"EDITABLE_FIELDS / _FIELDS mismatch: "
    f"only-in-form={_form_fields - _config_fields} "
    f"only-in-config={_config_fields - _form_fields}"
)
