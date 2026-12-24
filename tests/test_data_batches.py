import pandas as pd
import pytest

from credit_scoring.data.load import append_labeled_batches


def test_append_renames_target_and_assigns_ids(tmp_path):
    base = tmp_path / "base.csv"
    pd.DataFrame(
        {
            "ID": [1, 2],
            "LIMIT_BAL": [10000, 20000],
            "default.payment.next.month": [0, 1],
        }
    ).to_csv(base, index=False)
    batch = tmp_path / "batch.csv"
    pd.DataFrame({"LIMIT_BAL": [30000], "default payment next month": [1]}).to_csv(
        batch, index=False
    )

    added = append_labeled_batches(base, [str(batch), str(batch)])
    merged = pd.read_csv(base)
    # второй вызов дописывает тот же батч еще раз: дедупликация только по ID,
    # а у батча без ID каждый вызов получает новый
    assert added == 2
    assert list(merged["ID"]) == [1, 2, 3, 4]
    assert merged["default.payment.next.month"].tolist() == [0, 1, 1, 1]


def test_append_rejects_missing_columns(tmp_path):
    base = tmp_path / "base.csv"
    pd.DataFrame({"ID": [1], "LIMIT_BAL": [10000], "AGE": [30]}).to_csv(
        base, index=False
    )
    batch = tmp_path / "batch.csv"
    pd.DataFrame({"LIMIT_BAL": [20000]}).to_csv(batch, index=False)
    with pytest.raises(ValueError):
        append_labeled_batches(base, [str(batch)])
