"""Deploy a fixture adopter that enables vps-service to a fake shared VPS, for both runtimes.

Each journey installs the deploy kit with bin/install-deploy-kit, packages releases with bin/package-release, and
deploys them with bin/deploy-ci. Fake ssh runs the installed receiver as the deploy key's forced command, and fake
systemd runs the kit's deployment, so the receiver, activation, units, Caddy check, and isolation run as they would
on the host. Each deployment costs about a second of process starts, so scenarios that build on one deployed app
share a test. See _vps_fixture.py.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import unittest

from _vps_fixture import SERVICE, Fixture, executable


class DeployTests(Fixture):
    def uploads(self):
        return [call for call in self.calls('ssh') if call[1].startswith('upload ')]

    def test_static_binary_installs_deploys_redeploys_and_keeps_two_rollback_releases(self):
        app = self.app()
        revision = app.configure()
        app.install_kit()
        app.build_release(revision)
        result = app.deploy(revision)
        self.assertIn('first deployment', result.stdout)
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
        self.assertEqual(app.active_revision(), revision)
        # Provisioning created the app's user and directories, with a root-only secrets file.
        self.assertIn(['useradd', '--system', '--user-group', '--no-create-home', '--home-dir', '/nonexistent',
                       '--shell', '/usr/sbin/nologin', SERVICE], self.calls('useradd'))
        self.assertEqual((self.host / f'etc/{SERVICE}/app.env').stat().st_mode & 0o777, 0o600)
        # The web unit runs the release's binary as the app's user on its loopback port, in the sandbox.
        unit = app.unit()
        for line in (f'User={SERVICE}', f'ExecStart=/opt/{SERVICE}/current/bin/server serve',
                     f'Environment=PORT={app.port}', 'Environment=HOST=127.0.0.1', 'MemoryMax=128M',
                     'CPUQuota=50%', f'LogNamespace={SERVICE}', 'MemoryDenyWriteExecute=true',
                     'ProtectSystem=strict', f'StateDirectory={SERVICE}',
                     f'AssertPathExists=/run/systemd/generator/{SERVICE}-web.service.d/50-isolation.conf'):
            self.assertIn(line + '\n', unit)
        self.assertNotIn('NODE_ENV', unit)
        journal = (self.host / f'etc/systemd/journald@{SERVICE}.conf').read_text()
        self.assertIn('MaxRetentionSec=30day\n', journal)
        self.assertIn('SystemMaxUse=64M\n', journal)
        self.assertIn(['systemctl', 'enable', f'{SERVICE}-web.service'], self.calls('systemctl'))
        # The migration ran in the candidate, sandboxed, as the app's user, before the switch.
        migration = next(call for call in self.calls('systemd-run') if call[-1] == 'migrate')
        self.assertIn(f'--uid={SERVICE}', migration)
        self.assertIn(f'--working-directory=/opt/{SERVICE}/releases/{revision}', migration)
        self.assertIn(f'/opt/{SERVICE}/releases/{revision}/bin/server', migration)
        self.assertIn('MemoryDenyWriteExecute=true', migration)
        self.assertIn('RuntimeMaxSec=15min', migration)
        self.assertIn('InaccessiblePaths=-/etc/caddy -/etc/notes -/opt/notes -/opt/screenr -/opt/trading '
                      '-/var/lib/notes -/var/log/caddy', migration)
        # Public checks passed, so cleanup marked the release successful.
        self.assertTrue(app.path('releases', revision, '.deployment-success').exists())
        self.assertFalse(app.path('releases', revision, '.deployment-pending').exists())

        with self.subTest('a later release backs up the active one first'):
            self.update_systemd(loaded=[f'{SERVICE}-backup.service'])
            self.clear_calls()
            second, result = app.release_and_deploy('Change the app')
            self.assertIn(f'Main contains {second}; production has {revision}.', result.stdout)
            self.assertIn(['systemctl', 'start', f'{SERVICE}-backup.service'], self.calls('systemctl'))
            self.assertEqual(app.active_revision(), second)
            self.assertEqual(app.releases(), sorted([revision, second]))

        with self.subTest('redeploying the active revision verifies it without extracting'):
            self.clear_calls()
            result = app.deploy(second)
            self.assertIn(f'Revision {second} is already active; verifying health.', result.stdout)
            self.assertIn(f'DEPLOY SUCCEEDED: {second}', result.stdout)
            self.assertFalse([call for call in self.calls('systemd-run') if 'migrate' in call])
            self.assertFalse([call for call in self.calls('systemctl') if call[1] == 'restart'])

        with self.subTest('cleanup keeps the active release and the two before it'):
            later = [app.release_and_deploy(f'Release {number}')[0] for number in (3, 4)]
            self.assertEqual(app.releases(), sorted([second, *later]))
            self.assertFalse(any(app.path('retired-releases').iterdir()))

    def test_node_runtime_runs_the_shared_node_lts(self):
        app, revision = self.deployed('node')
        unit = app.unit()
        self.assertIn('ExecStart=/opt/node/current/bin/node server.js\n', unit)
        self.assertIn('Environment=NODE_ENV=production\n', unit)
        # V8's JIT writes executable memory.
        self.assertNotIn('MemoryDenyWriteExecute', unit)
        migration = next(call for call in self.calls('systemd-run') if call[-1] == 'scripts/migrate.js')
        self.assertIn('/opt/node/current/bin/node', migration)
        self.assertIn('Environment=NODE_ENV=production', migration)
        self.assertIn(['node', 'scripts/migrate.js'], self.calls('node'))

    def test_an_operators_release_command_takes_a_query_string(self):
        self.deployed('node')

        def run(*words):
            self.clear_calls()
            return subprocess.run([sys.executable, '-I', str(self.host / f'usr/local/lib/{SERVICE}-deploy/'
                                                             'run-release-script'), f'/opt/{SERVICE}/current', *words],
                                  capture_output=True, text=True)

        words = ['scripts/read.js', '/search?tab=for-you&past=20', '?a=1&&b=2']
        result = run(*words)
        self.assertEqual(result.returncode, 0, result.stderr)
        (call,) = self.calls('systemd-run')
        self.assertEqual(call[call.index('--') + 1:], ['/opt/node/current/bin/node', *words])
        for refused in ('', 'a b', 'a\tb', 'a\nb', "a'b", 'a"b', '$HOME', '${HOME}', '%n', 'a\\b', 'a;b', 'a|b', '`a`',
                        'a>b', 'a*'):
            with self.subTest(word=refused):
                result = run('scripts/read.js', '/search?tab=for-you', refused)
                self.assertEqual(result.returncode, 1)
                self.assertIn('The command must list plain words', result.stderr)
                self.assertEqual(self.calls('systemd-run'), [])

    def test_failed_releases_leave_the_active_release(self):
        app, first = self.deployed()

        def deploy_failing(message, migrate_status=0, **faults):
            revision = app.commit(message)
            app.build_release(revision, migrate_status)
            self.update_systemd(**{name: [revision] for name in faults})
            self.clear_calls()
            return revision, app.deploy(revision, check=False)

        with self.subTest('a release that fails its health checks rolls back'):
            _, result = deploy_failing('Break the app', broken=True)
            self.assertIn(f'Activation failed. Rolled back to releases/{first}', result.stdout)
            self.assertIn('DEPLOY FAILED: Remote deployment exited with status 1', result.stderr)
            self.assertEqual(app.active_revision(), first)
            # The candidate is gone, and cleanup never ran.
            self.assertEqual(app.releases(), [first])
            self.assertFalse([call for call in self.calls('ssh') if call[1].startswith('finalize ')])

        with self.subTest('a release that answers its port with something other than HTTP rolls back'):
            _, result = deploy_failing('Serve TLS on the loopback port', garbled=True)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertEqual(app.active_revision(), first)

        with self.subTest('a release that restarts while answering health checks rolls back'):
            _, result = deploy_failing('Crash after starting', crashing=True)
            self.assertIn('A unit stopped or restarted within 15 seconds of starting', result.stdout)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertEqual(app.active_revision(), first)

        with self.subTest('a failed activation command changes nothing'):
            _, result = deploy_failing('Break the migration', migrate_status=3)
            self.assertIn('The release command bin/server migrate exited with status 3', result.stdout)
            self.assertEqual(app.active_revision(), first)
            self.assertEqual(app.releases(), [first])
            self.assertFalse([call for call in self.calls('systemctl') if call[1] == 'restart'])

        with self.subTest('an interrupted extraction does not block a retry'):
            revision = app.commit('Change the app after a reboot')
            app.build_release(revision)
            app.path('releases', revision).mkdir()
            result = app.deploy(revision)
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
            first = revision

        health = f'https://{SERVICE}.example.com/health'
        with self.subTest('a failed public health check skips cleanup'):
            revision = app.commit('Change the app')
            app.build_release(revision)
            self.clear_calls()
            result = app.deploy(revision, check=False, PUBLIC_DOWN='1')
            self.assertIn(f'DEPLOY FAILED: Public health check failed: {health}: '
                          'curl: (22) The requested URL returned error: 502\n', result.stderr)
            self.assertEqual(app.active_revision(), revision)
            self.assertTrue(app.path('releases', revision, '.deployment-pending').exists())
            # An answer is never asked for again.
            self.assertEqual(len(self.calls('curl')), 1)

        with self.subTest('a public health check that never connects fails after a few more requests'):
            self.clear_calls()
            result = app.deploy(revision, check=False, PUBLIC_DROPPED='100')
            self.assertIn(f'DEPLOY FAILED: Public health check failed: {health}: '
                          'curl: (35) Recv failure: Connection reset by peer\n', result.stderr)
            self.assertEqual(len(self.calls('curl')), 6)
            self.assertFalse([call for call in self.calls('ssh') if call[1].startswith('finalize ')])
            self.assertTrue(app.path('releases', revision, '.deployment-pending').exists())

        with self.subTest('a public health check whose connection drops once passes, and cleanup runs'):
            self.clear_calls()
            result = app.deploy(revision, PUBLIC_DROPPED='1')
            self.assertIn(f'{health} gave no answer, so requesting it again in 0 seconds: '
                          'curl: (35) Recv failure: Connection reset by peer\n', result.stdout)
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
            self.assertIn(['ssh', f'finalize {revision}'], self.calls('ssh'))
            self.assertTrue(app.path('releases', revision, '.deployment-success').exists())

        with self.subTest('a rollback restarts units installed by hand before the app adopted the bundle'):
            unit = self.host / f'etc/systemd/system/{SERVICE}-web.service'
            unit.write_text(unit.read_text().partition('\n')[2])
            active = app.active_revision()
            _, result = deploy_failing('Break the app after adopting the bundle', broken=True)
            self.assertIn(f'Rolled back to releases/{active}', result.stdout)
            self.assertNotIn('Generated by', unit.read_text())
            restarts = [call for call in self.calls('systemctl') if call[1] == 'restart']
            self.assertEqual(restarts, [['systemctl', 'restart', f'{SERVICE}-web.service']] * 2)

    def test_first_release_that_fails_health_checks_reports_production_down(self):
        app = self.app()
        revision = app.configure()
        app.install_kit()
        app.build_release(revision)
        self.update_systemd(broken=[revision])
        result = app.deploy(revision, check=False)
        self.assertIn('ACTIVATION FAILED: production is down', result.stdout)
        self.assertIn('DEPLOY FAILED: Activation failed and no healthy release is running, so production is down.',
                      result.stderr)
        # The candidate, whose activation commands ran, stays for recovery.
        self.assertTrue(app.path('releases', revision, '.deployment-pending').exists())
        # Once the cause is fixed on the host, such as a missing secret, rerunning the deployment restarts the
        # release and verifies it.
        state = self.systemd()
        state['broken'] = []
        state['units'][f'{SERVICE}-web.service']['active'] = False
        self.save_systemd(state)
        result = app.deploy(revision)
        self.assertIn('The active release is not healthy; restarting its units.', result.stdout)
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)

    def test_kit_change_needs_installation_and_a_matching_caddy_site(self):
        app, first = self.deployed()
        site = (app.adopter / 'ops/Caddyfile').read_text().replace('reverse_proxy', 'encode gzip\n    reverse_proxy')
        second = app.commit('Compress responses', 'ops/Caddyfile', site)
        app.build_release(second)
        self.clear_calls()
        # The installed kit is the first revision's, so the deployment stops before uploading.
        result = app.deploy(second, check=False)
        self.assertIn(f'From a trusted checkout, run bin/install-deploy-kit root@HOST {second}', result.stderr)
        self.assertEqual(self.uploads(), [])
        # With the kit installed, the host's Caddyfile still has the old site, which deployment never changes.
        app.install_kit(second)
        result = app.deploy(second, check=False)
        self.assertIn(f'HOST CONFIGURATION DRIFT: /etc/caddy/Caddyfile does not match ops/Caddyfile for: '
                      f'{SERVICE}.example.com.', result.stdout)
        self.assertEqual(app.active_revision(), first)
        self.assertEqual(app.releases(), [first])
        # Once the operator copies the site to the host, the retry deploys.
        self.add_caddy_site(site)
        result = app.deploy(second)
        self.assertIn(f'DEPLOY SUCCEEDED: {second}', result.stdout)

    def test_unit_changes_follow_the_release_and_roll_back_with_it(self):
        worker = {'command': ['bin/server', 'work'], 'memoryMax': '64M', 'cpuQuota': '10%'}
        web = {'command': ['bin/server', 'serve'], 'memoryMax': '128M', 'cpuQuota': '50%'}
        app, first = self.deployed(units={'web': web, 'worker': worker})
        worker_unit = self.host / f'etc/systemd/system/{SERVICE}-worker.service'
        self.assertTrue(worker_unit.exists())

        def release(fault=None, migrate_status=0, **settings):
            revision = app.configure(caddy=False, **settings)
            app.install_kit(revision)
            app.build_release(revision, migrate_status)
            self.update_systemd(**({fault: [revision]} if fault else {}))
            self.clear_calls()
            return revision, app.deploy(revision, check=False)

        smaller = {'web': {**web, 'memoryMax': '96M'}}
        with self.subTest('a failed activation command leaves the units alone'):
            _, result = release(migrate_status=3, units=smaller)
            self.assertIn('The release command bin/server migrate exited with status 3', result.stdout)
            self.assertIn('MemoryMax=128M\n', app.unit())
            self.assertTrue(worker_unit.exists())

        with self.subTest("a rollback restores the previous release's units"):
            _, result = release('broken', units=smaller)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertIn('MemoryMax=128M\n', app.unit())
            self.assertTrue(worker_unit.exists())
            self.assertIn(['systemctl', 'enable', f'{SERVICE}-worker.service'], self.calls('systemctl'))
            # The generator isolates the restored unit, which the installed kit's settings no longer name.
            self.assertIn('/opt/trading', self.hidden(f'{SERVICE}-worker.service'))
            self.assertTrue(self.systemd()['units'][f'{SERVICE}-worker.service']['active'])

        with self.subTest('a healthy release removes the units its settings drop'):
            revision, result = release(units=smaller)
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
            self.assertIn('MemoryMax=96M\n', app.unit())
            self.assertFalse(worker_unit.exists())
            self.assertIn(['systemctl', 'stop', f'{SERVICE}-worker.service'], self.calls('systemctl'))

        with self.subTest('a rollback removes the units the failed release added'):
            _, result = release('broken', units={**smaller, 'worker': worker})
            self.assertIn('Rolled back to releases/', result.stdout)
            self.assertFalse(worker_unit.exists())
            self.assertIn(['systemctl', 'disable', '--now', f'{SERVICE}-worker.service'], self.calls('systemctl'))
            self.assertEqual(app.active_revision(), revision)

    def test_deployment_that_disturbs_another_app_fails(self):
        app = self.app()
        revision = app.configure()
        app.install_kit()
        app.build_release(revision)
        self.update_systemd(flapping=['trading'])
        result = app.deploy(revision, check=False)
        self.assertIn("The deployment changed the state of another hosted app's or a shared unit", result.stdout)
        # The deployment log is public, so only a root-only file on the host names the other app.
        self.assertNotIn('trading', result.stdout + result.stderr)
        self.assertIn('trading.service', (self.host / f'var/lib/{SERVICE}-deploy/other-units.txt').read_text())

    def test_installation_creates_every_path_before_the_first_deployment(self):
        # Other apps' units hide only paths that exist when they start, so installation creates all of the app's.
        app = self.app()
        app.configure()
        app.install_kit()
        for path in (f'opt/{SERVICE}/releases', f'etc/{SERVICE}', f'var/lib/{SERVICE}', f'var/lib/{SERVICE}-deploy'):
            self.assertTrue((self.host / path).is_dir(), path)
        self.assertEqual((self.host / f'var/lib/{SERVICE}').stat().st_mode & 0o777, 0o700)

    def test_invalid_settings_never_contact_the_host(self):
        app = self.app()
        app.configure(service='my-app', runtime='python', port=80)
        result = app.install_kit(check=False)
        self.assertIn('INSTALL FAILED: Invalid vps-service settings: ', result.stderr)
        for problem in ('service must be one lowercase word', 'port must be the loopback port number the web unit '
                        'listens on, from 1024 to 65535', 'runtime must be static or node'):
            self.assertIn(problem, result.stderr)
        self.assertEqual(self.calls('ssh'), [])

    def test_the_settings_commands_take_no_query_string(self):
        app = self.app('node')
        for word in ('/search?tab=for-you', 'a&b'):
            with self.subTest(word=word):
                app.configure(units={'web': {'command': ['server.js', word], 'memoryMax': '128M', 'cpuQuota': '50%'}},
                              activation=[['scripts/migrate.js', word]])
                result = app.install_kit(check=False)
                for command in ('units.web.command', 'activation[0]'):
                    self.assertIn(f'{command} must list plain words', result.stderr)
                self.assertEqual(self.calls('ssh'), [])


class ReceiverTests(Fixture):
    """The deploy key's forced command accepts only its protocol and checked archives."""

    def receive(self, command, data=b''):
        receiver = self.host / f'usr/local/sbin/{SERVICE}-receive-release'
        return subprocess.run([sys.executable, '-I', str(receiver)], input=data, capture_output=True,
                              env={'SSH_ORIGINAL_COMMAND': command, 'PATH': '/usr/bin:/bin'})

    def archive(self, revision, *members):
        """Return a gzipped release archive with a REVISION file and the members, as (TarInfo, bytes) pairs."""
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz') as release:
            for info, data in ((tarfile.TarInfo('REVISION'), revision.encode() + b'\n'), *members):
                info.size = len(data)
                release.addfile(info, io.BytesIO(data))
        return stream.getvalue()

    def test_receiver_refuses_other_commands_and_unsafe_archives(self):
        app = self.app()
        revision = app.configure()
        app.install_kit()
        refused = self.receive('sh -c id')
        self.assertEqual(refused.returncode, 1)
        self.assertIn(b'Refused: the deploy key accepts only status', refused.stderr)
        setuid = tarfile.TarInfo('bin/server')
        setuid.mode = 0o4755
        escaping = tarfile.TarInfo('data')
        escaping.type, escaping.linkname = tarfile.SYMTYPE, '/etc'
        outside = tarfile.TarInfo('../outside')
        for member, problem in ((setuid, b'is setuid, setgid, sticky, or world-writable'),
                                (escaping, b'has an empty, absolute, or overlong target'),
                                (outside, b'points outside the release')):
            data = self.archive(revision, (member, b'x'))
            result = self.receive(f'upload {revision} {hashlib.sha256(data).hexdigest()}', data)
            self.assertEqual(result.returncode, 1, member.name)
            self.assertIn(problem, result.stderr)
        mismatched = self.archive('b' * 40)
        result = self.receive(f'upload {revision} {hashlib.sha256(mismatched).hexdigest()}', mismatched)
        self.assertIn(f'Release archive REVISION does not match {revision}'.encode(), result.stderr)
        self.assertFalse((self.host / f'var/lib/{SERVICE}-deploy/release.tar.gz').exists())
        self.assertIsNone(json.loads(self.receive('status').stdout)['active'])

    def test_packaged_release_passes_the_receiver(self):
        app = self.app()
        revision = app.configure()
        app.install_kit()
        build = self.base / 'build'
        executable(build / 'bin/server', 'exit 0\n', shebang='/bin/sh')
        (build / 'bin/server').chmod(0o700)
        (build / 'node_modules/a').mkdir(parents=True)
        (build / 'node_modules/a/LICENSE').write_text('MIT\n')
        (build / 'node_modules/b').mkdir()
        # pnpm hard-links identical files, and a build can leave files only their owner reads.
        os.link(build / 'node_modules/a/LICENSE', build / 'node_modules/b/LICENSE')
        (build / 'node_modules/a/LICENSE').chmod(0o600)
        (build / 'current').symlink_to('bin')
        archive = Path(app.run_tool('package-release', str(build), revision).stdout.strip())
        with tarfile.open(archive) as release:
            members = {member.name: member for member in release.getmembers()}
        self.assertEqual({name: (member.type, member.mode, member.uid) for name, member in members.items()}, {
            'REVISION': (tarfile.REGTYPE, 0o644, 0), 'bin': (tarfile.DIRTYPE, 0o755, 0),
            'bin/server': (tarfile.REGTYPE, 0o755, 0), 'current': (tarfile.SYMTYPE, 0o755, 0),
            'node_modules': (tarfile.DIRTYPE, 0o755, 0), 'node_modules/a': (tarfile.DIRTYPE, 0o755, 0),
            'node_modules/a/LICENSE': (tarfile.REGTYPE, 0o644, 0), 'node_modules/b': (tarfile.DIRTYPE, 0o755, 0),
            'node_modules/b/LICENSE': (tarfile.REGTYPE, 0o644, 0)})
        data = archive.read_bytes()
        result = self.receive(f'upload {revision} {hashlib.sha256(data).hexdigest()}', data)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
