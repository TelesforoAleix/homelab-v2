"""Whole-run execution with fake launcher, GitHub and harness output."""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.runs import slices, usage
from homelab.tasks.executors import Executor


def executor(harness="codex"):
    return Executor(harness=harness, model="fixture", effort="high")


def test_usage_selects_in_order_and_waits_for_earliest_reset():
    now = 10_000
    readings = {
        "codex": usage.Reading(99, now + 500, now, 5, now + 1000),
        "claude": usage.Reading(89, now + 300, now, 10, now + 2000),
    }
    choices = [executor(), executor("claude")]
    assert usage.choose(choices, readings.get, now) == (choices[1], None)
    readings["claude"] = usage.Reading(90, now + 300, now, 10, now + 2000)
    assert usage.choose(choices, readings.get, now) == (None, now + 300)
    readings["claude"] = usage.Reading(100, now - 1, now - 4000, 89, now + 2000)
    assert usage.choose(choices, readings.get, now) == (choices[1], None)


def test_reached_week_moves_the_choice_to_the_next_executor():
    now, hour = 1_800_000_000, 3600
    readings = {
        "codex": usage.Reading(14, now - 60, now, 100, now + 15 * hour),
        "claude": usage.Reading(20, now + 300, now, 30, now + 48 * hour),
    }
    choices = [executor(), executor("claude")]
    assert usage.choose(choices, readings.get, now) == (choices[1], None)
    readings["claude"] = usage.Reading(20, now + 300, now, 90, now + 9 * hour)
    assert usage.choose(choices, readings.get, now) == (None, now + 9 * hour)
    readings["claude"] = usage.Reading(20, now + 300, now, 90, now + 48 * hour)
    assert usage.choose(choices, readings.get, now) == (None, now + 15 * hour)


@pytest.mark.parametrize("harness,free", [("codex", 98.9), ("claude", 89.9)])
def test_latest_reset_of_the_reached_windows_blocks_an_executor(harness, free):
    now = 10_000
    reached = 99 if harness == "codex" else 90

    def until(five, reset, weekly=None, weekly_reset=None):
        return usage.blocked_until(
            harness, usage.Reading(five, reset, now, weekly, weekly_reset), now
        )

    assert until(free, now + 300) is None
    assert until(free, now + 300, free, now + 9000) is None
    assert until(reached, now + 300) == now + 300
    assert until(reached, now + 300, free, now + 9000) == now + 300
    assert until(free, now + 300, reached, now + 9000) == now + 9000
    assert until(reached, now + 300, reached, now + 9000) == now + 9000
    assert until(reached, now + 300, reached, now + 200) == now + 300
    # A window whose reset has passed does not block, whichever it is.
    assert until(reached, now, reached, now) is None
    assert until(reached, now - 1, reached, now + 9000) == now + 9000


def test_wait_without_a_reached_window_is_unchanged():
    now = 10_000
    assert usage.wait_until("codex", None, now) == now + 3600
    assert usage.wait_until("codex", usage.Reading(0, now + 500, now), now) == now + 500
    assert usage.wait_until("codex", usage.Reading(0, now - 1, now), now) == now + 3600
    # A stale Claude reading permits nothing, even with room in both windows.
    stale = usage.Reading(0, now + 500, now - 3600, 0, now + 9000)
    assert usage.choose([executor("claude")], lambda _: stale, now) == (None, now + 500)


def test_claude_requires_recent_reading_and_probe_is_lazy_hourly(tmp_path):
    now = [10_000]
    calls = []

    def probe():
        calls.append(now[0])
        return usage.Reading(20, now[0] + 10_000, now[0], 30, now[0] + 20_000)

    cache = usage.ClaudeCache(tmp_path / "usage.json", probe, clock=lambda: now[0])
    choices = [executor(), executor("claude")]
    assert (
        usage.choose(
            choices, lambda h: usage.Reading(1, 20_000, 0) if h == "codex" else cache.read(), now[0]
        )[0]
        == choices[0]
    )
    assert calls == []
    assert cache.read().five == 20
    now[0] += 1801
    assert cache.read().five == 20 and len(calls) == 1
    now[0] += 1800
    cache.read()
    assert len(calls) == 2
    restarted = usage.ClaudeCache(tmp_path / "usage.json", probe, clock=lambda: now[0])
    restarted.read()
    assert len(calls) == 2


def test_usage_parsers_take_last_claude_event_and_codex_windows():
    codex = {
        "primary": {"used_percent": 99, "window_minutes": 300, "resets_at": 1500},
        "secondary": {"used_percent": 10, "window_minutes": 10080, "resets_at": 2000},
    }
    assert usage.codex_reading(json.dumps(codex), 1000).five == 99

    def event(value):
        return json.dumps(
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "unifiedWindows": {
                        "five_hour": {"utilization": value, "resetsAt": 1500},
                        "seven_day": {"utilization": 0.4, "resetsAt": 2000},
                    }
                },
            }
        )

    reading = usage.claude_reading(event(0.8) + "\n{}\n" + event(0.9), 1000)
    assert (reading.five, reading.weekly, reading.reset) == (90, 40, 1500)


