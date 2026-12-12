"""Real bundles are checked outside the harness copy before any push."""

import subprocess
from types import SimpleNamespace

import httpx
import pytest

from homelab.runs import delivery


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def bundle(tmp_path):
    copy = tmp_path / "copy"
    copy.mkdir()
    git(copy, "init", "-q", "-b", "slice/test")
    git(copy, "config", "user.name", "Fixture")
    git(copy, "config", "user.email", "fixture@example.invalid")
    (copy / "src").mkdir()
    (copy / "src/app").write_text("base")
    (copy / "src/pinned").write_text("pinned")
    git(copy, "add", ".")
    git(copy, "commit", "-qm", "Base")
    base = git(copy, "rev-parse", "HEAD")
    (copy / "src/app").write_text("changed")
    git(copy, "commit", "-qam", "Change")
    tip = git(copy, "rev-parse", "HEAD")
    path = tmp_path / "branch.bundle"
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    document = {
        "branch": "slice/test",
        "base_commit": base,
        "repository": "owner/repo",
        "work": {"allowed_files": ["src"], "pinned_paths": ["src/pinned"]},
    }
    return copy, path, document, tip


def test_bundle_accepts_exact_heads_and_ignores_harness_config(bundle, tmp_path):
    copy, path, document, tip = bundle
    git(copy, "config", "core.fsmonitor", "/must-not-execute")
    git(copy, "config", "include.path", "/must-not-read")
    with delivery.checked_bundle(path, document, tmp_path) as (directory, checked_tip):
        assert checked_tip == tip
        assert str(directory).startswith(str(tmp_path))
        assert "/must-not" not in (directory / "config").read_text()


@pytest.mark.parametrize("kind", ["extra_head", "different_head", "wrong_base", "corrupt"])
def test_bundle_refuses_invalid_export(bundle, tmp_path, kind):
    copy, path, document, tip = bundle
    if kind == "extra_head":
        git(copy, "branch", "extra")
        git(copy, "bundle", "create", str(path), "HEAD", "--branches")
    elif kind == "different_head":
        git(copy, "checkout", "--detach", document["base_commit"])
        git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    elif kind == "wrong_base":
        document["base_commit"] = "f" * 40
    else:
        path.write_bytes(b"not a bundle")
    with pytest.raises(delivery.Refused, match="push_refused") as error:
        with delivery.checked_bundle(path, document, tmp_path):
            pytest.fail("must not accept invalid export")
    assert (
        error.value.detail
        == {
            "extra_head": "bundle_heads",
            "different_head": "bundle_heads",
            "wrong_base": "merge_base",
            "corrupt": "git_failed",
        }[kind]
    )


@pytest.mark.parametrize(
    "allowed,pinned,accepted",
    [
        (["src"], ["src/pinned"], True),
        (["src/app"], [], True),
        (["src/ap"], [], False),
        ([], [], False),
        (None, [], True),
        (None, ["src"], False),
        (["docs"], [], False),
    ],
)
def test_bundle_diff_enforces_allowed_and_pinned(bundle, tmp_path, allowed, pinned, accepted):
    _, path, document, _ = bundle
    document["work"].update(allowed_files=allowed, pinned_paths=pinned)
    if accepted:
        with delivery.checked_bundle(path, document, tmp_path):
            pass
    else:
        with pytest.raises(delivery.Refused, match="outside_allowed_files"):
            with delivery.checked_bundle(path, document, tmp_path):
                pytest.fail("must not deliver restricted paths")


def test_deleted_and_renamed_pins_are_checked(bundle, tmp_path):
    copy, path, document, _ = bundle
    git(copy, "mv", "src/pinned", "src/renamed")
    git(copy, "commit", "-qm", "Rename pin")
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    with pytest.raises(delivery.Refused, match="outside_allowed_files"):
        with delivery.checked_bundle(path, document, tmp_path):
            pytest.fail("must not deliver renamed pin")


