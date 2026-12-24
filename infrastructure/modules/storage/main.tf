locals {
  # Бакет -> сервисные аккаунты модуля с правом записи / только чтения.
  bucket_writers = {
    for bucket in keys(var.buckets) : bucket => [
      for sa, access in var.service_accounts : sa if contains(access.write, bucket)
    ]
  }
  bucket_readers = {
    for bucket in keys(var.buckets) : bucket => [
      for sa, access in var.service_accounts : sa
      if contains(access.read, bucket) && !contains(access.write, bucket)
    ]
  }
}

resource "yandex_kms_symmetric_key" "storage" {
  name              = "${var.name}-storage"
  folder_id         = var.folder_id
  description       = "SSE-шифрование бакетов и Lockbox"
  default_algorithm = "AES_256"
  rotation_period   = "8760h"
  labels            = var.labels

  deletion_protection = var.deletion_protection
}

resource "yandex_iam_service_account" "this" {
  for_each = var.service_accounts

  name        = "${var.name}-${each.key}"
  folder_id   = var.folder_id
  description = "Запись: ${join(", ", each.value.write)}; чтение: ${join(", ", each.value.read)}"
}

resource "yandex_kms_symmetric_key_iam_binding" "storage" {
  symmetric_key_id = yandex_kms_symmetric_key.storage.id
  role             = "kms.keys.encrypterDecrypter"
  members          = [for sa in yandex_iam_service_account.this : "serviceAccount:${sa.id}"]
}

resource "yandex_storage_bucket" "this" {
  for_each = var.buckets

  bucket        = "${var.bucket_prefix}-${each.key}"
  folder_id     = var.folder_id
  max_size      = each.value.max_size_gb * 1024 * 1024 * 1024
  force_destroy = var.force_destroy
  tags          = var.labels

  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }

  versioning {
    enabled = each.value.versioning
  }

  server_side_encryption_configuration {
    rule {
      apply_server_side_encryption_by_default {
        kms_master_key_id = yandex_kms_symmetric_key.storage.id
        sse_algorithm     = "aws:kms"
      }
    }
  }

  lifecycle_rule {
    id                                     = "abort-multipart"
    enabled                                = true
    abort_incomplete_multipart_upload_days = 3
  }

  dynamic "lifecycle_rule" {
    for_each = each.value.expiration_days > 0 ? [1] : []
    content {
      id      = "expire-objects"
      enabled = true

      expiration {
        days = each.value.expiration_days
      }
    }
  }

  dynamic "lifecycle_rule" {
    for_each = each.value.versioning && each.value.noncurrent_days > 0 ? [1] : []
    content {
      id      = "expire-noncurrent"
      enabled = true

      noncurrent_version_expiration {
        days = each.value.noncurrent_days
      }
    }
  }

  dynamic "lifecycle_rule" {
    for_each = each.value.cold_after_days > 0 ? [1] : []
    content {
      id      = "to-cold"
      enabled = true

      transition {
        days          = each.value.cold_after_days
        storage_class = "COLD"
      }
    }
  }
}

resource "yandex_storage_bucket_iam_binding" "writers" {
  for_each = { for bucket, writers in local.bucket_writers : bucket => writers if length(writers) > 0 }

  bucket  = yandex_storage_bucket.this[each.key].bucket
  role    = "storage.editor"
  members = [for sa in each.value : "serviceAccount:${yandex_iam_service_account.this[sa].id}"]
}

resource "yandex_storage_bucket_iam_binding" "readers" {
  for_each = { for bucket, readers in local.bucket_readers : bucket => readers if length(readers) > 0 }

  bucket  = yandex_storage_bucket.this[each.key].bucket
  role    = "storage.viewer"
  members = [for sa in each.value : "serviceAccount:${yandex_iam_service_account.this[sa].id}"]
}

# Статические ключи S3 не попадают в outputs: provider кладет их сразу в Lockbox,
# откуда их забирает External Secrets Operator / CI.
resource "yandex_lockbox_secret" "s3_keys" {
  for_each = var.service_accounts

  name        = "${var.name}-${each.key}-s3"
  folder_id   = var.folder_id
  description = "S3 ключи сервисного аккаунта ${each.key}"
  kms_key_id  = yandex_kms_symmetric_key.storage.id
  labels      = var.labels

  deletion_protection = var.deletion_protection
}

resource "yandex_iam_service_account_static_access_key" "this" {
  for_each = var.service_accounts

  service_account_id = yandex_iam_service_account.this[each.key].id
  description        = "S3 доступ (${var.environment})"

  output_to_lockbox {
    secret_id            = yandex_lockbox_secret.s3_keys[each.key].id
    entry_for_access_key = "AWS_ACCESS_KEY_ID"
    entry_for_secret_key = "AWS_SECRET_ACCESS_KEY"
  }
}

resource "yandex_container_registry" "this" {
  name      = "${var.name}-registry"
  folder_id = var.folder_id
  labels    = var.labels
}

resource "yandex_container_registry_iam_binding" "pushers" {
  count = length(var.registry_pushers) > 0 ? 1 : 0

  registry_id = yandex_container_registry.this.id
  role        = "container-registry.images.pusher"
  members     = var.registry_pushers
}

resource "yandex_container_registry_iam_binding" "pullers" {
  count = length(var.registry_pullers) > 0 ? 1 : 0

  registry_id = yandex_container_registry.this.id
  role        = "container-registry.images.puller"
  members     = var.registry_pullers
}
