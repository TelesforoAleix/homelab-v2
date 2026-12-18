# Decisions

Append-only. One paragraph per choice that was not obvious, newest last. Reversals are new entries.

**2026-09-18 — v2 is a clean repository, v1 is archived.** Ten days of v1 produced ~6k lines of
stdlib Python and ~44k lines of process documentation. The infrastructure was sound; the process
and the stdlib-only constraint were the cost. v2 keeps the server and the security posture, uses
mature libraries for machinery, and records decisions here instead of in ADRs.

**2026-09-18 — First slice is the Second Brain.** Questions over the owner's Markdown notes with
cited sources, from Telegram. It exercises models, knowledge and provenance, follows the RAG
certificate being taken, and is used daily.

**2026-09-18 — API-first model access; the v1 helper retires.** Vercel AI Gateway holds the
provider relationship, budget and dashboard. Local inference (llama.cpp on the node; later a GPU
node or the Mac) is one more OpenAI-compatible provider. The helper's credential isolation, fail-
closed governor and count caps were built for subscription CLIs and are replaced by one key in one
process plus the gateway's budget.

**2026-09-18 — Docker Compose wrapped in one systemd unit.** llama.cpp is an image rather than a
host build, services get a private network, and the same file runs on any Docker host. venv +
systemd would have been lighter for a single Python process on a single node forever, which this
is not.

**2026-09-18 — Postgres for jobs, vectors and app state; Procrastinate for jobs; LangGraph for
workflows.** v1's custom Run store (23.1A) is left in v1; its rules — persist before ack, never
blindly repeat effectful work — carry over. LangGraph enters with the first workflow that needs
interrupt/resume.

**2026-09-18 — LlamaIndex for ingestion and retrieval, LangGraph for orchestration.** Messy
sources are expected. The two never touch: LangGraph nodes call the knowledge service as a
function. LangChain retrieval classes and LlamaIndex agents/Workflows stay out.

**2026-09-18 — Public, minimal docs, not a teaching project.** README, this file, ARCHITECTURE and
CLAUDE.md. No guides, briefs or handovers; docs change when behaviour changes.

**2026-09-19 — The Telegram bot is the first client and stays a host service.** Its code moves
here; its unit and TPM-sealed token do not change. It moves into Compose when it is redesigned.

**2026-09-19 — Planning, research and history live outside this repository.** This repository
describes only what exists. Work arrives as self-contained task prompts; plans, research notes and
historical process artifacts are kept elsewhere and are not named here.

**2026-09-25 — LlamaIndex names the Brain tables.** `brain_chunks` and `brain_docs` are logical
table names passed to its adapters; the physical `data_` prefix is accepted because no application
code reads the tables by name and adapter-owned storage should not be overridden.

**2026-09-25 — Use `gitleaks-action@v3` in CI.** Version 2 stopped working on GitHub runners;
version 3 keeps the repository's secret scan in the normal push and pull-request checks.

**2026-09-25 — Inject the Postgres KV store into the document store.** The installed LlamaIndex
`PostgresDocumentStore.from_params` and KV adapter disagree on their arguments. Constructing a
`PostgresKVStore` through its public API and passing it to `PostgresDocumentStore` keeps the
library responsible for persistence without depending on adapter internals.

**2026-09-25 — Build application images on service start and in CI.** The systemd unit pulls
`main` and runs Compose with `--build`, making an agent restart deploy the current Dockerfile;
CI builds that image so Dockerfile failures are caught before a protected-main deployment.

**2026-09-25 — Install `libpq5` in the runtime image.** The PostgreSQL adapter needs the native
client library at runtime, and the first node deployment exposed its absence from the slim base
image. A system package supplies it without adding a Python dependency.

**2026-09-25 — Keep the gateway secret root-owned and group-readable by the app.** File-backed
Compose secrets retain host ownership and mode. `root:10001` with mode `0440` lets the non-root
containers read the key while retaining root ownership on the encrypted volume.

**2026-09-25 — Use `AGENTS.md` as the shared repository guide.** The original `CLAUDE.md`
guidance is now maintained in one file for both tools; a one-line import keeps Claude compatible
without duplicating instructions.

**2026-09-25 — Configure application logging under Uvicorn.** Uvicorn only handles its own logger
hierarchy, so application INFO metrics otherwise disappear when the root logger has no handler.
Give `homelab` its own stderr handler at startup and a configurable log level (INFO by default),
without changing Uvicorn's logging or recording content.

**2026-10-01 — Record host operational files under `node/`.** Paths mirror the node's filesystem:
`node/<path>` installs at `/<path>` from the node's clone of merged `main`, after backing up and
showing installed-file diffs. All are `root:root`; units and drop-ins use `0644`, scripts use
`0755` and sudoers uses `0440`. The installed bytes were recorded before adoption so changes
remain reviewable. Container route configuration stays in `config/routes.yaml`.

**2026-10-01 — The agent has root through sudo; the owner approves plans.** The repository now
records the node's existing `homelab-agent ALL=(ALL) NOPASSWD: ALL` grant. Its SSH key is accepted
only from the owner's Mac. The owner approves what a task touches, its risks and recovery before
execution, rather than each command. Any irreversible step outside that approval stops the run;
recording this security boundary requires the owner's approval before merge.

**2026-10-01 — Volume users rely on a mount condition and target lifecycle.** They declare
`ConditionPathIsMountPoint=/srv/homelab`, `After=homelab-data.target`,
`PartOf=homelab-data.target` and `WantedBy=homelab-data.target`, without requiring the target or
placing working, root or state directories on the volume. systemd creates mount dependencies
for those directories and runs dependency jobs before conditions, causing a locked volume to
fail and alert instead of being skipped. `homelab.service` retains its Docker requirement and
uses an absolute Compose file path in start and stop commands; Compose preserves the named
project and resolves relative paths from that file's directory. Pytest checks the contract for
every recorded unit wanted by the data target.

**2026-10-01 — The notifier recognises the `homelab` alias.** The stack already invokes
`homelab-notify@homelab.service`, but the shared script rejected that alias and dropped alerts.
Mapping it to `homelab.service` fixes v2 alerts while keeping all five aliases still used by v1.

**2026-10-01 — Verify systemd units on the node, not in CI.** `systemd-analyze verify` checks host
executables and users that the CI runner does not have. Run it after installation on the node;
the pytest volume-contract check runs inside the existing required CI `test` job, where it
gates merges without inventing host users or substituting executables on the runner.

**2026-10-01 — Grounded answers use one retrieval and one chat call.** The answer endpoint shares
the query request and retrieval, numbers chunks in one prompt and asks the configured `chat`
route for a JSON answer/refusal signal with inline citations. It returns cited provenance in
first-citation order. Malformed replies, missing citations and invalid source numbers fail closed
to a plain refusal rather than exposing an unsupported answer. The model has no tools; only the
question and retrieved chunk text go to it. Metrics contain counts and timing without content.

**2026-10-01 — Adopt the Telegram bot under mirrored host paths.** Its public installed code,
unit, credential/failure drop-ins and chrony-only polkit rule are recorded under `node/`, then
formatted and adopted in separate commits. Private allowlists and the TPM-sealed token stay on
the node. The bot remains a stdlib host client: `/ask` uses the loopback answer API, the old model
helper client and `/spend`/`/model` go, and host commands retain their capability gates. Output is
only text sent to Telegram, never instructions to dispatch. Handler errors log command and
exception type without exception text; requester IDs remain metadata in the node's journal.

**2026-10-01 — Register Telegram commands from the router at startup.** `setMyCommands` and
`setMyDescription` derive from the same registry as help, including aliases, so the phone menu
tracks the actual commands without a separate setup script. Registration failure is logged with
safe metadata and does not stop polling. Plain-text replies are split at 4096 UTF-16 units so long
answers and source lists fit Telegram without cutting a Unicode character.

**2026-10-01 — One active collection setting, separate stores.** `HOMELAB_ACTIVE_COLLECTION`
defaults to `about_aleix` and selects the loader and logical table prefix for CLI ingestion,
the existing durable ingest task and both API readers. Brain remains available by configuration
without modifying its indexed data or changing public request and response shapes.

**2026-10-01 — Load the about-Aleix JSON directly.** Public entries become question-and-answer
documents with stable entry ids, question titles and id-prefix pillar types. The provenance
path is the entry id, allowing existing readers and citations to identify entries. Category is
retained but hidden with bookkeeping metadata. A read-only corpus mount keeps draft content
outside the repository; structural errors abort before writes and bad entries log only positions.

**2026-10-01 — Evaluate corpus self-questions from the CLI.** `homelab eval` reports hit@5 and
MRR against each entry's own id, plus retrieval miss ids and answer refusal count and ids. It
uses the same answer code path as the API and prints numbers and ids only; no eval file or
personal content is committed or logged.


**2026-10-02 — Use DeepSeek V4.1 Flash for the chat route.** The owner selected
`deepseek/deepseek-v4.1-flash` through Vercel AI Gateway for lower-cost grounded answers and
explicitly approved sending the draft corpus questions and retrieved chunks through this route
for evaluation. The shared setting applies to API answers, Telegram `/ask` and the CLI eval;
local embeddings and both collections' indexed data remain unchanged.


**2026-10-02 — Score independent eval sets alongside the baseline.** A version-1 eval file in
the read-only corpus mount tests paraphrases, unsupported questions and visitor groups without
committing personal content. Answer correctness requires a non-refusal citing at least one
expected entry; retrieval hit and rank are separate measures. Multiple failure reasons preserve
both retrieval misses and answer failures. Existing baseline fields remain at the JSON root,
with added `sets` and numeric `eval_file_found`; a missing file leaves the baseline runnable.
Visitor groups roll up already scored items, avoiding extra model calls. Empty subsets report
zero rates. No endpoint, answer prompt, model route or refusal behaviour changes.


**2026-10-02 — Restore Luna for answer latency and keep eval runs alive across call errors.**
The owner selected `openai/gpt-5.6-luna` through the gateway, replacing DeepSeek V4.1 Flash
after slow calls and repeated eval timeouts. Eval catches per-item retrieval or answer errors,
records `error` with the exception type only, and continues without retrying. Error counts
are included in baseline, set, expectation and visitor group blocks. All items stay in metric
denominators; completed retrieval scores survive an answer error, while retrieval errors score
zero and skip that item's answer call. Baseline retrieval errors appear as error failures rather
than miss ids. Answer-call latency measures the entire answerer path, includes failed attempts,
and reports count, median, nearest-rank p95 and maximum seconds (zero for no calls). No answer
endpoint, prompt, timeout, retries, refusal behaviour or bot code changes.


**2026-10-02 — Answer supported parts in the third person.** The answer prompt covers relevant
parts supported by numbered chunks, identifies uncovered parts and signals partial answers,
refusing only when nothing relevant is supported. It always refers to Aleix by name in the
third person. API constants keep the name and fixed refusal and partial invitation together;
the endpoint appends the invitation only after citation validation. The model's partial flag
is a required strict boolean, the public response exposes it, and every refusal clears it.
Existing fail-closed checks remain. Eval adds partial counts to sets, expectation blocks and
visitor groups without changing scoring: partial answers still need an expected citation on
answer items and fail refusal items. Retrieval, routes and clients remain unchanged.


