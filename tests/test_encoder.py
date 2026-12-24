"""Быстрый энкодер инференса (без pandas) совпадает с обучающим."""

import pandas as pd

from credit_scoring.data.features import RAW_FEATURES
from credit_scoring.models.encoder import FeatureEncoder


def test_fast_encoder_matches_pandas():
    from credit_scoring.config import data_dir, models_dir

    encoder = FeatureEncoder.from_json(
        (models_dir() / "nn" / "encoder.json").read_text(encoding="utf-8")
    )
    frame = pd.read_csv(data_dir() / "processed" / "test.csv", nrows=300)
    from credit_scoring.data.features import prepare_features

    expected = encoder.transform(prepare_features(frame[RAW_FEATURES]))
    records = frame[RAW_FEATURES].to_dict(orient="records")
    actual = encoder.encode_records(records)
    assert abs(expected - actual).max() < 1e-6
