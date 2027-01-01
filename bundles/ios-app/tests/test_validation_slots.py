"""Exercise the Mac-wide validation slots, the Simulator limit they decide, and the per-checkout lock that
bin/check-ios takes."""

import fcntl
import os
import signal
import unittest

from ios_fixture import Fixture, HANG_GUARD
from test_build_slot import BuildSlots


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
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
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
        # What the second check would call uncommitted is committed by the time it has the checkout to itself.
        self.write("ios/App/New.swift", "struct New {}\n")
        # A format difference ends the second check soon after it starts.
        second, second_output = self.start(FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]")
        self.wait_for_text(second_output, "Waiting for the other run in this checkout", second)
        self.assertEqual(self.steps().count("swift-format lint"), 1)
        self.commit("Add New")
        release.touch()
        self.assertEqual(first.wait(timeout=HANG_GUARD), 0, first_output.read_text())
        self.assertEqual(second.wait(timeout=HANG_GUARD), 1, second_output.read_text())
        self.assertIn("The other run in this checkout ended", second_output.read_text())
        self.assertNotIn("won't be recorded", second_output.read_text())
        self.assertEqual(self.steps().count("swift-format lint"), 2)

    def simulator_limits(self):
        """The most Simulators each test run so far let xcodebuild run its parallel tests on."""
        return [args[args.index("-parallel-testing-worker-count") + 1]
                for args in self.events("xcodebuild") if args[-1] == "test"]

    def test_runs_fewer_simulators_while_another_check_holds_a_slot(self):
        # The other check takes its slot while this one still builds, so this one's tests make room for it.
        release = self.base / "release"
        process, output = self.start(FAKE_HOLD_build=str(release))
        self.wait_for(f"{release}.started", "the check's build", process)
        other = self.hold(self.home / ".cache/ios-app/validation-slot-2.lock", "pid 1: bin/check-ios in /elsewhere\n")
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertEqual(self.simulator_limits(), ["2"])
        settings = {"IOS_APP_SIMULATORS_ALONE": "4", "IOS_APP_SIMULATORS_BESIDE_ANOTHER": "1"}
        self.check(check=0, **settings)
        other.close()
        self.check(check=0, **settings)
        self.assertEqual(self.simulator_limits(), ["2", "1", "4"])

    def test_rejects_a_count_that_is_not_a_positive_integer_before_any_step(self):
        for variable in ("IOS_APP_VALIDATION_SLOTS", "IOS_APP_SIMULATORS_ALONE", "IOS_APP_SIMULATORS_BESIDE_ANOTHER"):
            self.assertIn(f"{variable} must be a positive integer, not '0'",
                          self.check(check=1, **{variable: "0"}).stderr)
        self.assertNotIn("swift-format lint", self.steps())


