"""Regression tests for Azure Pipelines agent trust boundaries."""

import hashlib
import importlib.util
import io
import os
from pathlib import Path
import stat
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "ansible/ubuntu2404/roles/azure_pipelines_agent"


def load_helper(name):
    path = ROLE / "files" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extract = load_helper("extract_verified_archive")
protected = load_helper("check_protected_path")


def read_tasks(name):
    return yaml.safe_load((ROLE / "tasks" / name).read_text(encoding="utf-8"))


def all_tasks(tasks):
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from all_tasks(task.get(section, []))


def member(name, kind=tarfile.REGTYPE, link=""):
    item = tarfile.TarInfo(name)
    item.type = kind
    item.linkname = link
    return item


class AzureAgentArchiveTests(unittest.TestCase):
    def test_safe_paths_and_internal_links(self):
        extract.validate_members([
            member("./bin", tarfile.DIRTYPE),
            member("./bin/agent"),
            member("./bin/link", tarfile.SYMTYPE, "agent"),
            member("bin/hard", tarfile.LNKTYPE, "bin/agent"),
        ])

    def test_rejects_traversal_links_duplicates_and_special_files(self):
        cases = [
            [member("../escape")],
            [member("/absolute")],
            [member("bin/../../escape")],
            [member("bin/link", tarfile.SYMTYPE, "../../escape")],
            [member("bin/link", tarfile.SYMTYPE, "/etc/passwd")],
            [member("link", tarfile.LNKTYPE, "../escape")],
            [member("a"), member("./a")],
            [member("device", tarfile.CHRTYPE)],
        ]
        for entries in cases:
            with self.subTest(entries=[entry.name for entry in entries]):
                with self.assertRaises(ValueError):
                    extract.validate_members(entries)

    def test_rejects_root_extraction_and_installation(self):
        with patch.object(extract.os, "geteuid", return_value=0, create=True):
            with self.assertRaisesRegex(ValueError, "non-root"):
                extract.extract_verified("unused", "unused", "a" * 64)
            with self.assertRaisesRegex(ValueError, "service user"):
                extract.install_payload("unused", "unused")

    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "Python tar data filter required")
    def test_checks_digest_before_extracting(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "agent.tar.gz"
            dest = Path(tmp) / "payload"
            dest.mkdir()
            with tarfile.open(source, "w:gz") as archive:
                entry = member("bin/agent")
                entry.size = 4
                archive.addfile(entry, io.BytesIO(b"test"))
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            with patch.object(extract.os, "geteuid", return_value=1001, create=True), \
                 patch.object(extract, "owned_directory"):
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    extract.extract_verified(str(source), str(dest), "0" * 64)
                self.assertEqual(list(dest.iterdir()), [])
                extract.extract_verified(str(source), str(dest), digest)
            self.assertEqual((dest / "bin/agent").read_bytes(), b"test")

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX required")
    def test_copy_preserves_files_and_refuses_destination_directory_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            dest = root / "dest"
            outside = root / "outside"
            (source / "bin").mkdir(parents=True)
            dest.mkdir()
            outside.mkdir()
            (source / "bin/agent").write_text("agent", encoding="utf-8")
            (dest / "bin").symlink_to(outside, target_is_directory=True)
            fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                with self.assertRaisesRegex(ValueError, "directory"):
                    extract.copy_directory(fd, str(dest))
                self.assertFalse((outside / "agent").exists())
                (dest / "bin").unlink()
                extract.copy_directory(fd, str(dest))
                self.assertEqual((dest / "bin/agent").read_text(encoding="utf-8"), "agent")
            finally:
                os.close(fd)



    @unittest.skipUnless(os.name == "posix", "POSIX links required")
    def test_rejects_link_chains_that_resolve_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "agent"
            (root / "d").mkdir(parents=True)
            (parent / "outside").write_text("outside", encoding="utf-8")
            (root / "d/link").symlink_to("..", target_is_directory=True)
            (root / "x").symlink_to("d/link/../outside")
            extract.check_link("x", "d/link/../outside", True)
            with self.assertRaisesRegex(ValueError, "resolved archive link"):
                extract.validate_resolved_links(str(root), ["d/link", "x"])


@unittest.skipUnless(os.name == "posix", "POSIX path semantics required")
class ProtectedPathTests(unittest.TestCase):
    def test_rejects_links_writable_and_unexpected_owners(self):
        safe = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
        for unsafe in (
            SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=0),
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o775, st_uid=0),
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=1000),
        ):
            def lstat(path):
                return unsafe if path == "/opt/agent" else safe

            with self.subTest(unsafe=unsafe), patch.object(protected.os, "lstat", side_effect=lstat):
                with self.assertRaisesRegex(ValueError, "unsafe protected directory"):
                    protected.check_protected_path("/opt/agent")

    def test_accepts_root_owned_ancestors_and_missing_leaf(self):
        safe = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)

        def lstat(path):
            if path == "/opt/agent":
                raise FileNotFoundError(path)
            return safe

        with patch.object(protected.os, "lstat", side_effect=lstat):
            protected.check_protected_path("/opt/agent")
        for path in ("relative", "/opt/../etc", "/opt//agent"):
            with self.assertRaises(ValueError):
                protected.check_protected_path(path)


