output "cluster_id" {
  value = yandex_kubernetes_cluster.this.id
}

output "cluster_name" {
  value = yandex_kubernetes_cluster.this.name
}

output "external_endpoint" {
  value = yandex_kubernetes_cluster.this.master[0].external_v4_endpoint
}

output "internal_endpoint" {
  value = yandex_kubernetes_cluster.this.master[0].internal_v4_endpoint
}

output "cluster_ca_certificate" {
  value     = yandex_kubernetes_cluster.this.master[0].cluster_ca_certificate
  sensitive = true
}

output "node_service_account_id" {
  value = yandex_iam_service_account.nodes.id
}

output "node_groups" {
  description = "Имя node group -> зона и группа"
  value = {
    for key, group in yandex_kubernetes_node_group.this : group.name => {
      group = local.node_groups[key].group_name
      zone  = local.node_groups[key].zone
    }
  }
}

output "security_group_ids" {
  value = {
    cluster = yandex_vpc_security_group.cluster.id
    master  = yandex_vpc_security_group.master.id
    nodes   = yandex_vpc_security_group.nodes.id
  }
}

output "log_group_id" {
  value = yandex_logging_group.cluster.id
}
