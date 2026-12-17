"""Exercise the Mac-wide validation slots and the per-checkout lock that bin/check-ios takes."""

import fcntl
import os
import unittest

from ios_fixture import Fixture


class ValidationSlotTests(Fixture):
    def hold(self, path, record):
        """Hold a lock file as another run would, with its record, until the test releases or ends it."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.truncate(0)
        lock.write(record)
        lock.flush()
        return lock

    def test_waits_for_a_free_validation_slot_naming_its_holders_then_runs(self):
        slot = self.home / ".cache/ios-app/validation-slot-1.lock"
        lock = self.hold(slot, "pid 1 since 2026-12-16 09:00:00 PST: bin/check-ios in /elsewhere\n")
        process, output = self.start(IOS_APP_VALIDATION_SLOTS="1")
        self.wait_for_text(output, "slot 1: pid 1 since 2026-12-16 09:00:00 PST: bin/check-ios in /elsewhere",
                           process)
        self.assertNotIn("swift-format lint", self.steps())
        lock.close()
        self.assertEqual(process.wait(timeout=60), 0, output.read_text())
        text = output.read_text()
        self.assertIn("Waiting for a validation slot (IOS_APP_VALIDATION_SLOTS=1), held by:", text)
        self.assertIn("Took validation slot 1", text)
        self.assertEqual(slot.read_text(), "")

    def test_a_check_inside_a_slot_holder_reuses_its_slot(self):
        slot = self.home / ".cache/ios-app/validation-slot-1.lock"
        self.hold(slot, f"pid {os.getpid()} since 2026-12-16 09:00:00 PST: bin/check-application\n")
        result = self.check(check=0, IOS_APP_VALIDATION_SLOTS="1", IOS_APP_VALIDATION_SLOT=f"{os.getpid()}:{slot}")
        self.assertNotIn("Waiting for a validation slot", result.stdout)

    def test_a_second_check_in_the_same_checkout_waits_for_the_first(self):
        release = self.base / "release"
        first, first_output = self.start(FAKE_HOLD_build=str(release))
        self.wait_for(f"{release}.started", "the first check's build", first)
        # A format difference ends the second check soon after it starts.
        second, second_output = self.start(FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]")
        self.wait_for_text(second_output, "Waiting for the other bin/check-ios run in this checkout", second)
        self.assertEqual(self.steps().count("swift-format lint"), 1)
        release.touch()
        self.assertEqual(first.wait(timeout=60), 0, first_output.read_text())
        self.assertEqual(second.wait(timeout=60), 1, second_output.read_text())
        self.assertIn("The other bin/check-ios run in this checkout ended", second_output.read_text())
        self.assertEqual(self.steps().count("swift-format lint"), 2)

    def test_rejects_a_slot_count_that_is_not_a_positive_integer(self):
        self.assertIn("IOS_APP_VALIDATION_SLOTS must be a positive integer",
                      self.check(check=1, IOS_APP_VALIDATION_SLOTS="0").stderr)


if __name__ == "__main__":
    unittest.main()
