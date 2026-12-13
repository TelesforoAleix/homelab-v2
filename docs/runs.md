# Run execution

This document covers how coding work executes: the run API's internals, the `runs` service and
the task store, with their provisioning and enablement steps. `runs` is the only execution
path. Read it before changing `src/homelab/api/runs.py`,
`src/homelab/contracts/run_api.py`, `src/homelab/runs/`, `src/homelab/tasks/` or
`config/executors.yaml`. The wire contract for clients is
[run-api.md](run-api.md); the launcher it depends on is in
[operations.md](operations.md#install-the-fixed-fence-launcher).

## Run API

`POST /v1/runs` creates an application-owned version-one run or returns its existing id for the
same `request_id` and validated request. A changed request returns `409 request_conflict`.
`GET /v1/runs/{id}` reads its executor/hash, attempts, state, times and metrics;
`GET /v1/runs` lists changes by an application-scoped cursor or looks up a request id.
The [run guide](run-api.md) describes the wire format and provisioning.

The API alone mounts `/etc/homelab/run-keys.json` read-only. Each root-owned entry contains an
application, bearer SHA-256, scopes and `repositories`, a map from `owner/name` to default branch.
Write/read/eval calls require their `runs:*` scopes; a key never inherits another key's repository
policy, even within one application. A new submission for an unlisted repository returns 403;
a branch equal to its listed default or `main` returns 409. Another application's run is 404.
No repository policy lives in Postgres. API startup validates the file and
`config/executors.yaml`; malformed data prevents start. The executor table maps each role and
level to an ordered list of Pi configurations or CLI harnesses. The API filters that list by
the request's optional `harness` before recording its first entry and hash. The whole-run loop
and ticket path apply the same filter before usage selection, preserving the remaining order.
Dispatch replaces the initial choice with the executor permitted by usage before each ticket
attempt or the first whole-run attempt. Wire rules and refusals are in
[run-api.md](run-api.md#executors-and-current-capability). `runs` never reads
`homelab_roles`; the table remains in the schema, read by no service.

A ticket write or sealed check becomes one ordinary task on the serial `tasks` queue, deferred through
Procrastinate in the run's transaction. Non-eval tickets choose their `ticket` role/level entries
with the same `usage.choose` policy as slices: only a usage limit permits the next entry, and
no usable entry means `waiting: usage_limit` until Procrastinate's scheduled retry. The ticket
row matches the slice row at all levels. Codex and Claude commands both come from
`slices.command`, through `cli-run`, operating on a plain copy; allowed, unpinned regular files
return through offline data containers. Prepare, fresh clones, pins, check, commit and App push
remain the task path's gates. A failed check retries once from a fresh clone with the check's
output, then escalates. Other execution failures escalate without trying a different executor.
There is no per-ticket review or review feedback. The client reviews the slice before merge.
Pi ticket entries run Pi without usage probes or review. `after` request ids become task dependencies; a
non-`done` predecessor cancels its queued descendants with `predecessor`. Unrelated active runs of the application exclude another
write on that branch. Each run-linked task stores an empty goal; claim resolves the sole copy
in `homelab_runs.goal` and adds assets in memory. Request metadata and queue arguments never
copy that goal. Database triggers synchronize status, attempts and usage changes. Bridge writers
and cursor reads take a transaction lock before locking run/task rows, so revision watermarks
cannot skip a late commit. Unlinked legacy tasks keep their existing queue behavior.

Queued cancellation records `cancelled_by_client` and cancels descendants. The scheduled jobs
of every run it cancels are cancelled in the same transaction, so they free the repository at
once. Closing a finished conversation preserves its ending as described in the
[cancel contract](run-api.md#requests-and-observations); closed conversations no longer exclude
new work on the branch. Cancellation while running returns `409 not_resumable`.
Ticket messages also return `not_resumable` because that path
cannot resume a conversation. Slice, cut, review and inspect requests return
`409 role_not_available` unless `HOMELAB_RUN_ROLES` enables the role (empty by default).
Read mode for tickets/checks or disabled roles and any supplied `limits` return 409 with
`status_reason:role_not_available` and a message that they arrive with the execution service,
leaving no run, task or job. History is recorded while the host keeps its full single-branch
clone. Delivered commits remain empty and final messages null until supplied by an executor.
Goals, assets and final messages are never logged.

Eval marks are `{set, case, executor}`, require `runs:eval`, and validate executor entries
with the catalogue validator. They use exactly that entry without a catalogue lookup or
fallback; a usage limit waits normally. Pi is accepted only for tickets; other roles refuse it
at create. Marked slice/cut/review/inspect runs use the same whole-run path as real work, and marked
tickets the same ticket path. Each request names its own executor; clients compose the slice
or cut/ticket chain and its later review. Eval writers deliver only to `eval/` branches;
unmarked writers cannot deliver there. Both push paths retain the private-content check and
record delivered commits normally. Eval diffs are no longer exported or read by `src/`, and
`/v1/tasks/eval` returns 404. Its installed export mount stays, unused.

`check` is an eval-only write role with executor omitted. The platform fetches `base_commit`
and `work.overlay.commit` from the authorized repository into an isolated Git store, transfers
only base objects through the existing data shape into a fresh task copy, checks out the base,
prepares as for a ticket, then imports overlay objects offline and writes selected regular
files. Overlay paths may cover directories;
missing paths, links, submodules, `.git`/`.venv` and linked destination parents fail closed.
The check command runs with no network or logins on the existing launcher `check` shape, with
Git and the environment read-only. It runs no agent, commits nothing and pushes nothing.
Command completion is `done` with `check: {exit_code, tail}` (last 16 KiB, replacement UTF-8).
Setup/launcher failures fail the run. Result data lives in the existing request JSON; the
non-null store executor/hash use an empty selection and its hash, projected as null in GET.
No migration is needed. Whole-run completion writes its task mirror before its authoritative
run state in one transaction, preserving marked conversation states against the legacy bridge.

### Contract usage

`src/homelab/api/contract_usage.py` counts what the run-api readers accept. After a body
validates, `POST /v1/runs`, `POST /v1/runs/{run_id}/messages` and, after its ownership check,
`POST /v1/runs/{run_id}/cancel` add one to `homelab_contract_usage`, keyed by contract
(`run-api`), application, operation, shape and day. `shape` returns `unversioned` for every
request. The same request's unknown fields, found by walking the raw JSON against the request
models through nested models, lists and optional types (free-form dictionaries such as
`attribution` are not walked), are upserted into `homelab_contract_unknown_fields` as paths
such as `$.work.reviewer` or `$.assets[].note`, keyed by contract, application, operation and
path, with first and last seen times and a count. A name outside `^[A-Za-z0-9_-]{1,64}$` is
recorded as `?`, and at most 32 paths are kept for a request. Refused requests and reads are not
counted. Recording is best effort: a failure logs one warning naming only the exception type,
and the request proceeds. Both tables are created by `schema.sql` with `IF NOT EXISTS`.

`GET /v1/contracts/usage` requires `runs:read` and returns
`{contract, schema, since, shapes, unknown_fields}` for every application over the last 30 days,
today included: shapes ordered by day, application, operation and shape; unknown fields, by last
seen within the window, ordered by application, operation and path. `schema` is the SHA-256
of the exact text `python -m homelab.contracts.export run-api` prints, computed once per
process; the same hash names the document in a `422 invalid_request`.

## Container task runner

The platform image contains `python -m homelab.runs`. Compose defines it as `runs` under the
opt-in `runs` profile, uid 21020 with no capabilities, Docker socket, host helper or published
port. The node's private environment enables that profile for ordinary `homelab.service`
starts. It is the only execution path.

Whole-run work uses a separate Procrastinate `runs` queue, with a library repository lock
and two worker slots across slice, cut, review and inspect. Tickets keep their serial `tasks` loop.
`HOMELAB_RUN_ROLES=slice,cut,review,inspect` enables submission and dispatch; the API and service both
receive the setting, whose Compose default is empty. Review and inspect require read mode; cut
accepts write mode to commit failing tests, as well as read mode. Review tries Claude first
(sonnet at every level), then Codex gpt-6.1-sol high. Inspect has the same executor order.
The node enables both this setting and the Compose profile; the lifetime lock and
shared-directory prerequisites remain part of recovery.

The launcher creates `run-<uuid>` work/run folders as uid 21000. No mirror is retained:
each copy clones the existing branch or the remote default tip for a new branch, without
hardlinks/templates/hooks. A repository-scoped App header reaches only the clone container's
environment, without logins; offline checkout/configuration writes happen in a data container.
Slice, cut and review use `cli-run`; inspect uses `cli-inspect`. Both mount the harness
logins. Inspect adds the browser MCP server to Codex or Claude; other roles get no MCP option.
The profiles and network exception are specified in the
[launcher contract](operations.md#install-the-fixed-fence-launcher). The optional `read_only`
flag protects all of `/work`
while keeping `/run/factory` writable. Read turns return only their final message.
Optional CLI stdin carries contract-bounded goals/assets in a regular-file descriptor,
snapshotted and rendered into an anonymous memory file by the launcher. Prompt content never
enters CLI argv or launcher records; existing two-descriptor callers are unchanged.
Write turns stream a bundle through the launcher into private runner state. Independent Git
checks require exactly `HEAD` and the requested branch at one tip, a valid bundle, descent
from the pinned base, and a base-to-tip diff within allowed paths and outside pinned paths.
An authenticated default-branch recheck and the public-repository deny-list scan precede a
non-force App push. Rewritten remote history fails delivery.

Real executors come from the ordered role/level catalogue; evals use their supplied entry. The
[service section](#runs-service) owns the usage windows, their thresholds, the Claude probe and
the schedule of a waiting run. Once a harness starts, further turns retain its
executor and session, including after a usage-limit result, and its copy until retention removes it.

Whole-run records own their state independently of the ticket bridge. Question, escalation,
client-step waiting and handover finals become resumable question, escalated, waiting and
done records. Message ids are durably unique per run and queue one additional turn; goals,
assets, messages and final text never enter job arguments or logs. Successful write turns
record delivered tips. On restart the launcher removes this caller's containers first, then
running attempts end `failed:interrupted`. A run is queued once; a second interruption fails
it and cancels queued descendants. The whole-run loop removes failed/cancelled work/run
pairs promptly through `cli-remove`; an hourly sweep removes other ended copies three days
after their last turn ended. It holds the store lock against claims/messages and retries
launcher refusals later, never removing an in-use copy. Copy readiness and `resumable` clear
after removal, while the harness login retains the session. Later messages prepare the
branch again and resume that session; cancellation, deduplication, branch exclusion and
usage-reset gates still apply. Partial preparations are recorded before creation too.
Public deny hits and unreadable deny lists end `failed:push_refused`. A nullable
`homelab_runs.status_detail` stores the fixed check name described in the
[run API](run-api.md#executors-and-current-capability); completion writes it with the outcome in
one transaction. Ticket delivery carries it through the end-task event, while whole-run delivery
carries it through the slice loop. The run update trigger clears it for every other reason.
Schema application adds the column and replaces the status-reason check to allow
`closed_by_client` on existing databases, without rewriting existing records.

The Python runner uses the same task store and Procrastinate transactions directly over the
API's database login. A session advisory lock `(157442, 1)` excludes another `runs`; the
claim/recovery commands take the same lock before touching the queue. A database
session watchdog stops live launcher containers if the lock connection is lost.

The launcher creates each work folder using the existing `homelab-task` uid, refusing uid 0
and 21020. Its root-controlled work parent prevents the runner replacing the folder between
a no-follow check and a Docker bind. `runs` mounts task work read-only and never writes inside
it. The launcher rejects overlapping shapes or folder lifecycle operations on one work id,
so another launched container cannot swap a bind source during validation. A fixed clone shape uses only that work bind and the existing fence proxy/network; the
launcher validates repository and branch and invokes system Git directly, without a shell,
hooks, credential helpers or login mounts. Prepare, Pi, check and commit use the task
shapes. CLI workers use the existing `cli-run` profile; networkless data containers copy
only regular files into and out of separately launcher-created, uid 21000 task-attempt folders.
No mounted folder belongs to `runs`. Configuration snapshots and private run records belong
to `runs` and are never mounted by the launcher.

Check retries, commits, costs and failure notices use the task machinery.
A sanitized temporary Git directory exposes only the clone's objects and
refs for the unchanged deny-list/canary scan and push, never its config or hooks. Each push
mints a fresh RS256 App JWT with OpenSSL, requests an installation token restricted to one
repository, then uses HTTPS with an explicit URL/refspec and an authorization header held
only in process memory. The independent remote default-branch guard still applies.

Per-service secret copies are read-only; logs retain ids and fixed codes, never credentials
or task content. The healthcheck requires an answering launcher socket. Because Compose binds
the socket file's inode, restart `runs` after restarting the launcher socket, as with Factory's
runner and sessions containers. Provisioning and switch prerequisites are in
[operations](#runs-service).

## Coding tasks

The `runs` service executes tickets as described in [Run API](#run-api) and the
[runbook](#runs-service). Each attempt at a ticket runs one working copy through the steps
below (`homelab.runs.task_run`); `runs` never reviews a ticket. Pi has no sandbox of its own,
and model-generated commands and repository content are untrusted, so the containers are the
boundary. A CLI harness worker replaces only the agent step, through `cli-run`.

| Step | Runs | Network | Token | Read-only in the copy |
|---|---|---|---|---|
| prepare | checks the copy is clean and pins exist; `uv sync --locked`, up to 3 tries | `homelab-packages` only | none | `.git` |
| agent | Pi, ticket on stdin | `homelab-tasks` only | the run's | `.git`, `.venv` |
| check | writes the diff, restores pins, runs the check | none | none | `.git`, `.venv` |
| commit | with `--allow`, after a passing check: judges the change, makes one commit | none | none | `.venv` |

Every container is non-root (the working copy's owner, never root), has no capabilities and
`no-new-privileges`, a read-only root with tmpfs `/tmp` and home, limits on memory, CPU and
processes, and a wall-clock limit. It mounts only the working copy, and it uses Docker's `none`
log driver, because the daemon's `json-file` default would keep prompts and code on disk.

The root socket launcher exposes these layouts, and a read-only `review` shape that `runs`
does not use, as the `task` profile for root and uid 21020 (`homelab-runs`). It selects one work-folder identifier under `/srv/homelab/task-work`,
uses that folder's non-root uid/gid, and resolves approved `homelab-task:3` to its immutable id.
Each shape fixes Docker options and the entry command. Bounded arguments and per-shape
allow-listed environment values supply in-container task data; they never select host paths,
images, networks, mounts or Docker flags. Agent/review stdin is a passed descriptor, and
content goes only to the caller's output descriptors. The [launcher contract and node probe](operations.md#task-launcher-profile)
describe this boundary.

Prepare's only way out is `package-proxy`, a tinyproxy on the internal `homelab-packages` network,
reached through `HTTPS_PROXY`. The proxy is that network's only other member and the only part with
an outside route, its own `homelab-package-egress`. It allows `CONNECT` to port 443 of `pypi.org`,
`files.pythonhosted.org` and `registry.npmjs.org` and refuses everything else, plain HTTP to those
hosts included. Prepare gives uv 120 seconds per download (`UV_HTTP_TIMEOUT`) and runs
`uv sync --locked` up to 3 times, 5 seconds apart, so one slow wheel does not end the run; the third
failure ends it `prepare_failed`. Prepare runs the repository's build backend, so it can still talk to those hosts.

`runs` never runs git in a working copy or reads its content before the commit step. Those files
are attacker-influenced: a planted `core.fsmonitor` or hook would run outside the containers. Git runs in the containers, and `.git` stays read-only in the first three steps so hooks,
config and the base commit are as they were. The check step keeps its index and new objects in `/tmp`. The diff is
taken before pins are restored, so it shows an attempt to change them. `.venv` is read-only for
the agent and the check, and the check ignores in-tree bytecode, so the agent cannot replace
the test runner. Bind sources are refused if they are symlinks, which Docker would follow.

The commit step is the only one that can write `.git`, so it runs nothing the copy supplied. `.venv/bin`
leads the image's `PATH` and prepare ran repository code, so it starts `/usr/bin/python3 -I` by full
path with a fixed `PATH`, ignores global and system git config, and turns hooks off. It stages the
tree, excluding `.venv` and `.task-commit-message`, and refuses (exit 3, failing the attempt) when
the change has a path outside `--allow` or inside a pin, an embedded repository, no message or
nothing changed. A path with a component starting `.git`, or a `uv.lock`, also needs an `--allow`
entry that is itself such a path, so `src` does not cover `src/.gitattributes`. An `--allow` entry
covers itself and anything below it. The commit is made with `commit-tree`, which reads no working
tree, on the base commit, by the author given on the command line. The repository's own
configuration has no say in it, and the message is the file the agent wrote.

Pi runs with project approval, extensions, skills, templates, themes, MCP and sessions off,
which also skips the `sessionDir` lookup that happens before project trust. `AGENTS.md` still
loads as context: it is no more trusted than any other file the agent can read. Pi exits 0 after
exhausting its retries, so a run judges the agent by its last stop reason, not its exit code.

The token is issued just before the agent starts, expires a minute after its limit, and is
deleted when the agent stops, even on a signal; a run also clears whatever a dead run left.
Docker cannot isolate containers on one bridge from each other without also cutting them off
from LiteLLM (`enable_icc` works per network), so tickets run one at a time on the serial
`tasks` loop. A spent budget ends a run as `agent_budget_spent`: Pi reports the proxy's refusal
as its last error. The record stays in a private folder on the encrypted volume
([files](#runs-service)). It holds repository content by
design, and the token is scrubbed from every file in it.

### Ticket configurations, costs and endings

**Configurations.** Pi worker setups are public text under `configurations/pi/`. A run validates
its folder before starting containers, records each file's SHA-256 and the SHA-256 of the compact
JSON encoding of the sorted `(path, sha256)` pairs, the declared Pi version and the inspected
image ID. The image ID pins all containers in that run. `runs` clones this repository's
`origin/main` independently of the stack and task checkouts and archives `configurations/` from
its fetched commit; that commit is recorded with the run. Explicit purpose and limit options
override configuration defaults. Prompt files are public and their content is never logged.
An eval-marked task uses the selected configuration's purpose instead of the worker's; `runs`
passes its set, case and configuration mark to the run.
The run refuses any eval purpose without a valid mark, both before execution and when issuing
a token. Eval purpose identifiers are lower-case letters/digits plus `.`, `-`, `_`, start with
a letter/digit, and have 1–96 characters each; the other purpose rule is unchanged.
The token format, 100-request default and configuration minutes are unchanged.

**Costs.** `cost_usd` is what the proxy billed. A run clears the cost folder at its start and
reads and removes each model container's file after it ends. A container's cost is the sum of
its lines, and null if there is no file or any line is null; a partial sum is never a cost. The
record's `cost_usd` is the worker's total over its runs, null if any is null. An unknown cost
stays empty in the traces, and `cache_write` tokens stay in `run.json`.

**Endings.** `done` defers each dependent with nothing else unmet. `escalated` means the attempts
ran and a person is needed; `failed` means the task could not start (a refused repository or
branch) or the runner hit a fault. After either, dependents stay queued with no job and the slice
stops: a claim discards the job of any other task in it, leaving that task `queued`.

### Task store

A planner outside this repository cuts work into ordered tasks and hands them over as a file.
`python -m homelab.tasks.submit` reads one from stdin, in any container built from this image:

```json
{
  "slice": "free text naming the piece of work",
  "repository": "owner/name",
  "branch": "main",
  "base_commit": "40 to 64 lowercase hex digits",
  "tasks": [
    {
      "position": 1,
      "depends_on": [],
      "title": "Short title",
      "goal": "What the task must achieve",
      "allowed_files": ["src/example.py"],
      "check_command": "uv run pytest",
      "pinned_paths": ["tests/test_example.py"],
      "priority": 0,
      "severity": "normal"
    }
  ]
}
```

`depends_on`, `pinned_paths`, `priority` and `severity` are optional, with the defaults shown;
every other field is required and an unknown field is refused. `position` is a whole number from 1,
and orders the slice; only `depends_on` gates a task. It lists positions of the same slice, in
this file or in one submitted earlier for the same repository and branch. `allowed_files` is not
empty. It and `pinned_paths` are repository paths, under the rule `runs` applies to a pin.
`priority` is an integer, higher first, and becomes the job's Procrastinate priority. `severity`
is free text, for the planner and later stages.

The file is validated whole: types, repeated positions, and cycles. Then one transaction writes
the tasks and defers one job for each task whose dependencies are all `done`, through
Procrastinate's external-connection option, so a refused or failed submission leaves neither tasks
nor jobs. An unknown dependency is refused, and so is a slice and position that already exist. On
success it prints the new ids as a JSON list in position order. A refusal exits 1 and names the
field or position on stderr, never its content.

The queue is `tasks`, and a job carries only the task id. `run_coding_task` is registered so the
job is valid and raises if run. The `worker` service serves only `local` and `default` and has no
Docker access; the [`runs` service](#runs-service) is the consumer. A task waiting for a
dependency has a row and no job.

`python -m homelab.jobs.schema`, the worker's start step, applies `src/homelab/tasks/schema.sql`
after Procrastinate's schema. Every statement is idempotent, and a failure stops the worker
starting. The coding-task and run records use five tables:

| Table | One row per | Holds |
|---|---|---|
| `homelab_runs` | application-owned run | request hash, goal, metadata, executor/hash, task link, status, change revision |
| `homelab_roles` | legacy role | routes read by no service |
| `homelab_tasks` | task | the file's fields, status, reason, timestamps |
| `homelab_task_attempts` | attempt of a task | number, role, route, status, why it ended, run id, check exit code |
| `homelab_task_traces` | model-using job | task, attempt, role, route, kind, steps, tokens, cost, seconds, result |

A route is `{"kind": "litellm", "purpose": ...}` or `{"kind": "cli", "tool": ..., "model": ...}`.
Start inserts `worker`, `ticket-reviewer` and `side-job` if they are missing, each with one route
to `task-worker`, and leaves existing rows alone. No service reads these routes; `runs`
selects executors from `config/executors.yaml`. The legacy table is edited
directly; a trigger keeps `updated_at` true. Attempts and traces copy their role and route,
so history survives an edit. Runs compare in plain SQL:

```sql
SELECT role, route, kind, count(*), sum(output_tokens), sum(cost_usd), avg(seconds)
FROM homelab_task_traces GROUP BY role, route, kind;
```

## Operating the runs service

### Runs service

`runs` is the task runner, in the platform image, running as
`21020:21020`. Its command is `python -m homelab.runs`. It is defined under the Compose
`runs` profile, with `restart: unless-stopped`; the node's private environment sets `COMPOSE_PROFILES=runs`,
so ordinary `homelab.service` starts include it. It is the only execution service. When
startup recovery fails, Docker restarts it.

**Ticket path.** `config/executors.yaml` selects real ticket workers; eval marks select an exact entry.
Its `ticket` row matches the `slice` row at every level; the order per level is in that file
and in [run-api.md](run-api.md#executors-and-current-capability). Tickets are always available on the serial `tasks` queue, independently of
`HOMELAB_RUN_ROLES`. Both harness workers use `slices.command` and the launcher `cli-run`
profile, passing the intact ticket in the existing stdin envelope's `work.ticket` field so
contract-sized goals and assets fit; no Codex-specific command wrapper remains. The first
usable entry runs; fallback is only for a usage limit, using the slice thresholds and the shared hourly Claude probe cache.
With none usable the run waits `usage_limit`, records `resume_at`, and Procrastinate schedules
the task's retry at the earliest reset. Unknown readings wait an hour.

A ticket keeps its fresh clone, prepare, pins, allowed-file import, check, commit and push.
A failed check gets one retry from a fresh clone with its output as feedback, then escalates;
other execution failures escalate without trying the next entry. The existing one rerun after
a rejected push remains. There is no review step, review purpose, reviewer route or review
feedback in this service. The client reviews the slice before merge. `homelab_roles` is never
read by `runs`. No schema migration is needed. Pi ticket entries run their named configuration. Eval tickets use the supplied executor
and the same pipeline, delivering only to `eval/` branches after the normal private-content check.

Private ticket files live under `/srv/homelab/runs/<run id>/`, owned by uid 21020, mode 0700:

| File | Holds |
|---|---|
| `run.json` | Run id, base/working copy, purpose, pins, check command and exit code, `check_log`, commit, ending and times. Pi retains its configuration manifest/hash/source commit, `steps`, `tokens`, `compactions`, `retries`, `end_event`, `last_stop` and measured `cost_usd`. Harness runs add `executor`, hash that selection in `configuration_hash`, report available harness requests/tokens/cost and `cli_ignored_changes`; unknown cost is absent. No `review_purpose`, `reviews` or `review_notes`. |
| `prepare.log` | Dependency installation |
| `diff.patch`, `check.log` | Diff before pin restoration, and check output |
| `events.jsonl`, `agent.log` | Pi events/stderr, only for Pi workers |
| `commit.log` | Commit refusal details, when present |

Each retry has a fresh run folder. There are no review files or review fix-round files.
Harness stdout/stderr and transfer files are removed after each turn. The plain CLI copy is
removed after the turn, and the task copy after the task finishes or waits. Only allowed,
unpinned regular files and `.task-commit-message` return; links, deletions, `.git` and `.venv`
do not. The commit-message file is metadata and need not be listed in `allowed_files`.
Run and attempt executor/hash fields reflect the worker that ran, including fallback.
After merge, **Restart the platform on the merged commit**. The client verifies one eval slice
and one sealed check on a public repository; this implementation does not run those node steps.

**Whole-slice, cut, review and inspect path.** The node's private environment sets
`HOMELAB_RUN_ROLES=slice,cut,review,inspect`, passed independently to the API and `runs`.
Review and inspect require `mode: read`; slice and cut support either mode. A write cut can commit the ticket
flow’s failing tests. Explicit `limits` remain unsupported.

These roles use Procrastinate's separate `runs` queue, two CLI worker slots and repository
locks, across all four roles. Tickets retain their independent one-at-a-time loop. Ordered
dependencies and cancellation remain application-owned. Real executor choice comes from the
role/level list in `config/executors.yaml`; eval marks supply an exact executor with no fallback.

| Role | Light | Standard | Strong |
|---|---|---|---|
| `review`, `inspect` | Claude sonnet, then Codex gpt-6.1-sol high | Claude sonnet, then Codex gpt-6.1-sol high | Claude sonnet, then Codex gpt-6.1-sol high |

Claude uses its default effort. The five-hour and the weekly window both count: Codex, read
through the launcher's `usage` profile, is free while each is below 99%, Claude below 90%. A
window whose reset has passed does not block, nor does a missing weekly window; a missing
five-hour window makes the reading unknown. Claude's reading must also be less than an hour
old, or its five-hour reset passed; its short probe is lazy, only when needed, after 30 minutes
of age, and at most hourly. Probe attempt times survive a restart, including failures. An
executor is blocked until the latest reset of its reached windows. No usable choice means
`waiting: usage_limit`, with the earliest time at which one executor is free as `resume_at`;
an unknown reading counts as an hour. A turn ending at a usage limit waits for its executor's
reset in the same session.

A scheduled job holds its repository's lock also while it sleeps. So a waiting whole run looks
again at `resume_at` or within an hour, whichever comes first. A look that finds no room spends
no attempt and queues a new job behind the repository's others, at no higher priority than
theirs, so it holds another run back at most until its next look. Tickets hold no such lock
and sleep until `resume_at`.

The launcher creates each `run-<uuid>` work/run pair under the existing Factory roots, owned
by uid 21000; `runs` mounts neither tree. There is no retained mirror. A fixed clone, without
hardlinks, uses the existing branch, or the current remote default tip for a new branch.
Its one-repository App token is an environment-only Git authorization header, scoped to
GitHub HTTPS with redirects disabled. Neither URL, argv nor copy configuration stores it;
the clone has no harness logins. Offline data containers set the branch, fixed committer and
final-message schema. Skill assets travel to checkout on stdin and are written under
`.git/homelab-skills/.claude/skills/<name>/SKILL.md`; relative links under
`.agents/skills/<name>` are excluded in `.git/info/exclude`. Collisions with repository
paths fail checkout. Claude uses verbose stream JSON for whole runs and tickets. For delivered
skills, each attempt records names seen in Claude `Skill` calls or other tool inputs containing
`skills/<name>/SKILL.md`, and in completed Codex commands containing that path or both
`skills/<name>` and `SKILL.md`. This is a lower bound: other reads are not counted.
Only delivered skill names are recorded, not commands or tool content.
Claude receives `--add-dir /work/.git/homelab-skills` on every turn
with skills; Codex discovers the links alongside repository skills. Both harnesses receive
the same files, including on resumed turns. Other assets enter the prompt.
The harness gets its configured executor and the work policy/assets.
The role selects `cli-run` or `cli-inspect` as described above; both have the logins.
`read_only: true` makes the complete `/work` bind read-only;
the run folder `/run/factory` stays writable for final-message output. Absent or false retains
today's writable copy. Read turns never bundle or push.

Whole-run prompts use the CLI profiles' optional `stdin: true`, with a third readable regular-file
descriptor containing JSON `{goal, assets, work?}`. The launcher snapshots and validates it:
at most 200,000 goal characters, 32 assets totalling at most 200,000 UTF-8 JSON bytes, and
4 MiB for the complete envelope. NULs, malformed JSON and excess limits are refused before
container creation. It renders the goal, work policy and assets into an anonymous memory
file used only as Docker stdin. Codex reads `-`; Claude reads its piped prompt. No prompt
enters request argv, launcher records or logs. Existing callers without the flag retain
their two-descriptor, no-stdin behavior. The socket request limit remains 64 KiB.

Write turns export through `bundle` with `stream: true`, which returns Git bundle bytes on
stdout instead of writing `branch.bundle`. Existing bundle callers keep their file output.
`runs` verifies outside the copy: exactly `HEAD` and the branch at the same tip, successful
`git bundle verify`, and descent from `base_commit`. Every changed path in the base-to-tip
diff must be within `allowed_files` (null means unrestricted, empty means none) and outside
`pinned_paths`, including deletions and rename sources. Refusal ends
`failed: outside_allowed_files` before push. Delivery rechecks the authenticated remote
default, scans every outgoing public commit with the deny list/canary, and pushes with a
fresh App token and no force. That token also carries workflows-write only when the
base-to-tip diff adds, changes or deletes a path under `.github/workflows/`; every other
token, and every other caller, keeps contents-write/metadata-read. Deny hits, an unreadable deny list and rewritten branches
end `failed: push_refused`, without matched content, filenames or lines in the reason.

Final kinds map to resumable states: `handover` to `done`, `question` to `question`,
`escalation` to `escalated`, and `waiting` to `waiting: client_step`. A message resumes the
same executor/session and retained copy and adds one attempt. `message_id` is unique per
run, so retries
add no extra turn. A completed run cannot resume onto a branch occupied by its successor.
Usage waits resume automatically; client messages do not bypass that reset. Delivered tips
are recorded in `commits`; final text is stored only in the application-owned run record.
Transient CLI captures are removed with each private turn folder. Retained copies belong
to the harness account, never to `runs`. The whole-run loop asks the launcher’s
`cli-remove` to remove both work and run folders immediately on failure or cancellation
(and retries on each queue poll), and sweeps other end states hourly, once three days have
elapsed since the last turn ended. Queued/running copies are excluded; the store lock
excludes a racing claim/message, and a launcher refusal means try later. Incomplete
preparations are tracked for cleanup too. Removing a copy sets `resumable: false` and
clears copy readiness, while keeping the harness session in its login. A later message to
a conversation that has not been closed queues `prepare` again from the branch, then resumes that
session with its original executor. Closing or cancelling still prevents messages. Usage-reset
scheduling and message deduplication remain in force even after copy removal.

At startup, launcher recovery removes this caller's task, CLI, bundle and usage containers
before database recovery. It asks Docker only about records whose exit code is still null;
a record with an exit code belongs to a run that ended, and its container is gone or ends
with `--rm`. Records stay, so run ids remain single-use. `runs` allows `task-recover` 300
seconds; every other launcher call keeps its 30-second timeout. Each interrupted attempt ends `failed: interrupted`; the run queues
once. A second interruption fails it permanently and cancels queued descendants. The lifetime
runner lock and watchdog remain in force while workers stop. No new uid, network, host bind,
Docker socket access or login access for `runs` is added.

For tickets, the queue/store, one retry with check output, check, commit, costs and
attempt records use the task machinery. CLI workers keep the
existing launcher `cli-run` profile and their 20-minute turn limit. Networkless `data` task
containers export/import regular files through pipes; only allowed, unpinned regular files
return. Deletions, links, Git metadata and `.venv` do not return. The launcher creates the
CLI's `ticket-<id>-<attempt>` work/run folders as uid 21000 and removes them after a turn.
Neither those folders nor task copies ever belong to `runs`.
Whole-run CLI turns retain the profile's absent deadline, with prompt cancellation on
shutdown; clone, probe and ticket/check deadlines remain separate.

`runs` asks the launcher to create each fresh task folder as the existing `homelab-task`
account (neither root nor uid 21020). The `task-work` parent must remain root-owned 0755.
The only work mount in `runs` is read-only. The launcher rejects overlapping shapes and
folder lifecycle operations on one work id, including CLI transfers, so another container
cannot swap a bind source during validation. Clone happens in a fixed `task` clone shape:
only `/work` is bound, no logins, on the existing `homelab-fence` network through
`http://cli-proxy:8888`. The launcher validates repository and branch and invokes system Git
without a shell, using `--template= --no-tags --single-branch --branch`, an explicit GitHub
HTTPS URL and `/work`; hooks and credential helpers are off. The other five shapes retain
their networks, mounts, limits and commands. The launcher also offers authorized
`task-create`/`task-remove`, `cli-create`/`cli-remove`, `task-image`, `task-recover` and `ping`
operations. Task removal is fd-based and does not follow links; Factory provisioning/data
access is restricted to `ticket-<id>-<attempt>` or `run-<uuid>` names and requires both
`task` and `cli-run` permission.

For pushes, a short-lived RS256 App JWT is signed with OpenSSL. Each push requests a fresh
installation token restricted to that one repository with contents-write/metadata-read
permissions (plus workflows-write for a delivery whose diff touches `.github/workflows/`). Git receives the authorization header only through its environment. Its URL
and refspec are explicit, credential helpers/hooks are off, and a temporary Git directory
exposes only the protected clone's objects/refs, never its config. The remote default branch
and `main` are refused. The existing deny-list/canary scan runs before each push; it still
fails closed for unknown visibility or an unreadable list. Marked writes push only to `eval/`
branches; unmarked writes cannot push there. Both paths enforce this before delivery.
See [GitHub's JWT contract](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app)
and [installation-token parameters](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app).
No Python JWT dependency is added.

Private logs and run records live under `/srv/homelab/runs`, owned by uid 21020, mode 0700;
eval tickets use the same attempt folders as real tickets. The active runner no longer exports
eval diffs, and the API no longer reads them. Old mounts stay installed and unused.
The `runs` journal contains ids and fixed reasons only. Failure notices use the same bounded
`Task: <id> <slice> <status> <reason>` text, sent directly to the existing allowlisted chats.
Notice failures do not change task status; no host/root helper is called.

`runs` holds Postgres session advisory lock `(157442, 1)` for its lifetime; the claim and
recovery commands take the same lock for their process, and a second `runs` refuses startup
with `runner_active`. A session watchdog stops live containers on database connection loss;
startup cleans up the caller's recorded launcher containers before recovering queue claims.

The service mounts these paths, with `create_host_path: false` throughout:

| Host path | Container path | Access / preparation |
|---|---|---|
| `/run/homelab-launcher.sock` | same | Socket; supplementary group from `HOMELAB_LAUNCH_GID` |
| `/etc/homelab/runs` | `/run/secrets` | Read-only per-service credential copies |
| `/srv/homelab/task-work` | same | Read-only, root-controlled parent, task-owned children |
| `/srv/homelab/runs` | same | New private state, uid 21020, 0700 |
| `${HOMELAB_TASK_TOKENS_PATH:-/srv/homelab/task-tokens}` | `/srv/homelab/task-tokens` | Token files; switch preparation below |
| `${HOMELAB_TASK_COSTS_PATH:-/srv/homelab/task-costs}` | `/srv/homelab/task-costs` | Cost files; switch preparation below |
| `${HOMELAB_TASK_RUNS_PATH:-/srv/homelab/task-runs}/eval-diffs` | `/srv/homelab/runs/eval-diffs` | Legacy mount, unused by `runs` and the API |

The orchestrator creates `/etc/homelab/runs` as uid/gid 21020, mode 0700. Every file below
is owned by uid/gid 21020, mode 0400; never commit their values or bake them into an image.

| File in that directory | Source / purpose |
|---|---|
| `runs-app.pem` | Copy of `/etc/homelab/runs-app.pem`; App signing key |
| `runs-app.json` | Copy of `/etc/homelab/runs-app.json`, exactly `app_id` and `installation_id` integer fields |
| `deny-list` | Read-only copy of `/etc/homelab/deny-list`, including its current entries; code adds the canary |
| `bot-token` | Per-service copy of the existing notifier's Telegram token, supplied by the orchestrator |
| `bot-allowlist` | Copy of `/etc/homelab-telegram-bot/allowlist`, the same notice recipients |

A refreshed deny list requires refreshing its service copy before any run. Obtain the bot
token from the owner's provisioned credential source; do not put it in a command argument,
environment file or journal. The App's original root-only key remains 0600. App ids are
provisioned on the node, never in repository configuration. Set `HOMELAB_LAUNCH_GID` in the
node's existing `.env` to `getent group homelab-launch`'s gid; the closed default 65534 gives
no launcher access. Supplementary group 10001 supplies API/gateway shared-file access.
The database login comes from the same `HOMELAB_DB_PASSWORD` interpolation as the API.

**After merge and owner review, installation only:**

1. In `/srv/homelab/homelab-v2`, run `git pull --ff-only` by hand. Wait for launcher
   clients to be idle. Save the installed launcher, profile metadata and launcher unit for
   rollback. Show each diff against the committed `node/` file before
   installing. Stop `homelab-launcher.service` before copying the launcher and metadata.
   Parse the Python/JSON and run `systemd-analyze verify` on the launcher unit
   and socket. Install root:root, 0755 for the script and 0644 for metadata/unit.
2. The launcher sandbox needs `/srv/homelab/task-work` in `ReadWritePaths` so it can create
   task-owned folders. Keep every other sandbox setting. Run `systemctl daemon-reload`,
   stop `homelab-launcher.service`, then restart `homelab-launcher.socket`. Restart Factory's
   runner and sessions containers with their existing deployment commands so their file
   binds see the new socket inode.
3. Create the private state directory and per-service files listed above. Record the launcher
   group gid in the private `.env`. Set the token, cost and eval-export permissions listed
   under the switch prerequisites below.
4. With the checkout updated, run `sudo systemctl restart homelab.service`. Verify that
   `runs` has no running container.
   Validate Compose with the profile off and on. Build the optional service explicitly:
   `sudo docker compose --profile runs build runs`.
5. Run `sudo python3 tests/launcher_task_probe.py` (the original boundary checks, ownership/clone
   checks and both writable/read-only CLI probes), and `sudo homelab-check-fence --launcher`.
   Require `PASS: cli-run without read_only runs with a writable /work mount`,
   `PASS: read-only cli-run runs with a read-only /work mount; run folder stays writable`, and
   `PASS: cli-run accepts a bounded prompt descriptor without a model call`.
   The CLI probe runs `codex exec --help` and checks mounts from the installed launcher’s
   arguments; it makes no model call. Also run the `--private` probe described below.
   The ownership probe
   creates and removes only its random scratch folder, clones the public platform `main`
   through the fixed shape and makes no model call or push.

**Switch prerequisites:** token and cost directories need owner 21020, group 10001,
mode 0750 and 0770 respectively. Final diff exports need owner 21020, group 10001,
mode 0750 (files 0640). These prerequisites were checked as part of the completed switch. The
steps remain useful when reconstructing the node; the live profile and role settings are on.

### Runs rehearsal on the node

After merging, the orchestrator runs this procedure as root in the merged checkout. It
makes paid light-level turns, creates only random `rehearsal/` branches in the public
platform repository and private Factory repository, and deletes those branches with the
platform App’s repository-scoped token. Keep other submissions idle for the rehearsal.
The key file contains the raw client key and must already be root-only with `runs:write`,
`runs:read`, `runs:eval` and the repository policy described above. The script reads that
file; neither commands nor output contain the key, goals, finals or session IDs.

Meet the existing switch prerequisites above first, including the shared-directory modes,
and [enable `runs` and its roles](#enable-runs-and-its-roles). No secret refresh or host-file
installation is part of this rehearsal. In a root Bash shell run these commands; the
rehearsal uses the running `runs` service.

```bash
sudo -i
cd /srv/homelab/homelab-v2
set +x
set -e
# Pull by hand, then build the merged application images through the installed unit.
git pull --ff-only
systemctl restart homelab.service
export HOMELAB_REHEARSAL_API_URL=http://127.0.0.1:8000
read -rp 'Root-only client key file path: ' HOMELAB_REHEARSAL_KEY_FILE
export HOMELAB_REHEARSAL_KEY_FILE
export HOMELAB_REHEARSAL_POSTGRES_CONTAINER="$(docker compose ps --format '{{.Name}}' postgres)"
export HOMELAB_REHEARSAL_DATABASE=homelab
export HOMELAB_REHEARSAL_DATABASE_USER=homelab

docker compose up -d --wait --wait-timeout 120 runs
export HOMELAB_REHEARSAL_RUNS_CONTAINER="$(docker compose ps --format '{{.Name}}' runs)"
python3 tests/runs_rehearsal.py
unset HOMELAB_REHEARSAL_KEY_FILE HOMELAB_REHEARSAL_RUNS_CONTAINER
exit
```

Require eight `PASS:` lines and no `FAIL:`. Checks cover a single pushed slice commit,
unchanged read-review tip, question/message idempotency with exactly two attempts and the
same saved session, a private write cut with a failing test, allowed-path refusal, public
canary refusal, ordinary ticket delivery and eval branch delivery, then
cleanup. Session equality is verified with a read-only `psql` transaction through
`HOMELAB_REHEARSAL_POSTGRES_CONTAINER`, selecting only that run’s `session_id`; the value
never enters printed output. Cleanup separately reads only the numeric task IDs for this
invocation’s ticket runs to check their `/srv/homelab/task-work` folders and containers. Database/user and the `runs` container are settings
from the environment variables above. App credentials remain in `runs`; its token helper’s
stdout is captured privately. No token is supplied in argv.

The script stops at its first failed check and still tries all cleanup. Cleanup cancels
its own runs so the loop removes their work/run pairs immediately; if necessary it stops
only containers mounted on those exact random work IDs, waits for the service to settle,
and checks that no associated folder or container remains. It attempts every created
branch deletion even when another cleanup step fails. Ticket work copies are removed by
the existing task path; eval records retain the existing task retention.
Any cleanup failure prints `FAIL:` and returns nonzero; investigate it before accepting the
rehearsal. The script never changes enablement policy.

### Enable runs and its roles

`runs` and the roles are enabled on the node, and Factory sends all slice work through the run
API. On a rebuilt node, restore that configuration as root, with submissions idle. Back up the
private environment file and append the two settings; require neither already exists. Restart
the platform and check the service and the API's actual role parser (the API has no HTTP
role-list endpoint):

```bash
cd /srv/homelab/homelab-v2
! grep -Eq '^[[:space:]]*(export[[:space:]]+)?(COMPOSE_PROFILES|HOMELAB_RUN_ROLES)=' .env
test ! -e .env.before-runs-switch
cp -p .env .env.before-runs-switch
printf '\nCOMPOSE_PROFILES=runs\nHOMELAB_RUN_ROLES=slice,cut,review,inspect\n' >> .env
systemctl restart homelab.service
docker compose up -d --wait --wait-timeout 120 runs
test "$(docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$(docker compose ps -q runs)")" = 'running healthy'
docker compose exec -T api python -c 'from homelab.tasks.runs import enabled_roles; assert set(enabled_roles()) == {"slice", "cut", "review", "inspect"}; print("API roles: slice, cut, review, inspect")'
```

Then have Factory deliver one whole-slice slice and one ticket slice through the platform, and
check that every run they created is `done` with an empty reason.

The private clone probe needs an existing private repository/branch covered by the platform
App and a fresh installation token restricted to that repository. Supply the token in a
root shell with tracing off and silent input, never a command argument, env file or journal:

```bash
sudo -i
cd /srv/homelab/homelab-v2
set +x
export HOMELAB_PROBE_REPOSITORY='<private owner/repository>'
export HOMELAB_PROBE_BRANCH='<existing branch>'
read -rsp 'Repository-scoped installation token: ' HOMELAB_PROBE_TOKEN; echo
export HOMELAB_PROBE_TOKEN
python3 tests/launcher_task_probe.py --private
unset HOMELAB_PROBE_TOKEN HOMELAB_PROBE_REPOSITORY HOMELAB_PROBE_BRANCH
```

The probe confirms GitHub reports a private repository, clones into a launcher-created
uid-21000 copy using the environment-only header, scans regular files without following
links for the token/header, and removes only its random scratch folders and containers.
Require `PASS: private clone uses an environment-only header and leaves no token in its copy`.
The launcher client container also receives its request through an environment variable,
so its argv cannot expose the header. No real slice turn or push is part of these probes.

**Launcher socket restarts must be followed by restarting `runs` whenever it is enabled:**
`sudo docker compose --profile runs restart runs`. Its healthcheck sends `ping` through the
bound socket; a retained dead inode becomes `unhealthy` rather than appearing ready. Docker
health does not restart it automatically. Restart Factory's runner and sessions containers
for the same reason. A failed socket probe prevents work; it does not grant a fallback path.

Launcher rollback: restore the previously installed launcher/metadata/unit after visible diffs,
validate the unit, run `systemctl daemon-reload`, stop the launcher service and restart its socket, then
restart `runs` and the Factory socket clients. No task data or secrets need deletion. Preserve
private run records and existing API exports. There is no second execution path to fall back to.

### Eval tasks

Use the [run API](run-api.md), with `runs:write`, `runs:eval` and the key's repository policy.
The mark is `eval: {set, case, executor}`: one validated Codex, Claude or `pi/<name>` entry.
There is no table lookup or fallback; usage limits wait for the selected executor. Pi is only
available on `ticket`. Slice, cut, review and inspect use their enabled whole-run paths; tickets use
the serial task path. Review and inspect remain read-only. The client composes the whole-slice or
cut/ticket attempt and review. Write results are read from the delivered `eval/` branch and
recorded commits, with the same private-content scan as real work. Unmarked writes cannot
push to `eval/` branches.

For grading, submit `role: check`, `mode: write`, `base_commit` and an eval mark with executor
omitted. Set `work.check_command` and `work.overlay: {commit, paths}` to the hidden test files
in another commit of the same repository. The platform imports the base into a fresh
task copy, prepares dependencies, then imports hidden objects offline and writes only the selected
regular overlay files,
and runs the command on the existing networkless `check` shape. Git and `.venv` are read-only;
there are no agent logins, commits or pushes. The completed run is `done` regardless of command
exit code, with `check: {exit_code, tail}` in GET/list records. The tail is the last 16 KiB of
combined output, decoded with replacement. Setup/launcher failures fail the run. Overlay on
another role is refused. Branch can be omitted for a check. The copy and temporary grading
files are removed after completion; result metadata stays in the existing run record.

`POST /v1/tasks/eval` and `GET /v1/tasks/eval/{id}` are removed (404), as are `eval_kept`,
`diff_base64` and active eval export handling. Old exports and their mount remain installed,
unused.
After review and merge, follow the current
[deployment steps](run-api.md#node-steps-after-merge-and-owner-approval). The client completes
one eval slice and one check on a public repository to validate grading.

Pi eval configurations may still name `eval/<provider>/<model>` through the single `eval/*`
gateway route. Only marked Pi runs can issue a live exact-purpose task token; client keys,
chat and bot callers cannot use it. Configuration snapshots retain their hashes, image digest
and source commit. Unknown model identifiers fail upstream and normal execution limits apply.
`homelab eval results --set T` remains an attempt aggregate (successful delivery, not hidden-test
grading); Factory grades using the separate check result. Bare `homelab eval` is the knowledge eval.

## Coding tasks in a container

Ticket attempts run in the launcher's `task` shapes; see [Coding tasks](#coding-tasks) for the
boundary and [Runs service](#runs-service) for the private run files.

`ended` in a ticket's `run.json` is `check_passed`, `check_failed`, `check_setup_failed`,
`check_timeout`, `agent_failed`, `agent_budget_spent`, `agent_timeout`, `prepare_failed` or
`prepare_timeout`, or `<step>_output_limit` after 256 MiB of output. A passing check goes on to
`committed`, `commit_failed`, `commit_timeout` or `commit_refused_<reason>`, where the reason is
`outside_allowed`, `pinned`, `guarded`, `submodule`, `no_message` or `no_change`. `interrupted`
means the run was stopped. An agent that failed or timed out still gets a diff; its check result
is kept but `ended` names the agent.

A run needs the data volume, Docker, the stack and the image. Update the image deliberately:
change the Dockerfile, install it as in [Rebuilding the node](operations.md#rebuilding-the-node) and run
`sudo docker build -t homelab-task:3 /opt/homelab-task`, then approve its id as in
[the launcher's task profile](operations.md#task-launcher-profile). The build needs Internet
access and fails if the pinned base has Node below 22.19. Tokens live in
`/srv/homelab/task-tokens` and are hashes; `sudo rm` of a file there revokes a token at once.
LiteLLM appends what each request cost to `/srv/homelab/task-costs/<token hash>`, cleared at the
start of every run; the run reads and removes each file and reports `cost_usd` in its record,
null when any part is unknown. Nothing but the numbers is in those files.

```bash
sudo docker compose -f /srv/homelab/homelab-v2/compose.yaml logs --tail 50 runs
sudo docker exec homelab-postgres-1 psql -U homelab -d homelab -c \
  "SELECT id, slice, position, status, reason FROM homelab_tasks ORDER BY id DESC LIMIT 20"
```

A slice stops at its first `escalated` or `failed` task. To go on, fix the cause, then requeue that
task and any other task of the slice that lost its job, one id at a time:

```bash
sudo docker exec homelab-postgres-1 psql -U homelab -d homelab -c \
  "UPDATE homelab_tasks SET status = 'queued', reason = NULL, finished_at = NULL WHERE id = <id>"
sudo docker exec homelab-worker-1 procrastinate --app homelab.jobs.app.app defer \
  run_coding_task '{"task_id": <id>}'
```

Clear the status of every stopped task in the slice before deferring, or the claim discards the job.
Dependents need neither: they are released as their dependencies finish.

`package-proxy` is built by Compose with the rest of the stack. Its journal lists the hosts prepare
asked for, and what it refused. To allow another host, add a line to
`node/opt/homelab-package-proxy/package-hosts`.

The gateway configuration and hooks are mounted from the checkout; no host copy or unit change
is needed. For a Pi eval use `/v1/runs` with
`executor: {configuration: "pi/eval-deepseek-v4.1-flash"}` on an `eval/` branch; confirm
delivery and `cost_usd`, and check its private `run.json` purpose and configuration hash. With
an existing client key, request `eval/deepseek/deepseek-v4.1-flash` and confirm 403. Use
existing private credentials without printing or changing them.

`runs` uses configurations from merged `origin/main`; no configuration installation is needed.
After a configuration change, run a ticket with `base` and check its `run.json` for the
configuration hash and source commit.

## The browser service

Chromium needs a writable home under the read-only root, so `HOME` is `/tmp`. An inspect run
reads the page with `browser_snapshot`; files named by `browser_navigate` stay in the browser
container.

The Playwright MCP browser service is pinned to version 0.0.86 by image digest in
[Compose](../compose.yaml). It runs only on the internal `homelab-browse` network, with no
published port or route out. Inspect turns reach its MCP endpoint through `cli-inspect`;
the Factory manifest also starts `ui-readonly`, the Workshop UI copy that refuses writes,
on this network. Factory keeps inspection reports in its own records, outside PRs; its
automatic submission after install is a separate client change.