@pytest.mark.parametrize(
    "kind,status,resumable,reason",
    [
        ("handover", "done", True, None),
        ("question", "question", True, None),
        ("escalation", "escalated", True, "executor_gave_up"),
        ("waiting", "waiting", True, "client_step"),
    ],
)
def test_final_messages(kind, status, resumable, reason):
    result = slices.final_state({"kind": kind, "body": "Private final"})
    assert result == {
        "status": status,
        "resumable": resumable,
        "status_reason": reason,
        "final_message": "Private final",
        "resume_at": None,
    }


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_harness_outputs_and_resume_commands(harness):
    selected = executor(harness)
    final = {"kind": "question", "body": "Private question"}
    events = (
        [
            {"type": "thread.started", "thread_id": "session-fixture"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(final)},
            },
        ]
        if harness == "codex"
        else [{"type": "result", "session_id": "session-fixture", "structured_output": final}]
    )
    answer = slices.parse_output(harness, "\n".join(json.dumps(e) for e in events))
    assert answer.session == "session-fixture" and answer.final == final
    command = slices.command(selected, "Private answer", "session-fixture")
    assert "resume" in " ".join(command) and "session-fixture" in command
    assert command[-1] == "Private answer"


@pytest.mark.parametrize("mode", ["read", "write"])
def test_turn_read_mode_never_bundles_or_pushes(tmp_path, monkeypatch, mode):
    calls = []
    document = {
        "repository": "owner/repo",
        "branch": "slice/test",
        "mode": mode,
        "base_commit": "a" * 40,
        "work": {"allowed_files": ["src"], "pinned_paths": ["src/pinned"], "check_command": "true"},
    }
    record = {
        "id": "fixture",
        "request": document,
        "work_id": "run-" + "a" * 32,
        "executor": executor().selection(),
        "session_id": "existing",
    }

    def capture(request, out, err, seconds, **kwargs):
        calls.append(request)
        assert request["read_only"] is (mode == "read")
        assert request["folders"] == {"work": record["work_id"], "run": record["work_id"]}
        out.write_text(
            json.dumps({"type": "thread.started", "thread_id": "existing"})
            + "\n"
            + json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": json.dumps({"kind": "handover", "body": "Finished"}),
                    },
                }
            )
        )
        err.write_bytes(b"")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    monkeypatch.setattr(slices, "deliver", lambda *a, **kw: calls.append("push") or ["b" * 40])
    result, session, commits, metrics = slices.execute_turn(record, "Goal", tmp_path, "turn-1")
    assert result["status"] == "done" and session == "existing"
    assert commits == (["b" * 40] if mode == "write" else [])
    assert ("push" in calls) is (mode == "write")


def test_usage_limit_harness_output_keeps_session_and_waits(tmp_path, monkeypatch):
    def capture(request, out, err, seconds, **kwargs):
        out.write_text(
            json.dumps({"type": "thread.started", "thread_id": "same-session"})
            + '\n{"type":"error","message":"Usage limit reached"}\n'
        )
        err.write_bytes(b"")
        return 1, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    monkeypatch.setattr(slices, "deliver", lambda *a: pytest.fail("must not deliver"))
    record = {
        "request": {"mode": "write"},
        "work_id": "run-" + "a" * 32,
        "executor": executor().selection(),
        "session_id": None,
    }
    result, session, commits, metrics = slices.execute_turn(record, "Goal", tmp_path, "turn")
    assert result["status_reason"] == "usage_limit" and session == "same-session"
    assert not commits


def test_interruption_retries_only_once():
    assert slices.interrupted_state(0)["status"] == "queued"
    assert slices.interrupted_state(1) == {
        "status": "failed",
        "status_reason": "interrupted",
        "resumable": False,
    }


def test_private_clone_uses_app_and_launcher_owned_copy(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(slices.launcher, "request", lambda r: calls.append(r))
    monkeypatch.setattr(slices, "installation_token", lambda r: "FAKE-CLONE-TOKEN")
    monkeypatch.setattr(slices, "remote_refs", lambda r, t: ("trunk", {"trunk": "a" * 40}))

    def capture(request, out, err, seconds, **kwargs):
        calls.append(request)
        out.write_bytes(b"")
        err.write_bytes(b"")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    record = {
        "id": SimpleNamespace(hex="a" * 32),
        "request": {
            "repository": "owner/repo",
            "branch": "slice/new",
            "base_commit": "a" * 40,
            "mode": "write",
        },
    }
    assert slices.prepare(record, tmp_path) == "run-" + "a" * 32
    assert calls[0] == {"op": "cli-create", "work_id": "run-" + "a" * 32}
    clone = calls[1]
    assert clone["shape"] == "clone" and clone["workspace"] == "cli"
    assert clone["branch"] == "trunk" and clone["env"]["GIT_CONFIG_VALUE_0"].startswith(
        "Authorization: Basic "
    )
    assert "FAKE-CLONE-TOKEN" not in json.dumps(calls)
    assert "env" not in calls[0]
    assert calls[2]["env"] == {}  # The checkout container never receives the credential.


def test_wait_state_has_utc_resume_time():
    assert slices.waiting_state(1000)["resume_at"] == datetime.fromtimestamp(1000, UTC)


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_contract_sized_prompts_use_descriptor_without_entering_request(
    tmp_path, monkeypatch, harness
):
    goal = "🌍" * 200_000
    assets = [{"text": "x" * 199_980}]
    record = {
        "request": {"mode": "read", "assets": assets, "work": {"allowed_files": None}},
        "executor": executor(harness).selection(),
        "work_id": "run-" + "a" * 32,
        "session_id": None,
    }

    def capture(request, out, err, seconds, *, stdin=None, **kwargs):
        assert request["stdin"] is True and len(json.dumps(request).encode()) < 65536
        payload = json.load(stdin)
        assert payload["goal"] == goal and payload["assets"] == assets
        assert goal not in json.dumps(request)
        final = {"kind": "handover", "body": "Finished"}
        if harness == "codex":
            assert request["command"][-1] == "-"
            events = [
                {"type": "thread.started", "thread_id": "session"},
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": json.dumps(final)},
                },
            ]
        else:
            events = [{"type": "result", "session_id": "session", "structured_output": final}]
        out.write_text("\n".join(map(json.dumps, events)))
        err.write_bytes(b"")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    result, session, commits, metrics = slices.execute_turn(record, goal, tmp_path, "large-turn")
    assert result["status"] == "done"


