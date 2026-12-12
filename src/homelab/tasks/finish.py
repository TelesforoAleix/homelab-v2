"""Record what `runs` did; also `python -m homelab.tasks.finish`, one JSON event on stdin.

Every event can be sent twice: the runner repeats one when the store does not answer, and the
first may have landed. A refused event exits 1 and names a field, never its content.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import psycopg
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from homelab.settings import get_settings
from homelab.tasks.executors import Executor
from homelab.tasks.runs import lock_task
from homelab.tasks.store import PushDetail, Refused
from homelab.tasks.submit import Strict

Count = Annotated[int, Field(ge=0)]


class BeginAttempt(Strict):
    event: Literal["begin_attempt"]
    task_id: int
    number: int = Field(ge=1)
    route: dict[str, Any]
    executor: Executor | None = None


class Review(Strict):
    """One review of an attempt's change; it becomes one `review` trace."""

    result: Literal["pass", "fix", "failed"]
    steps: Count = 0
    fresh_tokens: Count = 0
    cached_tokens: Count = 0
    output_tokens: Count = 0
    seconds: float = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)


class EndAttempt(Strict):
    event: Literal["end_attempt"]
    task_id: int
    number: int = Field(ge=1)
    route: dict[str, Any]
    status: Literal["done", "failed"]
    reason: str | None = None
    run_id: str | None = None
    check_exit_code: int | None = None
    configuration_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    steps: Count = 0
    fresh_tokens: Count = 0
    cached_tokens: Count = 0
    output_tokens: Count = 0
    seconds: float = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    review_route: dict[str, Any] | None = None
    reviews: list[Review] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def reviews_name_their_route(self) -> EndAttempt:
        if self.reviews and self.review_route is None:
            raise ValueError("reviews need a review_route")
        return self


class CheckResult(Strict):
    exit_code: int
    tail: str = Field(max_length=16 * 1024)


class EndTask(Strict):
    event: Literal["end_task"]
    task_id: int
    job_id: int
    status: Literal["done", "escalated", "failed"]
    reason: str | None = None
    status_detail: PushDetail | None = None
    commits: list[Annotated[str, Field(pattern=r"^[0-9a-f]{40,64}$")]] = Field(default_factory=list)
    check: CheckResult | None = None


class DeferUsage(Strict):
    event: Literal["defer_usage"]
    task_id: int
    job_id: int
    reset: float = Field(gt=0, allow_inf_nan=False)


Event = Annotated[BeginAttempt | EndAttempt | EndTask | DeferUsage, Field(discriminator="event")]
EVENT: TypeAdapter[BeginAttempt | EndAttempt | EndTask | DeferUsage] = TypeAdapter(Event)


def parse(raw: bytes) -> BeginAttempt | EndAttempt | EndTask | DeferUsage:
    try:
        return EVENT.validate_json(raw)
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False, include_context=False)[0]
        where = ".".join(str(part) for part in first["loc"]) or "event"
        raise Refused(f"{where}: {first['msg']}") from None


def begin_attempt(connection: Any, event: BeginAttempt) -> None:
    inserted = connection.execute(
        """INSERT INTO homelab_task_attempts (task_id, number, role, route)
           VALUES (%s, %s, 'worker', %s::jsonb) ON CONFLICT DO NOTHING""",
        (event.task_id, event.number, json.dumps(event.route)),
    )
    if inserted.rowcount and event.executor is not None:
        connection.execute(
            """UPDATE homelab_runs SET executor = %s::jsonb, configuration_hash = %s,
                   resume_at = NULL, resumable = false WHERE task_id = %s""",
            (json.dumps(event.executor.selection()), event.executor.fingerprint(), event.task_id),
        )


def end_attempt(connection: Any, event: EndAttempt) -> None:
    """Close the attempt and write its `lead` trace and one `review` trace per review.

    The traces ride on the close that changed a row, so a repeated event writes nothing twice.
    Cost is what the proxy billed; it stays empty when the runner could not measure all of it.
    """
    with connection.transaction():
        closed = connection.execute(
            """UPDATE homelab_task_attempts
               SET status = %s, reason = %s, run_id = %s, check_exit_code = %s,
                   configuration_hash = %s, ended_at = now()
               WHERE task_id = %s AND number = %s AND status = 'running'""",
            (
                event.status,
                event.reason,
                event.run_id,
                event.check_exit_code,
                event.configuration_hash,
                event.task_id,
                event.number,
            ),
        ).rowcount
        if closed:
            connection.execute(
                """INSERT INTO homelab_task_traces
                   (task_id, attempt, role, route, kind, steps, fresh_tokens, cached_tokens,
                    output_tokens, seconds, cost_usd, result)
                   VALUES (%s, %s, 'worker', %s::jsonb, 'lead', %s, %s, %s, %s, %s, %s, %s)""",
                (
                    event.task_id,
                    event.number,
                    json.dumps(event.route),
                    event.steps,
                    event.fresh_tokens,
                    event.cached_tokens,
                    event.output_tokens,
                    event.seconds,
                    event.cost_usd,
                    event.reason or event.status,
                ),
            )
            for review in event.reviews:
                connection.execute(
                    """INSERT INTO homelab_task_traces
                       (task_id, attempt, role, route, kind, steps, fresh_tokens, cached_tokens,
                        output_tokens, seconds, cost_usd, result)
                       VALUES (%s, %s, 'ticket-reviewer', %s::jsonb, 'review', %s, %s, %s, %s, %s,
                               %s, %s)""",
                    (
                        event.task_id,
                        event.number,
                        json.dumps(event.review_route),
                        review.steps,
                        review.fresh_tokens,
                        review.cached_tokens,
                        review.output_tokens,
                        review.seconds,
                        review.cost_usd,
                        review.result,
                    ),
                )


