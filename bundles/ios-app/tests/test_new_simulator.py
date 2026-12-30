"""Exercise bin/new-simulator, which makes a muted Simulator for work outside bin/check-ios."""

from datetime import datetime, timedelta, timezone
import fcntl
import os
import plistlib
import signal
import time
import unittest

from ios_fixture import HANG_GUARD, TEMPLATE, TOOLS_NAMED
from test_build_slot import BuildSlots
from test_simulators import Simulators
from test_stops import Stops


class NewSimulators(Simulators):
    def new(self, *args, check=0, **env):
        """Run bin/new-simulator, asserting its exit status."""
        result = self.run_command(str(self.repo / "bin/new-simulator"), *args, check=False, env=env)
        self.assertEqual(result.returncode, check, (result.stdout, result.stderr))
        return result

    def device(self, udid):
        (found,) = [device for devices in self.simulators()["default"].values() for device in devices
                    if device["udid"] == udid]
        return found


class NewSimulatorTests(NewSimulators):
    def test_prints_the_udid_of_a_muted_simulator_that_checks_leave_alone(self):
        self.set_simulators()
        # It makes the template itself, and says so apart from the UDID, which a script captures.
        result = self.new("app-dev")
        udid = result.stdout.removesuffix("\n")
        self.assertRegex(udid, r"^[0-9A-F-]{36}$")
        self.assertIn(f"Making {TEMPLATE['name']}", result.stderr)
        made = self.device(udid)
        self.assertEqual((made["name"], made["state"], made["deviceTypeIdentifier"]),
                         ("app-dev", "Shutdown", "iphone-18-pro"))
        self.assertIn("DidShowContinuousPathIntroduction", made["defaults"])
        self.run_command("xcrun", "simctl", "bootstatus", udid, "-b")
        self.assertEqual((self.device(udid)["volume"], self.device(udid)["services"]), (0, []))
        # With another Xcode, a check deletes the template, and any Simulator that an ended check left.
        self.check(check=0, FAKE_XCODE="Xcode 27.4\nBuild version 27E9")
        self.assertEqual(self.left(), ["app-dev"])
        self.assertEqual(self.device(udid)["state"], "Booted")

    def test_clones_the_template_that_checks_clone(self):
        udid = self.new("app-dev").stdout.strip()
        self.assertEqual([command[:3] for command in self.simctl()], [["clone", TEMPLATE["udid"], "app-dev"]])
        self.assertEqual(self.left(), ["app-dev"])
        self.assertEqual(self.device(udid)["name"], "app-dev")

    def record(self, udid):
        """Return the file that holds when each background task of this Simulator last ran."""
        return self.base / "devices" / udid / "data/Library/Preferences/com.apple.xpc.activity2.plist"

    def test_a_clone_of_an_older_template_has_no_more_background_tasks_due_than_one_of_a_new_template(self):
        now, age = datetime.now(timezone.utc).replace(tzinfo=None), timedelta(days=40)
        # As a template made 40 days ago keeps them: a task's last run then, and one that it had put off for 30 days.
        ran = {"daily": now - age, "monthly": now - age + timedelta(days=30)}
        record = self.record(TEMPLATE["udid"])
        record.parent.mkdir(parents=True)
        record.write_bytes(plistlib.dumps({"ProductBuildVersion": "26A434", "ActivityBaseDates": ran}))
        made = time.time() - age.total_seconds()
        os.utime(record, (made, made))
        before = record.read_bytes()
        result = self.new("app-dev")
        stored = plistlib.loads(self.record(result.stdout.strip()).read_bytes())
        self.assertEqual((stored["ProductBuildVersion"], list(stored["ActivityBaseDates"])),
                         ("26A434", ["daily", "monthly"]))
        for task, due in (("daily", now), ("monthly", now + timedelta(days=30))):
            self.assertLess(abs(stored["ActivityBaseDates"][task] - due), timedelta(seconds=HANG_GUARD), task)
        self.assertNotIn("background tasks", result.stderr)
        # The template's own stays, since its time says how old the next clone's is.
        self.assertEqual((record.read_bytes(), record.stat().st_mtime), (before, made))

    def test_makes_a_simulator_whose_background_tasks_it_cannot_read_and_says_so(self):
        record = self.record(TEMPLATE["udid"])
        record.parent.mkdir(parents=True)
        for text in (b"not a property list", plistlib.dumps({})[:-9], plistlib.dumps({}),
                     plistlib.dumps({"ActivityBaseDates": ["daily"]}),
                     plistlib.dumps({"ActivityBaseDates": {"daily": "yesterday"}})):
            with self.subTest(text):
                record.write_bytes(text)
                result = self.new("app-dev")
                self.assertIn("may take longer to set itself up", result.stderr)
                self.assertEqual(self.record(result.stdout.strip()).read_bytes(), text)

    def test_makes_a_simulator_of_the_device_type_it_is_given(self):
        for name in ("iPhone 11", "iphone-11"):
            with self.subTest(name):
                udid = self.new("app-dev", "--device-type", name).stdout.strip()
                self.assertEqual(self.device(udid)["deviceTypeIdentifier"], "iphone-11")
        # That type has a template of its own now, beside the one that checks clone.
        self.assertEqual([made["name"] for made in self.templates().values()],
                         [TEMPLATE["name"], f"ios-app-template iPhone 11, {TOOLS_NAMED}, v3"])
        result = self.new("app-dev", "--device-type", "iPhone 3G", check=1)
        self.assertIn("iOS 27.0 has no Simulator of the type 'iPhone 3G'. Choose one of: "
                      "iPhone 18 Pro, iPad Pro, iPhone 18, iPhone 11", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_refuses_a_name_that_a_check_s_cleanup_would_delete(self):
        for name in ("ios-app-check-app-1", "Clone 1 of ios-app-check-app-1", TEMPLATE["name"]):
            with self.subTest(name):
                result = self.new(name, check=2)
                self.assertIn("would delete", " ".join(result.stderr.split()))
        self.assertEqual(self.simctl(), [])


class NewSimulatorStopTests(Stops, NewSimulators):
    def test_a_stop_while_it_clones_leaves_no_simulator_that_its_caller_never_learned_of(self):
        release = self.base / "clone"
        process, output = self.start_command(str(self.repo / "bin/new-simulator"), "app-dev",
                                             FAKE_HOLD_clone=str(release))
        self.wait_for(f"{release}.started", "its clone", process)
        process.send_signal(signal.SIGTERM)
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assertEqual((self.left(), list(self.templates())), ([], [TEMPLATE["udid"]]))
        self.assertNotRegex(output.read_text(), r"(?m)^[0-9A-F-]{36}$")


class NewSimulatorSlotTests(BuildSlots, NewSimulators):
    def test_takes_a_build_slot_only_to_make_a_template_and_waits_for_it_without_the_template_lock(self):
        lock = self.take()
        self.new("app-dev")
        self.assertEqual(self.taken(), [])
        self.set_simulators()
        process, output = self.start_command(str(self.repo / "bin/new-simulator"), "app-dev")
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        # Whatever holds the build slot may be a check that needs the template lock before it can finish.
        with (self.home / ".cache/ios-app/simulator-template.lock").open("a") as template:
            fcntl.flock(template, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock.close()
        self.finish(process, output)
        self.assertEqual(self.taken(), [["xcodebuild", "bin/new-simulator"]])
        self.assertEqual((len(self.templates()), self.left()), (1, ["app-dev"]))


if __name__ == "__main__":
    unittest.main()