@pytest.mark.parametrize(
    "reason, detail", [("outside_allowed_files", None), ("push_refused", "private_content")]
)
def test_failed_delivery_keeps_measured_turn_usage(tmp_path, monkeypatch, reason, detail):
    def capture(request, out, err, seconds, **kwargs):
        out.write_text(
            json.dumps(
                {
                    "type": "result",
                    "session_id": "session",
                    "structured_output": {"kind": "handover", "body": "Finished"},
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "total_cost_usd": 0.02,
                }
            )
        )
        err.write_bytes(b"")
        return 0, "exited"

    def refuse(*args, **kwargs):
        raise slices.Refused(reason, detail=detail)

    monkeypatch.setattr(slices.launcher, "capture", capture)
    monkeypatch.setattr(slices, "deliver", refuse)
    record = {
        "request": {"mode": "write"},
        "work_id": "run-" + "a" * 32,
        "executor": executor("claude").selection(),
        "session_id": None,
    }
    result, session, commits, metrics = slices.execute_turn(record, "Goal", tmp_path, "turn")
    assert result["status"] == "failed" and result["status_reason"] == reason
    assert result.get("status_detail") == detail
    assert metrics["fresh"] == 10 and metrics["usd"] == 0.02
    assert session == "session" and not commits


def test_valid_final_overrides_transient_limit_events(tmp_path, monkeypatch):
    def capture(request, out, err, seconds, **kwargs):
        events = [
            {"type": "thread.started", "thread_id": "same-session"},
            {"type": "error", "message": "Reconnecting... 1/5 (rate limit reached)"},
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": json.dumps({"kind": "handover", "body": "done"}),
                },
            },
            {"type": "turn.completed"},
        ]
        out.write_text("\n".join(map(json.dumps, events)))
        err.write_bytes(b"")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    monkeypatch.setattr(slices, "deliver", lambda *a, **kw: ["b" * 40])
    record = {
        "request": {"mode": "write"},
        "work_id": "run-" + "a" * 32,
        "executor": executor().selection(),
        "session_id": None,
    }
    result, session, commits, metrics = slices.execute_turn(record, "Goal", tmp_path, "turn")
    assert result["status"] == "done"
    assert result["status_reason"] is None
    assert result["resumable"] is True
    assert commits == ["b" * 40]


def test_waiting_final_mentioning_rate_limit_is_a_client_step(tmp_path, monkeypatch):
    def capture(request, out, err, seconds, **kwargs):
        events = [
            {"type": "thread.started", "thread_id": "same-session"},
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": json.dumps(
                        {"kind": "waiting", "body": "Review the rate-limit middleware"}
                    ),
                },
            },
            {"type": "turn.completed"},
        ]
        out.write_text("\n".join(map(json.dumps, events)))
        err.write_bytes(b"")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    record = {
        "request": {"mode": "read"},
        "work_id": "run-" + "a" * 32,
        "executor": executor().selection(),
        "session_id": None,
    }
    result, session, commits, metrics = slices.execute_turn(record, "Goal", tmp_path, "turn")
    assert result["status"] == "waiting"
    assert result["status_reason"] == "client_step"
    assert result["resume_at"] is None


