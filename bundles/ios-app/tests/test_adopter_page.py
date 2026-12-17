"""Check that an ios-app adopter's docs index must reach the bundle's page, which gives its adoption steps."""

import unittest

from ios_fixture import Fixture

PAGE = "docs/ios-app/README.md"


class AdopterPageTests(Fixture):
    def test_the_adopters_check_names_the_bundles_page_until_its_docs_index_links_it(self):
        self.assertTrue((self.repo / PAGE).is_file())
        unlinked = self.run_command(str(self.repo / "bin/check"), "--documents-only", check=False)
        self.assertNotEqual(unlinked.returncode, 0)
        self.assertIn(PAGE + ": active page missing from docs/README.md", unlinked.stderr)

        index = self.repo / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")
        self.run_command(str(self.repo / "bin/check"), "--documents-only")


if __name__ == "__main__":
    unittest.main()