**2026-10-02 — Revert partial answers after the acceptance bar failed.** The deployed partial
answer slice passed bank paraphrases (22/22) and visitor answers (21/23) in its first run,
but refusal checks fell to 9/33 and visitor refusals to 4/5, below the required 26/33 and
5/5. The owner required both sequential runs to pass every threshold. Restore the preceding
answer prompt, response shape, refusal text and eval reporting through a separate validated
revert PR. Keep the original decision here as append-only history. No corpus, answer key,
retrieval, model route or client changes are made.


**2026-10-02 — Restore third-person voice and the invitation without partial answers.** Add
only a third-person rule naming Aleix to the strict answer prompt, and use the fixed refusal
inviting visitors to ask him directly. The partial-answer logic from PR #10 stays reverted as
recorded by PR #11; internal JSON remains answer/refused, public responses keep sources, and
citation validation still fails closed. Eval counts non-refused answers containing whole-word
I, me, my or mine case-insensitively, once per answer, including quotes. Baseline, set and
visitor-group counts contain no text or match details and reuse existing calls. Retrieval,
routes, clients and other endpoints are unchanged.

**2026-10-05 — Remove the retired v1 installation from the node.** Remove only the owner's
approved list of v1 programs, units, configuration, state, accounts, checkouts and stale backups,
after checking checkout cleanliness and pushed HEADs, metadata hashes against the owner's
off-node copies, and disabled/inactive units. The helper's gateway key was already revoked.
Keep Brain, v2's files and data, base configuration and every Docker image. Prune only Docker's
build cache. The notifier now accepts exactly `bot`, `watchdog` and `homelab`; remove the retired
`model-helper`, `workbench` and `harness` aliases. Restart the bot to drop the removed group and
send one deliberate `homelab` failure alert to validate the installed notifier.


**2026-10-05 — Recovery is a rebuild from sources, with no node backup.** Record the installed
base configuration byte for byte under mirrored `node/` paths, retaining its historical
comments without adopting v1 scripts. The owner permits the login name in SSH hardening;
addresses, tailnet names, emails, Wi-Fi names, chat IDs, UUIDs and all key or secret values stay
excluded. README contains the rebuild procedure, and every PR changing `node/` updates it.
Code is cloned from public GitHub over HTTPS; Brain working notes and the corpus are copied
from the owner's Mac, excluding Brain's Git metadata. Postgres is derived by re-ingestion,
models come from upstream and secrets are re-issued. No GitHub credential is provisioned on
the rebuilt node. The owner authorized removal of the old node GitHub SSH key, its public key
and its github.com-only SSH config, retaining known_hosts and authorized_keys, and handles
revocation in GitHub. Identify the Samsung MZ7TY256 system disk by model and 238.5 GiB size;
leave the deliberately unused 476.9 GiB Micron MTFDDAV512TBN untouched. Kernel disk names are
not stable identifiers. The runbook is documented without a rehearsal.


**2026-10-06 — LiteLLM is the single purpose route table.** Replace `config/routes.yaml` with
`config/litellm.yaml`; all callers use purpose names through the same OpenAI-compatible proxy.
Only LiteLLM holds the gateway key and joins `homelab-models`, without a host port or proxy
authentication database. Pin official BerriAI release `v1.103.3` (2026-10-03) to
`sha256:e6e1c46cec92ab58b7ff95c790420aba9f05269b662a66c0dd11714171b9c64b` rather than pulling
mutable tags or the PyPI releases compromised on 2026-03-24. Release 1.104.0 requires a master
key, so it cannot serve this slice's accepted-and-ignored client-key contract. Disable telemetry
and remote price-map fetching, use bundled tokenizers and run non-root with the existing secret
group. Hooks enforce exact aliases and their reasoning efforts, preserve the real embedding
model in responses, and redact upstream errors; middleware limits the HTTP surface and rejects
routing overrides. A single HTTP audit line replaces vendor/access logs that can expose content.
The app discovers purposes from `/v1/models`, preserving one route table and the existing index.


**2026-10-07 — Measure local vision before choosing routes.** A generic Mac-only benchmark
renders externally supplied PDFs at 150 DPI, transcribes with one fixed prompt and compares
normalised text using character/word Levenshtein error rates. Figure descriptions use a second
fixed prompt and remain local for human judgement. Sequential fresh llama.cpp processes bind
only to loopback, disable prompt caching and report launch-to-ready time and Darwin lifetime
peak physical footprint including Metal. Numbers contain sample indices and numeric language/
kind codes, never source names, text or page numbers. Private inputs and optional review outputs
are rejected inside Git repositories. PyMuPDF and RapidFuzz are benchmark-only dependencies;
no node service, route or final model choice changes.


**2026-10-07 — Remeasure vision with order-insensitive scoring and fixed prompts.** Use
NFKC, soft-hyphen removal, line-end word joining and casefolding before whitespace word-bag
recall, precision and F1. Count duplicate tokens and aggregate corpus counts; retain punctuation
in metric tokens. Mark references invalid below 80% alphabetic whitespace tokens after stripping
Unicode punctuation, including empty references, and exclude them from accuracy aggregates while
still transcribing. Retain CER/WER as secondary measures. Report GGUF plus projector file sizes
and Darwin lifetime peak footprint as an explicit estimate including mapped weights, which can
double-count resident mappings. Add the fixed exact and reconciliation prompts, pairing two
prior output directories by sample index with one image per request; require 300 DPI for
reconciliation. Named runs refuse existing output directories, and figure descriptions can be
omitted. All samples, images, text and results remain outside Git; no route or model is chosen.


**2026-10-08 — Serve vision on demand from the owner’s Mac.** Add exactly `vision` and
`vision:xhigh` to the single LiteLLM route table. Local vision uses the measured Qwen3-VL-8B
Q4_K_M, F16 projector, Metal and context 16,384; the hosted rung uses gateway
`deepseek/deepseek-v4.1-flash` without configured reasoning effort. The Mac binds only its
runtime Tailscale IPv4 on port 8090, with the owner’s node-only tailnet policy as its gate.
The address stays in the node’s private `.env`, passed only to LiteLLM; an empty setting uses
a closed loopback endpoint so proxy startup does not depend on the Mac. The pinned proxy
accepts numeric YAML timeouts; a deployment hook converts this route’s 300-second timeout to
HTTPX with a separate 3-second connection limit. No retries, fallback or stopped-Mac alert.
The owner starts/stops a PID-managed native process; no login/boot job or wake lock. Keep the
existing model files in place, and private state/log under `~/.local/state/homelab-vision/`.
Clients own page prompts, DPI and generation settings, and retain queued pages on failure.


**2026-10-08 — Add a larger local embedding purpose and opt-in text roles.** Keep `embed`
and its plain-text vectors unchanged; add exactly `embed-large`, without tiers or fallback.
Use the official `Qwen/Qwen3-Embedding-4B-GGUF` file `Qwen3-Embedding-4B-Q8_0.gguf` at
revision `f4602530db1d980e16da9d7d3a70294cf5c190be`, fetched by llama.cpp from an immutable
URL into `models/embed-large`. A dedicated cache owned by `10001:10001` permits a non-root
server without changing Nemotron's cache or service. Use the same llama.cpp image, CPU only,
four threads, context 8192, batch/microbatch 2048, last-token pooling and explicit L2
normalisation, as required by the official model cards. No client network or published port.
Optional `input_type` accepts only `query`/`passage` on string or list-of-string input;
`model_info.input_prefixes` holds each purpose's wording. Remove the field upstream; absence
leaves input unchanged. Nemotron gets its question/document prefixes, Qwen gets a generic
English retrieval instruction for questions and plain passages. Both embedding responses
report their real models. Mac vision audit lines take the served name from the response,
while client responses retain the purpose. Existing callers and indexes do not use roles;
clients adopting roles must re-embed passages, and Qwen's 2560 dimensions require accounting
for pgvector HNSW's 2000-dimensional `vector` limit (4000 for `halfvec`). No dimension handling.


**2026-10-08 — One purpose per kind of work.** Add `grade` for yes/no relevance judgements
per candidate passage and `translate` for passage translation on request. Both use exactly
`chat`'s gateway model, API base, key reference and low reasoning effort for now, so either
purpose can later move to a smaller or local model without a client change. No tiers, wildcard
or fallback; prompts and parallel-call scheduling belong to clients. Existing purposes,
request fields, audit lines and real-model handling stay unchanged.


**2026-10-08 — Copy only originals, encrypted directly to removable media.** Each project
keeps irreplaceable inputs under `*-data/originals`; discovery has no maintained list.
Move v2's corpus into that convention, retaining its layout and read-only mount. Tar streams
through age with the owner's public recipient on the node and directly onto an external Mac
volume; neither machine stages an archive. The Mac flushes and checks the encrypted byte
count before a separate confirmation atomically records the time and bytes. A daily timer
reminds after strictly seven days (or no copy), using the existing TPM credential and notifier.
The private identity stays in the password manager; restore is an owner-run memory-only
identity pipeline. Folder sizes and encrypted byte counts are metadata, never content logs.


**2026-10-08 — Telegram starts a fixed Mac backup action over Tailscale.** The first node-to-Mac
control channel is a stdlib launchd user agent binding only the runtime Tailscale IPv4 on TCP
8091. The node-only tailnet rule is the gate, with no listener key. Exactly one argument-free
`POST /backup` invokes the existing SD Card copy; a nonblocking lock refuses concurrent work.
Parse the existing final confirmation line rather than changing the copy CLI; return only
status, file name and encrypted bytes, with fixed short failure reasons. A 180-second timeout
kills the copy process group, including SSH, before releasing the action lock. The bot's
privileged router gate applies; it reads a private URL file and uses one direct HTTP call with
a longer 210-second timeout, without redirects or retries. Its sandbox, sudo and polkit remain
unchanged. Missing card and unreachable Mac have actionable Telegram replies, and the weekly
reminder now points to `/backup`. Addresses remain private and logs contain only metadata.


**2026-10-08 — Runbook moved to docs/operations.md.** README stays a short overview.


**2026-10-12 — A bulk embedding purpose uses the same vector space on the Mac.** Add
`embed-large-bulk` for bulk ingest with the official Qwen3-Embedding-4B Q8_0 file, identical
pooling, normalisation and batch/context flags, plus Metal. The measured Mac throughput is
about 18 times the node’s CPU; questions keep using always-on `embed-large`, so student use
does not depend on the Mac. The name identifies the vector space and kind of work, without
a tier. Real-model reporting and role prefixes match the node purpose. Serving is started
and stopped by hand on Tailscale TCP 8092, reachable only by the node under the owner’s grant.
The private URL stays beside vision’s URL in the node’s `.env`; a closed default permits
proxy startup without it. A 3-second connect limit, no retries and no fallback make missing
Mac serving fail fast rather than silently moving a long ingest back to the slow CPU.
Private state, PID start-time checks and content-disabled logs follow vision, with no
automatic start or wake lock.


