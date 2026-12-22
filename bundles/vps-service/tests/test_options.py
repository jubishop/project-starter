"""Deploy a fixture adopter that uses the bundle's optional settings and brings host files of its own.

The app stands in for Screenr: a Node web unit with a cache that outlives releases, a worker whose restarts back off,
and its own PostgreSQL server, whose unit, settings, and daily check it keeps in ops/host/. The last test compares the
units of an app that uses none of it, Groceries, with those of the release before the optional settings. See
_vps_fixture.py.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from _vps_fixture import SERVICE, Fixture

DATABASE = f'''[Unit]
Description=The app's PostgreSQL server
OnFailure={SERVICE}-alert@%n.service

[Service]
Type=notify
User={SERVICE}-db
ExecStart=/usr/lib/postgresql/18/bin/postgres -D /var/lib/{SERVICE}/postgres

[Install]
WantedBy=multi-user.target
'''
CHECK = f'''[Unit]
Description=The app's daily check
OnFailure={SERVICE}-alert@%n.service

[Service]
Type=oneshot
User={SERVICE}-db
ExecStart=/usr/bin/python3 -I /usr/local/lib/{SERVICE}-deploy/check.py
# vps-service: sandbox

[X-Alert]
Subject=daily check failed
Summary=The daily check found a problem.
Summary=Its journal names it.
'''
TIMER = '''[Unit]
Description=The app's daily check

[Timer]
OnCalendar=daily

[Install]
WantedBy=timers.target
'''
POSTGRESQL = "# The app's server only.\nport = 5439\nshared_buffers = '32MB'\n"
HOST_FILES = {f'{SERVICE}-db.service': DATABASE, f'{SERVICE}-daily-check.service': CHECK,
              f'{SERVICE}-daily-check.timer': TIMER, 'postgresql.conf': POSTGRESQL,
              'check.py': 'raise SystemExit("the check found a problem")\n'}
CONF = f'/var/lib/{SERVICE}/postgres/postgresql.conf'
STATUS = f'/var/lib/{SERVICE}-updates/status.json'
PAGES = {'/session': 'null', '/privacy': '<a href="mailto:owner@example.com">owner@example.com</a>'}
WEB = {'command': ['server.js'], 'memoryMax': '384M', 'cpuQuota': '100%', 'memoryHigh': '320M',
       'environment': {'HOSTNAME': '127.0.0.1'}, 'successExitStatus': [143], 'logMemoryPeak': True,
       'writable': ['.next/cache'], 'cache': {'images': '.next/cache/images'}}
WORKER = {'command': ['worker.js'], 'memoryMax': '128M', 'cpuQuota': '15%',
          'restartBackoff': {'steps': 6, 'maxDelay': '5min'}}
OPTIONS = {
    'units': {'web': WEB, 'worker': WORKER}, 'requires': [f'{SERVICE}-db.service'], 'stateDirectory': False,
    'healthChecks': [{'path': '/session', 'equals': 'null'},
                     {'path': '/privacy', 'contains': 'href="mailto:', 'excludes': '__cf_email__'}],
    'postgresqlConf': CONF, 'statusFiles': {'updates-status': STATUS},
    'backup': {'postgresql': {'database': SERVICE, 'user': f'{SERVICE}-db', 'role': SERVICE,
                              'socket': f'/run/{SERVICE}-db', 'port': 5439, 'version': 18,
                              'unit': f'{SERVICE}-db.service'}, 'warnAbove': '1G'},
}
BACKUP_ENVIRONMENT = '''RESTIC_REPOSITORY=s3:https://account.r2.cloudflarestorage.com/backups
RESTIC_PASSWORD=password
AWS_ACCESS_KEY_ID=access
AWS_SECRET_ACCESS_KEY=secret
EMAIL_FROM=app@example.com
RESEND_API_KEY=resend
BACKUP_ALERT_TO=owner@example.com
'''


class OptionTests(Fixture):
    def write_pages(self, name='pages.json', pages=PAGES):
        (self.state / name).write_text(json.dumps(pages))

    def write_conf(self, text):
        path = self.host / CONF.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    @staticmethod
    def write_host_files(app, files):
        """Make ops/host hold just these files, by path, leaving out one whose text is None."""
        shutil.rmtree(app.adopter / 'ops/host', ignore_errors=True)
        for name, text in files.items():
            if text is not None:
                path = app.adopter / 'ops/host' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)

    def configured(self, files=HOST_FILES, **changes):
        """Return an app that uses the options, with its database server running on the host."""
        app = self.app('node')
        self.write_host_files(app, files)
        app.configure(**{**OPTIONS, **changes})
        self.write_pages()
        self.write_conf(f"port = 5432\n{POSTGRESQL}")
        self.set_active(f'{SERVICE}-db.service')
        return app

    def set_active(self, unit, active=True):
        state = self.systemd()
        state['units'][unit] = {'active': active, 'restarts': 0, 'since': 1}
        self.save_systemd(state)

    def deployed_app(self):
        app = self.configured()
        app.install_kit()
        (self.host / f'etc/{SERVICE}/backup.env').write_text(BACKUP_ENVIRONMENT)
        revision, result = app.release_and_deploy()
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
        return app, revision

    def release_kit(self, app, revision, fault=None):
        """Install a revision's kit and deploy its release, which has the fault, such as misrendered pages."""
        app.install_kit(revision)
        app.build_release(revision)
        self.update_systemd(**({fault: [revision]} if fault else {}))
        self.clear_calls()
        return app.deploy(revision, check=False)

    def installed(self, name):
        return (self.host / 'etc/systemd/system' / name).read_text()

    def restarted(self):
        return {name for call in self.calls('systemctl') if call[1] in ('restart', 'stop') for name in call[2:]}

    def test_units_carry_the_options_and_activation_prepares_the_release(self):
        app, revision = self.deployed_app()
        web, worker, current = app.unit(), app.unit('worker'), f'/opt/{SERVICE}/current'
        for line in ('MemoryHigh=320M', 'SuccessExitStatus=143', 'Environment=HOSTNAME=127.0.0.1',
                     'ExecStopPost=-/usr/bin/systemctl show %n --property=MemoryPeak',
                     f'ReadWritePaths={current}/.next/cache', f'CacheDirectory={SERVICE}/images',
                     'CacheDirectoryMode=0700',
                     f'BindPaths=/var/cache/{SERVICE}/images:{current}/.next/cache/images'):
            self.assertIn(line + '\n', web)
            self.assertNotIn(line + '\n', worker)
        for line in ('RestartSteps=6', 'RestartMaxDelaySec=5min'):
            self.assertIn(line + '\n', worker)
            self.assertNotIn(line + '\n', web)
        for unit in (web, worker):
            self.assertIn(f'After={SERVICE}-db.service\nRequires={SERVICE}-db.service\n', unit)
            # systemd would give the database server's files, in /var/lib/SERVICE, to the app's user.
            self.assertNotIn('StateDirectory', unit)
        migration = next(call for call in self.calls('systemd-run') if call[-1] == 'scripts/migrate.js')
        self.assertFalse([word for word in migration if word.startswith('StateDirectory')])
        # The new release has the directories its web unit writes and mounts its cache at, which the app's user owns.
        release = self.host / f'opt/{SERVICE}/releases/{revision}'
        self.assertEqual(self.calls('install'), [
            ['install', '-d', '-m', '0755', '-o', SERVICE, '-g', SERVICE, str(release / name)]
            for name in ('.next/cache', '.next/cache/images')])
        self.assertTrue((self.host / f'var/cache/{SERVICE}').is_dir())

    def test_a_release_with_a_link_where_units_write_never_activates(self):
        app, first = self.deployed_app()
        revision = app.commit('Link the cache elsewhere')
        directory = self.base / 'build' / SERVICE / revision / '.next'
        directory.mkdir(parents=True)
        (directory / 'cache').symlink_to('../scripts')
        app.build_release(revision)
        self.clear_calls()
        result = app.deploy(revision, check=False)
        self.assertIn('The release has a link at or above .next/cache, which its units write.', result.stdout)
        self.assertEqual((self.calls('install'), self.restarted(), app.active_revision()), ([], set(), first))

    def test_app_units_are_installed_isolated_and_retired_but_never_restarted(self):
        app, first = self.deployed_app()
        with self.subTest('the check runs in the sandbox, hiding other apps, and its timer starts'):
            check = self.installed(f'{SERVICE}-daily-check.service')
            self.assertTrue(check.startswith('# Generated by the vps-service deploy kit from ops/host/'))
            for line in ('ProtectSystem=strict', 'MemoryDenyWriteExecute=true',
                         f'AssertPathExists=/run/systemd/generator/{SERVICE}-daily-check.service.d/50-isolation.conf'):
                self.assertIn(line + '\n', check)
            self.assertIn('/opt/trading', self.hidden(f'{SERVICE}-daily-check.service'))
            self.assertIn(['systemctl', 'enable', '--now', f'{SERVICE}-daily-check.timer'], self.calls('systemctl'))
        with self.subTest('the server keeps its own settings, and deployment leaves it running'):
            self.assertEqual(self.installed(f'{SERVICE}-db.service').partition('\n')[2], DATABASE)
            self.assertIsNone(self.isolation(f'{SERVICE}-db.service'))
            self.assertNotIn(f'{SERVICE}-db.service', self.restarted())
        with self.subTest("a failure's alert has the unit's own words"):
            subprocess.run([str(self.host / 'usr/bin/systemctl'), 'start', f'{SERVICE}-daily-check.service'],
                           capture_output=True)
            email = json.loads((self.state / 'http.jsonl').read_text().splitlines()[-1])['body']
            self.assertEqual(email['subject'], 'Groceries alert: daily check failed')
            self.assertIn('The daily check found a problem. Its journal names it.\n', email['text'])
            self.assertIn(f'rerun it: systemctl start {SERVICE}-daily-check.service', email['text'])

        with self.subTest('a rollback restores the units and leaves the server running'):
            app.commit('Change the server', f'ops/host/{SERVICE}-db.service',
                       DATABASE.replace('Type=notify', 'Type=notify\nTimeoutStopSec=120'))
            (app.adopter / f'ops/host/{SERVICE}-daily-check.timer').unlink()
            result = self.release_kit(app, app.commit('Drop the check\'s timer'), 'misrendered')
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertNotIn('TimeoutStopSec', self.installed(f'{SERVICE}-db.service'))
            self.assertEqual(self.installed(f'{SERVICE}-daily-check.timer').partition('\n')[2], TIMER)
            self.assertNotIn(f'{SERVICE}-db.service', self.restarted())
        with self.subTest('a healthy release installs the change and removes the dropped timer'):
            revision = app.commit('Change the app')
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', self.release_kit(app, revision).stdout)
            self.assertIn('TimeoutStopSec=120\n', self.installed(f'{SERVICE}-db.service'))
            self.assertFalse((self.host / f'etc/systemd/system/{SERVICE}-daily-check.timer').exists())
            self.assertEqual(self.restarted(), {f'{SERVICE}-web.service', f'{SERVICE}-worker.service',
                                                f'{SERVICE}-daily-check.timer'})

    def test_a_rollback_leaves_a_server_installed_by_hand_running(self):
        # As on an app's first deployment with the bundle, when its units were all installed by hand.
        app, first = self.deployed_app()
        for name in ('db', 'web', 'worker'):
            unit = self.host / f'etc/systemd/system/{SERVICE}-{name}.service'
            unit.write_text(unit.read_text().partition('\n')[2])
        revision = app.commit('Break the app')
        app.build_release(revision)
        self.update_systemd(broken=[revision])
        self.clear_calls()
        result = app.deploy(revision, check=False)
        self.assertIn(f'Rolled back to releases/{first}', result.stdout)
        self.assertEqual(self.restarted(), {f'{SERVICE}-web.service', f'{SERVICE}-worker.service'})

    def test_a_rollback_puts_back_a_unit_that_the_release_took_out_of_the_sandbox(self):
        app, first = self.deployed_app()
        check = f'{SERVICE}-daily-check.service'
        isolation = self.isolation(check)
        revision = app.commit('Run the check unsandboxed', f'ops/host/{check}',
                              CHECK.replace('# vps-service: sandbox\n', ''))
        self.assertIn(f'Rolled back to releases/{first}', self.release_kit(app, revision, 'misrendered').stdout)
        # The restored unit asserts its drop-in, so it couldn't start without one, though the newer kit's needs none.
        self.assertIn(f'AssertPathExists=/run/systemd/generator/{check}.d/50-isolation.conf\n', self.installed(check))
        self.assertEqual(self.isolation(check), isolation)
        revision = app.commit('Change the app')
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', self.release_kit(app, revision).stdout)
        self.assertIsNone(self.isolation(check))
        with self.subTest('and a rollback of the release that puts it back leaves it with no isolation'):
            broken = app.commit('Sandbox the check', f'ops/host/{check}', CHECK)
            self.assertIn(f'Rolled back to releases/{revision}', self.release_kit(app, broken, 'misrendered').stdout)
            self.assertNotIn('AssertPathExists', self.installed(check))
            self.assertIsNone(self.isolation(check))

    def app_with_a_watcher(self):
        """Return a deployed app with a running service of its own in ops/host/, its first release, and the unit."""
        watcher = f'{SERVICE}-watcher.service'
        app = self.configured({**HOST_FILES, watcher: DATABASE})
        app.install_kit()
        (self.host / f'etc/{SERVICE}/backup.env').write_text(BACKUP_ENVIRONMENT)
        first, _ = app.release_and_deploy()
        self.set_active(watcher)
        return app, first, watcher

    def test_a_rollback_starts_a_running_service_that_the_release_dropped(self):
        app, first, watcher = self.app_with_a_watcher()
        (app.adopter / 'ops/host' / watcher).unlink()
        result = self.release_kit(app, app.commit('Drop the watcher'), 'misrendered')
        self.assertIn(watcher, self.restarted())
        self.assertTrue(self.systemd()['units'][watcher]['active'])
        self.assertIn(f'Rolled back to releases/{first}', result.stdout)

    def test_a_rollback_restarts_a_running_service_that_the_release_moved_to_the_settings(self):
        app, first, watcher = self.app_with_a_watcher()
        (app.adopter / 'ops/host' / watcher).unlink()
        revision = app.configure(caddy=False, **{**OPTIONS, 'units': {**OPTIONS['units'], 'watcher': WORKER}})
        self.assertIn(f'Rolled back to releases/{first}', self.release_kit(app, revision, 'misrendered').stdout)
        self.assertEqual(self.installed(watcher).partition('\n')[2], DATABASE)
        # It ran the failed release, so it must start again with its own unit.
        self.assertEqual([call[1] for call in self.calls('systemctl') if watcher in call
                          and call[1] in ('restart', 'stop', 'start')], ['restart', 'stop', 'start'])

    def test_a_backup_unit_of_the_apps_own_runs_before_each_deployment(self):
        backup = f'{SERVICE}-backup.service'
        unit = f'[Service]\nType=oneshot\nExecStart=/usr/bin/python3 -I /usr/local/lib/{SERVICE}-deploy/check.py\n'
        app = self.configured({**HOST_FILES, backup: unit, 'check.py': ''}, backup=False)
        app.install_kit()
        app.release_and_deploy()
        self.clear_calls()
        app.release_and_deploy('Change the app')
        self.assertIn(['systemctl', 'start', backup], self.calls('systemctl'))
        with self.subTest('until a release drops it, whose kit no longer has the script it runs'):
            for name in (backup, 'check.py'):
                (app.adopter / 'ops/host' / name).unlink()
            revision = app.commit('Drop the backup')
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', self.release_kit(app, revision).stdout)
            self.assertNotIn(['systemctl', 'start', backup], self.calls('systemctl'))
            self.assertFalse((self.host / 'etc/systemd/system' / backup).exists())

    def test_health_checks_read_the_pages_on_the_host_and_in_public(self):
        app, first = self.deployed_app()
        urls = [call[-1] for call in self.calls('curl')]
        self.assertEqual(urls, [f'https://{SERVICE}.example.com{path}' for path in ('/health', '/session', '/privacy')])
        with self.subTest('a release whose page has the wrong text rolls back'):
            revision = app.commit('Break the session page')
            app.build_release(revision)
            self.update_systemd(misrendered=[revision])
            result = app.deploy(revision, check=False)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
        self.write_pages(pages={**PAGES, '/moved': PAGES['/privacy']})
        for path in ('/privacy', '/health'):
            with self.subTest('and so does one that redirects a page to one with the right text', path=path):
                revision = app.commit(f'Move {path}')
                app.build_release(revision)
                self.update_systemd(redirecting={revision: {path: '/moved'}})
                result = app.deploy(revision, check=False)
                self.assertIn(f'Rolled back to releases/{first}', result.stdout)
                self.assertEqual(app.active_revision(), first)
        with self.subTest('a page that only the public route changes fails the deployment'):
            self.write_pages('public-pages.json', {'/privacy': '<a href="mailto:x"></a><a class="__cf_email__"></a>'})
            _, result = app.release_and_deploy('Change the app', check=False)
            self.assertIn(f'DEPLOY FAILED: Public health check failed: https://{SERVICE}.example.com/privacy contains '
                          "'__cf_email__'.", result.stderr)
        with self.subTest('and so does one that it redirects, whose empty body lacks any text that a check excludes'):
            self.write_pages('public-redirects.json', ['/privacy'])
            checks = [{'path': '/privacy', 'excludes': '__cf_email__'}]
            result = self.release_kit(app, app.configure(caddy=False, **{**OPTIONS, 'healthChecks': checks}))
            self.assertIn(f'DEPLOY FAILED: Public health check failed: https://{SERVICE}.example.com/privacy answered '
                          '308.', result.stderr)
        with self.subTest('and so does a health path that it redirects'):
            self.write_pages('public-pages.json', {})
            self.write_pages('public-redirects.json', ['/health'])
            _, result = app.release_and_deploy('Change the app again', check=False)
            self.assertIn(f'DEPLOY FAILED: Public health check failed: https://{SERVICE}.example.com/health answered '
                          '308.', result.stderr)

    def test_a_rollback_requires_the_pages_that_the_previous_release_had_right(self):
        app, first = self.deployed_app()
        checks = [*OPTIONS['healthChecks'], {'path': '/about', 'contains': 'About us'}]
        revision = app.configure(caddy=False, **{**OPTIONS, 'healthChecks': checks})
        with self.subTest('so a page that only the new release checks leaves the previous one healthy'):
            result = self.release_kit(app, revision)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertIn('Not required of it, since it failed them before the deployment: /about.', result.stdout)
        with self.subTest('but one that the failed release broke for good means production is down'):
            broken = app.commit('Break the pages for good')
            result = self.release_kit(app, broken, 'spoiling')
            self.assertIn(f'ROLLBACK FAILED: production is down. releases/{first} did not pass', result.stdout)
            self.assertIn('no healthy release is running, so production is down.', result.stderr)

    def test_deployment_refuses_a_stopped_server_or_drifted_settings(self):
        app, first = self.deployed_app()
        revision = app.commit('Change the app')
        app.build_release(revision)
        self.write_conf('port = 5439\nshared_buffers = 64MB\nssl = on # secret-value\n')
        result = app.deploy(revision, check=False)
        self.assertIn(f'HOST CONFIGURATION DRIFT: {CONF} does not match ops/host/postgresql.conf for: shared_buffers.',
                      result.stdout)
        # The deployment log is public, so it never quotes the host's values.
        self.assertNotIn('64MB', result.stdout + result.stderr)
        self.write_conf(POSTGRESQL)
        self.set_active(f'{SERVICE}-db.service', active=False)
        self.clear_calls()
        result = app.deploy(revision, check=False)
        self.assertIn(f"{SERVICE}-db.service, which the app's units require, is not active.", result.stdout)
        self.assertEqual(self.restarted(), set())
        self.assertEqual(app.active_revision(), first)

    def test_receiver_prints_only_status_files_that_root_writes(self):
        app = self.configured()
        app.install_kit()

        def receive(command):
            return subprocess.run([sys.executable, '-I', str(self.host / f'usr/local/sbin/{SERVICE}-receive-release')],
                                  env={'SSH_ORIGINAL_COMMAND': command, 'PATH': '/usr/bin:/bin'}, capture_output=True,
                                  text=True)

        path = self.host / STATUS.lstrip('/')
        self.assertIn(f'{STATUS} does not exist yet.', receive('updates-status').stderr)
        path.parent.mkdir()
        path.write_text('{"result": "current"}\n')
        self.assertEqual(receive('updates-status').stdout, '{"result": "current"}\n')
        refused = receive('updates-status extra')
        self.assertEqual((refused.returncode, refused.stdout), (1, ''))
        self.assertIn('discard, updates-status, and finalize REVISION.', refused.stderr)
        path.unlink()
        path.symlink_to(self.host / f'etc/{SERVICE}/app.env')
        self.assertEqual(receive('updates-status').returncode, 1)
        path.unlink()
        path.write_text('{}\n')
        path.parent.chmod(0o777)
        self.assertIn('must be a directory that only root writes.', receive('updates-status').stderr)

    def test_unusable_options_and_host_files_never_contact_the_host(self):
        cases = {
            'the bundle has no setting named statedirectory': {'changes': {'statedirectory': False}},
            "stateDirectory can't be false with a SQLite backup": {'changes': {'backup': {
                'sqlite': f'/var/lib/{SERVICE}/app.sqlite3', 'warnAbove': '1G'}}},
            "requires must list services other than the app's units": {'changes': {
                'requires': [f'{SERVICE}-worker.service']}},
            'units.web.cache must map one-word names to directories in the release': {'changes': {'units': {
                'web': {**WEB, 'cache': {'images': '../images'}}, 'worker': WORKER}}},
            'healthChecks[0] must hold a path and equals, contains, or excludes': {'changes': {
                'healthChecks': [{'path': '/login'}]}},
            "statusFiles must map commands other than the receiver's own": {'changes': {
                'statusFiles': {'updates-status': f'/etc/{SERVICE}/app.env'}}},
            'the postgresqlConf setting and ops/host/postgresql.conf need each other': {'files': {
                **HOST_FILES, 'postgresql.conf': None}},
            f'{SERVICE}-web.service must be a unit of the app\'s own': {'files': {f'{SERVICE}-web.service': DATABASE}},
            'trading.service must be a unit of the app\'s own': {'files': {'trading.service': DATABASE}},
            f'{SERVICE}-daily-check.service: "# vps-service: sandbox" goes in [Service]': {'files': {
                f'{SERVICE}-daily-check.service': '# vps-service: sandbox\n' + CHECK}},
            "plain names that the deploy kit doesn't use: ops/host/host-job, ops/host/more/notes.txt.": {'files': {
                'host-job': 'x\n', 'more/notes.txt': 'x\n'}},
        }
        app = self.configured()
        for problem, case in cases.items():
            with self.subTest(problem):
                self.write_host_files(app, {**HOST_FILES, **case.get('files', {})})
                app.configure(caddy=False, **{**OPTIONS, **case.get('changes', {})})
                result = app.install_kit(check=False)
                self.assertIn('INSTALL FAILED: ', result.stderr)
                self.assertIn(problem, result.stderr)
        self.assertEqual(self.calls('ssh'), [])


