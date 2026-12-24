# Схема групп безопасности по рекомендациям Yandex Managed Kubernetes:
# общая группа для мастера и нод, отдельные группы для доступа к API и к NodePort.

locals {
  # Диапазоны проверок состояния сетевого балансировщика Yandex Cloud.
  lb_healthcheck_cidrs = ["198.18.235.0/24", "198.18.248.0/24"]
  internal_cidrs       = concat(values(var.subnet_cidrs), [var.cluster_ipv4_range, var.service_ipv4_range])
}

resource "yandex_vpc_security_group" "cluster" {
  name        = "${var.name}-k8s-cluster"
  description = "Служебный трафик мастера, нод и подов"
  folder_id   = var.folder_id
  network_id  = var.network_id
  labels      = var.labels

  ingress {
    description       = "Проверки состояния NLB"
    protocol          = "TCP"
    predefined_target = "loadbalancer_healthchecks"
    from_port         = 0
    to_port           = 65535
  }

  ingress {
    description       = "Трафик между мастером и нодами внутри группы"
    protocol          = "ANY"
    predefined_target = "self_security_group"
    from_port         = 0
    to_port           = 65535
  }

  ingress {
    description    = "Под-под и сервис-сервис"
    protocol       = "ANY"
    v4_cidr_blocks = [var.cluster_ipv4_range, var.service_ipv4_range]
    from_port      = 0
    to_port        = 65535
  }

  ingress {
    description    = "ICMP из внутренних подсетей"
    protocol       = "ICMP"
    v4_cidr_blocks = local.internal_cidrs
  }

  egress {
    description    = "Исходящий трафик (NAT, registry, object storage)"
    protocol       = "ANY"
    v4_cidr_blocks = ["0.0.0.0/0"]
    from_port      = 0
    to_port        = 65535
  }
}

resource "yandex_vpc_security_group" "master" {
  name        = "${var.name}-k8s-master"
  description = "Доступ к Kubernetes API только из доверенных сетей"
  folder_id   = var.folder_id
  network_id  = var.network_id
  labels      = var.labels

  ingress {
    description    = "Kubernetes API (443)"
    protocol       = "TCP"
    port           = 443
    v4_cidr_blocks = concat(var.api_allowed_cidrs, values(var.subnet_cidrs))
  }

  ingress {
    description    = "Kubernetes API (6443)"
    protocol       = "TCP"
    port           = 6443
    v4_cidr_blocks = concat(var.api_allowed_cidrs, values(var.subnet_cidrs))
  }

  egress {
    description    = "Мастер -> metric-server на нодах"
    protocol       = "TCP"
    port           = 4443
    v4_cidr_blocks = [var.cluster_ipv4_range]
  }
}

resource "yandex_vpc_security_group" "nodes" {
  name        = "${var.name}-k8s-nodes"
  description = "Входящий трафик к нодам"
  folder_id   = var.folder_id
  network_id  = var.network_id
  labels      = var.labels

  ingress {
    description    = "NodePort для LoadBalancer-сервиса ingress-контроллера"
    protocol       = "TCP"
    from_port      = 30000
    to_port        = 32767
    v4_cidr_blocks = var.nodeport_allowed_cidrs
  }

  dynamic "ingress" {
    for_each = length(var.ssh_allowed_cidrs) > 0 ? [1] : []
    content {
      description    = "SSH для администраторов"
      protocol       = "TCP"
      port           = 22
      v4_cidr_blocks = var.ssh_allowed_cidrs
    }
  }
}
