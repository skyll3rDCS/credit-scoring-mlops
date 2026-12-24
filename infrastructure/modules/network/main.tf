resource "yandex_vpc_network" "this" {
  name        = "${var.name}-vpc"
  description = "VPC кредитного скоринга (${var.environment})"
  folder_id   = var.folder_id
  labels      = var.labels
}

# Исходящий трафик нод без публичных IP идет через managed NAT.
resource "yandex_vpc_gateway" "nat" {
  name      = "${var.name}-nat"
  folder_id = var.folder_id
  labels    = var.labels

  shared_egress_gateway {}
}

resource "yandex_vpc_route_table" "private" {
  name       = "${var.name}-private-rt"
  folder_id  = var.folder_id
  network_id = yandex_vpc_network.this.id
  labels     = var.labels

  static_route {
    destination_prefix = "0.0.0.0/0"
    gateway_id         = yandex_vpc_gateway.nat.id
  }
}

resource "yandex_vpc_subnet" "private" {
  for_each = var.subnets

  name           = "${var.name}-${each.key}"
  folder_id      = var.folder_id
  network_id     = yandex_vpc_network.this.id
  zone           = each.key
  v4_cidr_blocks = [each.value]
  route_table_id = yandex_vpc_route_table.private.id
  labels         = var.labels
}

resource "yandex_vpc_address" "ingress" {
  count = var.reserve_ingress_ip ? 1 : 0

  name      = "${var.name}-ingress-ip"
  folder_id = var.folder_id
  labels    = var.labels

  external_ipv4_address {
    zone_id = keys(var.subnets)[0]
  }

  deletion_protection = var.deletion_protection
}
