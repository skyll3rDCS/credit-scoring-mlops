output "eso_service_account_id" {
  value = yandex_iam_service_account.eso.id
}

output "istio_enabled" {
  value = var.enable_istio
}
