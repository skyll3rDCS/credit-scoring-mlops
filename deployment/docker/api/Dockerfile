# syntax=docker/dockerfile:1.7
# Образ API: ONNX Runtime + FastAPI. Модели попадают в образ только через
# dvc pull по хешам из dvc.lock, а не копированием из рабочей копии.
#
# Локально (remote localstore = ./dvc-storage в контексте сборки):
#   docker build -f deployment/docker/api/Dockerfile -t credit-scoring-api .
# В CI (remote yandex = Object Storage, ключи передаются секретом BuildKit):
#   docker build --build-arg DVC_REMOTE=yandex \
#     --secret id=aws_credentials,src=$HOME/.aws/credentials ...

ARG PYTHON_IMAGE=python:3.11-slim-bookworm

# ---------- 1. зависимости инференса в отдельном venv ----------
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements/api.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /tmp/requirements.txt \
    && find /opt/venv -depth -type d \( -name tests -o -name __pycache__ \) -exec rm -rf {} + \
    && pip uninstall -y pip setuptools wheel

# ---------- 2. версия моделей из DVC ----------
FROM ${PYTHON_IMAGE} AS models
ARG DVC_VERSION=3.67.1
ARG DVC_REMOTE=localstore
ARG DVC_TARGETS="models/onnx/model.onnx models/onnx/model_int8_dynamic.onnx models/onnx/model_int8_static.onnx models/onnx/model_pruned.onnx models/onnx/model_pruned_int8.onnx"
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --disable-pip-version-check "dvc[s3]==${DVC_VERSION}"
WORKDIR /repo
COPY .dvc/config .dvc/config
COPY dvc.yaml dvc.lock params.yaml ./
RUN --mount=type=bind,target=/ctx \
    --mount=type=secret,id=aws_credentials,required=false \
    set -eu; \
    dvc config --local core.no_scm true; \
    dvc config --local core.analytics false; \
    if [ "$DVC_REMOTE" = "localstore" ]; then \
        dvc remote modify --local localstore url /ctx/dvc-storage; \
    fi; \
    AWS_SHARED_CREDENTIALS_FILE=/run/secrets/aws_credentials \
        dvc pull --remote "$DVC_REMOTE" $DVC_TARGETS; \
    ls -la models/onnx

# ---------- 3. runtime ----------
FROM ${PYTHON_IMAGE} AS runtime
ARG APP_VERSION=dev
ARG VCS_REF=unknown
LABEL org.opencontainers.image.title="credit-scoring-api" \
      org.opencontainers.image.description="Credit scoring MLP served with ONNX Runtime" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PROJECT_ROOT=/app \
    MODEL_A_PATH=/app/models/onnx/model.onnx \
    APP_VERSION=${APP_VERSION}
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=models /repo/models/onnx /app/models/onnx
COPY params.yaml ./params.yaml
COPY src/credit_scoring/__init__.py src/credit_scoring/config.py ./src/credit_scoring/
COPY src/credit_scoring/data/__init__.py src/credit_scoring/data/schema.py ./src/credit_scoring/data/
COPY src/credit_scoring/models/__init__.py src/credit_scoring/models/encoder.py ./src/credit_scoring/models/
COPY src/credit_scoring/optimization/__init__.py src/credit_scoring/optimization/onnx_utils.py ./src/credit_scoring/optimization/
COPY src/credit_scoring/serving ./src/credit_scoring/serving
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["uvicorn", "credit_scoring.serving.app:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--timeout-graceful-shutdown", "20"]
