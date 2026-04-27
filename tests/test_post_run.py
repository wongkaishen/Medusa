import json
from unittest.mock import MagicMock

from medusa.cognitive.post_run import PostRunReport, post_run


def test_post_run_returns_user_report_and_reflection():
    big = MagicMock()
    big.complete.return_value = json.dumps({
        "user_report": "Moved 47 messages to Unsubscribe. Mostly newsletters and deals.",
        "system_reflection": "Some legit-vendor.com mail was flagged; consider whitelist.",
    })
    out = post_run(stats={"moved": 47, "skipped_dup": 2, "failed": 0}, big_llm=big)
    assert isinstance(out, PostRunReport)
    assert "47" in out.user_report
    assert "legit-vendor" in out.system_reflection


def test_post_run_falls_back_on_parse_error():
    big = MagicMock()
    big.complete.return_value = "no json here"
    out = post_run(stats={"moved": 0}, big_llm=big)
    assert "moved" in out.user_report.lower() or "0" in out.user_report
