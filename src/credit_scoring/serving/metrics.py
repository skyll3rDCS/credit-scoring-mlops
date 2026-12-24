"""Метрики Prometheus сервиса"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5)
INFERENCE_BUCKETS = (0.00005, 0.0001, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.05)
PROBABILITY_BUCKETS = tuple(round(step / 20, 2) for step in range(1, 20))

HTTP_REQUESTS = Counter(
    "credit_api_requests_total",
    "HTTP-запросы к API",
    ["method", "endpoint", "status"],
)
HTTP_LATENCY = Histogram(
    "credit_api_request_duration_seconds",
    "Время обработки HTTP-запроса",
    ["method", "endpoint"],
    buckets=LATENCY_BUCKETS,
)
IN_PROGRESS = Gauge("credit_api_requests_in_progress", "Запросы в обработке")
INFERENCE_LATENCY = Histogram(
    "credit_model_inference_duration_seconds",
    "Время подготовки признаков и вызова ONNX Runtime",
    ["variant"],
    buckets=INFERENCE_BUCKETS,
)
PREDICTIONS = Counter(
    "credit_model_predictions_total",
    "Предсказания по варианту модели и классу",
    ["variant", "model_version", "predicted_class"],
)
PROBABILITY = Histogram(
    "credit_model_predicted_probability",
    "Распределение предсказанной вероятности дефолта",
    ["variant"],
    buckets=PROBABILITY_BUCKETS,
)
MODEL_INFO = Gauge(
    "credit_model_info",
    "Загруженные модели (значение всегда 1)",
    ["slot", "variant", "model_version", "file"],
)
MODEL_LOADED = Gauge("credit_model_loaded", "1 - основная модель загружена")
CACHE_REQUESTS = Counter(
    "credit_cache_requests_total", "Обращения к кешу Redis", ["result"]
)
SHADOW_PREDICTIONS = Counter(
    "credit_shadow_predictions_total",
    "Предсказания shadow-модели",
    ["model_version", "agreement"],
)
SHADOW_ABS_DIFF = Histogram(
    "credit_shadow_probability_abs_diff",
    "|p_shadow - p_main|",
    buckets=(0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5),
)
ERRORS = Counter("credit_api_errors_total", "Ошибки обработки", ["type"])
