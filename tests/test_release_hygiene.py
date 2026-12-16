"""Exercise public-template exclusions and local configuration in isolation."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentic_workplace.engine import Engine
from agentic_workplace.validation import WorkplaceError, read_configuration


REPOSITORY = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('git'), 'Git is required to exercise ignore rules')
class ReleaseHygieneTests(unittest.TestCase):
    def test_private_and_portable_paths(self):
        ignored = (
            'organization/employees/emp-8002-synthetic/identity/CORE.md',
            'organization/employees/arbitrary-name/employee.yaml',
            'organization/employees/emp-0001-oliver/learnings/private.md',
            'organization/employees/emp-0001-oliver/state/scratch.yaml',
            'organization/company/knowledge/reviewed/private.md',
            'organization/projects/private-project/contract.md',
            'organization/workplace/inboxes/custom/private.md',
            'organization/orchestration/runtime/workplace.sqlite3-wal',
            'organization/orchestration/configuration/runtime.local.yaml',
            'organization/orchestration/configuration/execution.local.yaml',
            'skills/org/local.json', '.env', 'secrets/service.key',
            'assets/workplace/avatars/custom-person-idle.svg',
        )
        allowed = (
            'organization/employees/emp-0001-oliver/employee.yaml',
            'organization/employees/emp-0001-oliver/knowledge/INDEX.md',
            'organization/employees/emp-0001-oliver/learnings/debugging/.gitkeep',
            'organization/company/knowledge/engineering/.gitkeep',
            'organization/templates/employee/employee.yaml',
            'organization/orchestration/configuration/runtime.yaml',
            'organization/orchestration/configuration/execution.yaml',
            'assets/workplace/avatars/generic-idle.svg',
            'dashboard/app.js', 'skills/org/SKILL.md', '.env.example',
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
            shutil.copyfile(REPOSITORY / '.gitignore', root / '.gitignore')
            for path in ignored + allowed:
                with self.subTest(path=path):
                    result = subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', '--no-index', path])
                    self.assertEqual(0 if path in ignored else 1, result.returncode)

    def test_complete_local_configuration_override_and_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'orchestration/configuration'
            target.mkdir(parents=True)
            for name in ('runtime', 'execution'):
                shutil.copyfile(REPOSITORY / 'organization/orchestration/configuration' / (name + '.yaml'), target / (name + '.yaml'))
            self.assertEqual(4, Engine(root).config['max_active_sessions'])
            original = (target / 'runtime.yaml').read_text(encoding='utf-8')
            (target / 'runtime.local.yaml').write_text(original.replace('max_active_sessions: 4', 'max_active_sessions: 2'), encoding='utf-8')
            self.assertEqual(2, Engine(root).config['max_active_sessions'])
            self.assertEqual(original, (target / 'runtime.yaml').read_text(encoding='utf-8'))
            execution = (target / 'execution.yaml').read_text(encoding='utf-8')
            (target / 'execution.local.yaml').write_text(execution.replace('max_model_calls: 8', 'max_model_calls: 3'), encoding='utf-8')
            self.assertEqual(3, read_configuration(root, 'execution')['limits']['max_model_calls'])
            (target / 'runtime.local.yaml').write_text('invalid: [', encoding='utf-8')
            with self.assertRaises(WorkplaceError):
                Engine(root)


if __name__ == '__main__':
    unittest.main()
