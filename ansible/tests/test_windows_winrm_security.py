"""Regression coverage for Windows directory and WinRM trust boundaries."""

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "images/windows/templates"
ROLE = ROOT / "ansible/windows2025/roles/windows_base"


def read(path):
    return path.read_text(encoding="utf-8")


class WindowsWinRMPolicyTests(unittest.TestCase):
    def test_inventories_require_certificate_validation(self):
        for environment in ("production", "staging"):
            with self.subTest(environment=environment):
                inventory = read(ROOT / f"ansible/windows2025/inventories/{environment}/hosts.yml")
                self.assertIn("ansible_winrm_server_cert_validation: validate", inventory)
                self.assertNotIn("ansible_winrm_server_cert_validation: ignore", inventory)

    def test_directory_guard_precedes_privileged_writes(self):
        tasks = read(ROLE / "tasks/main.yml")
        guard = read(ROLE / "files/Assert-ProtectedDirectories.ps1")
        self.assertLess(tasks.index("Assert-ProtectedDirectories.ps1"), tasks.index("ansible.windows.win_copy"))
        for requirement in (
            "ReparsePoint",
            "GetOwner",
            "GetAccessRules",
            "ChangePermissions",
            "TakeOwnership",
            "DeleteSubdirectoriesAndFiles",
            "SetAccessRuleProtection",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, guard)

    def test_directory_creation_uses_security_descriptor_on_both_editions(self):
        guard = read(ROLE / "files/Assert-ProtectedDirectories.ps1")
        self.assertIn("System.IO.Directory]::CreateDirectory($Path, $security)", guard)
        self.assertIn("System.IO.FileSystemAclExtensions]::Create(", guard)
        self.assertIn("$PSVersionTable.PSEdition", guard)

    def test_post_generation_is_protected_before_copy_in_both_paths(self):
        tasks = read(ROLE / "tasks/main.yml")
        source = read(TEMPLATES / "source.windows.pkr.hcl")
        bootstrap = read(TEMPLATES / "azure-winrm-bootstrap.ps1")
        copier = read(ROLE / "files/Copy-ProtectedDirectoryContents.ps1")
        self.assertIn(r"'C:\post-generation'", tasks)
        self.assertIn(r'"C:\\post-generation"', source)
        self.assertLess(bootstrap.index("& ([ScriptBlock]::Create($guard))"), bootstrap.index("New-Item -Path WSMan:"))
        self.assertIn("Copy-ProtectedDirectoryContents.ps1", tasks)
        self.assertIn("Copy-ProtectedDirectoryContents.ps1", bootstrap)
        self.assertIn("[System.IO.File]::Copy($entry.Source, $entry.Target, $false)", copier)
        self.assertNotIn("Remove-Item", copier)
        for path in TEMPLATES.glob("build.windows-*.pkr.hcl"):
            with self.subTest(template=path.name):
                template = read(path)
                self.assertIn("Copy-ProtectedDirectoryContents.ps1", template)
                self.assertNotRegex(template, r"Move-Item .*post-gen")

    def test_azure_bootstrap_is_required_before_connection(self):
        source = read(TEMPLATES / "source.windows.pkr.hcl")
        bootstrap = read(TEMPLATES / "azure-winrm-bootstrap.ps1")
        self.assertRegex(source, r"winrm_insecure\s*=\s*false")
        self.assertRegex(source, r"winrm_use_ssl\s*=\s*true")
        self.assertRegex(source, r"skip_create_build_key_vault\s*=\s*true")
        self.assertIn("custom_script", source)
        self.assertIn("local.azure_winrm_preflight", source)
        self.assertLess(bootstrap.index("Assert-WinRMCertificate"), bootstrap.index("New-Item -Path WSMan:"))
        self.assertIn("$network.privateIpAddress", bootstrap)
        self.assertIn("$network.publicIpAddress", bootstrap)
        self.assertIn("GetRSAPrivateKey", bootstrap)
        self.assertNotIn("AllowUnencrypted -Value $true", bootstrap)

    def test_build_password_is_not_a_native_command_argument(self):
        for path in TEMPLATES.glob("build.windows-*.pkr.hcl"):
            with self.subTest(template=path.name):
                template = read(path)
                self.assertNotIn("net user ", template.lower())
                self.assertNotRegex(template, r"winrm set .*Basic")
                self.assertIn("Initialize-BuildUser.ps1", template)
                self.assertIn("remote_env_var_path", template)
        initialization = read(TEMPLATES / "Initialize-BuildUser.ps1")
        self.assertIn("ConvertTo-SecureString", initialization)
        self.assertIn("New-LocalUser", initialization)
        autologon = read(TEMPLATES / "Set-BuildUserAutologon.ps1")
        self.assertIn("LsaStorePrivateData", autologon)
        self.assertNotIn("DefaultPassword -Value", autologon)

    def test_preflight_and_password_are_passed_without_command_arguments(self):
        helper = read(ROOT / "helpers/GenerateResourcesAndImage.ps1")
        ci = read(ROOT / "images.CI/linux-and-win/build-image.ps1")
        variables = read(TEMPLATES / "variable.windows.pkr.hcl")
        preflight = read(TEMPLATES / "Invoke-AzureWinRMPreflight.ps1")
        self.assertIn("AzureWinRMPreflightFile", helper)
        self.assertIn("AZURE_WINRM_PREFLIGHT_FILE", helper)
        self.assertIn("azure_winrm_preflight_file", helper)
        self.assertIn("az keyvault certificate show", preflight)
        self.assertNotIn("az keyvault secret show", preflight)
        self.assertIn("PKR_VAR_install_password", ci)
        self.assertNotIn('-var "install_password=', ci)
        self.assertNotIn('-var "client_secret=', ci)
        self.assertIn("PKR_VAR_network_access", ci)
        self.assertIn("ConvertTo-AzurePackerNetworkAccess", ci)
        self.assertNotIn('-var "allowed_inbound_ip_addresses=', ci)
        self.assertNotIn('-var "virtual_network_name=', ci)
        self.assertIn("^[a-zA-Z0-9]{32,128}$", variables)
        for generator in (helper, ci):
            self.assertIn("NewGuid().ToString('N').ToUpperInvariant()", generator)
            self.assertIn("NewGuid().ToString('N').ToLowerInvariant()", generator)


