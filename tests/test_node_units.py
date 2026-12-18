import os
import re
import shlex
import subprocess
from configparser import ConfigParser
from pathlib import Path

import pytest

UNITS = Path(__file__).resolve().parents[1] / "node/etc/systemd/system"
ROOT = UNITS.parents[3]
NODE_FILES = sorted(
    path
    for path in (ROOT / "node").rglob("*")
    if path.is_file() and "__pycache__" not in path.parts
)
NOTIFIER = UNITS.parents[2] / "usr/local/sbin/homelab-notify.sh"
ALERT_UNITS = {
    "bot": "homelab-telegram-bot.service",
    "watchdog": "homelab-watchdog.service",
    "homelab": "homelab.service",
    "dump": "homelab-dump.service",
    "deployer": "homelab-deployer.service",
    "health": "homelab-health.service",
    "offsite": "homelab-offsite.service",
    "drift": "homelab-drift.service",
}


def host_modes() -> dict[str, tuple[int, int | None]]:
    rows = re.findall(
        r"^\| `(node/[^`]+/)` \| `(0[0-7]{3})` \| (`0[0-7]{3}`|—) \|$",
        (ROOT / "AGENTS.md").read_text() + "\n" + host_install_docs(),
        re.M,
    )
    return {
        directory: (int(directory_mode, 8), None if mode == "—" else int(mode.strip("`"), 8))
        for directory, directory_mode, mode in rows
    }


def rebuild_section() -> str:
    return (
        (ROOT / "docs/operations.md")
        .read_text()
        .split("## Rebuilding the node\n", 1)[1]
        .split("\n## ", 1)[0]
    )


def host_install_docs() -> str:
    # The deployer task reserves operations.md for a concurrent slice.
    return rebuild_section() + "\n" + (ROOT / "docs/deployer.md").read_text()


