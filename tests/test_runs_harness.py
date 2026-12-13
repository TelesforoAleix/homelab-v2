"""A requested harness restricts submission and dispatch without cross-vendor fallback."""

# ruff: noqa: F811

from contextlib import nullcontext
from datetime import UTC, datetime

import pytest

from homelab.api import runs
from homelab.contracts.run_api import RunRequest
from homelab.runs import launcher, runner, slice_loop, slices, usage
from homelab.tasks import slices as whole_store
from homelab.tasks.executors import Executor, load_executors
from homelab.tasks.runs import fingerprint, request_document
from tests.test_runs import CLIENT, HEADERS, api, body, post  # noqa: F401
from tests.test_runs_eval import grade, marked
from tests.test_runs_tickets import reading, ticket_runner  # noqa: F401
from tests.test_task_store import connection  # noqa: F401

# Captured from body() on the pinned base, before RunRequest had a harness field.
STORED_FINGERPRINT = "594d3450c3002872cd6ca997a3cc0cc1f525a2e110d134d7f875ad4d310920cc"


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("level", ["light", "standard", "strong"])
@pytest.mark.parametrize("role", ["slice", "ticket", "cut", "review", "inspect"])
def test_submission_records_first_matching_executor(api, monkeypatch, harness, level, role):
    monkeypatch.setenv("HOMELAB_RUN_ROLES", "slice,cut,review,inspect")
    response = post(
        body(
            role=role,
            level=level,
            mode="read" if role in {"review", "inspect"} else "write",
            harness=harness,
        )
    )
    assert response.status_code == 201, response.text
    result = CLIENT.get(f"/v1/runs/{response.json()['run_id']}", headers=HEADERS).json()
    expected = next(e for e in load_executors()[role][level] if e.harness == harness)
    assert result["executor"] == expected.selection()
    assert result["configuration_hash"] == expected.fingerprint()
    assert api.execute("SELECT request->>'harness' FROM homelab_runs").fetchone() == (harness,)


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("limited", [False, True])
@pytest.mark.parametrize("role", ["slice", "cut", "review", "inspect"])
def test_whole_run_only_probes_and_chooses_requested_harness(
    api, monkeypatch, tmp_path, harness, limited, role
):
    monkeypatch.setenv("HOMELAB_RUN_ROLES", "slice,cut,review,inspect")
    service = slice_loop.Service(lambda: nullcontext(api), tmp_path)
    probes, turns = [], []

    def probe(vendor):
        probes.append(vendor)
        assert vendor == harness
        return reading(100 if limited else 0)

    monkeypatch.setattr(slices, "codex_usage", lambda *a, **k: probe("codex"))
    monkeypatch.setattr(service.cache, "read", lambda: probe("claude"))
    monkeypatch.setattr(launcher, "request", lambda request: None)
    monkeypatch.setattr(slices, "prepare", lambda *a, **k: "run-work")
    monkeypatch.setattr(slice_loop.time, "time", lambda: 1_800_000_000)

    def turn(saved, *args, **kwargs):
        turns.append(saved["executor"])
        return slices.final_state({"kind": "handover", "body": "Done"}), "session", [], {}

    monkeypatch.setattr(slices, "execute_turn", turn)
    response = post(
        body(role=role, mode="read" if role in {"review", "inspect"} else "write", harness=harness)
    )
    assert response.status_code == 201, response.text
    try:
        service.run(whole_store.claim(api))
    finally:
        service.close()
    result = CLIENT.get(f"/v1/runs/{response.json()['run_id']}", headers=HEADERS).json()
    expected = next(e for e in service.table[role]["standard"] if e.harness == harness)
    assert probes == [harness]
    assert result["executor"] == expected.selection()
    assert result["status"] == ("waiting" if limited else "done")
    assert turns == ([] if limited else [expected.selection()])
    if limited:
        assert result["status_reason"] == "usage_limit" and result["attempts"] == []
        assert result["resume_at"] == datetime.fromtimestamp(1_800_000_500, UTC).isoformat()


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("limit", [None, "preflight", "turn"])
def test_ticket_only_uses_requested_harness(api, ticket_runner, monkeypatch, harness, limit):
    probes = []

    def probe(vendor):
        probes.append(vendor)
        assert vendor == harness
        return reading(100 if limit == "preflight" else 0)

    monkeypatch.setattr(slices, "codex_usage", lambda *a: probe("codex"))
    monkeypatch.setattr(slices, "claude_probe", lambda *a: probe("claude"))
    if limit == "turn":

        def turn(task, copy, executor, feedback, *, number):
            ticket_runner.append((executor, feedback))
            return {"ended": "usage_limit"}

        monkeypatch.setattr(runner, "run_ticket", turn)
    response = post(body(harness=harness))
    assert response.status_code == 201, response.text
    runner.run_task(runner.store("claim"))
    result = CLIENT.get(f"/v1/runs/{response.json()['run_id']}", headers=HEADERS).json()
    expected = next(e for e in load_executors()["ticket"]["standard"] if e.harness == harness)
    assert probes and set(probes) == {harness}
    assert result["executor"] == expected.selection()
    assert result["status"] == ("waiting" if limit else "done")
    assert ticket_runner == ([] if limit == "preflight" else [(expected, None)])
    if limit:
        assert result["status_reason"] == "usage_limit"
        assert result["resume_at"] == datetime.fromtimestamp(1_800_000_500, UTC).isoformat()


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("configuration", [False, True])
def test_empty_harness_list_is_refused_before_storage(api, monkeypatch, harness, configuration):
    table = load_executors()
    table["ticket"]["standard"] = (
        [Executor(configuration="pi/base")]
        if configuration
        else [e for e in table["ticket"]["standard"] if e.harness != harness]
    )
    monkeypatch.setattr(runs, "executors", lambda: table)
    response = post(body(harness=harness))
    assert response.status_code == 409
    assert response.json()["error"] == "harness_not_available"
    for name in ("homelab_runs", "homelab_tasks", "procrastinate_jobs"):
        assert api.execute(f"SELECT count(*) FROM {name}").fetchone() == (0,)


