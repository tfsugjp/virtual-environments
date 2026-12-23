"""Regression checks for Windows Git host trust and IIS Express TLS bindings."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
GIT = ROOT / "images/windows/scripts/build/Install-Git.ps1"
IIS = ROOT / "images/windows/assets/post-gen/GenerateIISExpressCertificate.ps1"
SSL_BINDING = ROOT / "images/windows/assets/post-gen/IISExpressSslBinding.cs"
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")


class WindowsImageSecurityTests(unittest.TestCase):
    def test_git_does_not_grant_wildcard_trust_or_replace_known_hosts(self):
        script = GIT.read_text(encoding="utf-8-sig")
        self.assertNotRegex(script, r"(?im)git\s+config[^\n]*--add\s+safe\.directory")
        self.assertIn("--unset-all safe.directory '[*]'", script)
        self.assertIn("@('--system', '--global')", script)
        self.assertIn("--includes --get-all safe.directory", script)
        self.assertNotRegex(script, r"(?im)^\s*Set-Content[^\n]*known_hosts")
        self.assertIn("Test-TrustedSshHostKey", script)
        self.assertIn("ssh-keygen.exe", script)
        self.assertIn("Initialize-ProtectedKnownHosts -Path $knownHosts", script)
        self.assertIn("ReparsePoint", script)
        self.assertIn("SetAccessRuleProtection($true, $false)", script)
        self.assertIn("FileMode]::CreateNew", script)

    def test_iis_keeps_unrelated_bindings_and_uses_server_auth(self):
        script = IIS.read_text(encoding="utf-8-sig")
        self.assertIn("KeyLength = 3072", script)
        self.assertIn("KeyUsage = 'DigitalSignature', 'KeyEncipherment'", script)
        self.assertIn("1.3.6.1.5.5.7.3.1", script)
        self.assertNotIn("DataEncipherment", script)
        self.assertNotRegex(script, r"(?i)netsh[^\n]*delete\s+sslcert")
        self.assertIn("Get-IISExpressBindingAction", script)
        self.assertIn("Invoke-IISExpressSslUpdate", script)
        self.assertIn("restoration failed", script)
        self.assertNotIn("HttpDeleteServiceConfiguration", script)
        self.assertNotIn("HttpUpdateServiceConfiguration", script)
        native = SSL_BINDING.read_text(encoding="utf-8-sig")
        self.assertIn("HttpQueryServiceConfiguration", native)
        self.assertNotIn("HttpDeleteServiceConfiguration", native)
        self.assertNotIn("HttpUpdateServiceConfiguration", native)
        self.assertIn("ExParamTypeCertConfig", native)
        self.assertIn("foreach (int type in ExtendedPolicyTypes)", native)

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_git_wildcard_removal_preserves_named_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            config = str(Path(directory) / "gitconfig")
            command = ["git", "config", "--file", config]
            for value in ("*", "C:/tmp/*", r"C:\tmp\*", "C:/trusted/checkout"):
                subprocess.run(command + ["--add", "safe.directory", value], check=True)
            subprocess.run(command + ["--no-includes", "--unset-all", "safe.directory", "[*]"], check=True)
            result = subprocess.run(
                command + ["--get-all", "safe.directory"], text=True, capture_output=True, check=True,
            )
            self.assertEqual(result.stdout.splitlines(), ["C:/trusted/checkout"])

    @unittest.skipUnless(POWERSHELL, "PowerShell is unavailable")
    def test_powershell_parses_and_trust_decisions_are_repeatable(self):
        # Load only the named functions and constant assignments. Never execute
        # the installation, certificate store, network, or netsh operations.
        harness = r"""