def test_requests_match_launcher_stdin_contract(tmp_path, monkeypatch):
    from pathlib import Path

    from homelab.runs import cli, launcher, task_run

    profiles = json.loads(Path("node/etc/homelab-launcher/profiles.json").read_text())
    required = {name for name, spec in profiles["task"]["shapes"].items() if spec["stdin"]}
    seen = set()

    def capture(request, out, err, seconds, *, stdin=None, **kwargs):
        if request["profile"] == "task" and request["shape"] in required:
            assert stdin is not None and stdin.readable()
            seen.add(request["shape"])
        if request["profile"] == "cli-run":
            assert (stdin is not None) == (request.get("stdin") is True)
            seen.add("cli-run-input" if stdin else "cli-run-no-input")
        out.write_text("")
        err.write_text("")
        return 0, "exited"

    monkeypatch.setattr(launcher, "capture", capture)
    monkeypatch.setattr(launcher, "request", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(slices, "installation_token", lambda _: "token")
    monkeypatch.setattr(slices, "remote_refs", lambda *a: ("main", {"main": "a" * 40}))
    record = {
        "id": SimpleNamespace(hex="a" * 32),
        "request": {
            "repository": "a/b",
            "branch": "slice/a",
            "base_commit": "a" * 40,
            "mode": "write",
        },
    }
    slices.prepare(record, tmp_path)
    context = SimpleNamespace(
        folder=tmp_path,
        seconds=10,
        owner=(tmp_path, 1, 1),
        name="test",
        issued=[],
        configuration=None,
        eval_mark=False,
        worker_costs=[],
    )
    cli.transfer(context, "test", "cli", "export")
    prompt = tmp_path / "prompt"
    prompt.write_text("prompt")
    monkeypatch.setattr(task_run, "issue_token", lambda *a, **kw: tmp_path / "grant")
    monkeypatch.setattr(task_run, "read_cost", lambda *a: None)
    task_run.ask_model(context, "step", "purpose", 1, "script", prompt, ("out", "err"))
    slices.claude_probe(tmp_path)
    turn = {
        "request": {"mode": "read"},
        "executor": executor().selection(),
        "work_id": "run-test",
        "session_id": None,
    }
    slices.execute_turn(turn, "prompt", tmp_path, "turn")
    assert required - {"review"} == seen & required
    assert {"cli-run-input", "cli-run-no-input"} <= seen


def test_stop_unknown_run_is_safe_but_other_refusals_are_not(monkeypatch):
    from homelab.runs import launcher

    def refuse(code):
        def request(*args, **kwargs):
            raise launcher.Refused(code)

        return request

    monkeypatch.setattr(launcher, "request", refuse("unknown_run"))
    launcher.stop_run("missing")
    monkeypatch.setattr(launcher, "request", refuse("launcher_refused"))
    with pytest.raises(launcher.LostLauncher):
        launcher.stop_run("live")


@pytest.mark.parametrize("stage", ["prepare", "turn", "delivery"])
@pytest.mark.parametrize("error_type", ["refused", "lost"])
def test_launcher_failure_fails_only_current_run(tmp_path, monkeypatch, stage, error_type):
    from contextlib import nullcontext

    from homelab.runs import launcher, slice_loop

    completed = []
    stopped = []
    monkeypatch.setattr(slice_loop.usage, "choose", lambda *a: (executor(), 0))
    monkeypatch.setattr(slice_loop.store, "begin", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "prompt", lambda *a: "prompt")
    monkeypatch.setattr(slice_loop.store, "prepared", lambda *a, **kw: None)
    monkeypatch.setattr(
        slice_loop.records, "complete", lambda conn, saved, result, *a: completed.append(result)
    )
    monkeypatch.setattr(slice_loop.store, "sweep", lambda *a, **kw: None)
    monkeypatch.setattr(launcher, "request", lambda *a, **kw: None)
    monkeypatch.setattr(launcher, "stop_run", stopped.append)

    def fail():
        if error_type == "lost":
            raise launcher.LostLauncher("step")
        raise launcher.Refused("launcher_refused")

    def prepare(*a, **kw):
        if stage == "prepare":
            fail()
        return "run-work"

    def turn(*a, **kw):
        if stage == "turn":
            fail()
        if stage == "delivery":
            slices.deliver(*a[:1], a[2])
        return {"status": "done"}, None, [], {}

    monkeypatch.setattr(slices, "prepare", prepare)
    monkeypatch.setattr(slices, "execute_turn", turn)
    monkeypatch.setattr(slices, "deliver", lambda *a, **kw: fail())
    service = slice_loop.Service(lambda: nullcontext(None), tmp_path, lambda: None)
    saved = {
        "id": SimpleNamespace(hex="a" * 32),
        "session_id": None,
        "harness_started": False,
        "request": {"role": "slice", "level": "standard"},
        "copy_ready": False,
        "turn_id": "turn",
        "executor": None,
    }
    try:
        service.run(saved)
        assert completed[-1]["status"] == "failed"
        assert completed[-1]["status_reason"] == "sandbox_error"
        assert stopped == (["step"] if error_type == "lost" else [])
        monkeypatch.setattr(slices, "prepare", lambda *a, **kw: "run-work")
        monkeypatch.setattr(
            slices, "execute_turn", lambda *a, **kw: ({"status": "done"}, None, [], {})
        )
        service.run(saved)
        assert completed[-1]["status"] == "done"
    finally:
        service.close()


def test_stop_decodes_unknown_run_response(tmp_path, monkeypatch):
    import socket
    import threading

    from homelab.runs import launcher

    path = str(tmp_path / "launcher.sock")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen()
    monkeypatch.setattr(launcher, "SOCKET", path)

    def respond():
        with server, server.accept()[0] as connection:
            connection.recv(4096)
            connection.sendall(b'{"ok":false,"error":"unknown_run"}\n')

    thread = threading.Thread(target=respond)
    thread.start()
    launcher.stop_run("missing")
    thread.join()


@pytest.fixture
def whole_slice_delivery(tmp_path, monkeypatch):
    """Exercise the real bundle checker and push gate, with no launcher or network."""
    import subprocess

    from homelab.runs import delivery

    def arrange(history="none", *, kind="handover", harness="codex"):
        copy = tmp_path / "copy"
        copy.mkdir()

        def git(*args):
            return subprocess.run(
                ["git", "-C", str(copy), *args],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "-q", "-b", "slice/test")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        (copy / "app").write_text("base")
        git("add", ".")
        git("commit", "-qm", "Base")
        base = git("rev-parse", "HEAD")
        if history == "empty":
            git("commit", "--allow-empty", "-qm", "Empty commit")
        elif history != "none":
            (copy / "app").write_text("first change")
            git("commit", "-qam", "First change")
            if history in {"two", "reverted"}:
                (copy / "app").write_text("base" if history == "reverted" else "second change")
                git("commit", "-qam", "Second change")
        tip = git("rev-parse", "HEAD")
        export = tmp_path / "export.bundle"
        git("bundle", "create", str(export), "HEAD", "refs/heads/slice/test")
        record = {
            "request": {
                "role": "slice",
                "mode": "write",
                "repository": "owner/repo",
                "branch": "slice/test",
                "base_commit": base,
                "work": {"allowed_files": ["app"], "pinned_paths": []},
            },
            "work_id": "run-" + "a" * 32,
            "executor": executor(harness).selection(),
            "session_id": None,
        }
        captures, pushes = [], []

        def capture(request, out, err, seconds, **kwargs):
            captures.append(request)
            err.write_bytes(b"")
            if request["profile"] == "bundle":
                out.write_bytes(export.read_bytes())
            else:
                assert request["profile"] == "cli-run"
                final = {"kind": kind, "body": "Private final"}
                events = (
                    [
                        {"type": "thread.started", "thread_id": "session-fixture"},
                        {
                            "type": "item.completed",
                            "item": {
                                "type": "agent_message",
                                "text": json.dumps(final),
                            },
                        },
                        {
                            "type": "turn.completed",
                            "usage": {
                                "input_tokens": 10,
                                "output_tokens": 5,
                            },
                        },
                    ]
                    if harness == "codex"
                    else [
                        {
                            "type": "result",
                            "session_id": "session-fixture",
                            "structured_output": final,
                            "usage": {"input_tokens": 10, "output_tokens": 5},
                        },
                    ]
                )
                out.write_text("\n".join(map(json.dumps, events)))
            return 0, "exited"

        monkeypatch.setattr(slices.launcher, "capture", capture)
        monkeypatch.setattr(
            delivery,
            "GitHubApp",
            lambda: SimpleNamespace(token=lambda _: "FAKE-APP-TOKEN"),
        )
        monkeypatch.setattr(delivery, "remote_refs", lambda *a: ("trunk", {}))
        monkeypatch.setattr(delivery, "repository_is_private", lambda *a: True)
        monkeypatch.setattr(delivery, "private_content_check", lambda *a, **kw: None)
        original = delivery.git

        def push(directory, *args, **kwargs):
            if args[0] == "push":
                pushes.append(args)
                return SimpleNamespace(returncode=0)
            return original(directory, *args, **kwargs)

        monkeypatch.setattr(delivery, "git", push)
        return SimpleNamespace(
            record=record,
            tip=tip,
            captures=captures,
            pushes=pushes,
            export=export,
        )

    return arrange


@pytest.mark.parametrize("history", ["none", "one", "two", "empty", "reverted"])
def test_whole_slice_delivery_returns_actual_commits(whole_slice_delivery, tmp_path, history):
    case = whole_slice_delivery(history)
    commits = slices.deliver(case.record, tmp_path)
    assert commits == ([] if history == "none" else [case.tip])
    assert len(case.pushes) == (0 if history == "none" else 1)
    if case.pushes:
        assert case.pushes[0][-1] == case.tip + ":refs/heads/slice/test"
    assert [call["profile"] for call in case.captures] == ["bundle"]
    assert not list(tmp_path.glob("verify-*"))


@pytest.mark.parametrize("history", ["none", "two"])
@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize(
    "kind,status,reason",
    [
        ("handover", "done", None),
        ("question", "question", None),
        ("escalation", "escalated", "executor_gave_up"),
        ("waiting", "waiting", "client_step"),
    ],
)
def test_whole_slice_turn_keeps_final_state_and_actual_commits(
    whole_slice_delivery, tmp_path, history, harness, kind, status, reason
):
    case = whole_slice_delivery(history, kind=kind, harness=harness)
    result, session, commits, metrics = slices.execute_turn(
        case.record, "Goal", tmp_path, "turn-fixture"
    )
    assert result == {
        "status": status,
        "status_reason": reason,
        "resumable": True,
        "final_message": "Private final",
        "resume_at": None,
        "skills_opened": None,
    }
    assert session == "session-fixture"
    assert metrics["requests"] == 1 and metrics["fresh"] == 10 and metrics["output"] == 5
    assert metrics["seconds"] >= 0
    assert commits == ([] if history == "none" else [case.tip])
    assert len(case.pushes) == (0 if history == "none" else 1)
    assert [call["profile"] for call in case.captures] == ["cli-run", "bundle"]


@pytest.mark.parametrize("history", ["none", "one"])
@pytest.mark.parametrize("fault", ["bundle_exit", "bundle_stopped", "invalid_bundle", "cancelled"])
def test_whole_slice_delivery_still_validates_and_honors_cancellation(
    whole_slice_delivery, tmp_path, monkeypatch, history, fault
):
    case = whole_slice_delivery(history)
    capture = slices.launcher.capture
    if fault == "invalid_bundle":
        case.export.write_bytes(b"not a bundle")
    elif fault in {"bundle_exit", "bundle_stopped"}:

        def failed_export(*args, **kwargs):
            capture(*args, **kwargs)
            return (1, "exited") if fault == "bundle_exit" else (0, "cancelled")

        monkeypatch.setattr(slices.launcher, "capture", failed_export)
    with pytest.raises(
        slices.Refused, match="^interrupted$" if fault == "cancelled" else "^push_refused$"
    ) as error:
        slices.deliver(case.record, tmp_path, cancelled=lambda: fault == "cancelled")
    assert error.value.detail == (None if fault == "cancelled" else "git_failed")
    assert case.pushes == []
    assert not list(tmp_path.glob("verify-*"))


def test_run_api_documents_whole_slice_no_commit_result():
    guide = Path(__file__).resolve().parents[1] / "docs/run-api.md"
    text = " ".join(guide.read_text().split())
    assert (
        "For whole-slice write runs, `commits` is empty when the executor made no commit "
        "(the checked bundle tip equals `base_commit`); otherwise it contains only the pushed tip."
    ) in text


@pytest.mark.parametrize("after_turn", [False, True])
def test_usage_probe_refusal_fails_whole_run(tmp_path, monkeypatch, caplog, after_turn):
    from contextlib import nullcontext

    from homelab.runs import slice_loop

    service = slice_loop.Service(lambda: nullcontext(None), tmp_path)
    selected = executor()
    service.table = {"slice": {"light": [selected]}}
    saved = {
        "id": "fixture",
        "session_id": "existing-session",
        "harness_started": False,
        "request": {"role": "slice", "level": "light"},
        "executor": selected.selection(),
        "copy_ready": True,
        "turn_id": "turn",
    }
    calls = []

    def probe(*args, **kwargs):
        calls.append(1)
        if not after_turn or len(calls) > 1:
            raise slices.launcher.Refused("launcher_refused")
        return usage.Reading(0, 20000, 10000)

    monkeypatch.setattr(slices, "codex_usage", probe)
    monkeypatch.setattr(slice_loop.store, "begin", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "prompt", lambda *a: "goal")
    monkeypatch.setattr(slice_loop.store, "defer_usage", lambda *a: pytest.fail("deferred"))
    completed = []
    monkeypatch.setattr(slice_loop.records, "complete", lambda *a: completed.append(a))
    monkeypatch.setattr(slice_loop.store, "sweep", lambda *a, **k: None)
    monkeypatch.setattr(
        slices, "execute_turn", lambda *a, **k: (slices.waiting_state(20000), "session", [], {})
    )
    try:
        service.run(saved)
    finally:
        service.close()
    result = completed[0][2]
    assert (result["status"], result["status_reason"], result["resumable"]) == (
        "failed",
        "sandbox_error",
        False,
    )
    assert "usage probe refused reason=launcher_refused" in caplog.text


@pytest.mark.parametrize("after_turn", [False, True])
def test_launcher_unavailable_usage_probe_waits_whole_run(tmp_path, monkeypatch, after_turn):
    from contextlib import nullcontext

    from homelab.runs import slice_loop

    now = 1_800_000_000
    monkeypatch.setattr(slice_loop.time, "time", lambda: now)

    class Connection:
        def transaction(self):
            return nullcontext()

        def execute(self, query, params):
            deferred.append((query, params))

    connection = Connection()
    service = slice_loop.Service(lambda: nullcontext(connection), tmp_path)
    selected = executor()
    service.table = {"slice": {"light": [selected]}}
    saved = {
        "id": "fixture",
        "session_id": None,
        "harness_started": False,
        "request": {"role": "slice", "level": "light", "repository": "owner/repo", "priority": 0},
        "executor": selected.selection(),
        "copy_ready": True,
        "turn_id": "turn",
        "job_id": 1,
        "task_id": 1,
    }
    probes, turns, deferred, completed = [], [], [], []

    def probe(*args, **kwargs):
        probes.append(1)
        if not after_turn or len(probes) == 2:
            raise slices.launcher.Refused("launcher_unavailable")
        return usage.Reading(0, now + 500, now)

    def turn(*args, **kwargs):
        turns.append(1)
        return slices.waiting_state(now + 500), "session", [], {}

    monkeypatch.setattr(slices, "codex_usage", probe)
    monkeypatch.setattr(slice_loop.store, "begin", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "prompt", lambda *a: "goal")
    monkeypatch.setattr(slice_loop.store.runs, "lock", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "finish_job", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "enqueue", lambda *a, **k: None)
    monkeypatch.setattr(slice_loop.records, "complete", lambda *a: completed.append(a))
    monkeypatch.setattr(slices, "execute_turn", turn)
    try:
        service.run(saved)
    finally:
        service.close()
    assert len(turns) == int(after_turn)
    if after_turn:
        assert not deferred and len(completed) == 1
        result = completed[0][2]
        assert result["status"] == "waiting" and result["status_reason"] == "usage_limit"
        assert result["resume_at"] == datetime.fromtimestamp(now + 3600, UTC)
    else:
        assert not completed and len(deferred) == 1
        query, params = deferred[0]
        assert "status = 'waiting'" in query and "status_reason = 'usage_limit'" in query
        assert params == (datetime.fromtimestamp(now + 3600, UTC), saved["id"])


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_turn_ended_at_the_weekly_limit_waits_for_the_weekly_reset(tmp_path, monkeypatch, harness):
    from contextlib import nullcontext

    from homelab.runs import slice_loop

    now = 1_800_000_000
    monkeypatch.setattr(slice_loop.time, "time", lambda: now)
    service = slice_loop.Service(lambda: nullcontext(None), tmp_path)
    selected = executor(harness)
    service.table = {"slice": {"light": [selected]}}
    saved = {
        "id": "fixture",
        "session_id": None,
        "harness_started": False,
        "request": {"role": "slice", "level": "light"},
        "executor": selected.selection(),
        "copy_ready": True,
        "turn_id": "turn",
    }
    readings = [
        usage.Reading(14, now + 500, now, 50, now + 54_000),
        usage.Reading(14, now + 500, now, 100, now + 54_000),
    ]
    monkeypatch.setattr(slices, "codex_usage", lambda *a, **k: readings.pop(0))
    monkeypatch.setattr(service.cache, "read", lambda: readings.pop(0))
    monkeypatch.setattr(slice_loop.store, "begin", lambda *a: None)
    monkeypatch.setattr(slice_loop.store, "prompt", lambda *a: "goal")
    completed = []
    monkeypatch.setattr(slice_loop.records, "complete", lambda *a: completed.append(a))
    monkeypatch.setattr(
        slices,
        "execute_turn",
        lambda *a, **k: (slices.waiting_state(now + 3600), "session", [], {}),
    )
    try:
        service.run(saved)
    finally:
        service.close()
    result = completed[0][2]
    assert result["status"] == "waiting" and result["status_reason"] == "usage_limit"
    assert result["resume_at"] == datetime.fromtimestamp(now + 54_000, UTC)


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("role", ["inspect", "slice", "cut", "review", "ticket"])
@pytest.mark.parametrize("session", [None, "existing"])
def test_only_inspect_turn_gets_browser_profile_and_mcp(
    tmp_path, monkeypatch, harness, role, session
):
    calls = []

    def capture(request, out, err, seconds, **kwargs):
        calls.append(request)
        final = {"kind": "handover", "body": "Observed the UI"}
        events = (
            [
                {"type": "thread.started", "thread_id": "existing"},
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": json.dumps(final)},
                },
            ]
            if harness == "codex"
            else [{"type": "result", "session_id": "existing", "structured_output": final}]
        )
        out.write_text("\n".join(map(json.dumps, events)))
        err.write_text("")
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    monkeypatch.setattr(slices, "deliver", lambda *a, **kw: pytest.fail("read run pushed"))
    record = {
        "request": {"mode": "read", "role": role, "branch": None},
        "executor": executor(harness).selection(),
        "work_id": "run-" + "a" * 32,
        "session_id": session,
    }
    result, saved_session, commits, _ = slices.execute_turn(record, "Walk UI", tmp_path, "turn")
    assert result["status"] == "done" and saved_session == "existing" and commits == []
    request = calls[0]
    assert request["profile"] == ("cli-inspect" if role == "inspect" else "cli-run")
    assert request["read_only"] is True
    command = request["command"]
    if role == "inspect":
        if harness == "codex":
            option = 'mcp_servers.browser.url="http://browser:8931/mcp"'
            assert command[command.index(option) - 1] == "-c"
        else:
            assert json.loads(command[command.index("--mcp-config") + 1]) == {
                "mcpServers": {"browser": {"type": "http", "url": "http://browser:8931/mcp"}}
            }
    else:
        assert not any("mcp" in arg or "browser" in arg for arg in command)


