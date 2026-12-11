locals {
  instance_name = "neth1-${var.attempt_id}"
  public_keys   = [for name in ["mirox", "mirox-wsl", "sanya-voron", "core"] : trimspace(lookup(var.ssh_public_keys, name, ""))]
  input_fingerprint = sha256(jsonencode({
    image_id          = var.image_id
    image_name        = var.image_name
    clone_image_id    = var.clone_image_id
    clone_flavor      = var.clone_flavor
    flavor_id         = var.flavor_id
    network_name      = var.network_name
    network_id        = var.network_id
    subnet_id         = var.subnet_id
    subnet_cidr       = var.subnet_cidr
    ssh_public_keys   = var.ssh_public_keys
    core_ssh_ipv4     = var.core_ssh_ipv4
    xui_panel_port    = var.xui_panel_port
    xui_allowed_cidrs = sort(tolist(var.xui_allowed_cidrs))
  }))

  cloud_init = "#cloud-config\n${yamlencode({
    disable_root = false
    ssh_pwauth   = false
    users = [
      "default",
      {
        name                = "root"
        lock_passwd         = true
        ssh_authorized_keys = local.public_keys
      }
    ]
    write_files = [
      {
        path        = "/etc/ssh/sshd_config.d/00-balagan-root-keys.conf"
        owner       = "root:root"
        permissions = "0644"
        content     = "PermitRootLogin prohibit-password\nPubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
      },
      {
        path        = "/etc/sysctl.d/90-balagan-ipv4-only.conf"
        owner       = "root:root"
        permissions = "0644"
        content     = "net.ipv6.conf.all.disable_ipv6 = 1\nnet.ipv6.conf.default.disable_ipv6 = 1\n"
      }
    ]
    runcmd = [
      ["sysctl", "--system"],
      ["install", "-d", "-m", "0755", "-o", "root", "-g", "root", "/run/sshd"],
      ["sh", "-c", "sshd -t && systemctl reload-or-restart ssh"]
    ]
  })}"
}

resource "terraform_data" "attempt" {
  input = {
    attempt_id        = var.attempt_id
    input_fingerprint = local.input_fingerprint
  }

  lifecycle {
    ignore_changes = [input]

    postcondition {
      condition     = self.output.attempt_id == var.attempt_id && self.output.input_fingerprint == local.input_fingerprint
      error_message = "State зафиксировал другую попытку или inputs. Используйте исходные inputs либо новый backend path и TF_DATA_DIR."
    }
  }
}

data "openstack_compute_flavor_v2" "selected" {
  name  = var.clone_image_id == null ? "hostvds-2" : var.clone_flavor.name
  vcpus = var.clone_image_id == null ? 1 : var.clone_flavor.vcpus
  ram   = var.clone_image_id == null ? 2048 : var.clone_flavor.ram
  disk  = var.clone_image_id == null ? 20 : var.clone_flavor.disk

  lifecycle {
    postcondition {
      condition     = self.id == var.flavor_id && (var.clone_image_id == null ? (self.name == "hostvds-2" && self.vcpus == 1 && self.ram == 2048 && self.disk == 20) : (self.name == var.clone_flavor.name && self.vcpus == var.clone_flavor.vcpus && self.ram == var.clone_flavor.ram && self.disk == var.clone_flavor.disk))
      error_message = "flavor_id должен совпадать с проверенным тарифом: hostvds-2 для чистого bootstrap или фактический тариф source для клона."
    }
  }
}

data "openstack_images_image_v2" "selected" {
  count       = var.clone_image_id == null ? 1 : 0
  name        = var.image_name
  visibility  = "public"
  most_recent = false

  lifecycle {
    postcondition {
      condition     = self.id == var.image_id && self.name == var.image_name
      error_message = "image_id не совпадает с выбранным public образом Ubuntu 24.04."
    }
    postcondition {
      condition     = self.min_disk_gb <= 20 && self.min_ram_mb <= 2048
      error_message = "Образ требует больше ресурсов, чем hostvds-2."
    }
  }
}

data "openstack_networking_network_v2" "selected" {
  network_id = var.network_id
  name       = var.network_name
  external   = true
  status     = "ACTIVE"

  lifecycle {
    postcondition {
      condition     = self.id == var.network_id && self.name == var.network_name
      error_message = "network_id и имя не совпадают с обнаруженной публичной сетью."
    }
  }
}

data "openstack_networking_subnet_v2" "selected" {
  subnet_id  = var.subnet_id
  network_id = var.network_id
  ip_version = 4
  cidr       = var.subnet_cidr

  lifecycle {
    postcondition {
      condition     = self.id == var.subnet_id && self.network_id == var.network_id && self.ip_version == 4 && can(cidrnetmask(self.cidr)) && (var.subnet_cidr == null || self.cidr == var.subnet_cidr)
      error_message = "subnet_id должен принадлежать выбранной сети и иметь IP version 4."
    }
  }
}

