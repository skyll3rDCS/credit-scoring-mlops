# Промышленное развертывание кредитной скоринговой системы

Отказоустойчивый контур скоринга заявок на кредитные карты (датасет UCI Default of Credit Card Clients) с полным MLOps-циклом: обучение, ONNX, доставка в Kubernetes, мониторинг, дрифт и переобучение.

Архитектура описана в [docs/architecture.md](docs/architecture.md), реакция на алерты — в [docs/runbook.md](docs/runbook.md), цифры бенчмарка — в [reports/benchmark/BENCHMARK.md](reports/benchmark/BENCHMARK.md).

## Что сделано

| Этап | Где смотреть |
| --- | --- |
| MLP [256, 128, 64], экспорт в ONNX, проверка совпадения с PyTorch, квантизация и прунинг | `src/credit_scoring/models`, `src/credit_scoring/optimization`, `dvc.yaml` |
| Бенчмарк инференса и HTTP-нагрузка, выбор размера пода | `reports/benchmark/BENCHMARK.md`, `scripts/loadtest.sh` |
| Terraform (Yandex Cloud): сеть, Managed Kubernetes, Object Storage, мониторинг, remote state | `infrastructure/` |
| Образы API, frontend и trainer (многостадийная сборка, модели через `dvc pull`) | `deployment/docker/` |
| Kubernetes: Deployment, HPA, PDB, NetworkPolicy, ConfigMap, Secret, Ingress, Istio canary | `deployment/kubernetes/` |
| CI/CD: lint, тесты, сканирование, сборка, staging, canary в production, откат | `.github/workflows/` |
| Prometheus, Grafana, Loki, алерты | `monitoring/`, `docs/runbook.md` |
| Дрифт (Evidently), реестр моделей MLflow, A/B и shadow | `src/credit_scoring/monitoring`, `src/credit_scoring/serving` |
| Переобучение по триггерам (Airflow) и quality gate | `airflow/dags/`, `src/credit_scoring/retraining` |

Seldon Core не используется. Canary, blue-green и shadow закрывает Istio, версии моделей хранит MLflow. Второй control plane для одного сервиса только усложнил бы эксплуатацию.

## Результат модели

На отложенном тесте ROC-AUC 0.7767. Расхождение вероятностей PyTorch и ONNX не больше 1.2e-7.

Для продакшена выбран вариант `pruned` (80 КБ, ROC-AUC 0.7778). Под API — 1 vCPU и один процесс uvicorn: около 1400 RPS при p95 36 мс. Второй vCPU на тот же процесс почти ничего не дает из-за GIL. Пик 500 RPS закрывают две реплики и HPA по CPU 70%. GPU для инференса этой сети не нужен.

В сервисе вариант A — эталон `fp32`, вариант B — `pruned_int8`. Доля трафика на B задается `AB_TRAFFIC_SHARE_B`. Один и тот же `client_id` всегда попадает в одну группу.

## Локальный запуск

Нужны Python 3.11, Docker и свободные порты 8000, 8080, 3000, 9090.

```bash
make install
make test
make compose-up
make smoke
```

После `make compose-up`:

- API: http://localhost:8000 (`/health`, `/ready`, `/predict`, `/model`, `/metrics`)
- форма: http://localhost:8080
- Grafana: http://localhost:3000 (admin / admin)
- Prometheus: http://localhost:9090

Пример запроса:

```bash
curl -s http://localhost:8000/predict -H 'content-type: application/json' -d '{
  "LIMIT_BAL": 200000, "SEX": 2, "EDUCATION": 2, "MARRIAGE": 1, "AGE": 35,
  "PAY_0": 0, "PAY_2": 0, "PAY_3": 0, "PAY_4": 0, "PAY_5": 0, "PAY_6": 0,
  "BILL_AMT1": 50000, "BILL_AMT2": 48000, "BILL_AMT3": 46000,
  "BILL_AMT4": 44000, "BILL_AMT5": 42000, "BILL_AMT6": 40000,
  "PAY_AMT1": 2000, "PAY_AMT2": 2000, "PAY_AMT3": 2000,
  "PAY_AMT4": 2000, "PAY_AMT5": 2000, "PAY_AMT6": 2000,
  "client_id": "demo-1"
}'
```

