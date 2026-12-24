"""Прогрессивная выкладка API через Istio с анализом метрик и автооткатом.

Стратегии:
- canary: shadow (mirror 100% на canary, ответы отбрасываются) -> веса
  10/25/50/100 с анализом на каждом шаге -> promote;
- blue-green: canary поднимается в полном размере (green), shadow-проверка,
  затем переключение 0 -> 100% одним шагом -> promote.

Promote: stable Deployment получает новый образ (rolling update), трафик
возвращается на stable, canary масштабируется в 0. При нарушении порогов -
rollback: весь трафик на stable, mirror выключен, canary = 0, код возврата 1.

    python -m credit_scoring.deploy.rollout start --image cr.yandex/.../api:sha \\
        --strategy canary --prometheus-url http://localhost:9090
    python -m credit_scoring.deploy.rollout rollback
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess  # nosec B404 - вызываем только kubectl с фиксированными аргументами
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

STABLE = "credit-scoring-api"
CANARY = "credit-scoring-api-canary"
VIRTUAL_SERVICE = "credit-scoring-api"
CONTAINER = "api"


@dataclass(frozen=True)
class Thresholds:
    max_error_rate: float = 0.02
    max_p95_ms: float = 50.0
    max_error_rate_increase: float = 0.01
    min_requests: int = 50


@dataclass
class StepMetrics:
    requests: float
    error_rate: float | None
    p95_ms: float | None
    stable_error_rate: float | None


@dataclass
class Decision:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def evaluate(metrics: StepMetrics, thresholds: Thresholds) -> Decision:
    """Решение по шагу: canary должна укладываться в абсолютные пороги и не быть
    заметно хуже stable. Недостаток трафика - не провал, а повод подождать."""
    reasons = []
    if metrics.requests < thresholds.min_requests:
        return Decision(False, [f"мало запросов для анализа: {metrics.requests:.0f}"])
    if (
        metrics.error_rate is not None
        and metrics.error_rate > thresholds.max_error_rate
    ):
        reasons.append(
            f"доля 5xx {metrics.error_rate:.3%} > {thresholds.max_error_rate:.1%}"
        )
    if (
        metrics.error_rate is not None
        and metrics.stable_error_rate is not None
        and metrics.error_rate - metrics.stable_error_rate
        > thresholds.max_error_rate_increase
    ):
        reasons.append(
            f"5xx canary {metrics.error_rate:.3%} хуже stable {metrics.stable_error_rate:.3%}"
        )
    if metrics.p95_ms is not None and metrics.p95_ms > thresholds.max_p95_ms:
        reasons.append(f"p95 {metrics.p95_ms:.1f} мс > {thresholds.max_p95_ms:.0f} мс")
    return Decision(not reasons, reasons)


def set_routes(
    virtual_service: dict,
    canary_weight: int,
    mirror: bool,
    mirror_percent: float = 100.0,
) -> dict:
    """Меняет маршрут primary: веса stable/canary и mirror на canary (shadow)."""
    if not 0 <= canary_weight <= 100:
        raise ValueError("вес canary должен быть в диапазоне 0..100")
    routes = virtual_service["spec"]["http"]
    primary = next((route for route in routes if route.get("name") == "primary"), None)
    if primary is None:
        raise ValueError("в VirtualService нет маршрута primary")
    for destination in primary["route"]:
        subset = destination["destination"]["subset"]
        destination["weight"] = (
            canary_weight if subset == "canary" else 100 - canary_weight
        )
    if mirror:
        host = primary["route"][0]["destination"]["host"]
        primary["mirror"] = {"host": host, "subset": "canary"}
        primary["mirrorPercentage"] = {"value": mirror_percent}
    else:
        primary.pop("mirror", None)
        primary.pop("mirrorPercentage", None)
    return virtual_service


def plan_steps(strategy: str, steps: list[int]) -> list[int]:
    if strategy == "blue-green":
        return [100]
    cleaned = sorted({int(step) for step in steps if 0 < int(step) <= 100})
    if not cleaned or cleaned[-1] != 100:
        cleaned.append(100)
    return cleaned


class Kubectl:
    def __init__(self, namespace: str, dry_run: bool = False):
        self.namespace = namespace
        self.dry_run = dry_run

    def run(self, *args: str, capture: bool = False, stdin: str | None = None) -> str:
        command = ["kubectl", "-n", self.namespace, *args]
        print("$", shlex.join(command), flush=True)
        if self.dry_run:
            return "1" if capture else ""
        result = subprocess.run(  # nosec B603
            command, check=True, text=True, capture_output=capture, input=stdin
        )
        return result.stdout.strip() if capture else ""

    def patch_routes(self, canary_weight: int, mirror: bool) -> None:
        print(f"routes: canary={canary_weight}% mirror={mirror}", flush=True)
        if self.dry_run:
            return
        current = json.loads(
            self.run(
                "get", "virtualservice", VIRTUAL_SERVICE, "-o", "json", capture=True
            )
        )
        # replace с resourceVersion: конкурентное изменение даст конфликт, а не
        # тихую перезапись чужих правок
        updated = set_routes(current, canary_weight, mirror)
        self.run("replace", "-f", "-", stdin=json.dumps(updated))

    def replicas(self, deployment: str) -> int:
        value = self.run(
            "get",
            "deployment",
            deployment,
            "-o",
            "jsonpath={.spec.replicas}",
            capture=True,
        )
        return int(value or 0)

    def image(self, deployment: str) -> str:
        return self.run(
            "get",
            "deployment",
            deployment,
            "-o",
            f"jsonpath={{.spec.template.spec.containers[?(@.name=='{CONTAINER}')].image}}",
            capture=True,
        )

    def set_image(self, deployment: str, image: str) -> None:
        self.run("set", "image", f"deployment/{deployment}", f"{CONTAINER}={image}")

    def scale(self, deployment: str, replicas: int) -> None:
        self.run("scale", f"deployment/{deployment}", f"--replicas={replicas}")

    def wait(self, deployment: str, timeout: str = "300s") -> None:
        self.run(
            "rollout", "status", f"deployment/{deployment}", f"--timeout={timeout}"
        )

    def annotate(self, deployment: str, **values: str) -> None:
        pairs = [f"{key.replace('_', '-')}={value}" for key, value in values.items()]
        self.run("annotate", f"deployment/{deployment}", "--overwrite", *pairs)


class Prometheus:
    def __init__(self, url: str | None):
        self.url = url.rstrip("/") if url else None

    def scalar(self, query: str) -> float | None:
        if not self.url:
            return None
        params = urllib.parse.urlencode({"query": query})
        with urllib.request.urlopen(
            f"{self.url}/api/v1/query?{params}", timeout=10
        ) as response:  # nosec B310
            payload = json.loads(response.read())
        result = payload.get("data", {}).get("result", [])
        if not result:
            return None
        value = float(result[0]["value"][1])
        return None if value != value else value  # NaN -> None

    def _error_rate(self, workload: str, window: str) -> float | None:
        return self.scalar(
            f'sum(rate(istio_requests_total{{{workload}, response_code=~"5.."}}[{window}]))'
            f" / sum(rate(istio_requests_total{{{workload}}}[{window}]))"
        )

    def step_metrics(
        self,
        window: str,
        namespace: str,
        target: str = CANARY,
        baseline: str | None = STABLE,
    ) -> StepMetrics:
        selector = (
            f'destination_workload_namespace="{namespace}", reporter="destination"'
        )
        workload = f'{selector}, destination_workload="{target}"'
        requests = self.scalar(
            f"sum(increase(istio_requests_total{{{workload}}}[{window}]))"
        )
        errors = self._error_rate(workload, window)
        baseline_errors = (
            self._error_rate(f'{selector}, destination_workload="{baseline}"', window)
            if baseline
            else None
        )
        p95 = self.scalar(
            "histogram_quantile(0.95, sum by (le) (rate("
            f"istio_request_duration_milliseconds_bucket{{{workload}}}[{window}])))"
        )
        return StepMetrics(
            requests=requests or 0.0,
            error_rate=errors if errors is not None else 0.0,
            p95_ms=p95,
            stable_error_rate=baseline_errors,
        )


@dataclass
class RolloutReport:
    strategy: str
    image: str
    previous_image: str
    started_at: str
    status: str = "running"
    steps: list[dict] = field(default_factory=list)
    finished_at: str | None = None


class Rollout:
    def __init__(
        self,
        kubectl: Kubectl,
        prometheus: Prometheus,
        thresholds: Thresholds,
        step_seconds: int,
        analysis_window: str,
        max_waits: int = 3,
    ):
        self.k = kubectl
        self.prom = prometheus
        self.thresholds = thresholds
        self.step_seconds = step_seconds
        self.window = analysis_window
        self.max_waits = max_waits

    def _analyze(self, report: RolloutReport, phase: str, weight: int) -> bool:
        for attempt in range(self.max_waits + 1):
            self._sleep(self.step_seconds)
            if not self.prom.url:
                report.steps.append(
                    {"phase": phase, "weight": weight, "skipped": "нет Prometheus"}
                )
                return True
            metrics = self.prom.step_metrics(self.window, self.k.namespace)
            decision = evaluate(metrics, self.thresholds)
            step = {
                "phase": phase,
                "weight": weight,
                "attempt": attempt,
                **asdict(metrics),
                "passed": decision.passed,
                "reasons": decision.reasons,
            }
            report.steps.append(step)
            print(json.dumps(step, ensure_ascii=False), flush=True)
            low_traffic = metrics.requests < self.thresholds.min_requests
            if decision.passed:
                return True
            if not low_traffic:
                return False
        # Трафика так и не хватило для статистики: не блокируем выкладку в
        # тихие часы, но фиксируем это в отчете.
        report.steps[-1]["accepted_without_traffic"] = True
        return True

    def _sleep(self, seconds: int) -> None:
        if not self.k.dry_run:
            time.sleep(seconds)

    def start(
        self, image: str, strategy: str, steps: list[int], shadow: bool
    ) -> RolloutReport:
        report = RolloutReport(
            strategy=strategy,
            image=image,
            previous_image=self.k.image(STABLE),
            started_at=_now(),
        )
        stable_replicas = max(self.k.replicas(STABLE), 1)
        canary_replicas = (
            stable_replicas
            if strategy == "blue-green"
            else max(1, stable_replicas // 4)
        )
        try:
            self.k.set_image(CANARY, image)
            self.k.scale(CANARY, canary_replicas)
            self.k.wait(CANARY)
            if shadow:
                self.k.patch_routes(0, mirror=True)
                if not self._analyze(report, "shadow", 0):
                    return self._rollback(report)
                self.k.patch_routes(0, mirror=False)
            for weight in plan_steps(strategy, steps):
                self.k.patch_routes(weight, mirror=False)
                if not self._analyze(report, strategy, weight):
                    return self._rollback(report)
            self._promote(image)
            report.status = "promoted"
        except subprocess.CalledProcessError as exc:
            report.steps.append({"phase": "error", "error": str(exc)})
            return self._rollback(report)
        report.finished_at = _now()
        return report

    def _promote(self, image: str) -> None:
        self.k.set_image(STABLE, image)
        self.k.wait(STABLE, timeout="600s")
        self.k.patch_routes(0, mirror=False)
        self.k.scale(CANARY, 0)
        self.k.annotate(STABLE, credit_scoring_last_rollout=_now())

    def _rollback(self, report: RolloutReport) -> RolloutReport:
        print("ROLLBACK: трафик возвращается на stable", flush=True)
        self.k.patch_routes(0, mirror=False)
        self.k.scale(CANARY, 0)
        report.status = "rolled_back"
        report.finished_at = _now()
        return report

    def verify(
        self, duration: int, interval: int, max_failures: int = 2
    ) -> RolloutReport:
        """Пост-деплойный мониторинг stable: N подряд неудачных проверок при
        достаточном трафике - статус degraded (CI запускает rollback)."""
        report = RolloutReport("verify", self.k.image(STABLE), "", _now())
        failures = 0
        deadline = time.monotonic() + duration
        while True:
            self._sleep(interval)
            if not self.prom.url:
                report.steps.append({"phase": "verify", "skipped": "нет Prometheus"})
                break
            metrics = self.prom.step_metrics(
                self.window, self.k.namespace, STABLE, None
            )
            decision = evaluate(metrics, self.thresholds)
            enough_traffic = metrics.requests >= self.thresholds.min_requests
            failures = failures + 1 if (enough_traffic and not decision.passed) else 0
            step = {
                "phase": "verify",
                **asdict(metrics),
                "passed": decision.passed or not enough_traffic,
                "reasons": decision.reasons,
            }
            report.steps.append(step)
            print(json.dumps(step, ensure_ascii=False), flush=True)
            if failures >= max_failures:
                report.status = "degraded"
                report.finished_at = _now()
                return report
            if time.monotonic() >= deadline:
                break
        report.status = "healthy"
        report.finished_at = _now()
        return report

    def rollback(self, to_previous_release: bool) -> RolloutReport:
        """Ручной/аварийный откат: canary выключается; при необходимости stable
        откатывается на предыдущую ревизию Deployment."""
        report = RolloutReport("rollback", "", self.k.image(STABLE), _now())
        self.k.patch_routes(0, mirror=False)
        self.k.scale(CANARY, 0)
        if to_previous_release:
            self.k.run("rollout", "undo", f"deployment/{STABLE}")
            self.k.wait(STABLE, timeout="600s")
        report.image = self.k.image(STABLE)
        report.status = "rolled_back"
        report.finished_at = _now()
        return report


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_report(report: RolloutReport, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"rollout_{report.started_at.replace(':', '')}.json"
    path.write_text(
        json.dumps(asdict(report), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        lines = [
            f"### Rollout: {report.status}",
            "",
            f"- стратегия: `{report.strategy}`",
            f"- образ: `{report.image}` (был `{report.previous_image}`)",
            "",
            "| фаза | вес canary | запросы | 5xx | p95, мс | итог |",
            "|---|---|---|---|---|---|",
        ]
        for step in report.steps:
            error_rate = step.get("error_rate")
            p95 = step.get("p95_ms")
            phase, weight, requests = (
                step.get("phase"),
                step.get("weight", ""),
                step.get("requests", 0),
            )
            lines.append(
                f"| {phase} | {weight} | {requests:.0f} | "
                f"{'' if error_rate is None else f'{error_rate:.3%}'} | "
                f"{'' if p95 is None else f'{p95:.1f}'} | "
                f"{'ok' if step.get('passed', True) else '; '.join(step.get('reasons', []))} |"
            )
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Canary / blue-green выкладка через Istio"
    )
    parser.add_argument("--namespace", default="credit-scoring")
    parser.add_argument("--prometheus-url", default=os.environ.get("PROMETHEUS_URL"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/rollout"))
    parser.add_argument(
        "--dry-run", action="store_true", help="Печатать команды kubectl без выполнения"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    start = sub.add_parser("start")
    start.add_argument("--image", required=True)
    start.add_argument("--strategy", choices=["canary", "blue-green"], default="canary")
    start.add_argument("--steps", default="10,25,50,100")
    start.add_argument("--step-seconds", type=int, default=120)
    start.add_argument("--analysis-window", default="2m")
    start.add_argument("--no-shadow", action="store_true")
    start.add_argument(
        "--max-error-rate", type=float, default=Thresholds.max_error_rate
    )
    start.add_argument("--max-p95-ms", type=float, default=Thresholds.max_p95_ms)
    start.add_argument("--min-requests", type=int, default=Thresholds.min_requests)

    back = sub.add_parser("rollback")
    back.add_argument(
        "--undo-stable", action="store_true", help="kubectl rollout undo для stable"
    )

    check = sub.add_parser("verify", help="Мониторинг stable после выкладки")
    check.add_argument("--duration", type=int, default=600)
    check.add_argument("--interval", type=int, default=60)
    check.add_argument("--analysis-window", default="2m")
    check.add_argument(
        "--max-error-rate", type=float, default=Thresholds.max_error_rate
    )
    check.add_argument("--max-p95-ms", type=float, default=Thresholds.max_p95_ms)
    check.add_argument("--min-requests", type=int, default=Thresholds.min_requests)

    args = parser.parse_args()
    kubectl = Kubectl(args.namespace, dry_run=args.dry_run)
    prometheus = Prometheus(None if args.dry_run else args.prometheus_url)

    if args.command == "rollback":
        rollout = Rollout(kubectl, prometheus, Thresholds(), 0, "2m")
        report = rollout.rollback(args.undo_stable)
    elif args.command == "verify":
        thresholds = Thresholds(
            max_error_rate=args.max_error_rate,
            max_p95_ms=args.max_p95_ms,
            min_requests=args.min_requests,
        )
        rollout = Rollout(kubectl, prometheus, thresholds, 0, args.analysis_window)
        report = rollout.verify(args.duration, args.interval)
    else:
        thresholds = Thresholds(
            max_error_rate=args.max_error_rate,
            max_p95_ms=args.max_p95_ms,
            min_requests=args.min_requests,
        )
        rollout = Rollout(
            kubectl, prometheus, thresholds, args.step_seconds, args.analysis_window
        )
        steps = [int(item) for item in args.steps.split(",") if item.strip()]
        report = rollout.start(
            args.image, args.strategy, steps, shadow=not args.no_shadow
        )

    path = _write_report(report, args.report_dir)
    print(f"Отчет: {path}; статус: {report.status}")
    # Для start откат - провал выкладки (CI должен покраснеть); для rollback - успех.
    expected = {"rollback": "rolled_back", "verify": "healthy"}.get(
        args.command, "promoted"
    )
    return 0 if report.status == expected else 1


if __name__ == "__main__":
    sys.exit(main())
