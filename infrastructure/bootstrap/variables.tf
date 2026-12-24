variable "cloud_id" {
  type = string
}

variable "folder_id" {
  type = string
}

variable "state_bucket" {
  description = "Глобально уникальное имя бакета для Terraform state"
  type        = string
}
