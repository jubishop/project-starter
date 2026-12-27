# vps-service bundle

Deploys an app to the shared VPS that jubishop/vps-infra runs, generalizing
Screenr's deployment beyond Node. An adopter enables it with
`bin/sync --bundle vps-service`, as
[bundles](../../docs/releases.md#bundles) describe, and follows the synced
[adopter page](files/docs/vps-service/README.md). This page records the
bundle's choices for its maintainers; sync doesn't install it.

## Host scripts

Everything in `files/ops/vps-service/` runs as root on the host with
`/usr/bin/python3 -I`, Ubuntu 24.04's Python 3.12, so it uses nothing newer
and only the standard library. Each script finds its host root from its own
installed path, `/` on the server, so the tests run the installed kit
unchanged under a fixture directory. A path that systemd or another program
reads, such as a unit's `ExecStart=`, is always the real path; only the
scripts' own file operations go through the fixture root.

The kit's digest covers every file in its directory, so each script sets
`sys.dont_write_bytecode` before importing `_vps_kit`; a `__pycache__`
written as root would make every later deployment refuse the kit.

Units, journal settings, and isolation drop-ins are rendered on the host from
the settings in the kit, not committed as files, so the kit digest depends
only on Git content and a settings change needs a kit installation like any
other kit change.

## Isolation list

The list of hosted apps lives on the host, installed by jubishop/vps-infra
([jubishop/vps-infra#67](https://github.com/jubishop/vps-infra/issues/67)),
rather than in each adopter, so adding an app protects every other app
without a release of each one, as the home rule against manual upkeep asks
(decided from evidence, 2026-12-16). Screenr kept a copy of every other app's
paths in its units, which its tests compared, and each new app needed a
Screenr release.

A systemd generator applies the list at every reload rather than at
deployment, so a list change reaches every app's units without deploying
them. Units assert their drop-in exists, so a missing or unreadable list, or
one that omits the app, stops the app instead of running it unisolated.

## Public checks

`bin/deploy-ci` retries a public check only when its connection failed
([issue #253](https://github.com/jubishop/project-starter/issues/253)): a reset
between the runner and Cloudflare once failed a good deployment of Screenr's,
whose artifact was already gone. Any answer still decides at once, even a 502 or
503, since none is known to have failed a good deployment. The checks share the
retries, so a long `healthChecks` list can't outlast the job, and the retries are
in Python, since curl's `--retry` doesn't count a reset as transient.

## Paths that never deploy

`deploySkipPaths` lets `bin/deployment-decision` skip a commit by its paths
([issue #276](https://github.com/jubishop/project-starter/issues/276)). In a
repository that holds an app and its server, whether a commit deploys mostly
follows from its paths, and one of Honeydo's that touched only a UI test
redeployed production because it lacked the trailers. Eight more of the 25
commits since its deployment began needed trailers that a list spares.

- It is opt-in, and the page has each adopter check its own list against its
  build, since a wrong one keeps a server change out of production.
- The kit's settings leave it out, so adopting or changing a list installs no
  kit, and `check_settings` in the kit, production code, needn't know it. A
  tool that gives `check_settings` the bundle's settings straight from
  `.project-starter.json` takes them from `settings_text` in
  `bin/_vps_service.py` instead.
- The decision reads the list from Git at the revision it judges, not from the
  checkout's files. `bin/testflight --distribute-only` runs from any checkout,
  so a list written after an upload, or not yet committed, could otherwise hide
  a server change that the upload needs.
- It takes plain paths, not patterns, so a list says what it covers, and
  `ios` never covers `ios-server`.
- A malformed list stops the decision rather than deploying: a pull request then
  shows the mistake, and it skips nothing.

## Backups

`host-job` generalizes Screenr's PostgreSQL backup, restore check, backup
age and size checks, and failure alerts, and KidsBank's and News's SQLite
backups, keeping their retention, schedules, 30-hour age limit, and
once-per-crossing size warning
([issue #121](https://github.com/jubishop/project-starter/issues/121)):

- A SQLite backup runs as the app's user, which owns the database and its
  data files, as News's does. Each app's backup credential reaches only its
  own bucket, so another app's compromise still reaches none of its secrets,
  as jubishop/vps-infra's isolation rule asks. A PostgreSQL backup runs as
  the server's user over its socket, as Screenr's does, and so backs up no
  data files.
- Alerts come with backups: they read `backup.env`, as Screenr's alerts and
  KidsBank's size warning do, whose `RESEND_API_KEY` and `BACKUP_ALERT_TO`
  jubishop/vps-infra's alert settings sync keeps current.
- Snapshots are chosen by the service's tag and kept by tag, so a change to
  the backed-up paths or the host's name keeps one retention series.
- Deployments refuse while `backup.env` lacks a value, and the backup copies
  SQLite only after an integrity check, so neither a half-provisioned app nor
  a corrupt database quietly replaces good backups.
- The jobs' units are generated beside the app's, so rollback, retirement,
  and isolation treat them alike, but only the app's own units restart and
  face health checks, and a deployment that turns backups off, or drops the
  app's own `SERVICE-backup.service`, skips the backup it is about to remove.

## Optional settings and host files

Screenr's move onto the bundle
([jubishop/screenr#898](https://github.com/jubishop/screenr/issues/898))
needed more than Groceries does. What another app could use became an
optional setting; the rest, its PostgreSQL server, updater, and checks, stays
Screenr's, in `ops/host/`, which the kit carries (the owner's decision to
extend the bundle first, 2026-12-21):

- `bundle.json` lists only the settings every app needs, since `bin/sync`
  names each one that an adopter lacks. The adopter page describes the
  optional ones, and an unknown name fails, so a misspelled one can't quietly
  change nothing.
- `ops/host/` is a folder rather than a list in the settings, so a new file
  can't be left out of the kit, and its units go through the same
  installation, removal, and rollback as the generated ones. Deployment
  restarts only the app's own `units`, never these: a restart of a database
  server would take the app with it.
- A unit's `# vps-service: sandbox` line expands on the host, since the copies
  Screenr kept in seven units drifted, as the
  [isolation list](#isolation-list) says.
- `stateDirectory` exists because Screenr's PostgreSQL files are in
  `/var/lib/screenr`, owned by another user. systemd changes the owner of a
  `StateDirectory=` and everything in it when the directory isn't the unit's
  user's, which would have stopped the server.
- A `statusFiles` command reads only a file that root alone could have
  written, since a compromised app could otherwise link its own state to a
  secret that the deploy key would then print.
- `tests/groceries-units.txt` holds the units Groceries had before the
  optional settings, and `test_options.py` requires the same ones since.

## Tests

The tests sync the bundle into a fixture adopter, then run its tools against
a fake host: fake `ssh` runs the installed receiver as the forced command,
and fake `systemctl`, `systemd-run`, and `journalctl` keep unit state in a
JSON file, run release commands, and run the isolation generators at each
`daemon-reload`. Fake `systemctl start` runs a oneshot unit's `ExecStart=`
with its environment files and, when it fails, its `OnFailure=` units, as
systemd does, against fake `restic`, which keeps a repository in the test's
state, and fake PostgreSQL tools; the host's fake `python3` answers Resend
and R2. A local HTTP server stands in for the app's web unit, healthy unless
the test marks the active revision broken. Each deployment costs about a
second of process starts, so scenarios that build on one deployed app share a
test.
