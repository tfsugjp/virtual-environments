# ADR 0001: Protect provisioning paths on Ubuntu runners

## Record Metadata

- Status: accepted
- Owner: unknown
- Created: 2026-12-21
- Last updated: 2026-12-21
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

Restore unsafe existing paths only from a verified baseline, using a scoped maintenance procedure. Stop if the baseline or recovery cannot be established. For live hosts, preserve unrelated logs and temporary files, and reboot only when a documented requirement exists. Run hosts sequentially after their jobs finish and restore their previous service states.

## Consequences and Review Triggers

The checks fail closed on unexpected ownership, links or permissions. Existing hosts may need repair before provisioning can proceed. Root-equivalent access such as Docker socket access remains a separate host security concern. Review this decision if runners execute untrusted workloads or the cache layout changes.

## Sources

| ID | Title | Exact URL | Checked on | Relevant claim / section | Relevance |
| ---- | ------- | ----------- | ------------ | -------------------------- | ----------- |
| S1 | Understanding privilege escalation: become | <https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_privilege_escalation.html> | 2026-12-21 | Privilege escalation and temporary module files | Supports restricting privileged execution paths |
| S2 | ansible.builtin.reboot module | <https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/reboot_module.html> | 2026-12-21 | Reboot and connection verification | Supports waiting for a host after a required reboot |

## Change History

| Date | Previous decision summary | New decision summary | Reason | Source IDs | Approval reference |
| ------ | --------------------------- | ---------------------- | -------- | ------------ | -------------------- |
| 2026-12-21 | Initial decision | Protected staging and live-host provisioning | Repeatable deployment on existing hosts | S1, S2 | Approved Issue #22 plan in Codex conversation |
