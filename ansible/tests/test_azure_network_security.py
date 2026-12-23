"""Regression tests for the Azure VM helper. Azure CLI calls are mocked."""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "helpers" / "CreateAzureVMFromPackerTemplate.ps1"
TEMPLATE = ROOT / "helpers" / "azure-vm-deployment.json"
GENERATOR = ROOT / "helpers" / "GenerateResourcesAndImage.ps1"
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
PASSWORD = "test-only-password-not-for-azure"

MOCK_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
. $env:AZURE_VM_HELPER
$global:Calls = [Collections.Generic.List[object]]::new()
$global:ParameterPath = $null
$global:ProtectedPassword = $false
function global:az {
    $global:LASTEXITCODE = 0
    $global:Calls.Add([object]@($args))
    if ($args[0] -eq 'image') { return '{"id":"/subscriptions/test/images/test","storageProfile":{"osDisk":{"osType":"Linux"}}}' }
    if ($args[0] -eq 'resource') { return }
    if ($args[0] -eq 'deployment') {
        $index = [Array]::IndexOf($args, '--parameters')
        $global:ParameterPath = $args[$index + 1].Substring(1)
        $parameters = Get-Content -Raw -LiteralPath $global:ParameterPath | ConvertFrom-Json
        $global:ProtectedPassword = $parameters.parameters.adminPassword.value -ceq $env:TEST_PASSWORD
        return
    }
    if ($args[0] -eq 'network') {
        switch ($args[1]) {
            'vnet' { if ($args[2] -eq 'create') { return '{"newVNet":{"subnets":[{"id":"/subnet"}]}}' } }
            'nsg' {
                if ($args[2] -eq 'create') { return '{"NewNSG":{"id":"/nsg"}}' }
                if ($args[2] -eq 'rule' -and $env:FAIL_RULE) { $global:LASTEXITCODE = 1 }
                return
            }
            'nic' { if ($args[2] -eq 'create') { return '{"NewNIC":{"id":"/nic"}}' }; return }
            'public-ip' { if ($args[2] -eq 'create') { return '{"publicIp":{"id":"/pip"}}' }; return }
        }
        return
    }
    throw 'Unexpected mocked command.'
}
$failure = $false
try {
    $options = @{
        SubscriptionId = 'test'
        ResourceGroupName = 'test'
        ManagedImageName = 'test'
        VirtualMachineName = 'test'
        AdminUsername = 'testuser'
        AdminPassword = $env:TEST_PASSWORD
        AzureLocation = 'test'
    }
    if ($env:PUBLIC_MODE -eq 'valid') {
        $options.EnablePublicIp = $true
        $options.AllowedSourceCidr = @('192.0.2.0/24', '2001:db8::/32')
        $options.AllowedInboundPort = @(22, 443)
    }
    elseif ($env:PUBLIC_MODE -eq 'invalid') {
        $options.EnablePublicIp = $true
        $options.AllowedSourceCidr = @('0.0.0.0/1', '128.0.0.0/1')
        $options.AllowedInboundPort = @(22)
    }
    CreateAzureVMFromPackerTemplate @options
}
catch { $failure = $true }
$result = @{
    calls = @($global:Calls.ToArray())
    failed = $failure
    protectedPassword = $global:ProtectedPassword
    parameterFileRemoved = (-not $global:ParameterPath -or -not (Test-Path -LiteralPath $global:ParameterPath))
}
Write-Output ('RESULT:' + ($result | ConvertTo-Json -Depth 8 -Compress))
"""


@unittest.skipUnless(POWERSHELL, "PowerShell is required for mocked helper tests")
class AzureVmBehaviorTests(unittest.TestCase):
    def invoke(self, mode="", fail_rule=False):
        env = os.environ.copy()
        env.update(
            AZURE_VM_HELPER=str(HELPER),
            TEST_PASSWORD=PASSWORD,
            PUBLIC_MODE=mode,
            FAIL_RULE="1" if fail_rule else "",
        )
        process = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", MOCK_SCRIPT],
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertNotIn(PASSWORD, process.stdout + process.stderr)
        line = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
        result = json.loads(line.removeprefix("RESULT:"))
        self.assertNotIn(PASSWORD, json.dumps(result["calls"]))
        self.assertTrue(result["parameterFileRemoved"])
        return result

    def test_private_by_default_and_safe_password_delivery(self):
        result = self.invoke()
        self.assertFalse(result["failed"])
        self.assertTrue(result["protectedPassword"])
        self.assertFalse(any(call[:2] == ["network", "public-ip"] for call in result["calls"]))
        self.assertTrue(any(call[:3] == ["deployment", "group", "create"] for call in result["calls"]))

    def test_public_rules_are_installed_before_public_ip(self):
        result = self.invoke("valid")
        self.assertFalse(result["failed"])
        calls = result["calls"]
        rules = [i for i, call in enumerate(calls) if call[:4] == ["network", "nsg", "rule", "create"]]
        nic = next(i for i, call in enumerate(calls) if call[:3] == ["network", "nic", "create"])
        public_ip = next(i for i, call in enumerate(calls) if call[:3] == ["network", "public-ip", "create"])
        self.assertEqual(5, len(rules))
        self.assertLess(max(rules), nic)
        self.assertLess(nic, public_ip)
        self.assertIn("--network-security-group", calls[nic])
        self.assertIn("Deny", calls[rules[-1]])

    def test_unrestricted_ranges_are_rejected_before_any_cloud_call(self):
        result = self.invoke("invalid")
        self.assertTrue(result["failed"])
        self.assertFalse(result["calls"])

    def test_failed_nsg_rule_never_creates_public_ip(self):
        result = self.invoke("valid", fail_rule=True)
        self.assertTrue(result["failed"])
        self.assertFalse(any(call[:2] == ["network", "public-ip"] for call in result["calls"]))
        self.assertTrue(any(call[:3] == ["network", "nsg", "delete"] for call in result["calls"]))

    def test_repeated_deployments_use_distinct_network_names(self):
        first, second = self.invoke("valid"), self.invoke("valid")
        first_vnet = next(call for call in first["calls"] if call[:3] == ["network", "vnet", "create"])
        second_vnet = next(call for call in second["calls"] if call[:3] == ["network", "vnet", "create"])
        self.assertNotEqual(first_vnet[first_vnet.index("--name") + 1], second_vnet[second_vnet.index("--name") + 1])

    def test_private_directory_is_created_once_with_restricted_permissions(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:AZURE_VM_HELPER
$directory = New-AzureVmPrivateParameterDirectory -Path $env:TEST_DIRECTORY
$rejected = $false
try { $null = New-AzureVmPrivateParameterDirectory -Path $env:TEST_DIRECTORY }
catch { $rejected = $true }
$protected = $true
if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
    $acl = Get-Acl -LiteralPath $directory
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    $protected = $acl.AreAccessRulesProtected -and -not @($rules | Where-Object {
        $_.IdentityReference.Value -notin @($user, 'S-1-5-18')
    }).Count
}
Write-Output ('RESULT:' + (ConvertTo-Json -Compress @{ rejected = $rejected; protected = $protected }))
"""
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "private"
            env = os.environ.copy()
            env.update(AZURE_VM_HELPER=str(HELPER), TEST_DIRECTORY=str(directory))
            process = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                env=env, text=True, capture_output=True, check=True,
            )
            line = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertEqual({"rejected": True, "protected": True}, json.loads(line[7:]))
            if os.name != "nt":
                self.assertEqual(0, stat.S_IMODE(directory.stat().st_mode) & 0o077)

    def test_private_file_creation_rejects_existing_files_and_links(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:AZURE_VM_HELPER
$results = @()
foreach ($path in ($env:TEST_PATHS | ConvertFrom-Json)) {
    try {
        $stream = Open-AzureVmPrivateParameterFile -Path $path
        $stream.Dispose()
        $results += $false
    }
    catch { $results += $true }
}
Write-Output ('RESULT:' + (ConvertTo-Json -InputObject $results -Compress))
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "target"
            target.write_text("original", encoding="utf-8")
            link, dangling = root / "link", root / "dangling"
            try:
                link.symlink_to(target)
                dangling.symlink_to(root / "missing")
            except OSError as error:
                self.skipTest(f"Symbolic links are unavailable: {error}")
            env = os.environ.copy()
            env.update(AZURE_VM_HELPER=str(HELPER), TEST_PATHS=json.dumps([str(target), str(link), str(dangling)]))
            process = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                env=env, text=True, capture_output=True, check=True,
            )
            line = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertEqual([True, True, True], json.loads(line[7:]))
            self.assertEqual("original", target.read_text(encoding="utf-8"))
            self.assertTrue(link.is_symlink())
            self.assertTrue(dangling.is_symlink())
            self.assertFalse((root / "missing").exists())

    def test_private_file_has_restricted_permissions_on_creation(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:AZURE_VM_HELPER
$stream = Open-AzureVmPrivateParameterFile -Path $env:TEST_FILE
$stream.Dispose()
$protected = $true
if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
    $acl = Get-Acl -LiteralPath $env:TEST_FILE
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    $protected = $acl.AreAccessRulesProtected -and -not @($rules | Where-Object {
        $_.IdentityReference.Value -notin @($user, 'S-1-5-18')
    }).Count
}
Write-Output ('RESULT:' + (ConvertTo-Json -Compress @{ protected = $protected }))
"""
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "private"
            env = os.environ.copy()
            env.update(AZURE_VM_HELPER=str(HELPER), TEST_FILE=str(file))
            process = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                env=env, text=True, capture_output=True, check=True,
            )
            line = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertTrue(json.loads(line[7:])["protected"])
            if os.name != "nt":
                self.assertEqual(0, stat.S_IMODE(file.stat().st_mode) & 0o077)

    def test_private_directory_creation_rejects_a_directory_link(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:AZURE_VM_HELPER
try {
    $null = New-AzureVmPrivateParameterDirectory -Path $env:TEST_LINK
    $rejected = $false
}
catch { $rejected = $true }
Write-Output ('RESULT:' + (ConvertTo-Json -Compress @{ rejected = $rejected }))
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "target"
            target.mkdir()
            link = root / "link"
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"Symbolic links are unavailable: {error}")
            env = os.environ.copy()
            env.update(AZURE_VM_HELPER=str(HELPER), TEST_LINK=str(link))
            process = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                env=env, text=True, capture_output=True, check=True,
            )
            line = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertTrue(json.loads(line[7:])["rejected"])
            self.assertTrue(link.is_symlink())
            self.assertEqual([], list(target.iterdir()))


class AzureSecretConfigurationTests(unittest.TestCase):
    def test_arm_password_is_secure_and_never_an_output(self):
        template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        self.assertEqual("secureString", template["parameters"]["adminPassword"]["type"])
        self.assertNotIn("outputs", template)

    def test_packer_secrets_are_not_command_line_variables(self):
        source = GENERATOR.read_text(encoding="utf-8")
        for name in ("client_secret", "install_password", "oidc_request_token", "oidc_request_url"):
            self.assertNotRegex(source, rf"(?i)-var(?:=|\s+)[\"']?{name}=")
        self.assertIn("PKR_VAR_", source)
        self.assertIn("finally", source)

    def test_azure_templates_use_explicit_network_access_contract(self):
        for platform, port in (("ubuntu", "22"), ("windows", "5986")):
            with self.subTest(platform=platform):
                templates = ROOT / "images" / platform / "templates"
                source = "\n".join(path.read_text(encoding="utf-8") for path in templates.glob("*.pkr.hcl"))
                self.assertIn('variable "network_access"', source)
                for field in ("mode", "virtual_network_name", "virtual_network_subnet_name", "allowed_cidrs", "allowed_ports"):
                    self.assertIn(f"network_access.{field}", source)
                self.assertIn('"private"', source)
                self.assertIn('"public"', source)
                self.assertIn(port, source)


class RealPackerNetworkValidationTests(unittest.TestCase):
    def test_network_access_validation_in_packer(self):
        packer = shutil.which("packer")
        if not packer:
            if os.environ.get("CI"):
                self.fail("Packer is required in CI")
            self.skipTest("Packer is not installed")

        private = {
            "mode": "private",
            "virtual_network_name": "test-vnet",
            "virtual_network_resource_group_name": "test-group",
            "virtual_network_subnet_name": "test-subnet",
            "allowed_cidrs": [],
            "allowed_ports": [],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = root / "fixture"
            fixture.mkdir()
            plugins = root / "plugins"
            plugins.mkdir()
            # The built-in null builder is only validated, never built or connected.
            (fixture / "fixture.pkr.hcl").write_text(
                'source "null" "fixture" {\n  communicator = "none"\n}\n'
                'build {\n  sources = ["source.null.fixture"]\n}\n',
                encoding="utf-8",
            )
            environment = {
                key: value for key, value in os.environ.items()
                if not key.upper().startswith(("PKR_VAR_", "PACKER_", "VNET_", "HCP_"))
            }
            environment.update(PACKER_PLUGIN_PATH=str(plugins), HCP_PACKER_REGISTRY="OFF")
            variables_file = root / "network.pkrvars.json"
            for platform, port in (("ubuntu", 22), ("windows", 5986)):
                definition = (
                    ROOT / "images" / platform / "templates" / f"variable.{platform}.pkr.hcl"
                ).read_text(encoding="utf-8")
                match = re.search(r'(?ms)^variable\s+"network_access"\s*\{.*?^\}', definition)
                self.assertIsNotNone(match, f"{platform} network_access variable is missing")
                variable_block = match.group()
                messages = re.findall(r'error_message\s*=\s*"([^"]+)"', variable_block)
                self.assertTrue(messages, "Expected network validation rules")
                (fixture / "variables.pkr.hcl").write_text(variable_block + "\n", encoding="utf-8")
                public = {
                    "mode": "public",
                    "virtual_network_name": "",
                    "virtual_network_resource_group_name": "",
                    "virtual_network_subnet_name": "",
                    "allowed_cidrs": ["192.0.2.0/24", "2001:db8::/32"],
                    "allowed_ports": [port],
                }
                cases = [
                    ("private", private, True),
                    ("public", public, True),
                    ("ipv4 /0", {**public, "allowed_cidrs": ["0.0.0.0/0"]}, False),
                    ("ipv6 /0", {**public, "allowed_cidrs": ["::/0"]}, False),
                    ("ipv4 2x/1", {**public, "allowed_cidrs": ["0.0.0.0/1", "128.0.0.0/1"]}, False),
                    ("ipv6 2x/1", {**public, "allowed_cidrs": ["::/1", "8000::/1"]}, False),
                    ("wrong port", {**public, "allowed_ports": [443]}, False),
                    ("missing CIDRs", {**public, "allowed_cidrs": []}, False),
                    ("unset", None, False),
                    ("private defaults", "vnet-env", True),
                ]
                for name, access, expected in cases:
                    with self.subTest(platform=platform, case=name):
                        command = [packer, "validate"]
                        case_environment = environment.copy()
                        if access == "vnet-env":
                            case_environment.update(
                                VNET_NAME="test-vnet", VNET_RESOURCE_GROUP="test-group",
                                VNET_SUBNET="test-subnet",
                            )
                        elif access is not None:
                            variables_file.write_text(json.dumps({"network_access": access}), encoding="utf-8")
                            command.append(f"-var-file={variables_file}")
                        command.append(str(fixture))
                        result = subprocess.run(
                            command, cwd=root, env=case_environment, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=60,
                        )
                        output = " ".join((result.stdout + result.stderr).split())
                        if expected:
                            self.assertEqual(0, result.returncode, output)
                        else:
                            self.assertNotEqual(0, result.returncode, output)
                            self.assertTrue(any(message in output for message in messages), output)


@unittest.skipUnless(POWERSHELL, "PowerShell is required for mocked helper tests")
class PackerNetworkContractTests(unittest.TestCase):
    def test_private_and_public_contract(self):
        private = {
            "mode": "private",
            "virtual_network_name": "vnet",
            "virtual_network_resource_group_name": "group",
            "virtual_network_subnet_name": "subnet",
            "allowed_cidrs": [],
            "allowed_ports": [],
        }
        public = {
            "mode": "public",
            "virtual_network_name": "",
            "virtual_network_resource_group_name": "",
            "virtual_network_subnet_name": "",
            "allowed_cidrs": ["192.0.2.0/24", "2001:db8::/32"],
            "allowed_ports": [22],
        }
        cases = [
            (private, 22, True),
            (public, 22, True),
            ({**public, "allowed_ports": [5986]}, 5986, True),
            ({**private, "virtual_network_subnet_name": ""}, 22, False),
            ({**private, "allowed_ports": [22]}, 22, False),
            ({**public, "virtual_network_name": "vnet"}, 22, False),
            ({**public, "allowed_cidrs": []}, 22, False),
            ({**public, "allowed_cidrs": ["*"]}, 22, False),
            ({**public, "allowed_cidrs": ["0.0.0.0/0"]}, 22, False),
            ({**public, "allowed_cidrs": ["::/0"]}, 22, False),
            ({**public, "allowed_cidrs": ["0.0.0.0/1", "128.0.0.0/1"]}, 22, False),
            ({**public, "allowed_cidrs": ["192.0.2.1/24"]}, 22, False),
            ({**public, "allowed_ports": [22, 443]}, 22, False),
            ({**public, "allowed_ports": [5986]}, 22, False),
            ({**public, "allowed_ports": ["22"]}, 22, False),
            ({**public, "unexpected": True}, 22, False),
        ]
        script = r"""
