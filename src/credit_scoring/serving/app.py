"""FastAPI-сервис кредитного скоринга на ONNX Runtime.

- /predict и /predict/batch - скоринг, A/B-маршрутизация и кеш Redis;
- /health - liveness, /ready - readiness (модель загружена);
- /model - версии загруженных моделей и доля трафика варианта B;
- /metrics - метрики Prometheus.

Каждое предсказание пишется в stdout событием "prediction" в JSON. Grafana Alloy
отправляет его в Loki, а джоба мониторинга дрифта забирает оттуда признаки.
"""

from __future__ import annotations

import logging
import random
import time
import uuid
from contextlib import asynccontextmanager

import numpy as np
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from credit_scoring import __version__
from credit_scoring.serving import metrics
from credit_scoring.serving.cache import PredictionCache, cache_key
from credit_scoring.serving.logging_config import configure_logging
from credit_scoring.serving.predictor import OnnxModel
from credit_scoring.serving.routing import ABRouter
from credit_scoring.serving.schemas import (
    BatchPrediction,
    BatchRequest,
    Health,
    ModelInfo,
    Prediction,
    PredictRequest,
    Readiness,
)
from credit_scoring.serving.settings import Settings

logger = logging.getLogger("credit_scoring.api")
prediction_logger = logging.getLogger("credit_scoring.predictions")


class ModelService:
    def __init__(self, settings: Settings, cache: PredictionCache | None = None):
        self.settings = settings
        self.cache = cache or PredictionCache.from_url(
            settings.redis_url, settings.cache_ttl_seconds
        )
        self.models: dict[str, OnnxModel] = {}
        self.shadow: OnnxModel | None = None
        self.router = ABRouter(0.0)
        self.load_error: str | None = None

    def load(self) -> None:
        settings = self.settings
        try:
            self.models["A"] = OnnxModel.load(settings.model_a_path, settings.threshold)
        except (FileNotFoundError, ValueError) as exc:
            self.load_error = str(exc)
            metrics.MODEL_LOADED.set(0)
            logger.error(
                "model load failed",
                extra={"event": "model_load_failed", "error": str(exc)},
            )
            return
        if settings.model_b_path:
            self.models["B"] = OnnxModel.load(settings.model_b_path, settings.threshold)
            self.router = ABRouter(settings.ab_traffic_share_b)
        if settings.shadow_model_path:
            self.shadow = OnnxModel.load(settings.shadow_model_path, settings.threshold)
        metrics.MODEL_LOADED.set(1)
        slots = {**self.models, **({"shadow": self.shadow} if self.shadow else {})}
        for slot, model in slots.items():
            metrics.MODEL_INFO.labels(
                slot=slot,
                variant=model.variant,
                model_version=model.model_version,
                file=model.path.name,
            ).set(1)
        logger.info(
            "models loaded",
            extra={
                "event": "model_loaded",
                "models": {slot: model.info() for slot, model in slots.items()},
                "ab_traffic_share_b": self.router.share_b,
            },
        )

    @property
    def ready(self) -> bool:
        return "A" in self.models

    def predict(
        self,
        requests: list[PredictRequest],
        request_id: str,
        forced_variant: str | None = None,
    ) -> list[Prediction]:
        if not self.ready:
            raise HTTPException(
                status_code=503, detail=self.load_error or "Модель не загружена"
            )
        if forced_variant and forced_variant not in self.models:
            raise HTTPException(
                status_code=400, detail=f"Нет варианта {forced_variant}"
            )

        features = [item.features() for item in requests]
        slots = [
            forced_variant or self.router.choose(item.client_id) for item in requests
        ]
        probabilities: list[float | None] = [None] * len(requests)
        cached = [False] * len(requests)
        keys = [
            cache_key(row, self.models[slot].model_version, slot)
            for row, slot in zip(features, slots)
        ]
        for index, key in enumerate(keys):
            value = self.cache.get(key)
            if value is not None:
                probabilities[index], cached[index] = value, True

        for slot in set(slots):
            todo = [
                i for i, s in enumerate(slots) if s == slot and probabilities[i] is None
            ]
            if not todo:
                continue
            model = self.models[slot]
            started = time.perf_counter()
            scores = model.predict_proba([features[i] for i in todo])
            metrics.INFERENCE_LATENCY.labels(variant=slot).observe(
                time.perf_counter() - started
            )
            for i, score in zip(todo, scores):
                probabilities[i] = float(score)
                self.cache.set(keys[i], float(score))

        results = []
        for index, (slot, probability) in enumerate(zip(slots, probabilities)):
            model = self.models[slot]
            predicted = int(probability >= model.threshold)
            metrics.PREDICTIONS.labels(
                variant=slot,
                model_version=model.model_version,
                predicted_class=str(predicted),
            ).inc()
            metrics.PROBABILITY.labels(variant=slot).observe(probability)
            item_id = request_id if len(requests) == 1 else f"{request_id}-{index}"
            results.append(
                Prediction(
                    request_id=item_id,
                    prediction=predicted,
                    probability=probability,
                    model_version=model.model_version,
                    variant=slot,
                    cached=cached[index],
                )
            )
            self._log_prediction(
                results[-1], features[index], requests[index].client_id
            )
        return results

    def _log_prediction(
        self, result: Prediction, features: dict, client_id: str | None
    ):
        extra = {
            "event": "prediction",
            "request_id": result.request_id,
            "variant": result.variant,
            "model_version": result.model_version,
            "probability": round(result.probability, 6),
            "prediction": result.prediction,
            "cached": result.cached,
            "client_id": client_id,
            "deployment_track": self.settings.deployment_track,
        }
        if random.random() < self.settings.prediction_log_sample_rate:  # nosec B311
            extra["features"] = features
        prediction_logger.info("prediction", extra=extra)

    def run_shadow(
        self, requests: list[PredictRequest], main: list[Prediction]
    ) -> None:
        """Shadow-модель считает тот же трафик, но ее ответ клиенту не уходит"""
        if self.shadow is None:
            return
        try:
            scores = self.shadow.predict_proba([item.features() for item in requests])
        except Exception as exc:  # noqa: BLE001
            metrics.ERRORS.labels(type="shadow").inc()
            logger.warning("shadow failed", extra={"error": str(exc)})
            return
        main_scores = np.array([item.probability for item in main])
        diffs = np.abs(scores - main_scores)
        for result, score, diff in zip(main, scores, diffs):
            agree = int(score >= self.shadow.threshold) == result.prediction
            metrics.SHADOW_PREDICTIONS.labels(
                model_version=self.shadow.model_version, agreement=str(agree).lower()
            ).inc()
            metrics.SHADOW_ABS_DIFF.observe(float(diff))
            prediction_logger.info(
                "shadow_prediction",
                extra={
                    "event": "shadow_prediction",
                    "request_id": result.request_id,
                    "model_version": self.shadow.model_version,
                    "probability": round(float(score), 6),
                    "main_probability": round(result.probability, 6),
                    "agreement": agree,
                },
            )

    def info(self) -> ModelInfo:
        models = {slot: model.info() for slot, model in self.models.items()}
        if self.shadow:
            models["shadow"] = self.shadow.info()
        return ModelInfo(
            app_version=self.settings.app_version,
            deployment_track=self.settings.deployment_track,
            ab_traffic_share_b=self.router.share_b if "B" in self.models else 0.0,
            models=models,
        )