@unittest.skipUnless(shutil.which("pwsh") and shutil.which("openssl"), "requires pwsh and openssl")
class CertificateSubjectAlternativeNameTests(unittest.TestCase):
    def test_ip_san_and_fingerprint_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            cert = Path(directory) / "certificate.der"
            key = Path(directory) / "key.pem"
            subprocess.run(
                [
                    "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key), "-out", str(cert), "-outform", "DER",
                    "-days", "1", "-subj", "/CN=winrm-test",
                    "-addext", "subjectAltName=IP:192.0.2.1,IP:192.0.2.2",
                    "-addext", "extendedKeyUsage=serverAuth",
                ],
                check=True, capture_output=True,
            )
            env = os.environ.copy()
            env.update(
                WINRM_HELPER=str(TEMPLATES / "azure-winrm-certificate.ps1"),
                WINRM_CERT=str(cert),
                WINRM_SHA256=hashlib.sha256(cert.read_bytes()).hexdigest(),
            )
            command = """
                $ErrorActionPreference = 'Stop'
                . $env:WINRM_HELPER
                $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new([IO.File]::ReadAllBytes($env:WINRM_CERT))
                $addresses = @(Get-WinRMCertificateIP $cert)
                if ($addresses -notcontains '192.0.2.1' -or $addresses -notcontains '192.0.2.2') { exit 1 }
                if ((Get-WinRMCertificateSha256 $cert) -ne $env:WINRM_SHA256) { exit 2 }
                try { Assert-WinRMCertificate $cert '192.0.2.3' $env:WINRM_SHA256; exit 3 } catch {}
                try { Assert-WinRMCertificate $cert '192.0.2.1' ('0' * 64); exit 4 } catch {}
                $cert.Dispose()
            """
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(shutil.which("pwsh"), "requires pwsh")
class ProtectedCopyTests(unittest.TestCase):
    def test_copy_preserves_existing_files_and_rejects_conflicts_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / "source", root / "destination"
            source.mkdir()
            destination.mkdir()
            (source / "nested").mkdir()
            (source / "nested" / "same.txt").write_text("same", encoding="utf-8")
            (destination / "unrelated.txt").write_text("keep", encoding="utf-8")
            script = ROLE / "files/Copy-ProtectedDirectoryContents.ps1"
            command = ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script),
                       "-Source", str(source), "-Destination", str(destination)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((destination / "nested" / "same.txt").read_text(encoding="utf-8"), "same")
            self.assertEqual((destination / "unrelated.txt").read_text(encoding="utf-8"), "keep")
            (source / "new.txt").write_text("new", encoding="utf-8")
            (source / "nested" / "same.txt").write_text("conflict", encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((destination / "new.txt").exists())
            self.assertEqual((destination / "nested" / "same.txt").read_text(encoding="utf-8"), "same")


@unittest.skipUnless(os.name == "nt", "requires Windows ACLs")
class WindowsDirectoryAclTests(unittest.TestCase):
    def check_shell(self, shell, edition):
        import ctypes

        if not ctypes.windll.shell32.IsUserAnAdmin():
            self.skipTest("requires an elevated Windows process")
        root = Path(os.environ["SystemDrive"] + os.sep) / ("runner-acl-test-" + uuid.uuid4().hex)
        self.assertFalse(root.exists())
        env = os.environ.copy()
        # Each PowerShell edition must initialize its own default module paths.
        for name in list(env):
            if name.casefold() == "psmodulepath":
                del env[name]
        env.update(
            ACL_GUARD=str(ROLE / "files/Assert-ProtectedDirectories.ps1"),
            ACL_TEST_ROOT=str(root),
            ACL_TEST_EDITION=edition,
        )
        command = """
            $ErrorActionPreference = 'Stop'
            if ($PSVersionTable.PSEdition -ne $env:ACL_TEST_EDITION) { throw 'Unexpected shell edition.' }
            & $env:ACL_GUARD -Paths @($env:ACL_TEST_ROOT)
            Write-Output 'CREATED_PROTECTED_ROOT'
            $acl = Get-Acl -LiteralPath $env:ACL_TEST_ROOT
            $sid = [System.Security.Principal.SecurityIdentifier]
            if (-not $acl.AreAccessRulesProtected -or $acl.GetOwner($sid).Value -ne 'S-1-5-32-544') {
                throw 'The directory was not created with its protected owner and DACL.'
            }
            foreach ($rule in $acl.GetAccessRules($true, $true, $sid)) {
                if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin @('S-1-5-18', 'S-1-5-32-544')) {
                    throw 'The directory grants access to an unexpected SID.'
                }
            }
            & $env:ACL_GUARD -Paths @($env:ACL_TEST_ROOT)
            $unsafe = Join-Path $env:ACL_TEST_ROOT 'unsafe'
            & $env:ACL_GUARD -Paths @($unsafe)
            $unsafeAcl = Get-Acl -LiteralPath $unsafe
            $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
                [System.Security.Principal.SecurityIdentifier]::new('S-1-1-0'),
                [System.Security.AccessControl.FileSystemRights]::Write,
                [System.Security.AccessControl.AccessControlType]::Allow)
            $unsafeAcl.AddAccessRule($rule)
            Set-Acl -LiteralPath $unsafe -AclObject $unsafeAcl
            $rejected = $false
            try { & $env:ACL_GUARD -Paths @($unsafe) } catch { $rejected = $true }
            if (-not $rejected) { throw 'An unsafe existing directory was accepted.' }
        """
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, capture_output=True, text=True)
        try:
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            if "CREATED_PROTECTED_ROOT" in result.stdout and root.exists():
                attributes = root.lstat().st_file_attributes
                if not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    shutil.rmtree(root)

    @unittest.skipUnless(shutil.which("powershell.exe"), "requires Windows PowerShell")
    def test_windows_powershell(self):
        self.check_shell(shutil.which("powershell.exe"), "Desktop")

    @unittest.skipUnless(shutil.which("pwsh.exe"), "requires PowerShell 7")
    def test_powershell_7(self):
        self.check_shell(shutil.which("pwsh.exe"), "Core")


if __name__ == "__main__":
    unittest.main()
