"""Exercise the Simulators that bin/check-ios clones, the templates it makes for them, and when it boots its own."""

import os
import plistlib
import signal
import subprocess
import unittest

from ios_fixture import HANG_GUARD, TEMPLATE, TOOLS_NAMED, Fixture, stop_once, test_plan as plan
from test_stops import Stops


def template(kind="iPhone 18 Pro", tools=TOOLS_NAMED, version=3, udid="OLD", state="Shutdown", **more):
    return {"name": f"ios-app-template {kind}, {tools}, v{version}", "udid": udid, "state": state, **more}


class Simulators(Fixture):
    settings = {**Fixture.settings, "packageTests": []}

    def simctl(self):
        """Return each simctl command since the events were cleared, but the listings, with its arguments."""
        return [event[2:] for event in self.events("xcrun") if event[1] == "simctl" and event[2] != "list"
                and event[2] != "--set"]

    def templates(self):
        """Return each device with a template's name by its UDID."""
        return {device["udid"]: device for devices in self.simulators()["default"].values() for device in devices
                if device["name"].startswith("ios-app-template ")}


class TemplateTests(Simulators):
    def test_makes_a_settled_template_once_and_clones_it_for_each_check(self):
        self.set_simulators()
        result = self.check(check=0, IOS_APP_CHECK_TEMPLATE_SETTLE_SECONDS="0.1")
        self.assertIn(f"Making {TEMPLATE['name']}, to clone. It boots once and settles for 0.1 seconds.",
                      result.stdout)
        create, boot, spawn, shutdown, rename, clone, *_ = self.simctl()
        self.assertRegex(create[1], r"^ios-app-check-template-\d+$")
        self.assertEqual(create[2:], ["iphone-18-pro", "runtime-27-0"])
        ((udid, made),) = self.templates().items()
        self.assertEqual([boot, spawn[:3], shutdown, rename, clone[:2]],
                         [["bootstatus", udid, "-b"], ["spawn", udid, "defaults"], ["shutdown", udid],
                          ["rename", udid, TEMPLATE["name"]], ["clone", udid]])
        # xcodebuild's clones carry this mark too, so no test meets the keyboard's introduction.
        self.assertEqual((made["name"], made["state"], made["defaults"]),
                         (TEMPLATE["name"], "Shutdown", ["write", "com.apple.keyboard.preferences",
                                                         "DidShowContinuousPathIntroduction", "-bool", "true"]))
        self.clear_events()
        self.check(check=0)
        self.assertEqual([command[0] for command in self.simctl()], ["clone", "shutdown", "delete"])
        self.assertEqual((list(self.templates()), self.left()), ([udid], []))

    def test_a_clone_of_a_template_plays_no_sound_once_it_boots(self):
        self.set_simulators()
        self.check(check=0)
        (template,) = self.templates()
        # As xcodebuild clones and boots the check's own clone.
        clone = self.run_command("xcrun", "simctl", "clone", template, "Clone 1").stdout.strip()
        self.run_command("xcrun", "simctl", "bootstatus", clone, "-b")
        (booted,) = [device for device in self.simulators()["default"]["runtime-27-0"] if device["udid"] == clone]
        self.assertEqual((booted["volume"], booted["services"]), (0, []))

    def test_a_deleted_simulator_leaves_none_of_its_data(self):
        self.set_simulators()
        self.check(check=0)
        (template,) = self.templates()
        # As xcodebuild does with its own clones, and whoever asked bin/new-simulator for one does with that.
        clone = self.run_command("xcrun", "simctl", "clone", template, "Clone 1").stdout.strip()
        for command in (("bootstatus", clone, "-b"), ("shutdown", clone), ("delete", clone)):
            self.run_command("xcrun", "simctl", *command)
        self.assertEqual((self.left(), self.undeleted()), ([], []))

    def muted(self, udid):
        """Make the data folder of a Simulator that version 2 of the template muted, and return it."""
        data = self.base / "devices" / udid / "data"
        folder = data / "var/run/simulatoraudio"
        folder.mkdir(parents=True)
        (folder / "audiosettings.plist").write_bytes(plistlib.dumps({"sim_volume": 0}))
        folder.chmod(0o555)
        return str(data)

    def test_deletes_all_the_data_of_simulators_that_an_older_version_muted_with_a_read_only_folder(self):
        ended = subprocess.Popen(["true"])
        ended.wait()
        self.set_simulators(
            template(version=2, dataPath=self.muted("OLD")),
            {"name": f"ios-app-check-app-{ended.pid}", "udid": "KILLED", "state": "Booted",
             "dataPath": self.muted("KILLED")},
            testing={"runtime-27-0": [{"name": f"Clone 1 of ios-app-check-app-{ended.pid}", "udid": "CLONE",
                                       "state": "Booted", "dataPath": self.muted("CLONE")}]})
        self.check(check=0)
        self.assertEqual((self.left(), self.undeleted()), ([], []))
        self.assertNotIn("OLD", self.templates())

    def test_a_template_that_could_not_be_deleted_stays_muted(self):
        self.set_simulators(template(version=2, dataPath=self.muted("OLD")))
        self.check(check=0, FAKE_STATUS_delete="1")
        self.assertIn("OLD", self.templates())
        # As a check of an earlier release would clone and boot it.
        clone = self.run_command("xcrun", "simctl", "clone", "OLD", "Clone 1").stdout.strip()
        self.run_command("xcrun", "simctl", "bootstatus", clone, "-b")
        (booted,) = [device for device in self.simulators()["default"]["runtime-27-0"] if device["udid"] == clone]
        self.assertEqual(booted["volume"], 0)

    def test_deletes_the_templates_that_no_longer_fit_when_it_makes_one(self):
        self.set_simulators(
            template(tools="iOS 26.4 (23E244), Xcode 27.0 Build version 27A266a", udid="OLD RUNTIME"),
            template(tools="iOS 27.0 (24A434), Xcode 26.4 Build version 17E192", udid="OLD XCODE"),
            template("iPad Pro", "iOS 26.4 (23E244), Xcode 26.4 Build version 17E192", udid="OLD IPAD"),
            template(version=2, udid="OLD VERSION"),
            # Someone booted it, so simctl can't clone it, and it may no longer be as it was made.
            template(udid="BOOTED", state="Booted"),
            template(version=4, udid="NEW VERSION"), template("iPad Pro", udid="IPAD"),
            {"name": "ios-app-template of mine", "udid": "MINE", "state": "Shutdown"})
        result = self.check(check=0)
        for udid in ("OLD RUNTIME", "OLD XCODE", "OLD IPAD", "OLD VERSION", "BOOTED"):
            self.assertIn(f"({udid}), which checks can no longer clone.", result.stdout)
        kept = self.templates()
        self.assertEqual(list(kept)[:-1], ["NEW VERSION", "IPAD", "MINE"])
        self.assertEqual(list(kept.values())[-1]["name"], TEMPLATE["name"])

    def test_makes_a_template_that_cannot_be_cloned_again_but_only_once(self):
        self.set_simulators({**TEMPLATE, "damaged": True})
        result = self.check(check=0)
        self.assertIn("Making the template again, unless another command has.", result.stdout)
        self.assertNotIn(TEMPLATE["udid"], self.templates())
        self.assertEqual(len(self.templates()), 1)
        self.clear_events()
        result = self.check(check=1, FAKE_STATUS_clone="149")
        self.assertIn("simctl clone", result.stderr)
        self.assertEqual([command[0] for command in self.simctl()].count("create"), 1)
        self.assertEqual((len(self.templates()), self.left()), (1, []))

    def test_a_template_that_cannot_be_finished_is_deleted_and_fails_the_check(self):
        for command in ("bootstatus", "spawn", "rename"):
            with self.subTest(command):
                self.set_simulators()
                self.check(check=1, **{f"FAKE_STATUS_{command}": "1"})
                self.assertEqual((self.templates(), self.left()), ({}, []))