**2026-10-14 — Hosted image purposes share LiteLLM with a separate gateway budget.**
The owner selected Nano Banana 2, Nano Banana 2.1, both GPT Image 2.5 variants (Flare and
Sunburst), and FLUX 3 Image if its edit route works. Four `image-*` entries use the OpenAI
provider path to Vercel, because the pinned Vercel provider has no image-edit config.
Only images use a new Compose secret with a $20 monthly key budget; chat's key is unchanged.
The proxy exposes edits, generations and capability discovery, while Nano Banana 2.1 retains
its chat request shape. Capability discovery projects only names and configured profiles,
never LiteLLM deployment metadata. Published nested settings remain narrowly allowed, and
image errors are sanitized with a clear 402 budget message. No node image processing,
retries, fallback, proxy budget or master key. Direct proofs must supply response forms and
timings before merge; documented reference limits are not represented as full-count tests.
GPT entries use LiteLLM's native parameter-drop setting for the legacy `response_format`
selector rejected by its generation validation; GPT output is implicitly base64 and URL
requests are refused. No provider adapter or image conversion is introduced.
The direct two-reference FLUX 3 edit succeeded, retaining FLUX 3 rather than FLUX.2 pro.
Nano Banana 2 was excluded after three two-reference edit calls returned 400. On the owner's
authorized diagnostics, the exact repeat and a call omitting size both returned a sanitized
language-model classification refusal. Its model page documents language APIs despite the
general edits guide listing it. The owner authorized removal rather than a chat-route
substitution; any later route is the owner's decision. The remaining four profiles retain
their successful measurements, with no null capability fields.


**2026-10-14 — Remove FLUX routes whose gateway response the pinned LiteLLM rejects.**
FLUX 3's gateway response contains `usage.input_tokens_details: null`, rejected by
LiteLLM 1.103.3 and main as checked by the orchestrator on 2026-10-14. Remove its entry;
it returns when LiteLLM accepts that response. The owner's permitted FLUX.2 pro alternative
also returned an image but omitted the same required field and failed the pinned
`ImageResponse` parser, so it is not added. No adapter, response rewriting or sanitizer
change. The client agreed that combined size fields publish only `sizes` entries containing
`value`, `aspect_ratio`, `resolution` and `price`; separate settings retain distinct named
fields under `aspect_ratios` and `resolutions` or `qualities`. Existing GPT and Nano Banana
2.1 profiles already satisfy that rule and stay unchanged.

**2026-10-14 — Estimate GPT Image 2.5 reference cost from measured Flare usage.** One versus two synthetic 2048 px references on Flare used 1,521 additional image tokens; at OpenAI's $8/M image-input rate ([OpenAI pricing](https://developers.openai.com/api/docs/pricing)), this estimates $0.0122/reference. Sunburst uses the same estimate by assumption.


**2026-10-15 — One native Mac router loads vision and bulk embeddings on request.** Replace
the two hand-started servers with llama.cpp router mode and per-model INI presets preserving
their exact inference flags, projector and gateway model names. A generated user LaunchAgent
keeps the lightweight router available at login on the existing node-only Tailscale port 8090;
8092 is freed. Both private node URLs point at the router. Native autoload and idle sleep
(default 600 seconds, configured once) own the model lifecycle, rather than adding start/stop
actions to the backup listener or building model management ourselves. The listener on 8091
and cleanup server on 8095 stay independent. No profiles, allow-lists, app quitting or system
settings are introduced. Preserve embedding vectors, real-model reporting, 3-second connect
limits and 300-second request limits. Runtime paths and addresses stay private; content logs
are disabled. The retired vision pointer retains address discovery for the unchanged listener.


**2026-10-15 — Owner-selected Mac usage profiles restrict native router presets.**
Working and Inference are private editable configurations, with custom determined by observed
service availability, app closures and system settings. Keep model lifecycle in llama.cpp:
render only permitted presets and use native reload, verifying its resulting model list.
The gateway reads that list before Mac calls and emits a fixed, sanitised HTTP 503 naming the
purpose and Inference, with a boolean on the existing purpose audit line. No request rewriting,
client queue or listener change. Only the owner enters Inference; recognised VS Code descendant
work requires an explicit confirmation flag. Record closures before attempting graceful quits
so a cancellation or crash leaves recovery information. Restore only recorded apps/services;
previously stopped services stay stopped and can leave custom state after return. A 30-second
launchd check returns after 900 seconds without loaded router models or jobs.

The privilege boundary is one root-owned standalone script with two exact sudoers argument
forms. An isolated system Python reads only bounded numeric settings from the invoking sudo
user's private file, then calls fixed absolute pmset/sysctl binaries without a shell. This
keeps settings editable without granting arbitrary commands; rejects symlinks, nonregular,
oversize or foreign-owned files; and caps GPU wired memory at 44 GiB. Install only after merge
with the owner's password and protected root-owned parent directories. launchd owns calendar
jobs and deferred idle launches; one pending bit coalesces missed runs, without a work queue.
A job context marker and worker-ancestry check reject Inference entry, including through
wrappers that strip environment variables; jobs execute outside the VS Code process tree. The public example contains no owner's app list or paths.


**2026-10-15 — Profile return guarantees app relaunch, not document restoration.**
Mac acceptance proved graceful quits and automatic relaunch of TextEdit and dictation.
TextEdit did not reopen its saved document with macOS’s default “Close windows when quitting
an application” behaviour. The orchestrator resolved this escalation: acceptance checks app
relaunch; window and tab restoration belongs to each app’s settings. Document Chrome’s
“Continue where you left off” and the macOS option for the owner to choose, without changing
any app or system preference.


**2026-10-15 — G14: Working follows the owner’s power mode; Inference requires AC.**
Remove power mode from Working’s defaults, settings application and matching; legacy private
fields are ignored without rewriting the owner’s file. Inference requires AC before any
switching side effect and selects High Power; the privileged helper rechecks AC before writes.
Record the observed power mode before entry and restore it on every return, including idle
and unplug returns. The existing 30-second launchd check prioritises unplug return even while
models or jobs are active, reopening precisely the recorded apps/services. Sleep prevention
and the 45056 MB GPU limit remain unchanged. Keep the two exact sudoers argument forms:
the standalone helper validates the invoking owner’s private recovery record, accepting only
integer modes 0–2, rather than accepting extra command arguments. Ordinary Working invocation
with no pending return leaves power mode alone.


**2026-10-15 — G14 amended: battery pauses Inference after a ten-minute grace.**
Supersede unplug return: observe continuous battery time in the existing launchd check; a
short unplug leaves Inference running, and replug resets the timer. After 600 seconds, retain
the Inference session and recovery record while native preset reload unloads/disallows all
models. Apps and dictation remain closed. Status exposes Inference with paused/on_battery
metadata; manual heavy starts and new jobs cannot bypass the pause. Paused time suspends idle
return. Replug resumes that existing owner-entered session, restores High Power before the
allow-list and starts a fresh idle window. The owner can return to Working on battery at any
time, restoring the original apps/services and recorded power mode.

Publish only a pause boolean through llama.cpp’s native static-file serving on the existing
node-only router address/port; its dedicated directory contains no private configuration or
paths. The gateway uses that boolean for a fixed purpose-specific battery-pause 503 and adds
`profile_paused` to the existing audit line. Native presets still enforce the allow-list; no
request rewriting, custom HTTP server, listener change, queue or new sudoers arguments. A failed
resume retains paused state and its published reason; the existing check retries transitions.
An explicit Working return records its intent before restoration, so a failure is retried
instead of resuming Inference when AC returns.


**2026-10-15 — G14 correction: preserve separate AC and Battery settings exactly.**
The owner’s AC sleep is never while Battery sleep is one minute. The former `pmset -a`
application and Working sleep default would overwrite those choices; they are superseded.
Inference records AC power mode and AC sleep from `pmset -g custom`, plus the global GPU
limit, before any switch side effect. Only AC mode/sleep are changed (`pmset -c`); Battery
and display settings are never written. Return to Working restores all three recorded
values exactly, with existing numeric bounds and complete-record validation before writes.
Working owns no system-setting defaults or matching requirements. Legacy Working fields
are bounded and ignored; without a pending return the helper writes no pmset settings and
only resets an orphan nonzero GPU limit to zero. Missing recovery fields cause refusal,
rather than guessed restoration. The two exact sudoers arguments stay unchanged. Reinstall
the corrected root-owned helper after merge; privileged acceptance captures both power
sources and proves exact restoration without switching apps or quitting VS Code.

**2026-10-15 — The Mac menu bar app stays a client of the profile command.** The SwiftUI
`MenuBarExtra` runs the checkout's `homelab-profile` with the interpreter the installer records
in its bundle, the same pair the profile LaunchAgent runs, rather than a copy that could drift.
What it needs that the command lacked became tested subcommands: `plan-inference`, `waiting`,
`usage` and `schedule`. Read-only reports skip the command lock, so a slow node read never
delays a tick. It starts at login through a user LaunchAgent, which works ad hoc signed; it is
not a login item. Inference asks once from the plan; the guard's own refusal, not the app,
decides whether *Switch anyway* is offered.

**2026-10-15 — The night window decides each night once, at its start.** It lives in the
existing profile agent's tick, not in a job, and reaches Inference only through `switch`, which
still refuses job context and repeats the AC and guard checks. The night is recorded before any
side effect, so a skipped or failed start is not retried every 30 seconds. A first check more
than five minutes after the start skips the night: waking a sleeping Mac in the morning must not
quit the owner's apps. Saving the window inside its hours skips that night for the same reason.
Manual actions end ownership but keep the night recorded, so a manual return is not re-entered.
The 15-minute idle return still applies inside the window; the end only returns a session the
window still owns. A night-window error never stops the rest of the tick.

**2026-10-15 — Usage figures are read from local files only.** Codex's newest five-hour/weekly
`rate_limits` entry is read from its session logs, newest files first, as of the entry's own
timestamp. Claude's come read-only from `~/.claude/usage-now.json`, which the owner's status line
already writes with the owner's approval, as of its `at` time; a missing or invalid file is
unknown. The repository ships no status-line script and the app never writes usage. Each source
reports its age. Waiting estimates use only published `seconds_per_image`; other purposes show
their count with no estimate.


**2026-10-16 — Install the Mac control plane from main.** Login agents previously ran the
working checkout, so checking out an executor branch changed live code. One private installed
copy now contains the commands, stdlib-only sibling dependencies and menu sources, stamped
with a clean commit contained in freshly fetched `origin/main`. Use the stable Homebrew
`/opt/homebrew/bin/python3` entry point for every agent and menu subprocess, recorded in the
install, rather than any checkout virtual environment. Existing job plists are rewritten in
place without changing calendars, job commands or private state. Dependency comparisons restart
only affected loaded agents; menu sources/path changes rebuild the installed app. Router refresh
briefly interrupts vision and bulk embeddings, so operators check med-ask before updating.


**2026-10-16 — Profile service states and model selection remain native router policy.**
Private version-2 profiles give each routed service off/on request/on plus allowed ids and a
default from sibling version-1 `models.json`. Explicit migration backs up the old file and
copies the current two presets' exact flags, with unchanged default permissions. Non-router
services remain off/on. The command alone reads/writes profiles for clients.

