# Shared VPS deployment

Project Starter's `vps-service` bundle manages this page and the files it
names; change them in
[Project Starter](https://github.com/jubishop/project-starter/tree/main/bundles/vps-service),
not here. The bundle deploys one app to the shared VPS that
[jubishop/vps-infra](https://github.com/jubishop/vps-infra) runs, as a static
binary or on the host's shared Node LTS:

- `bin/package-release` packages a release, and the check workflow uploads it.
- `bin/deploy-ci`, from `.github/workflows/vps-deploy.yml`, joins the tailnet
  and hands the release to the host over a deploy key whose forced command
  accepts only the receiver's commands.
- The deploy kit in `ops/vps-service/`, which root runs on the host, installs
  the app's systemd units, journal settings, and isolation from the
  settings, then activates the release, rolling back when it fails its health
  checks.

## Settings

The adopter's `.project-starter.json` holds the settings under
`bundles.vps-service`:

```json
"vps-service": {
  "service": "groceries",
  "user": "groceries",
  "repository": "jubishop/groceries",
  "publicUrl": "https://groceries.example.com",
  "port": 3090,
  "healthPath": "/health",
  "runtime": "static",
  "units": {
    "web": {"command": ["bin/server", "serve"], "memoryMax": "128M", "cpuQuota": "50%"}
  },
  "activation": [["bin/server", "migrate"]],
  "journal": {"namespace": "groceries", "retention": "30day", "maxUse": "64M"}
}
```

- `service`, one lowercase word, names `/opt/SERVICE`, `/etc/SERVICE`, the
  units `SERVICE-NAME.service`, and the kit in
  `/usr/local/lib/SERVICE-deploy`.
- `user` is the unprivileged system user every unit and release command runs
  as, never root.
- `port` is the web unit's loopback port, which no other hosted app uses. The
  web unit gets it as `PORT`, with `HOST=127.0.0.1`.
- `runtime` is `static`, where each command starts with a program inside the
  release, or `node`, where each command is the arguments to
  `/opt/node/current/bin/node` and `NODE_ENV=production` is set.
- `units` maps each unit's name, one lowercase word, to its `command`,
  `memoryMax`, `cpuQuota`, and optional `environment` of plain values; `web`
  is required. Secrets go in
  the host's `/etc/SERVICE/app.env`, never in the settings.
- `activation` lists release commands, such as migrations, that run in the
  new release before the switch.
- `journal` sets the app's journal namespace, how long it keeps lines, and
  its size limit.

`bin/install-deploy-kit` and `bin/deploy-ci` refuse invalid settings, naming
each problem, before contacting the host.

## Provisioning

Set up an app once, in this order. Use the owner's SSH access, never the
deploy key. `YOUR_SSH_HOST` stands for the server's address, which this page
leaves out because adopters can be public.

1. Add the app's Caddy site to `ops/Caddyfile` and the same site block to the
   host's `/etc/caddy/Caddyfile`, then reload Caddy. Deployment compares the
   two and never edits Caddy's configuration.
2. Commit the settings and the site, then install the
   [deploy kit](#deploy-kit), which creates the user, the app's directories
   in `/opt`, `/etc`, and `/var/lib`, and a root-only `/etc/SERVICE/app.env`:

   ```sh
   bin/install-deploy-kit root@YOUR_SSH_HOST REVISION
   ```

3. Add the app's paths and units to jubishop/vps-infra's hosted-apps list and
   install it, as [isolation](#isolation) describes. Its units refuse to
   start until the list names the app.
4. Put the app's secrets in `/etc/SERVICE/app.env`.
5. For a Node app, add its units to jubishop/vps-infra's Node updater
   services, so a Node update restarts and checks them.
6. Create the GitHub Actions environment `production`, allowing only the
   branch `main`, with these secrets:

   | Secret | Value |
   | --- | --- |
   | `VPS_DEPLOY_HOST` | `root@` and the server's tailnet address |
   | `VPS_DEPLOY_KEY` | A new Ed25519 private key used only for this repository's deployments |
   | `VPS_DEPLOY_KNOWN_HOSTS` | The host-key entry for that address, read over a trusted connection |
   | `TS_OAUTH_CLIENT_ID` | The client ID of the repository's Tailscale federated identity |
   | `TS_AUDIENCE` | That identity's audience |

   The federated identity, which jubishop/vps-infra's Tailscale page
   describes, has the `auth_keys` scope and `tag:ci`, limited to the subject
   `repo:OWNER@OWNER_ID/NAME@REPOSITORY_ID:environment:production`.
7. Add the key's public half to the host's `/root/.ssh/authorized_keys` with
   the receiver as its forced command:

   ```text
   restrict,command="/usr/local/sbin/SERVICE-receive-release" ssh-ed25519 PUBLIC_KEY SERVICE-github-actions-production
   ```

8. Wire the check workflow as [deployment](#deployment) shows and push.

## Releases

`bin/package-release DIRECTORY [REVISION]` packages a built directory as
`.cache/SERVICE-REVISION.tar.gz`, adding a `REVISION` file. Every entry is
root-owned and readable by the app's user, with mode 0755 for directories
and executables and 0644 for other files, and hard links become separate
files, which the receiver requires. The directory
holds everything the units and activation commands run: a static app's
binaries, or a Node app's built server and its production `node_modules`.
Build it on Linux x64, as GitHub's `ubuntu-latest` runners are. Never put
secrets or `ops/` in a release: the release runs as the app's user, and the
host takes nothing from it as root.

The host keeps the active release and the two most recent successful ones
before it, for rollback, and removes the rest after a deployment's public
check passes.

## Deploy kit

The deploy kit is everything root runs or compares on the host:
`ops/vps-service/`, `ops/Caddyfile`, and the settings at the revision. The
receiver goes to `/usr/local/sbin/SERVICE-receive-release` and the rest to
`/usr/local/lib/SERVICE-deploy`. Units, journal settings, and isolation are
written from the kit during deployment, so changing a setting changes the kit.

`bin/deploy-ci` computes the kit's digest from Git at the deployed revision
and stops before uploading when the host's kit differs, naming
`bin/install-deploy-kit`. Install a revision's kit from a trusted checkout:

```sh
bin/install-deploy-kit root@YOUR_SSH_HOST REVISION
```

It sends the kit from `git archive`, never the working tree. Under the deploy
lock, the host provisions what is missing, replaces the kit, removes anything
else in its directory, and reports the digest, which must match. Then retry
the deployment with **Re-run all jobs**. A later deployment of an older
revision fails until its kit is installed again.

The receiver accepts only these commands from the deploy key, refusing
shells, `scp`, and SFTP:

| Command | Effect |
| --- | --- |
| `status` | Prints the active revision, or `null` on a new host, and the kit's digest as JSON |
| `upload REVISION SHA256` | Reads a release archive of up to 512 MiB and keeps it only if every check passes |
| `deploy REVISION SHA256 KIT` | Runs the kit's `deploy-release` for the kept archive as `SERVICE-deploy-REVISION.service` when `KIT` matches, streaming its journal |
| `discard` | Removes the kept archive |
| `finalize REVISION` | Removes old releases once that revision's public check passed |

An archive passes only with directories, regular files, and relative links
that stay inside the release, with no setuid, setgid, sticky, or
world-writable modes, and with a `REVISION` file naming the revision.
Extraction repeats the checks with the same parser.

## Deployment

The check workflow's `release` job decides whether to deploy, packages the
release, and uploads it as the artifact `SERVICE-release-REVISION`; a `deploy`
job calls the bundle's workflow once the `check` job, which passes only when
every check job passed, succeeds:

```yaml
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      deployments: read
    outputs:
      deploy: ${{ steps.decision.outputs.deploy }}
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
          fetch-depth: 0
      - id: decision
        env:
          GH_TOKEN: ${{ github.token }}
          EVENT_NAME: ${{ github.event_name }}
          REF: ${{ github.ref }}
          REVISION: ${{ github.sha }}
        run: bin/deployment-decision "$EVENT_NAME" "$REF" "$REVISION" >> "$GITHUB_OUTPUT"
      # Build the release into a directory, such as build/release, here.
      - run: bin/package-release build/release
      - uses: actions/upload-artifact@v7
        if: steps.decision.outputs.deploy == 'true'
        with:
          name: SERVICE-release-${{ github.sha }}
          path: .cache/SERVICE-*.tar.gz
          overwrite: true
          include-hidden-files: true
          retention-days: 1
          compression-level: 0
          if-no-files-found: error

  deploy:
    needs: [check, release]
    if: needs.release.outputs.deploy == 'true'
    uses: ./.github/workflows/vps-deploy.yml
    with:
      url: https://app.example.com
    permissions:
      contents: read
      actions: write
      id-token: write
    secrets: inherit
```

The workflow must be `.github/workflows/check.yml`, and its `check` job must
need every other job, `release` included. Its workflow `concurrency` must
cancel only pull request runs, with
`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`, because
cancelling a run on `main` mid-deployment skips its public check and cleanup
while the host's deployment runs on under the deploy lock, refusing the next
run's upload. A newer push's run still replaces one waiting in the group, and
it deploys every commit since the last deployment.

`bin/deploy-ci` deploys only a push to `main` or a manual
run in the settings' repository, and only a revision that `main` contains.
It requires the host's kit to match, downloads and deletes the artifact,
uploads it, and checks again that `main` contains the revision and that
production hasn't moved on. On the host, `deploy-release`, under the deploy
lock:

1. Rechecks the kit and archive, refuses when the hosted-apps list doesn't
   name the app, and runs `SERVICE-backup.service` first when the app has
   one and a release is active.
2. Checks that `/etc/caddy/Caddyfile` has `ops/Caddyfile`'s sites, stopping
   with `HOST CONFIGURATION DRIFT` before changing anything when it doesn't.
3. Extracts the release and runs the `activation` commands in it, sandboxed
   as the app's user, each stopped after 15 minutes. A failure here leaves
   the active release and its units untouched.
4. Installs the units and journal settings, removing units the settings no
   longer name, links the [isolation](#isolation) generator, reloads
   systemd, switches `/opt/SERVICE/current` to the release, and restarts the
   units.
5. Requires the health path on the loopback port to answer 2xx with every
   unit active, then 15 seconds without any unit restarting. Otherwise it
   switches back, restores the previous units and journal settings, restarts,
   and verifies the previous release. Activation commands such as migrations
   are never reversed, so keep them compatible with the previous release.
6. Fails when another hosted app's or a shared unit's state changed during
   the deployment, writing their states to the root-only
   `/var/lib/SERVICE-deploy/other-units.txt`.

`bin/deploy-ci` then requires `publicUrl` plus `healthPath` to answer
through Caddy before the host removes old releases. A deployment of the
active revision verifies its health without extracting it again, restarting
its units first when they are unhealthy, as after fixing a secret. One
deployment runs at a time; a newer run replaces a waiting one. A failed step
prints the reason and how to retry; most need **Re-run all jobs**, because
the artifact is gone. The deployment's output, activation commands'
included, appears in the public Actions log, so those commands must never
print secrets.

## Skipping a deployment

On a push to `main`, `bin/deployment-decision` skips the deployment only
when every commit since the last successful production deployment ends with
both trailers, named for the service with its first letter capitalized:

```text
Groceries-Deploy: skip
Groceries-Deploy-Reason: documentation only
```

Use them only for commits that change nothing the release or the kit holds.
A manual run always deploys, and a pull request never does.

## Isolation

Each app runs as its own unprivileged user, listens only on `127.0.0.1`,
reads its secrets from a root-only `/etc/SERVICE/app.env` that systemd loads
for it, and runs in a sandbox: a read-only system, private `/tmp` and
devices, no capabilities, a system-call filter, and, for a static binary, no
writable executable memory. Its deploy key can run only the receiver.

Every unit and release command also hides every other hosted app's paths,
generated from one list on the host, `/etc/vps-infra/hosted-apps.json`,
which jubishop/vps-infra installs from its hosted-apps inventory
([jubishop/vps-infra#67](https://github.com/jubishop/vps-infra/issues/67)):

```json
{
  "shared": {"paths": ["/var/lib/caddy"], "units": ["caddy.service"]},
  "apps": {
    "groceries": {"paths": ["/opt/groceries", "/etc/groceries", "/var/lib/groceries"], "units": ["groceries-web.service"]}
  }
}
```

The list lives on the host, not in each app's repository, so adding an app
there protects every other app without a release of each one; copies in each
repository drift (decided from evidence, 2026-12-16). The kit links its
isolation generator as `/etc/systemd/system-generators/SERVICE-isolation`;
at every `systemctl daemon-reload`, it writes a drop-in for each of the
app's units with `InaccessiblePaths=` for the shared paths and every other
app's paths, never its own. Release commands get the same paths.

Isolation fails closed. Each unit asserts that its drop-in exists, so when
the list is unreadable or doesn't name the app, the generator writes nothing
and the units refuse to start; deployments and release commands refuse too.
A unit's namespace is set when it starts, so after the list changes, reload
systemd and restart the running units whose drop-ins changed. When adding an
app, install the list after the app's first `bin/install-deploy-kit` creates
its paths, since a unit hides only paths that existed when it started.

## Recovery

- **Kit mismatch:** install the kit for the failed revision with
  `bin/install-deploy-kit`, then **Re-run all jobs**.
- **Host configuration drift:** copy the app's site from `ops/Caddyfile` to
  the host's `/etc/caddy/Caddyfile`, reload Caddy, then **Re-run all jobs**.
- **Rolled back:** the previous release is serving; read the app's journal
  with `journalctl --namespace=NAMESPACE`, fix the release, and push.
- **Production down** (`bin/deploy-ci` exits after the host reports status
  69): activation failed and no healthy release is running, as on a failed
  first deployment. The candidate stays in `/opt/SERVICE/releases` with its
  `.deployment-pending` marker. Read the journal, fix the cause, such as a
  missing secret, and **Re-run all jobs**, which restarts the release, or
  deploy a fixed revision; or point `/opt/SERVICE/current` at a release that
  worked and run `systemctl restart` on the app's units.
- **Public check failed:** the host's release is healthy on loopback, so
  check Caddy and DNS. The release stays active, and the next deployment
  removes old releases.
- **Another app's state changed:** compare the states in
  `/var/lib/SERVICE-deploy/other-units.txt` on the host, and retry once that
  app is steady.
- **No active release with releases present:** point `/opt/SERVICE/current`
  back at the release that was active, as a relative link such as
  `releases/REVISION`, or on a new host whose first extraction was
  interrupted, remove the incomplete release from `/opt/SERVICE/releases`,
  then retry.
