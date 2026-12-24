# Архитектура

Кредитный скоринг: один сервис инференса, отдельные контуры обучения и наблюдаемости. Staging и production — два кластера Managed Kubernetes в Yandex Cloud с одинаковым составом namespace.

```mermaid
flowchart LR
  client[Клиент] --> ingress[ingress-nginx]
  ingress --> istio[Istio VirtualService]
  istio --> stable[API stable]
  istio --> canary[API canary]
  stable --> redis[(Redis)]
  stable --> loki[Loki]
  loki --> drift[CronJob дрифта]
  drift --> s3[(Object Storage)]
  drift --> prom[Prometheus]
  prom --> airflow[Airflow]
  airflow --> trainer[Под переобучения]
  trainer --> s3
  trainer --> mlflow[MLflow]
  trainer --> github[GitHub retrain-release]
  github --> registry[Container Registry]
  registry --> istio
```

## Сервис инференса

Образ `credit-scoring-api` содержит ONNX Runtime и FastAPI. Веса в образ попадают только через `dvc pull` по хешам из `dvc.lock`, а не копией из рабочей директории. В рантайме нет torch, sklearn и pandas: предобработка заявки идет на numpy (`encode_records`) и совпадает с обучающим путем.

Запрос `POST /predict`:

1. Признаки собираются в 43 входа сети.
2. `client_id` по SHA-256 определяет группу A или B. Заголовок `x-model-variant` форсирует группу.
3. Вероятность ищется в Redis по хешу признаков и версии модели. Ошибка Redis не роняет запрос.
4. ONNX Runtime считает вероятность, порог 0.5 дает класс.
5. Если задана shadow-модель, она считает тот же запрос, ответ клиенту не меняется, расхождение пишется в метрики.
6. Событие `prediction` уходит в лог JSON. Доля событий с признаками задается `prediction_log_sample_rate`. По этим логам в Loki строится окно дрифта.

Под: 1 vCPU, 384 МиБ, QoS Guaranteed, `readOnlyRootFilesystem`, пользователь 10001. HPA 2–12 реплик в production (в staging 1–3) по CPU 70%. PDB не дает выкатке погасить все поды. Rolling update: `maxUnavailable: 0`.

Frontend — nginx со статической формой. Проксирует `/api/` на сервис API и не подменяет заголовок `Host`, чтобы VirtualService Istio применился к вызову.

## Сеть и доставка

В кластере три рабочих namespace.

- `credit-scoring` — API, frontend, Redis. Pod Security Standard `restricted`, default-deny NetworkPolicy, mTLS STRICT.
- `mlops` — MLflow, CronJob дрифта, поды задач Airflow.
- `monitoring` — kube-prometheus-stack, Loki, Alloy, Pushgateway. Ставит Terraform через Helm.

Вход снаружи: ingress-nginx на зарезервированном IP, сертификат cert-manager, лимит RPS на Ingress. Рядом с ingress работает sidecar Istio, поэтому маршрут снаружи тоже подчиняется весам canary.

Выкладка новой версии не меняет stable сразу. CI подставляет новый тег только в Deployment canary (в покое 0 реплик). `rollout.py` поднимает canary, включает зеркало трафика, затем переносит вес и после 100% записывает тот же образ в stable. Метрики шага берутся из `istio_requests_total`. Откат выключает зеркало, масштабирует canary в ноль и при необходимости делает `rollout undo` stable.

Секреты в git не хранятся. External Secrets Operator читает Lockbox. Авторизованный ключ ESO создает `bootstrap-eso.sh` и кладет его в кластер мимо Terraform state. Имена бакетов и идентификаторы секретов попадают в манифесты через `lockbox.env` и replacements kustomize. В кластер этот файл не применяется.

## Данные и модели

DVC-пайплайн (`dvc.yaml`): загрузка CSV, разбиение, обучение, экспорт ONNX и проверка, квантизация и прунинг, бенчмарк. Новые размеченные заявки добавляются списком `data.labeled_batches` в `params.yaml`, поэтому состав обучающей выборки зафиксирован в `dvc.lock`.

