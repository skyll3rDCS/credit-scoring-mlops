terraform {
  required_version = ">= 1.6"

  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = "~> 0.140"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.0"
    }
  }

  # Remote state в Object Storage + блокировки в YDB (Document API).
  # Бакет, ключ и endpoint передаются через backend.hcl (см. backend.hcl.example):
  #   terraform init -backend-config=backend.hcl
  backend "s3" {
    region                      = "ru-central1"
    skip_region_validation      = true
    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_s3_checksum            = true
    encrypt                     = true
  }
}

# Аутентификация: YC_SERVICE_ACCOUNT_KEY_FILE или YC_TOKEN из окружения.
provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = "ru-central1-a"
}

# Короткоживущий IAM-токен для Kubernetes API выдает yc, статических kubeconfig нет.
provider "helm" {
  kubernetes = {
    host                   = module.kubernetes.external_endpoint
    cluster_ca_certificate = module.kubernetes.cluster_ca_certificate
    exec = {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "yc"
      args        = ["managed-kubernetes", "create-token"]
    }
  }
}
