source "azure-arm" "image" {
  client_cert_path   = var.client_cert_path
  client_id          = var.client_id
  client_jwt         = var.client_jwt
  client_secret      = var.client_secret
  object_id          = var.object_id
  oidc_request_token = var.oidc_request_token
  oidc_request_url   = var.oidc_request_url
  subscription_id    = var.subscription_id
  tenant_id          = var.tenant_id
  use_azure_cli_auth = var.use_azure_cli_auth

  allowed_inbound_ip_addresses           = var.network_access.allowed_cidrs
  build_resource_group_name              = var.build_resource_group_name
  communicator                           = "winrm"
  image_publisher                        = split(":", local.source_image_marketplace_sku)[0]
  image_offer                            = split(":", local.source_image_marketplace_sku)[1]
  image_sku                              = split(":", local.source_image_marketplace_sku)[2]
  image_version                          = var.source_image_version
  location                               = var.location
  managed_image_name                     = var.managed_image_name
  managed_image_resource_group_name      = var.managed_image_resource_group_name
  managed_image_storage_account_type     = var.managed_image_storage_account_type
  os_disk_size_gb                        = local.os_disk_size_gb
  os_type                                = var.image_os_type
  private_virtual_network_with_public_ip = false
  temp_resource_group_name               = var.temp_resource_group_name
  virtual_network_name                   = var.network_access.virtual_network_name
  virtual_network_resource_group_name    = var.network_access.virtual_network_resource_group_name
  virtual_network_subnet_name            = var.network_access.virtual_network_subnet_name
  winrm_port                             = 5986
  vm_size                                = var.vm_size
  winrm_expiration_time                  = var.winrm_expiration_time
  skip_create_build_key_vault            = true
  user_assigned_managed_identities = [
    regex("(?i)^/subscriptions/[a-f0-9-]+/resourceGroups/[a-z0-9._()-]+/providers/Microsoft[.]ManagedIdentity/userAssignedIdentities/[a-z0-9_-]+$", local.azure_winrm_preflight.identity_resource_id)
  ]
  user_data = base64encode(templatefile("${path.root}/azure-winrm-bootstrap.ps1", {
    certificate_helpers = file("${path.root}/azure-winrm-certificate.ps1")
    directory_guard_b64 = base64encode(file("${path.root}/../../../ansible/windows2025/roles/windows_base/files/Assert-ProtectedDirectories.ps1"))
    copy_helper_b64     = base64encode(file("${path.root}/../../../ansible/windows2025/roles/windows_base/files/Copy-ProtectedDirectoryContents.ps1"))
    configuration = base64encode(jsonencode({
      identity_client_id = regex("(?i)^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$", local.azure_winrm_preflight.identity_client_id)
      secret_id          = regex("(?i)^https://[a-z0-9-]+[.]vault[.]azure[.]net/secrets/[a-z0-9-]+/[a-f0-9]{32}$", local.azure_winrm_preflight.secret_id)
      certificate_sha256 = regex("(?i)^[a-f0-9]{64}$", local.azure_winrm_preflight.certificate_sha256)
      endpoint           = var.network_access.mode
      managed_paths      = ["C:\\RunnerProvisioning", "C:\\post-generation", var.image_folder, var.temp_dir, var.helper_script_folder]
    }))
  }))
  # Azure runs this extension before the WinRM communicator connects.
  custom_script = trimspace(<<-EOT
    powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { [Net.WebRequest]::DefaultWebProxy=$null; $data=Invoke-RestMethod -Headers @{Metadata='true'} -Uri ('http://169.254.169.254/metadata/instance/compute/userData?api-version=2021-01-01'+[char]38+'format=text'); $script=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($data)); & ([ScriptBlock]::Create($script)) } catch { [Console]::Error.WriteLine('WinRM bootstrap failed.'); exit 1 }"
  EOT
  )
  winrm_insecure = false
  winrm_use_ssl  = true
  winrm_use_ntlm = true
  winrm_username = var.winrm_username

  shared_image_gallery_destination {
    subscription         = var.subscription_id
    gallery_name         = var.gallery_name
    resource_group       = var.gallery_resource_group_name
    image_name           = var.gallery_image_name
    image_version        = var.gallery_image_version
    storage_account_type = var.gallery_storage_account_type
  }

  dynamic "azure_tag" {
    for_each = var.azure_tags
    content {
      name  = azure_tag.key
      value = azure_tag.value
    }
  }
}