def test_checkout_skill_files_and_collisions(tmp_path):
    import subprocess
    import sys

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout

    git("init", "-q", "--template=")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--allow-empty",
        "-qm",
        "base",
    )
    base = git("rev-parse", "HEAD").strip()
    spec = json.dumps({"base": base, "branch": "slice/test", "schema": {}})
    script = slices.CHECKOUT.replace("/work", str(tmp_path))

    def run(assets):
        return subprocess.run(
            [sys.executable, "-c", script, spec],
            input=json.dumps(assets),
            text=True,
            capture_output=True,
            cwd=tmp_path,
        )

    assert run([]).returncode == 0
    assert not (tmp_path / ".git/info/exclude").exists()
    own = tmp_path / ".agents/skills/own"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("repository skill")
    git("add", ".agents/skills/own")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "own skill",
    )
    assets = [{"name": name, "text": "fixture " + name} for name in ("one", "two")]
    result = run(assets)
    assert result.returncode == 0, result.stderr
    for asset in assets:
        link = tmp_path / ".agents/skills" / asset["name"]
        assert link.is_symlink() and not link.readlink().is_absolute()
        assert (link / "SKILL.md").read_text() == asset["text"]
    assert git("status", "--porcelain") == ""
    git("add", "-A")
    assert git("diff", "--cached", "--name-only") == ""
    git("stash", "-u")
    git("clean", "-fd")
    assert (tmp_path / ".agents/skills/one").is_symlink()
    assert (own / "SKILL.md").read_text() == "repository skill"