@pytest.mark.parametrize("path", NODE_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_every_host_file_has_documented_directory_and_file_modes(path: Path):
    directory = f"{path.parent.relative_to(ROOT)}/"
    directory_mode, file_mode = host_modes()[directory]
    assert directory_mode & 0o700 == 0o700
    assert file_mode is not None
    assert file_mode & 0o022 == 0


def test_rebuild_installs_every_host_file_at_its_mirrored_path_with_documented_mode():
    installed = {}
    for line in host_install_docs().splitlines():
        args = shlex.split(line.strip()) if line.strip().startswith("sudo install -m ") else []
        if not args or not any(source.startswith("node/") for source in args[8:-1]):
            continue
        assert args[4:8] == ["-o", "root", "-g", "root"]
        mode = int(args[3], 8)
        destination = args[-1]
        for source in args[8:-1]:
            if not source.startswith("node/"):
                continue
            matches = sorted(ROOT.glob(source))
            assert matches, f"runbook source does not exist: {source}"
            for path in matches:
                relative = str(path.relative_to(ROOT))
                target = destination + path.name if destination.endswith("/") else destination
                assert target == "/" + relative.removeprefix("node/")
                expected_mode = host_modes()[f"{path.parent.relative_to(ROOT)}/"][1]
                assert mode == expected_mode
                # The deployer guide repeats shared notifier/units installation for
                # its standalone install; duplicated commands must agree on the mode.
                if relative in installed:
                    assert installed[relative] == mode
                installed[relative] = mode
    # crypttab/fstab are merged entries; overwriting either host table loses OS entries.
    tables = {"node/etc/crypttab", "node/etc/fstab"}
    assert not tables.intersection(installed)
    assert set(installed) == {str(path.relative_to(ROOT)) for path in NODE_FILES} - tables
    for table in tables:
        assert f"cat {table} >>" in rebuild_section()


def test_rebuild_enables_every_installable_recorded_unit_and_no_trigger_only_unit():
    commands = re.findall(r"^\s*sudo systemctl enable (.+)$", host_install_docs(), re.M)
    enabled = {
        arg for command in commands for arg in shlex.split(command) if not arg.startswith("-")
    }
    for path in UNITS.iterdir():
        if not path.is_file():
            continue
        unit = ConfigParser(interpolation=None, strict=False)
        unit.read(path)
        if unit.get("Install", "WantedBy", fallback=""):
            assert path.name in enabled
        else:
            assert path.name not in enabled


def test_no_unit_runs_git():
    for path in sorted(path for path in UNITS.rglob("*") if path.is_file()):
        active_lines = (
            line for line in path.read_text().splitlines() if not line.lstrip().startswith("#")
        )
        assert not re.search(r"\bgit\b", "\n".join(active_lines)), path.relative_to(ROOT)


def test_firewall_restricts_both_physical_interfaces_for_ipv4_and_ipv6():
    for name in ["after.rules", "after6.rules"]:
        rules = (ROOT / "node/etc/ufw" / name).read_text()
        assert ":DOCKER-USER - [0:0]" in rules
        assert "-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN" in rules
        assert "-A DOCKER-USER -i tailscale0 -j RETURN" in rules
        for interface in ["wlp1s0", "eno1"]:
            assert f"-A DOCKER-USER -i {interface} -j DROP" in rules


def test_ssh_admits_only_admin_agent_and_restricted_dictation_backup():
    config = (ROOT / "node/etc/ssh/sshd_config.d/10-homelab-hardening.conf").read_text()
    lines = [
        line.strip() for line in config.splitlines() if line.strip() and not line.startswith("#")
    ]
    assert [line.split()[1:] for line in lines if line.lower().startswith("allowusers ")] == [
        ["aleix", "homelab-agent", "dictation-backup"]
    ]
    match = lines.index("Match User dictation-backup")
    assert lines[match + 1 :] == [
        "AllowTcpForwarding no",
        "AllowAgentForwarding no",
        "AllowStreamLocalForwarding no",
        "PermitTTY no",
        "X11Forwarding no",
        "PermitTunnel no",
        "ForceCommand /usr/bin/rrsync -wo /srv/homelab/voice-data/originals/dictation",
    ]


def test_notifier_has_exactly_current_alert_aliases():
    aliases = dict(re.findall(r'^\s*(\S+)\)\s+unit="([^"]+)"\s*;;', NOTIFIER.read_text(), re.M))
    assert aliases == ALERT_UNITS


@pytest.mark.parametrize("alias", [*ALERT_UNITS, "model-helper", "workbench", "harness", "unknown"])
def test_notifier_accepts_only_current_alert_aliases(alias: str, tmp_path: Path):
    journal_unit = tmp_path / "journal-unit"
    journalctl = tmp_path / "journalctl"
    journalctl.write_text('#!/bin/sh\nprintf "%s" "$2" > "$JOURNAL_UNIT_FILE"\n')
    journalctl.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "JOURNAL_UNIT_FILE": str(journal_unit),
    }
    env.pop("CREDENTIALS_DIRECTORY", None)
    result = subprocess.run(
        ["bash", str(NOTIFIER), "--alert", alias],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    if alias in ALERT_UNITS:
        assert journal_unit.read_text() == ALERT_UNITS[alias]
        assert "CREDENTIALS_DIRECTORY is not set" in result.stderr
        assert "unknown alert alias" not in result.stderr
    else:
        assert not journal_unit.exists()
        expected = (
            f"unknown alert alias: '{alias}' "
            "(expected bot, watchdog, homelab, dump, deployer, health, offsite or drift)"
        )
        assert expected in result.stderr


@pytest.mark.parametrize("path", sorted(path for path in UNITS.iterdir() if path.is_file()))
def test_units_wanted_by_data_target_follow_volume_contract(path: Path):
    unit = ConfigParser(interpolation=None, strict=False)
    unit.optionxform = str
    unit.read([path, *sorted(path.parent.glob(f"{path.name}.d/*.conf"))])
    if "homelab-data.target" not in unit.get("Install", "WantedBy", fallback="").split():
        return

    assert unit.get("Unit", "ConditionPathIsMountPoint") == "/srv/homelab"
    assert "homelab-data.target" in unit.get("Unit", "After").split()
    assert "homelab-data.target" in unit.get("Unit", "PartOf").split()
    requires = unit.get("Unit", "Requires", fallback="").split()
    assert "homelab-data.target" not in requires
    assert "srv-homelab.mount" not in requires
    for section, directive in [
        ("Unit", "RequiresMountsFor"),
        ("Service", "WorkingDirectory"),
        ("Service", "RootDirectory"),
        ("Service", "StateDirectory"),
    ]:
        for value in unit.get(section, directive, fallback="").split():
            directory = value.lstrip("-+").split(":", 1)[0].rstrip("/")
            assert directory != "/srv/homelab"
            assert not directory.startswith("/srv/homelab/")


def test_database_dump_units():
    service = ConfigParser(interpolation=None)
    service.read(UNITS / "homelab-dump.service")
    assert service.get("Unit", "OnFailure") == "homelab-notify@dump.service"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-dump"
    timer = ConfigParser(interpolation=None)
    timer.read(UNITS / "homelab-dump.timer")
    assert timer.get("Timer", "OnCalendar") == "daily"
    assert timer.getboolean("Timer", "Persistent")
    assert timer.get("Timer", "Unit") == "homelab-dump.service"


def test_deployer_units_keep_socket_authorization_and_private_state():
    socket_unit = ConfigParser(interpolation=None)
    socket_unit.read(UNITS / "homelab-deployer.socket")
    assert socket_unit.get("Socket", "ListenStream") == "/run/homelab-deployer.sock"
    assert socket_unit.get("Socket", "SocketUser") == "root"
    assert socket_unit.get("Socket", "SocketGroup") == "homelab-deploy"
    assert socket_unit.get("Socket", "SocketMode") == "0660"
    service = ConfigParser(interpolation=None)
    service.read(UNITS / "homelab-deployer.service")
    assert service.get("Unit", "OnFailure") == "homelab-notify@deployer.service"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-deployer"
    assert service.get("Service", "StateDirectoryMode") == "0700"
    assert service.get("Service", "ProtectSystem") == "strict"
    assert service.get("Service", "ReadWritePaths") == "/var/lib/homelab-deployer"


def test_health_check_units_read_docker_and_alert_on_their_own_failure():
    service = ConfigParser(interpolation=None, strict=False)
    service.optionxform = str
    service.read(UNITS / "homelab-health.service")
    assert service.get("Unit", "OnFailure") == "homelab-notify@health.service"
    assert service.get("Service", "Type") == "oneshot"
    assert service.get("Service", "User") == "root"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-health"
    assert service.get("Service", "LoadCredentialEncrypted") == (
        "bot-token:/etc/homelab-telegram-bot/token.cred"
    )
    assert service.get("Service", "StateDirectory") == "homelab-health"
    assert service.get("Service", "StateDirectoryMode") == "0700"
    assert service.get("Service", "NoNewPrivileges") == "yes"
    assert service.get("Service", "ProtectSystem") == "strict"
    assert service.get("Service", "PrivateTmp") == "yes"
    assert service.get("Service", "CapabilityBoundingSet") == "CAP_DAC_READ_SEARCH"
    assert not service.has_option("Service", "ReadWritePaths")
    assert service.get("Service", "RestrictAddressFamilies") == "AF_UNIX AF_INET AF_INET6"
    assert not service.has_section("Install")
    timer = ConfigParser(interpolation=None)
    timer.read(UNITS / "homelab-health.timer")
    assert timer.get("Timer", "OnBootSec") == "5min"
    assert timer.get("Timer", "OnUnitActiveSec") == "10min"
    assert timer.get("Timer", "Unit") == "homelab-health.service"
    assert timer.get("Install", "WantedBy") == "timers.target"


def test_offsite_units_stream_with_private_state_and_read_only_inputs():
    service = ConfigParser(interpolation=None, strict=False)
    service.read(UNITS / "homelab-offsite.service")
    assert service.get("Unit", "OnFailure") == "homelab-notify@offsite.service"
    assert "network-online.target" in service.get("Unit", "After").split()
    assert "homelab-dump.service" in service.get("Unit", "After").split()
    assert service.get("Unit", "Wants") == "network-online.target"
    assert not service.has_option("Unit", "ConditionPathIsMountPoint")
    assert service.get("Service", "Type") == "oneshot"
    assert service.get("Service", "User") == "root"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-copy offsite"
    assert service.get("Service", "StateDirectory") == "homelab-copy"
    assert service.get("Service", "StateDirectoryMode") == "0700"
    assert service.get("Service", "ReadWritePaths") == "/var/lib/homelab-copy"
    assert service.get("Service", "ReadOnlyPaths") == "/etc/homelab-copy /srv/homelab"
    assert not service.has_option("Service", "Environment")
    assert not service.has_option("Service", "LoadCredentialEncrypted")
    health = ConfigParser(interpolation=None, strict=False)
    health.read(UNITS / "homelab-health.service")
    for key in [
        "UMask",
        "NoNewPrivileges",
        "AmbientCapabilities",
        "ProtectSystem",
        "ProtectHome",
        "PrivateTmp",
        "PrivateDevices",
        "ProtectProc",
        "ProtectKernelTunables",
        "ProtectKernelModules",
        "ProtectKernelLogs",
        "ProtectControlGroups",
        "ProtectClock",
        "ProtectHostname",
        "RestrictNamespaces",
        "RestrictRealtime",
        "LockPersonality",
        "MemoryDenyWriteExecute",
        "RestrictAddressFamilies",
        "SystemCallArchitectures",
        "SystemCallFilter",
        "SystemCallErrorNumber",
    ]:
        assert service.get("Service", key) == health.get("Service", key)
    assert not service.has_option("Service", "RestrictSUIDSGID")
    # Originals and the bot inbox can belong to unprivileged application users.
    assert service.get("Service", "CapabilityBoundingSet") == "CAP_DAC_READ_SEARCH"
    assert not service.has_section("Install")
    timer = ConfigParser(interpolation=None)
    timer.read(UNITS / "homelab-offsite.timer")
    assert timer.get("Timer", "OnCalendar") == "*-*-* 01:00:00 UTC"
    assert timer.getboolean("Timer", "Persistent")
    assert timer.get("Timer", "Unit") == "homelab-offsite.service"
    assert timer.get("Install", "WantedBy") == "timers.target"


def test_drift_units():
    service = ConfigParser(interpolation=None, strict=False)
    service.read(UNITS / "homelab-drift.service")
    assert service.get("Unit", "OnFailure") == "homelab-notify@drift.service"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-drift"
    assert service.get("Service", "StateDirectory") == "homelab-drift"
    assert service.get("Service", "CapabilityBoundingSet") == "CAP_DAC_READ_SEARCH"
    assert service.get("Service", "RestrictAddressFamilies") == "AF_INET AF_INET6"
    timer = ConfigParser(interpolation=None)
    timer.read(UNITS / "homelab-drift.timer")
    assert timer.get("Timer", "OnBootSec") == "10min"
    assert timer.get("Timer", "OnUnitActiveSec") == "1h"
    assert timer.get("Timer", "Unit") == "homelab-drift.service"


def test_netwatch_units_repair_locally_with_no_capabilities_or_ip_sockets():
    service = ConfigParser(interpolation=None, strict=False)
    service.read(UNITS / "homelab-netwatch.service")
    assert service.get("Service", "Type") == "oneshot"
    assert service.get("Service", "User") == "root"
    assert service.get("Service", "ExecStart") == "/usr/local/sbin/homelab-netwatch"
    assert service.get("Service", "StateDirectory") == "homelab-netwatch"
    assert service.get("Service", "StateDirectoryMode") == "0700"
    assert service.get("Service", "TimeoutStartSec") == "120"
    assert service.get("Service", "CapabilityBoundingSet") == ""
    assert service.get("Service", "RestrictAddressFamilies") == "AF_UNIX AF_NETLINK"
    assert not service.has_option("Service", "LoadCredentialEncrypted")
    assert not service.has_option("Unit", "OnFailure")
    assert not service.has_option("Unit", "ConditionPathIsMountPoint")
    assert not service.has_section("Install")
    health = ConfigParser(interpolation=None, strict=False)
    health.read(UNITS / "homelab-health.service")
    for key in [
        "UMask",
        "NoNewPrivileges",
        "AmbientCapabilities",
        "ProtectSystem",
        "ProtectHome",
        "PrivateTmp",
        "PrivateDevices",
        "ProtectProc",
        "ProtectKernelTunables",
        "ProtectKernelModules",
        "ProtectKernelLogs",
        "ProtectControlGroups",
        "ProtectClock",
        "ProtectHostname",
        "RestrictNamespaces",
        "RestrictRealtime",
        "RestrictSUIDSGID",
        "LockPersonality",
        "MemoryDenyWriteExecute",
        "SystemCallArchitectures",
        "SystemCallFilter",
        "SystemCallErrorNumber",
    ]:
        assert service.get("Service", key) == health.get("Service", key)
    timer = ConfigParser(interpolation=None)
    timer.read(UNITS / "homelab-netwatch.timer")
    assert timer.get("Timer", "OnBootSec") == "5min"
    assert timer.get("Timer", "OnUnitActiveSec") == "1min"
    assert timer.get("Timer", "AccuracySec") == "1s"
    assert timer.get("Timer", "Unit") == "homelab-netwatch.service"
    assert timer.get("Install", "WantedBy") == "timers.target"
