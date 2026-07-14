"""Tests for the Oxidized -> NetBox sync script (Stage 1)."""
import json
import os
import sys
import pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../netbox-sync"))
import sync_oxidized


# --- normalize_timestamp / parse_last_backup ---

def test_normalize_timestamp_oxidized_utc_format():
    assert sync_oxidized.normalize_timestamp("2026-07-02 02:11:05 UTC") == "2026-07-02T02:11:05"


def test_normalize_timestamp_offset_format():
    assert sync_oxidized.normalize_timestamp("2026-07-02 02:11:05 +0000") == "2026-07-02T02:11:05"


def test_normalize_timestamp_unparseable_returns_none():
    assert sync_oxidized.normalize_timestamp("not a date") is None
    assert sync_oxidized.normalize_timestamp(None) is None
    assert sync_oxidized.normalize_timestamp("") is None


def test_parse_last_backup_uses_last_end_on_success():
    node = {"last": {"status": "success", "end": "2026-07-02 02:11:05 UTC"}, "mtime": "2026-06-01 00:00:00 UTC"}
    assert sync_oxidized.parse_last_backup(node) == "2026-07-02T02:11:05"


def test_parse_last_backup_falls_back_to_mtime_on_failure():
    node = {"last": {"status": "no_connection", "end": None}, "mtime": "2026-06-01 00:00:00 UTC"}
    assert sync_oxidized.parse_last_backup(node) == "2026-06-01T00:00:00"


def test_parse_last_backup_none_when_nothing_available():
    assert sync_oxidized.parse_last_backup({}) is None


# --- build_device_records ---

def test_build_device_records_maps_fields():
    nodes = [{"name": "sw-01", "ip": "10.0.0.1", "model": "ios",
              "last": {"status": "success", "end": "2026-07-02 02:11:05 UTC"}}]
    records = sync_oxidized.build_device_records(nodes)
    assert records == [{
        "name": "sw-01",
        "ip": "10.0.0.1",
        "oxidized_model": "ios",
        "role": {"name": "Switch", "slug": "switch"},
        "config_last_backup": "2026-07-02T02:11:05",
    }]


def test_build_device_records_role_mapping():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "iosxe"},
        {"name": "nx-01", "ip": "10.0.1.1", "model": "nxos"},
        {"name": "asa-01", "ip": "10.0.2.1", "model": "asa"},
    ]
    records = {r["name"]: r["role"]["slug"] for r in sync_oxidized.build_device_records(nodes)}
    assert records == {"sw-01": "switch", "nx-01": "switch", "asa-01": "firewall"}


def test_build_device_records_allowlist_enforced():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "ios"},
        {"name": "prod-sw-99", "ip": "10.9.9.9", "model": "ios"},
    ]
    records = sync_oxidized.build_device_records(nodes, allowlist={"sw-01"})
    assert [r["name"] for r in records] == ["sw-01"]


def test_build_device_records_skips_unknown_model_and_warns(capsys):
    nodes = [{"name": "fw-01", "ip": "10.0.3.1", "model": "firepower"}]
    assert sync_oxidized.build_device_records(nodes) == []
    assert "skipping" in capsys.readouterr().err


def test_build_device_records_ip_none_when_missing():
    nodes = [{"name": "sw-dns-01", "ip": None, "model": "ios"}]
    assert sync_oxidized.build_device_records(nodes)[0]["ip"] is None


# --- fetch_nodes (same contract as inventory/oxidized.py) ---

def _mock_response(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    resp.__enter__ = lambda s: s
    resp.__exit__ = MagicMock(return_value=False)
    return resp


def test_fetch_nodes_sends_basic_auth_header():
    with patch("urllib.request.urlopen", return_value=_mock_response([{"name": "sw-01"}])) as mock_open:
        result = sync_oxidized.fetch_nodes("https://oxidized.example.com", "user", "pass")
    req = mock_open.call_args[0][0]
    assert req.headers.get("Authorization", "").startswith("Basic ")
    assert result[0]["name"] == "sw-01"


def test_fetch_nodes_omits_auth_header_when_no_credentials():
    with patch("urllib.request.urlopen", return_value=_mock_response([])) as mock_open:
        sync_oxidized.fetch_nodes("https://oxidized.example.com")
    assert "Authorization" not in mock_open.call_args[0][0].headers
