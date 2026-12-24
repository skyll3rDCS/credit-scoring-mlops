locals {
  master_zones = var.regional_master ? keys(var.subnet_ids) : [keys(var.subnet_ids)[0]]

  # Группа с автомасштабированием в Yandex Managed Kubernetes живет в одной зоне,
  # поэтому каждая логическая группа разворачивается отдельно в каждой своей зоне.
  node_groups = merge([
    for group_name, group in var.node_groups : {
      for zone in group.zones : "${group_name}-${substr(zone, -1, 1)}" => merge(group, {
        group_name = group_name
        zone       = zone
      })
    }
  ]...)

  cluster_roles = [
    "k8s.clusters.agent",
    "vpc.publicAdmin",
    "load-balancer.admin",
    "logging.writer",
    "k8s.tunnelClusters.agent",
  ]

  node_roles = [
    "container-registry.images.puller",
    "monitoring.editor",
  ]
}

resource "yandex_kms_symmetric_key" "secrets" {
  name              = "${var.name}-k8s-secrets"
  folder_id         = var.folder_id
  description       = "Шифрование Kubernetes Secrets в etcd"
  default_algorithm = "AES_256"
  rotation_period   = "8760h"
  labels            = var.labels

  deletion_protection = var.deletion_protection
}

resource "yandex_iam_service_account" "cluster" {
  name        = "${var.name}-k8s-cluster"
  folder_id   = var.folder_id
  description = "Сервисный аккаунт control plane"
}

resource "yandex_iam_service_account" "nodes" {
  name        = "${var.name}-k8s-nodes"
  folder_id   = var.folder_id
  description = "Сервисный аккаунт нод (pull образов, метрики)"
}

resource "yandex_resourcemanager_folder_iam_member" "cluster" {
  for_each = toset(local.cluster_roles)

  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.cluster.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "nodes" {
  for_each = toset(local.node_roles)

  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.nodes.id}"
}

resource "yandex_kms_symmetric_key_iam_binding" "cluster_encrypter" {
  symmetric_key_id = yandex_kms_symmetric_key.secrets.id
  role             = "kms.keys.encrypterDecrypter"
  members          = ["serviceAccount:${yandex_iam_service_account.cluster.id}"]
}

resource "yandex_logging_group" "cluster" {
  name             = "${var.name}-k8s"
  folder_id        = var.folder_id
  retention_period = var.log_retention
  labels           = var.labels
}

resource "yandex_kubernetes_cluster" "this" {
  name        = "${var.name}-k8s"
  description = "Managed Kubernetes кредитного скоринга (${var.environment})"
  folder_id   = var.folder_id
  network_id  = var.network_id
  labels      = var.labels

  cluster_ipv4_ranges     = [var.cluster_ipv4_range]
  service_ipv4_range      = var.service_ipv4_range
  service_account_id      = yandex_iam_service_account.cluster.id
  node_service_account_id = yandex_iam_service_account.nodes.id
  release_channel         = var.release_channel
  network_policy_provider = "CALICO"

  kms_provider {
    key_id = yandex_kms_symmetric_key.secrets.id
  }

  master {
    version            = var.kubernetes_version
    public_ip          = var.master_public_ip
    security_group_ids = [yandex_vpc_security_group.cluster.id, yandex_vpc_security_group.master.id]

    dynamic "master_location" {
      for_each = local.master_zones
      content {
        zone      = master_location.value
        subnet_id = var.subnet_ids[master_location.value]
      }
    }

    maintenance_policy {
      auto_upgrade = true

      maintenance_window {
        day        = "sunday"
        start_time = "01:00"
        duration   = "3h"
      }
    }

    master_logging {
      enabled                    = true
      log_group_id               = yandex_logging_group.cluster.id
      kube_apiserver_enabled     = true
      cluster_autoscaler_enabled = true
      events_enabled             = true
      audit_enabled              = true
    }
  }

  depends_on = [
    yandex_resourcemanager_folder_iam_member.cluster,
    yandex_resourcemanager_folder_iam_member.nodes,
    yandex_kms_symmetric_key_iam_binding.cluster_encrypter,
  ]
}

resource "yandex_kubernetes_node_group" "this" {
  for_each = local.node_groups

  cluster_id  = yandex_kubernetes_cluster.this.id
  name        = "${var.name}-${each.key}"
  description = "${each.value.group_name} (${each.value.zone})"
  version     = var.kubernetes_version
  labels      = var.labels

  node_labels = merge(each.value.node_labels, {
    "node-group" = each.value.group_name
  })
  node_taints = each.value.node_taints

  instance_template {
    platform_id = each.value.platform_id
    metadata    = var.ssh_public_key == "" ? {} : { "ssh-keys" = "ubuntu:${var.ssh_public_key}" }

    resources {
      cores         = each.value.cores
      memory        = each.value.memory
      core_fraction = each.value.core_fraction
      gpus          = each.value.gpus
    }

    boot_disk {
      type = each.value.disk_type
      size = each.value.disk_size
    }

    network_interface {
      subnet_ids         = [var.subnet_ids[each.value.zone]]
      nat                = false
      security_group_ids = [yandex_vpc_security_group.cluster.id, yandex_vpc_security_group.nodes.id]
    }

    scheduling_policy {
      preemptible = each.value.preemptible
    }

    container_runtime {
      type = "containerd"
    }

    dynamic "gpu_settings" {
      for_each = each.value.gpus > 0 ? [1] : []
      content {
        gpu_environment = each.value.gpu_environment
      }
    }
  }

  scale_policy {
    auto_scale {
      min     = each.value.min_size
      max     = each.value.max_size
      initial = each.value.initial_size
    }
  }

  allocation_policy {
    location {
      zone = each.value.zone
    }
  }

  deploy_policy {
    max_expansion   = 1
    max_unavailable = 0
  }

  maintenance_policy {
    auto_repair  = true
    auto_upgrade = true

    maintenance_window {
      day        = "sunday"
      start_time = "02:00"
      duration   = "3h"
    }
  }
}
