# Live Ubuntu Provisioning Runbook

## Record Metadata

- Owner: unknown
- Last updated: 2026-12-22
- Status: accepted
- Documentation approval: Approved Issue #22 plan in the Codex conversation, 2026-12-21
- Related ADR: [Protected provisioning](../adr/0001-protected-provisioning.md)

## Scope and Inventory

Use this procedure for existing Ubuntu 24.04 or 26.04 x86-64 runner hosts. Each playbook targets its matching builder group, `ubuntu2404_builders` or `ubuntu2604_builders`. Both use the shared Ubuntu roles. Keep a private inventory on the controller and identify one host alias for each release.

The `live_host_provisioning=true` option preserves unrelated logs and temporary files by skipping image cleanup. It reboots only when the reboot-required marker is present. Image builds retain their default cleanup and reboot behavior when the option is omitted.

## Prerequisites and Permissions

Use an Ansible controller with the repository, the required collections, SSH access to the selected host and working sudo escalation. Set `INVENTORY` to the absolute path of the approved inventory and `HOST_2404` and `HOST_2604` to single inventory aliases. Keep credentials and host addresses in the private inventory or secret store.

Before each host, confirm its release, free space, current service states and the absence of active runner jobs.
Follow the site's recovery procedure for host configuration and unrelated data.
Record the active and enablement states of affected runners.
Disable their units across any reboot, verify `KillMode=process`, and stop them after jobs finish.
Check again for workers after stopping the listeners and wait for any remaining jobs before removing files.

The protection checks reject unsafe paths. Restore affected paths from a verified baseline using scoped maintenance. Stop if the baseline or recovery method cannot be verified.

For verified root-owned Ubuntu directories with mode 0775 or 0777, set `repair_protected_directory_modes=true` alongside live mode. This restores only `/opt`, `/usr/share` and `/usr/local/bin` to 0755, records original modes under `/var/lib/protected-directory-repair`, and leaves their contents unchanged. Existing tree checks still apply.

For Miniconda bootstrap recovery, keep the package cache in the root-only quarantine recorded under
`/opt/runner-provisioning/.miniconda-state`. The active prefix must pass the protected-tree checks.
Adopt an existing cache only after explicit approval of its recorded identity.
If validation fails, restore the cache when its identity still matches and retain the transaction record.
Do not execute or delete quarantined contents.

For an explicitly approved full rebuild, inspect all six managed trees with `images/ubuntu/scripts/helpers/reset-managed-provisioning.py` using `--path` before removing any.
After approval to reset, remove each exact path with `--remove --path PATH --confirm RESET-MANAGED-PROVISIONING`, then rebuild from trusted sources.
The paths are `/opt/hostedtoolcache`, `/opt/actionarchivecache`, `/imagegeneration`, `/usr/local/.ghcup`, `/usr/local/share/vcpkg` and `/usr/local/lib/android`.
Existing tool contents are not backed up.
Preserve unrelated entries in `/usr/local/bin`.

## Preview and Deployment Procedure

Run the examples from the repository root on the controller. The PowerShell examples require PowerShell 7 and Ansible on the controller. The preview checks syntax and lists the selected hosts. Confirm each list contains exactly the intended host before applying.

Preview both playbooks.

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2404" ] || [ -z "$HOST_2604" ]; then
    echo "Set INVENTORY, HOST_2404 and HOST_2604 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2404
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
  cd ../ubuntu2604
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2404 -or -not $env:HOST_2604) {
    throw 'Set INVENTORY, HOST_2404 and HOST_2604 first.'
}
$targets = @(
    @{ Directory = 'ansible/ubuntu2404'; Playbook = 'playbooks/ubuntu2404.yml'; HostAlias = $env:HOST_2404 }
    @{ Directory = 'ansible/ubuntu2604'; Playbook = 'playbooks/ubuntu2604.yml'; HostAlias = $env:HOST_2604 }
)
foreach ($target in $targets) {
    Push-Location $target.Directory
    try {
        ansible-playbook -i $env:INVENTORY $target.Playbook --limit $target.HostAlias -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
        if ($LASTEXITCODE -ne 0) { throw 'Syntax check failed.' }
        ansible-playbook -i $env:INVENTORY $target.Playbook --limit $target.HostAlias -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
        if ($LASTEXITCODE -ne 0) { throw 'Host listing failed.' }
    } finally {
        Pop-Location
    }
}
```

After the maintenance checks, deploy to the 24.04 host only.

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2404" ]; then
    echo "Set INVENTORY and HOST_2404 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2404
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true'
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2404) {
    throw 'Set INVENTORY and HOST_2404 first.'
}
Push-Location ansible/ubuntu2404
try {
    ansible-playbook -i $env:INVENTORY playbooks/ubuntu2404.yml --limit $env:HOST_2404 -e 'live_host_provisioning=true repair_protected_directory_modes=true'
    if ($LASTEXITCODE -ne 0) { throw 'Provisioning failed. Review the host before proceeding.' }
} finally {
    Pop-Location
}
```

