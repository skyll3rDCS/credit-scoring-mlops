# syntax=docker/dockerfile:1.7
# Образ обучения и джоб: переобучение (Airflow), мониторинг дрифта (CronJob),
# бенчмарк на CPU/GPU-нодах. Внутри - CPU-сборка torch, DVC, MLflow, Evidently.
#
# GPU-вариант для бенчмарка на GPU-нодах:
#   docker build --build-arg BASE_IMAGE=nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04 \
#     --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu126 \
#     --build-arg ORT_PACKAGE=onnxruntime-gpu ...

ARG BASE_IMAGE=python:3.11-slim-bookworm

FROM ${BASE_IMAGE} AS builder
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
ARG TORCH_VERSION=2.15.0
ARG ORT_PACKAGE=onnxruntime
ARG ORT_VERSION=1.32.0
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements/ /tmp/requirements/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --index-url "${TORCH_INDEX}" "torch==${TORCH_VERSION}" \
    && pip install -r /tmp/requirements/train.txt \
    && if [ "${ORT_PACKAGE}" != "onnxruntime" ]; then \
         pip uninstall -y onnxruntime && pip install "${ORT_PACKAGE}==${ORT_VERSION}"; \
       fi \
    && find /opt/venv -depth -type d -name __pycache__ -exec rm -rf {} +

FROM ${BASE_IMAGE} AS runtime
ARG APP_VERSION=dev
LABEL org.opencontainers.image.title="credit-scoring-trainer" \
      org.opencontainers.image.version="${APP_VERSION}"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PROJECT_ROOT=/app \
    MPLCONFIGDIR=/tmp/matplotlib \
    MLFLOW_DISABLE_AGENT_HINT=1 \
    APP_VERSION=${APP_VERSION}
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app .dvc/config .dvc/config
COPY --chown=app:app dvc.yaml dvc.lock params.yaml ./
COPY --chown=app:app reports/train_metrics.json reports/train_metrics.json
COPY --chown=app:app src ./src
COPY --chown=app:app deployment/docker/trainer/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN mkdir -p data/raw data/processed models reports/drift \
    && chown -R app:app /app \
    && chmod 0755 /usr/local/bin/entrypoint.sh
USER 10001:10001
RUN dvc config --local core.no_scm true && dvc config --local core.analytics false
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["retrain"]
