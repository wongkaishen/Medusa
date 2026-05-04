"""Cognitive state machine -- composes plan/scan/heuristic/SLM/validate/commit/post-run."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Protocol

from medusa.cognitive.classifier import SlmVerdict, classify
from medusa.cognitive.planner import Plan, plan as plan_run
from medusa.cognitive.post_run import post_run
from medusa.cognitive.validator import ValidationResult, ValidatorRow, validate
from medusa.config import MedusaConfig
from medusa.gateway import Gateway, RunState, WriteCapExceeded
from medusa.heuristics import Bucket, Message, classify_heuristic
from medusa.models.base import BigLlmProvider, SlmProvider
from medusa.runs.writer import RunWriter


class StageReporter(Protocol):
    """Optional observer of orchestrator stages -- used by the TUI to drive a live dashboard."""

    def on_plan(self, plan: Plan) -> None: ...
    def on_scan_progress(self, scanned: int) -> None: ...
    def on_classification(self, *, msg_id: str, stage: str, bucket: str | None,
                          verdict: str | None, confidence: float | None) -> None: ...
    def on_validation_batch(self, *, batch_index: int, batch_count: int,
                            approved: int, rejected: int, parsed: bool) -> None: ...
    def on_validation_complete(self, validation: ValidationResult,
                               queue: list[ValidatorRow]) -> None: ...
    def on_commit_result(self, *, msg_id: str, ok: bool, reason: str | None) -> None: ...
    def on_browser_log(self, *, msg_id: str, text: str) -> None: ...
    def on_run_complete(self, stats: dict) -> None: ...


class _NullReporter:
    def on_plan(self, plan): pass
    def on_scan_progress(self, scanned): pass
    def on_classification(self, **kw): pass
    def on_validation_batch(self, **kw): pass
    def on_validation_complete(self, validation, queue): pass
    def on_commit_result(self, **kw): pass
    def on_browser_log(self, **kw): pass
    def on_run_complete(self, stats): pass


@dataclass
class OrchestratorOptions:
    commit: bool = False
    rfc8058: bool = False
    auto_confirm: bool = False  # used in tests
    action: str = "label"  # "label" -> Unsubscribe label, "trash" -> Gmail Trash


_HTTPS_URI_RE = re.compile(r"<(https://[^>]+)>")


def _uri_host(uri: str) -> str | None:
    if "://" not in uri:
        return None
    try:
        return uri.split("://", 1)[1].split("/", 1)[0]
    except Exception:
        return None


class Orchestrator:
    def __init__(
        self,
        *,
        config: MedusaConfig,
        gateway: Gateway,
        writer: RunWriter,
        slm: SlmProvider,
        big_llm: BigLlmProvider,
        options: OrchestratorOptions,
        reporter: StageReporter | None = None,
    ):
        self.config = config
        self.gateway = gateway
        self.writer = writer
        self.slm = slm
        self.big_llm = big_llm
        self.options = options
        self.reporter: StageReporter = reporter or _NullReporter()
        self.run_state = RunState(
            run_id=writer.run_id,
            max_writes_per_run=config.caps.max_writes_per_run,
        )
        self._stats = {
            "scanned": 0,
            "clear_promo": 0,
            "clear_keep": 0,
            "uncertain_resolved": 0,
            "validator_rejected": 0,
            "moved": 0,
            "trashed": 0,
            "rfc8058_posted": 0,
            "rfc8058_2xx": 0,
            "rfc8058_failed": 0,
            "email_unsub_labeled": 0,
            "web_unsub_labeled": 0,
            "write_capped": 0,
            "failed": 0,
            "skipped_dup": 0,
            "browser_unsub_attempted": 0,
            "browser_unsub_ok": 0,
            "browser_unsub_failed": 0,
        }

    # ----- helpers -----

    def _gw_text(self, name: str, args: dict) -> dict:
        out = self.gateway.call(name, args, run_state=self.run_state)
        if out.get("is_error"):
            return {"_error": out["content"][0]["text"]}
        return json.loads(out["content"][0]["text"])

    @staticmethod
    def _unsub_label(msg: Message) -> str:
        """Return 'email_unsub' if the message supports RFC 8058 one-click POST, else 'web_unsub'."""
        if (
            msg.list_unsubscribe_post
            and msg.list_unsubscribe_post.strip() == "List-Unsubscribe=One-Click"
            and _HTTPS_URI_RE.search(msg.list_unsubscribe or "")
        ):
            return "email_unsub"
        return "web_unsub"

    @staticmethod
    def _extract_https_uri(raw: str) -> str | None:
        m = _HTTPS_URI_RE.search(raw or "")
        return m.group(1) if m else None

    @staticmethod
    def _web_unsub_url(msg: Message) -> str | None:
        """Best available clickable unsubscribe URL for *msg*, or None."""
        if msg.body_unsub_uri:
            return msg.body_unsub_uri
        if msg.list_unsubscribe:
            return Orchestrator._extract_https_uri(msg.list_unsubscribe)
        return None

    def _record_unsub_uri(
        self, msg_id: str, list_unsub: str | None, list_unsub_post: str | None
    ) -> None:
        if not list_unsub or not list_unsub_post:
            return
        if list_unsub_post.strip() != "List-Unsubscribe=One-Click":
            return
        uri = self._extract_https_uri(list_unsub)
        if uri:
            self.run_state.observed_unsub_uris.setdefault(msg_id, set()).add(uri)

    # ----- stages -----

    def _estimate_inbox(self, query: str) -> int:
        out = self._gw_text("list_messages", {"query": query, "page_size": 1})
        return 1000 if out.get("messages") else 0

    def _scan(self, plan_obj: Plan) -> list[Message]:
        query = f"newer_than:{self.config.scan.window} -in:sent"
        messages: list[Message] = []
        token = None
        for _ in range(plan_obj.scan_pages):
            args = {"query": query, "page_size": plan_obj.page_size}
            if token:
                args["page_token"] = token
            out = self._gw_text("list_messages", args)
            for raw in out.get("messages", []):
                messages.append(Message(**raw))
                self._record_unsub_uri(
                    raw["id"], raw.get("list_unsubscribe"), raw.get("list_unsubscribe_post")
                )
            self.reporter.on_scan_progress(len(messages))
            token = out.get("next_page_token")
            if not token:
                break
        self._stats["scanned"] = len(messages)
        return messages

    def _row_for(self, msg: Message, *, source: str, verdict: SlmVerdict | None) -> ValidatorRow:
        return ValidatorRow(
            id=msg.id,
            sender=msg.from_,
            subject=msg.subject,
            snippet=msg.snippet,
            header_unsub="yes" if msg.list_unsubscribe else "no",
            source=source,
            slm_confidence=verdict.confidence if verdict else None,
            slm_reason=verdict.reason if verdict else None,
            body_unsub_uri=msg.body_unsub_uri,
        )

    def _resolve_uncertain_via_body(self, msg: Message) -> str | None:
        """Fetch the message body and look for an unsubscribe link.

        Returns the URI on success, None on failure or no match. Never raises:
        any error (network, parse, missing payload) is treated as "no link".
        """
        try:
            full = self._gw_text("get_message", {"message_id": msg.id})
            if "_error" in full:
                return None
            from medusa.mcp_servers.gmail.tools import extract_body_unsubscribe_uri
            return extract_body_unsubscribe_uri(full)
        except Exception:  # noqa: BLE001 - body extraction is best-effort
            return None

    def _classify(self, messages: list[Message]) -> tuple[list[ValidatorRow], list[Message]]:
        validator_queue: list[ValidatorRow] = []
        kept: list[Message] = []
        for msg in messages:
            bucket, signal = classify_heuristic(msg, self.config.heuristics.bulk_sender_domains)

            # If the cheap heuristic was uncertain, try body-link extraction
            # before paying the SLM. Mutates msg.body_unsub_uri on hit so the
            # validator and downstream stages can see the discovered URI.
            if bucket == Bucket.UNCERTAIN:
                body_uri = self._resolve_uncertain_via_body(msg)
                if body_uri:
                    msg.body_unsub_uri = body_uri
                    bucket, signal = Bucket.CLEAR_PROMO, "body_unsub_link"

            if bucket == Bucket.CLEAR_PROMO:
                self._stats["clear_promo"] += 1
                validator_queue.append(self._row_for(msg, source="heuristic", verdict=None))
                record = {
                    "id": msg.id, "stage": "heuristic",
                    "bucket": bucket.value, "signal": signal,
                }
                if signal == "body_unsub_link" and msg.body_unsub_uri:
                    host = msg.body_unsub_uri.split("://", 1)[-1].split("/", 1)[0]
                    record["uri_host"] = host
                self.writer.append_classification(record)
                self.reporter.on_classification(
                    msg_id=msg.id, stage="heuristic", bucket=bucket.value,
                    verdict=None, confidence=None,
                )
                continue
            verdict = classify(
                msg, slm=self.slm, confidence_floor=self.config.slm.confidence_floor
            )
            self.writer.append_classification({
                "id": msg.id,
                "stage": "slm",
                "verdict": verdict.verdict,
                "confidence": verdict.confidence,
                "reason": verdict.reason,
                "low_confidence": verdict.low_confidence,
            })
            self.reporter.on_classification(
                msg_id=msg.id, stage="slm", bucket=None,
                verdict=verdict.verdict, confidence=verdict.confidence,
            )
            if verdict.verdict == "flag":
                validator_queue.append(self._row_for(msg, source="slm", verdict=verdict))
                self._stats["uncertain_resolved"] += 1
            else:
                self._stats["clear_keep"] += 1
                kept.append(msg)
        return validator_queue, kept

    def _commit(self, approved_ids: list[str], messages: list[Message]) -> None:
        by_id = {m.id: m for m in messages}
        is_trash = self.options.action == "trash"
        action_name = "trash" if is_trash else "move"
        for mid in approved_ids:
            applied_label: str | None = None
            try:
                if is_trash:
                    self.gateway.call(
                        "trash_message",
                        {"message_id": mid},
                        run_state=self.run_state,
                    )
                    self._stats["trashed"] += 1
                else:
                    msg = by_id.get(mid)
                    applied_label = self._unsub_label(msg) if msg else "web_unsub"
                    self.gateway.call(
                        "move_to_label",
                        {"message_id": mid, "label": applied_label},
                        run_state=self.run_state,
                    )
                    self._stats["moved"] += 1
                    self._stats[f"{applied_label}_labeled"] += 1
                self.writer.append_commit({"id": mid, "action": action_name, "ok": True})
                self.reporter.on_commit_result(msg_id=mid, ok=True, reason=None)
            except WriteCapExceeded as e:
                self._stats["write_capped"] += 1
                self.writer.append_commit({
                    "id": mid, "action": action_name, "ok": False,
                    "reason": "write_capped", "error": str(e),
                })
                self.reporter.on_commit_result(msg_id=mid, ok=False, reason="write_capped")
                continue
            except Exception as e:
                self._stats["failed"] += 1
                self.writer.append_commit({
                    "id": mid, "action": action_name, "ok": False,
                    "reason": "error", "error": str(e),
                })
                self.reporter.on_commit_result(msg_id=mid, ok=False, reason="error")
                continue
            if self.options.rfc8058:
                msg = by_id.get(mid)
                if msg and msg.list_unsubscribe_post and msg.list_unsubscribe:
                    uri = self._extract_https_uri(msg.list_unsubscribe)
                    if uri:
                        self._do_rfc8058_post(mid, uri)
            if applied_label == "web_unsub":
                msg = by_id.get(mid)
                url = self._web_unsub_url(msg) if msg else None
                if url:
                    self._do_web_unsub(mid, url)

    def _do_rfc8058_post(self, mid: str, uri: str) -> None:
        try:
            out = self.gateway.call(
                "trigger_rfc8058_post",
                {"message_id": mid, "uri": uri},
                run_state=self.run_state,
            )
        except Exception as e:
            self._stats["rfc8058_failed"] += 1
            self.writer.append_commit({
                "id": mid, "action": "rfc8058", "ok": False,
                "uri_host": _uri_host(uri), "error": str(e),
            })
            self.reporter.on_commit_result(msg_id=mid, ok=False, reason="rfc8058_error")
            return

        # Parse the gateway response to extract HTTP status from sender's server.
        status_code: int | None = None
        try:
            payload = json.loads(out["content"][0]["text"])
            status_code = payload.get("status_code")
        except (KeyError, IndexError, ValueError, TypeError):
            pass

        ok = bool(status_code and 200 <= status_code < 300)
        self._stats["rfc8058_posted"] += 1
        if ok:
            self._stats["rfc8058_2xx"] += 1
        else:
            self._stats["rfc8058_failed"] += 1
        self.writer.append_commit({
            "id": mid, "action": "rfc8058", "ok": ok,
            "status_code": status_code, "uri_host": _uri_host(uri),
        })
        reason = (
            f"rfc8058_http_{status_code}" if status_code is not None
            else "rfc8058_unknown"
        )
        self.reporter.on_commit_result(msg_id=mid, ok=ok, reason=reason)

    def _do_web_unsub(self, mid: str, url: str) -> None:
        """Drive Playwright to the web-unsubscribe URL for *mid* and log progress."""
        from medusa.browser.unsub_navigator import run_web_unsub

        self._stats["browser_unsub_attempted"] += 1

        def _log(text: str) -> None:
            self.reporter.on_browser_log(msg_id=mid, text=text)

        ok, detail = run_web_unsub(url, _log)
        if ok:
            self._stats["browser_unsub_ok"] += 1
        else:
            self._stats["browser_unsub_failed"] += 1
        self.writer.append_commit({
            "id": mid, "action": "browser_unsub", "ok": ok, "detail": detail,
        })

    # ----- top-level run -----

    def run(self) -> None:
        # Stage 1 -- Plan
        total_estimate = self._estimate_inbox(f"newer_than:{self.config.scan.window}")
        plan_obj = plan_run(
            total_estimate=total_estimate,
            scan_window=self.config.scan.window,
            max_writes=self.config.caps.max_writes_per_run,
            classify_batch_size=self.config.scan.classify_batch_size,
            big_llm=self.big_llm,
        )
        self.writer.write_plan(asdict(plan_obj))
        self.reporter.on_plan(plan_obj)

        # Stage 2 -- Scan
        messages = self._scan(plan_obj)

        # Stage 3+4 -- Heuristic + SLM
        validator_queue, _kept = self._classify(messages)

        # Stage 5 -- Validate
        validation = validate(
            validator_queue,
            big_llm=self.big_llm,
            batch_max=self.config.caps.validator_batch_max,
        )
        self._stats["validator_rejected"] = len(validation.rejected)
        self._write_validation_artefact(validation)
        self.reporter.on_validation_complete(validation, validator_queue)

        # Stage 6 -- Review
        if not self.options.commit:
            self._write_dry_run_report(validation, validator_queue)
            self.reporter.on_run_complete(self._stats)
            return
        selected = self._select_for_commit(validation.approved, validator_queue)
        if not selected:
            self._write_dry_run_report(validation, validator_queue)
            self.reporter.on_run_complete(self._stats)
            return

        # Stage 7 -- Commit
        self._commit(selected, messages)

        # Stage 8 -- Post-Run Intelligence
        report = post_run(stats=self._stats, big_llm=self.big_llm)
        self.writer.write_report(
            f"# Medusa Run Report\n\n"
            f"## User report\n\n{report.user_report}\n\n"
            f"## System reflection\n\n{report.system_reflection}\n\n"
            f"## Stats\n\n```json\n{json.dumps(self._stats, indent=2)}\n```"
        )
        self.reporter.on_run_complete(self._stats)

    def _confirm(self, n: int) -> bool:
        return False  # CLI subclass overrides this

    def _select_for_commit(
        self, approved: list[str], queue: list[ValidatorRow]
    ) -> list[str]:
        """Return the message ids the user wants to commit; [] cancels.

        Default behavior preserves the legacy auto_confirm/_confirm semantics so
        existing tests and the CLI path are unchanged. The TUI subclass overrides
        this to return a user-chosen subset.
        """
        if self.options.auto_confirm:
            return list(approved)
        return list(approved) if self._confirm(len(approved)) else []

    def _write_dry_run_report(
        self, validation: ValidationResult, queue: list[ValidatorRow]
    ) -> None:
        approved = validation.approved
        lines = [f"# Medusa dry-run report\n\nWould move **{len(approved)}** messages.\n"]
        if approved:
            lines.append("| id | sender | subject |\n|----|--------|---------|")
            ids = set(approved)
            for row in queue:
                if row.id in ids:
                    lines.append(f"| {row.id} | {row.sender} | {row.subject[:60]} |")
        if not approved and validation.rejected:
            reason_counts: dict[str, int] = {}
            for r in validation.rejected:
                reason_counts[r.reason or "(no reason)"] = reason_counts.get(r.reason or "(no reason)", 0) + 1
            lines.append(
                f"\n_Validator rejected **{len(validation.rejected)}** of "
                f"{len(queue)} candidates. See `validation.json` in run artefacts._\n"
            )
            lines.append("| count | reason |\n|-------|--------|")
            for reason, n in sorted(reason_counts.items(), key=lambda kv: -kv[1]):
                lines.append(f"| {n} | {reason} |")
        self.writer.write_report("\n".join(lines))

    def _write_validation_artefact(self, validation: ValidationResult) -> None:
        payload = {
            "approved": validation.approved,
            "rejected": [{"id": r.id, "reason": r.reason} for r in validation.rejected],
            "batches": [
                {
                    "batch_ids": t.batch_ids,
                    "parsed": t.parsed,
                    "raw_response": t.raw_response,
                }
                for t in validation.traces
            ],
        }
        self.writer.write_validation(payload)
