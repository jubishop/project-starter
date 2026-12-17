"""The deploy kit runs on the host's Python 3.12, which the other tests, on this machine's newer Python, don't use."""
import ast
from pathlib import Path
import unittest

KIT = Path(__file__).resolve().parents[1] / 'files/ops/vps-service'


class HostScriptTests(unittest.TestCase):
    def test_kit_parses_as_python_3_12_and_runs_isolated(self):
        files = sorted(KIT.iterdir())
        self.assertTrue(files)
        for path in files:
            with self.subTest(path.name):
                ast.parse(path.read_text(), filename=str(path), feature_version=(3, 12))
                if path.suffix != '.py':
                    self.assertTrue(path.read_text().startswith('#!/usr/bin/python3 -I\n'))


if __name__ == '__main__':
    unittest.main()
