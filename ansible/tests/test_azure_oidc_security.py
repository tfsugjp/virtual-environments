"""Checks the GitHub Actions assertion boundary used by Packer."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "helpers/GenerateResourcesAndImage.ps1"
CI = ROOT / "images.CI/linux-and-win/build-image.ps1"
PREREQUISITES = ROOT / "helpers/PackerPrerequisites.ps1"
SHELL = shutil.which("pwsh") or shutil.which("powershell")


class OidcPolicyTests(unittest.TestCase):
    def test_packer_receives_only_the_id_token(self):
        helper = HELPER.read_text(encoding="utf-8")
        ci = CI.read_text(encoding="utf-8")
        self.assertNotIn("oidc_request_token", helper)
        self.assertNotIn("oidc_request_url", helper)
        self.assertIn("$protectedVariables.client_jwt = Get-GitHubActionsOidcIdToken", helper)
        self.assertIn("$protectedVariables.client_jwt = ''", helper)
        self.assertIn("'ARM_CLIENT_JWT'", helper)
        self.assertIn("'PKR_VAR_client_jwt'", ci)
        self.assertNotIn("oidc_request_token", ci)
        self.assertNotIn("oidc_request_url", ci)
        self.assertIn('$PluginVersion = "2.6.5"', helper)
        self.assertIn('$PluginVersion = "2.6.5"', ci)
        self.assertIn("Initialize-PackerTemplate", helper)
        self.assertIn("Initialize-PackerTemplate", ci)
        self.assertNotIn("plugins install", helper)
        self.assertNotIn("plugins install", ci)

    @unittest.skipUnless(SHELL, "requires PowerShell")
    def test_packer_version_is_checked_before_init(self):
        command = r"""
            $ErrorActionPreference = 'Stop'
            . $env:PACKER_PREREQUISITES
            $script:version = '1.13.9'
            $script:initialized = $false
            function Invoke-FakePacker {
                param($operation, $path)
                $global:LASTEXITCODE = 0
                if ($operation -eq 'version') { "Packer v$script:version" }
                elseif ($operation -eq 'init') { $script:initialized = $true }
                else { throw 'Unexpected Packer command.' }
            }
            $env:PACKER_LOG = 'previous'
            $rejected = $false
            try { Initialize-PackerTemplate -PackerPath Invoke-FakePacker -TemplatePath template }
            catch { $rejected = $true }
            if (-not $rejected -or $script:initialized -or $env:PACKER_LOG -ne 'previous') {
                throw 'An unsupported Packer version was not rejected safely.'
            }
            $script:version = '1.14.0'
            Initialize-PackerTemplate -PackerPath Invoke-FakePacker -TemplatePath template
            if (-not $script:initialized -or $env:PACKER_LOG -ne 'previous') {
                throw 'The supported version did not initialize or restore logging.'
            }
            $script:initialized = $false
            $rejected = $false
            try { Initialize-PackerTemplate -PackerPath Invoke-FakePacker -TemplatePath template -AzurePluginVersion '2.3.3' }
            catch { $rejected = $true }
            if (-not $rejected -or $script:initialized) { throw 'An unpinned plugin was accepted.' }
        """
        env = os.environ.copy()
        env["PACKER_PREREQUISITES"] = str(PREREQUISITES)
        result = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(SHELL, "requires PowerShell")
    def test_endpoint_validation_and_redirect_protection(self):
        command = r"""
            $ErrorActionPreference = 'Stop'
            $tokens = $null
            $errors = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile(
                $env:OIDC_HELPER, [ref]$tokens, [ref]$errors)
            if ($errors.Count) { throw 'The helper did not parse.' }
            $function = $ast.Find({
                param($node)
                $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                    $node.Name -eq 'Get-GitHubActionsOidcIdToken'
            }, $true)
            if (-not $function) { throw 'Missing OIDC helper.' }
            . ([ScriptBlock]::Create($function.Extent.Text))
            function Invoke-RestMethod {
                [CmdletBinding()]
                param($Method, $Uri, $Headers, $MaximumRedirection)
                if ($MaximumRedirection -ne 0 -or $Headers.Authorization -ne 'Bearer request-token') {
                    throw 'Unsafe request.'
                }
                if ($Uri -notmatch 'audience=api%3A%2F%2FAzureADTokenExchange') { throw 'Wrong audience.' }
                [pscustomobject]@{ value = 'header.payload.signature' }
            }
            $token = Get-GitHubActionsOidcIdToken -RequestUrl 'https://pipelines.actions.githubusercontent.com/path?api-version=2.0' -RequestToken 'request-token'
            if ($token -ne 'header.payload.signature') { throw 'Missing token.' }
            foreach ($url in @(
                'http://pipelines.actions.githubusercontent.com/path',
                'https://actions.githubusercontent.com.evil.example/path',
                'https://actions.githubusercontent.com@evil.example/path',
                'https://pipelines.actions.githubusercontent.com/path?audience=other'
            )) {
                $rejected = $false
                try { $null = Get-GitHubActionsOidcIdToken -RequestUrl $url -RequestToken 'request-token' }
                catch { $rejected = $true }
                if (-not $rejected) { throw 'An unsafe endpoint was accepted.' }
            }
        """
        env = os.environ.copy()
        env["OIDC_HELPER"] = str(HELPER)
        result = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
