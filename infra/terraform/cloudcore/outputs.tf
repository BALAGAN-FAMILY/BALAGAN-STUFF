output "attempt_id" {
  description = "Идентификатор попытки для проверки runner."
  value       = var.attempt_id
}

output "instance_id" {
  description = "ID новой VPS Cloudcore/OpenStack."
  value       = openstack_compute_instance_v2.candidate.id
}

output "port_id" {
  description = "ID единственного управляемого Neutron port."
  value       = openstack_networking_port_v2.candidate.id
}

output "network_name" {
  description = "Проверенное имя выбранной Internet-сети."
  value       = data.openstack_networking_network_v2.selected.name
}

locals {
  public_ipv4 = try(one([
    for address in openstack_networking_port_v2.candidate.all_fixed_ips : address if can(cidrnetmask("${address}/32"))
  ]), null)
}

output "public_ipv4" {
  description = "Единственный фактический IPv4 порта в выбранной публичной сети."
  value       = local.public_ipv4
}

output "inventory" {
  description = "Ansible JSON inventory объекта neth1; без private keys/credentials."
  value = {
    all = {
      children = {
        rotation_candidate = {
          hosts = {
            neth1 = {
              ansible_host          = local.public_ipv4
              ansible_user          = "root"
              ansible_port          = 22
              rotation_attempt_id   = var.attempt_id
              cloudcore_instance_id = openstack_compute_instance_v2.candidate.id
            }
          }
        }
      }
    }
  }
}