resource "openstack_networking_secgroup_v2" "candidate" {
  name                 = "${local.instance_name}-sg"
  description          = "neth1 rotation attempt ${var.attempt_id}"
  delete_default_rules = true

  depends_on = [
    terraform_data.attempt,
    data.openstack_compute_flavor_v2.selected,
    data.openstack_images_image_v2.selected,
    data.openstack_networking_network_v2.selected,
    data.openstack_networking_subnet_v2.selected
  ]
}

resource "openstack_networking_secgroup_rule_v2" "egress_ipv4" {
  count             = var.clone_image_id == null ? 1 : 0
  direction         = "egress"
  ethertype         = "IPv4"
  remote_ip_prefix  = "0.0.0.0/0"
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_secgroup_rule_v2" "ssh" {
  for_each = toset(["${var.core_ssh_ipv4}/32"])

  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 22
  port_range_max    = 22
  remote_ip_prefix  = each.value
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_secgroup_rule_v2" "clone_dhcp" {
  for_each = var.clone_image_id == null ? {} : {
    discover = { direction = "egress", port = 67, cidr = "255.255.255.255/32" }
    renew    = { direction = "egress", port = 67, cidr = data.openstack_networking_subnet_v2.selected.cidr }
    reply    = { direction = "ingress", port = 68, cidr = data.openstack_networking_subnet_v2.selected.cidr }
  }
  direction         = each.value.direction
  ethertype         = "IPv4"
  protocol          = "udp"
  port_range_min    = each.value.port
  port_range_max    = each.value.port
  remote_ip_prefix  = each.value.cidr
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_secgroup_rule_v2" "vpn_tcp" {
  for_each = var.clone_image_id == null ? toset(["80", "443"]) : toset([])

  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = tonumber(each.value)
  port_range_max    = tonumber(each.value)
  remote_ip_prefix  = "0.0.0.0/0"
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_secgroup_rule_v2" "vpn_udp" {
  count             = var.clone_image_id == null ? 1 : 0
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "udp"
  port_range_min    = 443
  port_range_max    = 443
  remote_ip_prefix  = "0.0.0.0/0"
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_secgroup_rule_v2" "xui" {
  for_each = var.xui_panel_port == null || var.clone_image_id != null ? toset([]) : var.xui_allowed_cidrs

  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = var.xui_panel_port
  port_range_max    = var.xui_panel_port
  remote_ip_prefix  = each.value
  security_group_id = openstack_networking_secgroup_v2.candidate.id
}

resource "openstack_networking_port_v2" "candidate" {
  name               = "${local.instance_name}-ipv4"
  description        = "neth1 rotation attempt ${var.attempt_id}"
  network_id         = data.openstack_networking_network_v2.selected.id
  admin_state_up     = true
  security_group_ids = [openstack_networking_secgroup_v2.candidate.id]

  # Cloudcore запрещает tenant задавать fixed_ips и port_security_enabled в shared сети.

  lifecycle {
    postcondition {
      condition = length([
        for address in self.all_fixed_ips : address if can(cidrnetmask("${address}/32"))
        ]) == 1 && alltrue([
        for address in self.all_fixed_ips : try(
          cidrhost("${address}/${split("/", data.openstack_networking_subnet_v2.selected.cidr)[1]}", 0) == cidrhost(data.openstack_networking_subnet_v2.selected.cidr, 0), false
        ) if can(cidrnetmask("${address}/32"))
      ])
      error_message = "Neutron port должен получить ровно один IPv4 из проверенного subnet CIDR."
    }
  }
}

resource "openstack_compute_instance_v2" "candidate" {
  name         = local.instance_name
  image_id     = var.clone_image_id != null ? var.clone_image_id : data.openstack_images_image_v2.selected[0].id
  flavor_id    = data.openstack_compute_flavor_v2.selected.id
  user_data    = local.cloud_init
  config_drive = true

  lifecycle {
    # Disk-clone worker owns the audited test -> final image rebuild. Reapplying
    # the original Terraform inputs must never revert the disk to the test image.
    ignore_changes = [image_id]
  }

  metadata = {
    managed_by          = "terraform"
    balagan_node        = "neth1"
    rotation_attempt_id = var.attempt_id
  }

  network {
    port = openstack_networking_port_v2.candidate.id
  }

  depends_on = [
    openstack_networking_secgroup_rule_v2.egress_ipv4,
    openstack_networking_secgroup_rule_v2.clone_dhcp,
    openstack_networking_secgroup_rule_v2.ssh,
    openstack_networking_secgroup_rule_v2.vpn_tcp,
    openstack_networking_secgroup_rule_v2.vpn_udp,
    openstack_networking_secgroup_rule_v2.xui
  ]
}
