"""Генерирует дашборды Grafana в monitoring/grafana/dashboards/.

Дашборды описаны кодом: одинаковые datasource uid, пороги SLO и раскладка
панелей. Результат коммитится; CI проверяет, что JSON актуален:

    python scripts/build_dashboards.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "monitoring" / "grafana" / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
SLO_P95_SECONDS = 0.05


class Layout:
    """Раскладка панелей по сетке Grafana (24 колонки)"""

    def __init__(self) -> None:
        self.x = 0
        self.y = 0
        self.row_height = 0
        self.next_id = 1

    def place(self, width: int, height: int) -> dict:
        if self.x + width > 24:
            self.x, self.y = 0, self.y + self.row_height
            self.row_height = 0
        pos = {"x": self.x, "y": self.y, "w": width, "h": height}
        self.x += width
        self.row_height = max(self.row_height, height)
        return pos

    def newline(self) -> None:
        if self.x:
            self.x, self.y, self.row_height = 0, self.y + self.row_height, 0

    def panel_id(self) -> int:
        self.next_id += 1
        return self.next_id


def target(
    expr: str, legend: str = "", ds: dict = PROM, instant: bool = False, ref: str = "A"
) -> dict:
    item = {"datasource": ds, "expr": expr, "legendFormat": legend, "refId": ref}
    if instant:
        item["instant"] = True
        item["range"] = False
    return item


def thresholds(*steps: tuple[float | None, str]) -> dict:
    return {
        "mode": "absolute",
        "steps": [{"value": value, "color": color} for value, color in steps],
    }


def row(layout: Layout, title: str) -> dict:
    layout.newline()
    panel = {
        "type": "row",
        "title": title,
        "id": layout.panel_id(),
        "collapsed": False,
        "gridPos": layout.place(24, 1),
        "panels": [],
    }
    layout.newline()
    return panel


def stat(
    layout,
    title,
    expr,
    unit="short",
    steps=None,
    width=4,
    decimals=None,
    description="",
    mappings=None,
):
    defaults = {"unit": unit, "thresholds": steps or thresholds((None, "green"))}
    if decimals is not None:
        defaults["decimals"] = decimals
    if mappings:
        defaults["mappings"] = mappings
    return {
        "type": "stat",
        "title": title,
        "description": description,
        "id": layout.panel_id(),
        "datasource": PROM,
        "gridPos": layout.place(width, 4),
        "targets": [target(expr, instant=True)],
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "background",
            "graphMode": "area",
            "textMode": "value",
        },
    }


def timeseries(
    layout,
    title,
    targets,
    unit="short",
    width=12,
    height=8,
    steps=None,
    description="",
    stack=False,
    min_value=None,
    max_value=None,
    ds=PROM,
):
    defaults = {
        "unit": unit,
        "custom": {
            "lineWidth": 2,
            "fillOpacity": 15 if stack else 5,
            "showPoints": "never",
            "stacking": {"mode": "normal" if stack else "none", "group": "A"},
            "thresholdsStyle": {"mode": "line" if steps else "off"},
        },
        "thresholds": steps or thresholds((None, "green")),
    }
    if min_value is not None:
        defaults["min"] = min_value
    if max_value is not None:
        defaults["max"] = max_value
    return {
        "type": "timeseries",
        "title": title,
        "description": description,
        "id": layout.panel_id(),
        "datasource": ds,
        "gridPos": layout.place(width, height),
        "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "legend": {
                "displayMode": "table",
                "placement": "bottom",
                "calcs": ["lastNotNull", "max"],
            },
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }


def bargauge(
    layout,
    title,
    expr,
    legend,
    unit="short",
    width=12,
    height=10,
    steps=None,
    description="",
):
    return {
        "type": "bargauge",
        "title": title,
        "description": description,
        "id": layout.panel_id(),
        "datasource": PROM,
        "gridPos": layout.place(width, height),
        "targets": [target(expr, legend, instant=True)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "min": 0,
                "thresholds": steps or thresholds((None, "green")),
            },
            "overrides": [],
        },
        "options": {
            "orientation": "horizontal",
            "displayMode": "gradient",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showUnfilled": True,
        },
    }


def table(
    layout,
    title,
    expr,
    width=12,
    height=6,
    exclude=("Time", "Value", "__name__", "job", "instance"),
    description="",
):
    return {
        "type": "table",
        "title": title,
        "description": description,
        "id": layout.panel_id(),
        "datasource": PROM,
        "gridPos": layout.place(width, height),
        "targets": [{**target(expr, instant=True), "format": "table"}],
        "transformations": [
            {
                "id": "organize",
                "options": {"excludeByName": {name: True for name in exclude}},
            }
        ],
        "fieldConfig": {"defaults": {}, "overrides": []},
        "options": {"showHeader": True},
    }


def heatmap(layout, title, expr, width=12, height=8, description=""):
    return {
        "type": "heatmap",
        "title": title,
        "description": description,
        "id": layout.panel_id(),
        "datasource": PROM,
        "gridPos": layout.place(width, height),
        "targets": [{**target(expr, "{{le}}"), "format": "heatmap"}],
        "options": {
            "calculate": False,
            "yAxis": {"unit": "short", "decimals": 2},
            "color": {"scheme": "Oranges", "mode": "scheme"},
            "cellGap": 1,
        },
    }


def logs(layout, title, expr, width=24, height=12):
    return {
        "type": "logs",
        "title": title,
        "id": layout.panel_id(),
        "datasource": LOKI,
        "gridPos": layout.place(width, height),
        "targets": [target(expr, ds=LOKI)],
        "options": {
            "showTime": True,
            "wrapLogMessage": True,
            "prettifyLogMessage": False,
            "enableLogDetails": True,
            "sortOrder": "Descending",
            "dedupStrategy": "none",
        },
    }


def dashboard(
    uid,
    title,
    panels,
    tags,
    description,
    templating=None,
    refresh="30s",
    time_from="now-3h",
):
    return {
        "uid": uid,
        "title": title,
        "description": description,
        "tags": tags,
        "timezone": "browser",
        "editable": True,
        "graphTooltip": 1,
        "schemaVersion": 39,
        "version": 1,
        "refresh": refresh,
        "time": {"from": time_from, "to": "now"},
        "templating": {"list": templating or []},
        "annotations": {
            "list": [
                {
                    "builtIn": 1,
                    "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                    "enable": True,
                    "hide": True,
                    "iconColor": "rgba(0, 211, 255, 1)",
                    "name": "Annotations & Alerts",
                    "type": "dashboard",
                },
                {
                    "datasource": PROM,
                    "enable": True,
                    "iconColor": "orange",
                    "name": "Смена версии модели",
                    "expr": 'changes(max by (model_version) (credit_model_info{slot="A"})[5m:]) > 0',
                    "titleFormat": "Новая версия модели",
                    "textFormat": "{{model_version}}",
                },
            ]
        },
        "links": [
            {
                "title": "Runbook",
                "type": "link",
                "url": "https://github.com/OWNER/credit-scoring/blob/main/docs/runbook.md",
                "targetBlank": True,
            },
            {
                "title": "Дашборды",
                "type": "dashboards",
                "tags": ["credit-scoring"],
                "asDropdown": True,
            },
        ],
        "panels": panels,
    }


def api_overview() -> dict:
    lay = Layout()
    p = [row(lay, "SLO")]
    p += [
        stat(
            lay,
            "RPS /predict",
            'sum(rate(credit_api_requests_total{endpoint=~"/predict.*"}[5m]))',
            "reqps",
            decimals=1,
        ),
        stat(
            lay,
            "Ошибки 5xx",
            "credit:api_error_ratio:rate5m",
            "percentunit",
            thresholds((None, "green"), (0.005, "yellow"), (0.02, "red")),
            decimals=2,
        ),
        stat(
            lay,
            "p95 /predict",
            "credit:api_latency_seconds:p95_5m",
            "s",
            thresholds(
                (None, "green"),
                (SLO_P95_SECONDS * 0.8, "yellow"),
                (SLO_P95_SECONDS, "red"),
            ),
            description="SLO: p95 <= 50 мс",
        ),
        stat(
            lay,
            "p95 инференса ONNX",
            "max(credit:model_inference_seconds:p95_5m)",
            "s",
            decimals=5,
        ),
        stat(
            lay,
            "Подов с моделью",
            "sum(credit_model_loaded)",
            "short",
            thresholds((None, "red"), (2, "green")),
        ),
        stat(
            lay,
            "Запросы в обработке",
            "sum(credit_api_requests_in_progress)",
            "short",
            thresholds((None, "green"), (50, "yellow"), (200, "red")),
        ),
    ]
    p.append(row(lay, "Трафик и задержки"))
    p += [
        timeseries(
            lay,
            "Запросы по статусу",
            [
                target(
                    'sum by (status) (rate(credit_api_requests_total{endpoint=~"/predict.*"}[$__rate_interval]))',
                    "{{status}}",
                ),
            ],
            "reqps",
            stack=True,
        ),
        timeseries(
            lay,
            "Задержка /predict",
            [
                target(
                    'histogram_quantile(0.50, sum by (le) (rate(credit_api_request_duration_seconds_bucket{endpoint="/predict"}[$__rate_interval])))',
                    "p50",
                ),
                target(
                    'histogram_quantile(0.95, sum by (le) (rate(credit_api_request_duration_seconds_bucket{endpoint="/predict"}[$__rate_interval])))',
                    "p95",
                    ref="B",
                ),
                target(
                    'histogram_quantile(0.99, sum by (le) (rate(credit_api_request_duration_seconds_bucket{endpoint="/predict"}[$__rate_interval])))',
                    "p99",
                    ref="C",
                ),
            ],
            "s",
            steps=thresholds((None, "green"), (SLO_P95_SECONDS, "red")),
        ),
        timeseries(
            lay,
            "RPS по треку (stable / canary)",
            [
                target(
                    'sum by (track) (rate(credit_api_requests_total{endpoint=~"/predict.*"}[$__rate_interval]))',
                    "{{track}}",
                ),
            ],
            "reqps",
            description="Во время canary-выкладки видно, какая доля трафика ушла на новую версию",
        ),
        timeseries(
            lay,
            "Инференс по варианту модели, p95",
            [
                target(
                    "histogram_quantile(0.95, sum by (le, variant) (rate(credit_model_inference_duration_seconds_bucket[$__rate_interval])))",
                    "{{variant}}",
                ),
            ],
            "s",
        ),
    ]
    p.append(row(lay, "A/B-тест моделей"))
    p += [
        timeseries(
            lay,
            "Доля трафика по вариантам",
            [
                target(
                    "sum by (variant) (rate(credit_model_predictions_total[$__rate_interval])) / ignoring(variant) group_left sum(rate(credit_model_predictions_total[$__rate_interval]))",
                    "{{variant}}",
                ),
            ],
            "percentunit",
            stack=True,
            min_value=0,
            max_value=1,
            width=8,
        ),
        timeseries(
            lay,
            "Доля прогнозов «дефолт» по вариантам",
            [
                target("credit:model_default_rate:ratio_1h", "{{variant}} (1ч)"),
            ],
            "percentunit",
            width=8,
            description="Варианты получают сопоставимый трафик (хеш client_id), поэтому сдвиг доли - эффект модели",
        ),
        table(
            lay,
            "Загруженные модели",
            "max by (slot, variant, model_version, file) (credit_model_info)",
            width=8,
            description="slot A/B - варианты A/B-теста, shadow - теневая модель",
        ),
        heatmap(
            lay,
            "Распределение вероятности дефолта",
            "sum by (le) (increase(credit_model_predicted_probability_bucket[$__rate_interval]))",
        ),
        timeseries(
            lay,
            "Shadow-модель: согласие и |dp|",
            [
                target("credit:shadow_agreement:ratio_30m", "согласие решений"),
                target(
                    "histogram_quantile(0.95, sum by (le) (rate(credit_shadow_probability_abs_diff_bucket[$__rate_interval])))",
                    "p95 |p_shadow - p_main|",
                    ref="B",
                ),
            ],
            "percentunit",
            min_value=0,
        ),
    ]
    p.append(row(lay, "Кеш Redis"))
    p += [
        timeseries(
            lay,
            "Обращения к кешу",
            [
                target(
                    "sum by (result) (rate(credit_cache_requests_total[$__rate_interval]))",
                    "{{result}}",
                ),
            ],
            "ops",
            stack=True,
        ),
        timeseries(
            lay,
            "Hit ratio",
            [target("credit:cache_hit_ratio:rate15m", "hit ratio")],
            "percentunit",
            min_value=0,
            max_value=1,
        ),
    ]
    return dashboard(
        "credit-api",
        "Credit Scoring / API и A/B-тест",
        p,
        ["credit-scoring", "api"],
        "SLO, трафик, задержки, A/B-тест и shadow-модель сервиса кредитного скоринга",
    )


def model_drift() -> dict:
    lay = Layout()
    p = [row(lay, "Состояние модели (последний запуск drift-monitor)")]
    flag = [
        {
            "type": "value",
            "options": {
                "0": {"text": "нет", "color": "green"},
                "1": {"text": "ДА", "color": "red"},
            },
        }
    ]
    p += [
        stat(
            lay,
            "Доля дрейфующих признаков",
            "max(credit_drift_share)",
            "percentunit",
            thresholds((None, "green"), (0.15, "yellow"), (0.3, "red")),
            decimals=1,
        ),
        stat(
            lay,
            "PSI скоров",
            "max(credit_prediction_psi)",
            "short",
            thresholds((None, "green"), (0.1, "yellow"), (0.25, "red")),
            decimals=3,
        ),
        stat(
            lay,
            "ROC-AUC (размеченные)",
            'max(credit_model_roc_auc{window="current"})',
            "short",
            thresholds((None, "red"), (0.72, "yellow"), (0.75, "green")),
            decimals=3,
        ),
        stat(
            lay,
            "Падение AUC",
            "max(credit_model_auc_drop)",
            "short",
            thresholds((None, "green"), (0.015, "yellow"), (0.03, "red")),
            decimals=3,
        ),
        stat(
            lay,
            "Concept drift",
            "max(credit_concept_drift_detected)",
            mappings=flag,
            steps=thresholds((None, "green"), (1, "red")),
        ),
        stat(
            lay,
            "Нужно переобучение",
            "max(credit_retraining_recommended)",
            mappings=flag,
            steps=thresholds((None, "green"), (1, "orange")),
        ),
        stat(
            lay,
            "Заявок в окне",
            "max(credit_drift_rows)",
            "short",
            thresholds((None, "orange"), (500, "green")),
        ),
        stat(
            lay,
            "С последней проверки",
            "time() - max(credit_drift_last_run_timestamp_seconds)",
            "s",
            thresholds((None, "green"), (7200, "yellow"), (10800, "red")),
        ),
        stat(
            lay,
            "Средний скор",
            'max(credit_prediction_mean{dataset="current"})',
            "percentunit",
            decimals=1,
        ),
        stat(
            lay,
            "Доля дефолтов (метки)",
            'max(credit_target_rate{dataset="current"})',
            "percentunit",
            decimals=1,
        ),
    ]
    p.append(row(lay, "Data drift и prediction drift"))
    p += [
        timeseries(
            lay,
            "Доля дрейфующих признаков",
            [target("max(credit_drift_share)", "drift share")],
            "percentunit",
            steps=thresholds((None, "green"), (0.3, "red")),
            min_value=0,
            max_value=1,
            width=8,
        ),
        timeseries(
            lay,
            "PSI распределения скоров",
            [target("max(credit_prediction_psi)", "PSI")],
            "short",
            steps=thresholds((None, "green"), (0.1, "yellow"), (0.25, "red")),
            min_value=0,
            width=8,
        ),
        timeseries(
            lay,
            "Качество модели",
            [
                target('max(credit_model_roc_auc{window="current"})', "ROC-AUC"),
                target("max(credit_model_auc_drop)", "падение AUC", ref="B"),
            ],
            "short",
            width=8,
        ),
        bargauge(
            lay,
            "Статистика дрифта по признакам (Evidently)",
            "topk(15, max by (feature) (credit_feature_drift_score))",
            "{{feature}}",
            description="Для числовых - Wasserstein (норм.), для категориальных - Jensen-Shannon",
        ),
        table(
            lay,
            "Дрейфующие признаки",
            "max by (feature) (credit_feature_drifted) == 1",
            height=10,
            exclude=("Time", "Value", "__name__", "job", "instance", "exported_job"),
        ),
    ]
    p.append(row(lay, "Онлайн-сигналы (из метрик API)"))
    p += [
        timeseries(
            lay,
            "Доля прогнозов «дефолт»: 1ч против 24ч",
            [
                target("credit:model_default_rate:ratio_1h", "{{variant}} 1ч"),
                target(
                    "credit:model_default_rate:ratio_24h", "{{variant}} 24ч", ref="B"
                ),
            ],
            "percentunit",
            width=24,
        ),
    ]
    return dashboard(
        "credit-drift",
        "Credit Scoring / Дрифт и качество модели",
        p,
        ["credit-scoring", "ml"],
        "Evidently: data drift, prediction drift (PSI), concept drift и деградация ROC-AUC",
        refresh="5m",
        time_from="now-7d",
    )


def infrastructure() -> dict:
    lay = Layout()
    ns = 'namespace=~"credit-scoring|mlops"'
    p = [row(lay, "Емкость")]
    p += [
        stat(
            lay,
            "Готовых подов API",
            'sum(kube_deployment_status_replicas_available{namespace="credit-scoring", deployment=~"credit-scoring-api.*"})',
            steps=thresholds((None, "red"), (2, "green")),
        ),
        stat(
            lay,
            "HPA: текущие / max",
            'max(kube_horizontalpodautoscaler_status_current_replicas{namespace="credit-scoring"}) / max(kube_horizontalpodautoscaler_spec_max_replicas{namespace="credit-scoring"})',
            "percentunit",
            thresholds((None, "green"), (0.7, "yellow"), (1, "red")),
        ),
        stat(lay, "Нод в кластере", "count(kube_node_info)"),
        stat(
            lay,
            "Рестарты за 1ч",
            f"sum(increase(kube_pod_container_status_restarts_total{{{ns}}}[1h]))",
            steps=thresholds((None, "green"), (1, "yellow"), (5, "red")),
        ),
        stat(
            lay,
            "Canary-реплик",
            'sum(kube_deployment_status_replicas_available{namespace="credit-scoring", deployment="credit-scoring-api-canary"})',
        ),
        stat(
            lay,
            "Redis",
            "max(redis_up)",
            mappings=[
                {
                    "type": "value",
                    "options": {
                        "0": {"text": "DOWN", "color": "red"},
                        "1": {"text": "UP", "color": "green"},
                    },
                }
            ],
        ),
    ]
    p.append(row(lay, "Ресурсы подов"))
    p += [
        timeseries(
            lay,
            "CPU по подам API (ядра)",
            [
                target(
                    'sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="credit-scoring", container="api"}[$__rate_interval]))',
                    "{{pod}}",
                ),
                target(
                    'max(kube_pod_container_resource_limits{namespace="credit-scoring", container="api", resource="cpu"})',
                    "limit",
                    ref="B",
                ),
            ],
            "short",
        ),
        timeseries(
            lay,
            "Память по подам",
            [
                target(
                    f'sum by (pod) (container_memory_working_set_bytes{{{ns}, container!=""}})',
                    "{{pod}}",
                ),
            ],
            "bytes",
        ),
        timeseries(
            lay,
            "Реплики HPA",
            [
                target(
                    'kube_horizontalpodautoscaler_status_current_replicas{namespace="credit-scoring"}',
                    "текущие",
                ),
                target(
                    'kube_horizontalpodautoscaler_status_desired_replicas{namespace="credit-scoring"}',
                    "желаемые",
                    ref="B",
                ),
                target(
                    'kube_horizontalpodautoscaler_spec_max_replicas{namespace="credit-scoring"}',
                    "max",
                    ref="C",
                ),
            ],
            "short",
        ),
        timeseries(
            lay,
            "Троттлинг CPU (доля периодов)",
            [
                target(
                    'sum by (pod) (rate(container_cpu_cfs_throttled_periods_total{namespace="credit-scoring", container="api"}[$__rate_interval])) / sum by (pod) (rate(container_cpu_cfs_periods_total{namespace="credit-scoring", container="api"}[$__rate_interval]))',
                    "{{pod}}",
                ),
            ],
            "percentunit",
            steps=thresholds((None, "green"), (0.25, "red")),
        ),
    ]
    p.append(row(lay, "Сервисная сеть (Istio)"))
    p += [
        timeseries(
            lay,
            "Запросы к API по workload",
            [
                target(
                    'sum by (destination_workload) (rate(istio_requests_total{destination_service_name="credit-scoring-api", reporter="destination"}[$__rate_interval]))',
                    "{{destination_workload}}",
                ),
            ],
            "reqps",
            stack=True,
        ),
        timeseries(
            lay,
            "5xx по workload",
            [
                target(
                    'sum by (destination_workload) (rate(istio_requests_total{destination_service_name="credit-scoring-api", reporter="destination", response_code=~"5.."}[$__rate_interval])) / sum by (destination_workload) (rate(istio_requests_total{destination_service_name="credit-scoring-api", reporter="destination"}[$__rate_interval]))',
                    "{{destination_workload}}",
                ),
            ],
            "percentunit",
            steps=thresholds((None, "green"), (0.02, "red")),
        ),
        timeseries(
            lay,
            "p95 по workload (Envoy)",
            [
                target(
                    'histogram_quantile(0.95, sum by (le, destination_workload) (rate(istio_request_duration_milliseconds_bucket{destination_service_name="credit-scoring-api", reporter="destination"}[$__rate_interval])))',
                    "{{destination_workload}}",
                ),
            ],
            "ms",
        ),
        timeseries(
            lay,
            "Redis: память и ключи",
            [
                target("redis_memory_used_bytes", "used"),
                target("redis_memory_max_bytes", "max", ref="B"),
            ],
            "bytes",
        ),
    ]
    p.append(row(lay, "Batch-контур"))
    p += [
        timeseries(
            lay,
            "Длительность джоб (сек)",
            [
                target(
                    'max by (job_name) (kube_job_status_completion_time{namespace="mlops"} - kube_job_status_start_time{namespace="mlops"})',
                    "{{job_name}}",
                ),
            ],
            "s",
            width=12,
        ),
        timeseries(
            lay,
            "Неуспешные джобы",
            [
                target(
                    'sum by (job_name) (kube_job_status_failed{namespace="mlops"})',
                    "{{job_name}}",
                ),
            ],
            "short",
            width=12,
        ),
    ]
    return dashboard(
        "credit-infra",
        "Credit Scoring / Инфраструктура",
        p,
        ["credit-scoring", "infra"],
        "Kubernetes, HPA, ресурсы подов, Istio (stable/canary), Redis и batch-джобы",
    )


def logs_dashboard() -> dict:
    lay = Layout()
    app = '{app="credit-scoring-api"}'
    p = [row(lay, "Обзор логов")]
    p += [
        timeseries(
            lay,
            "Объем логов по уровню",
            [
                target(
                    f"sum by (level) (count_over_time({app} [$__auto]))",
                    "{{level}}",
                    ds=LOKI,
                ),
            ],
            "short",
            stack=True,
            ds=LOKI,
        ),
        timeseries(
            lay,
            "HTTP-статусы (access-лог API)",
            [
                target(
                    f'sum by (status) (count_over_time({app} | json | event="http_request" [$__auto]))',
                    "{{status}}",
                    ds=LOKI,
                ),
            ],
            "short",
            stack=True,
            ds=LOKI,
        ),
        timeseries(
            lay,
            "Предсказания по вариантам (из логов)",
            [
                target(
                    f'sum by (variant) (count_over_time({app} | json | event="prediction" [$__auto]))',
                    "{{variant}}",
                    ds=LOKI,
                ),
            ],
            "short",
            stack=True,
            ds=LOKI,
        ),
        timeseries(
            lay,
            "Медленные запросы (> 50 мс)",
            [
                target(
                    f'sum(count_over_time({app} | json | event="http_request" | duration_ms > 50 [$__auto]))',
                    "> 50 мс",
                    ds=LOKI,
                ),
            ],
            "short",
            ds=LOKI,
        ),
    ]
    p.append(row(lay, "Записи"))
    p += [
        logs(
            lay,
            "Ошибки и предупреждения",
            '{app="credit-scoring-api", level=~"ERROR|WARNING"} |~ "$search"',
            height=10,
        ),
        logs(lay, "Все логи API", f'{app} |~ "$search"', height=14),
    ]
    templating = [
        {
            "name": "search",
            "label": "Поиск",
            "type": "textbox",
            "query": "",
            "current": {"text": "", "value": ""},
        }
    ]
    return dashboard(
        "credit-logs",
        "Credit Scoring / Логи",
        p,
        ["credit-scoring", "logs"],
        "Централизованные логи API из Loki: уровни, статусы, события prediction, поиск",
        templating=templating,
        time_from="now-1h",
    )


DASHBOARDS = {
    "api-overview.json": api_overview,
    "model-drift.json": model_drift,
    "infrastructure.json": infrastructure,
    "logs.json": logs_dashboard,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Только проверить, что файлы актуальны"
    )
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, builder in DASHBOARDS.items():
        content = json.dumps(builder(), ensure_ascii=False, indent=2) + "\n"
        path = OUT / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                stale.append(name)
            continue
        path.write_text(content, encoding="utf-8")
        print(f"{path.relative_to(OUT.parents[2])}")
    if stale:
        print(
            f"Устарели дашборды: {', '.join(stale)}; запустите scripts/build_dashboards.py",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
