// Authentication related variables
variable "client_cert_path" {
  type    = string
  default = "${env("ARM_CLIENT_CERT_PATH")}"
}
variable "client_id" {
  type    = string
  default = "${env("ARM_CLIENT_ID")}"
}
variable "client_jwt" {
  type      = string
  default   = "${env("ARM_CLIENT_JWT")}"
  sensitive = true
}
variable "client_secret" {
  type      = string
  default   = "${env("ARM_CLIENT_SECRET")}"
  sensitive = true
}
variable "object_id" {
  type    = string
  default = "${env("ARM_OBJECT_ID")}"
}
variable "oidc_request_token" {
  type      = string
  default   = ""
  sensitive = true
}
variable "oidc_request_url" {
  type      = string
  default   = ""
  sensitive = true
}
variable "subscription_id" {
  type    = string
  default = "${env("ARM_SUBSCRIPTION_ID")}"
}
variable "tenant_id" {
  type    = string
  default = "${env("ARM_TENANT_ID")}"
}
variable "use_azure_cli_auth" {
  type    = bool
  default = false
}

// Azure environment related variables
variable "network_access" {
  description = "Private VNet or public access with explicit CIDRs and the HTTPS WinRM port."
  type = object({
    mode                                = string
    virtual_network_name                = string
    virtual_network_resource_group_name = string
    virtual_network_subnet_name         = string
    allowed_cidrs                       = list(string)
    allowed_ports                       = list(number)
  })
  default = {
    mode                                = "private"
    virtual_network_name                = "${env("VNET_NAME")}"
    virtual_network_resource_group_name = "${env("VNET_RESOURCE_GROUP")}"
    virtual_network_subnet_name         = "${env("VNET_SUBNET")}"
    allowed_cidrs                       = []
    allowed_ports                       = []
  }
  validation {
    condition = (
      var.network_access.mode == "private" ?
      length(trimspace(var.network_access.virtual_network_name)) > 0 && length(trimspace(var.network_access.virtual_network_resource_group_name)) > 0 && length(trimspace(var.network_access.virtual_network_subnet_name)) > 0 && length(var.network_access.allowed_cidrs) == 0 && length(var.network_access.allowed_ports) == 0 :
      var.network_access.mode == "public" && var.network_access.virtual_network_name == "" && var.network_access.virtual_network_resource_group_name == "" && var.network_access.virtual_network_subnet_name == "" && length(var.network_access.allowed_cidrs) > 0 && alltrue([for cidr in var.network_access.allowed_cidrs : can(cidrhost(cidr, 0)) && !can(regex("/0$", cidr))]) && length(var.network_access.allowed_ports) == 1 && contains(var.network_access.allowed_ports, 5986)
    )
    error_message = "Use a private VNet, resource group and subnet, or public access with restricted CIDRs and port 5986 only."
  }
  validation {
    # A set of individually restricted CIDRs can still cover an entire address family.
    # The sum is a conservative upper bound when ranges overlap.
    condition = try(
      length(var.network_access.allowed_cidrs) <= 999 &&
      sum(concat([0], [for cidr in var.network_access.allowed_cidrs :
        pow(2, 32 - tonumber(split("/", cidr)[1])) if !can(regex(":", cidr))
      ])) < pow(2, 32) &&
      sum(concat([0], [for cidr in var.network_access.allowed_cidrs :
        pow(2, 128 - tonumber(split("/", cidr)[1])) if can(regex(":", cidr))
      ])) < pow(2, 128),
      false
    )
    error_message = "Public CIDRs must be bounded and cannot cover an entire address family."
  }
}
variable "azure_tags" {
  type    = map(string)
  default = {}
}
variable "build_key_vault_name" {
  type    = string
  default = "${env("BUILD_KEY_VAULT_NAME")}"
}
variable "build_key_vault_secret_name" {
  type    = string
  default = "${env("BUILD_KEY_VAULT_SECRET_NAME")}"
}
variable "build_resource_group_name" {
  type    = string
  default = "${env("BUILD_RG_NAME")}"
}
variable "gallery_image_name" {
  type    = string
  default = "${env("GALLERY_IMAGE_NAME")}"
}
variable "gallery_image_version" {
  type    = string
  default = "${env("GALLERY_IMAGE_VERSION")}"
}
variable "gallery_name" {
  type    = string
  default = "${env("GALLERY_NAME")}"
}
variable "gallery_resource_group_name" {
  type    = string
  default = "${env("GALLERY_RG_NAME")}"
}
variable "gallery_storage_account_type" {
  type    = string
  default = "${env("GALLERY_STORAGE_ACCOUNT_TYPE")}"
}
variable "image_os_type" {
  type    = string
  default = "Windows"
}
variable "location" {
  type    = string
  default = ""
}
variable "managed_image_name" {
  type    = string
  default = ""
}
variable "managed_image_resource_group_name" {
  type    = string
  default = "${env("ARM_RESOURCE_GROUP")}"
}
variable "managed_image_storage_account_type" {
  type    = string
  default = "Premium_LRS"
}
variable "os_disk_size_gb" {
  type    = number
  default = null
}
variable "source_image_version" {
  type    = string
  default = "latest"
}
variable "temp_resource_group_name" {
  type    = string
  default = "${env("TEMP_RESOURCE_GROUP_NAME")}"
}
variable "vm_size" {
  type    = string
  default = "Standard_F8s_v2"
}
variable "winrm_expiration_time" { // A time duration with which to set the WinRM certificate to expire
  type    = string                 // Also applies to key vault secret expiration time
  default = "1440h"
}
variable "winrm_username" { // The username used to connect to the VM via WinRM
  type    = string          // Also applies to the username used to create the VM
  default = "packer"
}

// Image related variables
variable "agent_tools_directory" {
  type    = string
  default = "C:\\hostedtoolcache\\windows"
}
variable "helper_script_folder" {
  type    = string
  default = "C:\\Program Files\\WindowsPowerShell\\Modules\\"
}
variable "image_folder" {
  type    = string
  default = "C:\\image"
}
variable "image_os" {
  type    = string
  default = ""
}
variable "image_version" {
  type    = string
  default = "dev"
}
variable "imagedata_file" {
  type    = string
  default = "C:\\imagedata.json"
}
variable "install_password" {
  type      = string
  default   = ""
  sensitive = true
  validation {
    condition = (
      can(regex("^[a-zA-Z0-9]{32,128}$", var.install_password)) &&
      can(regex("[A-Z]", var.install_password)) &&
      can(regex("[a-z]", var.install_password)) &&
      can(regex("[0-9]", var.install_password))
    )
    error_message = "The build password must contain 32 to 128 alphanumeric characters, including uppercase, lowercase and digits."
  }
}
variable "install_user" {
  type    = string
  default = "installer"
  validation {
    condition     = can(regex("^[a-zA-Z][a-zA-Z0-9_-]{0,19}$", var.install_user))
    error_message = "The build user must be a valid local account name of at most 20 characters."
  }
}
variable "temp_dir" {
  type    = string
  default = "D:\\temp"
}
