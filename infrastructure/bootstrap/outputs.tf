output "state_bucket" {
  value = yandex_storage_bucket.state.bucket
}

output "lock_document_api_endpoint" {
  description = "Endpoint DynamoDB-совместимого API для блокировок state"
  value       = yandex_ydb_database_serverless.lock.document_api_endpoint
}

output "terraform_service_account_id" {
  value = yandex_iam_service_account.terraform.id
}

output "terraform_s3_secret_id" {
  description = "Lockbox-секрет с S3-ключами для backend"
  value       = yandex_lockbox_secret.terraform_s3.id
}
