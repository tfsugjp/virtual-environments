"""Exercise live PowerShell module provisioning without accessing a host."""

from pathlib import Path
import os
import shutil
import subprocess
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
PWSH = shutil.which("pwsh")


class PrivatePowerShellModules(unittest.TestCase):
    def test_live_paths_exclude_shared_module_roots(self):
        for name in ("Install-PowerShellModules.ps1", "Install-PowerShellAzModules.ps1",
                     "Install-Toolset.ps1", "Configure-Toolset.ps1"):
            with self.subTest(name=name):
                source = (BUILD / name).read_text(encoding="utf-8")
                self.assertIn("Initialize-PrivatePowerShellModulePath", source)
                self.assertIn("$env:LIVE_HOST_PROVISIONING -eq 'true'", source)
        source = (BUILD / "Private-PowerShellModules.ps1").read_text(encoding="utf-8")
        self.assertNotIn("/usr/local/share/powershell/Modules", source)
        self.assertNotIn("/usr/share/az_", source)
        self.assertIn("Save-PSResource @parameters", source)
        self.assertIn("TemporaryPath = $temporary", source)
        self.assertIn("TrustRepository = $true", source)
        self.assertNotIn("Install-PackageProvider", source)
        self.assertIn("publish_provisioning_tree", source)

    def test_php_live_does_not_append_environment(self):
        source = (BUILD / "install-php.sh").read_text(encoding="utf-8")
        self.assertIn("if [[ \"$live_host\" != true ]]; then\n"
                      "    prepend_etc_environment_path", source)

    @unittest.skipUnless(PWSH and os.name == "posix", "Linux PowerShell is required")
    def test_gallery_validation_and_matching_tree_reuse(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:PRIVATE_MODULE_HELPER
function Get-PSResourceRepository {
    [pscustomobject]@{ Uri = $env:GALLERY_URL }
}
function Find-PSResource {
    [pscustomobject]@{ Version = [version]'2.3.4' }
}
$env:GALLERY_URL = 'https://example.invalid/api/v2'
$rejected = $false
try { Assert-OfficialPowerShellGallery } catch { $rejected = $true }
if (-not $rejected) { throw 'Accepted a non-Gallery source' }
$env:GALLERY_URL = 'https://www.powershellgallery.com/api/v2/'
Assert-OfficialPowerShellGallery
$resolved = @(Resolve-PrivatePowerShellModules -Requests @(@{ Name = 'Pester' }))
if ($resolved.Count -ne 1 -or $resolved[0].Version -ne '2.3.4') { throw 'Incorrect latest version' }
$rejected = $false
try { Resolve-PrivatePowerShellModules -Requests @(@{ Name = '../bad'; Version = '1.0' }) | Out-Null }
catch { $rejected = $true }
if (-not $rejected) { throw 'Accepted an unsafe module name' }
function Assert-PrivatePowerShellTree { param($Path) }
function Test-PrivatePowerShellModules { param($Root, $Requests) return $true }
function Save-PSResource { throw 'A matching tree must be reused' }
Install-PrivatePowerShellModules -Tree 'powershell-modules' -Requests @(@{ Name = 'Pester'; Version = '2.3.4' })
"""
        result = subprocess.run(
            [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "PRIVATE_MODULE_HELPER": str(BUILD / "Private-PowerShellModules.ps1")},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(PWSH and os.name == "posix", "Linux PowerShell is required")
    def test_private_search_path_validates_each_tree_before_enabling_it(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:PRIVATE_MODULE_HELPER
function Import-Module {}
function Get-Module { [pscustomobject]@{ Version = [version]'1.2.1' } }
$script:checked = @()
function Assert-PrivatePowerShellTree {
    param($Path)
    $script:checked += $Path
    if ($script:reject -and $Path -eq $script:PrivateAzModulesRoot) { throw 'Rejected tree' }
}
$env:PSModulePath = 'unchanged'
$script:reject = $true
$failed = $false
try { Initialize-PrivatePowerShellModulePath } catch { $failed = $true }
if (-not $failed -or $env:PSModulePath -ne 'unchanged') { throw 'Unverified path enabled' }
$script:reject = $false
$script:checked = @()
Initialize-PrivatePowerShellModulePath
if ($script:checked.Count -ne 3 -or $env:PSModulePath -notlike '*powershell-az-modules*') {
    throw 'Protected module paths were not validated'
}
if ($env:PSModulePath -match '/usr/share|/usr/local/share') { throw 'Shared path enabled' }
"""
        result = subprocess.run(
            [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "PRIVATE_MODULE_HELPER": str(BUILD / "Private-PowerShellModules.ps1")},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(PWSH and os.name == "posix", "Linux PowerShell is required")
    def test_missing_manifest_dependency_prevents_reuse(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:PRIVATE_MODULE_HELPER
function Get-Module {
    [pscustomobject]@{
        Version = [version]'1.0.0'
        ModuleBase = '/private/Example/1.0.0'
        Path = '/private/Example/1.0.0/Example.psd1'
    }
}
function Test-ModuleManifest { throw 'Missing dependency' }
$env:PSModulePath = 'original'
$reusable = Test-PrivatePowerShellModules -Root '/private' -Requests @(@{ Name = 'Example'; Version = '1.0.0' })
if ($reusable -or $env:PSModulePath -ne 'original') { throw 'Incomplete tree was reused' }
"""
        result = subprocess.run(
            [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "PRIVATE_MODULE_HELPER": str(BUILD / "Private-PowerShellModules.ps1")},
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