@pytest.mark.parametrize(
    "obstacle", ["same", "agents-link", "agents-file", "skills-link", "skills-file"]
)
def test_checkout_refuses_skill_collisions(tmp_path, obstacle):
    import subprocess
    import sys

    subprocess.run(["git", "init", "-q", "--template=", str(tmp_path)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ],
        check=True,
    )
    base = subprocess.check_output(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True
    ).strip()
    agents = tmp_path / ".agents"
    if obstacle.startswith("skills") or obstacle == "same":
        agents.mkdir()
        target = agents / "skills"
    else:
        target = agents
    if obstacle == "same":
        target.mkdir()
        (target / "one").mkdir()
    elif obstacle.endswith("link"):
        target.symlink_to(tmp_path, target_is_directory=True)
    else:
        target.write_text("fixture")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            slices.CHECKOUT.replace("/work", str(tmp_path)),
            json.dumps({"base": base, "branch": "slice/test", "schema": {}}),
        ],
        input=json.dumps([{"name": "one", "text": "fixture"}]),
        text=True,
        capture_output=True,
        cwd=tmp_path,
    )
    assert result.returncode != 0 and "one" in result.stderr


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("session", [None, "session"])
def test_turn_skills(harness, session, tmp_path, monkeypatch):
    assets = [
        {"name": "guide", "type": "skill", "text": "private skill"},
        {"name": "other", "type": "text", "text": "other text"},
    ]
    record = {
        "request": {"mode": "read", "assets": assets},
        "executor": executor(harness).selection(),
        "work_id": "run-fixture",
        "session_id": session,
    }

    def capture(request, out, err, seconds, *, stdin, **kwargs):
        payload = json.load(stdin)
        assert payload["assets"] == ([] if session else [assets[1]])
        assert ("--add-dir" in request["command"]) == (harness == "claude")
        assert "private skill" not in json.dumps(request)
        out.write_text("")
        err.write_text("")
        return 1, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    slices.execute_turn(record, "goal", tmp_path, "turn")


