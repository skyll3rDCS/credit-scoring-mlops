# syntax=docker/dockerfile:1.7
# Frontend: статическая форма скоринга. Стадия build подставляет версию и
# заранее сжимает файлы (nginx отдает их через gzip_static без сжатия на лету).

FROM alpine:3.21 AS build
ARG APP_VERSION=dev
WORKDIR /site
COPY frontend/ ./
RUN sed -i "s/__APP_VERSION__/${APP_VERSION}/g" index.html \
    && find . -type f \( -name '*.html' -o -name '*.css' -o -name '*.js' \) \
       -exec gzip -k -9 {} \;

FROM nginxinc/nginx-unprivileged:1.29-alpine AS runtime
ARG APP_VERSION=dev
LABEL org.opencontainers.image.title="credit-scoring-frontend" \
      org.opencontainers.image.version="${APP_VERSION}"
ENV API_UPSTREAM=credit-scoring-api:8000
# Базовый образ еще несет brotli-libs 1.2.0-r0. CVE-2026-111497 закрыт в 1.2.1-r0.
USER root
RUN apk add --no-cache "brotli-libs=1.2.1-r0"
COPY deployment/docker/frontend/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /site /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
