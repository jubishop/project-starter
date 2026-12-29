"""Back up a fixture adopter's SQLite database and data files, or its PostgreSQL database, and alert on failures.

Each journey deploys an app whose settings enable backups to a fake host, then starts its generated units through fake
systemctl, which runs a oneshot unit's ExecStart= with its EnvironmentFile= and, when it fails, its OnFailure= alert
unit, as systemd would. Fake restic keeps a repository in the fixture's state, fake PostgreSQL tools stand in for the
server, and the host's fake python3 answers Resend and R2. See _vps_fixture.py.
"""
import contextlib
import json
import sqlite3
import subprocess
import time
import unittest

from _vps_fixture import SERVICE, Fixture

SQLITE = {'sqlite': f'/var/lib/{SERVICE}/{SERVICE}.sqlite3', 'files': [f'/var/lib/{SERVICE}/photos'],
          'verifyQuery': 'SELECT count(*) FROM items', 'warnAbove': '1G'}
POSTGRESQL = {'postgresql': {'database': SERVICE, 'user': f'{SERVICE}-db', 'role': SERVICE,
                             'socket': f'/run/{SERVICE}-db', 'port': 5439, 'version': 18,
                             'unit': f'{SERVICE}-db.service'},
              'verifyQuery': 'SELECT count(*) FROM profile', 'warnAbove': '1G'}
BACKUP_ENVIRONMENT = f'''# Root-only, as docs/vps-service/README.md#backups describes.
RESTIC_REPOSITORY=s3:https://account.r2.cloudflarestorage.com/{SERVICE}-backups
RESTIC_PASSWORD=fixture-restic-password
AWS_ACCESS_KEY_ID=fixture-access-key
AWS_SECRET_ACCESS_KEY=fixture-secret-key
EMAIL_FROM="Groceries <{SERVICE}@example.com>"
RESEND_API_KEY=fixture-resend-key
BACKUP_ALERT_TO=owner@example.com
'''
SECRETS = ('fixture-restic-password', 'fixture-access-key', 'fixture-secret-key', 'fixture-resend-key')
RESEND = 'https://api.resend.com/emails'


