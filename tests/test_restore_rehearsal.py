import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "node/usr/local/sbin/homelab-restore-rehearsal"
STAMP = "20261204T010000Z-" + "a" * 16
OBJECT = "homelab-originals-2026-12-04-0100.tar.age"


@pytest.fixture
def tool(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("rehearsal", str(SCRIPT))
    spec = importlib.util.spec_from_loader("rehearsal", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    root = tmp_path / "volume"
    root.mkdir()
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(module.os.path, "ismount", lambda p: True)
    monkeypatch.setattr(
        module.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 20 * 1024**3})
    )
    monkeypatch.setenv("STATE", str(tmp_path / "docker-state"))
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    docker = tmp_path / "docker"
    docker.write_text("""#!/usr/bin/env python3
import json, os, re, sys
from pathlib import Path
args = sys.argv[1:]
p = Path(os.environ['STATE'])
state = json.loads(p.read_text()) if p.exists() else {}
with open(os.environ['CALLS'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
def value(flag):
    return args[args.index(flag) + 1]
def save():
    p.write_text(json.dumps(state))
if args[0] == 'run':
    name = value('--name')
    state[name] = {'kind': 'container', 'label': value('--label')}
    save()
    if name.endswith('-factory'):
        print('private open slice')
        print('another private slice')
elif args[:2] == ['network', 'create']:
    state[args[-1]] = {'kind': 'network', 'label': value('--label')}
    save()
elif args[0] == 'rm' or args[:2] == ['network', 'rm']:
    state.pop(args[-1], None)
    save()
elif len(args) > 1 and args[1] == 'ls':
    filters = [args[i+1] for i, a in enumerate(args) if a == '--filter']
    for name, info in state.items():
        if info['kind'] != args[0]:
            continue
        matches = True
        for f in filters:
            if f.startswith('label='):
                label = f[6:]
                matches &= (info['label'] == label or
                            ('=' not in label and info['label'].startswith(label + '=')))
            elif f.startswith('name='):
                matches &= bool(re.search(f[5:], ('/' if args[0] == 'container' else '') + name))
        if matches:
            print(name)
elif args[0] == 'inspect':
    print('sha256:' + 'b' * 64)
elif 'python' in args:
    import io, urllib.error, urllib.request
    status = int(os.environ.get('API_STATUS', '200'))
    def urlopen(request, timeout):
        assert request.full_url == 'http://127.0.0.1:8000/v1/contracts/usage'
        assert timeout == 3
        assert request.get_header('Authorization') == 'Bearer ' + args[-1]
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, 'private', {}, None)
        response = io.BytesIO(os.environ.get('API_BODY', '{}').encode())
        response.status = status
        return response
    urllib.request.urlopen = urlopen
    sys.argv = ['-c', args[-1]]
    exec(args[args.index('-c') + 1])
elif 'pg_restore' in args:
    if len(sys.stdin.buffer.read()) != 4:
        sys.exit(1)
elif any('pg_tables' in a for a in args):
    bad = os.environ.get('BAD_TABLES') and args[1] != 'homelab-postgres-1'
    print('[]' if bad else '[ ["public", "items"] ]')
elif any('count(*)' in a for a in args):
    print(5 if args[1] == 'homelab-postgres-1' else 3)
if os.environ.get('SIGNAL_DOCKER') and args[0] == 'run':
    import signal
    os.kill(os.getppid(), signal.SIGTERM)
if os.environ.get('FAIL_DOCKER') and os.environ['FAIL_DOCKER'] in ' '.join(args):
    print('private failure details', file=sys.stderr)
    sys.exit(1)
""")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    return module


def originals(root):
    folder = root / "sample-data/originals"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def archive(root):
    folder = originals(root)
    (folder / "private-input").write_bytes(b"private contents")
    postgres = folder / "postgres"
    postgres.mkdir(exist_ok=True)
    for database in ("homelab", "factory"):
        for date in ("2026-12-03", "2026-12-04"):
            (postgres / f"{database}-{date}.dump").write_bytes(
                b"old" if date.endswith("03") else b"dump"
            )
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as handle:
        handle.add(folder, arcname=str(folder.relative_to(root)))
    output.seek(0)
    return output


def calls(tmp_path):
    path = tmp_path / "calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def state(tmp_path):
    path = tmp_path / "docker-state"
    return json.loads(path.read_text()) if path.exists() else {}


