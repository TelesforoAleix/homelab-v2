import importlib.machinery
import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


node = load("node_copy", "node/usr/local/sbin/homelab-copy")
mac = load("mac_copy", "mac/homelab-copy")


def test_stream_takes_only_originals_and_counts_output(tmp_path, monkeypatch):
    for project in ["alpha", "beta"]:
        folder = tmp_path / f"{project}-data/originals"
        folder.mkdir(parents=True)
        (folder / "input").write_bytes(b"original")
    (tmp_path / "alpha-data/sources").mkdir()
    (tmp_path / "alpha-data/sources/book").write_bytes(b"excluded")
    age = tmp_path / "age"
    # Synthetic encryptor tests plumbing without needing age or a private identity.
    age.write_text('#!/bin/sh\nprintf "age-encryption.org/v1\\n"\ncat\n')
    age.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{node.os.environ['PATH']}")
    monkeypatch.setattr(node, "ROOT", tmp_path)
    monkeypatch.setattr(node.os.path, "ismount", lambda path: True)
    monkeypatch.setenv("COPYFILE_DISABLE", "1")
    output, report = io.BytesIO(), io.StringIO()
    node.stream(output, report)
    result = json.loads(report.getvalue())
    assert result["bytes"] == len(output.getvalue())
    assert [item["folder"] for item in result["manifest"]] == [
        "alpha-data/originals",
        "beta-data/originals",
    ]
    archive = output.getvalue().split(b"\n", 1)[1]
    with tarfile.open(fileobj=io.BytesIO(archive)) as handle:
        assert sorted(handle.getnames()) == [
            "alpha-data/originals",
            "alpha-data/originals/input",
            "beta-data/originals",
            "beta-data/originals/input",
        ]


def test_stream_includes_inbox_when_present(tmp_path, monkeypatch):
    originals = tmp_path / "alpha-data/originals"
    originals.mkdir(parents=True)
    (tmp_path / "frontline/inbox/item/file").mkdir(parents=True)
    (tmp_path / "frontline/inbox/item/file/attachment").write_bytes(b"private")
    age = tmp_path / "age"
    age.write_text('#!/bin/sh\nprintf "age-encryption.org/v1\\n"\ncat\n')
    age.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{node.os.environ['PATH']}")
    monkeypatch.setattr(node, "ROOT", tmp_path)
    monkeypatch.setattr(node.os.path, "ismount", lambda path: True)
    output, report = io.BytesIO(), io.StringIO()
    node.stream(output, report)
    result = json.loads(report.getvalue())
    assert [entry["folder"] for entry in result["manifest"]] == [
        "alpha-data/originals",
        "frontline/inbox",
    ]
    archive = output.getvalue().split(b"\n", 1)[1]
    with tarfile.open(fileobj=io.BytesIO(archive)) as handle:
        assert "frontline/inbox/item/file/attachment" in handle.getnames()


def test_stream_refuses_inbox_symlink(tmp_path, monkeypatch):
    (tmp_path / "alpha-data/originals").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (tmp_path / "frontline").mkdir()
    (tmp_path / "frontline/inbox").symlink_to(tmp_path / "outside")
    monkeypatch.setattr(node, "ROOT", tmp_path)
    monkeypatch.setattr(node.os.path, "ismount", lambda path: True)
    with pytest.raises(ValueError, match="real directories"):
        node.stream(io.BytesIO(), io.StringIO())


def test_stream_failure_does_not_report_success(tmp_path, monkeypatch):
    (tmp_path / "alpha-data/originals").mkdir(parents=True)
    age = tmp_path / "age"
    age.write_text("#!/bin/sh\ncat >/dev/null\nexit 1\n")
    age.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{node.os.environ['PATH']}")
    monkeypatch.setattr(node, "ROOT", tmp_path)
    monkeypatch.setattr(node.os.path, "ismount", lambda path: True)
    report = io.StringIO()
    with pytest.raises(ValueError, match="tar or age"):
        node.stream(io.BytesIO(), report)
    assert report.getvalue() == ""


@pytest.mark.parametrize("locked,symlink", [(True, False), (False, True)])
def test_stream_rejects_locked_volume_or_redirected_originals(
    tmp_path, monkeypatch, locked, symlink
):
    monkeypatch.setattr(node, "ROOT", tmp_path)
    monkeypatch.setattr(node.os.path, "ismount", lambda path: not locked)
    if symlink:
        (tmp_path / "alpha-data").mkdir()
        (tmp_path / "outside").mkdir()
        (tmp_path / "alpha-data/originals").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        node.stream(io.BytesIO(), io.StringIO())


