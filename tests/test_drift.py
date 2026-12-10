import importlib.machinery
import importlib.util
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "node/usr/local/sbin/homelab-drift"
NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


@pytest.fixture
def node(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("homelab_drift", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    drift = importlib.util.module_from_spec(spec)
    loader.exec_module(drift)
    root = tmp_path / "root"
    checkout = tmp_path / "checkout/node"
    root.mkdir()
    checkout.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(checkout.parent)], check=True)
    monkeypatch.setattr(drift, "ROOT", root)
    monkeypatch.setattr(drift, "CHECKOUT", checkout)
    monkeypatch.setattr(drift, "STATE", tmp_path / "state/state.json")
    messages = []
    monkeypatch.setattr(drift, "send", lambda text: messages.append(text) or True)
    return drift, root, checkout, messages


def put(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    if root.name == "node":
        subprocess.run(["git", "-C", str(root.parent), "add", "--", "node"], check=True)


def test_match_and_drift_recovery(node):
    drift, root, checkout, messages = node
    put(checkout, "etc/example", "original\n")
    put(root, "etc/example", "original\n")
    assert drift.check(NOW) == 0
    assert messages == []
    put(root, "etc/example", "changed\n")
    assert drift.check(NOW) == 0
    assert messages == []
    assert drift.check(NOW) == 0
    assert messages == [
        "Home Lab: /etc/example differs from the installed homelab-v2 commit "
        "(since 2026-12-04 10:00 UTC)."
    ]
    assert drift.check(NOW) == 0
    assert len(messages) == 1
    put(root, "etc/example", "original\n")
    assert drift.check(NOW) == 0
    assert messages[1:] == ["Home Lab: /etc/example matches the installed commit again."]
    assert drift.STATE.stat().st_mode & 0o777 == 0o600


def test_missing_file(node):
    drift, _, checkout, messages = node
    put(checkout, "etc/example", "content")
    drift.check(NOW)
    drift.check(NOW)
    assert len(messages) == 1


def test_fragments(node):
    drift, root, checkout, messages = node
    put(checkout, "etc/fstab", "managed\n\n")
    put(root, "etc/fstab", "system\nmanaged\n")
    drift.check(NOW)
    drift.check(NOW)
    assert messages == []
    put(root, "etc/fstab", "system\n")
    drift.check(NOW)
    drift.check(NOW)
    assert len(messages) == 1


def test_unmounted_volume(node, monkeypatch, capsys):
    drift, _, _, messages = node
    monkeypatch.setattr(drift.os.path, "ismount", lambda path: False)
    assert drift.main() == 0
    assert capsys.readouterr().err == ""
    assert messages == []


def test_untracked_file_is_ignored(node):
    drift, _, checkout, messages = node
    (checkout / "untracked").write_text("content")
    assert drift.check(NOW) == 0
    assert drift.check(NOW) == 0
    assert messages == []


@pytest.mark.parametrize("missing", [True, False])
def test_mounted_checkout_unreadable(node, monkeypatch, capsys, missing):
    drift, _, checkout, messages = node
    monkeypatch.setattr(drift.os.path, "ismount", lambda path: True)
    if missing:
        checkout.rmdir()
    else:
        monkeypatch.setattr(drift, "problems", lambda: (_ for _ in ()).throw(PermissionError()))
    assert drift.main() == 1
    assert capsys.readouterr().err == "homelab-drift: checkout unreadable\n"
    assert messages == []


def test_failing_git(node, monkeypatch, capsys):
    drift, _, _, messages = node
    monkeypatch.setattr(drift.os.path, "ismount", lambda path: True)
    monkeypatch.setattr(drift, "GIT", "/bin/false", raising=False)
    assert drift.main() == 1
    assert capsys.readouterr().err == "homelab-drift: checkout unreadable\n"
    assert messages == []


def test_failed_send_is_retried(node, monkeypatch):
    drift, _, checkout, messages = node
    put(checkout, "etc/example", "content")
    drift.check(NOW)
    monkeypatch.setattr(drift, "send", lambda text: False)
    assert drift.check(NOW) == 1
    assert not json.loads(drift.STATE.read_text())["problems"]["/etc/example"]["sent"]
    monkeypatch.setattr(drift, "send", lambda text: messages.append(text) or True)
    assert drift.check(NOW) == 0
    assert len(messages) == 1
