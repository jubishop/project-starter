"""bin/deployment-decision skips a deployment only when every commit since the last one carries a reviewed skip.

The trailers take the service's name, such as Groceries-Deploy for groceries. Fake gh reports the last successful
production deployment; Git reads the fixture adopter's real history.
"""
import unittest

from _vps_fixture import Fixture

SKIP = '\n\nGroceries-Deploy: skip\nGroceries-Deploy-Reason: documentation only\n'


class DeploymentDecisionTests(Fixture):
    def decide(self, app, revision, event='push', ref='refs/heads/main', **environment):
        result = app.run_tool('deployment-decision', event, ref, revision, **environment)
        return result.stdout.strip(), result.stderr

    def test_push_skips_only_when_every_commit_since_the_last_deployment_skips(self):
        app = self.app()
        deployed = app.configure()
        skipped = app.commit('Document the app' + SKIP)
        decision, reason = self.decide(app, skipped, DEPLOYED=deployed)
        self.assertEqual(decision, 'deploy=false')
        self.assertIn('Skipping deployment: documentation only', reason)
        with self.subTest('an earlier commit without the trailers deploys'):
            app.commit('Change the app')
            head = app.commit('Document it' + SKIP)
            decision, reason = self.decide(app, head, DEPLOYED=deployed)
            self.assertEqual(decision, 'deploy=true')
            self.assertIn('has no reviewed skip trailer and production lacks it', reason)
        with self.subTest('no recorded deployment deploys'):
            self.assertEqual(self.decide(app, skipped)[0], 'deploy=true')
        with self.subTest("another service's trailers do not skip"):
            other = app.commit('Document it\n\nScreenr-Deploy: skip\nScreenr-Deploy-Reason: documentation only\n')
            self.assertEqual(self.decide(app, other, DEPLOYED=deployed)[0], 'deploy=true')
        with self.subTest('a manual run always deploys, and a pull request never does'):
            self.assertEqual(self.decide(app, skipped, 'workflow_dispatch', DEPLOYED=deployed)[0], 'deploy=true')
            self.assertEqual(self.decide(app, skipped, 'pull_request', 'refs/pull/1/merge')[0], 'deploy=false')


if __name__ == '__main__':
    unittest.main()
