"""A fixture adopter that enables vps-service, and a fake shared VPS for its deploy kit.

The adopter is a Git repository that bin/sync set up from this checkout with the bundle enabled. The host is a
directory standing in for the server's root: the kit's scripts find it from their own installed paths, and fakes
stand in for systemctl, systemd-run, journalctl, useradd, and the host's python3, which runs the kit with sleeps
skipped. On the CI side, fake ssh runs the installed receiver as the forced command, or the installer's root script
against the host directory; fake gh answers from the adopter's Git history; and fake curl answers the public check.
A small HTTP server stands in for the app: it answers its health path while the app's units are active and the
current release is not marked broken.
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

PROJECT = Path(__file__).resolve().parents[3]
SERVICE = 'groceries'
# The other apps on the fake host, as jubishop/vps-infra's hosted-apps list names them.
HOSTED_APPS = {
    'shared': {'paths': ['/etc/caddy', '/var/log/caddy'], 'units': ['caddy']},
    'apps': {
        'groceries': {'paths': ['/opt/groceries', '/etc/groceries', '/var/lib/groceries'], 'units': ['groceries-web']},
        'notes': {'paths': ['/opt/notes', '/etc/notes', '/var/lib/notes'], 'units': ['notes-web', 'notes-worker']},
        'screenr': {'paths': ['/opt/screenr'], 'units': ['screenr-web', 'screenr-worker', 'screenr-db']},
        'trading': {'paths': ['/opt/trading'], 'units': ['trading']},
    },
}
CADDY = 'groceries.example.com {\n    reverse_proxy 127.0.0.1:{port}\n}\n'

FAKE_SYSTEMCTL = r'''
import json, os, subprocess, sys
from pathlib import Path
host = Path(__file__).resolve().parents[2]
state_file = host.parent / 'state' / 'systemd.json'
state = json.loads(state_file.read_text())
args = sys.argv[1:]
with (host.parent / 'state' / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['systemctl', *args]) + '\n')

def full(name):
    # Like systemctl, read a name without a type as a service.
    return name if name.rpartition('.')[2] in ('service', 'timer', 'socket', 'target') else name + '.service'

def unit(name):
    return state['units'].setdefault(full(name), {'active': False, 'restarts': 0, 'since': 0})

def revision(name):
    # The fixture's services have one-word names, such as groceries for groceries-web.service.
    current = host / 'opt' / name.split('-')[0] / 'current' / 'REVISION'
    return current.read_text().strip() if current.exists() else None

def save():
    # The app's stand-in reads this file while the fake writes it, so replace it whole.
    temporary = state_file.with_name('.systemd.json.new')
    temporary.write_text(json.dumps(state))
    os.replace(temporary, state_file)

command = args[0]
if command == 'show' and '--value' in args:
    name = args[-1]
    print('loaded' if name in state.get('loaded', []) or (host / 'etc/systemd/system' / name).exists() else 'not-found')
elif command == 'show':
    names = [arg for arg in args[1:] if not arg.startswith('-')]
    wanted = [arg.split('=', 1)[1] for arg in args if arg.startswith('--property=')]
    for name in names:
        record = unit(name)
        # A unit of a crash-looping release restarts between any two reads, though it answers health checks.
        if revision(name) in state.get('crashing', []):
            record['restarts'] += 1
        if full(name) in map(full, state.get('flapping', [])):
            record['since'] += 1
        values = {'Id': full(name), 'ActiveState': 'active' if record['active'] else 'inactive',
                  'NRestarts': record['restarts'], 'ActiveEnterTimestampMonotonic': record['since'],
                  'MemoryCurrent': 1024, 'MemoryPeak': 2048}
        print(''.join(f'{key}={values[key]}\n' for key in wanted))
    save()
elif command == 'is-active':
    # Like systemctl, print each unit's state and succeed when any unit is active.
    states = ['active' if unit(name)['active'] else 'inactive' for name in args[1:] if not name.startswith('-')]
    if '--quiet' not in args:
        print('\n'.join(states))
    sys.exit(0 if 'active' in states else 3)
elif command == 'restart':
    for name in args[1:]:
        record = unit(name)
        record['active'], record['since'] = True, record['since'] + 1
    save()
elif command == 'start':
    sys.exit(1 if args[1] in state.get('failing', []) else 0)
elif command == 'stop' or command == 'disable' and '--now' in args:
    for name in args[1:]:
        if not name.startswith('-'):
            unit(name)['active'] = False
    save()
elif command == 'daemon-reload':
    generated = host / 'run/systemd/generator'
    subprocess.run(['rm', '-rf', str(generated)], check=True)
    generated.mkdir(parents=True)
    generators = host / 'etc/systemd/system-generators'
    for generator in sorted(generators.iterdir()) if generators.is_dir() else []:
        subprocess.run([str(host / 'usr/bin/python3'), '-I', str(generator), str(generated),
                        str(generated) + '.early', str(generated) + '.late'])
'''

# Runs the command after its options as a transient unit would: in the working directory, with only the given
# environment, and with the host's real paths among its words mapped into the host directory. A unit whose lines
# carry a LogExtraFields field writes them to that field's journal file; one with --pipe writes to its caller.
FAKE_SYSTEMD_RUN = r'''
import json, os, subprocess, sys
from pathlib import Path
host = Path(__file__).resolve().parents[2]
args = sys.argv[1:]
with (host.parent / 'state' / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['systemd-run', *args]) + '\n')
options, index = [], 0
while index < len(args) and args[index].startswith('-') and args[index] != '--':
    if args[index] == '-p':
        options.append('--property=' + args[index + 1])
        index += 2
    else:
        options.append(args[index])
        index += 1
command = args[index + 1 if index < len(args) and args[index] == '--' else index:]

def mapped(word):
    return str(host / word.lstrip('/')) if word.startswith('/') else word

environment = {}
for option in options:
    for prefix in ('--setenv=', '--property=Environment='):
        if option.startswith(prefix):
            key, _, value = option[len(prefix):].partition('=')
            environment[key] = value
cwd = next((mapped(option.split('=', 1)[1]) for option in options if option.startswith('--working-directory=')), '/')
field = next((option.split('=', 2)[2] for option in options if option.startswith('--property=LogExtraFields=')), None)
if field and '--pipe' not in options:
    (host.parent / 'state' / 'journal').mkdir(exist_ok=True)
    with (host.parent / 'state' / 'journal' / field).open('ab') as journal:
        unit = subprocess.run([mapped(word) for word in command], env=environment, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=journal, stderr=journal)
else:
    unit = subprocess.run([mapped(word) for word in command], env=environment, cwd=cwd)
sys.exit(unit.returncode)
'''

# Shows the lines of a journal field after the cursor file's count; following, until SIGTERM, then records the count.
FAKE_JOURNALCTL = r'''
import os, signal, sys, time
from pathlib import Path
host = Path(__file__).resolve().parents[2]
args = sys.argv[1:]
stopped = []
signal.signal(signal.SIGTERM, lambda *_: stopped.append(True))
if args == ['--sync']:
    sys.exit(0)
follow = '--follow' in args
cursor = Path(next(arg for arg in args if arg.startswith('--cursor-file=')).partition('=')[2])
lines = host.parent / 'state' / 'journal' / next(arg for arg in args if not arg.startswith('-'))
shown = int(cursor.read_text()) if cursor.exists() else 0
while True:
    entries = lines.read_bytes().splitlines(keepends=True) if lines.exists() else []
    for line in [entry for entry in entries if entry.endswith(b'\n')][shown:]:
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
        shown += 1
    if not follow or stopped:
        break
    time.sleep(0.01)
cursor.write_text(str(shown))
'''

# The host's python3: the real interpreter, with sleeps skipped so health waits take no time.
FAKE_PYTHON = r'''
import runpy, sys, time
time.sleep = lambda seconds: None
arguments = sys.argv[1:]
while arguments and arguments[0] == '-I':
    arguments = arguments[1:]
sys.argv = arguments
runpy.run_path(arguments[0], run_name='__main__')
'''

FAKE_RECORDER = r'''
import json, sys
from pathlib import Path
host = Path(__file__).resolve().parents[{depth}]
with (host.parent / 'state' / 'calls.jsonl').open('a') as log:
    log.write(json.dumps([Path(sys.argv[0]).name, *sys.argv[1:]]) + '\n')
failing = host.parent / 'state' / 'failing-node'
sys.exit(1 if failing.exists() and failing.read_text().strip() in sys.argv[1:] else 0)
'''

# CI-side fakes. ssh runs the installed receiver as the forced command, or the installer's root script against the
# host directory. gh answers from the adopter's Git history and the fixture's artifact. curl answers the public check.
FAKE_SSH = r'''
import json, os, shlex, subprocess, sys
from pathlib import Path
state = Path(os.environ['FIXTURE_STATE'])
host = state.parent / 'host'
args = sys.argv[1:]
command = args[-1]
with (state / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['ssh', command[:200]]) + '\n')
if '-i' in args:
    receivers = sorted((host / 'usr/local/sbin').glob('*-receive-release'))
    receiver = next(path for path in receivers if path.name == os.environ['FIXTURE_SERVICE'] + '-receive-release')
    sys.exit(subprocess.run([sys.executable, '-I', str(receiver)],
                            env={**os.environ, 'SSH_ORIGINAL_COMMAND': command}).returncode)
words = shlex.split(command)
assert words[:3] == ['python3', '-I', '-c'] and words[4] == '/', words[:5]
sys.exit(subprocess.run([sys.executable, '-I', '-c', words[3], str(host), *words[5:]]).returncode)
'''

FAKE_GH = r'''
import json, os, shutil, subprocess, sys
from pathlib import Path
state = Path(os.environ['FIXTURE_STATE'])
args = sys.argv[1:]
with (state / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['gh', *args]) + '\n')
adopter = Path(os.environ['FIXTURE_ADOPTER'])

def git(*words):
    return subprocess.run(['git', *words], cwd=adopter, capture_output=True, text=True)

def ancestor(older, newer):
    return git('merge-base', '--is-ancestor', older, newer).returncode == 0

if args[:2] == ['run', 'download']:
    name = args[args.index('--name') + 1]
    for path in (state / 'artifacts' / name).iterdir():
        shutil.copy(path, Path(args[args.index('--dir') + 1]) / path.name)
elif args[:3] == ['api', '--method', 'DELETE']:
    pass
elif args[:2] == ['api', 'graphql']:
    deployed = os.environ.get('DEPLOYED')
    nodes = [{'commitOid': deployed, 'latestStatus': {'state': 'SUCCESS'}}] if deployed else []
    print(json.dumps({'data': {'repository': {'deployments': {'nodes': nodes}}}}))
elif args[0] == 'api' and args[1].partition('?')[0].endswith('/jobs'):
    print(json.dumps({'jobs': [{'name': 'check', 'status': 'completed',
                                'conclusion': os.environ.get('CHECK_RESULT', 'success')}]}))
elif args[0] == 'api' and args[1].partition('?')[0].endswith('/artifacts'):
    query = dict(part.partition('=')[::2] for part in args[1].partition('?')[2].split('&') if part)
    names = [path.name for path in (state / 'artifacts').iterdir() if query.get('name', path.name) == path.name]
    print(json.dumps({'artifacts': [{'name': name, 'id': index} for index, name in enumerate(names)]}))
elif args[0] == 'api' and '/compare/' in args[1]:
    older, newer = (git('rev-parse', ref).stdout.strip() for ref in args[1].split('/compare/')[1].split('?')[0].split('...'))
    status = ('identical' if older == newer else 'ahead' if ancestor(older, newer)
              else 'behind' if ancestor(newer, older) else 'diverged')
    print(json.dumps({'status': status}))
elif args[0] == 'api' and '/actions/runs/' in args[1]:
    print(json.dumps({'head_branch': 'main', 'event': 'push', 'path': '.github/workflows/check.yml',
                      'head_sha': git('rev-parse', 'HEAD').stdout.strip()}))
else:
    sys.exit('fake gh: unexpected ' + ' '.join(args))
'''

FAKE_CURL = r'''
import json, os, sys
from pathlib import Path
with (Path(os.environ['FIXTURE_STATE']) / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['curl', *sys.argv[1:]]) + '\n')
sys.exit(22 if os.environ.get('PUBLIC_DOWN') else 0)
'''


def executable(path, source, shebang=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!{shebang or sys.executable}\n{source}')
    path.chmod(0o755)


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def settings(runtime, port, service=SERVICE):
    web = ['bin/server', 'serve'] if runtime == 'static' else ['server.js']
    return {
        'service': service, 'user': service, 'repository': f'example/{service}',
        'publicUrl': f'https://{service}.example.com', 'port': port, 'healthPath': '/health', 'runtime': runtime,
        'units': {'web': {'command': web, 'memoryMax': '128M', 'cpuQuota': '50%'}},
        'activation': [['bin/server', 'migrate'] if runtime == 'static' else 'scripts/migrate.js'.split()],
        'journal': {'namespace': service, 'retention': '30day', 'maxUse': '64M'},
    }


class AppServer(http.server.ThreadingHTTPServer):
    """An app's web unit: healthy while its units are active and the current release isn't broken."""

    def __init__(self, port, base, service):
        self.base, self.service = base, service
        super().__init__(('127.0.0.1', port), Handler)

    def healthy(self):
        state = json.loads((self.base / 'state/systemd.json').read_text())
        installed = self.base / 'host/etc/systemd/system'
        units = [name for name in state['units'] if name.startswith(self.service + '-') and (installed / name).exists()]
        return bool(self.revision() not in (None, *state.get('broken', []))
                    and units and all(state['units'][name]['active'] for name in units))

    def revision(self):
        current = self.base / 'host/opt' / self.service / 'current/REVISION'
        return current.read_text().strip() if current.exists() else None

    def garbled(self):
        state = json.loads((self.base / 'state/systemd.json').read_text())
        return self.revision() in state.get('garbled', [])


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.server.garbled():
            # A release that answers its port with something other than HTTP, such as TLS.
            self.wfile.write(b'garbage\r\n\r\n')
            self.close_connection = True
            return
        ok = self.path == '/health' and self.server.healthy()
        self.send_response(200 if ok else 503)
        self.end_headers()

    def log_message(self, *args):
        pass


class App:
    """A fixture adopter for one service, its stand-in web unit, and the tools it runs."""

    def __init__(self, fixture, service, runtime):
        self.fixture, self.service, self.runtime = fixture, service, runtime
        self.adopter = fixture.base / service
        shutil.copytree(fixture.template, self.adopter, symlinks=True)
        self.port = free_port()
        self.env = {**fixture.env, 'FIXTURE_ADOPTER': str(self.adopter), 'FIXTURE_SERVICE': service}
        server = AppServer(self.port, fixture.base, service)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        fixture.addCleanup(server.server_close)
        fixture.addCleanup(server.shutdown)

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.adopter, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def configure(self, caddy=True, **changes):
        """Enable the bundle with settings for the runtime, add the app's Caddy site there and on the host, and commit."""
        manifest = self.adopter / '.project-starter.json'
        data = json.loads(manifest.read_text())
        data['bundles']['vps-service'] = {**settings(self.runtime, self.port, self.service), **changes}
        manifest.write_text(json.dumps(data, indent=2) + '\n')
        site = CADDY.replace('groceries', self.service).replace('{port}', str(self.port))
        (self.adopter / 'ops/Caddyfile').write_text(site)
        if caddy:
            self.fixture.add_caddy_site(site)
        return self.commit('Configure the vps-service bundle')

    def commit(self, message, path='app.txt', content=None):
        file = self.adopter / path
        file.parent.mkdir(parents=True, exist_ok=True)
        # Each commit changes the file, so commits with the same message, such as configure()'s, never come up empty.
        self.commits = getattr(self, 'commits', 0) + 1
        file.write_text(content if content is not None else f'{message} {self.commits}\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def run_tool(self, *args, check=True, **environment):
        result = subprocess.run([str(self.adopter / 'bin' / args[0]), *args[1:]], cwd=self.adopter,
                                env={**self.env, **environment}, capture_output=True, text=True, timeout=120)
        if check:
            self.fixture.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def install_kit(self, revision='HEAD', check=True):
        return self.run_tool('install-deploy-kit', 'root@vps.example', revision, check=check)

    def build_release(self, revision, migrate_status=0):
        """Package a release for the revision with bin/package-release, as the check workflow's release job does."""
        build = self.fixture.base / 'build' / self.service / revision
        if self.runtime == 'static':
            executable(build / 'bin/server', f'[ "$1" != migrate ] || exit {migrate_status}\n', shebang='/bin/sh')
        else:
            (build / 'scripts').mkdir(parents=True)
            (build / 'server.js').write_text('// server\n')
            (build / 'scripts/migrate.js').write_text('// migrate\n')
        archive = Path(self.run_tool('package-release', str(build), revision).stdout.strip())
        artifact = self.fixture.state / 'artifacts' / f'{self.service}-release-{revision}'
        artifact.mkdir(parents=True)
        shutil.move(str(archive), artifact / archive.name)

    def deploy(self, revision, check=True, **environment):
        """Run bin/deploy-ci as the production job would for a push of the revision."""
        self.git('checkout', '-q', revision)
        try:
            return self.run_tool('deploy-ci', check=check, GITHUB_RUN_ID='123', GITHUB_SHA=revision,
                                 GITHUB_REPOSITORY=f'example/{self.service}', GITHUB_EVENT_NAME='push',
                                 GITHUB_REF='refs/heads/main', VPS_DEPLOY_HOST='root@vps.example',
                                 VPS_DEPLOY_KEY_FILE=str(self.fixture.ssh_key),
                                 VPS_DEPLOY_KNOWN_HOSTS_FILE=str(self.fixture.ssh_key), **environment)
        finally:
            self.git('checkout', '-q', 'main')

    def release_and_deploy(self, message=None, check=True, **environment):
        """Commit a change, package its release, and deploy it; return the revision and deploy-ci's result."""
        revision = self.commit(message) if message else self.git('rev-parse', 'HEAD')
        self.build_release(revision)
        return revision, self.deploy(revision, check=check, **environment)

    # The app on the host.

    def path(self, *parts):
        return self.fixture.host.joinpath('opt', self.service, *parts)

    def active_revision(self):
        current = self.path('current', 'REVISION')
        return current.read_text().strip() if current.exists() else None

    def releases(self):
        return sorted(path.name for path in self.path('releases').iterdir())

    def unit(self, name='web'):
        return (self.fixture.host / f'etc/systemd/system/{self.service}-{name}.service').read_text()


class Fixture(unittest.TestCase):
    """A fake host and CI boundary for each test, with apps made from one synced adopter."""

    @classmethod
    def setUpClass(cls):
        # bin/sync sets up the adopter once; each app copies it.
        cls.template_directory = tempfile.TemporaryDirectory(prefix='vps-service adopter ')
        template = Path(cls.template_directory.name) / 'adopter'
        template.mkdir()
        env = cls.git_environment()
        for command in (['git', 'init', '-q', '-b', 'main'], ['git', 'commit', '-q', '--allow-empty', '-m', 'Start'],
                        [str(PROJECT / 'bin/sync'), '--init', '--ref', 'WORKTREE', '--bundle', 'vps-service',
                         str(template)]):
            subprocess.run(command, cwd=template, env=env, check=True, capture_output=True)
        cls.template = template

    @classmethod
    def tearDownClass(cls):
        cls.template_directory.cleanup()

    @staticmethod
    def git_environment():
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE='1',
                   GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        return env

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='vps-service ')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.host, self.state = self.base / 'host', self.base / 'state'
        (self.state / 'artifacts').mkdir(parents=True)
        self.env = self.git_environment()
        fakes = self.base / 'fakes'
        for name, source in (('ssh', FAKE_SSH), ('gh', FAKE_GH), ('curl', FAKE_CURL)):
            executable(fakes / name, source)
        self.env.update(PATH=f'{fakes}{os.pathsep}{self.env["PATH"]}', FIXTURE_STATE=str(self.state),
                        VPS_DEPLOY_CHECK_WAIT='0', VPS_DEPLOY_CHECK_POLL='0')
        for name, source in (('systemctl', FAKE_SYSTEMCTL), ('systemd-run', FAKE_SYSTEMD_RUN),
                             ('journalctl', FAKE_JOURNALCTL)):
            executable(self.host / 'usr/bin' / name, source)
        executable(self.host / 'usr/bin/python3', FAKE_PYTHON, shebang=sys.executable + ' -I')
        executable(self.host / 'usr/sbin/useradd', FAKE_RECORDER.replace('{depth}', '2'))
        executable(self.host / 'opt/node/current/bin/node', FAKE_RECORDER.replace('{depth}', '4'))
        self.write_host_list(HOSTED_APPS)
        self.add_caddy_site('other.example.com {\n    respond "other"\n}\n')
        # Other apps' units run before any deployment; a deployment must leave them alone.
        self.save_systemd({'units': {name: {'active': True, 'restarts': 0, 'since': 7}
                                     for name in ('caddy.service', 'screenr-web.service', 'trading.service')}})
        (self.state / 'calls.jsonl').touch()
        self.ssh_key = self.base / 'key'
        self.ssh_key.write_text('fake key\n')

    def app(self, runtime='static', service=SERVICE):
        return App(self, service, runtime)

    def deployed(self, runtime='static', service=SERVICE, **changes):
        """Return an app whose first release is configured, installed, and deployed, and that release."""
        app = self.app(runtime, service)
        app.configure(**changes)
        app.install_kit()
        revision, result = app.release_and_deploy()
        self.assertIn(f'DEPLOY SUCCEEDED: {revision}', result.stdout)
        return app, revision

    # Host state.

    def write_host_list(self, apps):
        path = self.host / 'etc/vps-infra/hosted-apps.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(apps))

    def add_caddy_site(self, site):
        path = self.host / 'etc/caddy/Caddyfile'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((path.read_text() + '\n' if path.exists() else '') + site)

    def systemd(self):
        return json.loads((self.state / 'systemd.json').read_text())

    def save_systemd(self, state):
        temporary = self.state / '.systemd.json.new'
        temporary.write_text(json.dumps(state))
        os.replace(temporary, self.state / 'systemd.json')

    def update_systemd(self, **changes):
        state = self.systemd()
        state.update(changes)
        self.save_systemd(state)

    def calls(self, name=None):
        lines = (self.state / 'calls.jsonl').read_text().splitlines()
        return [call for call in map(json.loads, lines) if name is None or call[0] == name]

    def clear_calls(self):
        (self.state / 'calls.jsonl').write_text('')

    def isolation(self, unit):
        path = self.host / f'run/systemd/generator/{unit}.d/50-isolation.conf'
        return path.read_text() if path.exists() else None

    def hidden(self, unit):
        """Return the paths a unit's isolation drop-in hides."""
        line = next(line for line in self.isolation(unit).splitlines() if line.startswith('InaccessiblePaths='))
        return sorted(word.lstrip('-') for word in line.partition('=')[2].split())
