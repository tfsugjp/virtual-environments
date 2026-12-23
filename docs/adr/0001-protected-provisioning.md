# ADR 0001: Protect provisioning paths on Ubuntu runners

## Record Metadata

- Status: accepted
- Owner: unknown
- Created: 2026-12-21
- Last updated: 2026-12-22
- Documentation approval: Approved plan for Issue #22 in the Codex conversation, 2026-12-21
- Related records: `docs/ansible-migration.md`

## Context and Requirements

Ubuntu 24.04 and 26.04 share provisioning roles. The existing scripts separate build caches from runner caches, but some privileged operations read scripts or stage files before checking their ancestors. Existing hosts can also contain world-writable system directories. The guarded playbooks must reject such paths until they have been restored from a trusted baseline.

An operating runner host can contain unrelated services, logs and temporary files. The image-building cleanup clears system logs and temporary files and reboots unconditionally. Live provisioning must preserve unrelated data and reboot only when required.

## Alternatives

| Option | Requirement fit | Benefits | Costs / risks | Evidence |
| -------- | ----------------- | ---------- | --------------- | ---------- |
| Recursively change permissions | Poor | Simple to apply | Can promote untrusted content and damage system permissions | Project inspection |
| Keep image-only provisioning | Partial | Retains image behavior | Unsafe cleanup and unconditional reboot on live hosts | Project inspection |
| Protected staging and a live-host mode | Good | Preserves image behavior and limits live-host impact | Requires explicit preflight, recovery and tests | Project inspection, S1, S2 |

## Current Decision

Keep privileged build scripts and caches in root-owned, non-writable directories. Check every path component before using it, reject links or unsafe permissions where they could redirect privileged writes, and stage updates privately with recovery on failure. Runner-writable caches remain separate and are updated without executing their contents as root.

Use `/opt/runner-provisioning` for privileged tool commands. Exclude `/usr/local/bin` and `/usr/local/sbin` from privileged search paths and preserve unrelated entries in those directories.

For Miniconda bootstraps, preserve the installer package cache in a root-only quarantine on the same filesystem.
Some package links resolve only after dependencies are installed into the active prefix.
Record and verify the cache identity before moving it, then validate the active prefix with the protected-tree checker.
If validation fails, restore the cache when its recorded identity still matches and retain the transaction record.
Keep quarantined contents for recovery without executing or deleting them.
Adopt an existing cache only after explicit approval of its recorded identity.

For explicitly authorized live rebuilds, remove and recreate only the managed trees `/opt/hostedtoolcache`, `/opt/actionarchivecache`, `/imagegeneration`, `/usr/local/.ghcup`, `/usr/local/share/vcpkg`, and `/usr/local/lib/android` from trusted sources.
Existing tool contents are not backed up.
If rebuilding fails, keep affected runners stopped and retain the maintenance record and logs for a resumed rebuild.
On Ubuntu 24.04, permit the approved PowerShell 7.7 to 7.6 downgrade only after APT simulation confirms that no other packages change or are removed.
For live hosts, preserve unrelated logs and temporary files, and reboot only when required.
Run hosts sequentially after their jobs finish and restore their previous service states after successful validation.

## Consequences and Review Triggers

The checks fail closed on unexpected ownership, links or permissions. Existing hosts may need repair before provisioning can proceed. Root-equivalent access such as Docker socket access remains a separate host security concern. Review this decision if runners execute untrusted workloads or the cache layout changes.

## Sources

| ID | Title | Exact URL | Checked on | Relevant claim / section | Relevance |
| ---- | ------- | ----------- | ------------ | -------------------------- | ----------- |
| S1 | Understanding privilege escalation: become | <https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_privilege_escalation.html> | 2026-12-21 | Privilege escalation and temporary module files | Supports restricting privileged execution paths |
| S2 | ansible.builtin.reboot module | <https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/reboot_module.html> | 2026-12-21 | Reboot and connection verification | Supports waiting for a host after a required reboot |
| S3 | CLI options for constructor-generated installers | <https://conda.github.io/constructor/cli-options/> | 2026-12-22 | Package cache retention option | Documents installer cache retention |

## Change History

| Date | Previous decision summary | New decision summary | Reason | Source IDs | Approval reference |
| ------ | --------------------------- | ---------------------- | -------- | ------------ | -------------------- |
| 2026-12-21 | Initial decision | Protected staging and live-host provisioning | Repeatable deployment on existing hosts | S1, S2 | Approved Issue #22 plan in Codex conversation |
| 2026-12-21 | Protected staging and live-host provisioning | Managed tree rebuilds and isolated privileged search paths | Repair existing tool permission inconsistencies | Issue #22 | Approved in Codex conversation |
| 2026-12-22 | Unchanged | Unchanged | Split long lines to satisfy Markdown lint | None | Approved in Codex conversation |
| 2026-12-22 | Protected prefix validation | Retain Miniconda bootstrap caches in root-only quarantine | Split-package links can be unresolved in the cache | S3, Issue #22 | Approved in Codex conversation |
