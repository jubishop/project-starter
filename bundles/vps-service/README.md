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

## Tests

The tests sync the bundle into a fixture adopter, then run its tools against
a fake host: fake `ssh` runs the installed receiver as the forced command,
and fake `systemctl`, `systemd-run`, and `journalctl` keep unit state in a
JSON file, run release commands, and run the isolation generators at each
`daemon-reload`. A local HTTP server stands in for the app's web unit,
healthy unless the test marks the active revision broken. Each deployment
costs about a second of process starts, so scenarios that build on one
deployed app share a test.
