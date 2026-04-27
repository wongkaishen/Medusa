import json
from unittest.mock import MagicMock

from medusa.cognitive.planner import Plan, plan


def test_planner_parses_strategy():
    big = MagicMock()
    big.complete.return_value = json.dumps({
        "strategy": "scan_then_classify_then_validate",
        "scan_pages": 24,
        "page_size": 50,
        "classify_batch": 25,
        "stop_conditions": ["scanned_all", "hit_move_cap"],
    })
    out = plan(
        total_estimate=1200,
        scan_window="30d",
        max_writes=50,
        classify_batch_size=25,
        big_llm=big,
    )
    assert isinstance(out, Plan)
    assert out.scan_pages == 24


def test_planner_falls_back_on_invalid_response():
    big = MagicMock()
    big.complete.return_value = "model went off the rails"
    out = plan(
        total_estimate=600,
        scan_window="30d",
        max_writes=50,
        classify_batch_size=25,
        big_llm=big,
    )
    assert out.scan_pages >= 1
    assert out.page_size <= 100
