output "network_id" {
  value = yandex_vpc_network.this.id
}

output "subnet_ids" {
  description = "Зона -> ID подсети"
  value       = { for zone, subnet in yandex_vpc_subnet.private : zone => subnet.id }
}

output "subnet_cidrs" {
  value = { for zone, subnet in yandex_vpc_subnet.private : zone => subnet.v4_cidr_blocks[0] }
}

output "ingress_ip" {
  value = try(yandex_vpc_address.ingress[0].external_ipv4_address[0].address, null)
}
