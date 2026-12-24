locals {
  env = {
    name                = "production"
    short               = "prod"
    deletion_protection = true
    release_channel     = "STABLE"
    regional_master     = true

    subnets = {
      "ru-central1-a" = "10.20.1.0/24"
      "ru-central1-b" = "10.20.2.0/24"
      "ru-central1-d" = "10.20.3.0/24"
    }

    node_groups = {
      # Мониторинг, istiod, ingress, Redis
      system = {
        zones        = ["ru-central1-a", "ru-central1-b", "ru-central1-d"]
        platform_id  = "standard-v3"
        cores        = 4
        memory       = 16
        min_size     = 1
        max_size     = 2
        initial_size = 1
      }
      # API инференса. По нагрузочному тесту под 1 vCPU / 1 uvicorn-воркер держит
      # ~1300 RPS при p95 < 40 мс (второй vCPU на воркер почти не дает прироста из-за
      # GIL), поэтому поды по 1 vCPU, ноды 4 vCPU / 8 ГБ (3 пода + системные) и 1..4 на зону.
      cpu-inference = {
        zones        = ["ru-central1-a", "ru-central1-b", "ru-central1-d"]
        platform_id  = "standard-v3"
        cores        = 4
        memory       = 8
        min_size     = 1
        max_size     = 4
        initial_size = 1
        node_labels  = { workload = "inference" }
      }
      # Переобучение и GPU-бенчмарк; масштабируется с нуля только под задачи.
      gpu = {
        zones           = ["ru-central1-a"]
        platform_id     = "standard-v3-t4"
        cores           = 4
        memory          = 16
        gpus            = 1
        gpu_environment = "runc_drivers_cuda"
        disk_size       = 96
        min_size        = 0
        max_size        = 1
        initial_size    = 0
        node_labels     = { workload = "gpu-batch" }
        node_taints     = ["nvidia.com/gpu=true:NoSchedule"]
      }
      # Прерываемые CPU-ноды для Airflow-задач (дрифт, обучение без GPU).
      cpu-batch = {
        zones        = ["ru-central1-a"]
        platform_id  = "standard-v3"
        cores        = 8
        memory       = 16
        preemptible  = true
        min_size     = 0
        max_size     = 2
        initial_size = 0
        node_labels  = { workload = "batch" }
        node_taints  = ["workload=batch:NoSchedule"]
      }
    }

    buckets = {
      mlflow  = { max_size_gb = 100, noncurrent_days = 180 }
      dvc     = { max_size_gb = 100, noncurrent_days = 365 }
      reports = { max_size_gb = 20, cold_after_days = 30, expiration_days = 365 }
      loki    = { max_size_gb = 200, versioning = false, expiration_days = 30 }
    }

    ingress_replicas = 3

    airflow_enabled      = true # переобучение запускается только в production
    loki_retention       = "720h"
    prometheus_retention = "30d"
    prometheus_storage   = "100Gi"
    prometheus_replicas  = 2
  }
}
