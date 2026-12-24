variable "name" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "enable_istio" {
  type    = bool
  default = true
}

variable "ingress_ip" {
  description = "Зарезервированный публичный IP для LoadBalancer ingress-контроллера"
  type        = string
  default     = null
}

variable "ingress_replicas" {
  type    = number
  default = 2
}

variable "lockbox_secret_ids" {
  description = "Секреты Lockbox, доступные External Secrets Operator"
  type        = map(string)
}

variable "kms_key_ids" {
  description = "KMS-ключи, которыми зашифрованы эти секреты"
  type        = list(string)
}

variable "airflow" {
  description = "Airflow для пайплайна переобучения: DAG берутся git-sync из dags_repo (каталог airflow/dags)"
  type = object({
    enabled     = optional(bool, true)
    version     = optional(string, "3.4.1")
    dags_repo   = string
    dags_branch = optional(string, "main")
  })
}

variable "chart_versions" {
  type = object({
    istio            = string
    ingress_nginx    = string
    external_secrets = string
    cert_manager     = string
    airflow          = string
  })
  default = {
    istio            = "1.32.1"
    ingress_nginx    = "4.15.1"
    external_secrets = "2.15.0"
    cert_manager     = "v1.21.3"
    airflow          = "1.22.0"
  }
}
