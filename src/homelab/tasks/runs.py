"""Transactional run records and the adapter to Procrastinate's existing task queue."""

from __future__ import annotations

import hashlib
import json
import os
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from homelab.tasks.executors import Executor
from homelab.tasks.store import RunError

ACTIVE = {"queued", "running", "question", "waiting"}
HARNESS_ROLES = {"slice", "cut", "review", "inspect"}
HARNESS_QUEUE = "runs"


def enabled_roles():
    return HARNESS_ROLES & set(os.environ.get("HOMELAB_RUN_ROLES", "").split(","))


def is_harness(request):
    return request["role"] in HARNESS_ROLES


def lock(connection) -> None:
    connection.execute("SELECT pg_advisory_xact_lock(157441, 1)")


def lock_task(connection, task_id: int) -> bool:
    linked = connection.execute(
        "SELECT 1 FROM homelab_runs WHERE task_id = %s", (task_id,)
    ).fetchone()
    if linked:
        lock(connection)
    return bool(linked)


def row(connection, application: str, run_id: UUID):
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT * FROM homelab_runs WHERE application = %s AND id = %s",
            (application, run_id),
        ).fetchone()


def by_request(connection, application: str, request_id: str):
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT * FROM homelab_runs WHERE application = %s AND request_id = %s",
            (application, request_id),
        ).fetchone()


def request_document(body) -> dict:
    document = body.model_dump()
    # Preserve real requests' pre-overlay fingerprints across the upgrade.
    if document["work"]["overlay"] is None:
        del document["work"]["overlay"]
    if document["harness"] is None:
        del document["harness"]
    # Keep stored documents and hashes in their existing shape so old retries compare equal.
    document["contract"] = 1
    return document


