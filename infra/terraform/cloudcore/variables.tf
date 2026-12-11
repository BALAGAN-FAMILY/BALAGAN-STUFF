variable "clone_image_id" {
  description = "Private snapshot UUID, checked against the operation/project by the worker. Null keeps clean Ubuntu bootstrap."
  type        = string
  default     = null
  validation {
    condition     = var.clone_image_id == null ? true : can(regex("^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$", var.clone_image_id))
    error_message = "clone_image_id must be a private snapshot UUID."
  }
}

variable "clone_flavor" {
  description = "Actual source flavor, read and verified through Nova for disk cloning."
  type        = object({ name = string, vcpus = number, ram = number, disk = number })
  default     = null
  validation {
    condition     = var.clone_image_id == null || var.clone_flavor != null
    error_message = "A disk clone requires the verified source flavor."
  }
}

variable "attempt_id" {
  description = "Уникальный неизменяемый идентификатор попытки и её отдельного state."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{0,62}$", var.attempt_id))
    error_message = "attempt_id: 1–63 символа a-z, 0-9, дефис; первый символ — буква или цифра."
  }
}

variable "image_id" {
  description = "ID проверенного public образа Ubuntu 24.04."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$", var.image_id))
    error_message = "image_id должен быть UUID образа."
  }
}

variable "image_name" {
  description = "Точное имя public образа Ubuntu 24.04 для сверки image_id."
  type        = string
  default     = "Ubuntu 24.04"
  nullable    = false

  validation {
    condition     = can(regex("(?i)^ubuntu[ ._-]*24\\.04([ ._-].*)?$", var.image_name))
    error_message = "image_name должен обозначать Ubuntu 24.04."
  }
}

variable "flavor_id" {
  description = "ID hostvds-2 (1 vCPU, 2048 MiB RAM, 20 GB локальный диск)."
  type        = string
  nullable    = false

  validation {
    condition     = length(trimspace(var.flavor_id)) > 0 && var.flavor_id == trimspace(var.flavor_id)
    error_message = "flavor_id не может быть пустым или содержать внешние пробелы."
  }
}

variable "network_name" {
  description = "Фактическое имя публичной сети, обнаруженной runner в OpenStack."
  type        = string
  nullable    = false

  validation {
    condition     = length(var.network_name) <= 255 && !can(regex("[\\r\\n]", var.network_name))
    error_message = "Имя сети — до 255 символов, без переводов строк; выбор проверяется по UUID."
  }
}

variable "network_id" {
  description = "ID выбранной сети из проверенного mapping OpenStack."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$", var.network_id))
    error_message = "network_id должен быть UUID сети."
  }
}

variable "subnet_id" {
  description = "ID публичной IPv4 subnet выбранной сети."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$", var.subnet_id))
    error_message = "subnet_id должен быть UUID подсети."
  }
}

variable "subnet_cidr" {
  description = "Ожидаемый IPv4 CIDR subnet; null читает фактический CIDR из OpenStack."
  type        = string
  default     = null

  validation {
    condition     = var.subnet_cidr == null ? true : can(cidrnetmask(var.subnet_cidr))
    error_message = "subnet_cidr должен быть корректным IPv4 CIDR."
  }
}

variable "ssh_public_keys" {
  description = "Четыре различных OpenSSH public keys: mirox, mirox-wsl, sanya-voron, core."
  type        = map(string)
  nullable    = false

  validation {
    condition     = toset(keys(var.ssh_public_keys)) == toset(["mirox", "mirox-wsl", "sanya-voron", "core"])
    error_message = "Нужны ровно четыре ключа с именами mirox, mirox-wsl, sanya-voron, core."
  }

  validation {
    condition = alltrue([
      for key in values(var.ssh_public_keys) : can(regex(
        "^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\\.com|sk-ecdsa-sha2-nistp256@openssh\\.com) [A-Za-z0-9+/]+={0,2}( [^\\r\\n]+)?$",
        trimspace(key)
      ))
    ])
    error_message = "Допускаются только однострочные публичные OpenSSH-ключи; private keys запрещены."
  }

  validation {
    condition = length(toset([
      for key in values(var.ssh_public_keys) : join(" ", slice(split(" ", trimspace(key)), 0, min(2, length(split(" ", trimspace(key))))))
    ])) == 4
    error_message = "Публичные ключи должны иметь четыре различных key material."
  }
}

variable "ssh_allowed_cidrs" {
  description = "Устаревший input: пустой либо ровно Core/32. Firewall вычисляется из core_ssh_ipv4."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition     = length(var.ssh_allowed_cidrs) == 0 || var.ssh_allowed_cidrs == toset(["${var.core_ssh_ipv4}/32"])
    error_message = "SSH разрешён только с одного адреса Core/32; дополнительные источники запрещены."
  }
}

variable "core_ssh_ipv4" {
  description = "Фактический IPv4 Core: единственный источник SSH к новой VPS."
  type        = string
  nullable    = false

  validation {
    condition     = can(cidrnetmask("${var.core_ssh_ipv4}/32")) && !can(regex("/", var.core_ssh_ipv4))
    error_message = "core_ssh_ipv4 должен быть одним IPv4 без CIDR или hostname."
  }
}

variable "xui_panel_port" {
  description = "TCP-порт панели x-ui; null запрещает весь ingress панели."
  type        = number
  default     = null

  validation {
    condition = var.xui_panel_port == null ? true : (
      var.xui_panel_port >= 1 && var.xui_panel_port <= 65535 &&
      floor(var.xui_panel_port) == var.xui_panel_port && !contains([22, 80, 443], var.xui_panel_port)
    )
    error_message = "Порт панели — целое 1–65535, кроме 22/80/443."
  }
}

variable "xui_allowed_cidrs" {
  description = "IPv4 CIDR доступа к панели; обязательны при заданном xui_panel_port."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition = alltrue([
      for cidr in var.xui_allowed_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) > 0 || var.clone_image_id != null, false)
    ])
    error_message = "Нужны IPv4 CIDR; /0 допустим только для явно заданного доступа клонируемой панели после изоляции."
  }

  validation {
    condition     = var.xui_panel_port == null || length(var.xui_allowed_cidrs) > 0
    error_message = "При заданном xui_panel_port требуется непустой xui_allowed_cidrs."
  }
}