def test_confirm_status_and_reminder_boundary(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(node, "STATE", tmp_path / "state/last-good.json")
    monkeypatch.setattr(node.time, "time", lambda: 1_000_000)
    messages = []
    monkeypatch.setattr(node.subprocess, "run", lambda args, **kw: messages.append(args))
    node.status(True)
    assert len(messages) == 1
    assert "no copy yet" in messages[0][1]
    node.confirm(1234)
    assert node.STATE.stat().st_mode & 0o777 == 0o600
    assert node.STATE.parent.stat().st_mode & 0o777 == 0o700
    node.status()
    assert json.loads(capsys.readouterr().out) == {"timestamp": 1_000_000, "bytes": 1234}
    node.status(True)
    assert len(messages) == 1
    monkeypatch.setattr(node.time, "time", lambda: 1_000_000 + 2 * 86400)
    node.status(True)
    assert len(messages) == 1
    monkeypatch.setattr(node.time, "time", lambda: 1_000_000 + 2 * 86400 + 1)
    node.status(True)
    assert messages[-1][1] == "The off-node copy has not succeeded for 2 days."
    monkeypatch.setattr(node.time, "time", lambda: 1_000_000 + 3 * 86400)
    node.status(True)
    assert messages[-1][1] == ("The off-node copy has not succeeded for 3 days.")
    before = node.STATE.read_bytes()
    with pytest.raises(ValueError):
        node.confirm(0)
    assert node.STATE.read_bytes() == before


@pytest.mark.parametrize("path", ["/", "/tmp", "/Volumes/Card/subfolder"])
def test_mac_rejects_non_volume_path(path):
    with pytest.raises(ValueError):
        mac.volume_path(path)


@pytest.mark.parametrize("mounted,internal", [(False, False), (True, True), (True, False)])
def test_mac_checks_mount_and_disk_info(monkeypatch, mounted, internal):
    monkeypatch.setattr(mac.os.path, "ismount", lambda path: mounted)
    monkeypatch.setattr(
        mac.subprocess,
        "check_output",
        lambda args: mac.plistlib.dumps(
            {"DeviceIdentifier": "disk0s1", "APFSContainerReference": "disk0"}
            if args[-1] == "/"
            else {
                "Internal": internal,
                "RemovableMediaOrExternalDevice": not internal,
                "MountPoint": "/Volumes/Card",
            }
        ),
    )
    if mounted and not internal:
        assert mac.volume_path("Card") == Path("/Volumes/Card")
    else:
        with pytest.raises(ValueError):
            mac.volume_path("Card")


@pytest.mark.parametrize(
    "flag", ["Removable", "RemovableMedia", "RemovableMediaOrExternalDevice", "Ejectable"]
)
def test_mac_accepts_builtin_sd_reader(monkeypatch, flag):
    monkeypatch.setattr(mac.os.path, "ismount", lambda path: True)
    monkeypatch.setattr(
        mac.subprocess,
        "check_output",
        lambda args: mac.plistlib.dumps(
            {"DeviceIdentifier": "disk3s1s1", "APFSContainerReference": "disk3"}
            if args[-1] == "/"
            else {
                "Internal": True,
                flag: True,
                "MountPoint": "/Volumes/Card",
                "DeviceIdentifier": "disk7s1",
                "FilesystemType": "exfat",
            }
        ),
    )
    assert mac.volume_path("Card") == Path("/Volumes/Card")


@pytest.mark.parametrize(
    "identity",
    [
        {"DeviceIdentifier": "disk3s1s1"},
        {"VolumeUUID": "startup-uuid"},
        {"APFSContainerReference": "disk3", "FilesystemType": "apfs"},
    ],
)
def test_mac_refuses_startup_volume_and_boot_container(monkeypatch, identity):
    monkeypatch.setattr(mac.os.path, "ismount", lambda path: True)
    monkeypatch.setattr(
        mac.subprocess,
        "check_output",
        lambda args: mac.plistlib.dumps(
            {
                "DeviceIdentifier": "disk3s1s1",
                "VolumeUUID": "startup-uuid",
                "APFSContainerReference": "disk3",
            }
            if args[-1] == "/"
            else {"MountPoint": "/Volumes/Card", "Ejectable": True, **identity}
        ),
    )
    with pytest.raises(ValueError, match="startup volume"):
        mac.volume_path("Card")


def test_mac_refuses_fixed_internal_disk(monkeypatch):
    monkeypatch.setattr(mac.os.path, "ismount", lambda path: True)
    monkeypatch.setattr(
        mac.subprocess,
        "check_output",
        lambda args: mac.plistlib.dumps(
            {"DeviceIdentifier": "disk3s1s1", "APFSContainerReference": "disk3"}
            if args[-1] == "/"
            else {
                "Internal": True,
                "Ejectable": False,
                "RemovableMedia": False,
                "RemovableMediaOrExternalDevice": False,
                "DeviceIdentifier": "disk8s1",
                "MountPoint": "/Volumes/Card",
            }
        ),
    )
    with pytest.raises(ValueError, match="removable or ejectable"):
        mac.volume_path("Card")


@pytest.mark.parametrize(
    "reported,returncode,confirmed", [(4, 0, True), (5, 0, False), (4, 1, False)]
)
def test_mac_confirms_only_complete_matching_copy(
    tmp_path, monkeypatch, reported, returncode, confirmed
):
    calls = []

    class Stream:
        def __init__(self, args, stdout, **kw):
            calls.append(args)
            stdout.write(b"copy")
            self.returncode = returncode

        def communicate(self):
            report = {
                "bytes": reported,
                "manifest": [{"folder": "alpha-data/originals", "bytes": 8}],
            }
            return None, json.dumps(report).encode()

        def poll(self):
            return self.returncode

    monkeypatch.setattr(mac.subprocess, "Popen", Stream)
    monkeypatch.setattr(mac.subprocess, "run", lambda args, **kw: calls.append(args))
    if confirmed:
        destination = mac.copy(tmp_path)
        assert destination.read_bytes() == b"copy"
        assert calls[-1][-2:] == ["confirm", "4"]
        with pytest.raises(FileExistsError):
            mac.copy(tmp_path)
        assert len(calls) == 2
    else:
        with pytest.raises(ValueError):
            mac.copy(tmp_path)
        assert len(calls) == 1


def test_reminder_timer_and_credential_contract():
    service = (ROOT / "node/etc/systemd/system/homelab-copy-reminder.service").read_text()
    timer = (ROOT / "node/etc/systemd/system/homelab-copy-reminder.timer").read_text()
    assert "LoadCredentialEncrypted=bot-token:/etc/homelab-telegram-bot/token.cred" in service
    assert "ExecStart=/usr/local/sbin/homelab-copy status --remind" in service
    assert "OnCalendar=daily" in timer
    assert "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer


@pytest.fixture
def offsite_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(node, "ROOT", tmp_path / "data")
    monkeypatch.setattr(node, "STATE", tmp_path / "state/last-good.json")
    monkeypatch.setattr(node.os.path, "ismount", lambda path: True)
    originals = node.ROOT / "alpha-data/originals"
    originals.mkdir(parents=True)
    (originals / "input").write_bytes(b"originals")
    (tmp_path / "age").write_text('#!/bin/sh\nprintf "age-encryption.org/v1\\n"\ncat\n')
    (tmp_path / "age").chmod(0o755)
    rclone = tmp_path / "rclone"
    rclone.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "root = Path(os.environ['FAKE_RCLONE_ROOT'])\n"
        "with (root / 'calls').open('a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[3] == 'rcat':\n"
        "    if os.environ.get('UPLOAD_EARLY_FAIL'):\n"
        "        sys.exit(1)\n"
        "    content = sys.stdin.buffer.read()\n"
        "    if os.environ.get('UPLOAD_FAIL'):\n"
        "        sys.exit(1)\n"
        "    (root / 'object').write_bytes(content)\n"
        "elif sys.argv[3] == 'lsjson':\n"
        "    if os.environ.get('STAT_FAIL'):\n"
        "        sys.exit(1)\n"
        "    size = len((root / 'object').read_bytes())\n"
        "    print(os.environ.get('STAT_JSON', json.dumps({'Size': size})))\n"
        "else:\n"
        "    sys.exit(2)\n"
    )
    rclone.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{node.os.environ['PATH']}")
    monkeypatch.setenv("FAKE_RCLONE_ROOT", str(tmp_path))
    monkeypatch.setattr(node.sys, "argv", ["homelab-copy", "offsite"])
    return tmp_path


