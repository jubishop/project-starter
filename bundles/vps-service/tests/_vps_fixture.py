"""A fixture adopter that enables vps-service, and a fake shared VPS for its deploy kit.

The adopter is a Git repository that bin/sync set up from this checkout with the bundle enabled. The host is a
directory standing in for the server's root: the kit's scripts find it from their own installed paths, and fakes
stand in for systemctl, systemd-run, journalctl, useradd, install, restic, PostgreSQL's tools, and the host's python3,
which runs the kit with sleeps skipped and answers Resend and R2 itself. Fake systemctl runs a oneshot unit's
ExecStart= as systemd would, and its OnFailure= units when it fails. On the CI side, fake ssh runs the installed
receiver as the forced command, or the installer's root script against the host directory; fake gh answers from the
adopter's Git history; and fake curl answers the public checks. A small HTTP server stands in for the app: it answers
its health path, and state/pages.json's pages, or redirects them, while the app's units are active and the current
release is not marked broken.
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
sys.path.append(str(PROJECT / 'tests'))
from _local_server import LocalServer  # noqa: E402

# How many seconds the bundle's tests give a command that only a hang would keep from ending. A passing test never waits
# this long, so it leaves room for a Mac busy with other sessions' tests.
HANG_GUARD = 300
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
import json, os, shlex, subprocess, sys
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

def unit_file(name):
    """Return an installed unit's file, or its template's, and its instance."""
    directory = host / 'etc/systemd/system'
    prefix, at, rest = full(name).partition('@')
    instance, _, suffix = rest.rpartition('.')
    path = directory / (f'{prefix}@.{suffix}' if at else full(name))
    return (path if path.is_file() else None), instance

def directives(name):
    path, instance = unit_file(name)
    values = {}
    for line in (path.read_text().splitlines() if path else []):
        key, equals, value = line.partition('=')
        if equals and not line.startswith('#'):
            values.setdefault(key, []).append(value.replace('%i', instance).replace('%n', full(name)))
    return values

def run(name):
    """Start a unit: run a oneshot's ExecStart= as systemd would, then its OnFailure= units if it fails."""
    global state
    values = directives(name)
    if full(name) in map(full, state.get('failing', [])):
        return 1
    if values.get('Type') != ['oneshot']:
        unit(name)['active'] = True
        save()
        return 0
    environment = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    for file in values.get('EnvironmentFile', []):
        for line in (host / file.lstrip('/')).read_text().splitlines():
            key, equals, value = line.partition('=')
            if equals and not key.startswith('#'):
                environment[key.strip()] = ' '.join(shlex.split(value))
    environment.update(value.split('=', 1) for value in values.get('Environment', []))
    for directory in ' '.join(values.get('StateDirectory', [])).split():
        (host / 'var/lib' / directory).mkdir(parents=True, exist_ok=True)
    command = [str(host / word.lstrip('/')) if word.startswith('/') else word
               for word in values['ExecStart'][0].split()]
    (host.parent / 'state' / 'units').mkdir(exist_ok=True)
    with (host.parent / 'state' / 'units' / (full(name) + '.log')).open('a') as log:
        status = subprocess.run(command, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log).returncode
    # The job ran systemctl itself, so read what it saved.
    state = json.loads(state_file.read_text())
    unit(name).update(active=False, failed=bool(status), result='exit-code' if status else 'success')
    save()
    if status:
        for target in ' '.join(values.get('OnFailure', [])).split():
            run(target)
    return 1 if status else 0

command = args[0]
if command == 'show' and '--value' in args:
    name = args[-1]
    print('loaded' if name in state.get('loaded', []) or (host / 'etc/systemd/system' / name).exists() else 'not-found')
