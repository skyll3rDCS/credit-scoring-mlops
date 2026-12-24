output "cluster_id" {
  value = module.kubernetes.cluster_id
}

output "kubeconfig_command" {
  value = "yc managed-kubernetes cluster get-credentials ${module.kubernetes.cluster_id} --external --force"
}

output "node_groups" {
  value = module.kubernetes.node_groups
}

output "ingress_ip" {
  value = module.network.ingress_ip
}

output "registry_url" {
  value = module.storage.registry_url
}

output "buckets" {
  value = module.storage.bucket_names
}

output "lockbox_secrets" {
  description = "ID секретов Lockbox для ClusterSecretStore / ExternalSecret"
  value = merge(module.storage.s3_secret_ids, {
    grafana  = module.monitoring.grafana_admin_secret_id
    app      = yandex_lockbox_secret.app.id
    alerting = yandex_lockbox_secret.alerting.id
  })
}

output "service_accounts" {
  value = merge(module.storage.service_account_ids, {
    ci  = yandex_iam_service_account.ci.id
    eso = module.platform.eso_service_account_id
  })
}

output "prometheus_url" {
  value = module.monitoring.prometheus_url
}

output "pushgateway_url" {
  value = module.monitoring.pushgateway_url
}
