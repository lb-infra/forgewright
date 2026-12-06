# Modèle VForge : Debian 13 (trixie) pour VMware Workstation.
#
# Ce fichier est lancé par « vforge modele construire debian13 », qui fournit
# les variables par l'environnement (PKR_VAR_*). Le mot de passe de construction
# est aléatoire, marqué sensible (masqué dans les journaux) et verrouillé à la
# fin : le modèle final n'accepte que la clé SSH de VForge.

packer {
  required_version = ">= 1.11.0"
  # Version figée : la 2.1.6 est acceptée par Smart App Control (Windows), alors
  # qu'une version plus récente, pas encore « connue », est bloquée. À faire
  # évoluer volontairement, après essai.
  required_plugins {
    vmware = {
      source  = "github.com/hashicorp/vmware"
      version = "= 2.1.6"
    }
  }
}

variable "iso_url" {
  type        = string
  description = "Chemin de l'ISO netinst Debian 13 dans le dépôt VForge"
}

variable "iso_checksum" {
  type        = string
  description = "Empreinte de l'ISO, de la forme sha512:..."
}

variable "output_directory" {
  type        = string
  description = "Dossier du modèle construit (une version par dossier)"
}

variable "build_password" {
  type      = string
  sensitive = true
}

variable "ssh_public_key" {
  type        = string
  description = "Clé publique SSH de VForge, seule autorisée sur le modèle final"
}

variable "headless" {
  type    = bool
  default = false
}

variable "cpus" {
  type    = number
  default = 2
}

variable "memory" {
  type    = number
  default = 2048
}

variable "disk_size" {
  type    = number
  default = 20480
}

locals {
  preseed = templatefile("${path.root}/preseed.pkrtpl", {
    build_password = var.build_password
  })
}

source "vmware-iso" "debian13" {
  vm_name       = "debian13"
  guest_os_type = "debian12-64"
  firmware      = "efi"

  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = var.disk_size
  disk_adapter_type    = "nvme"
  disk_type_id         = "0"
  network              = "nat"
  network_adapter_type = "vmxnet3"

  iso_url      = var.iso_url
  iso_checksum = var.iso_checksum

  http_content  = { "/preseed.cfg" = local.preseed }
  http_port_min = 8100
  http_port_max = 8150

  boot_wait = "5s"
  boot_command = [
    "c<wait3>",
    "linux /install.amd/vmlinuz auto=true priority=critical ",
    "url=http://{{ .HTTPIP }}:{{ .HTTPPort }}/preseed.cfg ",
    "locale=fr_FR.UTF-8 keymap=fr hostname=debian13 domain= ",
    "interface=auto --- quiet<enter>",
    "initrd /install.amd/initrd.gz<enter>",
    "boot<enter>"
  ]

  communicator = "ssh"
  ssh_username = "vforge"
  ssh_password = var.build_password
  ssh_timeout  = "60m"

  # Le scellement verrouille les mots de passe, supprime les clés d'hôte SSH
  # et l'identifiant machine, puis éteint la VM.
  shutdown_command = "sudo /usr/local/sbin/vforge-scellement"
  shutdown_timeout = "10m"

  output_directory = var.output_directory
  headless         = var.headless
}

build {
  sources = ["source.vmware-iso.debian13"]

  provisioner "shell" {
    environment_vars = ["SSH_PUBLIC_KEY=${var.ssh_public_key}"]
    execute_command  = "{{ .Vars }} sudo -E sh -eu '{{ .Path }}'"
    script           = "${path.root}/scripts/preparation.sh"
  }
}
