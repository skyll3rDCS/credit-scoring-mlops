variable "name" {
  description = "Префикс имен ресурсов"
  type        = string
}

variable "environment" {
  description = "Окружение: staging или production"
  type        = string
}

variable "folder_id" {
  description = "Каталог Yandex Cloud"
  type        = string
}

variable "subnets" {
  description = "Зона доступности -> CIDR приватной подсети"
  type        = map(string)

  validation {
    condition     = alltrue([for cidr in values(var.subnets) : can(cidrhost(cidr, 0))])
    error_message = "Каждое значение subnets должно быть корректным CIDR."
  }
}

variable "reserve_ingress_ip" {
  description = "Зарезервировать статический публичный IP для Ingress"
  type        = bool
  default     = true
}

variable "deletion_protection" {
  description = "Защита статического IP от удаления"
  type        = bool
  default     = false
}

variable "labels" {
  description = "Метки ресурсов"
  type        = map(string)
  default     = {}
}