class TwoCheckTests(Simulators):
    def setUp(self):
        super().setUp()
        self.other = self.base / "other"
        self.run_command("git", "clone", "--quiet", str(self.repo), str(self.other))

    def test_two_checks_that_need_a_template_at_once_make_one(self):
        self.set_simulators()
        release = self.base / "boot"
        first, first_output = self.start(FAKE_HOLD_boot=str(release))
        self.wait_for(f"{release}.started", "the template's boot", first)
        second, second_output = self.start(checkout=self.other)
        self.wait_for_text(second_output, "Waiting for another command to finish with the Simulator template",
                           second)
        self.assertNotIn("simctl clone", self.steps())
        release.touch()
        for process, output in ((first, first_output), (second, second_output)):
            self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        ((udid, _),) = self.templates().items()
        commands = self.simctl()
        self.assertEqual([command[0] for command in commands].count("create"), 1)
        self.assertEqual([command[1] for command in commands if command[0] == "clone"], [udid, udid])
        self.assertEqual(self.left(), [])

    def test_a_check_with_another_xcode_waits_for_a_clone_in_progress_before_it_deletes_its_template(self):
        release = self.base / "clone"
        first, first_output = self.start(FAKE_HOLD_clone=str(release))
        self.wait_for(f"{release}.started", "its clone", first)
        second, second_output = self.start(checkout=self.other, FAKE_XCODE="Xcode 27.4\nBuild version 27E9")
        self.wait_for_text(second_output, "Waiting for another command to finish with the Simulator template",
                           second)
        self.assertIn(TEMPLATE["udid"], self.templates())
        release.touch()
        for process, output in ((first, first_output), (second, second_output)):
            self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn("Xcode 27.4 Build version 27E9", next(iter(self.templates().values()))["name"])
        self.assertEqual((len(self.templates()), self.left()), (1, []))


