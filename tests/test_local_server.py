"""Test that no stand-in server in the tests looks up a host name when it starts."""
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import re
import unittest
from unittest import mock

from _local_server import LocalServer

ROOT = Path(__file__).resolve().parents[1]


class LocalServerTests(unittest.TestCase):
    def test_it_starts_without_a_host_name_lookup(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("It looked up a host name.")):
            server = LocalServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.addCleanup(server.server_close)
        self.assertEqual(("127.0.0.1", server.server_port), server.server_address)

    def test_no_other_test_file_uses_pythons_own(self):
        files = {*ROOT.glob("tests/*.py"), *ROOT.glob("bundles/*/tests/*.py")}
        files -= {Path(__file__).resolve(), ROOT / "tests/_local_server.py"}
        self.assertEqual([], sorted(str(path.relative_to(ROOT)) for path in files
                                    if re.search(r"\b(Threading)?HTTPServer\b", path.read_text())))


if __name__ == "__main__":
    unittest.main()