elif command == 'show':
    names = [arg for arg in args[1:] if not arg.startswith('-')]
    wanted = [key for arg in args if arg.startswith('--property=') for key in arg.split('=', 1)[1].split(',')]
    for name in names:
        record = unit(name)
        # A unit of a crash-looping release restarts between any two reads, though it answers health checks.
        if revision(name) in state.get('crashing', []):
            record['restarts'] += 1
        if full(name) in map(full, state.get('flapping', [])):
            record['since'] += 1
        values = {'Id': full(name), 'ActiveState': 'active' if record['active'] else 'inactive',
                  'NRestarts': record['restarts'], 'ActiveEnterTimestampMonotonic': record['since'],
                  'MemoryCurrent': 1024, 'MemoryPeak': 2048, 'SubState': 'running' if record['active'] else 'dead',
                  'Result': record.get('result', 'success'),
                  'LogNamespace': (directives(name).get('LogNamespace') or [''])[0]}
        if record.get('failed'):
            values.update(ActiveState='failed', SubState='failed')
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
        record['active'], record['since'], record['failed'] = True, record['since'] + 1, False
    save()
elif command == 'start' or command == 'enable' and '--now' in args:
    sys.exit(max(run(name) for name in args[1:] if not name.startswith('-')))
elif command == 'reset-failed':
    for name in args[1:]:
        unit(name)['failed'] = False
    save()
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

# The host's python3: the real interpreter, with sleeps skipped so health waits take no time. It answers Resend with an
# email ID, or state/resend-status's HTTP status, and R2's bucket listing with one object of state/r2-bytes, logging
# each request to state/http.jsonl. It cuts short as many more of each one's answers as state/resend-cuts and
# state/r2-cuts say.
FAKE_PYTHON = r'''
import http.client, io, json, runpy, sys, time, types, urllib.error, urllib.request
from pathlib import Path
state = Path(__file__).resolve().parents[2].parent / 'state'
time.sleep = lambda seconds: None

def read(name, default=''):
    return (state / name).read_text().strip() if (state / name).exists() else default

def answer(service, body):
    # A cut answer's connection closes 5 bytes before the length its headers give.
    cuts = int(read(service + '-cuts', '0'))
    if cuts:
        (state / (service + '-cuts')).write_text(str(cuts - 1))
    sent = f'HTTP/1.1 200 OK\r\nContent-Length: {len(body) + (5 if cuts else 0)}\r\n\r\n{body}'.encode()
    response = http.client.HTTPResponse(types.SimpleNamespace(makefile=lambda mode: io.BytesIO(sent)))
    response.begin()
    return response

def urlopen(request, timeout=None):
    url = request.full_url
    with (state / 'http.jsonl').open('a') as log:
        log.write(json.dumps({'method': request.get_method(), 'url': url, 'headers': dict(request.header_items()),
                              'body': json.loads(request.data) if request.data else None}) + '\n')
    if url == 'https://api.resend.com/emails':
        if read('resend-status'):
            raise urllib.error.HTTPError(url, int(read('resend-status')), 'refused', {}, io.BytesIO(b''))
        return answer('resend', json.dumps({'id': 'email-' + str(len(read('http.jsonl').splitlines()))}))
    if '.r2.cloudflarestorage.com/' in url and request.get_header('Authorization', '').startswith('AWS4-HMAC-SHA256 '):
        return answer('r2', '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false'
                            '</IsTruncated><Contents><Key>data/00</Key><Size>' + read('r2-bytes', '0') +
                            '</Size></Contents></ListBucketResult>')
    raise urllib.error.URLError('the fixture has no network')

urllib.request.urlopen = urlopen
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

# install -d, without giving the directory to its user, whom only the host has.
FAKE_INSTALL = r'''
import json, sys
from pathlib import Path
state = Path(__file__).resolve().parents[2].parent / 'state'
with (state / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['install', *sys.argv[1:]]) + '\n')
Path(sys.argv[-1]).mkdir(parents=True, exist_ok=True)
'''

# restic with a repository in state/restic: backup copies its paths there as a snapshot, and dump, snapshots, check,
# and forget read it. state/restic-failures.json maps a command to how many of its next runs fail.
FAKE_RESTIC = r'''
import datetime, json, os, shutil, sys
from pathlib import Path
host = Path(__file__).resolve().parents[3]
state = host.parent / 'state'
repository = state / 'restic'
args = sys.argv[1:]
with (state / 'calls.jsonl').open('a') as log:
    log.write(json.dumps(['restic', *args]) + '\n')
