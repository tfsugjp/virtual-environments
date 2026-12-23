# ADR 0002: Establish cross-platform provisioning trust boundaries

## Record Metadata

- Status: accepted
- Owner: unknown
- Created: 2026-12-23
- Last updated: 2026-12-23
- Documentation approval: Code Scanning design approved in the Codex conversation, 2026-12-23
- Related records: `docs/adr/0001-protected-provisioning.md`, Issue #43

## Context and Requirements

Image builds and provisioning share privileged installation paths across Linux, macOS and Windows.
Code Scanning identified broad trust settings, unverified downloads and host keys, credential exposure,
writable privileged paths and permissive network or certificate settings.
The controls must support repeatable provisioning and preserve unrelated configuration.

## Alternatives

| Option | Requirement fit | Benefits | Costs and risks |
| --- | --- | --- | --- |
| Trust all discovered paths and keys | Poor | Minimal setup | A writable path or intercepted key can cross a trust boundary |
| Disable affected workflows | Poor | Removes some exposure | Prevents supported builds and deployments |
| Verify explicit inputs and fail closed | Good | Retains supported workflows with bounded trust | Requires maintained trust anchors and regression checks |

## Current Decision

### Git, SSH and package sources

Trust only explicitly identified Git directories whose ownership and purpose are verified.
Install SSH host keys only after verification against trusted fingerprints or approved key material.
Reject missing or mismatched trust anchors and support deliberate key rotation.
Limit package signing keys to their intended repository and verify the approved key identity.

### Linux Azure agents

Download agent archives into protected staging and verify the configured SHA-256 before extraction.
Extract as the service user without granting the archive privileged execution.
Manage the service through a root-owned systemd unit that runs the agent as its service user.
Keep secrets out of command arguments and logs, including during registration.
Reject unsafe paths, links and unexpected ownership before privileged operations.

### Windows and Azure

Verify ownership, access control and reparse-point boundaries for managed Windows directories.
Require WinRM certificate validation against a trusted certificate and matching host identity.
Azure image builds may start only when a trusted certificate can be configured before the
communicator connects. Stop when the required configuration is absent or invalid.
Keep certificate private material and other secrets out of command arguments and logs.

Create an Azure virtual machine without a public IP by default.
When public access is explicitly requested, configure the network security rules first.
Require explicit source ranges and allowed ports before associating a public address.

### IIS Express

Validate the certificate's key strength, intended usage and compatibility with the local binding.
Use the stronger supported key settings and the usages needed for TLS.
Reject invalid certificates and preserve unrelated bindings.

## Consequences and Review Triggers

Operators must supply and maintain trusted inputs for external services.
Provisioning stops when a required trust anchor, certificate or network restriction is missing.
Review the decision when upstream signing keys, service protocols or platform requirements change.
Automated tests must cover rejection paths and repeatable secure configurations.
Record platform and cloud validation limits when the required environments are unavailable.

## Sources

| ID | Title | Exact URL | Checked on | Relevant claim or section |
| --- | --- | --- | --- | --- |
| S1 | Git configuration | <https://git-scm.com/docs/git-config> | 2026-12-23 | `safe.directory` |
| S2 | GitHub SSH key fingerprints | <https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints> | 2026-12-23 | Published host keys |
| S3 | Ansible unarchive | <https://docs.ansible.com/ansible/latest/collections/ansible/builtin/unarchive_module.html> | 2026-12-23 | Archive extraction |
| S4 | Packer Azure builder | <https://developer.hashicorp.com/packer/integrations/hashicorp/azure/latest/components/builder/arm> | 2026-12-23 | Pre-connection configuration |
| S5 | WinRM configuration | <https://learn.microsoft.com/en-us/windows/win32/winrm/installation-and-configuration-for-windows-remote-management> | 2026-12-23 | Remote management setup |
| S6 | Azure network security groups | <https://learn.microsoft.com/en-us/azure/virtual-network/network-security-groups-overview> | 2026-12-23 | Network rules |

## Change History

| Date | Previous decision | New decision | Reason | Sources | Approval |
| --- | --- | --- | --- | --- | --- |
| 2026-12-23 | Initial | Explicit cross-platform trust boundaries | Code Scanning findings in #43 | S1–S6 | Approved in Codex conversation |