def test_fetch_newest_ignores_probes(tool, tmp_path, monkeypatch, capfd):
    rclone = tmp_path / "rclone"
    rclone.write_text("""#!/usr/bin/env python3
import json, sys
from pathlib import Path
with open(Path(__file__).with_name('rclone-calls'), 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
if 'lsjson' in sys.argv:
    print(json.dumps([
        {'Path': 'homelab-originals-2026-12-03-0100.tar.age', 'Size': 100},
        {'Path': 'homelab-originals-2026-12-04-0100.tar.age', 'Size': 200},
        {'Path': 'z-probe', 'Size': 4},
        {'Path': 'homelab-originals-probe.tar.age', 'Size': 3}]))
else:
    sys.stdout.buffer.write(b'encrypted archive')
""")
    rclone.chmod(0o755)
    tool.fetch()
    result = capfd.readouterr()
    assert result.out == "encrypted archive"
    assert json.loads(result.err) == {"object": OBJECT, "bytes": 200}
    log = (tmp_path / "rclone-calls").read_text()
    assert tool.CONFIG in log
    assert "offsite:" + OBJECT in log
    tool.fetch("homelab-originals-2026-12-03-0100.tar.age")
    assert json.loads(capfd.readouterr().err)["bytes"] == 100
    with pytest.raises(ValueError):
        tool.fetch("../private")


def test_extract_refuses_low_space(tool, monkeypatch):
    monkeypatch.setattr(
        tool.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 10 * 1024**3 - 1})
    )
    with pytest.raises(ValueError):
        tool.extract(tool.ROOT / "rehearsal" / STAMP, io.BytesIO())
    assert not (tool.ROOT / "rehearsal").exists()


def test_extract_permissions_and_traversal(tool):
    scratch = tool.ROOT / "rehearsal" / STAMP
    tool.extract(scratch, archive(tool.ROOT))
    assert scratch.stat().st_mode & 0o777 == 0o700
    assert scratch.parent.stat().st_mode & 0o777 == 0o700
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as handle:
        item = tarfile.TarInfo("../../escape")
        handle.addfile(item)
    output.seek(0)
    with pytest.raises(tarfile.FilterError):
        tool.extract(tool.ROOT / "rehearsal" / (STAMP[:-1] + "b"), output)
    assert not (tool.ROOT / "escape").exists()


def test_compare_equal_changed_only_copy_and_only_live(tool):
    scratch = tool.ROOT / "rehearsal" / STAMP
    tool.extract(scratch, archive(tool.ROOT))
    restored = originals(scratch)
    live = originals(tool.ROOT)
    for folder in (restored, live):
        (folder / "changed").write_bytes(b"old")
    (live / "changed").write_bytes(b"longer")
    (restored / "copy-only").write_bytes(b"private")
    (live / "live-only").write_bytes(b"private")
    result = tool.compare(scratch)
    assert result == {"equal": 5, "changed_since_copy": 1, "only_copy": 1, "only_live": 1}


def test_compare_same_size_time_corruption_fails(tool):
    scratch = tool.ROOT / "rehearsal" / STAMP
    tool.extract(scratch, archive(tool.ROOT))
    twin = originals(tool.ROOT) / "private-input"
    info = twin.stat()
    twin.write_bytes(b"x" * info.st_size)
    os.utime(twin, ns=(info.st_atime_ns, info.st_mtime_ns))
    with pytest.raises(ValueError):
        tool.compare(scratch)


