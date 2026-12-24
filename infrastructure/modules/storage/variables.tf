variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "bucket_prefix" {
  description = "Глобально уникальный префикс имен бакетов"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,40}$", var.bucket_prefix))
    error_message = "bucket_prefix: строчные латинские буквы, цифры и дефис."
  }
}

variable "buckets" {
  description = "Бакеты: назначение -> политика хранения"
  type = map(object({
    versioning      = optional(bool, true)
    max_size_gb     = optional(number, 50)
    expiration_days = optional(number, 0)
    noncurrent_days = optional(number, 90)
    cold_after_days = optional(number, 0)
  }))
}

variable "service_accounts" {
  description = "Сервисный аккаунт -> бакеты с правом записи и только чтения"
  type = map(object({
    write = optional(list(string), [])
    read  = optional(list(string), [])
  }))
}

variable "registry_pushers" {
  description = "Члены IAM с правом push в Container Registry"
  type        = list(string)
  default     = []
}

variable "registry_pullers" {
  description = "Члены IAM с правом pull из Container Registry"
  type        = list(string)
  default     = []
}

variable "force_destroy" {
  type    = bool
  default = false
}

variable "deletion_protection" {
  type    = bool
  default = false
}

variable "labels" {
  type    = map(string)
  default = {}
}
