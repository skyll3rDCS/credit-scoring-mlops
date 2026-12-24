output "namespace" {
  value = var.namespace
}

output "grafana_admin_secret_id" {
  description = "Lockbox-секрет с паролем Grafana (синхронизируется External Secrets)"
  value       = yandex_lockbox_secret.grafana_admin.id
}

output "prometheus_url" {
  value = "http://kps-prometheus.${var.namespace}.svc.cluster.local:9090"
}

output "pushgateway_url" {
  value = "http://pushgateway-prometheus-pushgateway.${var.namespace}.svc.cluster.local:9091"
}

output "loki_url" {
  value = "http://loki-gateway.${var.namespace}.svc.cluster.local"
}

output "releases" {
  value = {
    kube_prometheus_stack = helm_release.kube_prometheus_stack.metadata.version
    loki                  = helm_release.loki.metadata.version
    alloy                 = helm_release.alloy.metadata.version
    pushgateway           = helm_release.pushgateway.metadata.version
  }
}
