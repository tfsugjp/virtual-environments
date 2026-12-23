packer {
  required_plugins {
    azure = {
      source  = "github.com/hashicorp/azure"
      version = "= 2.6.5"
    }
    amazon = {
      source  = "github.com/hashicorp/amazon"
      version = "= 1.8.2"
    }
  }
}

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
  description = "Private VNet or public access with explicit CIDRs and the SSH port."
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
      var.network_access.mode == "public" && var.network_access.virtual_network_name == "" && var.network_access.virtual_network_resource_group_name == "" && var.network_access.virtual_network_subnet_name == "" && length(var.network_access.allowed_cidrs) > 0 && alltrue([for cidr in var.network_access.allowed_cidrs : can(cidrhost(cidr, 0)) && !can(regex("/0$", cidr))]) && length(var.network_access.allowed_ports) == 1 && contains(var.network_access.allowed_ports, 22)
    )
    error_message = "Use a private VNet, resource group and subnet, or public access with restricted CIDRs and port 22 only."
  }
  validation {
    # A set of individually restricted CIDRs can still cover an entire address family.
    # The sum is a conservative upper bound when ranges overlap.
    condition = try(
      length(var.network_access.allowed_cidrs) <= 999 &&
      sum(concat([0], [for cidr in var.network_access.allowed_cidrs :
        pow(2, 32 - split("/", cidr)[1]) if !can(regex(":", cidr))
      ])) < pow(2, 32) &&
      sum(concat([0], [for cidr in var.network_access.allowed_cidrs :
        pow(2, 128 - split("/", cidr)[1]) if can(regex(":", cidr))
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
  default = "Linux"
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
variable "ssh_clear_authorized_keys" {
  type    = bool
  default = true
}
variable "temp_resource_group_name" {
  type    = string
  default = "${env("TEMP_RESOURCE_GROUP_NAME")}"
}
variable "vm_size" {
  type    = string
  default = "Standard_D4s_v4"
}
variable "winrm_username" { // The username used to connect to the VM via WinRM
  type    = string          // Also applies to the username used to create the VM
  default = "packer"
}

// Image related variables
variable "apt_snapshot_timestamp" {
  type    = string
  default = ""
}
variable "helper_script_folder" {
  type    = string
  default = "/imagegeneration/helpers"
}
variable "image_folder" {
  type    = string
  default = "/imagegeneration"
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
  default = "/imagegeneration/imagedata.json"
}
variable "installer_script_folder" {
  type    = string
  default = "/imagegeneration/installers"
}
variable "install_password" {
  type      = string
  default   = ""
  sensitive = true
}
variable "install_user" {
  type    = string
  default = "installer"
}

// Cloud provider selection
variable "cloud_provider" {
  type    = string
  default = "azure"

  validation {
    condition     = contains(["azure", "aws"], var.cloud_provider)
    error_message = "Cloud provider must be either 'azure' or 'aws'."
  }
}

// AWS environment related variables
variable "aws_region" {
  type    = string
  default = ""
}
variable "aws_instance_type" {
  type    = string
  default = "m6i.xlarge"
}
variable "aws_ssh_username" {
  type    = string
  default = "ubuntu"
}
variable "aws_ami_name" {
  type    = string
  default = ""
}
variable "aws_source_ami_owner" {
  type    = string
  default = "099720109477"
}
variable "aws_source_ami_name_filter" {
  type    = string
  default = ""
}
variable "aws_vpc_id" {
  type    = string
  default = ""
}
variable "aws_subnet_id" {
  type    = string
  default = ""
}
variable "aws_security_group_id" {
  type    = string
  default = ""
}
variable "aws_ami_tags" {
  type    = map(string)
  default = {}
}
