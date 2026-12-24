import json

import yaml

from credit_scoring.retraining.run import add_labeled_batches


def test_add_labeled_batches_is_idempotent(tmp_path):
    params_path = tmp_path / "params.yaml"
    params_path.write_text(
        yaml.safe_dump({"data": {"labeled_batches": ["s3://b/a.csv"]}}),
        encoding="utf-8",
    )
    added = add_labeled_batches(params_path, ["s3://b/a.csv", "s3://b/b.csv"])
    assert added == ["s3://b/b.csv"]
    assert add_labeled_batches(params_path, ["s3://b/b.csv"]) == []
    params = yaml.safe_load(params_path.read_text(encoding="utf-8"))
    assert params["data"]["labeled_batches"] == ["s3://b/a.csv", "s3://b/b.csv"]


def test_publish_and_metrics_contract(tmp_path, monkeypatch):
    """Публикация пишет ровно те файлы, по которым retrain-release собирает PR."""
    import credit_scoring.retraining.run as run_module

    root = tmp_path / "repo"
    (root / "reports").mkdir(parents=True)
    for relative in run_module.PUBLISHED_FILES:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"file": relative}), encoding="utf-8")
    monkeypatch.setattr(run_module, "project_root", lambda: root)

    published = {}
    monkeypatch.setattr(
        run_module, "write_text", lambda uri, text: published.setdefault(uri, text)
    )
    result = {"run_id": "run-1", "gate_passed": True}
    target = run_module._publish("s3://reports", result)
    assert target == "s3://reports/runs/run-1"
    assert "s3://reports/runs/run-1/dvc.lock" in published
    assert "s3://reports/runs/run-1/params.yaml" in published
    assert "s3://reports/runs/latest.json" in published
