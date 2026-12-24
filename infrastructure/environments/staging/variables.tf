variable "cloud_id" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "bucket_prefix" {
  description = "Глобально уникальный префикс бакетов, например credit-scoring-<suffix>"
  type        = string
}

variable "domain" {
  description = "Базовый домен (api.<domain>, grafana.<domain>)"
  type        = string
}

variable "admin_cidrs" {
  description = "Сети администраторов и раннеров CI для доступа к Kubernetes API и Grafana"
  type        = list(string)

  validation {
    condition     = !contains(var.admin_cidrs, "0.0.0.0/0")
    error_message = "Kubernetes API нельзя открывать для всего интернета."
  }
}

variable "kubernetes_version" {
  type    = string
  default = "1.32"
}

variable "telegram_chat_id" {
  type = number
}

variable "git_repository_url" {
  description = "HTTPS-адрес репозитория проекта: Airflow забирает из него airflow/dags (git-sync)"
  type        = string
}