$ErrorActionPreference = 'Stop'
trap {
    [Console]::Error.WriteLine(($_ | Out-String))
    [Console]::Error.WriteLine($_.ScriptStackTrace)
    exit 1
}
function Import-TestDefinitions($path, $functions, $variables) {
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw ($errors | Out-String) }
    foreach ($node in $ast.EndBlock.Statements) {
        if ($node -is [System.Management.Automation.Language.AssignmentStatementAst] -and
            $node.Left.Extent.Text -in $variables) {
            # Export the literal values into the caller's script scope.
            $name = $node.Left.Extent.Text.Substring(1)
            Set-Variable -Name $name -Value (Invoke-Expression $node.Right.Extent.Text) -Scope Script
        }
    }
    foreach ($node in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
        if ($node.Name -in $functions) {
            Set-Item -Path ("Function:script:" + $node.Name) -Value ($node.Body.GetScriptBlock())
        }
    }
}
Import-TestDefinitions $env:GIT_SCRIPT @('Test-TrustedSshHostKey', 'Test-ProtectedPathAcl') @('$trustedFingerprints', '$githubKeys', '$trustedPathOwners')
Import-TestDefinitions $env:IIS_SCRIPT @('Test-IISExpressCertificate', 'Get-IISExpressBindingAction',
    'Get-IISExpressPolicyArguments', 'Invoke-IISExpressSslUpdate') @('$friendlyName', '$appId')
if ($githubKeys.Count -ne 2) { throw 'Expected two pinned GitHub keys' }
foreach ($key in $githubKeys) {
    if (-not (Test-TrustedSshHostKey $key 'github.com')) { throw 'Rejected pinned GitHub key' }
    if (Test-TrustedSshHostKey $key 'ssh.dev.azure.com') { throw 'Accepted a key for the wrong host' }
    if (Test-TrustedSshHostKey ($key + '!') 'unknown.example') { throw 'Accepted an unknown host' }
}
if (Test-TrustedSshHostKey 'github.com ssh-ed25519 not-base64!' 'github.com') { throw 'Accepted invalid key' }
$old = '1111111111111111111111111111111111111111'
$new = '2222222222222222222222222222222222222222'
$other = '3333333333333333333333333333333333333333'
$cases = @(
    @('', 'Add'),
    @("$appId $new", 'Keep'),
    @("$appId $old", 'Update'),
    @("{00000000-0000-0000-0000-000000000000} $old", 'Preserve'),
    @("$appId $other", 'Preserve'),
    @("$appId $old $other", 'Preserve')
)
foreach ($case in $cases) {
    $actual = Get-IISExpressBindingAction -BindingText $case[0] -OwnedThumbprints @($old, $new) -ValidThumbprints @($new)
    if ($actual -ne $case[1]) { throw "Expected $($case[1]); got $actual" }
}
if (Test-IISExpressCertificate $null) { throw 'Accepted a missing certificate' }
if (Test-IISExpressCertificate ([pscustomobject]@{ FriendlyName = 'Unrelated' })) { throw 'Accepted an unrelated certificate' }
if ($env:OS -eq 'Windows_NT') {
    $admin = 'S-1-5-32-544'
    $user = 'S-1-5-32-545'
    $read = [pscustomobject]@{ AccessControlType = 'Allow'; PropagationFlags = 0
        IdentityReference = @{ Value = $user }; FileSystemRights = 1 }
    $write = [pscustomobject]@{ AccessControlType = 'Allow'; PropagationFlags = 0
        IdentityReference = @{ Value = $user }; FileSystemRights = 2 }
    $delete = [pscustomobject]@{ AccessControlType = 'Allow'; PropagationFlags = 0
        IdentityReference = @{ Value = $user }; FileSystemRights = 64 }
    if (-not (Test-ProtectedPathAcl $admin @($read) $true $true)) { throw 'Rejected read-only ACL' }
    if (Test-ProtectedPathAcl $user @($read) $true $true) { throw 'Accepted untrusted owner' }
    if (Test-ProtectedPathAcl $admin @($write) $true $true) { throw 'Accepted writable target directory' }
    if (Test-ProtectedPathAcl $admin @($write) $false $true) { throw 'Accepted writable file' }
    if (Test-ProtectedPathAcl $admin @($delete) $true $false) { throw 'Accepted deletable ancestor' }
    if (-not (Test-ProtectedPathAcl $admin @($write) $true $false)) { throw 'Rejected ordinary directory creation rights on ancestor' }
}
Add-Type -Path $env:SSL_BINDING -ErrorAction Stop
$types = [IISExpressSslBinding].GetField('ExtendedPolicyTypes', [Reflection.BindingFlags]'NonPublic,Static').GetValue($null)
if (($types -join ',') -ne '0,1,2,3,4,5,6') { throw 'Missing HTTP.sys extended policy type, including CertConfig' }
function New-TestSnapshot($hash, $flags, $owner) {
    $snapshot = New-Object 'IISExpressSslBinding+Snapshot'
    $snapshot.Hash = $hash
    $snapshot.Flags = $flags
    $snapshot.AppId = [Guid]$owner
    $snapshot.Store = 'MY'
    return $snapshot
}
$owner = '{214124cd-d05b-4309-9af9-9caa44b2b74a}'
$base = New-TestSnapshot ('1' * 40) 0 $owner
$changed = New-TestSnapshot ('2' * 40) 16 $owner
$other = New-TestSnapshot ('2' * 40) 0 '{00000000-0000-0000-0000-000000000000}'
$arguments = @(Get-IISExpressPolicyArguments $changed)
if ('disablehttp2=enable' -notin $arguments -or 'disablelegacytls=disable' -notin $arguments) {
    throw 'SSL policy was not mapped to netsh'
}
foreach ($invalid in @(
    (New-TestSnapshot ('1' * 40) 4 $owner),
    (New-TestSnapshot ('1' * 40) 8192 $owner)
)) {
    try { Get-IISExpressPolicyArguments $invalid | Out-Null; throw 'Accepted unsupported flags' }
    catch { if ($_.Exception.Message -notlike '*Cannot represent*') { throw } }
}
$extended = New-TestSnapshot ('1' * 40) 0 $owner
$extended.HasExtended = $true
try { Get-IISExpressPolicyArguments $extended | Out-Null; throw 'Accepted extended policy' }
catch { if ($_.Exception.Message -notlike '*Cannot preserve*') { throw } }

