variable "azure_winrm_preflight_file" {
  type    = string
  default = "${env("AZURE_WINRM_PREFLIGHT_FILE")}"
}

locals {
  azure_winrm_preflight = jsondecode(file(var.azure_winrm_preflight_file))
}