class AzureAgentRoleTests(unittest.TestCase):
    def test_acl_tools_and_unprivileged_access_are_checked_before_staging(self):
        tasks = list(all_tasks(read_tasks("main.yml")))
        names = [task["name"] for task in tasks]
        install = names.index("Install POSIX ACL tools for unprivileged Ansible become")
        probe = names.index("Verify Ansible can access temporary files as both unprivileged users")
        stage = names.index("Stage and deploy the verified archive")
        self.assertLess(install, probe)
        self.assertLess(probe, stage)
        acl = tasks[install]["ansible.builtin.apt"]
        self.assertEqual(acl["name"], "acl")
        self.assertEqual(acl["state"], "present")
        self.assertFalse(acl["install_recommends"])
        self.assertTrue(acl["fail_on_autoremove"])
        self.assertTrue(acl["force_apt_get"])
        self.assertTrue(tasks[install]["become"])
        self.assertEqual(tasks[probe]["become_user"], "{{ item }}")
        self.assertEqual(tasks[probe]["loop"], ["azp-unpack", "{{ azp_agent_user }}"])
        self.assertIn("ansible.builtin.script", tasks[probe])

    def test_pinned_checksum_private_staging_and_unprivileged_extraction(self):
        main = list(all_tasks(read_tasks("main.yml")))
        download = read_tasks("download.yml")
        self.assertTrue(any("Require a pinned SHA-256" in task["name"] for task in main))
        self.assertTrue(any("Reject unpack accounts with sudo rights" in task["name"] for task in main))
        get = next(task for task in download if "ansible.builtin.get_url" in task)
        self.assertEqual(get["ansible.builtin.get_url"]["checksum"], "sha256:{{ _azp_checksum }}")
        self.assertTrue(get["ansible.builtin.get_url"]["validate_certs"])
        unpack = next(task for task in download if task["name"].startswith("Verify and extract"))
        self.assertEqual(unpack["become_user"], "azp-unpack")
        self.assertTrue(unpack["become"])

    def test_secrets_are_only_sent_to_registration_over_stdin(self):
        tasks = list(all_tasks(read_tasks("configure_instance.yml")))
        registrations = [task for task in tasks if "ansible.builtin.command" in task
                         and task["ansible.builtin.command"].get("stdin")]
        self.assertEqual(len(registrations), 2)
        for task in registrations:
            command = task["ansible.builtin.command"]
            self.assertTrue(task["no_log"])
            self.assertEqual(task["become_user"], "{{ azp_agent_user }}")
            self.assertIn("azp_client_secret", command["stdin"])
            self.assertNotIn("azp_client_secret", str(command["argv"]))
            self.assertIn("VSTS_AGENT_INPUT_CLIENTSECRET", str(command["argv"]))

    def test_service_unit_and_repeat_run(self):
        tasks = read_tasks("configure_instance.yml")
        unit = (ROLE / "templates/azure-pipelines-agent.service.j2").read_text(encoding="utf-8")
        self.assertIn("User={{ azp_agent_user }}", unit)
        self.assertIn("ExecStart={{ _inst_dir }}/runsvc.sh", unit)
        self.assertNotIn("svc.sh stop", unit)
        self.assertTrue(any(task["name"] == "Determine whether the instance needs an update" for task in tasks))
        update = next(task for task in tasks if task["name"] == "Determine whether the instance needs an update")
        self.assertIn("_azp_checksum", update["ansible.builtin.set_fact"]["_inst_needs_update"])
        self.assertTrue(any("Stop and disable matching legacy units" == task["name"] for task in tasks))
        install = next(task for task in tasks if task["name"] == "Install root-owned systemd unit")
        self.assertEqual(install["ansible.builtin.template"]["owner"], "root")
        for path in (ROLE / "tasks").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("./svc.sh", text)
            self.assertNotIn("--clientsecret", text.lower())
        handlers = (ROLE / "handlers/main.yml").read_text(encoding="utf-8")
        self.assertNotIn("./svc.sh", handlers)



    def test_upstream_service_script_and_legacy_migration(self):
        tasks = read_tasks("configure_instance.yml")
        names = [task["name"] for task in tasks]
        self.assertLess(names.index("Require the marker to identify a verified legacy unit"),
                        names.index("Remove the verified legacy marker as the service user"))
        self.assertLess(names.index("Stop and disable matching legacy units"),
                        names.index("Remove verified legacy unit files"))
        self.assertLess(names.index("Remove the verified legacy marker as the service user"),
                        names.index("Update the agent while preserving its environment"))
        remove = next(task for task in tasks if task["name"] == "Remove the verified legacy marker as the service user")
        self.assertEqual(remove["become_user"], "{{ azp_agent_user }}")
        copy = next(task for task in tasks if task["name"] == "Copy the upstream service script as the service user")
        self.assertTrue(copy["ansible.builtin.copy"]["src"].endswith("/bin/runsvc.sh"))
        self.assertTrue(copy["ansible.builtin.copy"]["dest"].endswith("/runsvc.sh"))
        self.assertEqual(copy["become_user"], "{{ azp_agent_user }}")

    def test_version_drift_and_environment_are_checked(self):
        tasks = list(all_tasks(read_tasks("configure_instance.yml")))
        names = [task["name"] for task in tasks]
        self.assertIn("Reject unexpected self-updates of a pinned agent", names)
        version = next(task for task in tasks if task["name"] == "Read the installed listener version as the service user")
        self.assertIn("--version", version["ansible.builtin.command"]["argv"])
        self.assertEqual(version["become_user"], "{{ azp_agent_user }}")
        save = next(task for task in tasks if task["name"] == "Save existing agent environment files")
        restore = next(task for task in tasks if task["name"] == "Restore existing agent environment files")
        self.assertTrue(save["no_log"])
        self.assertTrue(restore["no_log"])
        state = next(task for task in tasks if task["name"] == "Inspect instance state as the service user")
        self.assertIn(".path", state["loop"])
        self.assertIn(".env", state["loop"])


if __name__ == "__main__":
    unittest.main()
