mock_provider "yandex" {}

variables {
  name          = "test"
  environment   = "test"
  folder_id     = "b1gfolder"
  bucket_prefix = "credit-scoring-test"

  buckets = {
    dvc  = {}
    loki = { versioning = false, expiration_days = 7 }
  }

  service_accounts = {
    mlops = { write = ["dvc"] }
    loki  = { write = ["loki"] }
    ci    = { read = ["dvc"] }
  }
}

run "buckets_are_private_and_encrypted" {
  command = plan

  assert {
    condition     = alltrue([for bucket in yandex_storage_bucket.this : one(bucket.anonymous_access_flags).read == false && one(bucket.anonymous_access_flags).list == false])
    error_message = "Анонимный доступ к бакетам запрещен"
  }

  assert {
    condition = alltrue([
      for bucket in yandex_storage_bucket.this :
      one(one(one(bucket.server_side_encryption_configuration).rule).apply_server_side_encryption_by_default).sse_algorithm == "aws:kms"
    ])
    error_message = "Бакеты должны шифроваться KMS"
  }

  assert {
    condition     = one(yandex_storage_bucket.this["dvc"].versioning).enabled && !one(yandex_storage_bucket.this["loki"].versioning).enabled
    error_message = "Версионирование включается по настройкам бакета"
  }

  assert {
    condition     = yandex_storage_bucket.this["dvc"].bucket == "credit-scoring-test-dvc"
    error_message = "Имя бакета = префикс + назначение"
  }
}

run "least_privilege_bindings" {
  command = plan

  assert {
    condition     = yandex_storage_bucket_iam_binding.writers["dvc"].role == "storage.editor" && length(yandex_storage_bucket_iam_binding.writers["dvc"].members) == 1
    error_message = "Писать в dvc может только mlops"
  }

  assert {
    condition     = yandex_storage_bucket_iam_binding.readers["dvc"].role == "storage.viewer"
    error_message = "CI получает только чтение dvc"
  }

  assert {
    condition     = !contains(keys(yandex_storage_bucket_iam_binding.readers), "loki")
    error_message = "У бакета loki нет читателей"
  }

  assert {
    condition     = one(yandex_iam_service_account_static_access_key.this["ci"].output_to_lockbox).entry_for_secret_key == "AWS_SECRET_ACCESS_KEY"
    error_message = "Статические ключи должны уходить в Lockbox"
  }
}

run "bad_bucket_prefix_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "Credit_Scoring"
  }

  expect_failures = [var.bucket_prefix]
}