One native preset per allowed model uses `<purpose>-<id>` as its canonical name and the purpose
as the default's alias; the legacy embedding upstream name also aliases the default. This
avoids duplicate child processes for default and explicit requests. On disables native idle
sleep and uses startup load plus the native load API after reload; no supervisor is introduced.
Sleep settings move out of router CLI because CLI overrides presets. Build 11429 supports
unlimited runtime capacity with zero but rejects startup loads against zero, so capacity is
sized to the entire registry (at least four); registry additions require a router restart.
Two bounded LiteLLM patterns route explicit Mac model names without per-model gateway entries.
The hook checks native ids/aliases, retains refusal sanitising and audits only the base purpose
for dynamic names. All unavailable-profile refusals say “not available in this profile”.


**2026-10-16 — Measure registrations separately and report native load failures honestly.**
Model registration copies an existing service entry's flags and configured parent directory,
verifies Hugging Face's published file hashes and loads through a temporary standalone
loopback llama-server. This measures Darwin physical footprint without changing live native
presets. New entries remain unallowed everywhere; only final registry writes hold the state
lock. The registry needs no new fields or version; optional version-2 profile memory budgets
retain compatibility and explicit migration backs up existing files. Budgets sum all pinned
models plus the largest on-request model, reporting unknowns rather than estimating them.
The owner replaced the proposed memory-specific refusal: llama.cpp `d81235049` reports a
generic failed load and shared exit code, so the gateway says the Mac could not load this model
now (often for lack of memory), and to try later. There is no memory precheck, upstream change,
proxy or retry. Gateway deployment waits for the orchestrator's med-ask ingest check.


**2026-10-16 — Charge mapped model files alongside measured footprint for profile budgets.**
The Mac verification showed that Darwin physical footprint alone omits the mmapped GGUF
weights and understates the loaded model's memory. Registration and measurement now add the
configured weights and projector file sizes to the largest post-warmup process-family
physical-footprint sample, rounding the byte sum up once to MiB. File identity deduplicates
hard-link aliases. This follows the existing vision benchmark's file-plus-footprint method
and accounts for all configured weights without a custom resident-page or Metal introspector.
It deliberately provides a conservative budget allowance: copied weights may already appear
in charged allocations, so some bytes can be counted twice. It is not an exact wired-memory
counter or a promise about later requests. Preset flags, isolated loading and the warning-only
budget rules remain unchanged. Existing registry entries require explicit remeasurement;
the earlier footprint-only values cannot be corrected reliably without a load.

**2026-10-16 — Apply current-profile service edits before committing the profiles file.**
The Profiles window sends the complete document through the command on stdin, preserving
fields it does not edit. `profiles-preview` shares save validation and budget calculation,
so the app owns no memory policy. `profiles-set` observes the profile under the command lock,
applies only changed services through the existing native preset reload/load path, then
atomically saves. It does not re-enter Inference, quit configured apps or recapture power
recovery. Failure attempts to restore previous services and leaves the profiles file unchanged;
a failed restoration explicitly asks for a recovery switch. Custom state defers application,
and paused Inference retains empty native presets until the existing AC resume. Other-profile
edits and CLI changes to power/app/job fields still wait for a switch.

**2026-10-16 — Independent encrypted bulk SSD for rebuildable storage.** The Micron holds
one LUKS filesystem at `/srv/homelab-bulk` for Docker, containerd and client rebuildable files;
models move there now. Both persistent runtime roots move by configuration because Docker
29's containerd image store does not follow Docker's data-root. A 4096-byte root-only key
on main unlocks bulk after main, and an owner passphrase slot recovers bulk without main.
No TPM dependency is added. Docker/socket/containerd are disabled at boot and gated on both
mounts; the existing unlock script starts them before the data target. Host alerts remain
independent. Copy both roots with metadata intact and retain the renamed originals and old
models until an owner reboot/unlock proof; cleanup is a separate approved deletion. The
default Docker builder garbage-collects toward 50 GB. Databases and irreplaceable inputs
stay on main, with originals covered by the weekly copy.

**2026-10-19 — A mature library owns the host bot's Telegram machinery.** This supersedes
the earlier decisions to keep the bot stdlib-only. As the bot grows into a conversational
assistant, python-telegram-bot supplies polling, sending and command registration, with
inline keyboards, callback queries and file downloads available for later work. The router
and executors retain the commands, replies and access gates. A hash-pinned environment
under `/opt/homelab-telegram-bot/.venv`, built with host Python and installed with
`pip --require-hashes`, keeps the bot independent of Docker and volume unlock. The host
user, sandbox, TPM-sealed credential, TLS verification and no-listening-port boundary stay
unchanged. Tests use the same library through the `telegram-bot` dependency group.


**2026-10-19 — Planning stays a read-only encrypted-volume mirror, with event notices.**
The host bot gains optional planning reads through a private configuration file and a
read-only deploy key generated on the node. Git owns clone/pull machinery; no model, listening
port or planning write channel is introduced. The mirror and outbox marker belong to
`homelab-bot` under `/srv/homelab/frontline/`. Only that path becomes writable in the sandbox.
A separate data-target hook restarts the bot after unlock to refresh its mount namespace.
On target stop it stops the bot to release its private writable bind, which otherwise pins
the filesystem after host unmount. A separate release helper waits for host unmount and
starts the bot against the locked root filesystem; a retried unlock owns the restart instead.
This briefly interrupts the bot during lock without making boot-time status depend on the
volume or changing the unlock script or its existing units. PID 1's target state gates reads so retained namespace mounts do not expose
planning while locked. Missing configuration disables only the feature.

The first outbox read starts at the current end. Thereafter each confirmed send immediately
persists line and recipient progress through an atomic replacement with fsync. The owner
chose at-least-once delivery: uncertain sends retry, accepting a rare duplicate between
Telegram delivery and durable local acknowledgement rather than losing a notice. No periodic
summary is sent; read commands provide pending groups, a requested recap and full slice details.


**2026-10-20 — The host bot reads planning through a loopback model purpose.**
LiteLLM now publishes `127.0.0.1:4000` so the sandboxed host bot can use the same purpose-only
model endpoint as container clients. Only API and LiteLLM publish, both on loopback; no other
service changes. `frontline` uses chat's gateway model and low effort. A synthetic request
asked for gateway zero data retention, but HTTP 403 confirmed that the current Hobby team
cannot use it (Pro/Enterprise required). The option stays off; no account setting changes.

Every free-text question from the main allowlist receives privately configured summary
files and computed pending work. A bounded JSON second pass can read one more clone text
file; this avoids another dependency and gives the model no actions or writes. Paths stay
inside the clone, exclude Git internals and accept only size-capped regular UTF-8 text.
Episodes stay in bounded memory, with only the active episode sent as history. Follow-up
heuristics retain the topic; a new topic, command or 30-minute silence closes it. Explicit
Telegram replies reopen retained episodes. Restarts clear history rather than persisting
conversation content. Existing commands, allowlists, sandbox and content-free logs remain.
Long replies prefer paragraph boundaries, with smaller boundaries for oversized paragraphs.


**2026-10-20 — The bot proposes orders; only an owner's tap queues them.**
The frontline model returns at most one structured proposal, never executable commands.
The bot refreshes and validates against the read-only mirror, displays the exact action,
verbatim owner answer or full merge-review verdict, then requires an allowlisted Yes/No tap.
All merge approvals require an orchestrator review, not only ⛔ slices. Either tap closes
the episode. Orders snapshot state, paused and attention kind/since; every successful pull
invalidates changed expectations or lost preconditions as overtaken, including attention
answered from the orchestrator without a changed timestamp.

A standard-library HTTP listener binds only the node's runtime Tailscale IPv4 on TCP 8110,
retrying absence without fallback. Like the Mac's 8091 channel it has no key: the owner's
Tailscale policy gates it. This host exception leaves loopback container APIs unchanged.
GET lists durable queued orders repeatedly; POST receipts remove them idempotently. The
Mac executor is separate work. Both routes refuse access before unlock. Atomic, fsynced
orders and pending Telegram edits live beside the clone, never in it; closed records are
retained without automatic pruning. Long confirmations display all content before buttons.
Only order metadata is logged. Existing sandbox permissions suffice: the unit changes a
comment only, with exposure 1.3 before and for the candidate. No dependency, credential,
polkit, allowlist or planning-write change is needed.


**2026-10-20 — The bot keeps an encrypted inbox without turning inputs into actions.**
Free text can be a question, an order, or something to keep. A separate clarification-only
call asks no more than two questions; the owner can force saving immediately. Stored episodes
and reply mappings are removed, so inbox content does not become future question context.
An atomic directory per id publishes JSON metadata and optional original attachment together;
fsync precedes acknowledgement. This avoids partial visible records without another dependency.
Items remain new and local; orchestrator targets are validated repository names, with no new
network route or change to orders. The store layout is documented for a future Mac reader.

Public-page fetching uses standard-library HTTP with checked numeric socket destinations and
original-host TLS/SNI. Every DNS result and redirect must pass the public-address gate; IPv6
transition/site-local addresses are conservatively refused too. Five seconds, three redirects
and 1 MiB bound fetching. Only an isolated action-free call sees raw page text; its bounded
metadata reaches only clarification. Failures retain the URL without a summary. Attachments
use the existing Telegram library, stay opaque, and have declared/actual 20 MiB checks and a
2 GiB aggregate admission cap including the incoming file. No sandbox/dependency changes.
Inbox data stays on the encrypted volume beside orders, outside the clone and the current
weekly originals copy. No automatic deletion or processing is introduced.

**2026-10-20 — The encrypted weekly copy includes the bot inbox.** `homelab-copy` adds the
real `/srv/homelab/frontline/inbox` directory at the stable archive path `frontline/inbox`
when it exists. It uses the same age encryption and checked streaming as originals, rejects
a symlinked inbox, and leaves the planning clone, orders and markers out. The restore procedure
assigns inbox ownership to `homelab-bot`, with directories `0700` and files `0600`.


**2026-10-20 — Mac orchestrators consume the inbox through the existing root SSH account.**
A single isolated, standard-library `homelab-inbox` helper owns the fixed-path list, file and
receipt operations. Existing passwordless root sudo adds no privilege and needs no listener
or grant. Development receives general kept items and its messages; repositories receive only
their addressed messages. Receipts atomically replace metadata, preserving bot ownership and
mode; per-directory advisory locks serialize concurrent receipts without another state file.
Files and directory entries are flushed before success. Multi-id receipts commit independently
and retry idempotently. Descriptor-relative opens reject symlinks throughout the path and
non-regular/multiply linked files; attachments are read only for explicit file streaming.
The bot already renders arbitrary status values, so it needs no change to display read items.

**2026-10-22 — An owner-operated Mac queue runs resumable commands under launchd.**
The owner's corpus labelling and coding eval scripts already checkpoint their own work and
start their own loopback model servers. Keep the queue ignorant of their implementation:
absolute argv, optional cwd, FIFO, explicit play/stop, one process group at a time in any
profile. Scheduled calendar work keeps its eligibility rules and gets the next slot ahead
of queued work. Group termination and a ten-second kill bound release model memory before
another command starts. Battery pause and AC resume each require ten continuous minutes;
a wake assertion covers running work, without overriding lid sleep. One immediate retry
handles a transient command failure; a second retains the failed record and exit code.

