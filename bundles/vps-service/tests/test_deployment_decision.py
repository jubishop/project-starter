"""bin/deployment-decision skips a deployment only when every commit since the last one carries a reviewed skip or
changes only Markdown and the paths of the deploySkipPaths setting, outside the deploy kit.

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

    def test_a_commit_that_changes_only_listed_paths_skips_without_the_trailers(self):
        app = self.app()
        deployed = app.configure(deploySkipPaths=['ios/', 'server/Tests', 'ops/', 'bin/tool'])
        head = app.commit('Change the app', 'ios/App.swift')
        decision, reason = self.decide(app, head, DEPLOYED=deployed)
        self.assertEqual(decision, 'deploy=false')
        self.assertIn('Skipping deployment: it changes only deploySkipPaths and Markdown', reason)
        with self.subTest('so does an earlier one, one with Markdown too, and one to a listed file'):
            (app.adopter / 'docs').mkdir(exist_ok=True)
            (app.adopter / 'docs/guide.md').write_text('Changed with the app\n')
            app.commit('Change the app and document it', 'ios/App.swift')
            app.commit('Change a tool', 'bin/tool')
            head = app.commit('Test the server', 'server/Tests/ServerTests.swift')
            self.assertEqual(self.decide(app, head, DEPLOYED=deployed)[0], 'deploy=false')
        with self.subTest('a file moved between listed paths skips'):
            app.git('mv', 'ios/App.swift', 'server/Tests/App.swift')
            app.git('commit', '-q', '-m', 'Move a file')
            skipped = app.git('rev-parse', 'HEAD')
            self.assertEqual(self.decide(app, skipped, DEPLOYED=deployed)[0], 'deploy=false')

        def deploys(why, deployed=skipped):
            with self.subTest(why):
                revision = app.git('rev-parse', 'HEAD')
                self.assertEqual(self.decide(app, revision, DEPLOYED=deployed)[0], 'deploy=true')
            app.git('reset', '-q', '--hard', skipped)

        app.commit('Change the server', 'server/Sources/App.swift')
        earlier = app.commit('Change the app', 'ios/App.swift')
        self.assertIn(f"{app.git('rev-parse', earlier + '^')} is neither a reviewed skip nor only "
                      'deploySkipPaths and Markdown outside the kit', self.decide(app, earlier, DEPLOYED=skipped)[1])
        deploys('an earlier commit changes another path')
        (app.adopter / 'ios').mkdir(exist_ok=True)
        (app.adopter / 'ios/App.swift').write_text('Changed with the server\n')
        app.commit('Change both', 'server/Sources/App.swift')
        deploys('a commit also changes another path')
        for path in ('ios-server/App.swift', 'server/TestsSupport.swift', 'bin/tool2', 'other/ios/App.swift'):
            app.commit('Change another file', path)
            deploys(f'{path} only starts or ends like a listed path')
        app.commit('Change the check', 'ops/host/check.py')
        deploys('a listed path holds the deploy kit')
        app.commit('Change a test', 'ios/Tests.swift')
        app.git('mv', 'app.txt', 'ios/app.txt')
        app.git('commit', '-q', '-m', 'Move the app in')
        deploys('a file moves in from another path')
        app.git('mv', 'server/Tests/App.swift', 'App.swift')
        app.git('commit', '-q', '-m', 'Move a file out')
        deploys('a file moves out to another path')
        app.git('commit', '-q', '--allow-empty', '-m', 'Change nothing')
        deploys('an empty commit')
        app.git('checkout', '-q', '-b', 'side')
        app.commit('Change the app on the side', 'ios/Side.swift')
        app.git('checkout', '-q', 'main')
        app.commit('Change the app', 'ios/App.swift')
        app.git('merge', '-q', '--no-ff', '-m', 'Merge the side', 'side')
        deploys('a merge commit')

    def test_a_list_needs_no_kit_installation_and_a_bad_one_stops(self):
        app, _ = self.deployed()
        app.configure(deploySkipPaths=['ios/'])
        # deploy-ci refuses a host whose kit differs from the revision's.
        revision, result = app.release_and_deploy()
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
        for paths in ('ios/', None, {'ios': True}, [7], [''], ['.'], ['/ios'], ['server/../ios'], ['./ios'], ['ios//'],
                      ['ios/*'], [':(glob)ios']):
            with self.subTest(paths=paths):
                revision = app.configure(deploySkipPaths=paths)
                for result in (app.run_tool('deployment-decision', 'pull_request', 'refs/pull/1/merge', revision,
                                            check=False), app.install_kit(check=False)):
                    self.assertEqual((result.returncode, result.stdout), (1, ''))
                    self.assertIn('deploySkipPaths must be a list of', result.stderr)


if __name__ == '__main__':
    unittest.main()
