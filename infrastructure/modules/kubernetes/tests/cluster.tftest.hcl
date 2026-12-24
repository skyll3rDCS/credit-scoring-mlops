mock_provider "yandex" {}

variables {
  name         = "test"
  environment  = "test"
  folder_id    = "b1gfolder"
  network_id   = "enpnetwork"
  subnet_ids   = { "ru-central1-a" = "subnet-a", "ru-central1-b" = "subnet-b" }
  subnet_cidrs = { "ru-central1-a" = "10.0.1.0/24", "ru-central1-b" = "10.0.2.0/24" }

  api_allowed_cidrs = ["203.0.113.0/24"]

  node_groups = {
    cpu = {
      zones        = ["ru-central1-a", "ru-central1-b"]
      platform_id  = "standard-v3"
      cores        = 4
      memory       = 8
      min_size     = 1
      max_size     = 3
      initial_size = 1
    }
    gpu = {
      zones        = ["ru-central1-a"]
      platform_id  = "standard-v3-t4"
      cores        = 4
      memory       = 16
      gpus         = 1
      min_size     = 0
      max_size     = 1
      initial_size = 0
      node_taints  = ["nvidia.com/gpu=true:NoSchedule"]
    }
  }
}

run "node_groups_are_expanded_per_zone" {
  command = plan

  assert {
    condition     = toset(keys(yandex_kubernetes_node_group.this)) == toset(["cpu-a", "cpu-b", "gpu-a"])
    error_message = "Каждая группа должна разворачиваться отдельно в каждой своей зоне"
  }

  assert {
    condition     = yandex_kubernetes_node_group.this["cpu-b"].allocation_policy[0].location[0].zone == "ru-central1-b"
    error_message = "Группа cpu-b должна жить в ru-central1-b"
  }

  assert {
    condition     = yandex_kubernetes_node_group.this["gpu-a"].instance_template[0].resources[0].gpus == 1
    error_message = "GPU-группа должна запрашивать GPU"
  }

  assert {
    condition     = length(yandex_kubernetes_node_group.this["gpu-a"].instance_template[0].gpu_settings) == 1
    error_message = "GPU-группе нужен gpu_settings с драйверами"
  }

  assert {
    condition     = length(yandex_kubernetes_node_group.this["cpu-a"].instance_template[0].gpu_settings) == 0
    error_message = "CPU-группе gpu_settings не нужен"
  }

  assert {
    condition     = yandex_kubernetes_node_group.this["gpu-a"].scale_policy[0].auto_scale[0].min == 0
    error_message = "GPU-группа должна масштабироваться с нуля"
  }

  assert {
    condition     = contains(yandex_kubernetes_node_group.this["gpu-a"].node_taints, "nvidia.com/gpu=true:NoSchedule")
    error_message = "GPU-ноды должны быть защищены taint"
  }

  assert {
    condition     = alltrue([for group in yandex_kubernetes_node_group.this : group.instance_template[0].network_interface[0].nat == false])
    error_message = "Ноды не должны получать публичные IP"
  }
}

run "cluster_security" {
  command = plan

  assert {
    condition     = yandex_kubernetes_cluster.this.network_policy_provider == "CALICO"
    error_message = "Для NetworkPolicy нужен Calico"
  }

  assert {
    condition     = length(yandex_kubernetes_cluster.this.kms_provider) == 1
    error_message = "Secrets в etcd должны шифроваться KMS"
  }

  assert {
    condition     = yandex_kubernetes_cluster.this.master[0].master_logging[0].audit_enabled
    error_message = "Аудит-логи мастера должны быть включены"
  }

  assert {
    condition     = length(yandex_kubernetes_cluster.this.master[0].master_location) == 1
    error_message = "По умолчанию мастер зональный"
  }

  assert {
    condition = alltrue([
      for rule in yandex_vpc_security_group.master.ingress : !contains(rule.v4_cidr_blocks, "0.0.0.0/0")
    ])
    error_message = "Kubernetes API не должен быть открыт для всего интернета"
  }
}

run "regional_master_uses_all_zones" {
  command = plan

  variables {
    regional_master = true
  }

  assert {
    condition     = length(yandex_kubernetes_cluster.this.master[0].master_location) == 2
    error_message = "Региональный мастер должен размещаться во всех зонах подсетей"
  }
}

run "invalid_group_sizes_are_rejected" {
  command = plan

  variables {
    node_groups = {
      broken = {
        zones        = ["ru-central1-a"]
        platform_id  = "standard-v3"
        cores        = 2
        memory       = 4
        min_size     = 3
        max_size     = 1
        initial_size = 2
      }
    }
  }

  expect_failures = [var.node_groups]
}