A small atomic JSON list under the profile command's existing lock is a deliberate exception
to libraries owning queue machinery: the node's Procrastinate requires Postgres, absent on
the Mac, and Task Spooler only supplies ordering. No new dependency or node service is added.
launchd owns the persistent worker in the private installed copy, so chat, terminal and
profile-switch lifetimes do not own jobs. Per-command local 0600 output logs are explicitly
requested here and retained until removal, an exception to content-free default logging.
An optional progress-file environment variable keeps reporting independent of job internals.

**2026-10-30 — Code navigation uses offline Serena over SSH.** Serena runs on demand in
a networkless unprivileged container with a fixed reading-tool set. The single bind mount
contains a root-owned source copy and project configuration plus a writable index directory;
filesystem ownership prevents writes to source even if tool configuration is wrong.
The timer fetches the application clone’s local `main` into the separate copy; it does not
need credentials and may update a copy while a client is connected. Serena’s project
configuration and TypeScript server are controlled by the image, and projects are untrusted,
so a repository cannot select executable language-server settings. Temporary runtime files
live in a container tmpfs and the reusable index stays on the encrypted data volume.

**2026-10-30 — Image cost is captured before parsing, and alerts remain on the host.**
The live low-quality Flare proof billed USD 0.00597 in Vercel's
`providerMetadata.gateway.gatewayCost` and `cost`, with no billed-cost header. The owner
approved body metadata after a billed header, then a positive LiteLLM estimate, as sources
for the single `x-homelab-cost-usd` client header. Observe the library's raw HTTP response
before schema validation so charged parser failures remain visible; remove provider metadata
before delivery. Image SSE must finish before headers can carry confirmed final cost.
One numeric monthly aggregate table stores SHA-256 client-key identifiers and an empty-key
monthly sentinel for two alert flags. A host timer uses the existing encrypted Telegram
credential through Docker exec and the notifier, rather than exposing credentials or host
control to containers. Send acknowledgement is committed per threshold under a row lock;
an ambiguous crash after Telegram delivery can duplicate a notice because that API has no
idempotent send operation. Historical/out-of-proxy usage is not reconstructed, and Vercel's
budget remains authoritative. Arbitrary bearer keys identify trusted clients by possession;
they are not newly registered LiteLLM virtual keys.

