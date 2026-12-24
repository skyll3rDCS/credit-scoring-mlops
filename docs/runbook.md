# Runbook: кредитный скоринг

Реакция на алерты Prometheus и Loki. Имена разделов совпадают с `alertname`
(на них ссылается `runbook_url` в правилах). Дашборды Grafana: Credit Scoring
API, Model Drift, Infrastructure, Logs.

Общие команды:

```bash
kubectl -n credit-scoring get pods,hpa
kubectl -n credit-scoring logs deploy/credit-scoring-api --tail=100
kubectl -n credit-scoring rollout undo deploy/credit-scoring-api   # ручной откат
```

Ручной откат целиком (трафик на stable, canary в ноль, stable на прошлую
ревизию) запускает workflow `rollback` (Actions -> rollback -> environment).

## Доступность API

### creditapidown

Нет ни одного живого инстанса API.

1. `kubectl -n credit-scoring describe deploy/credit-scoring-api` - смотреть
   Events: ImagePullBackOff (нет образа или прав на registry), Pending
   (нехватка нод группы `cpu-inference`), CrashLoopBackOff.
2. Если падение началось сразу после выкладки - workflow `rollback`.
3. Проверить Redis и ingress: `kubectl -n ingress-nginx get pods`,
   `kubectl -n credit-scoring get pods -l app.kubernetes.io/name=redis`.

### creditmodelnotloaded

Под жив, но модель ONNX не загрузилась (readiness `/ready` отдает 503).

1. Логи пода: причина в событии `model_loaded` (нет файла, битый ONNX).
2. Сверить `MODEL_A_PATH` в ConfigMap `credit-scoring-api-config` с содержимым
   образа: `kubectl exec deploy/credit-scoring-api -- ls /app/models/onnx`.
3. Если образ собран без моделей - упала стадия `dvc pull` в CI.

### creditapireplicasunavailable

Часть реплик недоступна дольше нескольких минут.

1. `kubectl -n credit-scoring get pods -o wide` - на каких нодах.
2. Если поды Pending - проверить автоскейлер node group `cpu-inference`
   (`min/max` в `infrastructure/environments/*/env.tf`).
3. Если поды убивает OOM - см. `creditcontainermemorynearlimit`.

### creditpodcrashlooping

Под перезапускается. `kubectl logs <pod> --previous` покажет причину прошлого
запуска. Частые причины: ошибка конфигурации (пустой секрет `REDIS_URL`),
провал liveness.

### creditapihpamaxedout

HPA уперся в `maxReplicas`, нагрузка выше расчетной.

1. Дашборд API: RPS и p95. Если p95 в SLO - поднять `maxReplicas` в
   `deployment/kubernetes/overlays/<env>/patches/hpa.yaml`.
2. Если p95 растет - см. `creditapicpu...` и `creditapilatencycritical`.
3. Проверить, не уперся ли автоскейлер нод в `max_size`.

### creditcontainermemorynearlimit

Память контейнера близка к лимиту, вероятен OOMKill.

1. `kubectl top pod -n credit-scoring`.
2. Для API поднять лимит в `deployment/kubernetes/base/api/deployment.yaml`
   (сейчас 384Mi) и заново прогнать нагрузку.
3. Для джоб (drift, retrain) - лимиты в их манифестах.

### creditcputhrottling

Контейнер упирается в лимит CPU.

1. API: под 1 vCPU / 1 воркер держит около 1300 RPS (см. отчет бенчмарка).
   Троттлинг означает, что HPA не успевает. Проверить `behavior` HPA.
2. Не добавлять воркеры в под: второй воркер требует второй vCPU, а один
   воркер на двух vCPU быстрее не становится (GIL).

### creditredisdown

Redis недоступен. API продолжает отвечать без кеша, растет латентность и
нагрузка на инференс.

1. `kubectl -n credit-scoring logs deploy/redis`, `describe pod`.
2. Проверить секрет `credit-scoring-secrets`: ключ `REDIS_PASSWORD` должен
   совпадать у API и Redis (оба из Lockbox).
3. Redis без персистентности: перезапуск безопасен, кеш просто холодный.

## Качество ответов

### creditapihigherrorrate

Доля ответов 5xx выше порога.

1. Дашборд API, панель ошибок, и логи: `{app="credit-scoring-api"} | json | level="ERROR"`.
2. Если рост совпал с выкладкой - workflow `rollback`.
3. Если ошибки `shadow` - это не влияет на клиентов, см. `creditshadowmodelfailing`.

### creditapilatencyslobreach

p95 `/predict` хуже SLO 50 мс.

1. Разложить по дашборду: время инференса (`credit_inference_seconds`), кеш
   (просел hit ratio - холодный кеш после выкладки), очередь (CPU throttling).
2. Проверить число реплик и RPS на под: выше 1300 RPS на под p95 выходит за SLO.

### creditapilatencycritical

p99 сильно выше нормы. Те же шаги, плюс проверить выбросы по подам: один
перегруженный под портит перцентиль (topology spread и PDB должны это сглаживать).

### creditapinotraffic

Полчаса нет запросов. Либо нет клиентов, либо трафик не доходит.