def test_offsite_confirms_matching_count_and_uses_one_utc_timestamp(
    offsite_copy, monkeypatch, capsys
):
    # 2026-12-03 01:02:59 UTC. A second clock read would cross a minute.
    readings = iter([1_796_259_779])
    monkeypatch.setattr(node.time, "time", lambda: next(readings))
    with monkeypatch.context() as timezone:
        timezone.setenv("TZ", "UTC-09")
        node.time.tzset()
        try:
            assert node.main() == 0
        finally:
            timezone.undo()
            node.time.tzset()
    record = json.loads(node.STATE.read_text())
    assert record == {
        "timestamp": 1_796_259_779,
        "bytes": len((offsite_copy / "object").read_bytes()),
    }
    calls = [json.loads(line) for line in (offsite_copy / "calls").read_text().splitlines()]
    target = "offsite:homelab-originals-2026-12-03-0102.tar.age"
    config = ["--config", "/etc/homelab-copy/rclone.conf"]
    assert calls == [config + ["rcat", target], config + ["lsjson", "--stat", target]]
    assert capsys.readouterr() == ("", "")
    # The same reminder state is fresh after the automated path.
    monkeypatch.setattr(node.time, "time", lambda: record["timestamp"] + 2 * 86400)
    monkeypatch.setattr(node.subprocess, "run", lambda *a, **kw: pytest.fail("fresh copy"))
    node.status(True)


