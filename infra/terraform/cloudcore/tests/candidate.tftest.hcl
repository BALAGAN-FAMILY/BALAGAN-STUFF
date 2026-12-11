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

run "candidate_plan" {
  command = plan

  assert {
    condition = (
      openstack_compute_instance_v2.candidate.name == "neth1-test-attempt-001" &&
      openstack_compute_instance_v2.candidate.flavor_id == var.flavor_id &&
      openstack_compute_instance_v2.candidate.image_id == var.image_id &&
      data.openstack_compute_flavor_v2.selected.name == "hostvds-2" &&
      data.openstack_compute_flavor_v2.selected.vcpus == 1 &&
      data.openstack_compute_flavor_v2.selected.ram == 2048 &&
      data.openstack_compute_flavor_v2.selected.disk == 20 &&
      openstack_compute_instance_v2.candidate.config_drive &&
      openstack_compute_instance_v2.candidate.metadata.rotation_attempt_id == var.attempt_id
    )
    error_message = "Новая VPS должна использовать проверенные ID и metadata текущей попытки."
  }

  assert {
    condition = (
      length(openstack_compute_instance_v2.candidate.network) == 1 &&
      openstack_networking_port_v2.candidate.network_id == var.network_id &&
      data.openstack_networking_subnet_v2.selected.ip_version == 4 &&
      data.openstack_networking_subnet_v2.selected.cidr == var.subnet_cidr &&
      length(openstack_networking_port_v2.candidate.security_group_ids) == 1 &&
      openstack_networking_secgroup_v2.candidate.delete_default_rules
    )
    error_message = "Нужны один NIC, проверенный IPv4 subnet и отдельная security group без default rules."
  }

  assert {
    condition = (
      length(openstack_networking_secgroup_rule_v2.ssh) == 1 &&
      alltrue([for rule in openstack_networking_secgroup_rule_v2.ssh :
        rule.ethertype == "IPv4" && rule.direction == "ingress" && rule.protocol == "tcp" &&
        rule.port_range_min == 22 && rule.port_range_max == 22 && rule.remote_ip_prefix == "${var.core_ssh_ipv4}/32"
      ]) &&
      length(openstack_networking_secgroup_rule_v2.xui) == 0
    )
    error_message = "SSH ограничен переданными CIDR; панель закрыта по умолчанию."
  }

  assert {
    condition = (
      length(openstack_networking_secgroup_rule_v2.vpn_tcp) == 2 &&
      alltrue([for port, rule in openstack_networking_secgroup_rule_v2.vpn_tcp :
        rule.ethertype == "IPv4" && rule.direction == "ingress" && rule.protocol == "tcp" &&
        rule.port_range_min == tonumber(port) && rule.port_range_max == tonumber(port) && rule.remote_ip_prefix == "0.0.0.0/0"
      ]) &&
      openstack_networking_secgroup_rule_v2.vpn_udp[0].port_range_min == 443 &&
      openstack_networking_secgroup_rule_v2.vpn_udp[0].port_range_max == 443 &&
      openstack_networking_secgroup_rule_v2.vpn_udp[0].protocol == "udp" &&
      openstack_networking_secgroup_rule_v2.vpn_udp[0].ethertype == "IPv4" &&
      openstack_networking_secgroup_rule_v2.vpn_udp[0].remote_ip_prefix == "0.0.0.0/0" &&
      openstack_networking_secgroup_rule_v2.egress_ipv4[0].ethertype == "IPv4" &&
      openstack_networking_secgroup_rule_v2.egress_ipv4[0].direction == "egress"
    )
    error_message = "Публичны только TCP 80/443 и UDP 443; egress IPv4 разрешён."
  }

  assert {
    condition = (
      !yamldecode(local.cloud_init).disable_root && !yamldecode(local.cloud_init).ssh_pwauth &&
      yamldecode(local.cloud_init).users[0] == "default" &&
      yamldecode(local.cloud_init).users[1].name == "root" &&
      yamldecode(local.cloud_init).users[1].lock_passwd &&
      toset(yamldecode(local.cloud_init).users[1].ssh_authorized_keys) == toset(values(var.ssh_public_keys)) &&
      length(yamldecode(local.cloud_init).users[1].ssh_authorized_keys) == 4 &&
      strcontains(yamldecode(local.cloud_init).write_files[0].content, "PermitRootLogin prohibit-password") &&
      strcontains(yamldecode(local.cloud_init).write_files[0].content, "PasswordAuthentication no") &&
      strcontains(yamldecode(local.cloud_init).write_files[0].content, "KbdInteractiveAuthentication no") &&
      strcontains(yamldecode(local.cloud_init).write_files[1].content, "net.ipv6.conf.all.disable_ipv6 = 1") &&
      strcontains(yamldecode(local.cloud_init).write_files[1].content, "net.ipv6.conf.default.disable_ipv6 = 1") &&
      tolist(yamldecode(local.cloud_init).runcmd[1]) == tolist(["install", "-d", "-m", "0755", "-o", "root", "-g", "root", "/run/sshd"]) &&
      yamldecode(local.cloud_init).runcmd[2][2] == "sshd -t && systemctl reload-or-restart ssh"
    )
    error_message = "Cloud-init должен сохранить root key login и все четыре ключа, запретить password auth и guest IPv6."
  }
}

