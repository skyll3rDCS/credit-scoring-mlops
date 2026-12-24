variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "namespace" {
  type    = string
  default = "monitoring"
}

variable "kms_key_id" {
  description = "KMS-ключ для Lockbox-секрета Grafana"
  type        = string
}

variable "loki_bucket" {
  description = "Бакет Object Storage для чанков и индекса Loki"
  type        = string
}

variable "loki_retention" {
  type    = string
  default = "336h"
}

variable "loki_replicas" {
  type    = number
  default = 1
}

variable "prometheus_retention" {
  type    = string
  default = "15d"
}

variable "prometheus_storage_size" {
  type    = string
  default = "50Gi"
}

variable "prometheus_replicas" {
  type    = number
  default = 1
}

variable "grafana_host" {
  type = string
}

variable "grafana_allowed_cidrs" {
  description = "Сети, из которых доступен Grafana Ingress"
  type        = list(string)
}

variable "telegram_chat_id" {
  description = "ID чата Telegram для warning-алертов (токен бота хранится в Lockbox)"
  type        = number
}

variable "chart_versions" {
  type = object({
    kube_prometheus_stack = string
    loki                  = string
    alloy                 = string
    pushgateway           = string
  })
  default = {
    kube_prometheus_stack = "96.2.1"
    loki                  = "6.55.0"
    alloy                 = "1.16.1"
    pushgateway           = "3.11.2"
  }
}

variable "labels" {
  type    = map(string)
  default = {}
}
