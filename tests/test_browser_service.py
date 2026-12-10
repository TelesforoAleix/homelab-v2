from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_browse_network_is_internal():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    assert compose["networks"]["browse"] == {
        "name": "homelab-browse",
        "internal": True,
        "ipam": {"config": [{"subnet": "10.253.89.0/24"}]},
    }


def test_browser_is_isolated_and_hardened():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    browser = compose["services"]["browser"]
    assert browser["image"] == (
        "mcr.microsoft.com/playwright/mcp:latest@sha256:"
        "2dfc17e08e8db54678ec965ce9ffb4100be0aa68135774d761bac9035ceb6668"
    )
    assert browser["command"] == [
        "--port",
        "8931",
        "--host",
        "0.0.0.0",
        "--allowed-hosts",
        "browser:8931",
        "--isolated",
        "--output-dir",
        "/tmp/output",
    ]
    assert browser["networks"] == ["browse"]
    assert all(
        "browse" not in service.get("networks", [])
        for name, service in compose["services"].items()
        if name != "browser"
    )
    assert "ports" not in browser
    assert browser["cap_drop"] == ["ALL"]
    assert browser["security_opt"] == ["no-new-privileges:true"]
    assert browser["read_only"] is True
    assert "/tmp" in browser["tmpfs"]
    assert browser["mem_limit"] == "2g"
    assert browser["restart"] == "unless-stopped"
    assert "volumes" not in browser
    assert browser["environment"] == {"HOME": "/tmp"}