def end_task(connection: Any, event: EndTask) -> list[int]:
    """Close the task and its job; a `done` task frees the dependents with nothing else unmet.

    The update waits for any submission holding a share lock on this row, so the select after it
    sees every task that submission wrote. Dependents of any other end simply get no job.
    """
    released = []
    with connection.transaction():
        closed = connection.execute(
            """UPDATE homelab_tasks
               SET status = %s, reason = %s, finished_at = now(), updated_at = now()
               WHERE id = %s AND status = 'running'""",
            (event.status, event.reason, event.task_id),
        ).rowcount
        if not closed:
            return released
        if event.status_detail is not None:
            connection.execute(
                """UPDATE homelab_runs SET status_detail = %s
                   WHERE task_id = %s AND status_reason = 'push_refused'""",
                (event.status_detail, event.task_id),
            )
        if event.check is not None:
            connection.execute(
                """UPDATE homelab_runs SET request = jsonb_set(request, '{check}', %s::jsonb)
                   WHERE task_id = %s AND request->>'role' = 'check'""",
                (event.check.model_dump_json(), event.task_id),
            )
        if event.status == "done" and event.reason is None and event.commits:
            connection.execute(
                """UPDATE homelab_runs SET commits = ARRAY(
                    SELECT sha FROM unnest(commits || %s::text[])
                    WITH ORDINALITY AS pushed(sha, pos)
                    GROUP BY sha ORDER BY min(pos)) WHERE task_id = %s""",
                (event.commits, event.task_id),
            )
        connection.execute(
            "SELECT procrastinate_finish_job_v1(%s, %s::procrastinate_job_status, false)",
            (event.job_id, "succeeded" if event.status == "done" else "failed"),
        )
        if event.status != "done":
            return released
        rows = connection.execute(
            """SELECT task.id, task.priority FROM homelab_tasks task
               WHERE task.status = 'queued' AND %s = ANY(task.depends_on)
                 AND NOT EXISTS (SELECT 1 FROM homelab_tasks dependency
                                 WHERE dependency.id = ANY(task.depends_on)
                                   AND dependency.status <> 'done')
               ORDER BY task.position""",
            (event.task_id,),
        ).fetchall()
        for task_id, priority in rows:
            from homelab.tasks.slices import release_task

            release_task(connection, task_id, priority)
            released.append(task_id)
    return released


def defer_usage(connection, event):
    # Keep the serial task queue: Procrastinate owns the scheduled retry, not a timer loop.
    changed = connection.execute(
        """UPDATE homelab_tasks SET status = 'queued', started_at = NULL,
               updated_at = now() WHERE id = %s AND status = 'running'""",
        (event.task_id,),
    ).rowcount
    if changed:
        connection.execute(
            "SELECT procrastinate_retry_job_v2(%s, %s, NULL, NULL, NULL)",
            (event.job_id, datetime.fromtimestamp(event.reset, UTC)),
        )
        connection.execute(
            """UPDATE homelab_runs SET status = 'waiting', status_reason = 'usage_limit',
                   resume_at = %s, finished_at = NULL, resumable = false WHERE task_id = %s""",
            (datetime.fromtimestamp(event.reset, UTC), event.task_id),
        )
    return []


def record(connection: Any, event: BeginAttempt | EndAttempt | EndTask | DeferUsage) -> list[int]:
    """Apply one event; returns the ids of the tasks it released."""
    with connection.transaction():
        lock_task(connection, event.task_id)
        if isinstance(event, DeferUsage):
            return defer_usage(connection, event)
        if isinstance(event, EndTask):
            return end_task(connection, event)
        if isinstance(event, BeginAttempt):
            begin_attempt(connection, event)
        else:
            end_attempt(connection, event)
    return []


def main() -> int:
    try:
        event = parse(sys.stdin.buffer.read())
        with psycopg.connect(get_settings().database_url) as connection:
            released = record(connection, event)
    except Refused as error:
        print(f"homelab.tasks.finish: {error}", file=sys.stderr)
        return 1
    print(json.dumps(released))
    return 0


if __name__ == "__main__":
    sys.exit(main())
