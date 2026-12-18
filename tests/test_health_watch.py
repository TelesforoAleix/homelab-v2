import importlib.machinery
import importlib.util
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "node/usr/local/sbin/homelab-health"
WATCH = ROOT / "node/etc/homelab-health/watch.json"
CHECKS = ROOT / "node/etc/homelab-health/checks.json"
UNITS = ROOT / "node/etc/systemd/system"
NOW = datetime(2026, 12, 3, 10, 15, tzinfo=UTC)
HOUR = 3600
SINCE = "(since 2026-12-03 10:15 UTC)."
FAKE_SYSTEMCTL = """#!{python}
import json, os, sys
units = json.load(open(os.environ["FAKE"] + "/units.json"))
if os.path.exists(os.environ["FAKE"] + "/systemctl-fails"):
    sys.exit(1)
args = sys.argv[1:]
assert args[:3] == ["show", "--timestamp=unix", "-p"], args
wanted = args[3].split(",")
blocks = []
for unit in args[4:]:
    shown = {{"Id": unit, "ActiveState": "inactive", "Result": "success", "OnFailure": ""}}
    shown.update(units.get(unit, {{}}))
    blocks.append("\\n".join(f"{{k}}={{shown.get(k, '')}}" for k in wanted))
print("\\n\\n".join(blocks))
"""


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
        systemctl = tmp_path / "bin/systemctl"
        systemctl.write_text(FAKE_SYSTEMCTL.format(python=sys.executable))
        systemctl.chmod(0o755)
        docker.chmod(0o755)
        notify.chmod(0o755)
        monkeypatch.setenv("FAKE", str(tmp_path))
        monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(self.health, "WATCH", tmp_path / "watch.json")
        monkeypatch.setattr(self.health, "LOCAL_WATCH", tmp_path / "watch.local.json")
        monkeypatch.setattr(self.health, "STATE", tmp_path / "state/state.json")
        monkeypatch.setattr(self.health, "NOTIFY", str(notify))
        monkeypatch.setattr(self.health, "CHECKS", tmp_path / "checks.json")
        monkeypatch.setattr(self.health, "LOCAL_CHECKS", tmp_path / "checks.local.json")
        monkeypatch.setattr(
            self.health,
            "LOGINS",
            {"claude": tmp_path / "claude.json", "codex": tmp_path / "codex.json"},
        )
        # name -> (blocks, free blocks, files, free files); mounted unless listed in unmounted.
        self.disks: dict[str, tuple[int, int, int, int]] = {}
        self.unmounted: set[str] = set()
        self.uptime = 100.0
        monkeypatch.setattr(
            self.health.os.path, "ismount", lambda path: str(path) not in self.unmounted
        )
        monkeypatch.setattr(self.health.os, "statvfs", self.statvfs)
        monkeypatch.setattr(self.health, "uptime_seconds", lambda: self.uptime)
        self.checks({})
        self.units({})
        self.watch({"deployer-factory": ["runner", "ui"], "homelab": ["api"]})
        self.healthy()

    def watch(self, data, local=None):
        (self.tmp / "watch.json").write_text(json.dumps(data))
        if local is not None:
            (self.tmp / "watch.local.json").write_text(
                local if isinstance(local, str) else json.dumps(local)
            )

    def statvfs(self, path):
        blocks, free, files, ffree = self.disks.get(str(path), (100, 90, 100, 90))
        return os.statvfs_result((4096, 4096, blocks, free, free, files, ffree, ffree, 0, 255))

    def checks(self, data, local=None):
        (self.tmp / "checks.json").write_text(json.dumps(data))
        if local is not None:
            (self.tmp / "checks.local.json").write_text(
                local if isinstance(local, str) else json.dumps(local)
            )

    def units(self, data):
        (self.tmp / "units.json").write_text(json.dumps(data))

    def claude(self, end_ms=None, token="rt-secret"):
        oauth = {"accessToken": "at-secret", "scopes": ["x"], "refreshToken": token}
        if end_ms is not None:
            oauth["refreshTokenExpiresAt"] = end_ms
        (self.tmp / "claude.json").write_text(json.dumps({"claudeAiOauth": oauth, "other": "s3"}))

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

    def run(self, now: datetime = NOW) -> int:
        (self.tmp / "ps").write_text(
            "".join(f"id{index}\n" for index in range(len(self.containers)))
        )
        (self.tmp / "inspect").write_text("".join("\t".join(c) + "\n" for c in self.containers))
        failing = self.tmp / "send-fails"
        if self.send_ok:
            failing.unlink(missing_ok=True)
        else:
            failing.touch()
        return self.health.check(now)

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