class UnchangedUnitTests(unittest.TestCase):
    def test_an_app_without_the_options_keeps_its_units(self):
        """groceries-units.txt holds the units that Project Starter 4.22.0, the release before the options, rendered
        from Groceries' settings. Update it only with a deliberate change to every adopter's units."""
        settings = {
            'service': 'groceries', 'user': 'groceries', 'repository': 'jubishop/groceries',
            'publicUrl': 'https://groceries.jubishop.com', 'port': 3090, 'healthPath': '/health', 'runtime': 'static',
            'units': {'web': {'command': ['groceries-server'], 'memoryMax': '128M', 'cpuQuota': '50%',
                              'environment': {'GROCERIES_DATA_DIRECTORY': '/var/lib/groceries'}}},
            'activation': [], 'journal': {'namespace': 'groceries', 'retention': '30day', 'maxUse': '64M'},
            'backup': {'sqlite': '/var/lib/groceries/groceries.sqlite', 'files': ['/var/lib/groceries/photos'],
                       'verifyQuery': 'SELECT count(*) FROM metadata', 'warnAbove': '1G'}}
        source = Path(__file__).resolve().parents[1] / 'files/ops/vps-service'
        script = ('import json, sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1])\n'
                  'import _vps_kit as kit; settings = kit.check_settings(json.load(sys.stdin))\n'
                  'units = {**kit.render_units(settings), kit.journald_name(settings): kit.render_journald(settings)}\n'
                  'print("\\n".join(f"=== {name}\\n{text}" for name, text in sorted(units.items())), end="")')
        rendered = subprocess.run([sys.executable, '-I', '-c', script, str(source)], input=json.dumps(settings),
                                  capture_output=True, text=True, check=True).stdout
        self.assertEqual(rendered, (Path(__file__).parent / 'groceries-units.txt').read_text())


if __name__ == '__main__':
    unittest.main()
