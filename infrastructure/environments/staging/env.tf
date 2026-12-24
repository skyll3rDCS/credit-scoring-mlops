locals {
  env = {
    name                = "staging"
    short               = "stg"
    deletion_protection = false
    release_channel     = "REGULAR"
    regional_master     = false

    subnets = {
      "ru-central1-a" = "10.10.1.0/24"
    }

    node_groups = {
      system = {
        zones        = ["ru-central1-a"]
        platform_id  = "standard-v3"
        cores        = 4
        memory       = 16
        min_size     = 1
        max_size     = 1
        initial_size = 1
      }
      cpu-inference = {
        zones        = ["ru-central1-a"]
        platform_id  = "standard-v3"
        cores        = 2
        memory       = 4
        preemptible  = true
        min_size     = 1
        max_size     = 2
        initial_size = 1
        node_labels  = { workload = "inference" }
      }
      gpu = {
        zones           = ["ru-central1-a"]
        platform_id     = "standard-v3-t4"
        cores           = 4
        memory          = 16
        gpus            = 1
        gpu_environment = "runc_drivers_cuda"
        disk_size       = 96
        preemptible     = true
        min_size        = 0
        max_size        = 1
        initial_size    = 0
        node_labels     = { workload = "gpu-batch" }
        node_taints     = ["nvidia.com/gpu=true:NoSchedule"]
      }
      cpu-batch = {
        zones        = ["ru-central1-a"]
        platform_id  = "standard-v3"
        cores        = 4
        memory       = 8
        preemptible  = true
        min_size     = 0
        max_size     = 1
        initial_size = 0
        node_labels  = { workload = "batch" }
        node_taints  = ["workload=batch:NoSchedule"]
      }
    }

    buckets = {
      mlflow  = { max_size_gb = 20, noncurrent_days = 30 }
      dvc     = { max_size_gb = 20, noncurrent_days = 30 }
      reports = { max_size_gb = 5, expiration_days = 90 }
      loki    = { max_size_gb = 30, versioning = false, expiration_days = 7 }
    }

    ingress_replicas = 1

    airflow_enabled      = false # переобучение и Airflow - только в production
    loki_retention       = "168h"
    prometheus_retention = "7d"
    prometheus_storage   = "20Gi"
    prometheus_replicas  = 1
  }
}