$ErrorActionPreference = 'Stop'
. $env:NETWORK_HELPER
$results = @()
foreach ($case in ($env:CASES | ConvertFrom-Json)) {
    try {
        $null = ConvertTo-AzurePackerNetworkAccess -NetworkAccess $case.value -CommunicatorPort $case.port
        $results += $true
    }
    catch { $results += $false }
}
Write-Output ('RESULT:' + (ConvertTo-Json -InputObject $results -Compress))
"""
        env = os.environ.copy()
        env.update(
            NETWORK_HELPER=str(ROOT / "helpers" / "AzureNetworkRestrictions.ps1"),
            CASES=json.dumps([{"value": value, "port": port} for value, port, _ in cases]),
        )
        process = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            env=env, text=True, capture_output=True, check=True,
        )
        result = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
        self.assertEqual([expected for _, _, expected in cases], json.loads(result[7:]))

    def test_packer_environment_is_restored_after_failure(self):
        script = r"""
$ErrorActionPreference = 'Stop'
function global:Import-Module {}
. $env:GENERATOR
$env:PKR_VAR_client_secret = 'previous'
$env:PACKER_LOG = '1'
$global:Observed = $false
function global:Test-PackerCommand {
    $global:Observed = ($env:PKR_VAR_client_secret -ceq $env:TEST_PASSWORD -and
        -not $env:PACKER_LOG -and $args -notcontains $env:TEST_PASSWORD)
    $global:LASTEXITCODE = 42
}
try {
    Invoke-PackerWithProtectedVariables -PackerPath 'Test-PackerCommand' -Arguments @('build') -Variables @{
        client_secret = $env:TEST_PASSWORD
    }
}
catch {}
$restored = $env:PKR_VAR_client_secret -ceq 'previous' -and $env:PACKER_LOG -ceq '1'
Write-Output ('RESULT:' + (ConvertTo-Json -Compress @{ observed = $global:Observed; restored = $restored }))
"""
        env = os.environ.copy()
        env.update(GENERATOR=str(GENERATOR), TEST_PASSWORD=PASSWORD)
        process = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            env=env, text=True, capture_output=True, check=True,
        )
        self.assertNotIn(PASSWORD, process.stdout + process.stderr)
        result = next(line for line in process.stdout.splitlines() if line.startswith("RESULT:"))
        self.assertEqual({"observed": True, "restored": True}, json.loads(result[7:]))


if __name__ == "__main__":
    unittest.main()
