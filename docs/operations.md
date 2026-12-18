# Operations

This runbook covers the node as a whole: unlocking and locking the volumes, deploying the
platform, checking its health, rolling it back, database dumps, rebuilding the node from
sources, the bulk disk, and the originals copies and their restore. Read it before any step
on the node; the steps that belong to one part (bot, Mac, runs service, deployer) live
in that part's document, listed in [Steps for each part](#steps-for-each-part). Steps that cannot
be undone or touch a secret need the owner's go first, as `AGENTS.md` says.

## Run it

For a fresh node, follow [Rebuilding the node](#rebuilding-the-node). On the running node,
connect with `ssh homelab` and unlock with `sudo data-volume.sh unlock` after each boot.
The main passphrase opens `/srv/homelab`; its root-only key then opens `/srv/homelab-bulk`.
Docker and containerd start next, then `homelab-data.target` and its three client services.
`lock` stops the clients, Docker/socket and containerd before unmounting and closing bulk,
then main. `status` reports both mounts and the runtime units. A partial unlock can be retried.
The Telegram bot, watchdog and alerts remain available while locked.

All clients put fetchable/rebuildable files (models, downloads, generated images) under
`/srv/homelab-bulk/<client>/`. Databases, originals, corpus and the bot inbox stay on `/srv/homelab`;
the encrypted copy includes each `*-data/originals/` directory and, when present, the bot inbox at
`frontline/inbox/`. Other frontline state is excluded. Models default to
`/srv/homelab-bulk/models`, including both embedding servers. Docker uses
`/srv/homelab-bulk/docker`, containerd uses `/srv/homelab-bulk/containerd`. The default Docker
builder enables periodic GC with a 50 GB target; this is not a filesystem quota and active
builds can temporarily exceed it. See [Docker GC](https://docs.docker.com/build/cache/garbage-collection/)
and [the separate image store](https://docs.docker.com/engine/storage/containerd/).

## Deploy the platform

The agent uses `ssh homelab-agent`, which has root through sudo. Proceed within the owner's
approved task; the exceptions requiring approval are in `AGENTS.md`. Before a restart, check
that no med-ask ingest or continuous Mac model calls are running, as described in
[Mac bulk embedding serving](mac.md#mac-bulk-embedding-serving). Deploy by running
`git pull --ff-only` by hand in `/srv/homelab/homelab-v2`, then
`sudo systemctl restart homelab.service`, which rebuilds the images from that checkout and
starts the stack; the unit never pulls. Host-file installation is explicit and separate: see
[Installing host files](host-files.md). The gateway's configuration and hooks are mounted from
the checkout, so a restart applies them.

Postgres has a fixed address on the default network and host services may rely on it; every
network in `compose.yaml` has a fixed subnet. The shared `homelab-models` network sits outside
Docker's default address pools so that another project starting in parallel cannot take the
default network's range and stop the stack from starting.

### Remove the old host runner

`runs` is the only execution path; the stopped host runner and its files are no longer in
`node/`. Run this once on a node that still has them, after the merge that removed them, as root
with submissions idle. Run the lines one at a time; a nonzero exit means stop and resolve it
before going on. The removed files
remain in git history if a later investigation needs them.

```bash
sudo -i
cd /srv/homelab/homelab-v2
git pull --ff-only
! systemctl is-active --quiet homelab-task-runner.service
systemctl disable homelab-task-runner.service
ls -l /etc/systemd/system/homelab-task-runner.service /usr/local/sbin/homelab-task-runner /usr/local/sbin/homelab-task-run /etc/tmpfiles.d/homelab-task-run.conf /run/lock/homelab-task-run.lock
rm /etc/systemd/system/homelab-task-runner.service
rm /usr/local/sbin/homelab-task-runner /usr/local/sbin/homelab-task-run
rm /etc/tmpfiles.d/homelab-task-run.conf
systemctl daemon-reload
rm /run/lock/homelab-task-run.lock
docker compose up -d --wait --wait-timeout 120 runs
test "$(docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$(docker compose ps -q runs)")" = 'running healthy'
! docker inspect --format '{{range .Mounts}}{{.Destination}} {{end}}' "$(docker compose ps -q runs)" | grep -E '/run/host-(services|locks)'
! docker compose logs --no-log-prefix runs | grep -E 'legacy_|host_run_lock|manual_run_active'
exit
```

`docker compose up` recreates `runs` because its mounts changed. Then have one run deliver
through the run API, as after any deploy.

## Check health

`curl -fsS http://127.0.0.1:8000/health` must return `"status":"ok"` with the version, the
purposes and the models base URL. `sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml ps`
shows each service and its healthcheck. The [management reads](#management-reads) report routes
and provider state without calling a model. The services log to journald, by container name.

## Roll back the platform

Check out the preceding commit in `/srv/homelab/homelab-v2` and restart `homelab.service`.
Stored records stay as they are: startup schema steps are idempotent and nothing deletes data.
Return to `main` with `git switch main` and `git pull --ff-only` once the fix is merged.
A part with its own rollback (bot, launcher, deployer, runs service) follows its document.

## Develop locally

On the Mac, development needs no services:

```bash
uv sync
uv run pytest
```

On a Docker host, provision `.env` and both gateway secrets as described in step 10 of
[Rebuilding the node](#rebuilding-the-node), then run:

```bash
docker compose up -d --build
docker compose exec api homelab routes
docker compose exec api homelab eval
```

## Steps for each part

| When you | Follow |
|---|---|
| change or install a file under `node/` | [Installing host files](host-files.md) |
| update the Telegram bot, its inbox helper, order endpoint or `/backup` | [Operating the bot](telegram-bot.md#operating-the-bot) |
| install or update the Mac tools, router, profiles or menu bar app | [Mac worker](mac.md#install-and-update-the-mac-tools) |
| install the CLI fence, the launcher or its `task` profile | [Install the fixed fence launcher](#install-the-fixed-fence-launcher) |
| provision or enable the `runs` service | [Runs service](runs.md#runs-service) |
| update the task image or requeue a stopped task | [Coding tasks in a container](runs.md#coding-tasks-in-a-container) |
| provision run keys or change a key's repository policy | [Key file and repository policy](run-api.md#key-file-and-repository-policy) |
| install or roll back the application deployer | [Install host files](deployer.md#install-host-files) |
| change the code context server's repositories | [Code context server](node.md#code-context-server) |
| operate video jobs or check media accounting | [Operating video jobs](gateway.md#operating-video-jobs) |
| check image cost alerts | [Using the gateway](gateway.md#using-the-gateway) |

## Database dumps and restore checks

The daily `homelab-dump.timer` dumps every non-template database in
`homelab-postgres-1` as user `homelab` to
`/srv/homelab/homelab-v2-data/originals/postgres/<database>-<date>.dump`.
This includes `homelab` and `factory`; `homelab-<date>.dump` keeps its existing name.
Each custom-format dump is written to a temporary file with mode 0640, fsynced and
atomically replaced under the shared lock. Seven dated dumps are retained per database;
one database's failure fails the run, so the deployer stops before migration.
Earlier databases' completed dumps remain if a later database fails.
The nightly encrypted originals copy includes the whole folder.

Run `sudo homelab-dump` for an immediate dump, or `sudo homelab-restore-check` to take
fresh dumps and check today's dump of every non-template database, each in its own
network-isolated temporary container. It compares table names and row counts, stopping
at the first difference and naming the database. Each temporary container is removed
after its check, including on failure. Both helpers print `ok` only on overall success.
The existing `sudo homelab-restore-check <dump-path>` remains a single-dump check against
the live `homelab` database. Changes to live databases while the check runs can cause
a count difference; repeat during a quiet period.
A dump is not a substitute for testing a full application recovery.

Install these helpers from the merged tree after showing both diffs (exit 1 means differences):

```sh
sudo diff -uN /usr/local/sbin/homelab-dump node/usr/local/sbin/homelab-dump
sudo diff -uN /usr/local/sbin/homelab-restore-check node/usr/local/sbin/homelab-restore-check
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-dump node/usr/local/sbin/homelab-restore-check /usr/local/sbin/
```

## Health alerts

`homelab-health.timer` runs `homelab-health.service` five minutes after boot and every 10
minutes. The check only reads: Docker, `systemctl show`, file system sizes and the two executor
login files. It reports, once two checks in a row see a problem, in one plain message per
check; when a reported problem is gone, one recovery message follows. Four parts run one after
the other; a part that cannot run leaves its open problems as they were, the others still
report, and the unit fails at the end.

- **Containers:** a watched compose service whose container is missing, not running,
  restarting or unhealthy (`starting` is fine). Watched services are `{project: [services]}`
  in `/etc/homelab-health/watch.json` plus the optional node-only
  `/etc/homelab-health/watch.local.json` (same format, `root:root` `0644`, never committed)
  for the private applications. A test compares the watch list with the files defining the
  local services.
- **Disks, timers and logins** come from `/etc/homelab-health/checks.json` plus the optional
  node-only `/etc/homelab-health/checks.local.json` (same shape, `root:root` `0644`, never
  committed), where an entry replaces or adds that one key: `disks` maps a mount point to
  the least free space in percent, `timers` maps a timer to the most hours since its last
  start, `logins` maps `claude` or `codex` to the days of warning before a recorded end.
  A disk is reported when its free space or free inodes are under the limit or the path is not
  a mount point, and solved when both are 5 points above the limit. A timer is reported when
  it is not active or its last start is older than its limit (the time since the boot counts
  when it has not fired); its service is reported separately when its `Result` is not
  `success` and it has no `OnFailure=`. A login is reported when its file is missing,
  unreadable or holds no refresh token, when the Claude end recorded in it is nearer than the
  limit, and again, as its own problem, when that end has passed. The Codex login records no
  end. The script takes only the presence of the refresh token and the end time from these
  files and never stores, sends or logs anything else. To renew a login, run on the node
  `sudo homelab-fence login claude` or `sudo homelab-fence login codex`.
  A test compares `checks.json` with the `*.timer` files, so a new timer must be added there
  or named as an exception in the test.

A malformed file, an unreadable Docker or `systemctl`, or a failed send fails the unit, which
alerts as `homelab-notify@health.service`; an unsent problem or recovery is retried at the
next check. Open problems are in `/var/lib/homelab-health/state.json` (`0600`); the "since"
time is the first check that saw the problem. The unit holds `CAP_DAC_READ_SEARCH` because the
login folders are `0700` and belong to service users. With the data volume locked the check
does nothing.

**The outside watcher.** Every alert above starts on the node, so a node that is off, offline,
without a working bot token, waiting for the passphrase after a restart, or with a stopped
check tells nobody. The last step of a complete check therefore sends one request to a check at
a hosted heartbeat service. The check is complete when all four parts ran and every message
was delivered; a reported open problem does not stop it. None is sent after a failed part or
send, or with the data volume locked. The service alerts the owner through its own channels
when no signal has come for 20 minutes: **an alert from the outside watcher means the node
has not completed a check for 20 minutes**: it is off, offline, locked, or its check is
failing or stopped; look at the node, not at Telegram. The interval is 10 minutes so that a
signal fits the period. Two checks in a row still decide, so a failure arrives within 20
minutes.

The address of the check is a secret: whoever has it can report the node alive. It stands
alone, on one line, in `/etc/homelab-health/heartbeat-url` (`root:root` `0600`, node-only,
never committed). The script accepts one `https://` address without spaces, up to 300
characters; without the file it sends nothing and logs `homelab-health: no heartbeat address`,
and a file it cannot accept gives `homelab-health: heartbeat address refused`. The request is a
GET with the user agent `homelab-health`, 10 seconds, at most two attempts, no redirect
followed; any answer from 200 to 299 is success. A failure logs
`homelab-health: heartbeat failed: <error class>` and does not fail the unit, because the
outside service is then the one to report the silence. No state is kept about the signal and
nothing about it goes to Telegram.

To create the check, make a check at healthchecks.io with a period of 10 minutes and a grace
time of 10 minutes, and connect the channels the owner wants. The owner types its address on
the node:

```bash
cd /etc/homelab-health
sudo sh -c 'umask 77; cat > heartbeat-url'
```

then pastes the address, Enter, Ctrl-D. To test, run `sudo systemctl stop homelab-health.timer`,
wait 25 minutes for the alert, then `sudo systemctl start homelab-health.timer`. To roll back,
remove `/etc/homelab-health/heartbeat-url` and pause the check at the service; install the
previous script and timer from git to return to a 15-minute interval.

Install the script, the watch list, the checks list and the two units as in step 6 of
[Rebuilding the node](#rebuilding-the-node), after showing each diff, then:

```bash
sudo systemd-analyze verify /etc/systemd/system/homelab-health.service /etc/systemd/system/homelab-health.timer
sudo systemctl daemon-reload
sudo systemctl enable --now homelab-health.timer
sudo systemctl start homelab-health.service
systemctl status homelab-health.service --no-pager
sudo systemd-analyze security homelab-health.service --no-pager
```

To test a container, stop a watched one and expect one message within 20 minutes; start it and
expect the recovery message at the next check. Start the service by hand to shorten the wait;
two starts in a row count as two checks. To test a disk, timer or login, put a limit that is
sure to be crossed (a disk at `100`, a timer at `0`, a login at `3650`) in
`/etc/homelab-health/checks.local.json`, start the service twice, then remove the entry and
start it once for the recovery message.

```bash
sudo docker stop deployer-factory-ui-1
sudo systemctl start homelab-health.service; sudo systemctl start homelab-health.service
sudo docker start deployer-factory-ui-1
sudo systemctl start homelab-health.service
```

To roll back, `sudo systemctl disable --now homelab-health.timer`, then remove the script, the
units, `/etc/homelab-health` and `/var/lib/homelab-health` and reload units. To roll back only
the new checks, install the previous script and unit from git and remove `checks.json`.

## Lost network address

`homelab-netwatch.timer` starts five minutes after boot and checks every minute, including
while the data volume is locked. Healthy means a default IPv4 route and a global IPv4 address
on a non-loopback link. After five consecutive unhealthy checks, it asks networkd to
reconfigure each networkd-managed link with carrier (`LOWER_UP`) and no global IPv4 address,
then resets the count. A healthy check also resets the count. It never restarts a service or
the machine, changes network configuration, or sends a message.
Before repairing, it reads `networkctl list --json=short` and skips links whose
`AdministrativeState` is `unmanaged` or missing. Docker's unmanaged links are left alone.

The count and repaired links are in `/var/lib/homelab-netwatch/state.json` (`0600`); a missing
or corrupt file starts at zero. Each `ip` call and `networkctl list --json=short` has a
10-second limit; each `networkctl reconfigure` has 30 seconds. Command failures are logged
without command output, fail the unit, and leave the next timer check to try again. A failed
repair does not stop repairs on other links. The service runs as root with no capabilities:
networkd authorizes root through D-Bus and performs the privileged change itself.

Read `journalctl -u homelab-netwatch` for `homelab-netwatch: no address for 5 min; reconfigured
<link>` per successful repair and, once healthy after a repair, `homelab-netwatch: address
back on <link(s)>` naming the links that now have addresses. No address values are logged.

After merge and the owner's GitHub review, install the three files following
[Installing host files](host-files.md) (show each installed-file diff before copying), using
the install and validation lines in [Rebuilding the node](#rebuilding-the-node). Reload units,
then run `sudo systemctl enable --now homelab-netwatch.timer` and
`sudo systemctl start homelab-netwatch.service`. Check a healthy run with
`systemctl status homelab-netwatch.service` and the journal; a healthy run without a preceding
repair is silent. Roll back with `sudo systemctl disable --now homelab-netwatch.timer`;
retain the state and restore any previous files from the host-file backup, then reload units.

The owner's post-merge drill can interrupt SSH. First schedule a safety repair with
`sudo systemd-run --unit=homelab-netwatch-safety --on-active=15min networkctl reconfigure <wifi link>`.
Only after confirming the safety timer is scheduled, remove the Wi-Fi IPv4 address with
`sudo ip -4 addr flush dev <wifi link>`. Reconnect and check that netwatch reconfigured the
link within six minutes and the address returned, then cancel the safety timer with
`sudo systemctl stop homelab-netwatch-safety.timer`. If netwatch fails, the safety repair
reconfigures the link after 15 minutes; keep console access available if DHCP still fails.

## Node file drift

`homelab-drift.timer` checks the checkout's git-tracked `node/` files against their installed
paths ten minutes after boot and hourly. It compares content SHA-256; for `/etc/fstab` and
`/etc/crypttab`, every non-empty repository line must occur in the installed file, which may
contain extra lines. Missing, non-regular or unreadable installed files differ. A drift seen
on two consecutive checks is sent once; a recovery follows when it matches again. Failed sends
are retried. Open drifts are in `/var/lib/homelab-drift/state.json` (`0600`). A locked data
volume skips the check. An unreadable or missing checkout fails the unit. The unit holds
`CAP_DAC_READ_SEARCH` because the checkout sits under a directory root does not own.

From the checkout, show each diff before installing (exit 1 means different; other errors stop
installation), then install the script, notifier and units:

```bash
sudo diff -u /usr/local/sbin/homelab-drift node/usr/local/sbin/homelab-drift
sudo diff -u /usr/local/sbin/homelab-notify.sh node/usr/local/sbin/homelab-notify.sh
sudo diff -u /etc/systemd/system/homelab-drift.service node/etc/systemd/system/homelab-drift.service
sudo diff -u /etc/systemd/system/homelab-drift.timer node/etc/systemd/system/homelab-drift.timer
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-drift /usr/local/sbin/homelab-drift
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-notify.sh /usr/local/sbin/homelab-notify.sh
sudo install -m 0644 -o root -g root node/etc/systemd/system/homelab-drift.service node/etc/systemd/system/homelab-drift.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/homelab-drift.service /etc/systemd/system/homelab-drift.timer
sudo systemctl daemon-reload
sudo systemctl enable --now homelab-drift.timer
sudo systemctl start homelab-drift.service
sudo systemd-analyze security homelab-drift.service --no-pager
```

For a new file, compare with `/dev/null` instead of its missing installed path. Follow the
backup and validation steps in [Installing host files](host-files.md#steps).

## Rebuilding the node

The drift check installation and its checkout access are described in [Node file drift](#node-file-drift).

Recovery is a rebuild from sources. No node backup exists or will be made. Host files come
from `node/`, code from this public GitHub repository, and Brain notes from their own GitHub
repository through the owner's Mac clone. Brain is copied from the Mac; originals can be restored from an encrypted originals copy
(see [Restoring originals from a copy](#restoring-originals-from-a-copy)). The corpus can
also be copied from the owner’s Mac;
Postgres is derived by re-ingesting, models are fetched upstream, and secrets are re-issued.
The rebuilt node never clones Brain. Optional planning reads use a separate read-only GitHub
deploy key; the public application checkout needs no GitHub credential. The stack unit builds
the checked-out code at start; it does not pull updates.

The weekly archive also carries `/srv/homelab/frontline/inbox` at `frontline/inbox` when that
directory exists. Restore it using the ownership and modes in the restore procedure; the
planning clone, orders and markers are rebuilt or transient and are not in the archive.

This procedure describes the node verified on 2026-10-05: Ubuntu 26.04.1 LTS, kernel 7.0,
systemd 259, Docker 29.8 with Compose v5.5, and Tailscale 1.102. Vendor apt repositories supply
Docker and Tailscale; check the versions available when rebuilding. These commands have not
been rehearsed. Run them only during an owner-authorized rebuild, stopping on any error.
Commands run on the node as `aleix` unless marked **on the Mac**. Replace angle-bracket
placeholders locally; never commit their values. Keep the local console available until both
SSH accounts work through Tailscale.

1. **Install Ubuntu and choose the system disk.** In the Ubuntu Server 26.04.1 LTS installer,
   select the **Samsung MZ7TY256, 238.5 GiB**, by model and size. Never identify the target by
   `sda` or `sdb`: kernel names can swap between boots. Leave an existing encrypted **Micron MTFDDAV512TBN,
   476.9 GiB** untouched; recover it using its independent passphrase as described below. **Choosing the wrong disk in the installer
   is the one irreversible mistake in this procedure: the installer destroys that disk's
   data.** Check the model and size again before confirming the partition changes.

   Use three partitions on the Samsung: 1 GiB EFI at `/boot/efi`, 2 GiB at `/boot`, and the
   remainder as an LVM physical volume in `ubuntu-vg`. Create only `ubuntu-lv`, 64 GiB,
   mounted at `/`; leave at least 128 GiB free in the VG for step 2. Create the owner's
   `aleix` login with sudo access and select OpenSSH server. Configure Wi-Fi on `wlp1s0`
   with the Wi-Fi name and passphrase from the owner's password manager. Ubuntu's installer
   writes the private netplan; it is never copied into this repository. `eno1` is optional.
   After boot, verify the target layout and install the host utilities used below:

   ```bash
   lsblk -o NAME,MODEL,SIZE,TYPE,MOUNTPOINTS
   sudo vgs ubuntu-vg
   sudo lvs -o lv_name,lv_size ubuntu-vg
   sudo apt-get update
   sudo apt-get install ca-certificates curl git rsync openssh-server lvm2 cryptsetup ufw iw chrony polkitd python3 openssl age parted acl
   ```

2. **Create, format and register the encrypted data volume.** These commands apply only to
   the new, empty `data` LV in the Samsung's `ubuntu-vg`; do not run them on an existing
   volume. Create a new data-volume passphrase in the owner's password manager and enter
   it at cryptsetup's hidden prompts. No keyfile or UUID is recorded here.

   ```bash
   sudo lvcreate -L 128G -n data ubuntu-vg
   sudo cryptsetup luksFormat --type luks2 /dev/ubuntu-vg/data
   sudo cryptsetup open --allow-discards /dev/ubuntu-vg/data homelab-data
   sudo mkfs.ext4 /dev/mapper/homelab-data
   sudo cryptsetup close homelab-data
   sudo install -d -m 0755 -o root -g root /srv/homelab
   sudoedit /etc/crypttab /etc/fstab
   ```

   Add these managed entries, leaving Ubuntu's existing entries intact. Bulk stays closed
   until step 8 provisions or recovers it; its key path need not exist yet:

   ```text
   # /etc/crypttab
   homelab-data  /dev/ubuntu-vg/data  none  luks,noauto,discard
   homelab-bulk /dev/disk/by-id/wwn-0x500a07511802f8bd-part1 /srv/homelab/.keys/homelab-bulk.key luks,noauto
   # /etc/fstab
   /dev/mapper/homelab-data  /srv/homelab  ext4  noauto,nofail,x-systemd.device-timeout=10s  0  2
   /dev/mapper/homelab-bulk /srv/homelab-bulk ext4 noauto,nofail,x-systemd.device-timeout=10s 0 2
   ```

3. **Install and join Tailscale.** Use the [vendor's apt repository](https://pkgs.tailscale.com/stable/)
   for Ubuntu Resolute. Authenticate through the URL printed by `tailscale up`, using the
   owner's Tailscale account. The access policy lives in the admin console: verify that it
   permits the owner's Mac to reach this replacement node. Its policy, tailnet name, email
   and addresses stay outside this repository. Update the Mac's local `homelab` and
   `homelab-agent` SSH aliases to the replacement node's Tailscale hostname or address.

   ```bash
   curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/resolute.noarmor.gpg | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
   curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/resolute.tailscale-keyring.list | sudo tee /etc/apt/sources.list.d/tailscale.list >/dev/null
   sudo apt-get update
   sudo apt-get install tailscale
   sudo systemctl enable --now tailscaled.service
   sudo tailscale up
   tailscale version
   tailscale status
   ```

4. **Install Docker and Compose.** Use [Docker's Ubuntu apt instructions](https://docs.docker.com/engine/install/ubuntu/).
   On this fresh Ubuntu install, omit distro Docker packages. The signed repository below
   is the installed node's `docker.list` form of the vendor's repository configuration.

   ```bash
   sudo install -d -m 0755 /etc/apt/keyrings
   sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
   sudo chmod 0644 /etc/apt/keyrings/docker.asc
   echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
   sudo apt-get update
   sudo apt-get install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
   sudo systemctl disable --now docker.service docker.socket containerd.service
   sudo docker --version
   sudo docker compose version
   ```

5. **Create the accounts and their restricted SSH keys.** The owner is in `sudo` and
   `docker`. The agent has an interactive shell and journal access; its root sudo grant
   is installed in step 6. The bot is a system account with no login and no Docker group.

   ```bash
   sudo usermod -aG sudo,docker aleix
   sudo useradd --system --user-group --create-home --home-dir /home/homelab-agent --shell /bin/bash homelab-agent
   sudo usermod -aG systemd-journal homelab-agent
   sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin homelab-bot
   sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin homelab-task
   sudo apt-get install -y acl
   sudo setfacl -m u:homelab-task:--x /srv/homelab
   sudo install -d -m 0700 -o aleix -g aleix /home/aleix/.ssh
   sudo install -d -m 0700 -o homelab-agent -g homelab-agent /home/homelab-agent/.ssh
   sudo install -m 0600 -o aleix -g aleix /dev/null /home/aleix/.ssh/authorized_keys
   sudo install -m 0600 -o homelab-agent -g homelab-agent /dev/null /home/homelab-agent/.ssh/authorized_keys
   sudoedit /home/aleix/.ssh/authorized_keys /home/homelab-agent/.ssh/authorized_keys
   ```

   Put the owner's public login key from the Mac in the owner's file. In the agent's file,
   use its public key from the Mac with the restriction shown below, substituting the Mac's
   Tailscale addresses locally. Keep both `authorized_keys` files and all key material out
   of git. No outgoing GitHub key or GitHub SSH config is needed on the node.

   ```text
   from="<MAC-TAILSCALE-IPV4>,<MAC-TAILSCALE-IPV6>" <AGENT-PUBLIC-KEY>
   ```

   The installer generates new SSH host keys. Check their fingerprint at the node's console:

   ```bash
   sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```

   **On the Mac**, remove only the old known-host entry for the replacement node, compare
   the new fingerprint with the console, and test both logins before applying hardening or ufw:

   ```bash
   ssh-keygen -R '<NODE-TAILSCALE-HOST-OR-ADDRESS>'
   ```

   ```bash
   ssh homelab 'id'
   ssh homelab-agent 'id'
   ```

   Before applying SSH hardening, create `dictation-backup` and its root-controlled, restricted `authorized_keys` using the [mac-dictation repository's documentation](https://github.com/TelesforoAleix/mac-dictation); account and key provisioning belong there.

6. **Apply `node/` with its recorded modes.** Before the encrypted-volume clone exists,
   download the public merged `main` source archive to the owner's home. This is a bootstrap
   copy of committed files, not an installer script. Inspect each difference before copying;
   for an absent destination compare against `/dev/null`. The diff loop exits on an inspection
   error; exit status 1 from `diff` means a displayed difference. Keep vendor stock
   `/etc/ufw/before.rules`. Do not install the stale SSH `.bak-2026-09-12` file.

   ```bash
   mkdir -p "$HOME/homelab-host"
   curl -fsSL https://github.com/TelesforoAleix/homelab-v2/archive/refs/heads/main.tar.gz | tar -xz -C "$HOME/homelab-host" --strip-components=1
   cd "$HOME/homelab-host"
   while IFS= read -r source; do
     destination="/${source#node/}"
     if sudo test -e "$destination"; then
       sudo diff -u "$destination" "$source" || test "$?" -eq 1 || exit 2
     else
       diff -u /dev/null "$source" || test "$?" -eq 1 || exit 2
     fi
   done < <(find node -type f | sort)
   ```

   For an existing node updating only the bot order endpoint rule, use the merged clone
   at `/srv/homelab/homelab-v2`. Before copying, show the installed-file diff
   with `sudo diff -u /etc/ufw/user.rules node/etc/ufw/user.rules`
   (status 1 means differences). After reviewing it, run:

   ```bash
   sudo install -m 0640 -o root -g root node/etc/ufw/user.rules /etc/ufw/user.rules
   sudo ufw reload
   sudo ufw status
   ```

   Confirm TCP 8110 is allowed from `172.18.0.0/16`, then run the
   [container and Mac checks](telegram-bot.md#bot-order-endpoint). This update installs only `user.rules`;
   the other firewall files and IPv6 rules stay unchanged.

   Run the following only after reviewing all diffs. The commands use the modes recorded in
   [Installed modes](#installed-modes). Preserve the vendor's
   `root:polkitd` ownership and `0750` mode on `/etc/polkit-1/rules.d`.

   ```bash
   sudo install -d -m 0755 -o root -g root /etc/ssh /etc/ssh/sshd_config.d /etc/ufw /etc/docker /etc/sysctl.d /etc/profile.d /etc/sudoers.d /usr/local/sbin /opt/homelab-telegram-bot /opt/homelab-context /opt/homelab-task /opt/homelab-package-proxy /etc/homelab-task /etc/systemd/system
   sudo install -d -m 0755 -o root -g root /etc/systemd/system/homelab-notify@.service.d /etc/systemd/system/homelab-watchdog.service.d /etc/systemd/system/homelab-telegram-bot.service.d
   sudo install -d -m 0750 -o root -g polkitd /etc/polkit-1/rules.d
   sudo install -m 0600 -o root -g root node/etc/ssh/sshd_config.d/10-homelab-hardening.conf /etc/ssh/sshd_config.d/10-homelab-hardening.conf
   # user.rules accepts TCP 8110 from homelab_default (172.18.0.0/16).
   sudo install -m 0640 -o root -g root node/etc/ufw/after.rules node/etc/ufw/after6.rules node/etc/ufw/user.rules node/etc/ufw/user6.rules /etc/ufw/
   sudo install -m 0644 -o root -g root node/etc/docker/daemon.json /etc/docker/daemon.json
   sudo install -d -m 0755 -o root -g root /etc/containerd
   sudo install -m 0644 -o root -g root node/etc/containerd/config.toml /etc/containerd/config.toml
   sudo install -m 0644 -o root -g root node/etc/sysctl.d/99-homelab-swappiness.conf /etc/sysctl.d/99-homelab-swappiness.conf
   sudo install -m 0644 -o root -g root node/etc/profile.d/homelab-console-timeout.sh /etc/profile.d/homelab-console-timeout.sh
   sudo visudo -cf node/etc/sudoers.d/homelab-agent-v2
   sudo install -m 0440 -o root -g root node/etc/sudoers.d/homelab-agent-v2 /etc/sudoers.d/homelab-agent-v2
   sudo install -m 0644 -o root -g root node/etc/homelab-copy.recipient /etc/homelab-copy.recipient
   # Rehearsal install procedure: see The restore rehearsal below.
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-dump node/usr/local/sbin/homelab-restore-check node/usr/local/sbin/homelab-restore-rehearsal /usr/local/sbin/
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-copy /usr/local/sbin/homelab-copy
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-inbox /usr/local/sbin/homelab-inbox
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-context /usr/local/sbin/homelab-context
   sudo install -m 0644 -o root -g root node/opt/homelab-context/* /opt/homelab-context/
   sudo install -m 0644 -o root -g root node/opt/homelab-task/Dockerfile /opt/homelab-task/Dockerfile
   # Create the diff-only bind source before starting the API; leave the run store root-only.
   sudo install -d -m 0750 -o root -g 10001 /srv/homelab/task-runs/eval-diffs
   sudo install -m 0644 -o root -g root node/etc/homelab-task/github_known_hosts /etc/homelab-task/github_known_hosts
   sudo install -m 0644 -o root -g root node/opt/homelab-package-proxy/* /opt/homelab-package-proxy/
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-queue-notice /usr/local/sbin/homelab-queue-notice
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-image-cost-notice /usr/local/sbin/homelab-image-cost-notice
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-health /usr/local/sbin/homelab-health
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-netwatch /usr/local/sbin/homelab-netwatch
   sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-drift /usr/local/sbin/homelab-drift
   sudo install -d -m 0755 -o root -g root /etc/homelab-health
   sudo install -m 0644 -o root -g root node/etc/homelab-health/watch.json /etc/homelab-health/watch.json
   sudo install -m 0644 -o root -g root node/etc/homelab-health/checks.json /etc/homelab-health/checks.json
   sudo install -d -m 0700 -o root -g root /var/lib/homelab-copy
   sudo install -m 0755 -o root -g root node/usr/local/sbin/*.sh /usr/local/sbin/
   sudo install -m 0644 -o root -g root node/opt/homelab-telegram-bot/*.py /opt/homelab-telegram-bot/
   sudo install -m 0644 -o root -g root node/opt/homelab-telegram-bot/requirements.txt /opt/homelab-telegram-bot/
   sudo apt-get install -y python3-venv
   sudo python3 -m venv /opt/homelab-telegram-bot/.venv
   sudo /opt/homelab-telegram-bot/.venv/bin/python -m pip install --require-hashes -r /opt/homelab-telegram-bot/requirements.txt
   sudo chown -R root:root /opt/homelab-telegram-bot/.venv
   sudo chmod -R u=rwX,go=rX /opt/homelab-telegram-bot/.venv
   sudo /opt/homelab-telegram-bot/.venv/bin/python -c 'import telegram; print(telegram.__version__)'
   sudo install -m 0644 -o root -g root node/etc/polkit-1/rules.d/50-homelab-bot.rules /etc/polkit-1/rules.d/50-homelab-bot.rules
   sudo install -m 0644 -o root -g root node/etc/systemd/system/*.service node/etc/systemd/system/*.timer node/etc/systemd/system/*.target node/etc/systemd/system/*.socket /etc/systemd/system/
   sudo install -m 0644 -o root -g root node/etc/systemd/system/homelab-notify@.service.d/*.conf /etc/systemd/system/homelab-notify@.service.d/
   sudo install -m 0644 -o root -g root node/etc/systemd/system/homelab-watchdog.service.d/*.conf /etc/systemd/system/homelab-watchdog.service.d/
   sudo install -m 0644 -o root -g root node/etc/systemd/system/homelab-telegram-bot.service.d/*.conf /etc/systemd/system/homelab-telegram-bot.service.d/
   sudo install -d -m 0755 -o root -g root /etc/systemd/system/docker.service.d
   sudo install -m 0644 -o root -g root node/etc/systemd/system/docker.service.d/data-volume.conf /etc/systemd/system/docker.service.d/data-volume.conf
   sudo install -d -m 0755 -o root -g root /etc/systemd/system/docker.socket.d
   sudo install -m 0644 -o root -g root node/etc/systemd/system/docker.socket.d/data-volume.conf /etc/systemd/system/docker.socket.d/data-volume.conf
   sudo install -d -m 0755 -o root -g root /etc/systemd/system/containerd.service.d
   sudo install -m 0644 -o root -g root node/etc/systemd/system/containerd.service.d/data-volume.conf /etc/systemd/system/containerd.service.d/data-volume.conf
   sudo dockerd --validate --config-file=/etc/docker/daemon.json
   sudo containerd --config /etc/containerd/config.toml config dump >/dev/null
   sudo visudo -c
   sudo sshd -t
   sudo systemd-analyze --generators=yes verify /etc/systemd/system/homelab.service /etc/systemd/system/homelab-data.target /etc/systemd/system/homelab-notify@.service /etc/systemd/system/homelab-watchdog.service /etc/systemd/system/homelab-watchdog.timer /etc/systemd/system/homelab-telegram-bot.service /etc/systemd/system/homelab-bot-data-ready.service /etc/systemd/system/homelab-bot-data-released.service /etc/systemd/system/wifi-powersave-off.service /etc/systemd/system/homelab-copy-reminder.service /etc/systemd/system/homelab-copy-reminder.timer /etc/systemd/system/homelab-context-refresh.service /etc/systemd/system/homelab-context-refresh.timer
   sudo systemd-analyze verify /etc/systemd/system/homelab-image-cost-notice.service /etc/systemd/system/homelab-image-cost-notice.timer
   sudo systemd-analyze verify /etc/systemd/system/homelab-health.service /etc/systemd/system/homelab-health.timer
   sudo systemd-analyze verify /etc/systemd/system/homelab-netwatch.service /etc/systemd/system/homelab-netwatch.timer
   sudo systemd-analyze verify /etc/systemd/system/homelab-drift.service /etc/systemd/system/homelab-drift.timer
   sudo rm -f /etc/systemd/system/homelab-offsite.service.d/hotfix-tar.conf
   sudo systemd-analyze verify /etc/systemd/system/homelab-offsite.service /etc/systemd/system/homelab-offsite.timer
   sudo systemctl daemon-reload
   ```

   Install the pinned official rclone release (the version check must show v1.76.0):

   ```bash
   wget https://github.com/rclone/rclone/releases/download/v1.76.0/rclone-v1.76.0-linux-amd64.deb
   wget https://github.com/rclone/rclone/releases/download/v1.76.0/SHA256SUMS
   grep '  rclone-v1.76.0-linux-amd64.deb$' SHA256SUMS | sha256sum -c -
   sudo apt install ./rclone-v1.76.0-linux-amd64.deb
   sudo apt-mark hold rclone
   rclone version
   ```

   Then follow
   [Nightly originals copy to R2](#nightly-originals-copy-to-r2) to configure and verify the
   first upload and its failure alert before starting the enabled offsite timer.

   The context image and its private repository list are set up after Docker and the data
   volume are available, following [Code context server](node.md#code-context-server). Create
   `/etc/homelab-context/repositories` as `root:root` mode `0600` with the desired names.
   The task image pins the same uv version as CI through `pyproject.toml`; update both pins
   together. Then build the task image with `sudo docker build -t homelab-task:3 /opt/homelab-task`
   and approve its immutable id in `/etc/homelab-launcher/images` as described under
   [Launcher task profile](#task-launcher-profile).
   Compose creates `/srv/homelab/task-tokens` and `/srv/homelab/task-costs` on first start and the
   first run tightens both (`root:10001`, `0750` and `0770`), so LiteLLM can append costs; restart
   `homelab.service` after merging, since LiteLLM needs the new mount and `task_cost_dir`. The
   launcher creates the task folders under `/srv/homelab/task-work`; see
   [Coding tasks in a container](runs.md#coding-tasks-in-a-container). Compose builds `package-proxy`
   from the application clone; the copy in `/opt` only records what is installed.

   The bot environment stays on the root filesystem so it works before unlock. Venv
   directories are `0755`, data/Python files `0644`, and executable entry points `0755`,
   all `root:root`; the service can read but cannot modify it. For an update, first save
   the installed bot `.py` files and unit in a root-only rollback directory and show their
   diffs against the committed tree. Restore those files, run `systemctl daemon-reload`
   and restart `homelab-telegram-bot.service` to roll back. When reverting the planning feature,
   first disable and stop `homelab-bot-data-ready.service`, stop its release helper, then
   restore the prior bot files and unit, remove the two added hook unit files, reload units
   and start the bot. Keep the encrypted planning directory, key and config for recovery;
   deleting them is a separate owner decision. Restarting the Docker stack
   does not update this environment. Install every committed `.py` module, including
   `conversation.py`, `orders.py`, `order_listener.py`, `inbox.py`, `keeping.py` and
   `links.py`, together; the requirements remain unchanged.
   The inbox needs no new provisioning: the existing frontline writable directory holds
   its atomic item directories and opaque files. Follow [Bot inbox](telegram-bot.md#bot-inbox) for layout,
   caps, rollback and the owner's phone checks. Keep inbox data when reverting bot code.
   Install the root-owned inbox helper above from merged main after showing its installed-file
   diff and compiling it with the host Python; follow [Inbox helper over SSH](telegram-bot.md#inbox-helper-over-ssh)
   for Mac command checks and helper-only rollback. No bot restart is needed for helper changes.
   Install `homelab-queue-notice` from merged main after showing its installed-file diff
   (`sudo diff -u /usr/local/sbin/homelab-queue-notice node/usr/local/sbin/homelab-queue-notice`,
   using `/dev/null` if absent). Compile it with `/usr/bin/python3 -I` before installation.
   It is `root:root` `0755` in `/usr/local/sbin` (`root:root` `0755`); no static unit,
   daemon reload or bot restart is needed. The command starts a collected transient service
   with the existing bot account and TPM-sealed `LoadCredentialEncrypted` credential
   (`bot-token:/etc/homelab-telegram-bot/token.cred`), an eight-second runtime limit and no retry.
   `--task` changes the prefix to "Task: " and passes it to the `--send` step. Stdin is bounded to 16,384 characters; line breaks become spaces, controls are stripped,
   and the prefixed notice is capped at 1,000 characters. The shared sender's output is
   discarded so notice text cannot enter the journal. Validate the transient service properties
   with `systemd-analyze verify` before installing and test from the Mac:
   `printf '%s' 'Test notice; Mac queue notifications installed' | ssh homelab-agent sudo -n homelab-queue-notice`.
   Confirm arrival in the owner's private chat. To roll back, restore the prior helper
   (or remove it if newly installed); Mac sends fail closed and are dropped. Keep the bot,
   token and allowlist unchanged. The orchestrator installs the Mac tools and tests a failing job.
   The order listener uses the existing AF_INET permission and writable frontline directory;
   the unit changes only its networking comment. Before copying, show the installed-file diffs
   and save a dated root-only rollback copy of all installed bot modules and the unit. Verify
   the unit with `systemd-analyze verify`, reload and restart only the bot. Follow the
   [order endpoint contract](telegram-bot.md#bot-order-endpoint) for the owner's Tailscale policy step,
   port/address proof, curl checks and rollback; do not install a Mac runner here. After stack restart,
   verify `curl -fsS http://127.0.0.1:4000/v1/models` includes `frontline` and `ss -ltn`
   shows port 4000 only on `127.0.0.1`. Record the bot's active/restart state and unchanged
   security score (1.3), then check med-ask and image studio health. The owner checks natural
   questions, a follow-up, a changed topic, an explicit reply to an older answer, and a long
   `/slice` from their phone after the private `context_files` list is configured.

   Recreate the node-only `/etc/homelab-health/watch.local.json` for the private applications
   and, for their timers, `/etc/homelab-health/checks.local.json`
   (see [Health alerts](#health-alerts)); without them they are not watched. Also node-only:
   `/etc/homelab-health/heartbeat-url`, the address of the outside watcher's check
   (`root:root` `0600`), typed by the owner as that section shows; without it the node is not
   watched from outside.

   `--generators=yes` supplies the mount unit from fstab during verification. Vendor units
   may warn about removed directives; resolve failures in the recorded units before proceeding.

7. **Enable the host units, firewall and sysctl.** Keep a console and an existing SSH session
   open while reloading SSH and enabling ufw; verify a fresh connection from the Mac afterward.
   The recorded rules allow `tailscale0` and Wi-Fi 41641/udp, and the `DOCKER-USER` chain
   drops inbound Docker traffic from `wlp1s0` and `eno1` for IPv4 and IPv6. Leave ufw's stock
   `IPV6=yes` and `MANAGE_BUILTINS=no` in place.

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl reload ssh.service
   sudo systemctl disable docker.service docker.socket containerd.service
   sudo systemctl enable --now tailscaled.service chrony.service wifi-powersave-off.service
   sudo systemctl enable homelab-telegram-bot.service homelab-bot-data-ready.service homelab-watchdog.timer homelab-copy-reminder.timer homelab-context-refresh.service homelab-context-refresh.timer homelab-image-cost-notice.timer homelab-dump.timer homelab-health.timer
   sudo systemctl enable homelab-offsite.timer homelab-drift.timer homelab-netwatch.timer
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw default deny routed
   sudo ufw --force enable
   sudo ufw status verbose
   sudo iptables -S DOCKER-USER
   sudo ip6tables -S DOCKER-USER
   sudo sysctl -p /etc/sysctl.d/99-homelab-swappiness.conf
   iw dev wlp1s0 get power_save
   sudo mkdir -p /var/log/journal
   sudo systemd-tmpfiles --create --prefix /var/log/journal
   sudo journalctl --flush
   ```

   Persistent journaling lets the watchdog classify the previous boot. Bot and watchdog are
   enabled but not started before credentials exist; the watchdog timer first runs on the
   validation reboot. Defer enabling `homelab.service` until step 12: unlocking starts the
   data target, and the stack must not start before its clone and secrets exist. Do not enable
   `homelab-data.target` or `homelab-notify@.service`; the unlock script and failure handlers
   start them. Console logins now expire after 15 idle minutes; SSH sessions do not.
   **On the Mac**, verify the hardened logins and agent sudo access:

   ```bash
   ssh homelab 'id'
   ssh homelab-agent 'sudo -n true'
   ```

8. **Provision or recover bulk, then unlock both volumes.** Follow the disk procedure
   below. On a fresh rebuild, manually open and mount main first (its key directory does not
   exist yet), then provision blank bulk. On an existing bulk disk, never format it: use the
   owner's independent passphrase to open it, mount it, generate a replacement key on the new
   main filesystem and add that key with `cryptsetup luksAddKey`. Keep its passphrase slot.
   On this rebuild only, enter a root Bash shell and open main manually first:

   ```bash
   sudo -i
   bash
   set -euo pipefail
   cryptsetup open --allow-discards /dev/ubuntu-vg/data homelab-data
   mount /srv/homelab
   install -d -m 0755 -o root -g root /srv/homelab-bulk
   ```

   For **blank bulk only**, run the disk inspection and partition blocks in the bulk section
   below: set `DISK`, `PART`, `KEY` as shown there, run from `lsblk` through the `blkid` guard
   and `test ! -e "$KEY"`, then the whole partition/encrypt block. Skip the migration backup,
   copy, rename and cleanup blocks on a fresh rebuild. For **existing bulk**, use the recovery
   block instead; the owner types its independent passphrase. Never run blank-disk formatting
   on it. Both table entries were added in step 2. Exit the root shell before continuing.
   Once both mounts and the key are present, the usual command is resumable.

   ```bash
   sudo data-volume.sh unlock
   findmnt /srv/homelab
   ```

9. **Clone this repository and copy Brain from the owner's Mac.** The public code clone is
   root-owned and uses HTTPS without a GitHub credential. Brain is a copy of the Mac clone's
   working notes, excluding `.git`; keep the private repository URL and GitHub access on
   the Mac. Bring the Mac clone up to date before copying. The Brain directory stays
   owner-owned, and containers mount it read-only. Copy modes let the app UID read the notes.

   ```bash
   sudo git clone --branch main https://github.com/TelesforoAleix/homelab-v2.git /srv/homelab/homelab-v2
   sudo install -d -m 0775 -o aleix -g aleix /srv/homelab/brain
   sudo install -d -m 0755 -o root -g root /srv/homelab-bulk/models /srv/homelab/postgres
   sudo mkdir -p /srv/homelab-bulk/models/embed-large
   sudo chown 10001:10001 /srv/homelab-bulk/models/embed-large
   sudo chmod 0755 /srv/homelab-bulk/models/embed-large
   ```

   **On the Mac**, copy notes, including hidden note files but excluding Git metadata:

   ```bash
   rsync -a --chmod=D755,F644 --exclude='.git' '<MAC-BRAIN-CLONE>/' homelab:/srv/homelab/brain/
   ```

10. **Re-issue the secrets and provision the private allowlists.** Create a fresh gateway
    key with the owner's gateway account and budget, a random hexadecimal database password
    in the password manager, and a new Telegram bot token through BotFather. Enter keys and
    the password only at hidden prompts; never put them in shell arguments or history.
    `.env` holds the database password and four volume paths and is `root:root` `0600`.
    Optional `HOMELAB_MAC_VISION_URL` and `HOMELAB_MAC_EMBED_URL` both point to the Mac
    router on port 8090 and live only in this private `.env`, each ending in `/v1`; leave
    them unset for closed defaults.
    Restore them from the owner’s Mac serving configuration, never from Git.
    Create a separate gateway key used only for images and set its $20 monthly budget in
    Vercel. Both gateway keys are `root:10001` `0440`, mounted only into LiteLLM and read
    at startup. Never place either key in `.env`, Compose environment or configuration.

    ```bash
    sudo install -d -m 0700 -o root -g root /srv/homelab/homelab-v2/secrets
    sudo bash -c 'umask 077; read -r -s -p "new gateway key: " K </dev/tty; echo; test -n "$K" || exit 1; printf "%s" "$K" > /srv/homelab/homelab-v2/secrets/gateway_api_key'
    sudo chown root:10001 /srv/homelab/homelab-v2/secrets/gateway_api_key
    sudo chmod 0440 /srv/homelab/homelab-v2/secrets/gateway_api_key
    sudo bash -c 'umask 077; read -r -s -p "new image gateway key: " K </dev/tty; echo; test -n "$K" || exit 1; printf "%s" "$K" > /srv/homelab/homelab-v2/secrets/image_gateway_api_key'
    sudo chown root:10001 /srv/homelab/homelab-v2/secrets/image_gateway_api_key
    sudo chmod 0440 /srv/homelab/homelab-v2/secrets/image_gateway_api_key
    sudo bash -c 'umask 077; read -r -s -p "new hexadecimal database password: " P </dev/tty; echo; [[ "$P" =~ ^[[:xdigit:]]{32,}$ ]] || exit 1; printf "%s\n" "HOMELAB_DB_PASSWORD=$P" "HOMELAB_BRAIN_PATH=/srv/homelab/brain" "HOMELAB_CORPUS_PATH=/srv/homelab/homelab-v2-data/originals/corpus" "HOMELAB_POSTGRES_PATH=/srv/homelab/postgres" "HOMELAB_MODELS_PATH=/srv/homelab-bulk/models" > /srv/homelab/homelab-v2/.env'
    sudo chown root:root /srv/homelab/homelab-v2/.env
    sudo chmod 0600 /srv/homelab/homelab-v2/.env
    sudo install -d -m 0750 -o root -g homelab-bot /etc/homelab-telegram-bot
    sudo bash -c 'umask 077; read -r -s -p "new Telegram bot token: " T </dev/tty; echo; test -n "$T" || exit 1; printf "%s" "$T" | systemd-creds encrypt --name=bot-token --with-key=tpm2 --tpm2-pcrs="" - /etc/homelab-telegram-bot/token.cred'
    sudo chown root:root /etc/homelab-telegram-bot/token.cred
    sudo chmod 0600 /etc/homelab-telegram-bot/token.cred
    sudo install -m 0640 -o root -g homelab-bot /dev/null /etc/homelab-telegram-bot/allowlist
    sudo install -m 0640 -o root -g homelab-bot /dev/null /etc/homelab-telegram-bot/privileged-allowlist
    sudo install -m 0640 -o root -g homelab-bot /dev/null /etc/homelab-telegram-bot/restart-allowlist
    sudoedit /etc/homelab-telegram-bot/allowlist /etc/homelab-telegram-bot/privileged-allowlist /etc/homelab-telegram-bot/restart-allowlist
    sudo chown root:homelab-bot /etc/homelab-telegram-bot/allowlist /etc/homelab-telegram-bot/privileged-allowlist /etc/homelab-telegram-bot/restart-allowlist
    sudo chmod 0640 /etc/homelab-telegram-bot/allowlist /etc/homelab-telegram-bot/privileged-allowlist /etc/homelab-telegram-bot/restart-allowlist
    ```

    Enter numeric Telegram user/chat IDs obtained by the owner through Telegram locally,
    one per line in `allowlist`, with at least one recipient. `privileged-allowlist` may be
    empty; any IDs entered must also be in `allowlist`. `restart-allowlist` may be empty;
    `chrony.service` is the only restart permitted by the recorded polkit rule. The three
    files are private deployment settings, not sources recovered from the node. All secret
    values, addresses, tailnet names, emails, Wi-Fi names, chat IDs and UUIDs stay outside
    the repository. Only the owner-approved login name appears in SSH hardening.
    The token is TPM2-sealed without PCR binding; no plaintext token file is created.

    For optional planning reads, unlock the data volume first. Give the bot only traverse
    access to its parent and ownership of its own private directory; no membership in the
    owner's group is needed. Preserve all existing ACL entries:

    ```bash
    mountpoint -q /srv/homelab || exit 1
    sudo setfacl -m u:homelab-bot:--x /srv/homelab
    sudo install -d -m 0700 -o homelab-bot -g homelab-bot /srv/homelab/frontline
    sudo getfacl -p /srv/homelab /srv/homelab/frontline
    ```

    Generate a new ed25519 deploy key only if none exists. Never overwrite an existing key.
    Its private half remains root-owned and readable only by root and the bot's group.
    Register the public half on the private planning repository with **Allow write access
    unchecked**. Never copy the private half off the node:

    ```bash
    sudo test ! -e /etc/homelab-telegram-bot/planning_ed25519 || exit 1
    sudo ssh-keygen -q -t ed25519 -N '' -C frontline-readonly -f /etc/homelab-telegram-bot/planning_ed25519
    sudo chown root:homelab-bot /etc/homelab-telegram-bot/planning_ed25519
    sudo chmod 0640 /etc/homelab-telegram-bot/planning_ed25519
    sudo cat /etc/homelab-telegram-bot/planning_ed25519.pub
    ```

    Pin GitHub's published ed25519 host key in
    `/etc/homelab-telegram-bot/known_hosts`, owned `root:homelab-bot`, mode `0640`.
    Obtain it from [GitHub's SSH key documentation](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)
    over verified HTTPS and compare `ssh-keygen -lf` with the fingerprint published there;
    do not trust an unverified `ssh-keyscan` result. Git uses only this known-hosts file,
    strict host checking, this identity, no agent and no interactive authentication.

    Create `planning.json` as `root:homelab-bot` `0640`, and fill it privately using `sudoedit`.
    This is its schema with neutral placeholders, not deployable values:

    ```json
    {
      "repo_url": "git@github.com:<OWNER>/<REPOSITORY>.git",
      "branch": "<BRANCH>",
      "state_path": "<RELATIVE-STATE-PATH>",
      "outbox_path": "<RELATIVE-OUTBOX-PATH>",
      "export_dir": "<ABSOLUTE-EXPORT-DIRECTORY>",
      "poll_seconds": 60,
      "context_files": ["<RELATIVE-SUMMARY-PATH>"]
    }
    ```

    The four string keys are required. `repo_url` uses GitHub's SCP-style SSH syntax;
    `state_path` and `outbox_path` are relative to the optional absolute `export_dir`;
    without it they are relative to the clone. Reads cannot escape their root. Context files
    remain relative to the clone. The bot user needs read access to the export directory and
    its files. Missing or invalid state leaves inbox items and outbox notices available; slice
    status and orders report that scheduler data is unavailable. `poll_seconds` is optional,
    defaults to 60 and accepts integer values from 10 through 3600. `context_files` is an
    optional list of up to 16 relative text-file paths (default `[]`); the orchestrator adds
    the owner’s two summary files privately. Each must fit the 128 KiB file cap and together
    with pending work fit the 256 KiB context cap. Keep the actual repository
    identity, branch and both paths out of Git, tests, PRs, docs and logs.
    Optional `github_owner` is a GitHub user/organization name for approval PR links;
    omit it to show PR numbers without links. The data directory,
    key and known-hosts paths are fixed above. The config and SSH files stay on the root
    filesystem so missing or locked-volume planning never prevents boot-time status.

    After installing the committed bot modules and all three bot units, enable
    `homelab-bot-data-ready.service`, run `systemctl daemon-reload` and restart
    `homelab-telegram-bot.service`. The hook only refreshes access after future unlocks;
    the bot itself stays enabled at boot. Do not enable the release helper: the hook starts it
    only when the target stops. Record `systemd-analyze security
    homelab-telegram-bot.service` before and after (the reviewed sandbox scores 1.3), and run
    `systemd-analyze --generators=yes verify` on all three units. With no config, confirm the
    single not-configured journal line and working `/status`. With config, confirm
    `planning clone ready`, successful pulls and `planning outbox initialized lines=N;
    history skipped`; inspect only the numeric marker fields, never planning content in logs.
    Keep the marker with the clone on the encrypted volume. Have the owner check `/pending`,
    `/slice <id>` and a new event arriving once. After a reboot, `/status` must answer while
    locked; after unlock these read commands and notices must resume without a manual restart.
    Only this bot's files and units need deployment; the Docker stack is unaffected.

    For Telegram `/backup`, provision `/etc/homelab-telegram-bot/mac-listener-url` with the
    owner-confirmed `http://<MAC-TAILSCALE-IP>:8091` base URL (no action path). The address is
    private deployment data; never put it in Git, a PR, or logs. With the existing `homelab-bot`
    account/group provisioned, create the file, enter the URL using `sudoedit`, and set its mode:

    ```bash
    sudo touch /etc/homelab-telegram-bot/mac-listener-url
    sudo chown root:homelab-bot /etc/homelab-telegram-bot/mac-listener-url
    sudo chmod 0640 /etc/homelab-telegram-bot/mac-listener-url
    sudoedit /etc/homelab-telegram-bot/mac-listener-url
    ```

    The bot reads the file on each `/backup`; an absent file means not configured. Include the
    owner's ID in both bot allowlists to permit this privileged command. It makes one direct
    HTTP call with a 210-second timeout, without proxy, redirect or retry. No sudo/polkit grant
    or copy-file access is added. Install the Mac agent from the Mac section, after allowing
    only the node to reach TCP 8091 in the tailnet policy. Restart only the bot after updating
    its installed Python files; `homelab.service` needs no restart for this channel.

11. **Copy the corpus from the owner's Mac.** Create the destination on the unlocked volume:

    ```bash
    sudo mkdir -p /srv/homelab/homelab-v2-data/originals
    sudo chown 0:0 /srv/homelab/homelab-v2-data /srv/homelab/homelab-v2-data/originals
    sudo chmod 0755 /srv/homelab/homelab-v2-data /srv/homelab/homelab-v2-data/originals
    sudo install -d -m 0750 -o root -g root /srv/homelab/homelab-v2-data/originals/postgres
    sudo install -d -m 0755 -o root -g root /srv/homelab/homelab-v2-data/originals/corpus
    sudo install -d -m 0755 -o aleix -g aleix /srv/homelab/homelab-v2-data/originals/corpus/about-aleix
    ```

    **On the Mac**, copy `corpus.json` and `eval.json` directly onto the encrypted volume:

    ```bash
    scp '<MAC-CORPUS-DIRECTORY>/corpus.json' '<MAC-CORPUS-DIRECTORY>/eval.json' homelab:/srv/homelab/homelab-v2-data/originals/corpus/about-aleix/
    ```

    Back **on the node**, make the installed corpus root-owned and readable by the app.
    Compose mounts it read-only. Set `HOMELAB_CORPUS_PATH` in the private `.env` to
    `/srv/homelab/homelab-v2-data/originals/corpus`. On an existing node, copy with
    `sudo cp -a /srv/homelab/corpus /srv/homelab/homelab-v2-data/originals/`,
    verify contents and modes, then set the path. Check no med-ask ingest is running
    before restarting the stack. Verify the mount and eval before removing the old copy.

    ```bash
    sudo chown root:root /srv/homelab/homelab-v2-data/originals/corpus/about-aleix /srv/homelab/homelab-v2-data/originals/corpus/about-aleix/corpus.json /srv/homelab/homelab-v2-data/originals/corpus/about-aleix/eval.json
    sudo chmod 0644 /srv/homelab/homelab-v2-data/originals/corpus/about-aleix/corpus.json /srv/homelab/homelab-v2-data/originals/corpus/about-aleix/eval.json
    ```

12. **Start the stack and bot.** Enable the stack under the data target now that its inputs
    exist. First startup downloads Nemotron into `models` and the official Qwen3-Embedding-4B
    Q8_0 into `models/embed-large` (owned by `10001:10001` for its non-root server), and builds
    the app image. Both embedding servers are always on; wait for both model downloads and
    Postgres initialization. On an existing node, prepare that same subdirectory before deploy;
    if `HOMELAB_MODELS_PATH` is overridden, create it beneath that path. The worker
    creates Procrastinate's schema through the library's schema manager. The bot registers
    its command menu with Telegram; start its private chat from the owner's Telegram client.

    ```bash
    sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml config --quiet
    sudo systemctl enable --now homelab.service
    sudo systemctl start homelab-telegram-bot.service
    sudo systemctl start homelab-copy-reminder.timer
    sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml ps
    sudo systemctl is-active homelab.service homelab-telegram-bot.service
    ```

13. **Re-ingest both collections.** Postgres starts empty and is derived from these sources;
    nothing is restored from a database backup. Wait until the local embedding server is
    ready before running ingestion. The about-Aleix corpus takes under a minute; a full Brain
    ingest took 92 minutes on 2026-09-23. Allow the Brain command to finish in the SSH session.
    The per-command environment selects Brain without changing the default serving collection.

    ```bash
    sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml exec -T api homelab ingest
    sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml exec -T -e HOMELAB_ACTIVE_COLLECTION=brain api homelab ingest
    ```

14. **Prove the rebuilt node is back.** Health must return `"status":"ok"`. In Telegram,
    send `/ask <QUESTION-COVERED-BY-THE-CORPUS>` and verify a grounded answer with numbered
    sources. Trigger one test alert through the installed notifier and confirm its receipt
    in the owner's Telegram chat; the label is deliberate and does not fail the stack.

    ```bash
    curl -fsS http://127.0.0.1:8000/health
    sudo systemctl start homelab-notify@homelab.service
    sudo systemctl is-failed homelab-notify@homelab.service
    ```

    Expect `inactive` and exit status 1 from `is-failed` after a successful oneshot alert.
    Reboot only now, with the current boot saved in the persistent journal:

    ```bash
    sudo reboot
    ```

    Reconnect with `ssh homelab`, wait for the watchdog's 90-second boot delay, and confirm
    its Telegram notice says the data volume is `LOCKED`. Explicitly start the stack while
    locked to prove that neither runtime can start:

    ```bash
    data-volume.sh status
    sudo systemctl start docker.socket containerd.service
    systemctl is-active docker.service docker.socket containerd.service
    systemctl show docker.socket containerd.service -p ActiveState -p Result -p ConditionResult
    sudo journalctl -b -u homelab.service -u homelab-watchdog.service --no-pager
    ```

    Expect all three runtime units inactive (is-active exits nonzero),
    `Result=success`, `ConditionResult=no` on the two explicitly started units, and a journal entry
    showing the condition skip. Confirm `/status` still works and `/ask` reports the knowledge
    service down in Telegram. Finish by unlocking and checking health again:

    ```bash
    sudo data-volume.sh unlock
    curl -fsS http://127.0.0.1:8000/health
    ```

### After the numbered steps

With the stack running, restore the execution path in this order. Each part's document holds
the commands, diffs, probes and rollback.

1. Install the CLI fence and the fixed launcher with its `task` and `cli-inspect` profiles, following
   [Install the CLI fence](#install-the-cli-fence), including approval of its current image, and the sections after it. Task and CLI create/remove operations require root-owned
   work/run roots: group or other write is accepted only with the sticky bit (including
   Factory's existing 1733 roots); other writable or non-root-owned roots are refused. Run `sudo python3 tests/launcher_task_probe.py` (14 checks),
   and add `--private` with the private-repository credentials for the fifteenth check.
2. Provision the `runs` service, the launcher sandbox write allowance and the per-service
   secret copies using [Runs service](runs.md#runs-service), then enable it with
   [Enable runs and its roles](runs.md#enable-runs-and-its-roles). Restart every
   launcher socket client after the launcher socket. The node starts `runs` with the platform
   and enables `HOMELAB_RUN_ROLES=slice,cut,review,inspect`; `runs` is the only execution path.
3. Provision the run API's root-owned digest file with each key's repository policy using
   [Key file and repository policy](run-api.md#key-file-and-repository-policy). Preserve
   Factory's existing bearer key; the API alone receives the read-only key-file mount.
4. Install the application deployer first, then its manifests using
   [deployer.md](deployer.md#install-host-files), including the Factory manifest that starts
   `ui-readonly`. Complete the inspect MCP/proxy checks in the
   [launcher installation](#install-the-fixed-fence-launcher). Services are recreated on every switch.
   If an application install reports a
   differing host copy (including Factory's listed commands), copy the reviewed file to the
   reported host path using that application’s host installation procedure, then retry the install.

### Install the CLI fence

The fence's uv follows `required-version` in `pyproject.toml`, and a test keeps them equal.

After merge and the owner's go, install from the committed tree on the node. Keep the old
`factory-cli` command, images, proxy and networks installed for rollback. The new fence keeps
uid/gid 21000 (proxy 21001), the existing `/srv/factory/{work,runs,logins}` roots and logins;
no credentials are copied or changed. Its internal and egress networks use `172.29.0.0/16`
and `172.30.0.0/16`, with no published ports.

Show the installed-file diffs before copying (a missing destination is a new file), then install
root:root directories at 0755, configuration/Dockerfiles at 0644 and scripts at 0755:

```bash
sudo diff -ruN /opt/homelab-fence node/opt/homelab-fence
sudo diff -uN /usr/local/sbin/homelab-fence node/usr/local/sbin/homelab-fence
sudo diff -uN /usr/local/sbin/homelab-check-fence node/usr/local/sbin/homelab-check-fence
# Review the diffs above before continuing; diff exits 1 when files differ.
sudo install -d -m 0755 -o root -g root /opt/homelab-fence /opt/homelab-fence/cli /opt/homelab-fence/proxy
sudo install -m 0644 -o root -g root node/opt/homelab-fence/compose.yaml /opt/homelab-fence/
sudo install -m 0644 -o root -g root node/opt/homelab-fence/cli/* /opt/homelab-fence/cli/
sudo install -m 0644 -o root -g root node/opt/homelab-fence/proxy/* /opt/homelab-fence/proxy/
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-fence node/usr/local/sbin/homelab-check-fence /usr/local/sbin/
sudo docker compose -f /opt/homelab-fence/compose.yaml config --quiet
sudo docker build -t homelab-fence:1 /opt/homelab-fence/cli
sudo install -d -m 0755 -o root -g root /etc/homelab-launcher
sudo sh -ec 'touch /etc/homelab-launcher/images; chown root:root /etc/homelab-launcher/images; chmod 0600 /etc/homelab-launcher/images; id=$(docker image inspect --format "{{.Id}}" homelab-fence:1); grep -Fxq "$id" /etc/homelab-launcher/images || { [ -z "$(tail -c 1 /etc/homelab-launcher/images)" ] || printf "\n" >> /etc/homelab-launcher/images; printf "%s\n" "$id" >> /etc/homelab-launcher/images; }'
```

Run the next block only when the diff showed a change under `/opt/homelab-fence/proxy/` or in
`compose.yaml`, and only when no agent run is active, because recreating the proxy cuts every
active run's network.

```bash
sudo docker compose -f /opt/homelab-fence/compose.yaml build cli-proxy
sudo docker compose -f /opt/homelab-fence/compose.yaml up -d cli-proxy
```

```bash
sudo homelab-check-fence
```

Require all five PASS lines. For rollback, restore the previous fence files from their commit
and use the still-installed `factory-cli`; leave the existing roots and logins alone.

### Install the fixed fence launcher

The root helper runs fixed fence and task profiles for authorized callers.
The launcher, its data, host units/scripts, Compose files,
Dockerfiles, proxy allowlists, fence probe and `.github/` are guard files: changes require the
owner's review before merge. The permanent caller list is:

| uid | Caller | Allowed profiles |
|---|---|---|
| 0 | Root | `cli-run`, `chat`, `bundle`, `usage`, `task` |
| 21010 | Factory runner | `cli-run`, `bundle`, `usage` |
| 21011 | Factory chat service | `chat`, `cli-run`, `bundle` |
| 21020 | Execution service (`homelab-runs`) | `task`, `cli-run`, `bundle`, `usage`, `cli-inspect` |

`cli-inspect` uses the same mounts, limits, stdin and read-only options as `cli-run`.
It joins `homelab-fence` and `homelab-browse` in the existing `docker run` call using two
`--network` flags. Only `NO_PROXY` and `no_proxy` change, to `browser`, so the MCP endpoint
`http://browser:8931/mcp` bypasses the fence proxy; all other HTTP(S) traffic retains the proxy.
No other profile gains a network or proxy exception. Only uid 21020 may use this profile,
including for status/stop; root keeps its existing profile list.

For this update, after green CI, merge and owner review, stop Factory's runner before changing
its execution dependencies. Preserve the installed launcher, profiles, callers and Factory
manifest in a root-only backup; show their installed-file diffs and compile the launcher
before copying. Install the launcher and its metadata by the commands below, and the Factory
manifest by [the deployer runbook](deployer.md#install-host-files). Add `inspect` to the
node's existing `HOMELAB_RUN_ROLES` and restart the stack using
[Deploy the platform](#deploy-the-platform); the schema is reapplied at startup. Recreate
`browser` with `sudo docker compose up -d --force-recreate browser`, then reinstall Factory
so that `ui-readonly` starts. Restart socket clients after any socket restart.

From a uid-21020 `cli-inspect` container, require an MCP `initialize` response at
`http://browser:8931/mcp` and require that `https://example.com` still returns the proxy's 403.
Resume Factory's runner after these checks. On rollback stop inspect submissions, restore the
backed-up host files with their original modes after visible diffs, and restore the preceding
stack and Factory release by their runbooks. Preserve private run records and all volumes.

The chat service uses `bundle` to export a planning chat's commits after a turn.
Login remains an owner-terminal operation.

For a caller-list update on an existing installation, run from the node's committed,
merged tree. Show and review the installed-file diff before copying (exit 1 means a
difference; stop on an inspection error):

```bash
sudo diff -uN /etc/homelab-launcher/callers.json node/etc/homelab-launcher/callers.json
sudo install -m 0644 -o root -g root node/etc/homelab-launcher/callers.json /etc/homelab-launcher/callers.json
sudo systemctl restart homelab-launcher.service
```

After installing the chat service's `bundle` permission, verify that a planning chat
delivers a commit.

From the node's committed, merged tree, show these diffs before installing (exit 1 means a
difference; stop on an inspection error). The directory and configuration files are root:root
0755/0644; the locally generated `images` file is root:root 0600; scripts are 0755. Keep
`/srv/factory/{work,runs,logins}` as real directories, with root-controlled parent directories;
never replace an ancestor with a symlink. Keep logins at their existing 21000:21000, 0700.
The fence also accepts 0711 and the other modes in which group and others hold at most the
search bit (`mode & 0o066 == 0`: 0700, 0710, 0701, 0711); any read or write bit for group or
others, another owner or a symlink is refused. The parent `/srv/factory/logins` is root 0711
and the credential files keep their own 0600, so the search bit exposes no listing or content.

```bash
sudo diff -uN /usr/local/sbin/homelab-launcher node/usr/local/sbin/homelab-launcher
sudo diff -uN /usr/local/sbin/homelab-check-fence node/usr/local/sbin/homelab-check-fence
sudo diff -ruN /etc/homelab-launcher node/etc/homelab-launcher
sudo diff -uN /etc/systemd/system/homelab-launcher.socket node/etc/systemd/system/homelab-launcher.socket
sudo diff -uN /etc/systemd/system/homelab-launcher.service node/etc/systemd/system/homelab-launcher.service
# Review the diffs before continuing. No existing login is copied or modified.
getent group homelab-launch >/dev/null || sudo groupadd --system homelab-launch
sudo install -d -m 0755 -o root -g root /etc/homelab-launcher
sudo install -m 0644 -o root -g root node/etc/homelab-launcher/profiles.json node/etc/homelab-launcher/callers.json /etc/homelab-launcher/
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-launcher /usr/local/sbin/
# Install the updated homelab-check-fence using its CLI fence install command above.
for unit in homelab-launcher.socket homelab-launcher.service; do sudo install -m 0644 -o root -g root "node/etc/systemd/system/$unit" /etc/systemd/system/; done
# homelab-fence must already be installed beside the launcher; its pure builders are imported.
# Approve the image built by the CLI fence installation; repeat explicitly after a rebuild.
sudo docker image inspect --format '{{.Id}}' homelab-fence:1
sudo install -m 0600 -o root -g root /dev/null /etc/homelab-launcher/images
sudo sh -ec 'docker image inspect --format "{{.Id}}" homelab-fence:1 > /etc/homelab-launcher/images'
sudo systemd-analyze verify /etc/systemd/system/homelab-launcher.socket /etc/systemd/system/homelab-launcher.service
sudo systemctl daemon-reload
sudo systemctl enable --now homelab-launcher.socket
sudo homelab-check-fence
sudo homelab-check-fence --launcher
```

Require the original four PASS lines and ten launcher PASS lines. The new option is a root
orchestrator that starts short-lived offline containers as numeric uids 21998 and 21999,
with only the launcher socket mounted and its group added. It refuses to borrow an existing
account or configured caller. It temporarily allows uid 21998 all four profiles, restarts the
helper to load it, and uses disposable work/run folders and an empty Git commit. The four
profile probes print help, export the empty commit or discard the usage output; no model call
is made. It temporarily substitutes an unapproved id in `images` for the refusal probe,
restores both configuration files in `finally`, restarts the helper and removes its fixtures
and run metadata. No login contents are read by the orchestrator or changed. Run this probe
with no other launcher clients active. The permanent caller configuration is restored to
the caller list above afterward.

The service accepts one newline-terminated UTF-8 JSON object per Unix stream connection at
`/run/homelab-launcher.sock` (root:homelab-launch 0660). The complete line, including its
newline, is at most 65536 bytes. Duplicate keys, non-finite numbers, extra/missing fields and
wrong types are refused. Socket reads have a 30-second timeout. The kernel's `SO_PEERCRED`
uid selects allowed profiles from `callers.json`; a supplied uid is an unknown field. Profile
and caller changes take effect after restarting the service; image approval is checked per
launch. The tag must resolve to an approved sha256 id and Docker runs that id with pull disabled.
The configured layouts/limits must match the fixed builders; changing metadata cannot add a
profile, mount or network.

| Operation | Exact request fields besides `op` |
|---|---|
| `own`, `remove` | `role` (`work` or `run`), `folder_id` |
| `run`, profile `cli-run` | `profile`, `run_id`, `folders` (`work` and `run` ids), `tool` (`claude` or `codex`), `command` (argv), `exports` (list of repository export ids, possibly empty); optional boolean `read_only` and `stdin`, both default false |
| `run`, profile `cli-inspect` | The `cli-run` fields and defaults; uid 21020 only |
| `run`, profile `chat` | The `cli-run` fields plus positive integer `turn` (at most 2^63-1) |
| `run`, profile `bundle` | `profile`, `run_id`, `folders` (`work` and `run` ids), `branch`; optional boolean `stream` (default false) |
| `run`, profile `usage` | `profile`, `run_id` |
| `run`, profile `task` | `profile`, `run_id`, `work_id`, `shape`, `env`, `arguments` (see [task contract](#task-launcher-profile)) |
| `status`, `stop` | `run_id` |

IDs match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`. Work folders select one or two identifier parts
(such as `<work>` or `session-N/planning`) under `/srv/factory/work`, including for `own`
and `remove`; run folders select one to three identifier parts (such as `<run>`,
`<turn>/io` or `<scope>/<run>/io`) under `/srv/factory/runs`
with each part matching the identifier rule, and export ids select `<work>/repos/<id>`. Login paths
come only from the fixed tool name. Existing directories and every ancestor must be real,
with no links. `own` walks without following links and changes the top folder last; `remove`
uses Python's descriptor-based, symlink-resistant tree removal, including unlinking leaf
symlinks without touching their targets. Neither operation accepts the login role.

For `run` only, send two writable descriptors (stdout, stderr) with `SCM_RIGHTS`,
for example using `socket.send_fds`. Task `agent`, `review` and `data` require a third readable
stdin descriptor. CLI runs with `stdin: true` require a third readable regular-file descriptor,
validated as described in [the whole-run path](runs.md#runs-service).
Every other shape/profile takes exactly two. Send no descriptors for other operations. The helper
waits and returns `{"ok":true,"exit_code":N}`. All container output, including usage, goes
directly to those descriptors, never to the response or journal. `usage` has no network and
only the Codex login mounted read-only; its fixed in-container Python command scans session
JSONL files newest first and prints only the last `rate_limits` object with a primary or
secondary window from the first matching file, or `null`. It never runs host-side code from
the login or work tree.

`cli-run`, `cli-inspect`, `bundle` and `usage` containers use `homelab-fence-run-<run_id>`; chat retains
`factory-session-turn-<turn>`, a 1200-second timeout and forced removal (124 on timeout,
125 on cleanup failure). Other Docker arguments for existing profiles equal the CLI fence's
builders, apart from the stipulated name and immutable image id. `status` returns only
`ok`, `running` and `exit_code` (null until known); `stop` forcibly removes the recorded
container and returns `{"ok":true}`. It refuses to acknowledge a launch it could not stop.
Run ids are single-use until reboot. Root-only 0600 records under `/run/homelab-launcher`
retain the profile/name/caller/exit code and current run id per name across service restarts,
with no command or content;
after reboot runs are unknown. `task-recover` reads every record but asks Docker only about
those whose exit code is still null; a finished run's container is gone or ends with `--rm`.
No record is removed. Reusing a chat turn name never lets an older run id
inspect or stop the newer container. Root may inspect/stop recorded runs in its allowed profiles; other authorized
callers may only inspect/stop their own runs and allowed profiles. Refusals return
`{"ok":false,"error":"<fixed reason>"}`; no exception text is exposed. The journal carries
only uid, operation, profile, safe identifiers, exit codes and fixed reasons.

Rollback: `sudo systemctl disable --now homelab-launcher.socket`, then
`sudo systemctl stop homelab-launcher.service`. This prevents authorized callers from
launching runs. To roll back only a caller-list update, restore the previous `callers.json`
and restart `homelab-launcher.service` instead. Leave the group, inactive files,
image approval and existing fence installation in place for inspection. No volume or login
rollback is needed.

#### Task launcher profile

The `task` profile fixes the container arguments, including entry commands, for these shapes.
The `runs` service calls it for every ticket attempt and is its only caller; `runs` sends no
`review` shape. The execution service's uid is 21020, with
Factory's `cli-run`, `bundle` and `usage` permissions as well as `task` and `cli-inspect`.

| Shape | Network | Work mounts | Fixed entry | Required `env` names |
|---|---|---|---|---|
| `prepare` | `homelab-packages` | `/work` rw, `.git` ro | `sh -c` | `HOMELAB_PI_VERSION` |
| `agent` | `homelab-tasks` | `/work` rw, `.git` and `.venv` ro | `sh -c` | `HOMELAB_TASK_TOKEN`, `HOMELAB_TASK_PURPOSE`, `HOMELAB_PI_MODELS`, `HOMELAB_PI_SETTINGS` |
| `review` | `homelab-tasks` | whole `/work` ro | `sh -c` | same four names as `agent` |
| `check` | `none` | `/work` rw, `.git` and `.venv` ro | `sh -c` | `UV_NO_SYNC`, `PYTHONPYCACHEPREFIX` |
| `commit` | `none` | `/work` rw, `.venv` ro, `.git` writable | entrypoint `/usr/bin/python3`, args `-I -c` | `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL` |

Each request has exactly `op: "run"`, `profile: "task"`, `run_id`, `work_id`, `shape`, `env`
and `arguments`. Both ids are single identifiers under the rule above; `work_id` selects an
existing directory directly under `/srv/homelab/task-work`. All ancestors and `.git` must
be real directories; separately mounted `.venv` must be real too. The container uses the
work folder's uid/gid and refuses uid 0. Keep the work root and its ancestors root-controlled.
No request selects a host path or ownership. The launcher does not run or read work-copy code
on the host. Existing `own`/`remove` operations still address only Factory's roots.

`arguments` is a list of 1–256 strings appended after the shape's fixed entry command,
covering today's scripts, check command, repository-relative pins, commit specification and
Pi configuration values. These arguments execute only inside the selected container, and
cannot become Docker options or host bind sources. `env` is an object containing exactly the
shape's listed names. Each value/argument is a NUL-free UTF-8 string of at most 32768 bytes;
their combined size is at most 49152 bytes, within the unchanged 65536-byte wire limit.
Environment values reach Docker by the same bare `--env NAME` arguments as today's runner;
the Docker subprocess receives only a fixed host `PATH` plus those values, so missing names
cannot inherit host values. Prepare fixes `HTTPS_PROXY=http://package-proxy:8888` and
`UV_HTTP_TIMEOUT=120`; commit fixes container `PATH=/usr/bin:/bin`.

All shapes use the approved immutable id of `homelab-task:3`, `--pull never`, `--rm`, `--init`,
`--cap-drop ALL`, `no-new-privileges`, a read-only root, 8g memory/swap, 2 CPUs, 512 PIDs and
no Docker logs. `/tmp` and `/home/task` are 4g tmpfs mounts with today's exec/nosuid/nodev,
ownership and modes. Among these five shapes, only agent/review open stdin. Names are
`homelab-launcher-task-<run_id>`, separate from both existing runner and fence containers.
The caller owns the deadline and uses `stop`; the launcher adds no shape timeout. It forces
removal of any remaining task container after the Docker client exits or fails. Status,
single-use ids, caller ownership and content-free audit records follow the existing contract.

The clone shape additionally accepts optional `workspace: cli` for a launcher-created
`ticket-<id>-<attempt>` or `run-<uuid>` copy. Its optional `env` must contain exactly
`GIT_CONFIG_VALUE_0`, a bounded, newline-free `Authorization: Basic …` header. The launcher
fixes `GIT_CONFIG_COUNT=1` and the GitHub-scoped header key, forwards the value only through
the Docker environment, and disables redirects. With no `env`, public clone callers retain
their previous command and environment. Neither clone mode mounts logins.

After merge and the owner's go, wait for launcher clients to be idle and run from the node's
committed tree. Prepare rollback first: retain the three files from the previous committed
version and the current approval list. The base below is the version before this profile;
use the actual prior installed commit if it differs.

```bash
cd /srv/homelab/homelab-v2
git pull --ff-only
previous_commit=218d58fc8e32dd1998ff32c2ad44bd197a4b6b7e
rollback=$(mktemp -d)
git show "$previous_commit:node/usr/local/sbin/homelab-launcher" > "$rollback/homelab-launcher"
git show "$previous_commit:node/etc/homelab-launcher/profiles.json" > "$rollback/profiles.json"
git show "$previous_commit:node/etc/homelab-launcher/callers.json" > "$rollback/callers.json"
sudo cp -p /etc/homelab-launcher/images "$rollback/images"

sudo diff -u /usr/local/sbin/homelab-launcher node/usr/local/sbin/homelab-launcher
sudo diff -u /etc/homelab-launcher/profiles.json node/etc/homelab-launcher/profiles.json
sudo diff -u /etc/homelab-launcher/callers.json node/etc/homelab-launcher/callers.json
# Review all three diffs; diff exit 1 means differences, not an inspection error.
python3 -c 'import ast, pathlib; ast.parse(pathlib.Path("node/usr/local/sbin/homelab-launcher").read_text())'
python3 -m json.tool node/etc/homelab-launcher/profiles.json >/dev/null
python3 -m json.tool node/etc/homelab-launcher/callers.json >/dev/null
sudo systemd-analyze verify /etc/systemd/system/homelab-launcher.socket /etc/systemd/system/homelab-launcher.service

# Review and explicitly approve this already-built task image id, preserving fence approvals.
sudo docker image inspect --format '{{.Id}}' homelab-task:3
sudo sh -ec 'task_image_id=$(docker image inspect --format "{{.Id}}" homelab-task:3); grep -qxF "$task_image_id" /etc/homelab-launcher/images || printf "%s\n" "$task_image_id" >> /etc/homelab-launcher/images'
sudo systemctl stop homelab-launcher.service
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-launcher /usr/local/sbin/homelab-launcher
sudo install -m 0644 -o root -g root node/etc/homelab-launcher/profiles.json node/etc/homelab-launcher/callers.json /etc/homelab-launcher/
# Restarting a socket alone does not reload an already-running helper's configuration.
sudo systemctl stop homelab-launcher.service
sudo systemctl restart homelab-launcher.socket
sudo python3 tests/launcher_task_probe.py
```

Require the original seven PASS lines, four ownership/clone PASS lines and three CLI PASS lines.
The CLI probes run the write checks as the `cli-run` command, checking writable defaults,
read-only work with writable run output, and bounded prompt stdin without a model call.
With `--private`, require a fifteenth private-clone PASS.
The ownership/clone checks verify
launcher-created ownership, the fixed proxied clone, input refusal and scratch cleanup.
The root orchestrator creates a disposable task-owned scratch
folder with empty `.git`/`.venv` directories. Its test container is uid 21020, offline,
with only the launcher socket and its group added, never the Docker socket. It starts a
harmless `check` shape that verifies its non-root user and read-only nested mounts, then
requires refusal of an off-list environment name, unknown shape, path in an identifier,
unknown profile and uid 21010 without `task`. It checks that each client and task container
is gone. `finally` removes only this invocation's random scratch folder and run metadata,
and attempts removal of all probe containers even on failure. It makes no model calls and
does not change callers, approvals, logins or existing work. Run the existing
`sudo homelab-check-fence --launcher` regression probe separately while clients are idle.

For rollback, first review the installed-file diffs against the saved previous committed files,
then reinstall the previous launcher and both JSON files together. Restore the saved image
approval list if this installation added its task approval; existing fence approvals remain.

```bash
sudo diff -u /usr/local/sbin/homelab-launcher "$rollback/homelab-launcher"
sudo diff -u /etc/homelab-launcher/profiles.json "$rollback/profiles.json"
sudo diff -u /etc/homelab-launcher/callers.json "$rollback/callers.json"
sudo install -m 0755 -o root -g root "$rollback/homelab-launcher" /usr/local/sbin/homelab-launcher
sudo install -m 0644 -o root -g root "$rollback/profiles.json" "$rollback/callers.json" /etc/homelab-launcher/
sudo diff -u /etc/homelab-launcher/images "$rollback/images"
sudo install -m 0600 -o root -g root "$rollback/images" /etc/homelab-launcher/images
sudo systemctl stop homelab-launcher.service
sudo systemctl restart homelab-launcher.socket
```

This withdraws `task` and uid 21020's permissions, so `runs` cannot start task containers until
the launcher is restored; no data volume, secret, login or network change is needed.

### Installed modes

These are installed modes, not Git's executable bit. Files are `root:root`. Directories are
`root:root` too, except the vendor-managed `polkit-1/rules.d`, which stays `root:polkitd`.
The `.d` rows cover each unit's drop-in directory.

| Repository directory | Directory mode | File mode |
|---|---|---|
| `node/etc/` | `0755` | `0644` |
| `node/etc/ssh/` | `0755` | — |
| `node/etc/ssh/sshd_config.d/` | `0755` | `0600` |
| `node/etc/ufw/` | `0755` | `0640` |
| `node/etc/docker/` | `0755` | `0644` |
| `node/etc/containerd/` | `0755` | `0644` |
| `node/etc/sysctl.d/` | `0755` | `0644` |
| `node/etc/profile.d/` | `0755` | `0644` |
| `node/etc/systemd/system/` | `0755` | `0644` |
| `node/etc/systemd/system/homelab-notify@.service.d/` | `0755` | `0644` |
| `node/etc/systemd/system/homelab-watchdog.service.d/` | `0755` | `0644` |
| `node/etc/systemd/system/homelab-telegram-bot.service.d/` | `0755` | `0644` |
| `node/etc/systemd/system/docker.service.d/` | `0755` | `0644` |
| `node/etc/systemd/system/docker.socket.d/` | `0755` | `0644` |
| `node/etc/systemd/system/containerd.service.d/` | `0755` | `0644` |
| `node/etc/sudoers.d/` | `0755` | `0440` |
| `node/etc/polkit-1/rules.d/` | `0750` | `0644` |
| `node/etc/homelab-deployer/` | `0755` | `0644` |
| `node/etc/homelab-launcher/` | `0755` | `0644` |
| `node/etc/homelab-task/` | `0755` | `0644` |
| `node/etc/homelab-health/` | `0755` | `0644` |
| `node/opt/homelab-telegram-bot/` | `0755` | `0644` |
| `node/opt/homelab-context/` | `0755` | `0644` |
| `node/opt/homelab-task/` | `0755` | `0644` |
| `node/opt/homelab-package-proxy/` | `0755` | `0644` |
| `node/opt/homelab-fence/` | `0755` | `0644` |
| `node/opt/homelab-fence/cli/` | `0755` | `0644` |
| `node/opt/homelab-fence/proxy/` | `0755` | `0644` |
| `node/opt/homelab-deployer/test-app/` | `0755` | `0644` |
| `node/usr/local/sbin/` | `0755` | `0755` |

Files created on the node rather than copied from this tree keep the modes their part
documents give (for example the launcher's locally generated `images` approval list is
`0600`, and the deployer's token is `0600`).

### Bulk disk and storage migration

These commands are **not rehearsed**. Run only after this change is merged and the owner
approves partitioning/encryption. No node changes are performed by the implementation agent.
Formatting destroys the selected disk; there is no rollback for formatting the wrong disk.
The inspection refuses signatures, partitions, mounts or holders. Stop on any error.
Copying retains both old roots until the owner proves reboot/unlock. Root space is not
reclaimed by renaming: only the later cleanup frees it. No database or originals move.

The runtime configuration and drop-in modes are in
[Installed modes](#installed-modes).

`node/etc/crypttab` and `node/etc/fstab` are **managed entries**, not whole host files.
Keep the existing OS entries. Rebuild step 2 registers both volumes before the new unlock
script is used. Never install these files over the
host tables. On a rebuild, perform the blank-disk part below only if bulk really is blank;
an existing LUKS filesystem is recovered, not formatted. If just the Micron fails, main and
its originals survive; provision its replacement as blank and copy/rebuild bulk's contents.
If main fails, the owner's bulk passphrase recovers Micron independently. After main is
rebuilt, open/mount bulk with that passphrase and add a newly generated on-main key:

```bash
sudo cryptsetup open /dev/disk/by-id/wwn-0x500a07511802f8bd-part1 homelab-bulk
sudo mount /srv/homelab-bulk
sudo install -d -m 0700 -o root -g root /srv/homelab/.keys
sudo bash -c 'set -e; umask 077; set -o noclobber; head -c 4096 /dev/urandom > /srv/homelab/.keys/homelab-bulk.key; chmod 0400 /srv/homelab/.keys/homelab-bulk.key'
sudo cryptsetup luksAddKey /dev/disk/by-id/wwn-0x500a07511802f8bd-part1 /srv/homelab/.keys/homelab-bulk.key
```

The last command asks the owner for the existing passphrase. Do not remove that independent
slot. The generated key stays on main and is never printed, exported or committed.

**Rollback, prepared first.** These commands are for the same root Bash session used below,
with main still open. Use only if migration fails, before cleanup. They preserve the bulk
copy for inspection. Stop applications before rolling back; writes made after switching
storage may be absent in the retained old Docker state. Database bind mounts stay on main.

```bash
systemctl stop homelab-data.target
systemctl stop homelab.service med-ask.service image-studio.service
systemctl stop docker.service docker.socket
systemctl stop containerd.service
for area in docker containerd; do
  if test -d "/var/lib/$area.pre-bulk"; then
    test ! -e "/var/lib/$area"
    mv "/var/lib/$area.pre-bulk" "/var/lib/$area"
  fi
done
for file in etc/docker/daemon.json etc/containerd/config.toml usr/local/sbin/data-volume.sh usr/local/sbin/homelab-watchdog.sh etc/systemd/system/homelab-data.target etc/crypttab etc/fstab; do
  install -o root -g root -m "$(stat -c %a "/root/homelab-bulk-rollback/$file")" "/root/homelab-bulk-rollback/$file" "/$file"
done
for unit in docker.service docker.socket containerd.service; do
  rm -f "/etc/systemd/system/$unit.d/data-volume.conf"
done
install -o root -g root -m 0600 /root/homelab-bulk-rollback/env /srv/homelab/homelab-v2/.env
# Override the new Compose default even if the old env had no models setting.
sed -i '/^HOMELAB_MODELS_PATH=/d' /srv/homelab/homelab-v2/.env
printf '%s\n' 'HOMELAB_MODELS_PATH=/srv/homelab/models' >> /srv/homelab/homelab-v2/.env
systemctl daemon-reload
systemctl enable containerd.service docker.service docker.socket
systemctl start docker.service
systemctl start homelab-data.target
curl -fsS http://127.0.0.1:8000/health
```

The original models stay at `/srv/homelab/models` until cleanup. Rollback restores the old
single-volume unlock script and boot enablement. It does not delete bulk, its key or LUKS
slots. If `/var/lib/docker` or `/var/lib/containerd` unexpectedly exists as well as its
`.pre-bulk` copy, stop and inspect; never overwrite it. This rollback assumes the preflight
below found no existing `data-volume.conf` drop-ins and the three runtimes enabled at boot.

**Inspect and prepare.** After owner's approval and merge, enter the node with
`ssh homelab-agent`, then `sudo -i` and `bash`. Run these blocks in that root shell; do not
paste rollback as part of normal execution. `set -e` stops the shell on failures.

```bash
set -euo pipefail
cd /srv/homelab/homelab-v2
git pull --ff-only origin main
test -z "$(git status --porcelain)"
DISK=/dev/disk/by-id/wwn-0x500a07511802f8bd
PART=${DISK}-part1
KEY=/srv/homelab/.keys/homelab-bulk.key
findmnt --mountpoint /srv/homelab
lsblk -o NAME,MODEL,SIZE,TYPE,MOUNTPOINTS "$DISK"
test -b "$DISK"
DISK_LAYOUT=$(lsblk -nr -o TYPE "$DISK")
test "$DISK_LAYOUT" = disk
DISK_MOUNTS=$(lsblk -nr -o MOUNTPOINTS "$DISK")
test -z "$(printf '%s' "$DISK_MOUNTS" | tr -d '[:space:]')"
DISK_DEVICE=$(readlink -f "$DISK")
DISK_HOLDERS=$(ls -A "/sys/class/block/${DISK_DEVICE##*/}/holders")
test -z "$DISK_HOLDERS"
DISK_SIGNATURES=$(wipefs --no-act --noheadings --output TYPE "$DISK")
test -z "$DISK_SIGNATURES"
if blkid -p "$DISK"; then exit 1; else test "$?" -eq 2; fi
test ! -e "$PART"
test ! -e /dev/mapper/homelab-bulk
test ! -e "$KEY"
test ! -e /root/homelab-bulk-rollback
for area in docker containerd; do
  test -d "/var/lib/$area"
  test ! -e "/var/lib/$area.pre-bulk"
done
for unit in docker.service docker.socket containerd.service; do
  test "$(systemctl is-enabled "$unit")" = enabled
  test ! -e "/etc/systemd/system/$unit.d/data-volume.conf"
done
install -d -m 0700 -o root -g root /root/homelab-bulk-rollback
for file in etc/docker/daemon.json etc/containerd/config.toml usr/local/sbin/data-volume.sh usr/local/sbin/homelab-watchdog.sh etc/systemd/system/homelab-data.target etc/crypttab etc/fstab; do
  cp -a --parents "/$file" /root/homelab-bulk-rollback/
done
install -m 0600 -o root -g root .env /root/homelab-bulk-rollback/env
df -h / /srv/homelab | tee /root/homelab-bulk-rollback/space-before.txt
```

**Partition and encrypt the verified blank Micron.** This is the destructive boundary;
main is already unlocked. Do not use these commands to recover an existing bulk disk.

```bash
parted --script "$DISK" mklabel gpt mkpart homelab-bulk 1MiB 100%
udevadm settle
test -b "$PART"
install -d -m 0700 -o root -g root /srv/homelab/.keys
(umask 077; set -o noclobber; head -c 4096 /dev/urandom > "$KEY")
chown root:root "$KEY"
chmod 0400 "$KEY"
cryptsetup luksFormat --type luks2 --batch-mode --key-file "$KEY" "$PART"
cryptsetup open --key-file "$KEY" "$PART" homelab-bulk
mkfs.ext4 -L homelab-bulk /dev/mapper/homelab-bulk
install -d -m 0755 -o root -g root /srv/homelab-bulk
mount /dev/mapper/homelab-bulk /srv/homelab-bulk
findmnt --mountpoint /srv/homelab-bulk
```

**Stop, copy and install.** No rehearsal and no cache purge. `rsync -aHAXS --numeric-ids`
preserves ownership, hardlinks, ACLs, xattrs and sparse files. The dry comparison after each
copy uses checksums; expect no output. Any difference is a stop, not a reason to delete.
Neither the bind-mounted databases nor originals leave main.

```bash
systemctl stop homelab-data.target
systemctl stop homelab.service med-ask.service image-studio.service
systemctl stop docker.service docker.socket
systemctl stop containerd.service
for unit in homelab.service med-ask.service image-studio.service docker.service docker.socket containerd.service; do
  test "$(systemctl show -p ActiveState --value "$unit")" = inactive
done
# There must be no container snapshot mounts left below the source roots.
MOUNT_TARGETS=$(findmnt -rn -o TARGET)
if printf '%s\n' "$MOUNT_TARGETS" | grep -E '^/var/lib/(docker|containerd)/'; then exit 1; fi
for area in docker containerd; do
  test ! -e "/srv/homelab-bulk/$area"
  rsync -aHAXS --numeric-ids "/var/lib/$area" /srv/homelab-bulk/
  COPY_DIFFERENCES=$(rsync -aHAXSnci --numeric-ids --delete "/var/lib/$area/" "/srv/homelab-bulk/$area/")
  test -z "$COPY_DIFFERENCES"
done
test ! -e /srv/homelab-bulk/models
rsync -aHAXS --numeric-ids /srv/homelab/models /srv/homelab-bulk/
COPY_DIFFERENCES=$(rsync -aHAXSnci --numeric-ids --delete /srv/homelab/models/ /srv/homelab-bulk/models/)
test -z "$COPY_DIFFERENCES"
sync
# Show installed diffs BEFORE copying. diff exit 1 is an expected difference.
for file in etc/docker/daemon.json etc/containerd/config.toml usr/local/sbin/data-volume.sh usr/local/sbin/homelab-watchdog.sh etc/systemd/system/homelab-data.target; do
  diff -u "/$file" "node/$file" || test "$?" -eq 1
done
for unit in docker.service docker.socket containerd.service; do
  diff -u /dev/null "node/etc/systemd/system/$unit.d/data-volume.conf" || test "$?" -eq 1
done
# Preserve OS entries; replace just the two managed lines in each table.
awk '$1 != "homelab-data" && $1 != "homelab-bulk"' /etc/crypttab > /root/homelab-bulk-rollback/crypttab.new
cat node/etc/crypttab >> /root/homelab-bulk-rollback/crypttab.new
awk '$2 != "/srv/homelab" && $2 != "/srv/homelab-bulk"' /etc/fstab > /root/homelab-bulk-rollback/fstab.new
cat node/etc/fstab >> /root/homelab-bulk-rollback/fstab.new
for table in crypttab fstab; do
  diff -u "/etc/$table" "/root/homelab-bulk-rollback/$table.new" || test "$?" -eq 1
  install -m 0644 -o root -g root "/root/homelab-bulk-rollback/$table.new" "/etc/$table"
done
install -m 0644 -o root -g root node/etc/docker/daemon.json /etc/docker/daemon.json
install -m 0644 -o root -g root node/etc/containerd/config.toml /etc/containerd/config.toml
install -m 0755 -o root -g root node/usr/local/sbin/data-volume.sh node/usr/local/sbin/homelab-watchdog.sh /usr/local/sbin/
install -m 0644 -o root -g root node/etc/systemd/system/homelab-data.target /etc/systemd/system/homelab-data.target
for unit in docker.service docker.socket containerd.service; do
  install -d -m 0755 -o root -g root "/etc/systemd/system/$unit.d"
  install -m 0644 -o root -g root "node/etc/systemd/system/$unit.d/data-volume.conf" "/etc/systemd/system/$unit.d/data-volume.conf"
done
# Update only this non-secret env field; never print .env or its diff.
sed -i '/^HOMELAB_MODELS_PATH=/d' .env
printf '%s\n' 'HOMELAB_MODELS_PATH=/srv/homelab-bulk/models' >> .env
dockerd --validate --config-file=/etc/docker/daemon.json
containerd --config /etc/containerd/config.toml config dump >/dev/null
findmnt --verify --tab-file /etc/fstab
systemctl disable docker.service docker.socket containerd.service
systemctl daemon-reload
systemd-analyze --generators=yes verify homelab-data.target homelab.service docker.service docker.socket containerd.service
mv /var/lib/docker /var/lib/docker.pre-bulk
mv /var/lib/containerd /var/lib/containerd.pre-bulk
data-volume.sh unlock
```

**Checks before the owner's reboot.** All three application units and bot must be active;
all containers running and every defined healthcheck healthy. Wait for model loading and
container healthchecks, then re-run checks if they are still starting. No configuration or
service mutations are implied by checking.

```bash
data-volume.sh status
systemctl is-active homelab.service med-ask.service image-studio.service homelab-telegram-bot.service docker.service docker.socket containerd.service
systemctl is-active homelab-watchdog.timer
systemctl is-enabled docker.service docker.socket containerd.service || true
# Expect disabled for all three, not enabled or masked.
docker info --format '{{.DockerRootDir}} {{json .DriverStatus}}'
# Expect /srv/homelab-bulk/docker and io.containerd.snapshotter.v1.
containerd config dump | grep '^root ='
# Expect /srv/homelab-bulk/containerd; docker info has no containerd root field.
docker buildx inspect default
# Expect docker driver and GC policies with about 50 GB Keep/Max Used Space.
python3 -c 'import json; d=json.load(open("/etc/docker/daemon.json")); assert d["builder"]["gc"] == {"enabled": True, "defaultKeepStorage": "50GB"}'
docker ps --format '{{.Names}} {{.Status}}'
for container in $(docker ps -q); do
  test "$(docker inspect -f '{{.State.Status}}' "$container")" = running
  test "$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}healthy{{end}}' "$container")" = healthy
done
docker compose -f /srv/homelab/homelab-v2/compose.yaml ps
curl -fsS http://127.0.0.1:8000/health
for service in llama-embed llama-embed-large; do
  docker compose -f /srv/homelab/homelab-v2/compose.yaml exec -T -e CHECK_SERVICE="$service" api python -c 'import os, urllib.request; base="http://"+os.environ["CHECK_SERVICE"]+":8080"; print(urllib.request.urlopen(base+"/health").read().decode()); print(urllib.request.urlopen(base+"/v1/models").read().decode())'
done
cat /root/homelab-bulk-rollback/space-before.txt
df -h / /srv/homelab /srv/homelab-bulk
```

Verify the embedding containers' mounts explicitly:

```bash
for service in llama-embed llama-embed-large; do
  docker inspect --format '{{range .Mounts}}{{if eq .Destination "/models"}}{{.Source}}{{end}}{{end}}' "$(docker compose -f /srv/homelab/homelab-v2/compose.yaml ps -q "$service")"
done
```

Expect `/srv/homelab-bulk/models` and `/srv/homelab-bulk/models/embed-large`. The bot's `/status`
and the watchdog timer remain available before unlock. No test alert or reboot is sent by
the implementation agent. Root usage will still include `.pre-bulk` until cleanup.

**Owner's steps** (owner types the passphrase, then reboots):

```bash
sudo -i
KEY=/srv/homelab/.keys/homelab-bulk.key
PART=/dev/disk/by-id/wwn-0x500a07511802f8bd-part1
cryptsetup luksAddKey --key-file "$KEY" "$PART"
cryptsetup open --test-passphrase "$PART"
reboot
```

Enter the independent new passphrase at the first command's two prompts, then test it at
the second prompt. Keep it in the owner's password manager; it is the recovery path if
main dies. Reconnect as owner with `ssh homelab`. Before unlock, Docker/socket/containerd
must be inactive; Telegram `/status` and the watchdog's locked notice must still work.
Then `sudo data-volume.sh unlock` asks only for main's usual passphrase. Confirm both mounts,
runtimes, three application units, container health and models with the checks above.
Use `systemctl show -p ActiveEnterTimestampMonotonic` on the runtimes, target and applications
to confirm containerd → Docker → target → clients (socket precedes Docker). Mounts precede
containerd. If unlock fails, leave retained directories in place and use rollback.

**Cleanup only after that proof and the owner's go.** This destroys the retained fallback;
rollback above is no longer usable afterward. Do not remove the bulk copy or any main
originals. Run in a root shell, with the successful reboot/unlock checks recorded externally:

```bash
set -euo pipefail
findmnt --mountpoint /srv/homelab-bulk
test "$(docker info --format '{{.DockerRootDir}}')" = /srv/homelab-bulk/docker
MOUNT_TARGETS=$(findmnt -rn -o TARGET)
for path in /var/lib/docker.pre-bulk /var/lib/containerd.pre-bulk /srv/homelab/models; do
  test -d "$path"
  test ! -L "$path"
  if printf '%s\n' "$MOUNT_TARGETS" | grep -F "$path"; then exit 1; fi
done
rm -rf --one-file-system /var/lib/docker.pre-bulk /var/lib/containerd.pre-bulk /srv/homelab/models
df -h / /srv/homelab /srv/homelab-bulk
```

## Nightly originals copy to R2

`homelab-offsite.timer` runs at 01:00 UTC every night, after the 00:00 UTC database dump,
and catches missed runs after boot. `homelab-copy offsite` sends the same archive as
`stream` directly into `rclone rcat`, counting encrypted bytes without staging an archive.
Objects are named `homelab-originals-YYYY-MM-DD-HHMM.tar.age` in UTC to the minute.
It reads that single object's size with `rclone lsjson --stat` and calls `confirm` only when
it equals the streamed count. The object name and last-good record use one clock reading.
An upload, stream or size-check failure leaves the last-good record unchanged and fails the
unit, which alerts through `homelab-notify@offsite.service`. A locked data volume also fails
and alerts. A failed stream kills rclone before closing its input to prevent publishing a
partial object; a killed multipart upload may leave uncommitted parts. The rehearsal helper
lists archive objects to select a copy. No node command deletes bucket objects or sets bucket
retention. Originals should be idle during tar;
this is not a transactional snapshot.

The owner creates an R2 bucket with object lifecycle deletion after 30 days and a bucket
lock keeping objects for 30 days, and an API token with object read/write on that bucket
only. The archive is currently about 1.2 GB. Ubuntu rclone 1.60.1 fails multipart
uploads to R2 on a versioned HEAD request; use the official v1.76.0 release, pinned and
held below. Update it manually in the same form, checking the release SHA256SUMS and
changing the version pin and hold deliberately.
`configure-offsite` writes `/etc/homelab-copy/rclone.conf`, `root:root` `0600`, in a
`root:root` `0700` directory. Its Cloudflare S3 remote sets `no_check_bucket = true`,
avoiding bucket creation/permission checks, and the `offsite:` alias selects the bucket.
`no_head = true` avoids the post-upload HEAD request for single-part uploads.
The secret is entered with hidden input and never printed or passed through arguments,
another unit's environment or the journal. Both rclone commands receive this file through
`--config`; their output is suppressed except for the size JSON consumed in memory.
The service has read-only access to the configuration and data volume, write access to
`/var/lib/homelab-copy`, and only `CAP_DAC_READ_SEARCH` to read application-owned originals
and the private bot inbox; the remaining sandbox follows the health-check service except
`RestrictSUIDSGID`, which makes tar stat fail with ENOSYS.

After merge, update the node checkout with `git pull --ff-only`. Back up installed files
and show each installed-file diff before copying, following [Host files](host-files.md).
For the two new units compare against `/dev/null` if absent. Install only these files:

```bash
wget https://github.com/rclone/rclone/releases/download/v1.76.0/rclone-v1.76.0-linux-amd64.deb
wget https://github.com/rclone/rclone/releases/download/v1.76.0/SHA256SUMS
grep '  rclone-v1.76.0-linux-amd64.deb$' SHA256SUMS | sha256sum -c -
sudo apt install ./rclone-v1.76.0-linux-amd64.deb
sudo apt-mark hold rclone
rclone version
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-copy node/usr/local/sbin/homelab-notify.sh /usr/local/sbin/
sudo install -m 0644 -o root -g root node/etc/systemd/system/homelab-offsite.service node/etc/systemd/system/homelab-offsite.timer /etc/systemd/system/
sudo rm -f /etc/systemd/system/homelab-offsite.service.d/hotfix-tar.conf
sudo systemd-analyze verify /etc/systemd/system/homelab-offsite.service /etc/systemd/system/homelab-offsite.timer
sudo systemctl daemon-reload
```

`rclone version` must show v1.76.0. The owner runs `sudo homelab-copy configure-offsite`
in their own terminal, entering the account id, access key id, hidden secret and bucket name.
The orchestrator then runs:

```bash
sudo systemctl start homelab-offsite.service
systemctl status homelab-offsite.service --no-pager
sudo homelab-copy status
# Substitute the UTC minute from this run's last-good timestamp.
sudo rclone --config /etc/homelab-copy/rclone.conf lsjson --stat offsite:homelab-originals-YYYY-MM-DD-HHMM.tar.age
```

Check that the object's `Size` equals the record's `bytes` and that the timestamp belongs to
this run. The credential file must never be displayed in a diff or journal.
Test one failed upload using a root-only copy of the configuration and a runtime bind
inside the unit's namespace (the good configuration stays installed). Change only the alias's
bucket in the copy to a nonexistent bucket; do not print either configuration:

```bash
sudo install -m 0600 -o root -g root /etc/homelab-copy/rclone.conf /etc/homelab-copy/wrong-bucket.conf
sudo sed -i 's/^remote = r2:.*/remote = r2:homelab-offsite-deliberately-wrong-bucket/' /etc/homelab-copy/wrong-bucket.conf
sudo install -d -m 0755 /run/systemd/system/homelab-offsite.service.d
sudo tee /run/systemd/system/homelab-offsite.service.d/failure-test.conf >/dev/null <<'EOF'
[Service]
BindReadOnlyPaths=/etc/homelab-copy/wrong-bucket.conf:/etc/homelab-copy/rclone.conf
EOF
sudo systemctl daemon-reload
sudo systemctl start homelab-offsite.service
# Expect failure; verify the phone receives the offsite alert and status is unchanged.
sudo homelab-copy status
sudo rm /run/systemd/system/homelab-offsite.service.d/failure-test.conf
sudo rm /etc/homelab-copy/wrong-bucket.conf
sudo systemctl daemon-reload
sudo systemctl reset-failed homelab-offsite.service
sudo systemctl enable --now homelab-offsite.timer
systemctl list-timers homelab-offsite.timer
```

Always remove the test drop-in and its copied configuration even if the alert check fails;
resolve any missing alert before enabling the timer. The notifier template loads the existing
TPM-sealed bot credential through its installed drop-in. Roll back by disabling/stopping
`homelab-offsite.timer` and stopping the service, then restoring the backed-up copy helper
and notifier and removing the two new units, followed by `daemon-reload`. The SD card path
below remains available. Do not remove any bucket objects.

## Weekly originals copy

With the Mac listener installed and its private URL configured on the node, plug the volume
**SD Card** into the Mac and send `/backup` to the Telegram bot as a privileged user. No mounted
card replies “Connect the SD card and send /backup again.” Success replies
“Copy done: N KB, <file name>.” Failure replies “Copy failed: <short reason>.” If the Mac is
asleep, away or off, it replies “The Mac is not reachable; wake it and send /backup again.”
The Mac must be awake and on Tailscale; see [Mac action listener](mac.md#mac-action-listener).

The manual command remains `mac/homelab-copy '<VOLUME-NAME>'` from this checkout (or pass
`/Volumes/<NAME>`). Python 3 is required on the Mac. The command
accepts mounted removable or ejectable volumes, including cards in a built-in SD reader.
It refuses the startup volume, every APFS volume in its boot container, fixed internal disks,
and existing `homelab-originals-YYYY-MM-DD-HHMM.tar.age`
files. Names use **local time** to the minute. A collision in the **same minute** requires
waiting for another minute, choosing another card or explicitly moving the existing file.
It prints every `*-data/originals` folder and the inbox when present, with each size, and streams one tar archive through
age on the node directly onto the card, flushes the card, compares encrypted byte counts,
then records the successful copy on the node. Folder sizes are allocated bytes (`du -sk`
multiplied by 1024); the archive count is its exact encrypted length. Failed/partial files remain on the card for
inspection; they are never confirmed or overwritten. No archive is staged on either disk.
The archive contains paths relative to `/srv/homelab`, with numeric owners and modes.
Do this while originals are idle: tar is not a transactional snapshot of changing files.
Sources such as med-ask's book PDFs, databases, models and code are excluded.

The committed recipient is public; the node cannot decrypt these copies. The private age
key remains only in the owner's password manager. `sudo homelab-copy status` reports the
last successful timestamp (Unix seconds) and encrypted byte count, or `null` before the first
copy. Root-owned state lives in `/var/lib/homelab-copy/` with mode `0700` (record `0600`).
The daily persistent `homelab-copy-reminder.timer` sends one Telegram message per check
when the last good copy by either path is strictly more than two days old or missing,
including while the data volume is locked. Its text is
`The off-node copy has not succeeded for N days.` (missing state uses
`unknown (no copy yet)` for N). Fresh copies produce no message. The service uses the existing TPM-sealed
Telegram credential and allowlist through `homelab-notify.sh "message text"`.

## Restoring originals from a copy

Fetch one encrypted archive from the R2 dashboard onto the Mac, or use Homebrew `rclone`
with a Mac-local R2 remote configured interactively (`rclone config`, the Cloudflare S3
provider, account endpoint and bucket-scoped credentials). For a known object, download only
that archive; substitute the remote, bucket and object name without putting credentials in
the command:

```bash
rclone copy 'r2:<BUCKET>/homelab-originals-YYYY-MM-DD-HHMM.tar.age' '/Volumes/<COPY-VOLUME>/'
```

Use the downloaded `.tar.age` file in the same steps as an SD card archive below.
The owner performs the restore, first into an empty external volume directory. Obtain the
private age identity from the password manager and enter it at the hidden prompt below.
Do not put it in shell history, an argument, a file or this repository. On the Mac, with
Homebrew `age` installed, use zsh, the Mac's default shell, and paste the whole block at once:

```zsh
(
set +x
setopt pipefail
read -rs 'COPY_IDENTITY?age private identity: '
print
mkdir '/Volumes/<RESTORE-VOLUME>/restored-originals'
age --decrypt --identity <(print -r -- "$COPY_IDENTITY") \
  '/Volumes/<COPY-VOLUME>/homelab-originals-YYYY-MM-DD-HHMM.tar.age' | \
  tar -xpf - -C '/Volumes/<RESTORE-VOLUME>/restored-originals'
COPY_RESTORE_STATUS=$?
unset COPY_IDENTITY
print "restore exit status: $COPY_RESTORE_STATUS"
)
```

Check the pipeline exit status and inspect the restored files. Each `<project>-data/originals/`
goes back to `/srv/homelab/<project>-data/originals/` on the unlocked rebuilt node. Restore
`frontline/inbox/` to `/srv/homelab/frontline/inbox/`, owned by `homelab-bot`. As root, apply
ownership and modes after extraction:

```bash
chown -R homelab-bot:homelab-bot /srv/homelab/frontline/inbox
find /srv/homelab/frontline/inbox -type d -exec chmod 0700 {} +
find /srv/homelab/frontline/inbox -type f -exec chmod 0600 {} +
```

Do not restore the planning clone, orders or markers.
`homelab-v2-data/originals/corpus/about-aleix/` contains `corpus.json` and `eval.json`;
use it instead of the Mac corpus copy in rebuild step 11. Copy directories without changing
their inner layout; as root on Linux restore numeric ownership and modes from the archive
(`tar --numeric-owner -xpf -`) or apply each project's known ownership after a Mac restore.
med-ask's originals directory is `root:10001` `2770`; preserve its file modes and do not
replace an active application's originals. The owner should compare the first restore with
the source before relying on the copies. Rebuild code and derived stores separately.


## The restore rehearsal

`homelab-restore-rehearsal` checks an offsite originals archive against the live originals
and rehearses database and application recovery in isolation. It never decrypts on the node.
Install from the merged node checkout, after the manual `git pull --ff-only` and the
backup/diff steps in [Host files](host-files.md). For a new installation show
`diff -u /dev/null node/usr/local/sbin/homelab-restore-rehearsal`; for an existing installation
show `sudo diff -u /usr/local/sbin/homelab-restore-rehearsal node/usr/local/sbin/homelab-restore-rehearsal`.
Only diff exit statuses 0 and 1 are acceptable. Then install:

```sh
sudo install -m 0755 -o root -g root node/usr/local/sbin/homelab-restore-rehearsal /usr/local/sbin/homelab-restore-rehearsal
```

On the owner's Mac, with `age` and SSH available, use zsh, the Mac's default shell.
Paste the whole block at once; it waits at the hidden prompt for the private identity from
the password manager. The identity stays in shell memory and a local pipe. Keep shell tracing
off. No identity reaches the node, a file, an argument or a log. `time` measures the entire
pipeline, including download and decryption:

```zsh
(
set +x
setopt pipefail
R='sudo -n homelab-restore-rehearsal'
read -rs 'ID?age identity: '
print
time (ssh -T homelab-agent "$R fetch" |
 age -d -i <(print -r -- "$ID") |
 ssh -T homelab-agent "$R restore")
S=$?
unset ID
print "exit status: $S"
)
```

`fetch` chooses the newest archive by its UTC object name and ignores probes; stderr holds
only the selected name and encrypted size. To rehearse a specific copy, supply its name as
`fetch homelab-originals-YYYY-MM-DD-HHMM.tar.age` and add
`--object homelab-originals-YYYY-MM-DD-HHMM.tar.age` to `restore` in the same pipeline.
This records that name in the report; otherwise `object` is null and the fetch stderr
identifies the copy. A nonzero pipeline status means failure even if a report was printed.

The steps run in this order and stop at the first failure:

1. **extract** requires an unlocked data volume with at least 10 GiB free, then extracts the
   clear tar into a new root-only `0700` directory under `/srv/homelab/rehearsal/`. Unsafe
   archive paths, external links and special devices are refused.
2. **compare** walks `*-data/originals`. Files with the same size and modification time must
   have matching SHA-256 hashes (modification times use the tar's second precision). Changed
   files, files only in the copy and files only live are counted without failing. Symlinks are
   compared as links, without reading their targets.
3. **databases** finds the restored `*-data/originals/postgres` directory containing both
   required database dump series and restores the newest of each into one temporary
   `pgvector/pgvector:pg17` container. Older per-application dump folders are ignored.
   `pg_restore --exit-on-error --no-owner` must succeed and both table lists must match live.
   Each table's restored and live row counts are reported; differences do not fail.
4. **platform** starts `homelab-api` against the restored database, including its startup
   migrations, then requires HTTP 200 with a JSON body from `GET /v1/contracts/usage` within
   120 seconds, queried inside the container. This `runs:read` data read uses a throwaway
   bearer whose SHA-256 digest is the sole `rehearsal` entry in a generated root-owned `0444`
   `run-keys.json` in scratch, mounted read-only as `/etc/homelab/run-keys.json`. The bearer
   stays in memory and the `docker exec` call; it is never printed or recorded in the report.
   The helper never reads or mounts live configuration under `/etc/homelab`. `/health` is
   not used because it needs the model gateway, which is absent from the isolated network.
   An API timeout fails the step and stops the run, triggering cleanup.
5. **factory** uses the running runner's inspected image id, mounting only a passwordless
   restored database URL file for `CPLANE_DATABASE_URL_FILE`. `cplane pending` must exit 0;
   only its output line count is reported.
6. **report** writes and prints JSON with the stamp, optional object name, each step's seconds,
   result and counts, and total seconds. Persistent reports are root `0600` under
   `/var/lib/homelab-rehearsal/` (`0700`). They contain no file contents, database rows or
   paths inside originals directories. Steps are `passed`, `failed` or `skipped`; a failed
   step adds a short fixed `reason` for a known cause, otherwise only the exception's class
   name. Reasons contain no paths, contents, database rows, URLs or tokens. The overall result
   is `passed` or `failed`, with any failure returning nonzero. A full report filesystem can
   prevent saving a report. Record the step times and the Mac's pipeline time after the
   owner's run.

All three containers share a new Docker `--internal` network with no published ports or
attached live network. Images must already exist locally; container logging is disabled.
The live Postgres container receives only table-list and count queries; live services keep
running. Concurrent edits can change the informational file and row counts.
After success, failure, SIGTERM, SIGHUP or an interrupt, containers, network and scratch data
are removed. `restore --keep` deliberately retains them, including on failure, for inspection.
If Docker is unavailable during removal, the command fails; retry cleanup once it recovers.
Reports persist after cleanup. Remove one retained run with its report's stamp, or all runs:

```sh
sudo homelab-restore-rehearsal cleanup <STAMP>
sudo homelab-restore-rehearsal cleanup
```

Cleanup selects only rehearsal-labelled Docker resources and rehearsal stamp directories.
Rollback: run cleanup, then `sudo rm /usr/local/sbin/homelab-restore-rehearsal` (or restore the
backed-up helper). No service restart is needed; copies and persistent reports remain.

## Management reads

From the node, these loopback reads need no key:

```sh
curl -s 127.0.0.1:8000/v1/manage/routes
```

Routes are grouped by purpose in table order, including wildcards and native media purposes.
`live` is the first configured enabled route, not an observation of traffic; `health` is its
provider's state. All current routes are enabled.

```sh
curl -s 127.0.0.1:8000/v1/manage/providers
```

Providers list their kind, state and purposes. Local states come from `/models` checks with a
two-second timeout and a 30-second cache; hosted states mean configured, not tested. Both
responses include the SHA-256 version of the route table and omit addresses and keys.

## Install or roll back the browser service

After an install, open a page through MCP with `browser_navigate` to check the service, because
`initialize` answers even when Chromium cannot start.

The browser is installed with the stack using [Deploy the platform](#deploy-the-platform);
no host file is needed. To remove it, follow [Roll back the platform](#roll-back-the-platform)
to the preceding commit and restart the stack; Compose removes the orphaned service.
