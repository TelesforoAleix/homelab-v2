import importlib.machinery
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "node/usr/local/sbin/homelab-netwatch"
ROUTES = ["ip", "-j", "-4", "route", "show", "default"]
ADDRESSES = ["ip", "-j", "-4", "addr", "show", "scope", "global"]
LINKS = ["ip", "-j", "link", "show"]
NETWORKD = ["networkctl", "list", "--json=short"]


def address(name, *, family="inet", scope="global", flags=()):
    return {
        "ifname": name,
        "flags": list(flags),
        "addr_info": [{"family": family, "scope": scope, "local": "192.0.2.1"}],
    }


@pytest.fixture
def node(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("homelab_netwatch", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    watch = importlib.util.module_from_spec(spec)
    loader.exec_module(watch)
    monkeypatch.setattr(watch, "STATE", tmp_path / "state/state.json")
    calls = []
    data = {
        "routes": [],
        "addresses": [],
        "links": [],
        "networkd": {
            "Interfaces": [
                {"Name": name, "AdministrativeState": "configured"}
                for name in ["wifi0", "wifi1", "wired0", "addressed0", "lo"]
            ]
        },
        "errors": {},
    }

    def run(args, *, timeout, capture_output, text, check):
        assert 0 < timeout <= 30
        assert capture_output and text and check
        calls.append(args)
        if tuple(args) in data["errors"]:
            raise data["errors"][tuple(args)]
        if args == ROUTES:
            value = data["routes"]
        elif args == ADDRESSES:
            value = data["addresses"]
        elif args == LINKS:
            value = data["links"]
        elif args == NETWORKD:
            assert timeout == 10
            value = data["networkd"]
        else:
            assert args[:2] == ["networkctl", "reconfigure"]
            assert timeout == 30
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, json.dumps(value), "")

    monkeypatch.setattr(watch.subprocess, "run", run)
    return watch, data, calls


def state(watch):
    return json.loads(watch.STATE.read_text())


def test_healthy_resets_count(node, capsys):
    watch, data, calls = node
    for _ in range(3):
        assert watch.main() == 0
    data.update(routes=[{"dst": "default"}], addresses=[address("wifi0")])
    assert watch.main() == 0
    assert state(watch)["unhealthy"] == 0
    assert calls[-2:] == [ROUTES, ADDRESSES]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("missing", ["route", "address", "loopback", "ipv6", "link_local"])
def test_health_requires_both_route_and_non_loopback_global_ipv4(node, missing):
    watch, data, _ = node
    data.update(routes=[{"dst": "default"}], addresses=[address("wifi0")])
    if missing == "route":
        data["routes"] = []
    elif missing == "address":
        data["addresses"] = []
    elif missing == "loopback":
        data["addresses"] = [address("lo", flags=["LOOPBACK"])]
    elif missing == "ipv6":
        data["addresses"] = [address("wifi0", family="inet6")]
    else:
        data["addresses"] = [address("wifi0", scope="link")]
    assert watch.main() == 0
    assert state(watch)["unhealthy"] == 1


def test_fifth_check_repairs_only_carrier_links_without_address(node, capsys):
    watch, data, calls = node
    data["links"] = [
        {"ifname": "wifi0", "flags": ["UP", "LOWER_UP"]},
        {"ifname": "wifi1", "flags": ["UP", "LOWER_UP"]},
        {"ifname": "wired0", "flags": ["UP"]},
        {"ifname": "addressed0", "flags": ["LOWER_UP"]},
        {"ifname": "lo", "flags": ["LOOPBACK", "LOWER_UP"]},
    ]
    data["addresses"] = [address("addressed0")]
    for count in range(1, 5):
        assert watch.main() == 0
        assert state(watch)["unhealthy"] == count
    assert all(call[0] == "ip" for call in calls)
    assert LINKS not in calls
    assert watch.main() == 0
    assert [call for call in calls if call[:2] == ["networkctl", "reconfigure"]] == [
        ["networkctl", "reconfigure", "wifi0"],
        ["networkctl", "reconfigure", "wifi1"],
    ]
    assert state(watch)["unhealthy"] == 0
    assert capsys.readouterr().out.splitlines() == [
        "homelab-netwatch: no address for 5 min; reconfigured wifi0",
        "homelab-netwatch: no address for 5 min; reconfigured wifi1",
    ]
    for _ in range(4):
        assert watch.main() == 0
    assert sum(call[:2] == ["networkctl", "reconfigure"] for call in calls) == 2


@pytest.mark.parametrize("managed_state", ["configured", "configuring"])
def test_only_networkd_managed_wifi_repaired_among_many_unmanaged_veths(
    node, capsys, managed_state
):
    watch, data, calls = node
    names = [f"veth{index}" for index in range(45)]
    data["links"] = [{"ifname": name, "flags": ["UP", "LOWER_UP"]} for name in [*names, "wifi0"]]
    data["networkd"] = {
        "Interfaces": [
            *[{"Name": name, "AdministrativeState": "unmanaged"} for name in names],
            {"Name": "wifi0", "AdministrativeState": managed_state},
        ]
    }
    for _ in range(5):
        assert watch.main() == 0
    assert [call for call in calls if call[:2] == ["networkctl", "reconfigure"]] == [
        ["networkctl", "reconfigure", "wifi0"]
    ]
    assert calls.count(NETWORKD) == 1
    assert state(watch) == {"unhealthy": 0, "reconfigured": ["wifi0"]}
    assert capsys.readouterr().out == "homelab-netwatch: no address for 5 min; reconfigured wifi0\n"


@pytest.mark.parametrize(
    "entry", [None, {"Name": "wifi0"}, {"Name": "wifi0", "AdministrativeState": None}]
)
def test_link_without_networkd_management_state_is_not_repaired(node, entry):
    watch, data, calls = node
    data["links"] = [{"ifname": "wifi0", "flags": ["UP", "LOWER_UP"]}]
    data["networkd"] = {"Interfaces": [] if entry is None else [entry]}
    for _ in range(5):
        assert watch.main() == 0
    assert not any(call[:2] == ["networkctl", "reconfigure"] for call in calls)
    assert state(watch) == {"unhealthy": 0, "reconfigured": []}


def test_no_carrier_means_no_repair(node, capsys):
    watch, data, calls = node
    data["links"] = [{"ifname": "wired0", "flags": ["UP"]}]
    for _ in range(5):
        assert watch.main() == 0
    assert not any(call[:2] == ["networkctl", "reconfigure"] for call in calls)
    assert state(watch)["unhealthy"] == 0
    assert capsys.readouterr().out == ""


def test_recovery_logged_once_after_repair(node, capsys):
    watch, data, _ = node
    data["links"] = [{"ifname": "wifi0", "flags": ["LOWER_UP"]}]
    for _ in range(6):
        assert watch.main() == 0
    capsys.readouterr()
    data.update(routes=[{"dst": "default"}], addresses=[address("wifi0")])
    assert watch.main() == 0
    assert watch.main() == 0
    assert capsys.readouterr().out == "homelab-netwatch: address back on wifi0\n"
    assert state(watch) == {"unhealthy": 0, "reconfigured": []}


@pytest.mark.parametrize(
    "command", [ROUTES, ADDRESSES, LINKS, NETWORKD, ["networkctl", "reconfigure", "wifi0"]]
)
@pytest.mark.parametrize("error_kind", ["timeout", "exit"])
def test_command_failure_logged_without_crashing(node, capsys, command, error_kind):
    watch, data, calls = node
    data["links"] = [
        {"ifname": "wifi0", "flags": ["LOWER_UP"]},
        {"ifname": "wifi1", "flags": ["LOWER_UP"]},
    ]
    for _ in range(4):
        assert watch.main() == 0
    if error_kind == "timeout":
        error = subprocess.TimeoutExpired(command, 30, output="private output")
    else:
        error = subprocess.CalledProcessError(1, command, stderr="private output")
    data["errors"][tuple(command)] = error
    assert watch.main() == 1
    captured = capsys.readouterr()
    assert type(error).__name__ in captured.err
    assert "private output" not in captured.err
    assert "reconfigured wifi0" not in captured.out
    if command == NETWORKD:
        assert not any(call[:2] == ["networkctl", "reconfigure"] for call in calls)
        assert state(watch)["unhealthy"] == 4
    if command[:2] == ["networkctl", "reconfigure"]:
        assert calls[-1] == ["networkctl", "reconfigure", "wifi1"]
        assert state(watch)["unhealthy"] == 0


@pytest.mark.parametrize(
    "contents",
    [
        None,
        "{broken",
        "[]",
        "{}",
        '{"unhealthy": -1}',
        '{"unhealthy": "4"}',
        '{"unhealthy": 4, "reconfigured": "wifi0"}',
    ],
)
def test_missing_or_corrupt_state_starts_at_zero(node, contents):
    watch, _, _ = node
    if contents is not None:
        watch.STATE.parent.mkdir()
        watch.STATE.write_text(contents)
    assert watch.main() == 0
    assert state(watch) == {"unhealthy": 1, "reconfigured": []}


@pytest.mark.parametrize("listing", [[], {}, {"Interfaces": "invalid"}])
def test_invalid_networkd_listing_stops_repair(node, capsys, listing):
    watch, data, calls = node
    data["links"] = [{"ifname": "wifi0", "flags": ["LOWER_UP"]}]
    data["networkd"] = listing
    for _ in range(4):
        assert watch.main() == 0
    assert watch.main() == 1
    assert not any(call[:2] == ["networkctl", "reconfigure"] for call in calls)
    assert "homelab-netwatch: check failed: ValueError" in capsys.readouterr().err
    assert state(watch)["unhealthy"] == 4