Джоба дрифта по логам стенда (нужен уже накопленный трафик):

```bash
docker compose --profile jobs run --rm drift
```

Полный цикл обучения с нуля: `make dvc`. Сырой CSV берется из `data/raw`, из соседнего каталога или скачивается с UCI.

## Проверки

```bash
make lint          # black, flake8, bandit
make test          # pytest
make manifests     # kustomize build трех оверлеев
make tf-validate   # terraform fmt и validate
```

DAG Airflow проверяется отдельно, в окружении из `requirements/airflow.txt`:

```bash
pip install -r requirements/airflow.txt
AIRFLOW_HOME=$(mktemp -d) pytest -q airflow/tests
```

## Инфраструктура

Каталоги `infrastructure/environments/staging` и `production` поднимают одну и ту же схему. Отличия (размер нод, реплики, Airflow только в production) лежат в `env.tf`.

Порядок первого запуска:

1. Заполнить `infrastructure/bootstrap/terraform.tfvars` по образцу `terraform.tfvars.example`.
2. `infrastructure/scripts/bootstrap-state.sh` — бакет state, блокировки в YDB, `backend.hcl`.
3. Заполнить `terraform.tfvars` окружения (`cloud_id`, `folder_id`, `bucket_prefix`, `domain`, `admin_cidrs`, `telegram_chat_id`, `git_repository_url`). `admin_cidrs` не может быть `0.0.0.0/0`.
4. `terraform init -backend-config=backend.hcl && terraform apply` в каталоге окружения.
5. `infrastructure/scripts/bootstrap-eso.sh <staging|production>` — ключ External Secrets и файл `deployment/kubernetes/overlays/<env>/lockbox.env`.

Группы нод: `system`, `cpu-inference` (поды API), `cpu-batch` (дрифт и переобучение, preemptible), `gpu` (с нуля, бенчмарк и обучение).

Дальше инфраструктуру меняет workflow `terraform`: plan на pull request, apply из `main` после подтверждения environment.

## Выкладка приложения

Workflow `ci-cd` на pull request гоняет lint, тесты, bandit, pip-audit, gitleaks, trivy, checkov и kubeconform, собирает образы без публикации. В `main` публикует образы в Yandex Container Registry и выкатывает staging, затем production.

Production идет через подтверждение. Новый образ сначала получает canary: зеркало трафика, затем веса 10/25/50/100. На каждом шаге `src/credit_scoring/deploy/rollout.py` смотрит долю 5xx и p95 в Prometheus. При нарушении порога трафик возвращается на stable. После успешного мониторинга алиас `champion` в MLflow переключается на выкаченную модель. Ручной откат — workflow `rollback`.

Для workflow нужны переменные репозитория `YC_REGISTRY_ID`, `YC_FOLDER_ID`, `YC_CLUSTER_ID` (у environment `staging` и `production` свои), `APP_URL`, `PRODUCTION_REPORTS_BUCKET` и секреты доступа сервисного аккаунта CI и ключей DVC. Образцы без секретов: `infrastructure/environments/*/terraform.tfvars.example`.

## Переобучение

Раз в час Airflow (`airflow/dags/credit_scoring_retraining.py`) читает сводку дрифта и манифест новых размеченных батчей. Обучение стартует, если сработал дрифт, просело качество, накопилось от 5000 новых строк, модели больше 30 дней или запуск ручной (`force=true`).

Обучение, quality gate, `dvc push` и регистрация `challenger` выполняются в одном поде. `dvc.lock` публикуется в бакет отчетов. Workflow `retrain-release` открывает pull request. После merge `ci-cd` собирает образ уже с новой моделью и выкатывает его canary.
