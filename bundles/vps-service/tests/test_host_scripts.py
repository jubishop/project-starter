"""The deploy kit runs on the host's Python 3.12, which the other tests, on this machine's newer Python, don't use."""
import ast
from pathlib import Path
import subprocess
import unittest

KIT = Path(__file__).resolve().parents[1] / 'files/ops/vps-service'


class HostScriptTests(unittest.TestCase):
    def test_kit_parses_as_python_3_12_and_runs_isolated(self):
        # The kit as bin/sync --ref WORKTREE reads it, without Git-ignored files, such as the __pycache__ that
        # importing a kit module leaves.
        listed = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=KIT,
                                capture_output=True, check=True).stdout.decode().split('\0')
        files = sorted(KIT / name for name in listed if name and (KIT / name).is_file())
        self.assertTrue(files)
        for path in files:
            with self.subTest(path.name):
                ast.parse(path.read_text(), filename=str(path), feature_version=(3, 12))
                if path.suffix != '.py':
                    self.assertTrue(path.read_text().startswith('#!/usr/bin/python3 -I\n'))


if __name__ == '__main__':
    unittest.main()