def create_app(
    settings: Settings | None = None, cache: PredictionCache | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_level)
        service = ModelService(settings, cache)
        service.load()
        app.state.service = service
        yield

    app = FastAPI(
        title="Credit scoring API",
        description="Вероятность дефолта клиента по кредитной карте (MLP в ONNX).",
        version=__version__,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def observe(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        metrics.IN_PROGRESS.inc()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            metrics.ERRORS.labels(type="unhandled").inc()
            logger.exception("unhandled error", extra={"request_id": request_id})
            response = JSONResponse({"detail": "Internal error"}, status_code=500)
        finally:
            metrics.IN_PROGRESS.dec()
        route = request.scope.get("route")
        endpoint = getattr(route, "path", "unmatched")
        elapsed = time.perf_counter() - started
        if endpoint != "/metrics":
            metrics.HTTP_REQUESTS.labels(request.method, endpoint, str(status)).inc()
            metrics.HTTP_LATENCY.labels(request.method, endpoint).observe(elapsed)
        if endpoint not in ("/metrics", "/health", "/ready"):
            logger.info(
                "request",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": endpoint,
                    "status": status,
                    "duration_ms": round(elapsed * 1000, 3),
                },
            )
        response.headers["X-Request-ID"] = request_id
        return response

    def service(request: Request) -> ModelService:
        return request.app.state.service

    @app.get("/health", response_model=Health)
    def health() -> Health:
        return Health(status="ok")

    @app.get("/ready", response_model=Readiness)
    def ready(request: Request, response: Response) -> Readiness:
        svc = service(request)
        if not svc.ready:
            response.status_code = 503
        return Readiness(
            status="ready" if svc.ready else "not_ready",
            model_loaded=svc.ready,
            cache_enabled=svc.cache.enabled,
            cache_available=svc.cache.ping(),
        )

    @app.get("/model", response_model=ModelInfo)
    def model_info(request: Request) -> ModelInfo:
        return service(request).info()

    @app.post("/predict", response_model=Prediction)
    def predict(
        payload: PredictRequest,
        request: Request,
        background: BackgroundTasks,
        x_client_id: str | None = Header(default=None),
        x_model_variant: str | None = Header(default=None),
    ) -> Prediction:
        if x_client_id and not payload.client_id:
            payload.client_id = x_client_id
        svc = service(request)
        result = svc.predict([payload], request.state.request_id, x_model_variant)
        background.add_task(svc.run_shadow, [payload], result)
        return result[0]

    @app.post("/predict/batch", response_model=BatchPrediction)
    def predict_batch(
        payload: BatchRequest,
        request: Request,
        background: BackgroundTasks,
        x_model_variant: str | None = Header(default=None),
    ) -> BatchPrediction:
        svc = service(request)
        results = svc.predict(
            payload.records, request.state.request_id, x_model_variant
        )
        background.add_task(svc.run_shadow, payload.records, results)
        return BatchPrediction(predictions=results)

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