1. Проверить ingress: `kubectl -n ingress-nginx logs deploy/ingress-nginx-controller --tail=50`.
2. DNS и сертификат: `kubectl -n credit-scoring describe ingress`.
3. Если ingress жив, а запросов нет - уточнить у владельцев продукта, ожидается ли трафик.

### creditpredictionrateshift

Доля прогнозов «дефолт» заметно изменилась. Это ранний признак дрифта или
поломки признаков.

1. Дашборд Model Drift: PSI и список признаков со сдвигом.
2. Сравнить распределение входных признаков с эталоном в отчете Evidently
   (`s3://<reports>/drift/latest/`).
3. Если сдвиг подтверждается - решение за мониторингом дрифта, ручное
   переобучение не запускать раньше, чем отработает DAG.

### creditcacheerrors

Ошибки обращения к Redis. API отвечает корректно, но кеш не используется.

1. Метрика `credit_cache_requests_total{result="error"}`.
2. Проверить доступность Redis и лимит памяти (`allkeys-lru` вытесняет, это
   не ошибка; ошибка - это таймаут или отказ сети).

### creditshadowdisagreement

Shadow-модель расходится с основной чаще обычного. Ожидаемо сразу после
выкладки новой shadow-версии; иначе признак деградации кандидата.

1. Дашборд: `credit_shadow_probability_abs_diff`.
2. Если кандидат готовился к выкладке - не продвигать его, пока расхождение
   не объяснено (другая предобработка, битый файл модели).

### creditcanaryhigherrorrate

Canary-версия отвечает 5xx. `rollout.py` откатывает canary сам. Если алерт
пришел после завершения выкладки - canary уже в stable, нужен workflow `rollback`.

## Дрифт модели

### creditdatadriftdetected

Доля признаков со сдвигом превысила порог.

1. Отчет Evidently: `s3://<reports>/drift/latest/report.html`.
2. Если статус `covariate_shift` без падения качества - наблюдать.
3. Если `covariate_shift_with_decay` - переобучение запустит DAG само
   (триггер `drift`).

### creditpredictiondrifthigh

PSI вероятности выше 0.25. Модель выдает заметно другое распределение
оценок риска. Проверить дашборд и отчет; переобучение рекомендуется.

### creditpredictiondriftmoderate

PSI в зоне наблюдения (0.1-0.25). Действий не требует, смотреть динамику.

### creditconceptdrift

Качество упало при стабильных признаках: изменилась зависимость между
признаками и дефолтом. Самый сильный повод для переобучения, DAG запускает его
автоматически.

### creditmodelperformancedecay

ROC-AUC на размеченных данных ниже эталона больше чем на 0.03. Эталон - AUC
текущего champion. Переобучение рекомендуется.

### creditretrainingrecommended

Сводка мониторинга рекомендует переобучение. Проверить, что DAG
`credit_scoring_retraining` запустился (Airflow UI) и дошел до `retrain`.
Если DAG не стартовал - см. `creditretrainingpipelinefailed`.

### creditdriftmonitorstale

CronJob `drift-monitor` не отрабатывал больше 3 часов.

1. `kubectl -n mlops get cronjob,jobs` и логи последней джобы.
2. Частые причины: Loki недоступен, нет доступа к бакету `reports`, образ
   trainer не пуллится.

### creditdriftwindowtoosmall

В окне анализа слишком мало заявок: выводы о дрифте ненадежны. Проверить,
пишутся ли логи предсказаний (см. `creditpredictionlogsmissing`).

## Логи

### creditapierrorlogsspike

Всплеск ERROR-логов. `{app="credit-scoring-api"} | json | level="ERROR"` -
смотреть `message` и `event`. Если совпало с выкладкой - откат.

### creditapiunhandledexception

Необработанные исключения (traceback в логах). Это дефект сервиса: завести
issue с traceback, при влиянии на клиентов - откат.

### creditmodelloadfailedlog

Под не смог загрузить ONNX. См. `creditmodelnotloaded`.

### creditapi5xxinaccesslog

5xx в access-логе ingress. Подтверждает `creditapihigherrorrate` независимым
источником. Если метрики молчат, а лог показывает 5xx - проблема в сборе
метрик, а не в сервисе.

### creditshadowmodelfailing

Shadow-модель падает на реальном трафике. На клиентов не влияет. Убрать
`SHADOW_MODEL_PATH` из ConfigMap или починить файл модели.

### creditpredictionlogsmissing

Запросы есть, а событий `prediction` в Loki нет. Джоба дрифта остается без
данных. Проверить Alloy: `kubectl -n monitoring logs ds/alloy --tail=50`,
и что у пода API есть лейбл `app.kubernetes.io/name`.

## Пайплайн переобучения

### creditretrainingpipelinefailed

Последний запуск DAG завершился ошибкой (`credit_retraining_last_status == 0`).

1. Airflow UI: упавшая задача и ее лог.
2. `check_triggers` падает - нет доступа к S3 или MLflow.
3. `retrain` падает - смотреть лог пода `credit-retrain` в namespace `mlops`:
   чаще всего это quality gate (`gate_passed: false` - это не ошибка, а
   отказ кандидату) или нехватка памяти.
4. `release` падает - секрет `github-release` или права токена.
