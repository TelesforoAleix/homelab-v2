import importlib.machinery
import importlib.util
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "node/usr/local/sbin/homelab-health"
WATCH = ROOT / "node/etc/homelab-health/watch.json"
NOW = datetime(2026, 12, 3, 10, 15, tzinfo=UTC)


def load():
    loader = importlib.machinery.SourceFileLoader("homelab_health", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Node:
    """A fake `docker` and `homelab-notify.sh` on PATH, driven by files in tmp_path."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.tmp = tmp_path
        self.health = load()
        self.containers: list[tuple[str, str, str, str, str]] = []
        self.send_ok = True
        (tmp_path / "bin").mkdir()
        docker = tmp_path / "bin/docker"
        docker.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE/docker-calls"\n'
            'case "$1" in\n ps) cat "$FAKE/ps" ;;\n inspect) cat "$FAKE/inspect" ;;\n'
            " *) exit 9 ;;\nesac\n"
        )
        notify = tmp_path / "bin/notify"
        notify.write_text(
            '#!/bin/sh\nprintf "%s\\n---\\n" "$1" >> "$FAKE/attempts"\n'
            'test -e "$FAKE/send-fails" && exit 1\n'
            'printf "%s\\n---\\n" "$1" >> "$FAKE/sent"\n'
        )
        docker.chmod(0o755)
        notify.chmod(0o755)
        monkeypatch.setenv("FAKE", str(tmp_path))
        monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(self.health, "WATCH", tmp_path / "watch.json")
        monkeypatch.setattr(self.health, "LOCAL_WATCH", tmp_path / "watch.local.json")
        monkeypatch.setattr(self.health, "STATE", tmp_path / "state/state.json")
        monkeypatch.setattr(self.health, "NOTIFY", str(notify))
        self.watch({"deployer-factory": ["runner", "ui"], "homelab": ["api"]})
        self.healthy()

    def watch(self, data, local=None):
        (self.tmp / "watch.json").write_text(json.dumps(data))
        if local is not None:
            (self.tmp / "watch.local.json").write_text(
                local if isinstance(local, str) else json.dumps(local)
            )

    def healthy(self):
        self.containers = [
            ("deployer-factory", "runner", "", "running", "healthy"),
            ("deployer-factory", "ui", "", "running", ""),
            ("homelab", "api", "", "running", "healthy"),
        ]

    def set(self, project, service, status, health=""):
        self.containers = [c for c in self.containers if c[:2] != (project, service)]
        if status is not None:
            self.containers.append((project, service, "", status, health))

    def run(self) -> int:
        (self.tmp / "ps").write_text(
            "".join(f"id{index}\n" for index in range(len(self.containers)))
        )
        (self.tmp / "inspect").write_text("".join("\t".join(c) + "\n" for c in self.containers))
        failing = self.tmp / "send-fails"
        if self.send_ok:
            failing.unlink(missing_ok=True)
        else:
            failing.touch()
        return self.health.check(NOW)

    def sent(self) -> list[str]:
        path = self.tmp / "sent"
        return path.read_text().split("\n---\n")[:-1] if path.exists() else []


@pytest.fixture
def node(tmp_path, monkeypatch):
    return Node(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("status", "health", "kind"),
    [
        ("exited", "", "stopped"),
        ("created", "", "stopped"),
        (None, "", "missing"),
        ("restarting", "", "restarting"),
        ("running", "unhealthy", "unhealthy"),
    ],
)
def test_problem_is_sent_on_second_check_in_a_row_once(node, status, health, kind):
    node.set("deployer-factory", "ui", status, health)
    assert node.run() == 0
    assert node.sent() == []
    assert node.run() == 0
    assert node.sent() == [f"Home Lab: deployer-factory/ui is {kind} (since 2026-12-03 10:15 UTC)."]
    assert node.run() == 0
    assert node.run() == 0
    assert len(node.sent()) == 1


def test_problem_gone_before_second_check_sends_nothing(node):
    node.set("homelab", "api", "exited")
    node.run()
    node.healthy()
    node.run()
    node.set("homelab", "api", "exited")
    node.run()
    assert node.sent() == []


def test_starting_container_is_no_problem(node):
    node.set("homelab", "api", "running", "starting")
    node.run()
    node.run()
    assert node.sent() == []
    assert json.loads(node.health.STATE.read_text()) == {"problems": {}}


def test_unwatched_project_and_run_containers_are_ignored(node):
    node.containers += [
        ("factory", "runner", "", "exited", ""),
        ("deployer-test-app", "app", "", "running", "unhealthy"),
        ("homelab-fence", "run-turn-1a2b", "", "exited", ""),
        ("deployer-factory", "ui", "True", "exited", ""),
    ]
    node.run()
    node.run()
    assert node.sent() == []


def test_a_healthy_container_beside_a_leftover_one_is_fine(node):
    node.containers.append(("deployer-factory", "ui", "", "exited", ""))
    node.run()
    node.run()
    assert node.sent() == []


def test_local_watch_file_is_merged_when_present(node):
    node.watch({"homelab": ["api"]}, local={"private-app": ["web"], "homelab": ["worker"]})
    node.run()
    node.run()
    assert node.sent() == [
        "Home Lab: homelab/worker is missing (since 2026-12-03 10:15 UTC).\n"
        "Home Lab: private-app/web is missing (since 2026-12-03 10:15 UTC)."
    ]


def test_local_watch_file_is_optional(node):
    assert not node.health.LOCAL_WATCH.exists()
    assert node.run() == 0


@pytest.mark.parametrize(
    "local", ["{not json", '["web"]', '{"app": "web"}', '{"app": [1]}', '{"": ["web"]}']
)
def test_malformed_watch_file_fails_the_unit(node, local, monkeypatch):
    node.watch({"homelab": ["api"]}, local=local)
    monkeypatch.setattr(node.health.os.path, "ismount", lambda path: True)
    assert node.health.main() == 1
    assert node.sent() == []


def test_locked_volume_is_skipped_without_reading_docker(node, monkeypatch):
    monkeypatch.setattr(node.health.os.path, "ismount", lambda path: False)
    assert node.health.main() == 0
    assert not (node.tmp / "docker-calls").exists()


def test_recovery_sends_one_message(node):
    node.set("homelab", "api", "exited")
    node.run()
    node.run()
    node.healthy()
    node.run()
    node.run()
    assert node.sent()[1:] == ["Home Lab: homelab/api is running again."]


def test_several_problems_go_in_one_message(node):
    node.set("homelab", "api", "running", "unhealthy")
    node.set("deployer-factory", "runner", "restarting")
    node.run()
    node.run()
    assert node.sent() == [
        "Home Lab: deployer-factory/runner is restarting (since 2026-12-03 10:15 UTC).\n"
        "Home Lab: homelab/api is unhealthy (since 2026-12-03 10:15 UTC)."
    ]


def test_failed_send_keeps_problem_unsent_for_next_check(node):
    node.set("homelab", "api", "exited")
    node.run()
    node.send_ok = False
    assert node.run() == 1
    assert node.sent() == []
    node.send_ok = True
    assert node.run() == 0
    assert node.sent() == ["Home Lab: homelab/api is stopped (since 2026-12-03 10:15 UTC)."]


def test_failed_recovery_send_is_retried(node):
    node.set("homelab", "api", "exited")
    node.run()
    node.run()
    node.healthy()
    node.send_ok = False
    assert node.run() == 1
    node.send_ok = True
    assert node.run() == 0
    node.run()
    assert node.sent()[1:] == ["Home Lab: homelab/api is running again."]


def test_state_is_private_and_docker_is_only_read(node):
    node.set("homelab", "api", "exited")
    node.run()
    assert node.health.STATE.stat().st_mode & 0o777 == 0o600
    calls = (node.tmp / "docker-calls").read_text().splitlines()
    assert {call.split()[0] for call in calls} == {"ps", "inspect"}
    assert all(call.startswith("ps -a ") for call in calls if call.startswith("ps"))


# Map (project, service) to the reason it must not be watched.
UNWATCHED_SERVICES: dict[tuple[str, str], str] = {}


def test_watch_list_names_the_four_projects():
    watch = json.loads(WATCH.read_text())
    assert set(watch) == {"homelab", "deployer-factory", "homelab-fence", "med-ask"}
    assert set(watch["med-ask"]) == {"app", "public", "postgres", "cloudflared"}


@pytest.mark.parametrize(
    ("project", "path", "format"),
    [
        ("homelab", "compose.yaml", "yaml"),
        ("homelab-fence", "node/opt/homelab-fence/compose.yaml", "yaml"),
        ("deployer-factory", "node/etc/homelab-deployer/factory.json", "json"),
    ],
)
def test_watch_list_matches_defined_services(project, path, format):
    watch = json.loads(WATCH.read_text())
    content = (ROOT / path).read_text()
    definition = yaml.safe_load(content) if format == "yaml" else json.loads(content)
    defined = set(definition["services"])
    watched = set(watch[project])
    excluded = {
        service
        for (name, service), reason in UNWATCHED_SERVICES.items()
        if name == project and reason
    }
    missing = defined - watched - excluded
    extra = watched - defined
    messages = [
        *(
            f"Add {project}/{service} to node/etc/homelab-health/watch.json"
            for service in sorted(missing)
        ),
        *(
            f"Remove {project}/{service} from node/etc/homelab-health/watch.json"
            for service in sorted(extra)
        ),
    ]
    assert not messages, "\n".join(messages)