MLflow (`credit-scoring-nn`) хранит версии ONNX и алиасы `champion`, `challenger`, `previous_champion`. В тегах версии лежат ROC-AUC, вариант и md5 артефакта из `dvc.lock`.

Quality gate перед регистрацией challenger проверяет отчет валидации ONNX, порог ROC-AUC 0.75, отставание от champion не больше 0.005, p95 латентности одной заявки, диапазон вероятностей и рост риска при росте просрочки `PAY_0`.

## Дрифт и переобучение

CronJob `drift-monitor` каждый час забирает признаки из логов Loki за сутки, сравнивает их с обучающей выборкой через Evidently и PSI и пушит метрики в Pushgateway. Статусы: `stable`, `covariate_shift`, `concept_drift`, `covariate_shift_with_decay`. Сводка пишется в `s3://<reports>/drift/latest/`.

Airflow с KubernetesExecutor живет в namespace `airflow` (Helm, только production) и запускает поды в `mlops`. DAG `credit_scoring_retraining` в :30 каждого часа вызывает решение о переобучении. Достаточно одной причины: рекомендация дрифта, падение качества, от 5000 новых размеченных строк, 30 дней без обучения, ручной `force`.

Если причина есть, один под делает `dvc repro`, quality gate, `dvc push` и регистрацию challenger. Так сделано потому, что новый `dvc.lock` существует только внутри пода. Под публикует lock и отчеты в `s3://<reports>/runs/<id>/` и шлет `repository_dispatch`. Workflow `retrain-release` проверяет, что gate пройден и что в `params.yaml` изменился только список батчей, затем открывает pull request. Merge запускает обычный `ci-cd`: образ собирается уже с новым lock, canary проверяет его на живом трафике, и только после этого алиас champion переезжает.

Ошибка DAG поднимает `credit_retraining_last_status=0` и алерт `CreditRetrainingPipelineFailed`.

## Наблюдаемость

Prometheus снимает метрики API с эндпоинта Istio `:15020` (PodMonitor), Redis — через exporter, джобы — через Pushgateway. Запись правил считает долю 5xx, p95 и p99, долю дефолтов, hit ratio кеша и согласие shadow.

Loki хранит чанки в Object Storage. Alloy на каждой ноде забирает логи контейнеров, достает уровень из JSON и вешает лейблы `namespace`, `app`, `track`. Правила Loki ловят всплеск ERROR, необработанные исключения и пропажу событий `prediction`.

Alertmanager в кластере ходит в Telegram (токен из Lockbox). Локальный стенд шлет webhook в контейнер `alert-sink`. У каждого алерта есть `runbook_url` на раздел [docs/runbook.md](runbook.md).

Дашборды Grafana генерирует `scripts/build_dashboards.py`, правила Prometheus — `scripts/render_prometheus_rules.py`. CI проверяет, что закоммиченные JSON совпадают с генератором.

## Почему так, а не Seldon

Задание допускает Seldon Core как опцию. Для одного модели и одного сервиса его роль уже занята:

- версии и алиасы — MLflow;
- канарейка, blue-green и зеркало — Istio и `rollout.py`;
- A/B двух ONNX в одном процессе — роутер по `client_id`, без двух полных графов;
- shadow — второй файл в том же поде, ответ клиенту не уходит.

Отдельный модельный сервер добавил бы CRD, сетевые правила и еще один путь отката. Расширять есть куда: если моделей станет несколько и ими будут пользоваться разные команды, Seldon или KServe ставится рядом, контракт `/predict` менять не нужно.

## Локальный стенд

`docker-compose.yml` поднимает тот же API, frontend, Redis, Prometheus, Alertmanager, Loki, Alloy, Grafana и Pushgateway. Правила и дашборды монтируются из `monitoring/`, поэтому локальный стенд и кластер смотрят одни и те же алерты. Отличие одно: в кластере логи собирает Alloy с нод, локально Alloy читает socket Docker.