Review the first deployment and repeat it on the same host to verify the result. Restore its recorded service states after successful validation, then proceed to the 26.04 host.

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2604" ]; then
    echo "Set INVENTORY and HOST_2604 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2604
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true'
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2604) {
    throw 'Set INVENTORY and HOST_2604 first.'
}
Push-Location ansible/ubuntu2604
try {
    ansible-playbook -i $env:INVENTORY playbooks/ubuntu2604.yml --limit $env:HOST_2604 -e 'live_host_provisioning=true repair_protected_directory_modes=true'
    if ($LASTEXITCODE -ne 0) { throw 'Provisioning failed. Review the host before proceeding.' }
} finally {
    Pop-Location
}
```

The playbook does not drain runners or back up tool contents.
Run one host at a time.
Live mode reboots only when `/run/reboot-required` exists.
If `live_host_defer_reboot=true` is also set, the maintenance controller must perform the required reboot and verify reconnection.
A reboot can interrupt Docker, PHP and other services.
Live mode sets `NEEDRESTART_MODE=l` to list services requiring restart, but package maintainer scripts may still restart services.
On 24.04, the PowerShell 7.7 to 7.6 downgrade is allowed only after APT simulation confirms no other package changes or removals.
Schedule an appropriate maintenance window.

## Operations and Verification

Review the Ansible result, PowerShell version, software reports and validation results. Confirm the host is reachable after any reboot and that services return to their recorded states. Check application health and runner connectivity. Repeat the same host's deployment only after reviewing the first result, then verify the reports and service states again.

Record the deployed commit and the results for each host. These examples describe the procedure and have not been verified by a run in this document.

## Rollback and Cleanup

If a rebuild fails, stop before proceeding to the next host.
Keep affected runners stopped and disabled, and retain the private maintenance journal and logs.
Correct the cause and resume the rebuild.
Repeating a destructive reset requires explicit approval.
Restore the recorded runner states only after successful repeat validation.
Package changes may require a host-level restore using the site's recovery procedure.
Remove only temporary inventory or artifacts created for this run, following the site's retention rules.

## Sources and Selection Evidence

| ID | Title | Exact URL | Checked on | Relevant claim | Relevance |
| ---- | ------- | ----------- | ------------ | ---------------- | ----------- |
| S1 | ansible-playbook | <https://docs.ansible.com/projects/ansible/latest/cli/ansible-playbook.html> | 2026-12-21 | Syntax checks and host listing | Preview target selection |
| S2 | ansible.builtin.reboot | <https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/reboot_module.html> | 2026-12-21 | Reboot and reconnection checks | Verify host recovery |
| S3 | needrestart changes in Ubuntu 24.04 | <https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671> | 2026-12-21 | Package scripts can restart services independently | Plan for service interruption |

## Change History

| Date | Previous summary | New summary | Reason | Sources | Approval |
| ------ | ------------------ | ------------- | -------- | --------- | ---------- |
| 2026-12-21 | Initial record | Live host provisioning runbook | Protect existing services and data during deployment | S1, S2, S3 | Approved Issue #22 plan |
| 2026-12-21 | Manual restoration only | Scoped directory mode repair | Handle existing hosts with mode 0777 | Issue #22 | Approved in Codex conversation |
| 2026-12-21 | Scoped directory mode repair | Authorized managed tree rebuilds | Recreate unsafe tool trees without backups and preserve unrelated entries | Issue #22 | Codex conversation |
| 2026-12-22 | Protected tree recovery | Miniconda cache quarantine | Preserve split-package cache data during validation | ADR 0001 | Approved in Codex conversation |
