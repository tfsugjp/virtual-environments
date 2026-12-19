# Ansible runner-image builds

Run playbooks from their own directories so Ansible loads the matching inventory
and role path. Use disposable x64 VMs: these playbooks install packages, change
system settings, clean files, and reboot the target.

| Target | Playbook | Runner-images toolset |
| --- | --- | --- |
| [Windows Server 2025](windows2025/) | `playbooks/windows2025.yml` | [Windows 2025 x64](../images/windows/toolsets/toolset-2025.json) |
| [Ubuntu 24.04](ubuntu2404/) | `playbooks/ubuntu2404.yml` | [Ubuntu 24.04 x64](../images/ubuntu/toolsets/toolset-2404.json) |
| [Ubuntu 26.04](ubuntu2604/) | `playbooks/ubuntu2604.yml` | [Ubuntu 26.04 x64](../images/ubuntu/toolsets/toolset-2604.json) |

The controller reads and copies the toolset from the same checkout as the
build scripts. Ubuntu 26.04 shares the 24.04 roles, but like its own Packer
template does not install Julia, Miniconda, or Pulumi. On either Ubuntu build,
set `apt_snapshot_timestamp` to opt in to the upstream APT snapshot behavior
(for example `-e apt_snapshot_timestamp=20261201T000000Z`); it is off by default.

## Offline checks

From the repository root, with Ansible and the targets' required collections
installed on a Linux controller:

```bash
python -m unittest discover -s ansible/tests
for target in windows2025 ubuntu2404 ubuntu2604; do
  (cd "ansible/$target" && ansible-playbook --syntax-check "playbooks/$target.yml") || exit 1
done
```

These checks do not connect to target hosts or build images.
