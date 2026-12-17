"""Each vps-service app's units hide every other app on the host's hosted-apps list.

jubishop/vps-infra installs the one list; each app's deploy kit links its isolation generator, which systemd reruns
at every reload. These tests deploy apps to a fake host and run its fake daemon-reload, which runs the generators the
way systemd does. See docs/vps-service/README.md#isolation.
"""
import json
import subprocess
import sys
import unittest

from _vps_fixture import HOSTED_APPS, SERVICE, Fixture


def listed_paths(apps, *names):
    return {path for name in names for path in apps['apps'][name]['paths']}


class IsolationTests(Fixture):
    def reload(self):
        """Reload systemd as jubishop/vps-infra does after installing the list, rerunning every generator."""
        subprocess.run([str(self.host / 'usr/bin/systemctl'), 'daemon-reload'], check=True, capture_output=True)

    def test_each_app_hides_every_other_listed_app_and_never_itself(self):
        self.deployed()
        self.deployed('node', 'notes', units={
            'web': {'command': ['server.js'], 'memoryMax': '128M', 'cpuQuota': '50%'},
            'worker': {'command': ['--import', 'tsx', 'worker.ts'], 'memoryMax': '64M', 'cpuQuota': '10%'}})
        shared = set(HOSTED_APPS['shared']['paths'])
        for service, units in ((SERVICE, ['web']), ('notes', ['web', 'worker'])):
            others = [name for name in HOSTED_APPS['apps'] if name != service]
            for unit in units:
                with self.subTest(service=service, unit=unit):
                    hidden = set(self.hidden(f'{service}-{unit}.service'))
                    self.assertEqual(hidden, shared | listed_paths(HOSTED_APPS, *others))
                    self.assertFalse(hidden & listed_paths(HOSTED_APPS, service))

    def test_an_app_added_to_the_list_is_hidden_without_a_release(self):
        app, revision = self.deployed()
        apps = json.loads(json.dumps(HOSTED_APPS))
        apps['apps']['kidsbank'] = {'paths': ['/opt/kidsbank'], 'units': ['kidsbank']}
        self.write_host_list(apps)
        self.reload()
        self.assertIn('/opt/kidsbank', self.hidden(f'{SERVICE}-web.service'))
        # A deployment also reloads systemd when it finds the drop-ins behind the list.
        apps['apps']['news'] = {'paths': ['/opt/news'], 'units': ['news']}
        self.write_host_list(apps)
        result = app.deploy(revision)
        self.assertIn('Reloaded systemd to apply the hosted-apps list.', result.stdout)
        self.assertIn('/opt/news', self.hidden(f'{SERVICE}-web.service'))

    def test_an_app_missing_from_the_list_never_runs_unisolated(self):
        app, revision = self.deployed()
        apps = json.loads(json.dumps(HOSTED_APPS))
        del apps['apps'][SERVICE]
        self.write_host_list(apps)
        with self.subTest('the generator writes no drop-in, so the units refuse to start'):
            self.reload()
            self.assertIsNone(self.isolation(f'{SERVICE}-web.service'))
            self.assertIn(f'AssertPathExists=/run/systemd/generator/{SERVICE}-web.service.d/50-isolation.conf',
                          app.unit())
        with self.subTest('a deployment refuses'):
            result = app.deploy(revision, check=False)
            self.assertIn(f'/etc/vps-infra/hosted-apps.json does not list {SERVICE}', result.stdout)
        with self.subTest('release commands refuse to run'):
            self.clear_calls()
            command = subprocess.run([sys.executable, '-I', str(self.host / f'usr/local/lib/{SERVICE}-deploy/'
                                                                 'run-release-script'),
                                      f'/opt/{SERVICE}/current', 'bin/server', 'migrate'],
                                     capture_output=True, text=True)
            self.assertEqual(command.returncode, 1)
            self.assertIn(f'does not list {SERVICE}', command.stderr)
            self.assertEqual(self.calls('systemd-run'), [])


if __name__ == '__main__':
    unittest.main()