def twice(node, **kwargs):
    node.run(**kwargs)
    return node.run(**kwargs)


def trigger(seconds_ago: float) -> str:
    return f"@{int(NOW.timestamp() - seconds_ago)}"


def test_disk_space_inodes_and_unmounted_are_sent_and_solved(node):
    node.checks({"disks": {"/": 15, "/boot": 15, "/data": 15}})
    node.disks = {"/": (100, 12, 100, 90), "/boot": (100, 90, 100, 12)}
    node.unmounted = {"/data"}
    assert twice(node) == 0
    assert node.sent() == [
        f"Home Lab: the disk at / is nearly full, 12% free {SINCE}\n"
        f"Home Lab: the disk at /boot is nearly out of inodes, 12% free {SINCE}\n"
        f"Home Lab: the disk at /data is not mounted {SINCE}"
    ]
    node.disks, node.unmounted = {}, set()
    node.run()
    assert node.sent()[1:] == [
        "Home Lab: the disk at / is fine again.\n"
        "Home Lab: the disk at /boot is fine again.\n"
        "Home Lab: the disk at /data is fine again."
    ]


def test_reported_disk_needs_five_points_more_to_be_solved(node):
    node.checks({"disks": {"/": 15}})
    node.disks = {"/": (100, 10, 100, 90)}
    twice(node)
    node.disks = {"/": (100, 18, 100, 90)}
    node.run()
    assert len(node.sent()) == 1
    node.disks = {"/": (100, 20, 100, 90)}
    node.run()
    assert node.sent()[1:] == ["Home Lab: the disk at / is fine again."]
    # An unreported disk just above the limit is no problem.
    node.disks = {"/": (100, 16, 100, 90)}
    twice(node)
    assert len(node.sent()) == 2


def test_file_system_without_inode_counts_is_checked_for_space_only(node):
    node.checks({"disks": {"/": 15}})
    node.disks = {"/": (100, 90, 0, 0)}
    twice(node)
    assert node.sent() == []


def test_timer_problems_boot_case_and_recovery(node):
    node.checks({"timers": {"a.timer": 26, "b.timer": 26, "c.timer": 26, "d.timer": 1}})
    node.units(
        {
            "a.timer": {"ActiveState": "inactive"},
            "b.timer": {"ActiveState": "active", "LastTriggerUSec": trigger(27 * HOUR)},
            "c.timer": {"ActiveState": "active", "LastTriggerUSec": trigger(HOUR)},
            "d.timer": {"ActiveState": "active", "LastTriggerUSec": ""},
        }
    )
    node.uptime = 30 * 60
    twice(node)
    assert node.sent() == [
        f"Home Lab: a.timer is not active {SINCE}\n"
        f"Home Lab: b.timer has not run for over 26 hours {SINCE}"
    ]
    # Without a last start, the time since the boot counts.
    node.uptime = 2 * HOUR
    twice(node)
    assert node.sent()[1] == f"Home Lab: d.timer has not run for over 1 hour {SINCE}"
    node.units(
        {f"{u}.timer": {"ActiveState": "active", "LastTriggerUSec": trigger(60)} for u in "abcd"}
    )
    node.run()
    assert node.sent()[2] == (
        "Home Lab: a.timer runs again.\nHome Lab: b.timer runs again.\n"
        "Home Lab: d.timer runs again."
    )


