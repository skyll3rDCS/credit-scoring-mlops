# Стек наблюдаемости: Prometheus + Alertmanager + Grafana (kube-prometheus-stack),
# Loki в режиме SingleBinary с хранением чанков в Object Storage, Alloy для сбора
# логов подов и Pushgateway для метрик batch-задач (дрифт, переобучение).
#
# Секреты (S3 ключи Loki, пароль Grafana, вебхуки Alertmanager) в Terraform не
# передаются: их синхронизирует External Secrets Operator из Lockbox.

resource "yandex_lockbox_secret" "grafana_admin" {
  name        = "${var.name}-grafana-admin"
  folder_id   = var.folder_id
  description = "Пароль администратора Grafana (генерируется Lockbox)"
  kms_key_id  = var.kms_key_id
  labels      = var.labels

  password_payload_specification {
    password_key        = "admin-password"
    length              = 24
    include_punctuation = false
  }
}

resource "helm_release" "kube_prometheus_stack" {
  name             = "kps"
  namespace        = var.namespace
  create_namespace = true
  repository       = "https://prometheus-community.github.io/helm-charts"
  chart            = "kube-prometheus-stack"
  version          = var.chart_versions.kube_prometheus_stack
  timeout          = 900
  atomic           = true

  values = [templatefile("${path.module}/values/kube-prometheus-stack.yaml.tftpl", {
    environment           = var.environment
    prometheus_retention  = var.prometheus_retention
    prometheus_storage    = var.prometheus_storage_size
    prometheus_replicas   = var.prometheus_replicas
    loki_url              = "http://loki-gateway.${var.namespace}.svc.cluster.local"
    grafana_host          = var.grafana_host
    grafana_allowed_cidrs = join(",", var.grafana_allowed_cidrs)
    telegram_chat_id      = var.telegram_chat_id
  })]
}

resource "helm_release" "loki" {
  name       = "loki"
  namespace  = var.namespace
  repository = "https://grafana.github.io/helm-charts"
  chart      = "loki"
  version    = var.chart_versions.loki
  timeout    = 900
  atomic     = true

  values = [templatefile("${path.module}/values/loki.yaml.tftpl", {
    bucket           = var.loki_bucket
    retention_period = var.loki_retention
    replicas         = var.loki_replicas
    alertmanager_url = "http://kps-alertmanager.${var.namespace}.svc.cluster.local:9093"
  })]

  depends_on = [helm_release.kube_prometheus_stack]
}

resource "helm_release" "alloy" {
  name       = "alloy"
  namespace  = var.namespace
  repository = "https://grafana.github.io/helm-charts"
  chart      = "alloy"
  version    = var.chart_versions.alloy
  timeout    = 600
  atomic     = true

  values = [templatefile("${path.module}/values/alloy.yaml.tftpl", {
    loki_push_url = "http://loki-gateway.${var.namespace}.svc.cluster.local/loki/api/v1/push"
    cluster       = var.name
  })]

  depends_on = [helm_release.loki]
}

resource "helm_release" "pushgateway" {
  name       = "pushgateway"
  namespace  = var.namespace
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "prometheus-pushgateway"
  version    = var.chart_versions.pushgateway
  timeout    = 300
  atomic     = true

  values = [file("${path.module}/values/pushgateway.yaml")]

  depends_on = [helm_release.kube_prometheus_stack]
}