def test_prepare_sends_skills_only_on_stdin(tmp_path, monkeypatch):
    monkeypatch.setattr(slices.launcher, "request", lambda request: None)
    monkeypatch.setattr(slices, "installation_token", lambda repository: "token")
    monkeypatch.setattr(slices, "remote_refs", lambda *args: ("main", {"main": "a" * 40}))
    skill = {"type": "skill", "name": "guide", "text": "private skill"}

    def capture(request, out, err, seconds, **kwargs):
        if request["shape"] == "data":
            assert json.load(kwargs["stdin"]) == [skill]
            assert "private skill" not in json.dumps(request)
        return 0, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    record = {
        "id": SimpleNamespace(hex="a" * 32),
        "request": {
            "repository": "owner/repo",
            "branch": "slice/test",
            "base_commit": "a" * 40,
            "mode": "write",
            "assets": [skill, {"type": "text"}],
        },
    }
    slices.prepare(record, tmp_path)


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_opened_skills_are_delivered_names_only(harness):
    if harness == "claude":
        events = [
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Skill", "input": {"skill": "guide"}},
                        {
                            "type": "tool_use",
                            "name": "Read",
                            "input": {"path": "/work/.agents/skills/guide/SKILL.md"},
                        },
                        {
                            "type": "tool_use",
                            "name": "Read",
                            "input": {"path": "skills/repo/SKILL.md"},
                        },
                        {"type": "tool_use", "name": "Read", "input": {"path": "guide"}},
                    ]
                },
            },
            {"type": "user", "message": {"content": '{"type":"result","result":"fake"}'}},
            {
                "type": "result",
                "session_id": "session",
                "is_error": True,
                "result": "usage limit reached",
            },
        ]
    else:
        events = [
            {"type": "item.completed", "item": {"type": "command_execution", "command": command}}
            for command in [
                "cat /work/.agents/skills/guide/SKILL.md",
                "cat skills/guide/SKILL.md",
                "cat skills/repo/SKILL.md",
                "echo guide",
            ]
        ]
        events.append({"type": "error", "message": "usage limit reached"})
    output = slices.parse_output(harness, "\n".join(map(json.dumps, events)), ["guide", "unused"])
    assert output.skills_opened == ["guide"]
    assert output.final is None and output.limited
    assert (
        slices.parse_output(harness, "\n".join(map(json.dumps, events)), []).skills_opened is None
    )