class QueueOrderTests(BuildSlots):
    """The order in which scripts that wait for one validation slot get it, some of them a ship-issues run's."""

    hold = ValidationSlotTests.hold

    def setUp(self):
        super().setUp()
        # A waiting run reports a change only once each slot's holder has recorded itself.
        self.lock = self.hold(self.validation_slot(1), "pid 1: bin/check-ios in /elsewhere\n")
        self.waiting = {}

    def wait_in_line(self, name, *part, says="", first=None, **env):
        """Start a script that adds its name to the file order once it has the slot, and wait until it waits for that and
        says this. Given its part, a ship-issues run and for a worker's script the worker, the wrapper tells it, as it
        does when the user put it first, given that."""
        if first is not None:
            env.update(self.put_first(name, first))
        if part:
            env["FAKE_PART"] = "\n".join(map(" ".join, zip(("ship-issues-run", "worker"), part)))
        self.waiting[name] = self.script("none", "sh", "-c", f'echo "$1" >> {str(self.base / "order")!r}', "sh", name,
                                         IOS_APP_VALIDATION_SLOTS="1", **env)
        process, output = self.waiting[name]
        self.wait_for_text(output, "Waiting for a validation slot", process)
        self.wait_for_text(output, says, process)

    def order(self):
        """Free the slot, wait until each script has had it, and return their names in that order."""
        self.lock.close()
        for process, output in self.waiting.values():
            self.finish(process, output)
        self.assertEqual(list((self.home / ".cache/ios-app/validation-queue").iterdir()), [])
        return (self.base / "order").read_text().split()

    def test_landings_go_ahead_of_their_own_runs_workers_who_keep_their_order_and_move_no_other_run(self):
        self.wait_in_line("session")
        self.wait_in_line("worker", "/run.json", "worker 1")
        self.wait_in_line("other-worker", "/other.json", "worker 1", says="Queued behind 2 waiting runs")
        self.wait_in_line("second-worker", "/run.json", "worker 2")
        self.wait_in_line("landing", "/run.json", says="Queued behind 1 waiting run\n")
        process, output = self.waiting["worker"]
        self.wait_for_text(output, "Queued behind 3 waiting runs", process)
        self.wait_in_line("late-session", says="Queued behind 5 waiting runs")
        self.wait_in_line("second-landing", "/run.json", says="Queued behind 3 waiting runs")
        # The worker that has waited longest is still the first of them.
        self.assertEqual(self.order(), ["session", "landing", "other-worker", "second-landing", "worker",
                                        "late-session", "second-worker"])

    def test_landings_stop_passing_a_worker_that_has_waited_over_an_hour(self):
        self.wait_in_line("worker", "/run.json", "worker 1")
        self.wait_in_line("landing-30", "/run.json", FAKE_MINUTES="30")
        self.wait_in_line("landing-45", "/run.json", says="Queued behind 1 waiting run\n", FAKE_MINUTES="45")
        # The worker's time still counts from when it joined, not from when those landings moved it back.
        self.wait_in_line("landing-61", "/run.json", says="Queued behind 3 waiting runs", FAKE_MINUTES="61")
        self.wait_in_line("second-worker", "/run.json", "worker 2", FAKE_MINUTES="61")
        # The second worker hasn't waited that long, so this one passes it alone.
        self.wait_in_line("landing-100", "/run.json", says="Queued behind 4 waiting runs", FAKE_MINUTES="100")
        self.assertEqual(self.order(), ["landing-30", "landing-45", "worker", "landing-61", "landing-100",
                                        "second-worker"])

    def test_a_landing_does_not_pass_a_worker_whose_ticket_does_not_say_when_it_joined(self):
        # As a copy of the bundle from before tickets said so writes one.
        ticket = self.hold(self.home / ".cache/ios-app/validation-queue/1.lock",
                           "pid 1 since 2026-12-16 09:00:00 PST: bin/check-ios in /elsewhere\n"
                           "ship-issues-run /run.json\nworker worker 1\n")
        self.wait_in_line("landing", "/run.json", says="Queued behind 1 waiting run\n")
        ticket.close()
        self.assertEqual(self.order(), ["landing"])

    def test_a_landing_behind_other_runs_only_waits_its_turn(self):
        self.wait_in_line("session")
        self.wait_in_line("other-worker", "/other.json", "worker 1")
        self.wait_in_line("landing", "/run.json", says="Queued behind 2 waiting runs")
        self.assertEqual(self.order(), ["session", "other-worker", "landing"])

    def test_a_worker_has_one_place_at_a_time(self):
        self.wait_in_line("first", "/run.json", "worker 1")
        self.wait_in_line("second", "/run.json", "worker 1",
                          says="Behind 1 waiting run, whose queue it joins once its worker's earlier run leaves it")
        self.wait_in_line("session", says="Queued behind 1 waiting run\n")
        self.wait_in_line("second-worker", "/run.json", "worker 2", says="Queued behind 2 waiting runs")
        self.assertEqual(self.order(), ["first", "session", "second-worker", "second"])

    def test_a_worker_that_stops_after_a_landing_took_its_place_leaves_the_landing_there(self):
        # The scripts would inherit an ignored SIGINT, as a shell's background job has; they start with this handled one's
        # default.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.wait_in_line("worker", "/run.json", "worker 1")
        self.wait_in_line("session")
        self.wait_in_line("landing", "/run.json")
        process, _ = self.waiting.pop("worker")
        process.send_signal(signal.SIGINT)
        process.wait(timeout=HANG_GUARD)
        self.wait_in_line("late-session", says="Queued behind 2 waiting runs")
        self.assertEqual(self.order(), ["landing", "session", "late-session"])

    def test_a_run_whose_ticket_is_deleted_joins_again_behind_the_runs_that_wait(self):
        self.wait_in_line("first")
        self.wait_in_line("second", says="Queued behind 1 waiting run\n")
        # As when someone clears the cache.
        (self.home / ".cache/ios-app/validation-queue/1.lock").unlink()
        process, output = self.waiting["first"]
        self.wait_for_text(output, "Queued behind 1 waiting run\n", process)
        self.wait_in_line("late")
        self.assertEqual(self.order(), ["second", "first", "late"])

    def test_runs_the_user_put_first_go_ahead_of_every_other_in_the_order_they_put_them_first(self):
        self.wait_in_line("put-second", first=200)
        self.wait_in_line("worker-put-first", "/run.json", "worker 1", first=150)
        self.wait_in_line("session", says="Queued behind 2 waiting runs")
        self.wait_in_line("worker", "/run.json", "worker 2")
        self.wait_in_line("put-first", first=100)
        # The landing takes only the place of the worker that the user didn't put first, so the session keeps its own.
        self.wait_in_line("landing", "/run.json", says="Queued behind 4 waiting runs")
        # A worker's run put first needs no wait for that worker's earlier one to leave the queue.
        self.wait_in_line("worker-again", "/run.json", "worker 1", first=150, says="Queued behind 2 waiting runs")
        self.assertEqual(self.order(), ["put-first", "worker-put-first", "worker-again", "put-second", "session",
                                        "landing", "worker"])

    def test_a_run_put_first_while_it_waits_passes_a_load_test_whose_ticket_keeps_its_name(self):
        # cpu-load remembers its ticket's path, and deletes that as it leaves.
        path = self.home / ".cache/ios-app/validation-queue/1.lock"
        ticket = self.hold(path, "pid 1 since 2026-12-31 09:00:00 PST: cpu-load: 4 burners for up to 60 seconds\n")
        self.wait_in_line("session", says="Queued behind 1 waiting run\n")
        self.wait_in_line("put-first", says="Queued behind 2 waiting runs", **self.put_first("later"))
        self.put_first("later", 100)
        process, output = self.waiting.pop("put-first")
        self.wait_for_text(output, "The user put this run first", process)
        session, session_output = self.waiting["session"]
        self.wait_for_text(session_output, "Queued behind 2 waiting runs", session)
        # It stays first once that no longer covers new runs.
        (self.base / "first-later").unlink()
        self.lock.close()
        self.finish(process, output)
        self.assertTrue(os.path.samestat(path.stat(), os.fstat(ticket.fileno())))
        path.unlink()
        ticket.close()
        self.assertEqual(self.order(), ["put-first", "session"])

    def test_the_order_is_that_of_arrival_where_no_wrapper_tells_a_runs_part(self):
        path = os.pathsep.join(self.env["PATH"].split(os.pathsep)[1:])
        # A wrapper that can't tell, as one from before it could, and none at all.
        self.wait_in_line("worker", SHIP_ISSUES_RUN_LANDING="")
        self.wait_in_line("worker-again", PATH=path)
        self.wait_in_line("landing", SHIP_ISSUES_RUN_LANDING="/run.json")
        self.wait_in_line("landing-again", SHIP_ISSUES_RUN_LANDING="/run.json", PATH=path)
        self.assertEqual(self.order(), ["worker", "worker-again", "landing", "landing-again"])


if __name__ == "__main__":
    unittest.main()
