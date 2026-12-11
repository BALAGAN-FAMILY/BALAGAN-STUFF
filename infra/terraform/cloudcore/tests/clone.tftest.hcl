mock_provider "openstack" {
  mock_resource "openstack_compute_instance_v2" {
    defaults = {
      id = "44444444-4444-4444-8444-444444444444"
    }
  }

  mock_resource "openstack_networking_port_v2" {
    defaults = {
      id            = "55555555-5555-4555-8555-555555555555"
      all_fixed_ips = ["2001:db8::10", "203.0.113.10"]
    }
  }
}

override_data {
  target = data.openstack_compute_flavor_v2.selected
  values = {
    id    = "test-hostvds-2"
    name  = "hostvds-2"
    vcpus = 1
    ram   = 2048
    disk  = 20
  }
}

override_data {
  target = data.openstack_images_image_v2.selected
  values = {
    id          = "11111111-1111-4111-8111-111111111111"
    name        = "Ubuntu 24.04"
    min_disk_gb = 20
    min_ram_mb  = 2048
  }
}

override_data {
  target = data.openstack_networking_network_v2.selected
  values = {
    id   = "22222222-2222-4222-8222-222222222222"
    name = "Internet-01"
  }
}

override_data {
  target = data.openstack_networking_subnet_v2.selected
  values = {
    id         = "33333333-3333-4333-8333-333333333333"
    network_id = "22222222-2222-4222-8222-222222222222"
    ip_version = 4
  }
}

variables {
  attempt_id   = "test-attempt-001"
  image_id     = "11111111-1111-4111-8111-111111111111"
  flavor_id    = "test-hostvds-2"
  network_name = "Internet-01"
  network_id   = "22222222-2222-4222-8222-222222222222"
  subnet_id    = "33333333-3333-4333-8333-333333333333"
  subnet_cidr  = "203.0.113.0/24"

  core_ssh_ipv4     = "198.51.100.7"
  ssh_allowed_cidrs = ["198.51.100.7/32"]
  ssh_public_keys = {
    mirox       = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMq6xbkJbdzm5TROG6tb70ONSeBPiP0Lnt3WR5xIZx5d mirox"
    mirox-wsl   = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJZUmloRaSJluH5nJwPcaMVdA11fc3AUN6WQma9kkO0g mirox-wsl"
    sanya-voron = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGvRyXMYaYa3p+QHIlufJjcMriNYipcgqHe3UZRBjzDB sanya-voron"
    core        = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIP5mMw7kMewrA/n5aJkHN7uFqXaL9xLlh8wq7GzxV24e core"
  }
}

run "private_clone_quarantine" {
  command = plan
  variables {
    clone_image_id = "66666666-6666-4666-8666-666666666666"
    clone_flavor   = { name = "hostvds-2", vcpus = 1, ram = 2048, disk = 20 }
  }
  assert {
    condition = (
      openstack_compute_instance_v2.candidate.image_id == var.clone_image_id &&
      length(data.openstack_images_image_v2.selected) == 0 &&
      length(openstack_networking_secgroup_rule_v2.egress_ipv4) == 0 &&
      length(openstack_networking_secgroup_rule_v2.vpn_tcp) == 0 &&
      length(openstack_networking_secgroup_rule_v2.vpn_udp) == 0 &&
      length(openstack_networking_secgroup_rule_v2.xui) == 0 &&
      length(openstack_networking_secgroup_rule_v2.ssh) == 1
    )
    error_message = "Clone must use the private image, Core SSH and DHCP only: no public application ingress or egress."
  }
  assert {
    condition = length(openstack_networking_secgroup_rule_v2.clone_dhcp) == 3 && alltrue([
      for key, rule in openstack_networking_secgroup_rule_v2.clone_dhcp : rule.protocol == "udp" && contains([67, 68], rule.port_range_min)
    ])
    error_message = "DHCP discover/renew/reply is required before SSH while application egress stays blocked."
  }
}

run "clone_preserves_explicit_public_panel_after_isolation" {
  command = plan
  variables {
    clone_image_id    = "66666666-6666-4666-8666-666666666666"
    clone_flavor      = { name = "hostvds-2", vcpus = 1, ram = 2048, disk = 20 }
    xui_panel_port    = 2053
    xui_allowed_cidrs = ["0.0.0.0/0"]
  }
  assert {
    condition     = length(openstack_networking_secgroup_rule_v2.xui) == 0
    error_message = "Even an explicitly public cloned panel must stay closed until guest isolation."
  }
}

run "clone_preserves_larger_source_flavor" {
  command = plan
  variables {
    clone_image_id = "66666666-6666-4666-8666-666666666666"
    clone_flavor   = { name = "hostvds-4", vcpus = 2, ram = 4096, disk = 40 }
  }
  override_data {
    target = data.openstack_compute_flavor_v2.selected
    values = { id = "test-hostvds-2", name = "hostvds-4", vcpus = 2, ram = 4096, disk = 40 }
  }
  assert {
    condition     = data.openstack_compute_flavor_v2.selected.disk == 40 && data.openstack_compute_flavor_v2.selected.ram == 4096 && data.openstack_compute_flavor_v2.selected.vcpus == 2
    error_message = "Clone must retain the actual source flavor instead of reverting to 1 CPU/2 GB/20 GB."
  }
}
