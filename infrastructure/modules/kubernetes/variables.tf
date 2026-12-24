variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "network_id" {
  type = string
}

variable "subnet_ids" {
  description = "Зона -> ID подсети"
  type        = map(string)
}

variable "subnet_cidrs" {
  description = "Зона -> CIDR подсети"
  type        = map(string)
}

variable "kubernetes_version" {
  type    = string
  default = "1.32"
}

variable "release_channel" {
  type    = string
  default = "REGULAR"

  validation {
    condition     = contains(["RAPID", "REGULAR", "STABLE"], var.release_channel)
    error_message = "release_channel: RAPID, REGULAR или STABLE."
  }
}

variable "regional_master" {
  description = "Региональный мастер в трех зонах (production) или зональный (staging)"
  type        = bool
  default     = false
}

variable "master_public_ip" {
  description = "Публичный адрес Kubernetes API (доступ ограничен api_allowed_cidrs)"
  type        = bool
  default     = true
}

variable "api_allowed_cidrs" {
  description = "Сети, из которых разрешен доступ к Kubernetes API"
  type        = list(string)
}

variable "nodeport_allowed_cidrs" {
  description = "Сети, из которых разрешен доступ к NodePort (балансировщик ingress)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "ssh_allowed_cidrs" {
  type    = list(string)
  default = []
}

variable "ssh_public_key" {
  type    = string
  default = ""
}

variable "cluster_ipv4_range" {
  type    = string
  default = "10.112.0.0/16"
}

variable "service_ipv4_range" {
  type    = string
  default = "10.96.0.0/16"
}

variable "log_retention" {
  type    = string
  default = "72h"
}

variable "deletion_protection" {
  type    = bool
  default = false
}

variable "node_groups" {
  description = "Логические группы нод (CPU/GPU); каждая разворачивается в перечисленных зонах"
  type = map(object({
    zones           = list(string)
    platform_id     = string
    cores           = number
    memory          = number
    core_fraction   = optional(number, 100)
    gpus            = optional(number, 0)
    gpu_environment = optional(string, "runc_drivers_cuda")
    disk_type       = optional(string, "network-ssd")
    disk_size       = optional(number, 64)
    preemptible     = optional(bool, false)
    min_size        = number
    max_size        = number
    initial_size    = number
    node_labels     = optional(map(string), {})
    node_taints     = optional(list(string), [])
  }))

  validation {
    condition = alltrue([
      for group in values(var.node_groups) :
      group.min_size <= group.initial_size && group.initial_size <= group.max_size
    ])
    error_message = "Для каждой группы должно выполняться min_size <= initial_size <= max_size."
  }
}

variable "labels" {
  type    = map(string)
  default = {}
}