if not all(os.environ.get(name) for name in ('RESTIC_REPOSITORY', 'RESTIC_PASSWORD', 'AWS_ACCESS_KEY_ID',
                                             'AWS_SECRET_ACCESS_KEY')):
    sys.exit('Fatal: the repository settings are missing')
failures = state / 'restic-failures.json'
failing = json.loads(failures.read_text()) if failures.exists() else {}
if failing.get(args[0]):
    failing[args[0]] -= 1
    failures.write_text(json.dumps(failing))
    sys.exit(f'Fatal: {args[0]} failed')
options, words, index = {}, [], 1
while index < len(args):
    if args[index] in ('--retry-lock', '--tag', '--keep-daily', '--keep-weekly', '--group-by', '--latest'):
        options[args[index]] = args[index + 1]
        index += 2
    else:
        words.append(args[index])
        index += 1
repository.mkdir(exist_ok=True)
listing = repository / 'snapshots.json'
snapshots = json.loads(listing.read_text()) if listing.exists() else []
tagged = [snapshot for snapshot in snapshots if options.get('--tag') in snapshot['tags']]
if args[0] == 'backup':
    identifier = os.urandom(32).hex()
    for path in words:
        source, target = host / path.lstrip('/'), repository / identifier / path.lstrip('/')
        if not source.exists():
            sys.exit(f'Fatal: {path} does not exist')
        target.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if source.is_dir() else shutil.copy)(source, target)
    moment = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.123456789Z')
    snapshots.append({'id': identifier, 'short_id': identifier[:8], 'time': moment, 'tags': [options['--tag']],
                      'paths': words})
    listing.write_text(json.dumps(snapshots))
elif args[0] == 'snapshots':
    print(json.dumps(tagged[-1:] if options.get('--latest') == '1' else tagged))
elif args[0] == 'dump':
    if not tagged or words[0] != 'latest':
        sys.exit('Fatal: no matching snapshot')
    sys.stdout.buffer.write((repository / tagged[-1]['id'] / words[1].lstrip('/')).read_bytes())
elif args[0] not in ('check', 'forget'):
    sys.exit('fake restic: unexpected ' + ' '.join(args))
'''

# PostgreSQL's tools: pg_dump writes a dump, pg_restore requires one, psql prints state/psql-output, and createdb and
# dropdb succeed. Each logs its call to calls.jsonl and its connection to postgresql.jsonl.
FAKE_POSTGRESQL = r'''
import json, os, sys
from pathlib import Path
host = Path(__file__).resolve().parents[5]
state = host.parent / 'state'
program, args = Path(sys.argv[0]).name, sys.argv[1:]
with (state / 'calls.jsonl').open('a') as log:
    log.write(json.dumps([program, *args]) + '\n')
with (state / 'postgresql.jsonl').open('a') as log:
    log.write(json.dumps({name: os.environ.get(name) for name in ('PGHOST', 'PGPORT', 'PGUSER')}) + '\n')
if program == 'pg_dump':
    target = next(arg for arg in args if arg.startswith('--file=')).split('=', 1)[1]
    (host / target.lstrip('/')).write_bytes(b'PGDMP fake dump of ' + args[-1].encode())
elif program == 'pg_restore':
    if not (host / args[-1].lstrip('/')).read_bytes().startswith(b'PGDMP'):
        sys.exit('pg_restore: error: input file does not appear to be a valid archive')
elif program == 'psql':
    output = state / 'psql-output'
    print(output.read_text().strip() if output.exists() else '3')
