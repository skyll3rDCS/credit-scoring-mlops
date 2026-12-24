output "bucket_names" {
  description = "Назначение -> имя бакета"
  value       = { for key, bucket in yandex_storage_bucket.this : key => bucket.bucket }
}

output "registry_id" {
  value = yandex_container_registry.this.id
}

output "registry_url" {
  value = "cr.yandex/${yandex_container_registry.this.id}"
}

output "service_account_ids" {
  value = { for key, sa in yandex_iam_service_account.this : key => sa.id }
}

output "s3_secret_ids" {
  description = "Сервисный аккаунт -> ID Lockbox-секрета с S3 ключами"
  value       = { for key, secret in yandex_lockbox_secret.s3_keys : key => secret.id }
}

output "kms_key_id" {
  value = yandex_kms_symmetric_key.storage.id
}