# Replace all external operations with in-memory fakes.
function script:Get-IISExpressSslSnapshot {
    if (-not $script:reads.Count) { throw 'Unexpected snapshot read' }
    return $script:reads.Dequeue()
}
function script:Assert-IISExpressNetshArguments { }
function script:netsh.exe {
    $script:commands++
    $global:LASTEXITCODE = if ($script:commands -eq $script:failOnCommand) { 1 } else { 0 }
}
if ((Get-Command netsh.exe).CommandType -ne 'Function') { throw 'netsh mock was not installed' }
function Set-TestReads($items) {
    $script:reads = [Collections.Generic.Queue[object]]::new()
    foreach ($item in $items) { $script:reads.Enqueue($item) }
    $script:commands = 0
    $script:failOnCommand = 0
}
Set-TestReads @($base, $changed, $changed, $changed, $base)
try { Invoke-IISExpressSslUpdate 44300 $base ('2' * 40); throw 'Expected restoration' }
catch { if ($_.Exception.Message -notlike '*original binding restored*') { throw } }
if ($script:commands -ne 2) { throw 'Expected update and restoration' }
Set-TestReads @($base, $other, $other)
try { Invoke-IISExpressSslUpdate 44300 $base ('2' * 40); throw 'Expected concurrent change refusal' }
catch { if ($_.Exception.Message -notlike '*refusing restoration*') { throw } }
if ($script:commands -ne 1) { throw 'Overwrote a concurrent binding' }
Set-TestReads @($base, $base)
$script:failOnCommand = 1
try { Invoke-IISExpressSslUpdate 44300 $base ('2' * 40); throw 'Expected netsh failure' }
catch { if ($_.Exception.Message -notlike '*original binding is unchanged*') { throw } }
if ($script:commands -ne 1) { throw 'Unexpected restoration after unchanged binding' }
Set-TestReads @($base, $changed, $changed, $changed)
$script:failOnCommand = 2
try { Invoke-IISExpressSslUpdate 44300 $base ('2' * 40); throw 'Expected restoration failure' }
catch { if ($_.Exception.Message -notlike '*restoration failed*') { throw } }
if ($script:commands -ne 2) { throw 'Restoration was not attempted' }
Set-TestReads @($other)
try { Invoke-IISExpressSslUpdate 44300 $base ('2' * 40); throw 'Expected pre-update refusal' }
catch { if ($_.Exception.Message -notlike '*changed before update*') { throw } }
if ($script:commands -ne 0) { throw 'Updated a changed binding' }
# The netsh fake deliberately leaves LASTEXITCODE nonzero in failure cases.
# Explicitly report success only after every assertion has passed.
exit 0
"""
        env = dict(os.environ, GIT_SCRIPT=str(GIT), IIS_SCRIPT=str(IIS), SSL_BINDING=str(SSL_BINDING))
        result = subprocess.run(
            [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", harness],
            env=env, text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