def github(monkeypatch, *, private=False, asked=None):
    real_client = httpx.Client

    def respond(request):
        assert request.headers["Authorization"] == "Bearer FAKE-APP-TOKEN"
        return httpx.Response(200, json={"private": private})

    def token(repository, workflows=False):
        if asked is not None:
            asked.append(workflows)
        return "FAKE-APP-TOKEN"

    monkeypatch.setattr(delivery, "GitHubApp", lambda: SimpleNamespace(token=token))
    monkeypatch.setattr(
        delivery.httpx,
        "Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr(delivery, "remote_refs", lambda r, t: ("trunk", {}))


@pytest.mark.parametrize("code", [0, 1])
def test_delivery_push_is_nonforce_and_authentication_is_environment_only(
    bundle, tmp_path, monkeypatch, code
):
    _, path, document, _ = bundle
    github(monkeypatch, private=True)
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if "push" not in command:
                return SimpleNamespace(returncode=0, stdout=b"")
            return SimpleNamespace(returncode=code, stdout=b"PRIVATE GIT RESPONSE")

        monkeypatch.setattr(delivery.subprocess, "run", run)
        if code:
            with pytest.raises(delivery.Refused, match="push_refused") as error:
                delivery.push_checked(directory, document, tip)
            assert error.value.detail == "github_rejected"
        else:
            delivery.push_checked(directory, document, tip)
        command, options = next(call for call in calls if "push" in call[0])
        assert command[-2:] == ["https://github.com/owner/repo.git", tip + ":refs/heads/slice/test"]
        assert "--force" not in command and "FAKE-APP-TOKEN" not in repr(command)
        assert options["env"]["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
        assert "credential.helper=" in command and "core.hooksPath=/dev/null" in command


def test_remote_default_is_rechecked_before_delivery(bundle, tmp_path, monkeypatch):
    _, path, document, _ = bundle
    github(monkeypatch)
    monkeypatch.setattr(delivery, "remote_refs", lambda r, t: ("slice/test", {}))
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        with pytest.raises(delivery.Refused, match="push_refused") as error:
            delivery.push_checked(directory, document, tip)
        assert error.value.detail == "default_branch"


def test_public_scan_checks_intermediate_commits_even_when_tip_is_clean(
    bundle, tmp_path, monkeypatch
):
    from homelab.runs import runner

    copy, path, document, _ = bundle
    (copy / "src/leak").write_text(runner.DENY_CANARY)
    git(copy, "add", ".")
    git(copy, "commit", "-qm", "Intermediate change")
    (copy / "src/leak").unlink()
    git(copy, "commit", "-qam", "Remove intermediate file")
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    deny = tmp_path / "deny-list"
    deny.write_text("unrelated denied term\n")
    monkeypatch.setattr(runner, "DENY_LIST", deny)
    github(monkeypatch)
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        original = delivery.git

        def refuse_push(directory, *args, **kwargs):
            if "push" in args:
                pytest.fail("an intermediate private-content hit must prevent push")
            return original(directory, *args, **kwargs)

        monkeypatch.setattr(delivery, "git", refuse_push)
        with pytest.raises(delivery.Refused, match="push_refused"):
            delivery.push_checked(directory, document, tip)


@pytest.mark.parametrize("reason", ["push_private_content: fixture:1", "push_deny_list_unreadable"])
def test_deny_failures_keep_contract_reason_without_pushing(bundle, tmp_path, monkeypatch, reason):
    _, path, document, _ = bundle
    github(monkeypatch)
    monkeypatch.setattr(delivery, "private_content_check", lambda *a, **kw: reason)
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        original = delivery.git

        def refuse_push(directory, *args, **kwargs):
            if "push" in args:
                pytest.fail("deny failures must prevent push")
            return original(directory, *args, **kwargs)

        monkeypatch.setattr(delivery, "git", refuse_push)
        with pytest.raises(delivery.Refused, match="^push_refused$") as error:
            delivery.push_checked(directory, document, tip)
        assert error.value.detail == "private_content"


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("outcome", ["pushed", "push_rejected", "push_failed"])
def test_ticket_push_returns_only_delivered_range_in_order(
    bundle, tmp_path, monkeypatch, private, outcome
):
    from homelab.runs import runner

    copy, _, document, first = bundle
    git(copy, "update-ref", "refs/remotes/origin/slice/test", document["base_commit"])
    (copy / "src/app").write_text("second change")
    git(copy, "commit", "-qam", "Second change")
    tip = git(copy, "rev-parse", "HEAD")
    deny = tmp_path / "deny-list"
    deny.write_text("unrelated term")
    monkeypatch.setattr(runner, "DENY_LIST", deny)
    monkeypatch.setattr(runner, "refuse_branch", lambda _: None)
    monkeypatch.setattr(runner, "repository_is_private", lambda _: private)
    monkeypatch.setattr(runner, "installation_token", lambda _: "FAKE-TICKET-TOKEN")
    real_run = subprocess.run
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if "push" in command:
            return SimpleNamespace(
                returncode=0 if outcome == "pushed" else 1,
                stdout="!\tbranch\t[rejected]" if outcome == "push_rejected" else "",
            )
        return real_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    result = runner.push(document, copy, tip)
    assert result == (outcome, [first, tip] if outcome == "pushed" else [])
    assert document.get("status_detail") == (None if outcome == "pushed" else "github_rejected")
    assert len([call for call in calls if "rev-list" in call and "--reverse" in call]) == 1


def test_ticket_public_scan_refuses_intermediate_private_content(bundle, tmp_path, monkeypatch):
    from homelab.runs import runner

    copy, _, document, _ = bundle
    git(copy, "update-ref", "refs/remotes/origin/slice/test", document["base_commit"])
    (copy / "src/leak").write_text(runner.DENY_CANARY)
    git(copy, "add", ".")
    git(copy, "commit", "-qm", "Intermediate change")
    (copy / "src/leak").unlink()
    git(copy, "commit", "-qam", "Remove intermediate file")
    tip = git(copy, "rev-parse", "HEAD")
    deny = tmp_path / "deny-list"
    deny.write_text("unrelated term")
    monkeypatch.setattr(runner, "DENY_LIST", deny)
    monkeypatch.setattr(runner, "refuse_branch", lambda _: None)
    monkeypatch.setattr(runner, "repository_is_private", lambda _: False)
    monkeypatch.setattr(runner, "installation_token", lambda _: pytest.fail("must not push"))
    end, commits = runner.push(document, copy, tip)
    assert end.startswith("push_private_content:")
    assert document["status_detail"] == "private_content"
    assert commits == []


@pytest.mark.parametrize("code", [0, 1])
def test_ticket_default_lookup_and_clone_authenticate_without_logging(
    tmp_path, monkeypatch, caplog, code
):
    import logging

    from homelab.runs import runner
    from tests.test_launcher import launcher as installed

    token = "FAKE-PRIVATE-READ-TOKEN"
    header = delivery.authorization(token)
    repositories = []

    def mint(repository):
        repositories.append(repository)
        return token

    monkeypatch.setattr(runner, "installation_token", mint)
    monkeypatch.setattr(runner, "RUNS", tmp_path)
    monkeypatch.setattr(runner, "WORK", tmp_path)
    monkeypatch.setattr(runner.launcher, "request", lambda _: {"ok": True})
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        assert kwargs["env"]["GIT_CONFIG_VALUE_0"] == header
        assert kwargs["env"]["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraHeader"
        assert "http.followRedirects=false" in command
        return SimpleNamespace(
            returncode=code,
            stdout=b"ref: refs/heads/trunk\tHEAD\n" + b"a" * 40 + b"\trefs/heads/trunk\n",
            stderr=b"PRIVATE GIT ERROR",
        )

    monkeypatch.setattr(subprocess, "run", run)

    def capture(request, out, err, seconds):
        assert request["env"] == {"GIT_CONFIG_VALUE_0": header}
        # Validate against the installed launcher contract; credentials stay out of its argv.
        assert installed.clone_environment(request) == request["env"]
        command = installed.clone_arguments(request)
        assert "http.followRedirects=false" in command
        commands.append(command)
        out.write_text("")
        err.write_text("PRIVATE CLONE ERROR")
        return code, "exited"

    monkeypatch.setattr(runner.launcher, "capture", capture)
    caplog.set_level(logging.DEBUG)
    task = {"id": 7, "repository": "owner/private-repo", "branch": "slice/test"}
    assert runner.default_branch(task["repository"]) == ("trunk" if code == 0 else None)
    assert runner.fresh_copy(task) == (tmp_path / "7" if code == 0 else None)
    assert repositories == [task["repository"], task["repository"]]
    for command in commands:
        assert token not in repr(command) and header not in repr(command)
        assert "https://github.com/owner/private-repo.git" in command
    assert token not in caplog.text and header not in caplog.text
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("branch", ["main", "trunk"])
def test_ticket_authenticated_default_lookup_still_refuses_protected_branches(monkeypatch, branch):
    from homelab.runs import runner

    monkeypatch.setattr(runner, "installation_token", lambda _: "FAKE-READ-TOKEN")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0,
            stdout=b"ref: refs/heads/trunk\tHEAD\n" + b"a" * 40 + b"\trefs/heads/trunk\n",
        ),
    )
    with pytest.raises(runner.Refused, match="^default_branch_refused$"):
        runner.refuse_branch({"repository": "owner/private-repo", "branch": branch})


@pytest.mark.parametrize("private", [False, True])
def test_ticket_metadata_read_is_authenticated_and_content_free(monkeypatch, caplog, private):
    from homelab.runs import runner

    token = "FAKE-PRIVATE-METADATA-TOKEN"
    monkeypatch.setattr(runner, "installation_token", lambda _: token)
    real_client = httpx.Client
    calls = []

    def respond(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer " + token
        assert token not in str(request.url)
        return httpx.Response(200, json={"private": private})

    monkeypatch.setattr(
        delivery.httpx,
        "Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(respond)),
    )
    assert runner.repository_is_private("owner/private-repo") is private
    assert len(calls) == 1
    assert token not in caplog.text


def test_ticket_configuration_fetch_uses_its_own_repository_token(tmp_path, monkeypatch, caplog):
    from homelab.runs import runner

    repositories, commands = [], []
    token = "FAKE-CONFIGURATION-READ-TOKEN"
    monkeypatch.setattr(
        runner, "installation_token", lambda repository: repositories.append(repository) or token
    )

    def run(command, **kwargs):
        commands.append(command)
        assert kwargs["env"]["GIT_CONFIG_VALUE_0"] == delivery.authorization(token)
        if "clone" in command:
            assert "http.followRedirects=false" in command
        if "rev-parse" in command:
            return SimpleNamespace(stdout=b"a" * 40 + b"\n")
        if "archive" in command:
            raise subprocess.CalledProcessError(1, command, stderr=b"PRIVATE ERROR")
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(runner.Refused, match="^configuration_snapshot_failed$"):
        runner.configuration_snapshot(tmp_path, "pi/base")
    assert repositories == ["TelesforoAleix/homelab-v2"]
    assert all(token not in repr(command) for command in commands)
    assert token not in caplog.text and "PRIVATE ERROR" not in caplog.text


def test_push_checked_unchanged_tip_returns_empty_without_remote_work(
    bundle, tmp_path, monkeypatch
):
    copy, path, document, _ = bundle
    git(copy, "reset", "--hard", document["base_commit"])
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    # An empty diff is valid even with no allowed files and the entire tree pinned.
    document["work"].update(allowed_files=[], pinned_paths=["src"])
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        assert tip == document["base_commit"]

        def forbidden(*args, **kwargs):
            pytest.fail("an unchanged tip must not authenticate, inspect the remote, scan or push")

        monkeypatch.setattr(delivery, "GitHubApp", forbidden)
        monkeypatch.setattr(delivery, "remote_refs", forbidden)
        monkeypatch.setattr(delivery, "repository_is_private", forbidden)
        monkeypatch.setattr(delivery, "private_content_check", forbidden)
        monkeypatch.setattr(delivery, "git", forbidden)
        assert delivery.push_checked(directory, document, tip) == []
    assert not directory.exists()


@pytest.mark.parametrize("history", ["one", "two", "empty", "reverted"])
def test_push_checked_reports_only_tip_after_new_commits(bundle, tmp_path, monkeypatch, history):
    copy, path, document, _ = bundle
    if history == "two":
        (copy / "src/app").write_text("second change")
        git(copy, "commit", "-qam", "Second change")
    elif history == "empty":
        git(copy, "reset", "--hard", document["base_commit"])
        git(copy, "commit", "--allow-empty", "-qm", "Empty commit")
    elif history == "reverted":
        (copy / "src/app").write_text("base")
        git(copy, "commit", "-qam", "Restore base tree")
    tip = git(copy, "rev-parse", "HEAD")
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    github(monkeypatch, private=True)
    scans, pushes = [], []
    monkeypatch.setattr(
        delivery,
        "private_content_check",
        lambda document, directory, tip, **kwargs: scans.append((tip, kwargs)) or None,
    )
    with delivery.checked_bundle(path, document, tmp_path) as (directory, checked_tip):
        original = delivery.git

        def push(directory, *args, **kwargs):
            if args[0] == "push":
                pushes.append((args, kwargs))
                return SimpleNamespace(returncode=0)
            return original(directory, *args, **kwargs)

        monkeypatch.setattr(delivery, "git", push)
        commits = delivery.push_checked(directory, document, checked_tip)
        assert scans == [(tip, {"private": True})]
        assert len(pushes) == 1
        args, kwargs = pushes[0]
        assert args == (
            "push",
            "--porcelain",
            "--no-verify",
            "--no-follow-tags",
            "--",
            "https://github.com/owner/repo.git",
            tip + ":refs/heads/slice/test",
        )
        assert kwargs == {"token": "FAKE-APP-TOKEN", "check": False}
        assert commits == [tip]


@pytest.mark.parametrize(
    ("changed", "expected"),
    [(".github/workflows/ci.yml", True), ("src/app", False), (".github/CODEOWNERS", False)],
)
def test_push_checked_asks_for_workflows_only_when_a_workflow_changes(
    bundle, tmp_path, monkeypatch, changed, expected
):
    copy, path, document, _ = bundle
    target = copy / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed again")
    git(copy, "add", ".")
    git(copy, "commit", "-qm", "Touch file")
    git(copy, "bundle", "create", str(path), "HEAD", "refs/heads/slice/test")
    document["work"]["allowed_files"] = None
    asked = []
    github(monkeypatch, private=True, asked=asked)
    monkeypatch.setattr(delivery, "private_content_check", lambda *a, **kw: None)
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        original = delivery.git

        def push(directory, *args, **kwargs):
            if args[0] == "push":
                return SimpleNamespace(returncode=0)
            return original(directory, *args, **kwargs)

        monkeypatch.setattr(delivery, "git", push)
        delivery.push_checked(directory, document, tip)
    assert asked == [expected]


@pytest.mark.parametrize("output", [b"", b"ref: refs/heads/main\tHEAD\n"])
def test_remote_refs_refusal_detail(monkeypatch, output):
    monkeypatch.setattr(delivery, "git", lambda *a, **kw: SimpleNamespace(stdout=output))
    with pytest.raises(delivery.Refused, match="^push_refused$") as error:
        delivery.remote_refs("owner/repo", "token")
    assert error.value.detail == "remote_refs"


@pytest.mark.parametrize("failure", ["exit", "os", "timeout"])
def test_git_failure_has_fixed_detail(monkeypatch, failure):
    def run(*a, **kw):
        if failure == "os":
            raise OSError("private output")
        if failure == "timeout":
            raise subprocess.TimeoutExpired("private command", 1)
        return SimpleNamespace(returncode=1, stderr=b"private output")

    monkeypatch.setattr(delivery.subprocess, "run", run)
    with pytest.raises(delivery.Refused, match="^push_refused$") as error:
        delivery.git(None, "ls-remote")
    assert error.value.detail == "git_failed"
    assert "private" not in str(error.value)


@pytest.mark.parametrize("failure", ["token", "repository", "eval"])
def test_push_read_and_eval_failures_have_fixed_details(bundle, tmp_path, monkeypatch, failure):
    from homelab.runs.app import Refused as TokenRefused

    _, path, document, _ = bundle
    github(monkeypatch, private=True)
    if failure == "token":

        def token(*a, **kw):
            raise TokenRefused("app_token_failed")

        monkeypatch.setattr(delivery, "GitHubApp", lambda: SimpleNamespace(token=token))
    elif failure == "repository":
        real_client = httpx.Client
        monkeypatch.setattr(
            delivery.httpx,
            "Client",
            lambda **kw: real_client(
                **kw,
                transport=httpx.MockTransport(lambda r: httpx.Response(403)),
            ),
        )
    else:
        document["eval"] = {"set": "fixture"}
    with delivery.checked_bundle(path, document, tmp_path) as (directory, tip):
        with pytest.raises(delivery.Refused, match="^push_refused$") as error:
            delivery.push_checked(directory, document, tip)
    assert error.value.detail == ("eval_branch" if failure == "eval" else "repository_read")


@pytest.mark.parametrize(
    "detail",
    ["eval_branch", "default_branch", "remote_refs", "merge_base", "repository_read", "git_failed"],
)
def test_ticket_refusal_checks_keep_fixed_detail(bundle, monkeypatch, detail):
    from homelab.runs import runner

    copy, _, document, tip = bundle
    git(copy, "update-ref", "refs/remotes/origin/slice/test", document["base_commit"])
    monkeypatch.setattr(runner, "refuse_branch", lambda *a: None)
    monkeypatch.setattr(runner, "private_content_check", lambda *a, **kw: None)
    if detail == "eval_branch":
        document["eval"] = {"set": "fixture"}
    elif detail in {"default_branch", "remote_refs"}:

        def refuse(*a):
            raise runner.Refused(
                "default_branch_unknown" if detail == "remote_refs" else "default_branch_refused"
            )

        monkeypatch.setattr(runner, "refuse_branch", refuse)
    elif detail == "repository_read":

        def token(*a):
            raise runner.GitHubTokenRefused("app_token_failed")

        monkeypatch.setattr(runner, "installation_token", token)
    else:
        original = delivery.git

        def fail(directory, *args, **kw):
            if detail == "merge_base" and "merge-base" in args:
                raise delivery.Refused("push_refused", detail="git_failed")
            if detail == "git_failed" and "rev-list" in args:
                raise delivery.Refused("push_refused", detail="git_failed")
            return original(directory, *args, **kw)

        monkeypatch.setattr(delivery, "git", fail)
    ended, commits = runner.push(document, copy, tip)
    assert ended.startswith("push") and commits == []
    assert document["status_detail"] == detail


def test_ticket_end_event_carries_detail_without_content(monkeypatch):
    from homelab.runs import runner

    task = {"id": 1, "job_id": 2, "slice": "fixture", "repository": "owner/repo"}
    events = []

    def work(task):
        task["status_detail"] = "private_content"
        return "escalated", "push_private_content: commit message", []

    monkeypatch.setattr(runner, "work", work)
    monkeypatch.setattr(runner, "refuse_branch", lambda *a: None)
    monkeypatch.setattr(runner, "remove_copy", lambda *a: None)
    monkeypatch.setattr(runner, "record", events.append)
    monkeypatch.setattr(runner, "notify", lambda *a: None)
    runner.run_task(task)
    assert events[0]["status_detail"] == "private_content"