def test_success_report_is_private_and_contains_only_counts(tool, tmp_path, capsys):
    assert tool.restore(archive(tool.ROOT), object_name=OBJECT) == 0
    result = json.loads(capsys.readouterr().out)
    report = tool.REPORTS / (result["stamp"] + ".json")
    assert result == json.loads(report.read_text())
    assert report.stat().st_mode & 0o777 == 0o600
    assert tool.REPORTS.stat().st_mode & 0o777 == 0o700
    assert result["object"] == OBJECT
    assert result["result"] == "passed"
    assert all(
        step["result"] == "passed" and step["seconds"] >= 0 for step in result["steps"].values()
    )
    assert result["steps"]["platform"]["counts"] == {"http_status": 200}
    probe = next(c for c in calls(tmp_path) if "python" in c)
    assert probe[-1] not in report.read_text()
    assert "/health" not in " ".join(probe)
    assert result["steps"]["factory"]["counts"] == {"lines": 2}
    assert result["steps"]["databases"]["counts"]["homelab"] == [
        {"schema": "public", "table": "items", "restored": 3, "live": 5}
    ]
    assert "originals/" not in report.read_text()
    assert "private" not in report.read_text()
    assert not list((tool.ROOT / "rehearsal").iterdir())
    assert state(tmp_path) == {}
    log = calls(tmp_path)
    network = next(c for c in log if c[:2] == ["network", "create"])
    assert "--internal" in network
    containers = [c for c in log if c[0] == "run"]
    assert len(containers) == 3
    assert all("--publish" not in c and "-p" not in c and "--log-driver" in c for c in containers)
    assert all("--network" in c and "--pull" in c for c in containers)
    restores = [c for c in log if "pg_restore" in c]
    assert len(restores) == 2
    assert all("--exit-on-error" in c and "--no-owner" in c for c in restores)
    live = [c for c in log if tool.LIVE in c]
    assert all("psql" in c and c[-1].startswith("SELECT ") for c in live)
    api = next(c for c in containers if "homelab-api" in c)
    assert len([a for a in api if a.startswith("HOMELAB_")]) == 1
    key_mounts = [
        (command, argument)
        for command in containers
        for argument in command
        if "dst=/etc/homelab/" in argument
    ]
    assert len(key_mounts) == 1
    command, mount = key_mounts[0]
    assert command == api
    assert mount.endswith(",dst=/etc/homelab/run-keys.json,readonly")
    source = Path(mount.split("src=", 1)[1].split(",", 1)[0])
    assert source == tool.ROOT / "rehearsal" / result["stamp"] / "run-keys.json"
    assert any("CPLANE_DATABASE_URL_FILE=" in a for c in containers for a in c)


@pytest.mark.parametrize(
    "step", ["extract", "compare", "databases", "platform", "factory", "report"]
)
def test_each_step_failure_stops_and_cleans(tool, tmp_path, monkeypatch, capsys, step):
    source = archive(tool.ROOT)
    if step == "extract":
        source = io.BytesIO(b"invalid tar private")
    elif step == "compare":
        twin = originals(tool.ROOT) / "private-input"
        info = twin.stat()
        twin.write_bytes(b"x" * info.st_size)
        os.utime(twin, ns=(info.st_atime_ns, info.st_mtime_ns))
    elif step in ("databases", "factory"):
        monkeypatch.setenv("FAIL_DOCKER", "pg_restore" if step == "databases" else " pending")
    elif step == "platform":
        monkeypatch.setenv("FAIL_DOCKER", "homelab-api")
    else:
        monkeypatch.setattr(tool, "REPORTS", tmp_path / "not-a-directory")
        tool.REPORTS.write_text("occupied")
    if step == "report":
        with pytest.raises(OSError):
            tool.restore(source)
    else:
        assert tool.restore(source) == 1
        report = json.loads(capsys.readouterr().out)
        assert report["steps"][step]["result"] == "failed"
        expected = {
            "extract": "input is empty or not a tar",
            "compare": "file hashes differ",
            "databases": "restore failed",
            "platform": "CalledProcessError",
            "factory": "cplane pending failed",
        }
        assert report["steps"][step]["reason"] == expected[step]
        assert "/" not in report["steps"][step]["reason"]
        for later in tool.STEPS[tool.STEPS.index(step) + 1 : -1]:
            assert report["steps"][later]["result"] == "skipped"
        assert "private" not in json.dumps(report)
    assert not list((tool.ROOT / "rehearsal").iterdir())
    assert state(tmp_path) == {}


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_interruption_cleans(tool, tmp_path, monkeypatch, sig):
    def interrupt(self):
        os.kill(os.getpid(), sig)

    monkeypatch.setattr(tool.Rehearsal, "platform", interrupt)
    assert tool.restore(archive(tool.ROOT)) == 1
    assert state(tmp_path) == {}
    assert not list((tool.ROOT / "rehearsal").iterdir())


@pytest.mark.parametrize("keep", [True, False])
def test_keep_and_cleanup_only_rehearsal(tool, tmp_path, monkeypatch, capsys, keep):
    resources = {
        "live-container": {"kind": "container", "label": "other=value"},
        "live-network": {"kind": "network", "label": "other=value"},
        tool.PREFIX + STAMP + "-postgres": {"kind": "container", "label": "other=value"},
    }
    (tmp_path / "docker-state").write_text(json.dumps(resources))
    monkeypatch.setenv("FAIL_DOCKER", " pending")
    assert tool.restore(archive(tool.ROOT), keep=keep) == 1
    stamp = json.loads(capsys.readouterr().out)["stamp"]
    scratch = tool.ROOT / "rehearsal" / stamp
    assert scratch.exists() == keep
    if keep:
        assert len(state(tmp_path)) > len(resources)
    monkeypatch.delenv("FAIL_DOCKER")
    (tool.ROOT / "rehearsal" / "unrelated").mkdir()
    originals(tool.ROOT).joinpath("untouched").write_text("input")
    tool.cleanup()
    assert state(tmp_path) == resources
    assert (tool.ROOT / "rehearsal" / "unrelated").exists()
    assert (originals(tool.ROOT) / "untouched").read_text() == "input"
    with pytest.raises(ValueError):
        tool.cleanup("../other")