class TemplateStopTests(Stops, Simulators):
    def test_a_stop_while_it_makes_a_template_leaves_a_whole_one_or_none(self):
        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        for number, step in enumerate(("create", "boot", "spawn", "shutdown", "rename")):
            with self.subTest(step):
                self.set_simulators()
                process, output, release = self.start_held(step)
                process.send_signal(signals[number % len(signals)])
                if step not in ("boot", "spawn"):
                    # The check lets simctl finish these.
                    self.assert_still_running(process)
                release.touch()
                self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
                self.assertEqual(self.left(), [], output.read_text())
                self.assertEqual([made["name"] for made in self.templates().values()],
                                 [TEMPLATE["name"]] if step in ("shutdown", "rename") else [])

    def assert_still_running(self, process):
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(timeout=0.3)

    def test_a_stop_while_a_template_settles_deletes_it(self):
        self.set_simulators()
        # It settles for longer than the wait below allows, so a stop that let it finish settling would fail the test.
        process, output = self.start(IOS_APP_CHECK_TEMPLATE_SETTLE_SECONDS=str(2 * HANG_GUARD))
        self.wait_for_text(self.events_file, "DidShowContinuousPathIntroduction", process)
        process.terminate()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assertEqual((self.templates(), self.left()), ({}, []))

    def test_a_stop_just_as_it_deletes_a_template_it_could_not_finish_leaves_none(self):
        self.set_simulators()
        result = self.check(check=130, FAKE_STATUS_bootstatus="1", **stop_once(self.base, "delete_unfinished"))
        self.assertIn("simctl create", self.steps())
        self.assertEqual((self.templates(), self.left()), ({}, []), result.stdout + result.stderr)

    def test_a_stop_while_it_clones_a_template_keeps_the_template(self):
        process, output, release = self.start_held("clone")
        process.terminate()
        self.assert_still_running(process)
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assertEqual((list(self.templates()), self.left()), ([TEMPLATE["udid"]], []))
        self.assertNotIn("xcodebuild test", self.steps())

    def test_the_next_check_deletes_the_template_that_a_killed_one_was_making(self):
        self.set_simulators()
        process, _, _ = self.start_held("boot")
        process.kill()
        process.wait(timeout=HANG_GUARD)
        (unfinished,) = self.left()
        self.assertEqual(unfinished, f"ios-app-check-template-{process.pid}")
        self.assertIn(f"Deleted Simulator {unfinished} (", self.check(check=0).stdout)
        self.assertEqual((len(self.templates()), self.left()), (1, []))


class BootTests(Simulators):
    def boots(self, **env):
        """Return whether a check boots its Simulator, which it does before its tests."""
        self.clear_events()
        self.check(check=0, **env)
        steps = [step for step in self.steps() if step in ("simctl bootstatus", "xcodebuild test")]
        self.assertEqual(steps[-1], "xcodebuild test")
        return steps[:-1] == ["simctl bootstatus"]

    def test_boots_its_simulator_only_when_a_target_runs_on_it(self):
        parallel, serial = {"parallelizable": True}, {"parallelizable": False}
        self.assertFalse(self.boots())
        with self.subTest("one worker, which makes no clone"):
            self.assertTrue(self.boots(IOS_APP_SIMULATORS_ALONE="1"))
        cases = {"a target not run in parallel": (plan(("AppTests", serial), ("AppUITests", parallel)), True),
                 "a target that says nothing": (plan(("AppTests", {}), ("AppUITests", parallel)), True),
                 "such a target turned off": (plan(("AppTests", {**serial, "enabled": False}),
                                                   ("AppUITests", parallel)), False),
                 "a plan that can't be read": ("not JSON", True)}
        for case, (text, booted) in cases.items():
            with self.subTest(case):
                self.write("ios/App.xctestplan", text)
                self.assertEqual(self.boots(), booted)
        for name in ("ios/App.xctestplan", "ios/App.xcodeproj/xcshareddata/xcschemes/App.xcscheme"):
            with self.subTest("no " + os.path.basename(name)):
                (self.repo / name).unlink()
                self.assertTrue(self.boots())


if __name__ == "__main__":
    unittest.main()
