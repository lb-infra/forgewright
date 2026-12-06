# Modèles VForge Windows pour VMware Workstation : Windows Server 2025 (Core ou
# avec bureau) et Windows 11 Entreprise, en versions d'évaluation.
#
# Lancé par « vforge modele construire <modèle> », qui
# fournit les variables par l'environnement (PKR_VAR_*). Le mot de passe de
# construction est aléatoire et sensible. WinRM n'est ouvert que le temps de la
# construction ; le scellement le referme, active SSH par clé seulement, puis
# lance sysprep (SID neuf pour chaque clone, obligatoire depuis KB5070568).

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

variable "iso_url" { type = string }
variable "iso_checksum" { type = string }
variable "output_directory" { type = string }
variable "ssh_public_key" { type = string }

variable "build_password" {
  type      = string
  sensitive = true
}

variable "vm_name" {
  type    = string
  default = "winserver2025-core"
}

variable "image_index" {
  type        = string
  default     = "1"
  description = "1 = Standard sans interface (Core), 2 = Standard avec expérience de bureau"
}

variable "admin_user" {
  type        = string
  default     = "Administrateur"
  description = "Nom du compte administrateur intégré (localisé : Administrateur sur un ISO français)"
}

variable "tools_iso" {
  type        = string
  description = "ISO des VMware Tools pour Windows, fourni avec VMware Workstation (windows.iso)"
}

variable "guest_os_type" {
  type    = string
  default = "windows2019srvnext-64"
}

variable "poste_client" {
  type        = bool
  default     = false
  description = "Windows 11 : contourne les contrôles TPM et Secure Boot de l'installation (labs uniquement)"
}

variable "openssh_msi" {
  type        = string
  description = "Paquet MSI officiel OpenSSH pour Windows (dépôt VForge), installé si Windows ne l'intègre pas"
}

variable "headless" {
  type    = bool
  default = true
}

variable "cpus" {
  type    = number
  default = 2
}

variable "memory" {
  type    = number
  default = 4096
}

variable "disk_size" {
  type    = number
  default = 61440
}

source "vmware-iso" "windows" {
  vm_name       = var.vm_name
  guest_os_type = var.guest_os_type
  firmware      = "efi"

  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = var.disk_size
  disk_adapter_type    = "nvme"
  disk_type_id         = "0"
  network              = "nat"
  network_adapter_type = "e1000e"

  iso_url      = var.iso_url
  iso_checksum = var.iso_checksum

  floppy_content = {
    "autounattend.xml" = templatefile("${path.root}/autounattend.pkrtpl", {
      build_password = var.build_password
      image_index    = var.image_index
      admin_user     = var.admin_user
      poste_client   = var.poste_client
    })
  }
  floppy_files = ["${path.root}/scripts/activer-winrm.ps1"]

  tools_mode        = "attach"
  tools_source_path = var.tools_iso

  boot_wait    = "2s"
  boot_command = ["<spacebar><wait1><spacebar><wait1><spacebar><wait1><spacebar>"]

  communicator   = "winrm"
  winrm_username = var.admin_user
  winrm_password = var.build_password
  winrm_timeout  = "90m"

  # Le scellement referme WinRM : il tourne donc dans une tâche planifiée
  # indépendante de la session WinRM de Packer, qui serait sinon coupée en route.
  shutdown_command = "schtasks /create /tn VForgeScellement /ru SYSTEM /sc once /st 00:00 /f /tr \"powershell -NoProfile -ExecutionPolicy Bypass -File C:\\VForge\\scellement.ps1\" && schtasks /run /tn VForgeScellement"
  shutdown_timeout = "60m"

  output_directory = var.output_directory
  headless         = var.headless
}

build {
  sources = ["source.vmware-iso.windows"]

  provisioner "powershell" {
    environment_vars = ["VFORGE_ADMIN=${var.admin_user}"]
    script           = "${path.root}/scripts/outils-vmware.ps1"
  }

  provisioner "windows-restart" {
    restart_timeout = "20m"
  }

  provisioner "file" {
    source      = var.openssh_msi
    destination = "C:/Windows/Temp/openssh.msi"
  }

  provisioner "powershell" {
    environment_vars = [
      "VFORGE_ADMIN=${var.admin_user}",
      "VFORGE_CLE_SSH=${var.ssh_public_key}",
      "VFORGE_CLIENT=${var.poste_client}"
    ]
    # Exécution dans une tâche planifiée locale plutôt que dans la session WinRM :
    # Windows Update (installation d'OpenSSH sur Windows 11) refuse les sessions distantes.
    elevated_user     = var.admin_user
    elevated_password = var.build_password
    script            = "${path.root}/scripts/preparation.ps1"
  }
}