def test_claude_stream_command_for_run_and_ticket():
    for ticket in (False, True):
        command = slices.command(executor("claude"), "goal", ticket=ticket)
        assert command[command.index("--output-format") + 1] == "stream-json"
        assert "--verbose" in command


def test_failed_turn_keeps_opened_skills(tmp_path, monkeypatch):
    record = {
        "request": {"mode": "read", "assets": [{"type": "skill", "name": "guide"}]},
        "executor": executor("codex").selection(),
        "work_id": "run-fixture",
    }

    def capture(request, out, err, seconds, **kwargs):
        out.write_text(
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "command_execution", "command": "cat skills/guide/SKILL.md"},
                }
            )
        )
        err.write_text("")
        return 1, "exited"

    monkeypatch.setattr(slices.launcher, "capture", capture)
    result, _, _, _ = slices.execute_turn(record, "goal", tmp_path, "turn")
    assert result["status"] == "failed" and result["skills_opened"] == ["guide"]


def test_codex_split_skill_path_and_sorted_names():
    events = [
        {"type": "item.completed", "item": {"type": "command_execution", "command": command}}
        for command in ["cd skills/zulu && cat SKILL.md", "cat skills/alpha/SKILL.md"]
    ]
    output = slices.parse_output("codex", "\n".join(map(json.dumps, events)), ["zulu", "alpha"])
    assert output.skills_opened == ["alpha", "zulu"]
    assert slices.parse_output("codex", "{}", ["zulu"]).skills_opened == []