run "panel_requires_restricted_ingress" {
  command = plan

  variables {
    xui_panel_port    = 2053
    xui_allowed_cidrs = ["198.51.100.7/32"]
  }

  assert {
    condition = (
      length(openstack_networking_secgroup_rule_v2.xui) == 1 &&
      openstack_networking_secgroup_rule_v2.xui["198.51.100.7/32"].port_range_min == 2053 &&
      openstack_networking_secgroup_rule_v2.xui["198.51.100.7/32"].port_range_max == 2053 &&
      openstack_networking_secgroup_rule_v2.xui["198.51.100.7/32"].remote_ip_prefix == "198.51.100.7/32" &&
      openstack_networking_secgroup_rule_v2.xui["198.51.100.7/32"].protocol == "tcp" &&
      openstack_networking_secgroup_rule_v2.xui["198.51.100.7/32"].ethertype == "IPv4"
    )
    error_message = "Настроенный порт панели должен открываться только для явного allowlist."
  }
}

run "reject_unsafe_attempt_path" {
  command = plan
  variables {
    attempt_id = "../other-state"
  }
  expect_failures = [var.attempt_id]
}

run "reject_multiline_network_name" {
  command = plan
  variables {
    network_name = "Internet-08\nother"
  }
  expect_failures = [var.network_name]
}

run "accept_network_beyond_old_pool" {
  command = plan
  variables {
    network_name = "Unlisted-Internet-08"
  }
  override_data {
    target = data.openstack_networking_network_v2.selected
    values = {
      id   = "22222222-2222-4222-8222-222222222222"
      name = "Unlisted-Internet-08"
    }
  }
}

run "reject_network_mapping_mismatch" {
  command = plan
  variables {
    network_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
  }
  expect_failures = [data.openstack_networking_network_v2.selected]
}

run "reject_subnet_mapping_mismatch" {
  command = plan
  variables {
    subnet_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
  }
  expect_failures = [data.openstack_networking_subnet_v2.selected]
}

run "reject_flavor_mapping_mismatch" {
  command = plan
  variables {
    flavor_id = "other-flavor"
  }
  expect_failures = [data.openstack_compute_flavor_v2.selected]
}

run "reject_image_mapping_mismatch" {
  command = plan
  variables {
    image_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
  }
  expect_failures = [data.openstack_images_image_v2.selected]
}

run "reject_non_ubuntu_2404" {
  command = plan
  variables {
    image_name = "Ubuntu 22.04"
  }
  expect_failures = [var.image_name]
}

run "reject_oversized_image" {
  command = plan
  override_data {
    target = data.openstack_images_image_v2.selected
    values = {
      id          = "11111111-1111-4111-8111-111111111111"
      min_disk_gb = 21
      min_ram_mb  = 2048
    }
  }
  expect_failures = [data.openstack_images_image_v2.selected]
}

run "reject_public_ssh" {
  command = plan
  variables {
    ssh_allowed_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.ssh_allowed_cidrs]
}

run "core_only_without_legacy_allowlist" {
  command = plan
  variables {
    ssh_allowed_cidrs = []
  }
  assert {
    condition     = length(openstack_networking_secgroup_rule_v2.ssh) == 1 && one(values(openstack_networking_secgroup_rule_v2.ssh)).remote_ip_prefix == "${var.core_ssh_ipv4}/32"
    error_message = "Пустой legacy input оставляет ровно Core/32."
  }
}

run "reject_ipv6_ssh" {
  command = plan
  variables {
    ssh_allowed_cidrs = ["2001:db8::/64"]
  }
  expect_failures = [var.ssh_allowed_cidrs]
}

run "reject_invalid_ssh_cidr" {
  command = plan
  variables {
    ssh_allowed_cidrs = ["198.51.100.1/33"]
  }
  expect_failures = [var.ssh_allowed_cidrs]
}

run "reject_missing_public_key" {
  command = plan
  variables {
    ssh_public_keys = {
      mirox       = "ssh-ed25519 AAAA mirox"
      mirox-wsl   = "ssh-ed25519 BBBB mirox-wsl"
      sanya-voron = "ssh-ed25519 CCCC sanya-voron"
    }
  }
  expect_failures = [var.ssh_public_keys]
}

run "reject_private_keys" {
  command = plan
  variables {
    ssh_public_keys = {
      for name in ["mirox", "mirox-wsl", "sanya-voron", "core"] : name => "-----BEGIN OPENSSH PRIVATE KEY-----\n${name}\n-----END OPENSSH PRIVATE KEY-----"
    }
  }
  expect_failures = [var.ssh_public_keys]
}

run "reject_duplicate_key_material" {
  command = plan
  variables {
    ssh_public_keys = {
      for name in ["mirox", "mirox-wsl", "sanya-voron", "core"] : name => "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMq6xbkJbdzm5TROG6tb70ONSeBPiP0Lnt3WR5xIZx5d ${name}"
    }
  }
  expect_failures = [var.ssh_public_keys]
}