@pytest.mark.parametrize(
    "failure,value",
    [
        ("UPLOAD_FAIL", "1"),
        ("UPLOAD_EARLY_FAIL", "1"),
        ("STAT_FAIL", "1"),
        ("STAT_JSON", '{"Size": 1}'),
        ("STAT_JSON", '{"Size": "10240"}'),
        ("STAT_JSON", "{}"),
        ("STAT_JSON", "[]"),
        ("STAT_JSON", "invalid"),
    ],
)
@pytest.mark.parametrize("previous", [False, True])
def test_offsite_failure_records_nothing(offsite_copy, monkeypatch, failure, value, previous):
    if previous:
        node.confirm(123)
    before = node.STATE.read_bytes() if previous else None
    monkeypatch.setenv(failure, value)
    assert node.main() == 1
    assert (node.STATE.read_bytes() if node.STATE.exists() else None) == before
    calls = (offsite_copy / "calls").read_text()
    assert ('"lsjson"' in calls) is (not failure.startswith("UPLOAD_"))


@pytest.mark.parametrize("failure", ["locked", "age", "tar"])
def test_failed_stream_kills_upload_before_eof(offsite_copy, monkeypatch, failure):
    if failure == "locked":
        monkeypatch.setattr(node.os.path, "ismount", lambda path: False)
    else:
        # Emit bytes first: an EOF on failure would publish a partial object.
        executable = offsite_copy / failure
        executable.write_text('#!/bin/sh\nprintf "partial"\ncat >/dev/null\nexit 1\n')
        executable.chmod(0o755)
    assert node.main() == 1
    assert not node.STATE.exists()
    assert not (offsite_copy / "object").exists()


def test_configure_offsite_private_atomic_configuration(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config/rclone.conf"
    config.parent.mkdir(mode=0o755)
    config.write_text("old configuration")
    config.chmod(0o644)
    monkeypatch.setattr(node, "OFFSITE_CONFIG", config)
    monkeypatch.setattr(node.os, "geteuid", lambda: 0)
    ownership = []
    monkeypatch.setattr(node.os, "chown", lambda p, u, g: ownership.append((u, g)))
    monkeypatch.setattr(node.os, "fchown", lambda fd, u, g: ownership.append((u, g)))
    answers = iter(["a" * 32, "testaccess", "test-bucket"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    secret = "test-secret-never-print"
    prompts = []
    monkeypatch.setattr(node.getpass, "getpass", lambda prompt: prompts.append(prompt) or secret)
    monkeypatch.setattr(node.sys, "argv", ["homelab-copy", "configure-offsite"])
    assert node.main() == 0
    assert prompts == ["Secret access key: "]
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.parent.stat().st_mode & 0o777 == 0o700
    assert ownership == [(0, 0), (0, 0)]
    assert list(config.parent.iterdir()) == [config]
    content = config.read_text()
    assert "provider = Cloudflare" in content
    assert f"secret_access_key = {secret}" in content
    assert f"endpoint = https://{'a' * 32}.r2.cloudflarestorage.com" in content
    assert "no_check_bucket = true\nno_head = true" in content
    assert "[offsite]\ntype = alias\nremote = r2:test-bucket" in content
    output = capsys.readouterr()
    assert secret not in output.out + output.err


def test_configure_offsite_refuses_echoing_secret(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config/rclone.conf"
    monkeypatch.setattr(node, "OFFSITE_CONFIG", config)
    monkeypatch.setattr(node.os, "geteuid", lambda: 0)
    monkeypatch.setattr("builtins.input", lambda prompt: "a" * 32)

    def no_hidden_input(prompt):
        node.warnings.warn("Cannot control echo on the terminal.", node.getpass.GetPassWarning)
        pytest.fail("secret must not be read with echo enabled")

    monkeypatch.setattr(node.getpass, "getpass", no_hidden_input)
    monkeypatch.setattr(node.sys, "argv", ["homelab-copy", "configure-offsite"])
    assert node.main() == 1
    assert not config.exists()
    assert "Traceback" not in capsys.readouterr().err
