# Одноразовая инициализация remote state (локальный state этого каталога
# хранится у администратора). Создает:
#   - бакет для tfstate с версионированием и KMS-шифрованием;
#   - serverless YDB с Document API для блокировок (DynamoDB-совместимая таблица
#     создается скриптом scripts/bootstrap-state.sh);
#   - сервисный аккаунт terraform; его S3-ключи пишутся в Lockbox.

terraform {
  required_version = ">= 1.6"

  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = "~> 0.140"
    }
  }
}

provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = "ru-central1-a"
}

locals {
  labels = {
    project    = "credit-scoring"
    managed-by = "terraform"
    component  = "tfstate"
  }
}

resource "yandex_kms_symmetric_key" "state" {
  name                = "credit-scoring-tfstate"
  description         = "Шифрование Terraform state"
  default_algorithm   = "AES_256"
  rotation_period     = "8760h"
  deletion_protection = true
  labels              = local.labels
}

resource "yandex_iam_service_account" "terraform" {
  name        = "credit-scoring-terraform"
  description = "Применение Terraform из CI"
}

# Terraform управляет IAM-привязками в каталоге, поэтому нужна роль admin на каталог
# (не на облако).
resource "yandex_resourcemanager_folder_iam_member" "terraform" {
  folder_id = var.folder_id
  role      = "admin"
  member    = "serviceAccount:${yandex_iam_service_account.terraform.id}"
}

resource "yandex_kms_symmetric_key_iam_member" "terraform" {
  symmetric_key_id = yandex_kms_symmetric_key.state.id
  role             = "kms.keys.encrypterDecrypter"
  member           = "serviceAccount:${yandex_iam_service_account.terraform.id}"
}

resource "yandex_storage_bucket" "state" {
  bucket    = var.state_bucket
  folder_id = var.folder_id
  max_size  = 1073741824
  tags      = local.labels

  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }

  versioning {
    enabled = true
  }

  server_side_encryption_configuration {
    rule {
      apply_server_side_encryption_by_default {
        kms_master_key_id = yandex_kms_symmetric_key.state.id
        sse_algorithm     = "aws:kms"
      }
    }
  }

  lifecycle_rule {
    id      = "old-state-versions"
    enabled = true

    noncurrent_version_expiration {
      days = 90
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "yandex_storage_bucket_iam_binding" "state" {
  bucket  = yandex_storage_bucket.state.bucket
  role    = "storage.editor"
  members = ["serviceAccount:${yandex_iam_service_account.terraform.id}"]
}

resource "yandex_ydb_database_serverless" "lock" {
  name                = "credit-scoring-tfstate-lock"
  folder_id           = var.folder_id
  deletion_protection = true
  labels              = local.labels
}

resource "yandex_ydb_database_iam_binding" "lock" {
  database_id = yandex_ydb_database_serverless.lock.id
  role        = "ydb.editor"
  members     = ["serviceAccount:${yandex_iam_service_account.terraform.id}"]
}

resource "yandex_lockbox_secret" "terraform_s3" {
  name                = "credit-scoring-terraform-s3"
  description         = "S3-ключи сервисного аккаунта terraform (backend + Document API)"
  kms_key_id          = yandex_kms_symmetric_key.state.id
  deletion_protection = true
  labels              = local.labels
}

resource "yandex_iam_service_account_static_access_key" "terraform" {
  service_account_id = yandex_iam_service_account.terraform.id
  description        = "Terraform backend"

  output_to_lockbox {
    secret_id            = yandex_lockbox_secret.terraform_s3.id
    entry_for_access_key = "AWS_ACCESS_KEY_ID"
    entry_for_secret_key = "AWS_SECRET_ACCESS_KEY"
  }
}
