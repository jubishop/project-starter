"""bin/deployment-decision skips a deployment only when every commit since the last one carries a reviewed skip or
changes only Markdown outside the deploy kit.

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
            self.assertIn('is neither a reviewed skip nor only Markdown outside the kit', reason)
        with self.subTest('no recorded deployment deploys'):
            self.assertEqual(self.decide(app, skipped)[0], 'deploy=true')
        with self.subTest("another service's trailers do not skip"):
            other = app.commit('Document it\n\nScreenr-Deploy: skip\nScreenr-Deploy-Reason: documentation only\n')
            self.assertEqual(self.decide(app, other, DEPLOYED=deployed)[0], 'deploy=true')
        with self.subTest('a manual run always deploys, and a pull request never does'):
            self.assertEqual(self.decide(app, skipped, 'workflow_dispatch', DEPLOYED=deployed)[0], 'deploy=true')
            self.assertEqual(self.decide(app, skipped, 'pull_request', 'refs/pull/1/merge')[0], 'deploy=false')

    def test_a_markdown_only_commit_skips_without_the_trailers(self):
        app = self.app()
        deployed = app.configure()
        app.commit('Document the app', 'docs/guide.md')
        skipped = app.commit('Reword a comment' + SKIP)
        with self.subTest('an earlier commit skips'):
            self.assertEqual(self.decide(app, skipped, DEPLOYED=deployed)[0], 'deploy=false')
        with self.subTest('the pushed commit skips too'):
            head = app.commit('Document more', 'docs/guide.md')
            decision, reason = self.decide(app, head, DEPLOYED=deployed)
            self.assertEqual(decision, 'deploy=false')
            self.assertIn('Skipping deployment: it changes only Markdown', reason)
        with self.subTest('a commit that also changes another file deploys'):
            (app.adopter / 'docs/guide.md').write_text('Changed with the app\n')
            app.commit('Change the app and document it')
            mixed = app.commit('Document it' + SKIP)
            self.assertEqual(self.decide(app, mixed, DEPLOYED=deployed)[0], 'deploy=true')
        with self.subTest('a file renamed from another type deploys'):
            app.git('mv', 'app.txt', 'app.md')
            app.git('commit', '-q', '-m', 'Turn the app into a page')
            renamed = app.git('rev-parse', 'HEAD')
            self.assertEqual(self.decide(app, renamed, DEPLOYED=mixed)[0], 'deploy=true')
        with self.subTest('a merge commit deploys, though every commit it merges changes only Markdown'):
            app.git('checkout', '-q', '-b', 'side')
            app.commit('Document the side', 'docs/side.md')
            app.git('checkout', '-q', 'main')
            app.commit('Document the app', 'docs/guide.md')
            app.git('merge', '-q', '--no-ff', '-m', 'Merge the side', 'side')
            merged = app.git('rev-parse', 'HEAD')
            self.assertEqual(self.decide(app, merged, DEPLOYED=renamed)[0], 'deploy=true')
        with self.subTest('Markdown in the deploy kit deploys, as does moving it out'):
            app.commit('Tell the alert reader more', 'ops/host/alert.md')
            head = app.commit('Reword a comment' + SKIP)
            self.assertEqual(self.decide(app, head, DEPLOYED=merged)[0], 'deploy=true')
            app.git('mv', 'ops/host/alert.md', 'docs/alert.md')
            app.git('commit', '-q', '-m', 'Move the alert page')
            moved = app.git('rev-parse', 'HEAD')
            self.assertEqual(self.decide(app, moved, DEPLOYED=head)[0], 'deploy=true')


if __name__ == '__main__':
    unittest.main()