def test_failed_service_without_on_failure_is_reported(node):
    node.checks({"timers": {"a.timer": 26, "b.timer": 26}})
    active = {"ActiveState": "active", "LastTriggerUSec": trigger(60)}
    node.units(
        {
            "a.timer": active,
            "b.timer": active,
            "a.service": {"Result": "exit-code", "OnFailure": ""},
            "b.service": {"Result": "exit-code", "OnFailure": "homelab-notify@b.service"},
        }
    )
    twice(node)
    assert node.sent() == [f"Home Lab: a.service failed at its last run {SINCE}"]
    node.units({"a.timer": active, "b.timer": active})
    node.run()
    assert node.sent()[1:] == ["Home Lab: a.service works again."]


NOT_YET = (NOW.timestamp() + 40 * 86400) * 1000


def test_login_ending_ended_and_missing_replace_each_other_without_solved(node):
    node.checks({"logins": {"claude": 7}})
    end = (NOW.timestamp() + 3 * 86400) * 1000
    node.claude(end)
    twice(node)
    date = datetime.fromtimestamp(end / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")
    renew = "renew it on the node: sudo homelab-fence login claude"
    assert node.sent() == [f"Home Lab: the claude login ends on {date}; {renew} {SINCE}"]
    node.run()
    assert len(node.sent()) == 1
    node.claude((NOW.timestamp() - 60) * 1000)
    node.run()
    assert node.sent()[1:] == [f"Home Lab: the claude login has ended; {renew} {SINCE}"]
    (node.tmp / "claude.json").unlink()
    node.run()
    assert node.sent()[2:] == [f"Home Lab: the claude login is missing; {renew} {SINCE}"]
    node.claude(NOT_YET)
    node.run()
    assert node.sent()[3:] == ["Home Lab: the claude login is fine again."]


def test_codex_login_needs_only_a_refresh_token(node):
    node.checks({"logins": {"codex": 7}})
    (node.tmp / "codex.json").write_text(json.dumps({"tokens": {"refresh_token": "x"}}))
    twice(node)
    assert node.sent() == []
    (node.tmp / "codex.json").write_text(json.dumps({"tokens": {}}))
    twice(node)
    assert "the codex login is missing" in node.sent()[0]


@pytest.mark.parametrize("content", ["{nope", "[]", '{"claudeAiOauth": {"refreshToken": ""}}'])
def test_login_without_token_or_unreadable_is_missing(node, content):
    node.checks({"logins": {"claude": 7}})
    (node.tmp / "claude.json").write_text(content)
    twice(node)
    assert "the claude login is missing" in node.sent()[0]


def test_login_secrets_never_reach_message_state_or_log(node, capsys):
    node.checks({"logins": {"claude": 7}})
    node.claude((NOW.timestamp() + 86400) * 1000)
    twice(node)
    seen = "".join(node.sent()) + node.health.STATE.read_text() + capsys.readouterr().err
    seen += (node.tmp / "attempts").read_text()
    for secret in ("rt-secret", "at-secret", "s3"):
        assert secret not in seen


def test_failing_part_leaves_its_problems_and_others_still_report(node):
    node.checks({"disks": {"/": 15}, "timers": {"a.timer": 26}})
    node.units({"a.timer": {"ActiveState": "inactive"}})
    node.disks = {"/": (100, 5, 100, 90)}
    twice(node)
    assert len(node.sent()) == 1
    node.disks = {"/": (100, 90, 100, 90)}
    (node.tmp / "systemctl-fails").touch()
    node.set("homelab", "api", "exited")
    assert twice(node) == 1
    sent = node.sent()
    assert "the disk at / is fine again." in sent[1]
    assert "homelab/api is stopped" in sent[2]
    assert "a.timer" not in "".join(sent[1:])
    state = json.loads(node.health.STATE.read_text())["problems"]
    assert state["timer:a.timer"]["sent"] is True
    (node.tmp / "systemctl-fails").unlink()
    assert node.run() == 0


def test_failed_container_part_does_not_stop_the_other_parts(node):
    node.checks({"disks": {"/": 15}})
    node.disks = {"/": (100, 5, 100, 90)}
    (node.tmp / "watch.json").write_text("{bad")
    assert twice(node) == 1
    assert "nearly full" in node.sent()[0]


def test_old_state_file_stays_valid(node):
    node.set("homelab", "api", "exited")
    node.health.STATE.parent.mkdir()
    node.health.STATE.write_text(
        json.dumps({"problems": {"homelab/api": {"kind": "stopped", "since": "x", "sent": True}}})
    )
    node.checks({"disks": {"/": 15}})
    assert node.run() == 0
    assert node.sent() == []


def test_local_checks_replace_or_add_one_key(node):
    node.checks(
        {"disks": {"/": 15, "/boot": 15}}, local={"disks": {"/": 99}, "timers": {"x.timer": 1}}
    )
    node.units({"x.timer": {"ActiveState": "inactive"}})
    twice(node)
    assert node.sent() == [
        f"Home Lab: the disk at / is nearly full, 90% free {SINCE}\n"
        f"Home Lab: x.timer is not active {SINCE}"
    ]


def test_missing_local_checks_file_is_fine(node):
    node.checks({"disks": {"/": 15}})
    assert not node.health.LOCAL_CHECKS.exists()
    assert twice(node) == 0


@pytest.mark.parametrize(
    "local",
    [
        "{nope",
        "[]",
        '{"discs": {}}',
        '{"disks": []}',
        '{"disks": {"/": "15"}}',
        '{"disks": {"/": true}}',
        '{"timers": {"a.service": 1}}',
        '{"logins": {"gemini": 7}}',
    ],
)
def test_malformed_checks_file_fails_the_unit(node, local):
    node.checks({}, local=local)
    node.set("homelab", "api", "exited")
    assert node.run() == 1
    assert node.run() == 1
    assert "homelab/api is stopped" in node.sent()[0]


def test_committed_checks_are_well_formed_and_cover_every_timer():
    checks = json.loads(CHECKS.read_text())
    assert set(checks) == {"disks", "timers", "logins"}
    assert set(checks["logins"]) == {"claude", "codex"}
    unchecked = {
        "homelab-health.timer": "this check itself",
        "homelab-netwatch.timer": "local network repair, independent of the volume and messaging",
        "homelab-watchdog.timer": "runs once per boot",
    }
    timers = {path.name for path in UNITS.glob("*.timer")}
    messages = [
        *(
            f"Add {t} to node/etc/homelab-health/checks.json"
            for t in sorted(timers - set(checks["timers"]) - set(unchecked))
        ),
        *(
            f"Remove {t} from node/etc/homelab-health/checks.json"
            for t in sorted(set(checks["timers"]) - timers)
        ),
    ]
    assert not messages, "\n".join(messages)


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


ADDRESS = "https://heartbeat.invalid/ping/0a1b2c3d-secret"


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Answers each attempt with the next item: a status code or an exception."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, BaseException):
            raise answer
        return FakeResponse(answer)


@pytest.fixture
def beat(node, monkeypatch):
    node.heartbeat = node.tmp / "heartbeat-url"
    node.heartbeat.write_text(ADDRESS + "\n")
    monkeypatch.setattr(node.health, "HEARTBEAT", node.heartbeat)
    node.opener = FakeOpener()
    monkeypatch.setattr(node.health, "OPENER", node.opener)
    return node


def assert_address_nowhere(node, capsys):
    seen = capsys.readouterr()
    assert ADDRESS not in seen.out + seen.err
    assert "0a1b2c3d" not in seen.out + seen.err
    for name in ("sent", "attempts", "state/state.json"):
        path = node.tmp / name
        if path.exists():
            assert "0a1b2c3d" not in path.read_text()


def test_signal_after_a_clean_check(beat, capsys):
    assert beat.run() == 0
    [request] = beat.opener.requests
    assert request.full_url == ADDRESS
    assert request.get_method() == "GET"
    assert request.headers == {"User-agent": "homelab-health"}
    assert beat.opener.timeouts == [10]
    assert_address_nowhere(beat, capsys)


def test_signal_with_a_reported_problem_and_after_recovery(beat, capsys):
    beat.set("homelab", "api", "exited")
    twice(beat)
    assert len(beat.sent()) == 1
    assert len(beat.opener.requests) == 2
    beat.set("homelab", "api", "running", "healthy")
    assert beat.run() == 0
    assert len(beat.opener.requests) == 3
    assert_address_nowhere(beat, capsys)


def test_no_signal_when_a_part_failed(beat, capsys):
    (beat.tmp / "checks.json").write_text("{")
    assert beat.run() == 1
    assert beat.opener.requests == []
    assert_address_nowhere(beat, capsys)


def test_no_signal_when_a_message_could_not_be_sent(beat, capsys):
    beat.set("homelab", "api", "exited")
    beat.send_ok = False
    beat.run()
    beat.opener.requests.clear()
    assert beat.run() == 1
    assert beat.opener.requests == []
    assert_address_nowhere(beat, capsys)


def test_no_signal_when_the_volume_is_locked(beat, monkeypatch, capsys):
    beat.unmounted.add(beat.health.VOLUME)
    assert beat.health.main() == 0
    assert beat.opener.requests == []
    assert_address_nowhere(beat, capsys)


def test_missing_address_file_sends_nothing_and_says_so(beat, capsys):
    beat.heartbeat.unlink()
    assert beat.run() == 0
    assert beat.opener.requests == []
    assert "homelab-health: no heartbeat address" in capsys.readouterr().err


@pytest.mark.parametrize(
    "content",
    [
        "http://heartbeat.invalid/x\n",
        ADDRESS + "\n" + ADDRESS + "\n",
        ADDRESS + " x\n",
        " " + ADDRESS + "\n",
        "",
        "\n",
        "https://heartbeat.invalid/" + "a" * 300 + "\n",
        "https://",
    ],
)
def test_a_malformed_address_file_is_refused(beat, capsys, content):
    beat.heartbeat.write_text(content)
    assert beat.run() == 0
    assert beat.opener.requests == []
    seen = capsys.readouterr().err
    assert "homelab-health: heartbeat address refused" in seen
    assert "heartbeat.invalid" not in seen


def test_an_address_of_300_characters_is_accepted(beat):
    address = "https://heartbeat.invalid/" + "a" * (300 - len("https://heartbeat.invalid/"))
    beat.heartbeat.write_text(address)
    beat.run()
    assert [r.full_url for r in beat.opener.requests] == [address]


def test_an_unreadable_address_file_is_refused(beat, capsys):
    beat.heartbeat.unlink()
    beat.heartbeat.mkdir()
    assert beat.run() == 0
    assert "homelab-health: heartbeat address refused" in capsys.readouterr().err


@pytest.mark.parametrize("answer", [404, 500, 301, TimeoutError(ADDRESS), OSError(ADDRESS)])
def test_a_failed_signal_logs_the_class_and_keeps_the_unit_green(beat, capsys, answer):
    import urllib.error

    if isinstance(answer, int):
        answer = urllib.error.HTTPError(ADDRESS, answer, ADDRESS, {}, None)
    beat.opener.answers = [answer, answer]
    assert beat.run() == 0
    assert len(beat.opener.requests) == 2
    err = capsys.readouterr().err
    assert f"homelab-health: heartbeat failed: {answer.__class__.__name__}" in err
    assert "heartbeat.invalid" not in err


def test_a_failed_first_attempt_is_followed_by_a_second(beat, capsys):
    beat.opener.answers = [TimeoutError(), 204]
    assert beat.run() == 0
    assert len(beat.opener.requests) == 2
    assert "heartbeat failed" not in capsys.readouterr().err


def test_a_status_outside_200_to_299_is_a_failure(beat, capsys):
    beat.opener.answers = [199, 300]
    assert beat.run() == 0
    assert len(beat.opener.requests) == 2
    assert "heartbeat failed" in capsys.readouterr().err


def test_the_real_opener_does_not_follow_a_redirect(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    import http.server
    import threading
    import urllib.error

    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as caught:
            load().OPENER.open(f"http://127.0.0.1:{server.server_port}/ping", timeout=10)
    finally:
        server.shutdown()
        server.server_close()
    assert caught.value.code == 302
    assert hits == ["/ping"]
