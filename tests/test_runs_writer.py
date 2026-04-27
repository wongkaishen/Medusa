import json

from medusa.runs.writer import RunWriter


def test_writer_creates_run_dir(tmp_path):
    rw = RunWriter(state_dir=tmp_path)
    assert rw.run_dir.exists()
    assert rw.run_dir.parent == tmp_path / "runs"


def test_writer_writes_plan_json(tmp_path):
    rw = RunWriter(state_dir=tmp_path)
    rw.write_plan({"strategy": "x"})
    p = rw.run_dir / "plan.json"
    assert json.loads(p.read_text())["strategy"] == "x"


def test_writer_appends_classifications(tmp_path):
    rw = RunWriter(state_dir=tmp_path)
    rw.append_classification({"id": "m1", "verdict": "flag"})
    rw.append_classification({"id": "m2", "verdict": "keep"})
    lines = (rw.run_dir / "classifications.jsonl").read_text().splitlines()
    assert len(lines) == 2


def test_writer_writes_report(tmp_path):
    rw = RunWriter(state_dir=tmp_path)
    rw.write_report("# Run report\n\nMoved 5 messages.")
    assert "Moved 5" in (rw.run_dir / "report.md").read_text()