'''

# CI-side fakes. ssh runs the installed receiver as the forced command, or the installer's root script against the
# host directory. gh answers from the adopter's Git history and the fixture's artifact. curl answers the public checks,
# printing state/public-pages.json's page, or else state/pages.json's, once it has dropped PUBLIC_DROPPED connections.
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
calls = Path(os.environ['FIXTURE_STATE']) / 'calls.jsonl'
with calls.open('a') as log:
    log.write(json.dumps(['curl', *sys.argv[1:]]) + '\n')
if os.environ.get('PUBLIC_DOWN'):
    print('curl: (22) The requested URL returned error: 502', file=sys.stderr)
    sys.exit(22)
requests = sum(json.loads(line)[0] == 'curl' for line in calls.read_text().splitlines())
if requests <= int(os.environ.get('PUBLIC_DROPPED', 0)):
    print('curl: (35) Recv failure: Connection reset by peer', file=sys.stderr)
    sys.exit(35)
path = '/' + sys.argv[-1].split('/', 3)[3]
redirects = Path(os.environ['FIXTURE_STATE']) / 'public-redirects.json'
redirected = redirects.exists() and path in json.loads(redirects.read_text())
for name in ('public-pages.json', 'pages.json'):
    pages = Path(os.environ['FIXTURE_STATE']) / name
    if redirected:
        break
    if pages.exists() and path in (listed := json.loads(pages.read_text())):
        print(listed[path])
        break
if '--write-out' in sys.argv:
    print(308 if redirected else 200, end='')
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
        'backup': False,
    }


class AppServer(LocalServer):
    """An app's web unit: healthy while its units are active and the current release isn't broken."""

    def __init__(self, port, base, service):
        self.base, self.service = base, service
        # Set once a release in state's "spoiling" is asked for a page, as when it damages the data every release reads.
        self.spoiled = False
        super().__init__(('127.0.0.1', port), Handler)

    def healthy(self):
        state = json.loads((self.base / 'state/systemd.json').read_text())
        installed = self.base / 'host/etc/systemd/system'
        # The app's long-running units, not its backup jobs, their timers, or its alert template.
        units = [name for name in state['units'] if name.startswith(self.service + '-') and name.endswith('.service')
                 and (installed / name).exists() and 'Type=oneshot' not in (installed / name).read_text()]
        return bool(self.revision() not in (None, *state.get('broken', []))
                    and units and all(state['units'][name]['active'] for name in units))

    def revision(self):
        current = self.base / 'host/opt' / self.service / 'current/REVISION'
        return current.read_text().strip() if current.exists() else None

    def page(self, path):
        """Return a page's body, wrong for a misrendered release and for any after a spoiling one, or None."""
        pages = self.base / 'state/pages.json'
        body = json.loads(pages.read_text()).get(path) if pages.exists() else None
        state, revision = json.loads((self.base / 'state/systemd.json').read_text()), self.revision()
        self.spoiled = self.spoiled or revision in state.get('spoiling', [])
        return 'misrendered' if body and (self.spoiled or revision in state.get('misrendered', [])) else body

    def redirect(self, path):
        """Return where the current release redirects a path, as state's "redirecting" says, or None."""
        state = json.loads((self.base / 'state/systemd.json').read_text())
        return state.get('redirecting', {}).get(self.revision(), {}).get(path)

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
        if location := self.server.redirect(self.path):
            self.send_response(308)
            self.send_header('Location', location)
            self.end_headers()
            return
        body = '' if self.path == '/health' else self.server.page(self.path)
        ok = body is not None and self.server.healthy()
        self.send_response(200 if ok else 503)
        self.end_headers()
        self.wfile.write(body.encode() if ok else b'')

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
                                env={**self.env, **environment}, capture_output=True, text=True,
                                timeout=HANG_GUARD)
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
                        VPS_DEPLOY_CHECK_WAIT='0', VPS_DEPLOY_CHECK_POLL='0', VPS_DEPLOY_PUBLIC_PAUSE='0')
        for name, source in (('systemctl', FAKE_SYSTEMCTL), ('systemd-run', FAKE_SYSTEMD_RUN),
                             ('journalctl', FAKE_JOURNALCTL)):
            executable(self.host / 'usr/bin' / name, source)
        executable(self.host / 'usr/bin/python3', FAKE_PYTHON, shebang=sys.executable + ' -I')
        executable(self.host / 'usr/local/bin/restic', FAKE_RESTIC)
        for name in ('pg_dump', 'pg_restore', 'psql', 'createdb', 'dropdb'):
            executable(self.host / 'usr/lib/postgresql/18/bin' / name, FAKE_POSTGRESQL)
        executable(self.host / 'usr/sbin/useradd', FAKE_RECORDER.replace('{depth}', '2'))
        executable(self.host / 'usr/bin/install', FAKE_INSTALL)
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
