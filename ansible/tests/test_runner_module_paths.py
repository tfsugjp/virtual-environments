"""Exercise live runner PowerShell path selection without changing a host."""

import base64
from pathlib import Path
import re
import unittest

import yaml

try:
    from jinja2 import StrictUndefined
    from jinja2.nativetypes import NativeEnvironment
except ImportError:
    NativeEnvironment = None


TASKS = Path(__file__).resolve().parents[1] / (
    "ubuntu2404/roles/validation/tasks/runner_runtime_environment.yml"
)


@unittest.skipUnless(NativeEnvironment, "Jinja2 is required to evaluate Ansible expressions")
class RunnerModulePaths(unittest.TestCase):
    def setUp(self):
        tasks = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
        self.tasks = {task["name"]: task for task in tasks}
        self.env = NativeEnvironment(undefined=StrictUndefined)
        self.env.tests["match"] = lambda value, pattern: re.match(pattern, value) is not None
        self.env.tests["search"] = lambda value, pattern: re.search(pattern, value) is not None
        self.env.filters["regex_findall"] = lambda value, pattern: re.findall(pattern, value)
        self.env.filters["b64decode"] = lambda value: base64.b64decode(value).decode()

    @staticmethod
    def encode(value):
        return base64.b64encode(value.encode()).decode()

    def evaluate(self, runner="", system="", unit="", files=""):
        context = {
            "_runtime_existing_environment": {"content": self.encode(runner)},
            "_runtime_system_environment": {"content": self.encode(system)},
            "_runtime_unit_environment": unit,
            "_runtime_unit_environment_files": files,
        }
        selection = self.tasks["Select existing PowerShell module paths for live runners"]
        for key, expression in selection["ansible.builtin.set_fact"].items():
            context[key] = self.env.from_string(expression).render(context)
        assertion = self.tasks["Require unambiguous live PowerShell module paths"]
        context.update(assertion["vars"])
        for expression in assertion["ansible.builtin.assert"]["that"]:
            if not self.env.compile_expression(expression)(**context):
                return False, None
        original = self.tasks["Preserve the existing live PowerShell module path"]
        for key, expression in original["ansible.builtin.set_fact"].items():
            context[key] = (self.env.from_string(expression).render(context)
                            if isinstance(expression, str) else expression)
        effective = self.tasks["Record the protected live PowerShell module path"]
        value = self.env.from_string(
            effective["ansible.builtin.set_fact"]["_runtime_effective_module_path"]
        ).render(context)
        return True, (context["_runtime_original_module_path"], value)

    def test_last_system_assignment_is_used_without_modifying_system(self):
        system = 'PSModulePath="/first:/old"\nOTHER=value\nPSModulePath=/last:/modules\n'
        valid, (original, effective) = self.evaluate(system=system)
        self.assertTrue(valid)
        self.assertEqual(original, "/last:/modules")
        self.assertTrue(effective.endswith(":/last:/modules"))
        self.assertNotIn("/first", effective)
        self.assertEqual(system, 'PSModulePath="/first:/old"\nOTHER=value\nPSModulePath=/last:/modules\n')

    def test_runner_then_unit_take_precedence(self):
        system = "PSModulePath=/system\nPSModulePath=/last\n"
        valid, result = self.evaluate("PSModulePath=/runner\n", system, "PSModulePath=/unit")
        self.assertTrue(valid)
        self.assertEqual(result[0], "/runner")
        valid, result = self.evaluate(system=system, unit='"PSModulePath=/unit path:/other"')
        self.assertTrue(valid)
        self.assertEqual(result[0], "/unit path:/other")

    def test_rejects_ambiguous_or_malformed_values(self):
        cases = (
            {"runner": "PSModulePath=/a\nPSModulePath=/b\n"},
            {"unit": "PSModulePath=/a PSModulePath=/b"},
            {"files": "/some/environment"},
            {"unit": '"PSModulePath=/unterminated'},
            {"system": 'PSModulePath="/good"\nPSModulePath=/bad::/other\n'},
            {"system": 'PSModulePath="/unterminated\n'},
            {"system": "PSModulePath=relative\n"},
            {"runner": "PSModulePath=/a:$HOME/modules\n"},
            {"runner": "PSModulePath=\n"},
            {"unit": "PSModulePath=/a:relative"},
        )
        for case in cases:
            with self.subTest(case=case):
                self.assertFalse(self.evaluate(**case)[0])

    def test_paths_with_spaces_remain_valid_after_runner_update(self):
        valid, result = self.evaluate(system='PSModulePath="/path with spaces:/other"')
        self.assertTrue(valid)
        self.assertEqual(result[0], "/path with spaces:/other")
        valid, repeated = self.evaluate(runner="PSModulePath=" + result[1])
        self.assertTrue(valid)
        self.assertEqual(repeated[1], result[1])


if __name__ == "__main__":
    unittest.main()
