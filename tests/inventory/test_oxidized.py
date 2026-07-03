"""Tests for the Oxidized dynamic inventory script."""
import json
import os
import sys
import pytest
from unittest.mock import patch, MagicMock

sys.path.insert(
    0,
    os.path.join(os.path.dirname(__file__), "../../playbooks/network-patching/inventory"),
)
import oxidized


def test_build_inventory_groups_ios_models():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "ios"},
        {"name": "sw-02", "ip": "10.0.0.2", "model": "iosxe"},
    ]
    inv = oxidized.build_inventory(nodes)
    assert "sw-01" in inv["ios"]["hosts"]
    assert "sw-02" in inv["ios"]["hosts"]
    assert inv["_meta"]["hostvars"]["sw-01"]["ansible_host"] == "10.0.0.1"
    assert inv["_meta"]["hostvars"]["sw-02"]["ansible_host"] == "10.0.0.2"


def test_build_inventory_groups_nxos():
    nodes = [{"name": "nx-01", "ip": "10.0.1.1", "model": "nxos"}]
    inv = oxidized.build_inventory(nodes)
    assert "nx-01" in inv["nxos"]["hosts"]
    assert "nx-01" not in inv["ios"]["hosts"]
    assert "nx-01" not in inv["asa"]["hosts"]


def test_build_inventory_groups_asa():
    nodes = [{"name": "asa-01", "ip": "10.0.2.1", "model": "asa"}]
    inv = oxidized.build_inventory(nodes)
    assert "asa-01" in inv["asa"]["hosts"]
    assert "asa-01" not in inv["ios"]["hosts"]
    assert "asa-01" not in inv["nxos"]["hosts"]


def test_build_inventory_skips_firepower_and_warns(capsys):
    nodes = [{"name": "fw-01", "ip": "10.0.3.1", "model": "firepower"}]
    inv = oxidized.build_inventory(nodes)
    all_hosts = inv["ios"]["hosts"] + inv["nxos"]["hosts"] + inv["asa"]["hosts"]
    assert "fw-01" not in all_hosts
    assert "skipping" in capsys.readouterr().err


def test_build_inventory_skips_unknown_model_and_warns(capsys):
    nodes = [{"name": "unknown-01", "ip": "10.0.4.1", "model": "junos"}]
    inv = oxidized.build_inventory(nodes)
    all_hosts = inv["ios"]["hosts"] + inv["nxos"]["hosts"] + inv["asa"]["hosts"]
    assert "unknown-01" not in all_hosts
    assert "skipping" in capsys.readouterr().err


def test_build_inventory_falls_back_to_name_when_ip_none():
    nodes = [{"name": "sw-dns-01", "ip": None, "model": "ios"}]
    inv = oxidized.build_inventory(nodes)
    assert inv["_meta"]["hostvars"]["sw-dns-01"]["ansible_host"] == "sw-dns-01"


def test_build_inventory_all_children_present():
    inv = oxidized.build_inventory([])
    assert set(inv["all"]["children"]) == {"ios", "nxos", "asa"}


def test_fetch_nodes_sends_basic_auth_header():
    mock_response = MagicMock()
    mock_response.read.return_value = json.dumps(
        [{"name": "sw-01", "ip": "10.0.0.1", "model": "ios"}]
    ).encode()
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        result = oxidized.fetch_nodes("https://oxidized.example.com", "user", "pass")

    req = mock_open.call_args[0][0]
    assert req.headers.get("Authorization", "").startswith("Basic ")
    assert result[0]["name"] == "sw-01"


def test_fetch_nodes_omits_auth_header_when_no_credentials():
    mock_response = MagicMock()
    mock_response.read.return_value = json.dumps(
        [{"name": "sw-01", "ip": "10.0.0.1", "model": "ios"}]
    ).encode()
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        oxidized.fetch_nodes("https://oxidized.example.com")

    req = mock_open.call_args[0][0]
    assert "Authorization" not in req.headers


def test_build_inventory_allowlist_restricts_to_named_devices():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "ios"},
        {"name": "sw-02", "ip": "10.0.0.2", "model": "ios"},
        {"name": "nx-01", "ip": "10.0.1.1", "model": "nxos"},
    ]
    inv = oxidized.build_inventory(nodes, allowlist={"sw-01", "nx-01"})
    assert inv["ios"]["hosts"] == ["sw-01"]
    assert inv["nxos"]["hosts"] == ["nx-01"]
    assert "sw-02" not in inv["_meta"]["hostvars"]


def test_build_inventory_no_allowlist_includes_all():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "ios"},
        {"name": "sw-02", "ip": "10.0.0.2", "model": "ios"},
    ]
    inv = oxidized.build_inventory(nodes, allowlist=None)
    assert set(inv["ios"]["hosts"]) == {"sw-01", "sw-02"}