class BackupTests(Fixture):
    def backed_up(self, backup, runtime='static'):
        """Deploy an app whose settings enable backups, with its backup settings on the host, and return it."""
        app = self.app(runtime)
        app.configure(backup=backup)
        app.install_kit()
        self.write_backup_environment(BACKUP_ENVIRONMENT)
        revision, result = app.release_and_deploy()
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
        return app

    def write_backup_environment(self, text):
        (self.host / f'etc/{SERVICE}/backup.env').write_text(text)

    def start(self, unit, succeeds=True):
        """Start a unit as an operator or its timer would; return its log."""
        log = self.state / 'units' / f'{unit}.log'
        before = len(log.read_text()) if log.exists() else 0
        result = subprocess.run([str(self.host / 'usr/bin/systemctl'), 'start', unit], capture_output=True)
        output = log.read_text()[before:] if log.exists() else ''
        self.assertEqual(result.returncode, 0 if succeeds else 1, output)
        for secret in SECRETS:
            self.assertNotIn(secret, output)
        return output

    def email_requests(self):
        path = self.state / 'http.jsonl'
        requests = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [request for request in requests if request['url'] == RESEND]

    def emails(self):
        return [request['body'] for request in self.email_requests()]

    def snapshots(self):
        return json.loads((self.state / 'restic/snapshots.json').read_text())

    def stored(self, path, snapshot=-1):
        return self.state / 'restic' / self.snapshots()[snapshot]['id'] / path.lstrip('/')

    @staticmethod
    def corrupt(path):
        """Change the first item in the table's page, so the index no longer matches it, which only SQLite's
        integrity check finds: queries, verifyQuery's count included, still succeed."""
        data = path.read_bytes()
        path.write_bytes(data[:4096] + data[4096:8192].replace(b'apples', b'applez', 1) + data[8192:])

    def write_database(self, *items):
        """Write the app's SQLite database in WAL mode, leaving the last item only in its write-ahead log."""
        path = self.host / SQLITE['sqlite'].lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(path)
        self.addCleanup(database.close)
        database.execute('PRAGMA journal_mode=WAL')
        database.execute('PRAGMA wal_autocheckpoint=0')
        database.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)')
        database.execute('CREATE INDEX items_name ON items (name)')
        database.executemany('INSERT INTO items (name) VALUES (?)', [(item,) for item in items])
        database.commit()
        return database

    def test_sqlite_backup_restores_and_its_check_fails_on_a_corrupted_snapshot(self):
        app = self.backed_up(SQLITE)
        unit = (self.host / f'etc/systemd/system/{SERVICE}-backup.service').read_text()
        for line in (f'User={SERVICE}', f'EnvironmentFile=/etc/{SERVICE}/backup.env',
                     f'ExecStart=/usr/bin/python3 -I /usr/local/lib/{SERVICE}-deploy/host-job backup',
                     f'StateDirectory={SERVICE} {SERVICE}-backup', 'TimeoutStartSec=15min',
                     f'OnFailure={SERVICE}-alert@%n.service', f'LogNamespace={SERVICE}', 'ProtectSystem=strict',
                     'CapabilityBoundingSet=', 'MemoryDenyWriteExecute=true',
                     f'AssertPathExists=/run/systemd/generator/{SERVICE}-backup.service.d/50-isolation.conf'):
            self.assertIn(line + '\n', unit)
        self.assertIn(f'OnFailure={SERVICE}-alert@%n.service\n', app.unit())
        self.assertIn(f'StateDirectory={SERVICE}-backup\n', app.unit('restore-check'))
        self.assertIn('OnCalendar=*-*-* 12:00:00 UTC\n',
                      (self.host / f'etc/systemd/system/{SERVICE}-backup.timer').read_text())
        self.assertIn(['systemctl', 'enable', '--now', f'{SERVICE}-restore-check.timer'], self.calls('systemctl'))
        # Every job and the alert template hide the other apps, as the app's units do.
        for job in ('backup', 'restore-check', 'backup-age', 'backup-size', 'alert@'):
            self.assertIn('/opt/trading', self.hidden(f'{SERVICE}-{job}.service'))
        self.assertIsNone(self.isolation(f'{SERVICE}-backup.timer'))
        # Installation provisioned the backup directory and settings file.
        self.assertTrue((self.host / f'var/lib/{SERVICE}-backup').is_dir())
        self.assertEqual((self.host / f'etc/{SERVICE}/backup.env').stat().st_mode & 0o777, 0o600)

        database = self.write_database('apples', 'bread')
        photo = self.host / SQLITE['files'][0].lstrip('/') / 'apples.jpg'
        photo.parent.mkdir()
        photo.write_bytes(b'photo')
        output = self.start(f'{SERVICE}-backup.service')
        self.assertIn('Backed up the sqlite database and data files', output)
        snapshot = self.snapshots()[-1]
        self.assertEqual(snapshot['paths'], [f'/var/lib/{SERVICE}-backup/database.sqlite3', *SQLITE['files']])
        self.assertEqual(snapshot['tags'], [SERVICE])
        # The snapshot holds the committed rows still in the write-ahead log, as one file.
        with contextlib.closing(sqlite3.connect(self.stored(snapshot['paths'][0]))) as copy:
            self.assertEqual(copy.execute('SELECT name FROM items ORDER BY id').fetchall(), [('apples',), ('bread',)])
            self.assertEqual(copy.execute('PRAGMA journal_mode').fetchone(), ('delete',))
        self.assertEqual(self.stored(f'{SQLITE["files"][0]}/apples.jpg').read_bytes(), b'photo')
        self.assertIn(['restic', 'forget', '--retry-lock', '2m', '--tag', SERVICE, '--group-by', 'tags',
                       '--keep-daily', '7', '--keep-weekly', '4', '--prune'], self.calls('restic'))
        # No plaintext copy stays behind.
        self.assertEqual([path.name for path in (self.host / f'var/lib/{SERVICE}-backup').iterdir()], [])

        with self.subTest('the restore check restores the newest snapshot and checks it'):
            output = self.start(f'{SERVICE}-restore-check.service')
            self.assertIn('passed SQLite\'s integrity check', output)
            self.assertIn('backup.verifyQuery returned 2.', output)
            self.assertIn(['restic', 'check', '--retry-lock', '3m', '--read-data'], self.calls('restic'))

        with self.subTest('the restore check fails on a corrupted snapshot and alerts'):
            self.corrupt(self.stored(snapshot['paths'][0]))
            output = self.start(f'{SERVICE}-restore-check.service', succeeds=False)
            self.assertIn('The SQLite integrity check failed: row 1 missing from index items_name', output)
            [email] = self.emails()
            self.assertEqual(email['subject'], 'Groceries alert: weekly restore check failed')
            self.assertEqual(email['to'], ['owner@example.com'])
            self.assertIn(f'journalctl --namespace=+{SERVICE} -u {SERVICE}-restore-check.service', email['text'])
            self.assertIn(f'https://github.com/example/{SERVICE}/blob/main/docs/vps-service/README.md#backups',
                          email['text'])
            self.assertEqual([path.name for path in (self.host / f'var/lib/{SERVICE}-backup').iterdir()], [])

        with self.subTest('a corrupt live database fails before replacing a good backup'):
            # Closing the last connection moves the write-ahead log into the database.
            database.close()
            self.corrupt(self.host / SQLITE['sqlite'].lstrip('/'))
            before = len(self.snapshots())
            output = self.start(f'{SERVICE}-backup.service', succeeds=False)
            self.assertIn('The SQLite integrity check failed: row 1 missing from index items_name', output)
            self.assertEqual(len(self.snapshots()), before)
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries alert: daily backup failed')

    def test_deployments_back_up_first_and_stop_when_the_backup_fails(self):
        app = self.backed_up(SQLITE)
        self.write_database('apples')
        (self.host / SQLITE['files'][0].lstrip('/')).mkdir()
        with self.subTest('a brief storage failure retries after a minute'):
            (self.state / 'restic-failures.json').write_text(json.dumps({'backup': 1}))
            revision, result = app.release_and_deploy('Change the app')
            self.assertIn(f'Backed up the active release with {SERVICE}-backup.service.', result.stdout)
            self.assertEqual(app.active_revision(), revision)
            self.assertEqual(len(self.snapshots()), 1)
            self.assertIn('restic backup failed; retrying in 60 seconds.',
                          (self.state / f'units/{SERVICE}-backup.service.log').read_text())
            self.assertEqual(self.emails(), [])

        with self.subTest('a failed backup stops the deployment before changing anything'):
            (self.state / 'restic-failures.json').write_text(json.dumps({'backup': 2}))
            second, result = app.release_and_deploy('Change the app again', check=False)
            self.assertIn(f'{SERVICE}-backup.service failed, so the deployment stopped before changing anything',
                          result.stdout)
            self.assertIn(f'journalctl --namespace=+{SERVICE} -u {SERVICE}-backup.service', result.stdout)
            self.assertEqual(app.active_revision(), revision)
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries alert: daily backup failed')

        with self.subTest('a data file path that does not exist fails the backup'):
            (self.host / SQLITE['files'][0].lstrip('/')).rmdir()
            output = self.start(f'{SERVICE}-backup.service', succeeds=False)
            self.assertIn(f'The data files {SQLITE["files"][0]} do not exist.', output)

    def test_postgresql_backup_and_restore_check_run_as_the_database_user(self):
        app = self.backed_up(POSTGRESQL)
        unit = app.unit('backup')
        for line in (f'User={SERVICE}-db', f'After={SERVICE}-db.service', f'Requires={SERVICE}-db.service',
                     f'StateDirectory={SERVICE}-backup'):
            self.assertIn(line + '\n', unit)
        self.assertIn(f'User={SERVICE}-db\n', app.unit('alert@'))
        self.start(f'{SERVICE}-backup.service')
        dump = f'/var/lib/{SERVICE}-backup/database.dump'
        self.assertIn(['pg_dump', '--format=custom', '--no-owner', '--no-acl', f'--file={dump}', SERVICE],
                      self.calls('pg_dump'))
        self.assertEqual(self.snapshots()[-1]['paths'], [dump])
        self.assertTrue(self.stored(dump).read_bytes().startswith(b'PGDMP'))
        self.assertFalse((self.host / dump.lstrip('/')).exists())
        connections = [json.loads(line) for line in (self.state / 'postgresql.jsonl').read_text().splitlines()]
        self.assertEqual(connections[-1], {'PGHOST': f'/run/{SERVICE}-db', 'PGPORT': '5439', 'PGUSER': f'{SERVICE}-db'})

        output = self.start(f'{SERVICE}-restore-check.service')
        self.assertIn('backup.verifyQuery returned 3.', output)
        [created] = self.calls('createdb')
        scratch = created[-1]
        self.assertRegex(scratch, f'^{SERVICE}_restore_check_[0-9]+$')
        self.assertEqual(created, ['createdb', f'--owner={SERVICE}', scratch])
        [restored] = self.calls('pg_restore')
        self.assertEqual(restored[:-1], ['pg_restore', '--exit-on-error', '--no-owner', '--no-acl',
                                         f'--role={SERVICE}', f'--dbname={scratch}'])
        self.assertRegex(restored[-1], f'^/var/lib/{SERVICE}-backup/restore-check-[^/]+/database.dump$')
        self.assertIn(f'--command=SET ROLE "{SERVICE}"', self.calls('psql')[-1])
        self.assertEqual(self.calls('dropdb'), [['dropdb', '--force', scratch]])

        with self.subTest('a restore whose verifyQuery finds nothing fails, and drops its scratch database'):
            (self.state / 'psql-output').write_text('0\n')
            output = self.start(f'{SERVICE}-restore-check.service', succeeds=False)
            self.assertIn('backup.verifyQuery did not return one positive number.', output)
            self.assertEqual(len(self.calls('dropdb')), 2)
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries alert: weekly restore check failed')

    def test_backup_age_and_size_checks_warn_the_owner(self):
        self.backed_up(SQLITE)
        self.write_database('apples')
        (self.host / SQLITE['files'][0].lstrip('/')).mkdir()
        self.start(f'{SERVICE}-backup.service')
        self.assertIn('hours old.', self.start(f'{SERVICE}-backup-age.service'))

        with self.subTest('a backup more than 30 hours old fails the age check and alerts'):
            listing = self.state / 'restic/snapshots.json'
            snapshots = json.loads(listing.read_text())
            stale = time.gmtime(time.time() - 31 * 3600)
            snapshots[-1]['time'] = time.strftime('%Y-%m-%dT%H:%M:%S', stale) + '.5-00:00'
            listing.write_text(json.dumps(snapshots))
            output = self.start(f'{SERVICE}-backup-age.service', succeeds=False)
            self.assertIn('hours old, over the 30-hour limit.', output)
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries alert: no backup in the last 30 hours')
            # The restore check checks the age first.
            self.start(f'{SERVICE}-restore-check.service', succeeds=False)

        sent = len(self.emails())
        with self.subTest('storage under warnAbove sends nothing'):
            (self.state / 'r2-bytes').write_text('999999999')
            self.assertIn('Backup storage: 999999999 bytes in 1 objects', self.start(f'{SERVICE}-backup-size.service'))
            self.assertEqual(len(self.emails()), sent)
            listing = json.loads((self.state / 'http.jsonl').read_text().splitlines()[-1])
            self.assertEqual(listing['url'], f'https://account.r2.cloudflarestorage.com/{SERVICE}-backups'
                                             '?list-type=2&max-keys=1000')
            self.assertTrue(listing['headers']['Authorization'].startswith(
                'AWS4-HMAC-SHA256 Credential=fixture-access-key/'))

        with self.subTest('storage over warnAbove warns once until it falls below again'):
            (self.state / 'r2-bytes').write_text('1000000001')
            self.start(f'{SERVICE}-backup-size.service')
            self.start(f'{SERVICE}-backup-size.service')
            warnings = self.emails()[sent:]
            self.assertEqual([email['subject'] for email in warnings], ['Groceries backup storage exceeds 1G'])
            self.assertIn('1,000,000,001 bytes across 1 objects', warnings[0]['text'])
            (self.state / 'r2-bytes').write_text('10')
            self.start(f'{SERVICE}-backup-size.service')
            (self.state / 'r2-bytes').write_text('1000000001')
            self.start(f'{SERVICE}-backup-size.service')
            self.assertEqual(len(self.emails()), sent + 2)

        with self.subTest('a warning Resend rejects fails the check, and the next run sends it'):
            (self.state / 'r2-bytes').write_text('10')
            self.start(f'{SERVICE}-backup-size.service')
            (self.state / 'r2-bytes').write_text('1000000001')
            (self.state / 'resend-status').write_text('422')
            output = self.start(f'{SERVICE}-backup-size.service', succeeds=False)
            self.assertIn('Resend rejected the backup storage warning (HTTP 422).', output)
            (self.state / 'resend-status').unlink()
            self.start(f'{SERVICE}-backup-size.service')
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries backup storage exceeds 1G')

        sent = len(self.emails())
        with self.subTest('a warning whose answer is cut short is sent again with its key'):
            (self.state / 'r2-bytes').write_text('10')
            self.start(f'{SERVICE}-backup-size.service')
            (self.state / 'r2-bytes').write_text('1000000001')
            (self.state / 'resend-cuts').write_text('1')
            self.assertIn('Backup storage warning accepted by Resend.', self.start(f'{SERVICE}-backup-size.service'))
            first, second = [request['headers']['Idempotency-key'] for request in self.email_requests()[sent:]]
            self.assertEqual(first, second)

        with self.subTest('answers that are all cut short fail the check with one line'):
            (self.state / 'r2-bytes').write_text('10')
            self.start(f'{SERVICE}-backup-size.service')
            (self.state / 'r2-bytes').write_text('1000000001')
            for service, error in (('resend', 'Resend did not accept the backup storage warning after 3 attempts.'),
                                   ('r2', 'IncompleteRead')):
                (self.state / f'{service}-cuts').write_text('9')
                output = self.start(f'{SERVICE}-backup-size.service', succeeds=False)
                self.assertEqual(output.splitlines()[-1], f'host-job backup-size: {error}')
                self.assertNotIn('Traceback', output)

    def test_app_units_alert_once_systemd_stops_restarting_them(self):
        self.backed_up(SQLITE)
        alert = f'{SERVICE}-alert@{SERVICE}-web.service.service'
        self.assertIn('is active (running); no alert.', self.start(alert))
        self.assertEqual(self.emails(), [])
        state = self.systemd()
        state['units'][f'{SERVICE}-web.service'].update(active=False, failed=True, result='exit-code', restarts=5)
        self.save_systemd(state)
        self.assertIn('accepted by Resend', self.start(alert))
        [email] = self.emails()
        self.assertEqual(email['subject'], 'Groceries alert: web unit stopped')
        self.assertEqual(email['from'], f'Groceries <{SERVICE}@example.com>')
        self.assertIn('Automatic restarts: 5', email['text'])
        self.assertIn(f'systemctl reset-failed {SERVICE}-web.service && systemctl start {SERVICE}-web.service',
                      email['text'])
        self.assertIn('not one of', self.start(f'{SERVICE}-alert@trading.service.service', succeeds=False))
        with self.subTest("an instance of the app's own template alerts with the template's words"):
            (self.host / f'usr/local/lib/{SERVICE}-deploy/{SERVICE}-sync@.service').write_text(
                '[Service]\nType=oneshot\n\n[X-Alert]\nSubject=sync failed\nSummary=A sync failed.\n')
            state = self.systemd()
            state['units'][f'{SERVICE}-sync@photos.service'] = {'active': False, 'failed': True, 'restarts': 0,
                                                                'since': 1}
            self.save_systemd(state)
            self.start(f'{SERVICE}-alert@{SERVICE}-sync@photos.service.service')
            self.assertEqual(self.emails()[-1]['subject'], 'Groceries alert: sync failed')
            self.assertIn(f'rerun it: systemctl start {SERVICE}-sync@photos.service', self.emails()[-1]['text'])

    def test_deployment_refuses_until_the_backup_settings_are_on_the_host(self):
        app = self.app()
        revision = app.configure(backup=SQLITE)
        app.install_kit()
        self.write_backup_environment(BACKUP_ENVIRONMENT.replace('RESEND_API_KEY=fixture-resend-key',
                                                                 'RESEND_API_KEY=""'))
        app.build_release(revision)
        result = app.deploy(revision, check=False)
        self.assertIn(f'/etc/{SERVICE}/backup.env lacks RESEND_API_KEY.', result.stdout)
        self.assertIsNone(app.active_revision())
        for secret in SECRETS:
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_turning_backups_on_and_off_follows_the_release(self):
        app = self.app()
        app.configure()
        app.install_kit()
        self.write_backup_environment(BACKUP_ENVIRONMENT)
        first, _ = app.release_and_deploy()
        timer = self.host / f'etc/systemd/system/{SERVICE}-backup.timer'

        def release(fault=None, **settings):
            revision = app.configure(caddy=False, **settings)
            app.install_kit(revision)
            app.build_release(revision)
            self.update_systemd(**({fault: [revision]} if fault else {}))
            self.clear_calls()
            return revision, app.deploy(revision, check=False)

        with self.subTest('a rollback removes the backup units the failed release added'):
            _, result = release('broken', backup=SQLITE)
            self.assertIn(f'Rolled back to releases/{first}', result.stdout)
            self.assertFalse(timer.exists())
            self.assertNotIn('OnFailure=', app.unit())
            self.assertIn(['systemctl', 'disable', '--now', f'{SERVICE}-backup.timer'], self.calls('systemctl'))
            # Only the app's units restart after a rollback.
            restarts = [call for call in self.calls('systemctl') if call[1] == 'restart']
            self.assertEqual(restarts, [['systemctl', 'restart', f'{SERVICE}-web.service']] * 2)

        with self.subTest('a healthy release starts the backup timers'):
            revision, result = release(backup=SQLITE)
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
            self.assertTrue(timer.exists())
            self.assertTrue(self.systemd()['units'][f'{SERVICE}-backup.timer']['active'])

        with self.subTest('a release that turns backups off stops and removes their units'):
            revision, result = release(backup=False)
            self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
            self.assertFalse(timer.exists())
            self.assertFalse((self.host / f'etc/systemd/system/{SERVICE}-alert@.service').exists())
            self.assertFalse(self.systemd()['units'][f'{SERVICE}-backup.timer']['active'])

    def test_invalid_backup_settings_never_contact_the_host(self):
        app = self.app()
        web = {'command': ['bin/server', 'serve'], 'memoryMax': '128M', 'cpuQuota': '50%'}
        app.configure(units={'web': web, 'backup': web}, backup={
            **POSTGRESQL, 'files': [f'/var/lib/{SERVICE}/photos', '/etc/passwd'], 'warnAbove': 'lots'})
        result = app.install_kit(check=False)
        for problem in ('a unit name is one lowercase word, other than deploy and backup',
                        f'backup.files must list paths in /var/lib/{SERVICE}',
                        'backup.warnAbove must be the backup bucket size to warn above'):
            self.assertIn(problem, result.stderr)
        app.configure(backup={**SQLITE, 'files': [SQLITE['sqlite']]})
        result = app.install_kit(check=False)
        self.assertIn('backup.files must not hold the live database', result.stderr)
        app.configure(backup={**POSTGRESQL, 'files': [f'/var/lib/{SERVICE}/photos']})
        self.assertIn('backup.files needs sqlite', app.install_kit(check=False).stderr)
        self.assertEqual(self.calls('ssh'), [])


if __name__ == '__main__':
    unittest.main()