def test_table_mismatch_fails_before_platform(tool, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BAD_TABLES", "1")
    assert tool.restore(archive(tool.ROOT)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["steps"]["databases"]["result"] == "failed"
    assert report["steps"]["databases"]["reason"] == "table lists differ"
    assert report["steps"]["platform"]["result"] == "skipped"
    assert state(tmp_path) == {}


def test_signal_while_docker_starting_cleans_created_resource(tool, tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNAL_DOCKER", "1")
    assert tool.restore(archive(tool.ROOT)) == 1
    assert state(tmp_path) == {}
    assert not list((tool.ROOT / "rehearsal").iterdir())


def test_full_disk_during_extract_cleans_partial_tree(tool, tmp_path, monkeypatch, capsys):
    def full(self, path, **kwargs):
        (path / "partial").write_bytes(b"private")
        raise OSError(28, "disk full private")

    monkeypatch.setattr(tool.tarfile.TarFile, "extractall", full)
    assert tool.restore(archive(tool.ROOT)) == 1
    assert not list((tool.ROOT / "rehearsal").iterdir())
    assert state(tmp_path) == {}
    report = json.loads(capsys.readouterr().out)
    assert report["steps"]["extract"]["result"] == "failed"
    assert report["steps"]["extract"]["reason"] == "OSError"
    assert "private" not in json.dumps(report)


def test_full_report_disk_removes_temporary_and_rehearsal(tool, tmp_path, monkeypatch):
    def full(fd):
        raise OSError(28, "disk full")

    monkeypatch.setattr(tool.os, "fsync", full)
    with pytest.raises(OSError):
        tool.restore(archive(tool.ROOT))
    assert not list(tool.REPORTS.iterdir())
    assert not list((tool.ROOT / "rehearsal").iterdir())
    assert state(tmp_path) == {}


def test_cleanup_one_stamp_preserves_another(tool, tmp_path):
    one, two = tool.Rehearsal(STAMP), tool.Rehearsal(STAMP[:-1] + "b")
    resources = {}
    for rehearsal in (one, two):
        rehearsal.scratch.mkdir(parents=True)
        resources[rehearsal.postgres] = {
            "kind": "container",
            "label": tool.LABEL + "=" + rehearsal.stamp,
        }
        resources[rehearsal.network] = {
            "kind": "network",
            "label": tool.LABEL + "=" + rehearsal.stamp,
        }
    (tmp_path / "docker-state").write_text(json.dumps(resources))
    tool.cleanup(STAMP)
    assert not one.scratch.exists()
    assert two.scratch.exists()
    assert set(state(tmp_path)) == {two.postgres, two.network}
    tool.cleanup()
    assert state(tmp_path) == {}


def test_cleanup_discovers_labels_without_scratch(tool, tmp_path):
    rehearsal = tool.Rehearsal(STAMP)
    resources = {rehearsal.network: {"kind": "network", "label": tool.LABEL + "=" + STAMP}}
    (tmp_path / "docker-state").write_text(json.dumps(resources))
    tool.cleanup()
    assert state(tmp_path) == {}


def test_gnu_tar_timestamp_precision_is_compared(tool):
    source = archive(tool.ROOT)
    scratch = tool.ROOT / "rehearsal" / STAMP
    tool.extract(scratch, source)
    for path, info in tool.inventory(scratch).values():
        os.utime(path, (int(info.st_atime), int(info.st_mtime)))
    assert tool.compare(scratch)["equal"] == 5


@pytest.mark.parametrize("times_out", [False, True])
def test_wait_timeout_is_bounded(tool, monkeypatch, times_out):
    clock = iter([0, 0, 120] if times_out else [0, 0, 119, 120])
    monkeypatch.setattr(tool.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(tool.time, "sleep", lambda seconds: None)
    attempts = []

    def unavailable(args, **kwargs):
        attempts.append(kwargs["timeout"])
        if times_out:
            raise tool.subprocess.TimeoutExpired(args, kwargs["timeout"])
        return tool.subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(tool, "run", unavailable)
    with pytest.raises(TimeoutError):
        tool.wait_for(["docker", "exec", "synthetic", "probe"], 120)
    assert attempts == [5]


def test_cli_refuses_nonroot_without_leaking_error(tool, monkeypatch, capsys):
    monkeypatch.setattr(tool.os, "geteuid", lambda: 1000)
    monkeypatch.setattr("sys.argv", ["homelab-restore-rehearsal", "fetch"])
    assert tool.main() == 1
    assert capsys.readouterr().err == "homelab-restore-rehearsal: failed; cleanup may be retried\n"


def test_platform_generates_own_readonly_key_file(tool, tmp_path, monkeypatch, capfd):
    rehearsal = tool.Rehearsal(STAMP)
    rehearsal.scratch.mkdir(mode=0o700, parents=True)
    opening = Path.open

    def forbid_live_configuration(path, *args, **kwargs):
        assert not path.is_relative_to("/etc/homelab")
        return opening(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", forbid_live_configuration)
    assert rehearsal.platform() == {"http_status": 200}
    keys = rehearsal.scratch / "run-keys.json"
    probe = next(c for c in calls(tmp_path) if "python" in c)
    bearer = probe[-1]
    assert len(bearer) >= 32
    assert json.loads(keys.read_text()) == [
        {
            "application": "rehearsal",
            "sha256": hashlib.sha256(bearer.encode()).hexdigest(),
            "scopes": ["runs:read"],
            "repositories": {},
        }
    ]
    assert bearer not in keys.read_text()
    output = capfd.readouterr()
    assert bearer not in output.out + output.err
    assert keys.stat().st_mode & 0o777 == 0o444
    # Production enforces euid 0 at the CLI; direct unit calls use the test runner's uid.
    assert keys.stat().st_uid == os.geteuid()
    containers = [c for c in calls(tmp_path) if c[0] == "run"]
    assert len(containers) == 1
    assert f"type=bind,src={keys},dst=/etc/homelab/run-keys.json,readonly" in containers[0]
    assert containers[0][containers[0].index("--network") + 1] == rehearsal.network
    assert not any("src=/etc/" in argument for argument in containers[0])


@pytest.mark.parametrize("failure", ["non-200", "timeout", "invalid-json"])
def test_platform_failure_stops_and_cleans(tool, tmp_path, monkeypatch, capfd, failure):
    waiting = tool.wait_for
    observed = []

    def api_wait(args, seconds):
        if args[2].endswith("-api"):
            assert seconds == 120
            observed.append(args[-1])
            if failure == "timeout":
                raise TimeoutError("private startup details /private/path")
            # Bound the real retry loop to one probe attempt without waiting two minutes.
            began = tool.time.monotonic()
            clock = iter([began, began, began + 120, began + 120])
            monkeypatch.setattr(tool.time, "monotonic", lambda: next(clock, began + 120))
            monkeypatch.setattr(tool.time, "sleep", lambda seconds: None)
        return waiting(args, seconds)

    monkeypatch.setattr(tool, "wait_for", api_wait)
    if failure == "non-200":
        monkeypatch.setenv("API_STATUS", "503")
    elif failure == "invalid-json":
        monkeypatch.setenv("API_BODY", "private invalid body")
    assert tool.restore(archive(tool.ROOT)) == 1
    output = capfd.readouterr()
    report = json.loads(output.out)
    assert report["result"] == "failed"
    assert report["steps"]["platform"]["result"] == "failed"
    assert report["steps"]["platform"]["reason"] == "API did not answer 200 within 120 seconds"
    assert report["steps"]["factory"]["result"] == "skipped"
    assert observed and observed[0] not in output.out + output.err
    assert observed[0] not in (tool.REPORTS / (report["stamp"] + ".json")).read_text()
    assert "private" not in output.out + output.err
    assert state(tmp_path) == {}
    assert not list((tool.ROOT / "rehearsal").iterdir())


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        ("empty", "input is empty or not a tar"),
        ("invalid", "input is empty or not a tar"),
        ("low-disk", "less than 10 GiB free"),
        ("unmounted", "data volume not mounted"),
    ],
)
def test_extract_failure_reason(tool, tmp_path, monkeypatch, capfd, cause, reason):
    if cause == "low-disk":
        monkeypatch.setattr(tool.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 1}))
    elif cause == "unmounted":
        monkeypatch.setattr(tool.os.path, "ismount", lambda p: False)
    source = io.BytesIO(b"invalid /private/path" if cause == "invalid" else b"")
    assert tool.restore(source) == 1
    report = json.loads(capfd.readouterr().out)
    assert report["steps"]["extract"]["reason"] == reason
    assert "/" not in reason
    assert state(tmp_path) == {}