run "reject_public_panel" {
  command = plan
  variables {
    xui_panel_port    = 2053
    xui_allowed_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.xui_allowed_cidrs]
}

run "reject_panel_without_allowlist" {
  command = plan
  variables {
    xui_panel_port = 2053
  }
  expect_failures = [var.xui_allowed_cidrs]
}

run "reject_panel_on_public_vpn_port" {
  command = plan
  variables {
    xui_panel_port    = 443
    xui_allowed_cidrs = ["198.51.100.7/32"]
  }
  expect_failures = [var.xui_panel_port]
}

run "reject_fractional_panel_port" {
  command = plan
  variables {
    xui_panel_port    = 2053.5
    xui_allowed_cidrs = ["198.51.100.7/32"]
  }
  expect_failures = [var.xui_panel_port]
}

run "reject_out_of_range_panel_port" {
  command = plan
  variables {
    xui_panel_port    = 65536
    xui_allowed_cidrs = ["198.51.100.7/32"]
  }
  expect_failures = [var.xui_panel_port]
}

run "inventory_and_attempt_state" {
  command = apply

  assert {
    condition = (
      output.instance_id == "44444444-4444-4444-8444-444444444444" &&
      output.port_id == "55555555-5555-4555-8555-555555555555" &&
      output.public_ipv4 == "203.0.113.10" && output.network_name == "Internet-01" &&
      output.inventory.all.children.rotation_candidate.hosts.neth1.ansible_host == output.public_ipv4 &&
      output.inventory.all.children.rotation_candidate.hosts.neth1.ansible_user == "root" &&
      output.inventory.all.children.rotation_candidate.hosts.neth1.ansible_port == 22 &&
      output.inventory.all.children.rotation_candidate.hosts.neth1.rotation_attempt_id == var.attempt_id &&
      output.inventory.all.children.rotation_candidate.hosts.neth1.cloudcore_instance_id == output.instance_id &&
      one(openstack_compute_instance_v2.candidate.network).port == output.port_id &&
      toset(openstack_networking_port_v2.candidate.security_group_ids) == toset([openstack_networking_secgroup_v2.candidate.id])
    )
    error_message = "Runner должен получать фактические ID/IPv4 и совместимый root inventory."
  }

  assert {
    condition = (
      !can(output.inventory.all.children.rotation_candidate.hosts.neth1.ansible_ssh_private_key_file) &&
      terraform_data.attempt.output.attempt_id == var.attempt_id &&
      terraform_data.attempt.output.input_fingerprint == local.input_fingerprint
    )
    error_message = "Inventory не должен содержать private key; state должен фиксировать попытку и её inputs."
  }
}

run "resume_same_attempt" {
  command = plan

  assert {
    condition     = output.instance_id == run.inventory_and_attempt_state.instance_id && output.port_id == run.inventory_and_attempt_state.port_id
    error_message = "Повторный plan с теми же inputs должен сохранять instance/port ID."
  }
}

run "reject_other_attempt_in_same_state" {
  command = plan

  variables {
    attempt_id = "another-attempt"
  }

  expect_failures = [terraform_data.attempt]
}

run "reject_changed_inputs_in_same_attempt" {
  command = plan

  variables {
    core_ssh_ipv4     = "192.0.2.1"
    ssh_allowed_cidrs = []
  }

  expect_failures = [terraform_data.attempt]
}

run "reject_second_ssh_source" {
  command = plan
  variables {
    ssh_allowed_cidrs = ["198.51.100.7/32", "192.0.2.1/32"]
  }
  expect_failures = [var.ssh_allowed_cidrs]
}

run "reject_core_hostname" {
  command = plan
  variables {
    core_ssh_ipv4     = "core.example.invalid"
    ssh_allowed_cidrs = []
  }
  expect_failures = [var.core_ssh_ipv4]
}

run "reject_missing_ipv4" {
  command = apply
  plan_options {
    replace = [openstack_networking_port_v2.candidate]
  }
  override_resource {
    target = openstack_networking_port_v2.candidate
    values = {
      id            = "55555555-5555-4555-8555-555555555555"
      all_fixed_ips = ["2001:db8::10"]
    }
  }
  expect_failures = [openstack_networking_port_v2.candidate]
}

run "reject_multiple_ipv4" {
  command = apply
  plan_options {
    replace = [openstack_networking_port_v2.candidate]
  }
  override_resource {
    target = openstack_networking_port_v2.candidate
    values = {
      id            = "55555555-5555-4555-8555-555555555555"
      all_fixed_ips = ["203.0.113.10", "2001:db8::10", "203.0.113.11"]
    }
  }
  expect_failures = [openstack_networking_port_v2.candidate]
}

run "reject_ipv4_outside_selected_subnet" {
  command = apply
  plan_options {
    replace = [openstack_networking_port_v2.candidate]
  }
  override_resource {
    target = openstack_networking_port_v2.candidate
    values = {
      id            = "55555555-5555-4555-8555-555555555555"
      all_fixed_ips = ["2001:db8::10", "198.51.100.10"]
    }
  }
  expect_failures = [openstack_networking_port_v2.candidate]
}
