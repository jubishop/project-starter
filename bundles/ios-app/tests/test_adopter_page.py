"""Check that an ios-app adopter's docs index must reach the bundle's page, which gives its adoption steps, and that the
whole check the bundle declares for merges, run with that page's bin/check-application, runs the app's."""

import json
import unittest

from ios_fixture import Fixture, write_tool

PAGE = "docs/ios-app/README.md"


class AdopterPageTests(Fixture):
    def link_page(self):
        index = self.repo / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")

    def test_the_adopters_check_names_the_bundles_page_until_its_docs_index_links_it(self):
        self.assertTrue((self.repo / PAGE).is_file())
        unlinked = self.run_command(str(self.repo / "bin/check"), "--documents-only", check=False)
        self.assertNotEqual(unlinked.returncode, 0)
        self.assertIn(PAGE + ": active page missing from docs/README.md", unlinked.stderr)

        self.link_page()
        self.run_command(str(self.repo / "bin/check"), "--documents-only")

    def test_the_declared_whole_check_runs_the_apps_check(self):
        self.link_page()
        self.write("bin/check-application", "#!/bin/sh\nexec bin/check-ios --landing --reuse\n")
        (self.repo / "bin/check-application").chmod(0o755)
        write_tool(self.tools, "shellcheck", "")
        self.commit("Check the app")
        script, *arguments = json.loads((self.repo / ".agents/test-suites.json").read_text())["whole"]["command"]
        self.clear_events()
        self.run_command(str(self.repo / script), *arguments)
        self.assertTrue(self.events("xcodebuild"))


if __name__ == "__main__":
    unittest.main()