**2026-11-02 — Native gateway video jobs share image accounting and expose operation discovery.**
Keep video out of LiteLLM's direct-provider `/videos` implementation: its route does not reach
Vercel. Follow the [gateway SDK HTTP implementation](https://github.com/vercel/ai/blob/main/packages/gateway/src/gateway-video-model.ts),
with v4 native `/video-model/start`, `/video-model/status` and SSE `/video-model`. Persist only
the Home Lab job metadata and opaque upstream operation. Reserve 8 KiB under the documented
300 KiB async-body limit; larger inline requests stay in a non-retryable asyncio task in the
existing gateway process. Passing their bodies into Procrastinate would persist prompts/media,
contrary to this contract. A restart resumes saved async references but fails interrupted
single requests without replay. Their final content is memory-only, bounded to 16 results
and one hour. Lost/ambiguous charges are reconciled in Vercel rather than guessed or retried.
An optional client idempotency token derives the job UUID from the client-key hash and token;
the primary key deduplicates starts without storing request bodies or another index. The same
job UUID is the stable upstream idempotency key. A locked job row and the existing monthly
aggregate update commit together, recording a
success or charged failure once. The existing budget, alert thresholds and image behavior stay.

Choose models from the [live catalogue](https://ai-gateway.vercel.sh/v1/models) and Vercel's
[video modality docs](https://vercel.com/docs/ai-gateway/modalities/video-generation), checked
2026-11-02. `video-grok-lite` is the cheap image-to-video default at $0.02/s for 480p with a
one-second minimum and inline inputs; `video-kling-turbo` adds documented first/last-frame
control at $0.042/s in std mode; map 720p to std and 1080p to pro ($0.07/s),
because the SDK warns that its generic resolution field is ignored; `video-grok` adds video editing at $0.05/s for 480p and
$0.07/s for 720p. Grok's native API accepts a base64 data URL for source video, carried by the
SDK's `videoUrl` option. Do not pass a client-supplied URL. Seedance's cheaper catalogue prices
do not qualify because Vercel documents hosted-image inputs. HeyGen's $0.01/s route always
produces audio, so it is excluded from this no-audio default and acceptance selection.
First-frame and reference-image controls cannot be combined on the selected models; refuse
that request rather than emit a warning and silently ignore the start image. Grok's general
reference-image capability is published with this combination restriction. Editing accepts
neither reference images nor output duration/resolution controls.

Topaz is the documented native upscale option. Use the single verified `image-upscale-wonder`
and `video-upscale-proteus` as their operations' defaults. The owner explicitly allowed one to
four verified models per operation, and null pricing where no published price can be found.
Vercel's [Wonder page](https://vercel.com/ai-gateway/models/wonder-3.5) publishes a starting
$0.08/image and [Proteus page](https://vercel.com/ai-gateway/models/proteus) a minimum
$0.08/video, although `/v1/models` has empty Topaz pricing. Publish those as marked minima,
not invented per-resolution quotes. Proteus accepts inline file bytes through inputReferences;
Home Lab never uploads to public storage. Its fixed output controls discard audio and use MP4
with H.264. Starlight is omitted because its required accurate source metadata complicates the
client without adding an operation. Wonder uses the same native v4 image transport, exposed
as a new multipart image-edit purpose; the existing image purposes remain on LiteLLM.
GPT and Nano profiles gain operations, capability and price projections from their existing
profiles, retaining their output estimates and reference charges. No general image model is
misrepresented as an upscaler. One default per supported operation is advertised.

**2026-11-05 — Task tokens are files of hashes, enforced by the existing middleware.** A task
container must not inherit the network trust other clients have, and a master key or virtual
keys would change every client. The store is a root-written directory mounted read-only into
LiteLLM: a token needs no database, a table would need a migration the proxy does not own, and
deleting a file is an immediate revocation. The subnet check uses the socket's peer, which Uvicorn
rewrites only for loopback peers. `application/json` is required from the subnet because LiteLLM
chooses its parser by content type, and the body it reads must be the one the rule judged.

**2026-11-05 — The host treats a working copy as hostile, even for git.** The runner is root and
an agent can write anywhere it can reach. Host-side `git diff` would execute a planted
`core.fsmonitor`, filter or hook as root. So git runs only in containers, with `.git` mounted
read-only in all three steps: that also protects the base commit and later host use of the copy.
A tar of the base would have been the alternative, with more moving parts and no gain once `.git`
cannot change. `.venv` is read-only for the agent and the check so a passing test cannot come
from a replaced pytest; the agent has no package index, so it loses nothing. The check step
writes the diff because a separate container would be a fourth step: stdout carries the diff,
stderr the check.

**2026-11-05 — One task run at a time, by lock.** Docker's `enable_icc=false` would keep task
containers apart but also cut them off from LiteLLM on the same bridge, and a network per run
would need LiteLLM to join and leave networks. A lock is enough for hand-run trials.

**2026-11-05 — The task image reuses the context image's Node digest.** One already-reviewed base
on the node. Bookworm has no Python 3.13, so the uv version pinned for that image installs it;
the build refuses a Node below Pi's 22.19 minimum rather than trusting the tag's name.

**2026-11-05 — A task file's jobs commit with its tasks.** Procrastinate can run a defer on a
caller's connection, so the rows and the jobs share one transaction. Deferring after the commit
could leave a task that never gets a job, with no sign of it. The share lock on earlier dependencies
closes the same gap from the other side: whatever marks one done cannot miss a task that is still
being written.

**2026-11-05 — One slice can arrive in several files.** A repeat is refused per slice and position,
not per slice, so a later file may add positions, and `depends_on` may name earlier ones in the same
repository and branch. Dependencies are positions because the planner has no ids. Stored rows hold
task ids, and a task with an earlier `done` dependency is deferred at once.

**2026-11-05 — `severity` is free text; `priority` is an integer.** Nothing reads severity yet, and
a check on a guessed vocabulary would refuse good files. Priority has a meaning already: it is
Procrastinate's own job priority.

**2026-11-05 — `routes` is checked only as a list.** The table is edited directly and a stricter
check would have to change with every new route kind. Whatever uses a route validates it there.

**2026-11-05 — Claiming calls Procrastinate's SQL function, not its job manager.** A job in `doing`
and a task in `running` must change together, and the job manager runs on its own connection.
`procrastinate_fetch_job_v2` and its neighbours are the library's own state machine, called on the
caller's transaction, the way `defer` takes an external connection. A library upgrade that renames
them fails the first claim, loudly. The job has no worker id: Procrastinate's worker registry
expects heartbeats that a `docker exec` does not make.

**2026-11-05 — A claim stops the slice, not the end of a task.** After `escalated` or `failed`, other
tasks of that slice may still have jobs, and a later file can add more. Checking at claim covers
both in one place. The discarded job ends `aborted`, because its task is `queued` and has not run.

**2026-11-05 — Only a failed check retries on the same route.** Its output tells the agent something.
A spent budget, a refused commit or a failed agent would most likely repeat, so they move to the next
route. Each attempt clones again: the copy of a failed attempt is what failed.

**2026-11-05 — The agent's commit message is a file in the tree.** `.git` is read-only for the agent,
so it cannot commit, and Pi's last reply is prose for no reader in particular. An untracked
`.task-commit-message` is plain to ask for and easy to exclude. A run without one fails, as a refusal.

**2026-11-05 — The commit step uses `commit-tree` and the system Python.** `git commit` would look at
the working tree and submodules, and a policy over paths with odd names is safer in Python than in
sh. By full path, because `.venv/bin` is first in the image's `PATH` and `uv sync` has run the
repository's build backend. That also means the step cannot trust `sh`.

**2026-11-05 — The proxy filters URLs, not domains.** tinyproxy's domain filter would pass a plain
`GET http://pypi.org/`, as `ConnectPort` governs only `CONNECT`. With `FilterURLs`, a tunnel is
matched as `host:443` and a plain request as `http://...`, so anchored rules allow HTTPS alone.

**2026-11-05 — A missing push key ends the task, after its check.** A check first would have saved
the model spend, but the first trial on the node needs to reach a passing check before any key
exists. The task ends `escalated` with `push_key_missing`, and its diff stays in the run folder.

**2026-11-05 — GitHub's host keys are in the repository.** `accept-new` would trust whatever answers
first, on the one connection that carries a write key. The keys are public and change rarely; a
rotation fails closed, as a failed push.

**2026-11-06 — A request that did not finish cleanly still writes a null cost line.** A stream cut
short or a middleware fault could have billed something, and a missing line would let the run sum
the lines that did arrive. The null makes the container's cost unknown, never a partial sum.

**2026-11-11 — Configuration hashes use compact JSON pairs.** Hashing the sorted file names and
SHA-256 values needs an unambiguous byte encoding; compact ASCII-escaped JSON pairs give it one
portable encoding. The manifest includes notes as well as files Pi reads, so a change to the
recorded hypothesis also changes the setup's identity. Explicit command-line purpose and budget
options remain available for the task runner's route and retry policy.

**2026-11-12 — Management reads are open on loopback.** Routes and provider state contain
no addresses or credentials, and Workshop's server is their only caller on the node. Like
`/health`, these reads need no key. Future writes will carry a scoped key. The configured
first route is reported as live; the table does not expose runtime gateway selection.

**2026-11-15 — Platform containers can reach the bot order endpoint.**
A client moving onto `homelab_default` needs the existing order endpoint at the node's
Tailscale IPv4 on TCP 8110. Its bridge traffic does not enter on `tailscale0`, so the
input drop policy blocks it despite the tailnet accept rule. The owner chose one ufw
input accept for TCP 8110 from `172.18.0.0/16`, trusting that platform subnet without
adding another port or source. The listener address, lack of a key, and IPv6 rules stay
unchanged. Tailnet peers remain gated by Tailscale policy; platform containers use the
source-subnet rule. This extends the reachability recorded in the 2026-10-20 decision.

**2026-11-16 — Run keys carry repository policy.** Each root-owned key-file entry includes its
own repository-to-default-branch map beside application identity, digest and scopes. The API
uses the authenticated entry rather than merging permissions across keys for an application.
Postgres stores runs and task history, with no repository-policy table. Run ownership remains
application-wide, so key rotation does not change which application owns existing records.
The listed default branch and `main` are refused before a new run is written; the host retains
its independent remote default-branch guard.

**2026-11-16 — Runs reuse today's task queue and own their goal once.** Each supported run becomes
one task and a Procrastinate job in the same transaction. The task's goal is empty and claim
resolves `homelab_runs.goal`; assets are added to its ticket in memory. A request fingerprint
compares validated content without copying the goal into JSON or queue arguments. The host
protocol and `homelab_roles` remain unchanged. Rollback must drain or stop queued run-linked
tasks before restoring claim code that cannot resolve their goals.

**2026-11-16 — Run change cursors serialize with bridge writes.** A sequence alone can allocate
a revision before its transaction commits, letting a reader skip that late commit. Bridge
writers and feed reads therefore share a Postgres transaction lock, acquired before task/run
row locks. Triggers update revisions for task, attempt and usage changes. The cursor carries
an application-scoped revision and reads at most 100 records in change order. Ordinary unlinked
tasks keep their existing concurrency.

**2026-11-16 — Unsupported execution requests fail before storage.** Read mode and any supplied
`limits` are refused with 409, `status_reason:role_not_available`, and an execution-service
message, without a run or task. Today's executor cannot enforce those policies across attempts
and review. Cancellation after claim returns `not_resumable`; queued cancellation still works.
The history hint is recorded while the runner keeps its complete single-branch clone. Its
finish protocol reports no delivered commit SHAs or final message, so those fields remain
empty/null rather than inferred. These boundaries preserve the existing host executor.

**2026-11-16 — The task worker uses DeepSeek v4 Flash.** The owner moved `task-worker`
from `deepseek/deepseek-v4.1-flash` to `deepseek/deepseek-v4-flash` after v4.1 Flash
stalled until timeout on Pi requests carrying its system prompt and tools, although plain chat
still answered. Results from `pi/base` before and after the move are not comparable.

**2026-11-17 — The ticket reviewer has its own purpose without reasoning.** Use `task-reviewer`
with the same model and gateway as `task-worker`, but `reasoning_effort: none`. In two eval
runs on 2026-11-16, two of seven review rounds ended `review_failed` because the final assistant
message contained only a thinking block and no text or `VERDICT:` line; worker turns passed
their checks every time. The role table is updated separately by the operator.


**2026-11-17 — The launcher creates task work as the existing task account.** The orchestrator
uid 21020 must never own or write a folder it asks the launcher to mount: ownership otherwise
allows swapping a directory or link after the helper's no-follow check and before Docker's
mount. Root-controlled parents and task-owned children close that window. All clone and
working-tree writes happen in launched containers. The launcher excludes overlapping shapes and folder
lifecycle operations on one work id, closing the same race through a second container. The owner approved a fixed clone shape
on the existing `homelab-fence` network/proxy because the package-only and model-only task
networks cannot clone from GitHub. Its sole bind is `/work`; it has no logins, takes only a
validated repository/branch, disables hooks and credential helpers, and executes system Git
without a shell. CLI routes retain the existing `cli-run` profile; offline data containers
replace the old root runner's file copies without giving `runs` ownership of mounted folders.

**2026-11-17 — Container pushes use one-repository App tokens and a sanitized Git directory.**
The platform App replaces per-repository host deploy keys. OpenSSL signs a short-lived RS256
JWT; each push requests a fresh installation token with `repositories` restricted to that
repository and contents-write/metadata-read permissions. No Python JWT dependency is added.
The token travels only in an in-memory Git authorization header, never a URL, argument, file
or log. An explicit HTTPS URL/refspec, hooks/credential helpers off and no working-copy config
keep the push independent of repository settings. A temporary Git directory exposes only
objects and refs; the existing deny-list scan and its canary inspect every outgoing commit
before push. The default branch and `main` remain refused.

**2026-11-17 — One exact verdict line may occur anywhere in the final review message.** On the
ticket reviewer, one of five measured reviews wrote `VERDICT: FIX` followed by more text;
the host's last-line parser reported `review_failed`. Only the new container runner accepts
exactly one line `VERDICT: PASS` or `VERDICT: FIX` anywhere in the final assistant message.
Zero or multiple verdict lines fail closed. Notes comprise the other lines with the existing
8 KiB limit. The old scripts retain their parser until the runner switch.

**2026-11-17 — The disabled runner checks host cgroups and shares a Postgres lock with claims.**
The old runner has no lifetime database session, so an advisory lock alone cannot detect an
idle but active host service. A read-only bind of the `system.slice` parent exposes its
`cgroup.events` populated flag without a Docker/systemd API or a privileged helper. Startup
refuses active or unreadable state, then rechecks after taking a lifetime session lock.
Legacy claim/recovery CLI processes acquire the same lock, preventing them claiming if the
host service starts later. A lock-session watchdog terminates live launched containers on
connection loss; the next runner cleans up recorded containers before recovery/claim.
Holding the unchanged root task script's flock through a read-only `/run/lock` bind also
excludes manual runs; its ephemeral root:10001 0640 inode is prepared at the switch, and
missing or unreadable state fails closed.

**2026-11-17 — Whole-run copies stay launcher-owned, including private clones.** Slice, cut
and review use launcher-created uid-21000 work/run pairs in the existing roots; no mirror
is retained. A new branch starts at the fetched remote default tip, an existing branch at
its own tip. Clone and checkout/configuration writes happen only in launched containers.
One-repository App authorization reaches the fixed clone as an environment-only HTTP header,
with redirects disabled, no logins and no credential persisted in the copy. The optional
`cli-run` read-only work bind preserves writable run output and existing callers' defaults.
Bundles can stream through the existing socket descriptors, avoiding an orchestrator mount
of the harness folders. The owner explicitly approved the optional read-only flag.

**2026-11-17 — Delivery checks the exported diff against the pinned base.** Allowed paths
and pinned paths are enforced independently of harness instructions, outside the copy and
before a push. Null allowed paths means unrestricted, an empty list permits no changes;
entries cover themselves and their descendants. The diff disables renames so deletion or
renaming of a pin cannot bypass the check. An invalid path set ends the run with
`outside_allowed_files`, without delivering any part. Bundle head/ancestry validation, the
remote default guard, the public outgoing-commit deny-list scan and non-force App push
remain separate checks.

**2026-11-17 — Ordered executor fallback waits durably on subscription windows.** Each new
run tries its configured role/level list in order: Codex below 99% five-hour usage, then
Claude below 90% with a reading less than an hour old or a passed reset. Claude probes happen
only when needed, after 30 minutes of age and at most hourly, including failed probes across
restarts. Weekly readings are retained, without adding another gate. No usable executor
means a scheduled Procrastinate retry at the earliest reset; unknown readings fail closed
and retry in an hour. Once started, conversation and usage-limit resumes retain the same
executor, session and copy. The two-worker `runs` queue uses Procrastinate repository locks;
tickets keep their independent serial queue.

**2026-11-17 — CLI prompt stdin preserves the existing API bounds.** The owner authorized
an optional `stdin` flag after the 64 KiB launcher line proved too small for the contract's
200,000-character goal plus 200 KB of assets. A third regular-file descriptor carries a
bounded JSON envelope. The launcher validates separate goal/asset limits, snapshots it into
an anonymous memory file, and passes only the rendered prompt to Docker stdin. No content
enters argv, records or logs, and existing callers retain their previous no-stdin behavior.
The owner also authorized changing `api/run_contract.py` to admit read mode only for enabled
whole-run roles; explicit limits and ticket/eval read mode keep their existing rejection.


**2026-11-17 — Launcher work roots may be root-owned sticky directories.** Task and CLI
create/remove operations accept root-owned parents with no group/other write, or with the
sticky bit set. Factory already uses root:root 1733 work/run roots so its runner can create
entries. Sticky directories let only root or the entry owner rename or remove a child;
the launcher-created children remain owned by the task account or uid 21000. The existing
collision check and mkdir's refusal of existing names keep pre-created entries out.
Non-root-owned parents and writable non-sticky parents remain refused. No other launcher
validation or folder ownership changes.


**2026-11-17 — Cuts may write; reviews stay read-only.** Factory’s cut commits the ticket
flow’s failing tests, so enabled cut runs accept write mode as well as read mode. Only
review rejects write mode. Branch protection and independent delivery checks still apply.

**2026-11-17 — Harness sessions outlive retained work copies.** The whole-run loop uses
launcher `cli-remove` for failed/cancelled copies immediately and for other ended copies
three days after their last turn ended, swept hourly. It holds the existing run-store lock
against claims/messages and retries busy-folder refusals. Removing both folders clears
copy readiness and `resumable`, without deleting the harness login’s session. An uncancelled
conversation can accept a later message, prepare the branch afresh and resume that session
with the original executor. Pending messages and usage resets still gate additional turns.
Incomplete preparations are tracked before clone so their failures can be cleaned up.

**2026-11-17 — Confirm a lost launcher's stop before another run.** A whole-run worker
retries the stop for the affected launcher run before recording a sandbox failure. An
`unknown_run` stop is confirmation that no launcher run remains. If stopping still cannot
be confirmed, the existing service-level fail-closed path remains in force, preventing a
new claim while a container may still be live. Other workers are not stopped by this retry.


**2026-11-18 — Tickets execute the catalogue and use the check as their gate.**
`config/executors.yaml` is the only ticket worker selection source. The ticket row matches the
slice row at each level; `usage.choose` supplies the same ordered fallback and reset policy.
Only a usage limit advances the list. With no usable executor the serial task returns to
Procrastinate with a scheduled retry and its run waits `usage_limit`. Each attempt records
its actual executor/hash. Codex and Claude share `slices.command` on `cli-run`, with a ticket
option for the plain copy (no Git metadata or final-message schema); existing slice commands
are unchanged. The complete rendered ticket travels in the existing stdin work envelope to
preserve the API's goal and asset bounds without putting content in command arguments.
The task path retains fresh clones, pinned paths, regular allowed-file import,
the check, commit and push, including one rerun on push rejection. A failed check retries once
with its output, then escalates. Tickets have no hosted review or review feedback; the client
reviews the slice before merge. Eval and other Pi configurations still run Pi, without review.
`runs` claims without reading `homelab_roles`; the legacy claim CLI, table, schema and installed
rollback runner remain unchanged in purpose until that runner is removed. No migration,
launcher/node change, executor-table shape change or run-contract change is needed.

**2026-11-18 — Ticket delivery carries its outgoing SHAs into task completion.**
The sealed Git view lists `origin/<branch>..commit` oldest first before push, including for
private repositories; the public deny-list scan reuses that list. Only a successful push
passes it through the attempt and work results to the internal finish event. Task completion
appends it in first-seen order without duplicates inside the existing transaction, beside
the trigger that ends the linked run. Failed/rejected attempts and kept evals contribute
nothing; repeated finish events change nothing. No migration or public contract field changes.
Ticket default lookups and clones share the slice path's Git authorization helpers; metadata
reads share its authenticated privacy lookup. The independent public configuration fetch
also authenticates with a token scoped to its own repository. Credentials remain in memory
and clone environment headers, with redirects disabled and no URL/argument/log credentials.


**2026-11-18 — Eval attempts use real pipelines and sealed grading.**
The run mark is `{set, case, executor}` rather than a Pi configuration name. Its single entry
uses the catalogue validator but bypasses catalogue selection and fallback; usage limits
wait for that entry. Pi remains ticket-only. Enabled slice/cut/review requests follow their
whole-run path and tickets their existing path, allowing clients to compose the same attempt
and later review as real work. Both delivery paths require eval writers to use `eval/` and
refuse that prefix for real writers, retaining the private-content scan and delivered commits.
Kept diffs, export handling and `/v1/tasks/eval` are removed from the active service; old mounts
and the disabled rollback runner stay installed.

The eval-only `check` role omits its executor and grades `base_commit` after ticket preparation
and an overlay of selected regular files from another commit of the same authorized repository.
An independent authenticated bare Git fetch obtains both exact object ids even when they are
on different branches; bundle import and overlay writes happen only in launcher data containers.
Only base objects reach preparation; hidden objects are imported afterward, offline, so
package access cannot expose hidden tests. No repository code executes in the service. Overlay
installation refuses links/submodules and
linked destination directories and replaces files with fresh inodes. The unchanged networkless
check shape protects Git and `.venv`, with no agent, commit or push. A command completion,
including nonzero exit, is `done` with its exit and bounded output tail. Store the result inside
the existing request JSON, with an empty internal selection/hash projected as null executor/hash;
no schema or launcher change is needed. Whole-run completion updates its task mirror first and
its authoritative run state last in the same transaction because the existing bridge trigger
also sees marked whole runs. Real request fingerprints omit the new null overlay field so
pre-upgrade idempotent retries still match. Review remains the client's separate run; hidden tests reach only
the grading copy. Deployment is a platform restart and client-owned public eval/check smoke tests
after review and merge.

**2026-11-19 — Home Lab owns typed decisions with Jev behind the contract.**
`POST /v1/decisions` accepts named text, questions/choices and 1–5 repeats through the existing
run-key authorizer with `decisions:write`. A private TypeSafe adapter keeps Jev's wire shape
out of clients and can later be replaced by a local model. Votes aggregate by count, then mean
probability, then request choice order for exact ties; confidence and probabilities are means
and agreement is the winning vote share. The API alone receives the provider key from its
private environment. One new content-free call table records metadata, tokens, configured
decimal input cost and status, including refusals and known charges before a later repeat
fails. A transaction advisory lock serializes admission through recording, avoiding concurrent
calls bypassing the separate UTC monthly cap; the crossing call may finish. Price and cap are
environment configuration, with Compose defaults of USD 0.042/million input tokens and USD 20.
No provider messages, content, answers or keys are stored or logged. Each repeat has a
30-second HTTP timeout without retries or redirects. No LiteLLM, run execution, other service
or host-file change is needed. The owner sets the key, grants the caller scope and restarts
the platform after approval and merge; live acceptance belongs to the owner.

**2026-11-19 — Claude executes first for this period.** By the owner’s choice, slice and
ticket standard/strong and all cut levels try Claude first, with Codex as fallback. The light
slice and ticket rows and all review rows retain their order. A later PR will restore the order.

**2026-11-19 — The documents are restructured around a router and per-part references.**
Executors start from a task prompt and these documents, so stale or scattered facts became
wrong facts in prompts. `AGENTS.md` is now a short router with the CI commands, the hard rules,
a document map and the update rule; its host-file mode table moved to `docs/host-files.md`.
`ARCHITECTURE.md` keeps only parts, ownership, flows, placement, other repositories and the
eight rules; its per-part detail moved, with the matching reference text from the runbook, to
one document per part (`docs/gateway.md`, `mac.md`, `telegram-bot.md`, `runs.md`,
`node.md`, `knowledge.md`). `docs/operations.md` keeps the node-wide procedures, including the launcher and fence installs
and the host-file mode table that existing tests read there, and points to each part's steps. `docs/contracts.md` lists what other systems depend on. `docs/claims.json`
records the core documents' claims with their cited lines for Factory's `cplane docs-verify`;
the per-part references are detailed documents outside that core set, like the existing API
guides. A link test in `uv run pytest` keeps the map, links, anchors and citations resolvable.
Measurement narratives and completed one-time steps were dropped; git keeps them.

**2026-11-20 — Strong reviews move to Claude Sonnet.** Reviews were most of the Claude use, and 25 of 37 review runs in a 30-hour sample ran on Opus at the strong level. A trial showed a cheap classifier cannot replace the review, so the review stays on a cheaper model. By the owner's choice after the review-cost trial, `review.strong` is now Claude Sonnet first, then Codex gpt-6.1-sol high, like `review.standard`. No other row changes.

**2026-11-20 — The run-api contract is a generated, committed OpenAPI document.** Home Lab is
moving to machine-checked contracts, each generated from code and committed in the provider,
with the user keeping a pinned copy. The decisions: (1) wire models move from
`api/run_contract.py` to `contracts/run_api.py`, only boundary models live in `contracts/`, and
no re-export remains; (2) the routes keep parsing bodies by hand, with the request schema
declared through `openapi_extra`; (3) response models describe the run record, listing page,
message and cancel results through `responses=`, and a test validates the real builders'
output against them; (4) `python -m homelab.contracts.export run-api` prints the document of the
`/v1/runs` routes only, committed as `contracts/run-api/openapi.json`; (5) requests stay
`extra="forbid"` and strict until a later slice makes readers tolerant; (6) one CI step installs
Factory's pinned `factory-contracts` and a checksum-verified `oasdiff`, checks the committed
file is generated and, once the file exists on `origin/main`, that no breaking change appears.
That step is not in this PR: a test pins the digest of `.github/workflows/ci.yml`, so a
follow-up slice adds the step and updates that digest.

**2026-11-20 — CI checks the run-api OpenAPI document.** The `test` job installs the pinned
`factory-contracts` tool and checksum-verifies `oasdiff` v1.37.0, checks that the committed
document matches its export command, and checks compatibility against `origin/main` when the
base document exists.

**2026-11-20 — Push tokens carry the workflows permission only when a run changes a workflow.**
GitHub refuses a push touching `.github/workflows/` without it, and the down-scoped token never
had it. `GitHubApp.token(repository, *, workflows=False)` adds `"workflows": "write"` only when
asked; `push_checked` asks only when the base-to-tip diff adds, changes or deletes a path under
`.github/workflows/`, using the same path listing as `checked_bundle`. Other callers keep the
default. `.github/` stays owner-reviewed through CODEOWNERS, so the merge still waits for the owner.

**2026-11-20 — Run-api readers are tolerant and report their usage.** A sender newer than the
provider must survive a provider rollback, and a later expand step needs to know which request
shapes and fields applications still send. The run-api request models now share a base with
`extra="ignore"` and `strict=True`; `RunEval.executor` uses a tolerant subclass of `Executor`,
while `Executor`, its catalogue loader and `homelab.tasks.submit.Strict` stay strict. By the
owner's answer (option B), the base keeps `"additionalProperties": false` through
`json_schema_extra`, so the published request schemas are unchanged and still tell senders to
send no unknown field. Unknown fields are ignored, never stored or echoed, and their schema
paths are recorded with sanitised names, at most 32 per request; every accepted POST adds to a
daily counter keyed by contract, application, operation and shape (`base` today, from one
function). Recording is best effort. `GET /v1/contracts/usage` (`runs:read`) returns the last
30 days for every application and joins the committed document. A `422 invalid_request` from
`parse` adds `contract`, the schema path of the first error, and the document's SHA-256,
never a value; an error raised by a request-level validator has the path `$`. CI's contract
step moves to Factory commit `b8326249`, whose tool accepts a new operation and a new
response enum value as compatible. There is no reject mode yet; it arrives with the first new
boundary check.

**2026-11-21 — Missing eval executors name their field.** A non-check run with an eval mark
needs an executor; its validation error now locates `eval.executor`, so the refusal names
`$.eval.executor` without changing the schema or exposing caller values. The overlay refusal
keeps precedence when both constraints fail.

**2026-12-02 — The old host runner is removed.** `runs` replaced `homelab-task-runner.service`
on 2026-11-17; the host runner then stayed stopped and disabled for two weeks as the rollback,
and nothing called it. This change removes `homelab-task-runner`, `homelab-task-run`, their
unit, the `homelab-task-run.lock` tmpfiles rule and their tests. In `runs` it removes the
safeguards that existed only for the old runner: `legacy_inactive`, which read the unit's
cgroup through the `/run/host-services` bind, `host_run_lock`, the flock on
`/run/host-locks/homelab-task-run.lock`, both binds and their refusals. `runner_lock`, the
Postgres advisory lock that keeps a second `runs` out, stays, as do the `tasks` queue and
`run_coding_task`. There is no fallback execution path: a launcher or `runs` failure is fixed
forward or by the platform rollback. The task profile's parity test now compares the launcher
with what `homelab.runs.task_run` sends. `queue-notice` keeps version 1; its only user is the
Mac queue. The node removal steps are in `docs/operations.md`.

**2026-12-03 — `contract` becomes optional in run-api requests (expand step).** Run requests
and messages may omit `contract`; a present value must still be the integer 1, and answers
keep `"contract": 1`. The field is published as `{const: 1, type: integer}` outside `required`,
through an alias with `WithJsonSchema` and without a `default`, because a plain
`Literal[1] | None` would publish `anyOf: [1, null]` while the reader refuses `null`; the only
schema change is `contract` leaving `required`. `request_document` hashes an absent `contract`
as 1, so a retry with or without it matches and stored `request_hash` values stay valid with no
migration. Usage counts `base` for a body that carries `contract` and `unversioned` for one
without it and for bodiless POSTs; `base` is removed once its count has been zero for 7 days.
The reverse direction reports `request-property-became-required` on `POST /v1/runs` and
`POST /v1/runs/{run_id}/messages`, declared in `contracts/run-api/breaks.json` by
`factory-contracts declare-break`; CI's contract step moves to Factory commit `5823422b` and
passes `--breaks`.

**2026-12-03 — The run path recovers by itself.** On 2026-11-20 `runs` stopped at start:
`task-recover` asked Docker about each of 2,542 launcher records, took about 33 s, and the
30-second client timeout failed `recover()`; `restart: "no"` kept it down. `task-recover` now
skips a record whose `exit_code` is set: that run has ended, and every launcher container
carries `--rm`, so its container is gone or removes itself when it ends. Records with a null
`exit_code` are still checked and removed as before. No record is deleted, because records keep
run ids single-use until reboot; the cost was the Docker call per record, not the files.
`recover()` gives `task-recover` 300 seconds; other launcher calls keep 30. `runs` now has
`restart: unless-stopped`, like the other long-running services. Separately, on 2026-11-21 a
Claude run changed the Claude login folder to 0711 and the fence refused every later run. A
repair by `chmod` was considered and rejected: the fence check runs inside the launcher, whose
`ProtectSystem=strict` sandbox has no write access to `/srv/factory/logins`, and widening it
would give the root launcher write access to credentials. The fence instead accepts the folder
when it is a real directory owned by 21000:21000 and group and others have no read or write bit
(`mode & 0o066 == 0`: 0700, 0710, 0701, 0711). The parent `/srv/factory/logins` is root 0711
and the credential files keep their own 0600, so a search bit lists or reveals nothing.

**2026-12-03 — A stopped or unhealthy container reaches the phone.** `homelab-health.timer`
runs a read-only Docker check every 15 minutes over a reviewed `watch.json` plus a node-only
`watch.local.json` for private applications. A problem is sent only when two checks in a row
see it, so a deploy (about a minute) does not alert and a real failure arrives within about 30
minutes; each problem is sent once and its end once. The "since" time is the first check that
saw the problem, so `missing` has a time too. Leftover containers of a watched service do not
count as a problem while another container of it runs healthy, and compose one-off containers
are ignored. The unit loads `token.cred` with `LoadCredentialEncrypted=`, as the other
notifying units effectively do (directly or through their `credential.conf` drop-ins), because
the rebuild creates no plaintext token; the brief's `LoadCredential=` path would not exist on a
rebuilt node. A locked volume makes the script exit quietly instead of a unit `Condition=`,
because a skipped run can stop `OnUnitActiveSec=` from firing again. The unit runs as root
without capabilities (root owns the Docker socket) and returns `EPERM` for filtered system
calls, because the Docker CLI's Go runtime calls `setrlimit` at start.

**2026-12-03 — Codex executes first; Claude reviews first.** `slice` and `ticket` at `standard`
and `strong` now try Codex first (gpt-6.1-terra medium, gpt-6.1-sol high) and fall back to Claude
(sonnet, opus), as `light` already did. This reverses "Put Claude first for current work" (#138)
for execution only: the owner plans and reviews with Claude and executes with Codex. `review`
still tries Claude sonnet first and `cut` Claude opus first.


**2026-12-03 — Originals leave the node nightly for R2.** The 01:00 UTC persistent timer
streams the existing age archive through Ubuntu rclone to a bucket locked for 30 days with
30-day lifecycle deletion, both configured by the owner. A bucket alias and
`no_check_bucket = true` avoid bucket creation/listing permissions. Size is read for that
one object before confirming; one clock reading names it and records the last good copy.
A failed stream kills rclone before EOF so it cannot publish a partial locked object.
The root-only node configuration is entered interactively with a hidden secret and passed
by file path, never credential arguments or unit environment. The service keeps only
`CAP_DAC_READ_SEARCH` for application-owned originals and the private inbox, with read-only
data and credentials. A locked volume fails and alerts rather than skipping the nightly run.
The existing daily reminder now alerts after strictly two days without a good copy by either
R2 or SD card. The Mac `/backup` workflow, archive contents, encryption and state shape stay
the same; the node still cannot decrypt. Restore fetches an archive to the Mac before the
existing age extraction. Host installation and the runtime wrong-bucket alert test wait for
merge and owner review; no node credentials or retention rules are managed from this tree.

**2026-12-03 — Pin the official rclone release for R2.** Ubuntu rclone 1.60.1 fails
multipart uploads against R2, so the node uses the official v1.76.0 release, pinned and
held. `RestrictSUIDSGID` is off for the copy unit only because it makes tar stat fail
with ENOSYS.

**2026-12-10 — Inspect runs reach the read-only Workshop through the browser.** The new
read-only `inspect` role uses `cli-inspect`, restricted to the runs service's uid 21020.
It retains the CLI fence and joins the internal browser network in the same Docker run;
only `browser` bypasses the proxy, so other traffic still meets the existing allowlist.
Other roles keep `cli-run` without browser MCP configuration. Factory's manifest starts
`ui-readonly` for the browser to walk. The inspection report describes the installed UI and
belongs in Factory's private run records, outside PRs: observations can contain private UI
content and concern an installed release, rather than a source change to review.


**2026-12-10 — Whole runs receive skills as files.** Skill assets live in the work copy's
`.git` directory with excluded relative links for Codex and an added directory for Claude.
This needs no new launcher mount or fence change.

**2026-12-10 — Compare installed command paths after normalization.** The deployer's optional
`host_files` mapping rejects repeated destinations after collapsing `.` components, so two
spellings of the same installed command cannot evade the duplicate check. The optional
extension retains deployer contract version 1; manifests without it keep their behaviour.

**2026-12-11 — A reached weekly limit also moves a run to the next executor.** This replaces
"without adding another gate" of 2026-11-17. With Codex's week used up and its five-hour
window open, every choice took Codex, its turn ended at once at the limit, and Claude was
never tried. Both windows now count with the executor's threshold, and an executor is blocked
until the latest reset of its reached windows. A wait can thus last days, while Procrastinate
lets a sleeping job hold its repository's lock against every later or less important one. A
waiting whole run therefore looks again within the hour and queues behind the others, at no
higher priority than theirs, rather than sleeping until the reset; `resume_at` keeps the true
time. Cancelling a run cancels its scheduled job for the same reason, and a run that waits at a
usage limit can always be cancelled, also before its first turn or with a message queued.
Tickets have no lock and keep their schedule.

**2026-12-11 — The health check also reports disks, timers and executor logins.** A Claude
login ended on its fixed day and every run failed for days with no message, so the check that
saw containers only now sees the other three failures that reached nobody. Limits live in a
reviewed `checks.json` plus a node-only `checks.local.json`; a test requires every timer to be
listed or excused. The four parts run independently and a part that cannot run keeps its open
problems, so one broken source neither hides the others nor sends false recoveries. A disk is
solved only 5 points above its limit to avoid flapping. A timer that never fired counts from
the boot. A failed timer service is reported only when it has no `OnFailure=`, which already
alerts. The unit gains `CAP_DAC_READ_SEARCH` because the login folders are `0700` and owned by
service users; the script takes only the refresh token's presence and Claude's end time from
them, and states no other value in messages, state or logs.

**2026-12-11 — A watcher outside the node reports a silent node.** Every alert started on the
node, so a node that is off, offline, locked after a restart, without a working bot token or
with a stopped check told nobody. The check now ends, only when all four parts ran and every
message was delivered, with one GET to the owner's check at a hosted heartbeat service, which
alerts after 20 minutes of silence. A reported problem does not stop the signal; the node is
still alive. The address is a secret, so the owner types it into a node-only `0600` file and
the script never logs or stores it, and a failed signal is logged by error class and does not
fail the unit, since the outside service is the one to report the silence. The timer moves from
15 to 10 minutes so that a signal fits the period; a failure still needs two checks and so
arrives within 20 minutes. This corrects the entry of 2026-12-11 on disks, timers and logins:
it says every run failed for days with no message. In fact the Claude login had ended around
2026-12-06, no Claude run was tried until 2026-12-10, and then every run failed within seconds
until the owner logged in again; the messages named the waiting work, not the login.

**2026-12-11 — The fence image can start an empty test database.** An agent in the fence wrote
database tests and could not run them, since its container held no Postgres; CI found the
mistake after the agent had finished, and in one application 7 of 52 pull requests stopped
that way in two weeks. The image now holds Postgres 17 and a `test-database` command that,
only when called, starts one empty database on a Unix socket in `/tmp` with no TCP port, no
password and no volume, and prints its URL; `tests/conftest.py` uses it when no database is
named. The fence's limits, network and mounts do not change. The write-ahead log is kept small
because the default one filled the 512 MB temporary disk. The files are copied from
`pgvector/pgvector:pg17-bookworm`, the image CI's own database service uses, because Debian's
`postgresql` packages bring `systemd` into the image and a test that is skipped without it then
fails. `psql` from the copied files does not run against the image's older `libpq5`; nothing
needs it.

**2026-12-12 — Closing a finished run preserves its ending; push refusals name their check.**
Client cleanup previously rewrote answered conversations as cancelled. Closing a finished
conversation now keeps its status, final message and finish time, disables resume and records
`closed_by_client`; queued work, descendants and usage-limit waits keep their cancellation
semantics. Closed conversations reject new messages even after copy removal and release branch
exclusion. Repeated closes do not change the record. Push refusals retain `push_refused` and
add nullable `status_detail`, using only fixed check names, never Git output or denied content.
Token acquisition is a repository read; failed bundle export is a Git failure. Ticket attempt
outcomes and retry behavior remain unchanged; their end-task events carry the detail into the
run, and whole-run completion stores it with the outcome in one transaction. Schema startup
extends the existing reason check and adds the nullable column without rewriting old records.
These are compatible additions to run-api version 1.

**2026-12-13 — A run may request one harness without vendor fallback.** The optional
`harness` field restricts the ordered role/level catalogue to Codex or Claude at submission,
whole-run dispatch and ticket dispatch. Usage limits keep the existing waiting and retry
policy within that filtered list; an empty list is refused before storage. Eval marks already
name an exact executor, so combining them with a harness is refused. Null harness values are
omitted from stored request documents and fingerprints to preserve all existing retries.
The executor catalogue stays unchanged. This is a compatible run-api version-one extension;
Factory adopts it after updating its pinned contract.

**2026-12-18 — A lost IPv4 address gets a local DHCP repair.** A short internet outage left
Wi-Fi associated but without a DHCP lease for five hours. A minute timer now checks for both
a default IPv4 route and a non-loopback global IPv4 address; five unhealthy checks ask
networkd to reconfigure only its managed carrier links without an address. Before repair,
`networkctl list --json=short` supplies their management state: unmanaged links and links
without `AdministrativeState` are skipped. This leaves Docker veths and bridges alone,
avoiding container network changes and dozens of 30-second calls within a 120-second unit.
The count resets after a repair round and on health, recording repairs and one recovery in
the journal, since a node without an address cannot send a message. The state lives outside
the encrypted data volume.
The unit keeps the health check's hardening, with only AF_UNIX and AF_NETLINK and an empty
capability set: networkd runs as systemd-network and its D-Bus authorization accepts a root
sender, so netwatch needs no CAP_NET_ADMIN. The timer uses one-second accuracy so systemd's
default one-minute coalescing does not stretch five checks beyond the six-minute drill.