def fingerprint(body) -> str:
    return hashlib.sha256(
        json.dumps(request_document(body), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def available(body, executor: Executor | None) -> bool:
    """Do not queue a writer for an execution policy today's host cannot honor."""
    return (
        body.role in {"ticket", "check"}
        or executor.configuration == "pi/base"
        or (body.role in enabled_roles() and executor.harness is not None)
    )


def create(
    connection,
    application: str,
    body,
    executor: Executor | None,
    *,
    configure_job,
    repositories: dict[str, str],
):
    """One transaction owns deduplication, branch exclusion, dependencies, task and job."""
    with connection.transaction():
        lock(connection)
        existing = by_request(connection, application, body.request_id)
        digest = fingerprint(body)
        if existing:
            if existing["request_hash"] != digest:
                raise RunError(409, "request_conflict")
            return existing, False
        default = repositories.get(body.repository)
        if default is None:
            raise RunError(403, "repository_not_allowed")
        if body.role != "check" and body.mode == "write" and body.branch in {"main", default}:
            raise RunError(409, "branch_is_default")
        if (body.role not in {"ticket", "check"} and body.role not in enabled_roles()) or (
            body.eval is not None
            and body.role != "ticket"
            and executor is not None
            and executor.configuration
        ):
            raise RunError(409, "role_not_available")
        if body.role in {"review", "inspect"} and body.mode != "read":
            raise RunError(422, "invalid_request")
        predecessors = []
        dependencies = []
        for request_id in body.after:
            parent = by_request(connection, application, request_id)
            if (
                parent is None
                or parent["request"]["repository"] != body.repository
                or parent["request"]["branch"] != body.branch
            ):
                raise RunError(422, "invalid_predecessor")
            predecessors.append(parent)
            dependencies.append(parent["task_id"])
        active = connection.execute(
            """SELECT id FROM homelab_runs WHERE application = %s
               AND request->>'repository' = %s AND request->>'branch' = %s
               AND status_reason IS DISTINCT FROM 'closed_by_client'
               AND (status IN ('queued', 'running', 'question', 'waiting')
                    OR (status = 'escalated' AND
                        (resumable OR session_id IS NOT NULL)))""",
            (application, body.repository, body.branch),
        ).fetchall()
        # Naming the last member of a chain also names its transitive predecessors.
        ancestors = set()
        pending = [p["id"] for p in predecessors]
        while pending:
            parent_id = pending.pop()
            if parent_id in ancestors:
                continue
            ancestors.add(parent_id)
            parent = row(connection, application, parent_id)
            pending.extend(parent["predecessors"])
        if any(run_id not in ancestors for (run_id,) in active):
            raise RunError(409, "branch_busy")
        run_id = uuid4()
        request = request_document(body)
        del request["work"]["goal"]
        cancelled = any(
            (p["status"] not in ACTIVE | {"done"} and not p["resumable"])
            or (p["status_reason"] == "closed_by_client" and p["status"] != "done")
            for p in predecessors
        )
        usable = available(body, executor)
        status = "cancelled" if cancelled else "queued" if usable else "failed"
        reason = "predecessor" if cancelled else None if usable else "no_executor_available"
        connection.execute(
            """INSERT INTO homelab_runs
               (id, application, request_id, request_hash, goal, request, executor,
                configuration_hash, predecessors, status, status_reason, finished_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s, %s,
                       CASE WHEN %s THEN clock_timestamp() END)""",
            (
                run_id,
                application,
                body.request_id,
                digest,
                body.work.goal,
                Jsonb(request),
                Jsonb(executor.selection() if executor else {}),
                executor.fingerprint() if executor else hashlib.sha256(b"{}").hexdigest(),
                [p["id"] for p in predecessors],
                status,
                reason,
                status != "queued",
            ),
        )
        # The host's task protocol has no optional check; true is the neutral check.
        # An empty allowed list means the sandbox's unrestricted default.
        task_id = connection.execute(
            """INSERT INTO homelab_tasks
               (slice, repository, branch, base_commit, position, depends_on, title, goal,
                allowed_files, check_command, pinned_paths, priority,
                eval_set, eval_case, eval_configuration, status, reason, finished_at)
               VALUES (%s, %s, %s, %s, 1, %s::bigint[], %s, '', %s::text[], %s,
                       %s::text[], %s, %s, %s, %s, %s, %s,
                       CASE WHEN %s THEN clock_timestamp() END) RETURNING id""",
            (
                f"run:{run_id}",
                body.repository,
                body.branch or default,
                body.base_commit,
                dependencies,
                f"Run {body.request_id}",
                body.work.allowed_files or [],
                body.work.check_command or "true",
                body.work.pinned_paths,
                body.priority,
                body.eval.set if body.eval else None,
                body.eval.case if body.eval else None,
                executor.configuration.removeprefix("pi/")
                if body.eval and executor and executor.configuration
                else None,
                "queued" if status == "queued" else "failed",
                reason,
                status != "queued",
            ),
        ).fetchone()[0]
        connection.execute("UPDATE homelab_runs SET task_id = %s WHERE id = %s", (task_id, run_id))
        if status == "queued" and all(p["status"] == "done" for p in predecessors):
            if is_harness(request):
                from homelab.tasks.slices import enqueue

                enqueue(connection, task_id, body.repository, body.priority)
            else:
                configure_job(connection=connection, priority=body.priority).defer(task_id=task_id)
        return row(connection, application, run_id), True


def cancel(connection, application: str, run_id: UUID):
    with connection.transaction():
        lock(connection)
        record = row(connection, application, run_id)
        if record is None:
            raise RunError(404, "run_not_found")
        if record["status"] == "running":
            # Today's host protocol has no interrupt operation. Never report a live
            # writer as cancelled while it could still push.
            raise RunError(409, "not_resumable")
        if record["status_reason"] == "closed_by_client":
            return record
        fresh_resume = (
            record["session_id"] is not None
            and record["work_id"] is None
            and record["status"] in {"done", "escalated", "question", "waiting"}
        )
        if record["status"] not in ACTIVE:
            if not record["resumable"] and not fresh_resume:
                return record
        closed = record["status"] in {"done", "question", "escalated", "waiting"} and (
            record["status_reason"] != "usage_limit"
        )
        cancelled = connection.execute(
            """WITH RECURSIVE descendants AS (
                   SELECT id FROM homelab_runs WHERE id = %s
                   UNION SELECT r.id FROM homelab_runs r JOIN descendants d
                       ON d.id = ANY(r.predecessors)
               )
               UPDATE homelab_runs SET status = CASE WHEN id = %s AND %s THEN status
                                                         ELSE 'cancelled' END,
                   status_reason = CASE WHEN id = %s AND %s THEN 'closed_by_client'
                                        WHEN id = %s THEN 'cancelled_by_client'
                                        ELSE 'predecessor' END,
                   finished_at = CASE WHEN id = %s AND %s THEN finished_at
                                      ELSE clock_timestamp() END, resumable = false
               WHERE id IN (SELECT id FROM descendants)
                 AND (status = 'queued' OR
                      (id = %s AND (resumable OR %s) AND status <> 'running') OR
                      (id = %s AND status = 'waiting' AND status_reason = 'usage_limit'))
               RETURNING task_id""",
            (
                run_id,
                run_id,
                closed,
                run_id,
                closed,
                run_id,
                run_id,
                closed,
                run_id,
                fresh_resume,
                run_id,
            ),
        ).fetchall()
        # A scheduled job would hold its repository's lock until its time comes. A ticket job
        # being claimed is skipped: that claim waits for this transaction, then drops the job.
        jobs = connection.execute(
            """SELECT id FROM procrastinate_jobs
               WHERE status = 'todo' AND (args->>'task_id')::bigint = ANY(%s)
               FOR UPDATE SKIP LOCKED""",
            ([task_id for (task_id,) in cancelled],),
        ).fetchall()
        for (job_id,) in jobs:
            connection.execute("SELECT procrastinate_cancel_job_v1(%s, false, false)", (job_id,))
        connection.execute(
            """UPDATE homelab_tasks t SET status = 'failed', reason = r.status_reason,
                   updated_at = clock_timestamp(), finished_at = clock_timestamp()
               FROM homelab_runs r WHERE t.id = r.task_id AND r.status = 'cancelled'
                   AND r.application = %s AND t.status = 'queued'""",
            (application,),
        )
        return row(connection, application, run_id)


def claimed_goal(connection, task_id: int) -> str | None:
    record = connection.execute(
        "SELECT goal, request FROM homelab_runs WHERE task_id = %s", (task_id,)
    ).fetchone()
    if record is None:
        return None
    goal, request = record
    if request["assets"]:
        goal += "\n\nSupplied assets (JSON):\n" + json.dumps(request["assets"], ensure_ascii=False)
    return goal


def complete(connection, saved, result, session, commits, metrics):
    """Commit the whole-run outcome and its delivery check detail together."""
    from homelab.tasks import slices

    with connection.transaction():
        slices.complete(connection, saved, result, session, commits, metrics)
        connection.execute(
            "UPDATE homelab_runs SET status_detail = %s WHERE id = %s",
            (
                result.get("status_detail")
                if result.get("status_reason") == "push_refused"
                else None,
                saved["id"],
            ),
        )