@pytest.mark.parametrize("harness", ["codex", "claude"])
@pytest.mark.parametrize("make_request", [marked, grade])
def test_harness_and_eval_are_refused(api, harness, make_request):
    response = post(make_request(harness=harness))
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"
    assert api.execute("SELECT count(*) FROM homelab_runs").fetchone() == (0,)


@pytest.mark.parametrize("make_request", [marked, grade])
def test_null_harness_keeps_eval_available(api, make_request):
    response = post(make_request(harness=None))
    assert response.status_code == 201, response.text
    stored = api.execute("SELECT request FROM homelab_runs").fetchone()[0]
    assert "harness" not in stored


@pytest.mark.parametrize("harness", ["other", "", 1, False, ["codex"]])
def test_invalid_harness_is_refused(api, harness):
    response = post(body(harness=harness))
    assert response.status_code == 422
    assert response.json()["field"] == "$.harness"


def test_harness_filter_keeps_matching_entries_in_order():
    codex = Executor(harness="codex", model="fixture", effort="low")
    first = Executor(harness="claude", model="first")
    second = Executor(harness="claude", model="second")
    entries = [codex, first, Executor(configuration="pi/base"), second]
    assert usage.for_harness(entries, "claude") == [first, second]
    assert usage.for_harness(entries, "codex") == [codex]
    assert usage.for_harness(entries, None) == entries


@pytest.mark.parametrize("changes", [{}, {"harness": None}])
def test_unselected_harness_keeps_stored_fingerprint(api, changes):
    request = RunRequest.model_validate(body(**changes))
    assert fingerprint(request) == STORED_FINGERPRINT
    assert "harness" not in request_document(request)
    response = post(body(**changes))
    assert response.status_code == 201
    stored = api.execute("SELECT request_hash, request FROM homelab_runs").fetchone()
    assert stored[0] == STORED_FINGERPRINT and "harness" not in stored[1]
    assert post(body(harness=None)).status_code == 200
    for harness in ("codex", "claude"):
        assert fingerprint(RunRequest.model_validate(body(harness=harness))) != STORED_FINGERPRINT
        conflict = post(body(harness=harness))
        assert conflict.status_code == 409 and conflict.json()["error"] == "request_conflict"
