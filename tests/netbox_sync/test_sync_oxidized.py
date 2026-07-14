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


# --- NetBox upsert layer (mocked pynetbox) ---

def _record(name="sw-01", ip="10.0.0.1"):
    return {"name": name, "ip": ip, "oxidized_model": "ios",
            "role": {"name": "Switch", "slug": "switch"},
            "config_last_backup": "2026-07-02T02:11:05"}


def _prereqs():
    def obj(id_):
        o = MagicMock()
        o.id = id_
        return o
    return {"site": obj(1), "device_type": obj(2),
            "roles": {"switch": obj(3), "firewall": obj(4)},
            "sync_tag": obj(10), "stale_tag": obj(11)}


def test_get_or_create_returns_existing():
    endpoint = MagicMock()
    endpoint.get.return_value = "existing"
    assert sync_oxidized.get_or_create(endpoint, name="POC", slug="poc") == "existing"
    endpoint.create.assert_not_called()


def test_get_or_create_creates_when_missing():
    endpoint = MagicMock()
    endpoint.get.return_value = None
    endpoint.create.return_value = "created"
    assert sync_oxidized.get_or_create(endpoint, name="POC", slug="poc") == "created"
    endpoint.create.assert_called_once_with(name="POC", slug="poc")


def test_ensure_prereqs_creates_custom_fields_once():
    nb = MagicMock()
    nb.extras.custom_fields.get.return_value = None
    sync_oxidized.ensure_prereqs(nb)
    created = {c.kwargs["name"] for c in nb.extras.custom_fields.create.call_args_list}
    assert created == {"oxidized_model", "config_last_backup", "os_version"}
    for c in nb.extras.custom_fields.create.call_args_list:
        assert c.kwargs["object_types"] == ["dcim.device"]


def test_upsert_device_creates_new_device_with_placeholder_type():
    nb = MagicMock()
    nb.dcim.devices.get.return_value = None
    nb.dcim.interfaces.get.return_value = MagicMock(id=50)
    nb.ipam.ip_addresses.get.return_value = MagicMock(id=60)
    sync_oxidized.upsert_device(nb, _record(), _prereqs())
    payload = nb.dcim.devices.create.call_args.kwargs
    assert payload["name"] == "sw-01"
    assert payload["device_type"] == 2
    assert payload["role"] == 3
    assert payload["site"] == 1
    assert payload["tags"] == [10]
    assert payload["custom_fields"]["oxidized_model"] == "ios"
    assert payload["custom_fields"]["config_last_backup"] == "2026-07-02T02:11:05"


def test_upsert_device_update_only_touches_sync_owned_fields():
    nb = MagicMock()
    existing = MagicMock()
    existing.tags = [MagicMock(id=10), MagicMock(id=99)]  # sync tag + operator tag
    existing.primary_ip4 = MagicMock(id=60)  # already primary — no second update call
    nb.dcim.devices.get.return_value = existing
    nb.dcim.interfaces.get.return_value = MagicMock(id=50)
    nb.ipam.ip_addresses.get.return_value = MagicMock(id=60)
    sync_oxidized.upsert_device(nb, _record(), _prereqs())
    nb.dcim.devices.create.assert_not_called()
    payload = existing.update.call_args.args[0]
    # role/site/device_type are operator- or Stage-2-owned once the device exists
    assert set(payload) == {"custom_fields", "tags"}
    assert 99 in payload["tags"]  # operator tags preserved


def test_upsert_device_update_removes_stale_tag():
    nb = MagicMock()
    existing = MagicMock()
    existing.tags = [MagicMock(id=10), MagicMock(id=11)]  # sync + stale
    existing.primary_ip4 = MagicMock(id=60)  # already primary — no second update call
    nb.dcim.devices.get.return_value = existing
    nb.dcim.interfaces.get.return_value = MagicMock(id=50)
    nb.ipam.ip_addresses.get.return_value = MagicMock(id=60)
    sync_oxidized.upsert_device(nb, _record(), _prereqs())
    assert 11 not in existing.update.call_args.args[0]["tags"]


def test_ensure_mgmt_ip_creates_interface_ip_and_sets_primary():
    nb = MagicMock()
    device = MagicMock(id=7)
    device.primary_ip4 = None
    nb.dcim.interfaces.get.return_value = None
    nb.dcim.interfaces.create.return_value = MagicMock(id=50)
    nb.ipam.ip_addresses.get.return_value = None
    nb.ipam.ip_addresses.create.return_value = MagicMock(id=60)
    sync_oxidized.ensure_mgmt_ip(nb, device, "10.0.0.1")
    nb.dcim.interfaces.create.assert_called_once_with(device=7, name="mgmt", type="virtual")
    ip_payload = nb.ipam.ip_addresses.create.call_args.kwargs
    assert ip_payload["address"] == "10.0.0.1/32"
    assert ip_payload["assigned_object_id"] == 50
    device.update.assert_called_once_with({"primary_ip4": 60})


def test_ensure_mgmt_ip_skips_when_no_ip():
    nb = MagicMock()
    sync_oxidized.ensure_mgmt_ip(nb, MagicMock(), None)
    nb.dcim.interfaces.get.assert_not_called()


def test_tag_stale_tags_unseen_synced_devices(capsys):
    nb = MagicMock()
    seen_dev = MagicMock(id=1)
    seen_dev.name = "sw-01"
    gone_dev = MagicMock(id=2)
    gone_dev.name = "sw-gone"
    gone_dev.tags = [MagicMock(id=10)]
    nb.dcim.devices.filter.return_value = [seen_dev, gone_dev]
    nb.extras.tags.get.return_value = MagicMock(id=11)
    sync_oxidized.tag_stale(nb, {"sw-01"})
    seen_dev.update.assert_not_called()
    assert 11 in gone_dev.update.call_args.args[0]["tags"]
    assert "stale" in capsys.readouterr().err


def test_sync_devices_continues_after_record_failure(monkeypatch):
    nb = MagicMock()
    monkeypatch.setattr(sync_oxidized, "ensure_prereqs", lambda nb: _prereqs())
    stale_calls = []
    monkeypatch.setattr(sync_oxidized, "tag_stale", lambda nb, seen: stale_calls.append(seen))
    calls = []

    def fake_upsert(nb, rec, prereqs):
        calls.append(rec["name"])
        if rec["name"] == "sw-bad":
            raise RuntimeError("boom")

    monkeypatch.setattr(sync_oxidized, "upsert_device", fake_upsert)
    failures = sync_oxidized.sync_devices(nb, [_record("sw-bad"), _record("sw-02", "10.0.0.2")])
    assert calls == ["sw-bad", "sw-02"]
    assert failures == ["sw-bad"]
    # a failed upsert is NOT "missing from Oxidized" — must not be stale-tagged
    assert stale_calls == [{"sw-bad", "sw-02"}]


# --- main() ---

def test_main_exits_on_missing_env(monkeypatch, capsys):
    for var in ("OXIDIZED_URL", "NETBOX_URL", "NETBOX_TOKEN", "OXIDIZED_HOST_ALLOWLIST"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(SystemExit) as exc:
        sync_oxidized.main()
    assert exc.value.code == 1
    assert "missing env vars" in capsys.readouterr().err


def test_main_exits_nonzero_on_failures(monkeypatch):
    monkeypatch.setenv("OXIDIZED_URL", "https://oxidized.example.com")
    monkeypatch.setenv("NETBOX_URL", "http://netbox.example.com:8000")
    monkeypatch.setenv("NETBOX_TOKEN", "token")
    monkeypatch.setenv("OXIDIZED_HOST_ALLOWLIST", "sw-01")
    monkeypatch.setattr(sync_oxidized, "fetch_nodes", lambda *a, **k: [])
    monkeypatch.setattr(sync_oxidized, "build_device_records", lambda nodes, allowlist: [])
    monkeypatch.setattr(sync_oxidized, "sync_devices", lambda nb, records: ["sw-01"])
    monkeypatch.setattr(sync_oxidized, "connect_netbox", lambda url, token: MagicMock())
    with pytest.raises(SystemExit) as exc:
        sync_oxidized.main()
    assert exc.value.code == 1


def test_main_succeeds_when_no_failures(monkeypatch, capsys):
    monkeypatch.setenv("OXIDIZED_URL", "https://oxidized.example.com")
    monkeypatch.setenv("NETBOX_URL", "http://netbox.example.com:8000")
    monkeypatch.setenv("NETBOX_TOKEN", "token")
    monkeypatch.setenv("OXIDIZED_HOST_ALLOWLIST", "sw-01")
    monkeypatch.setattr(sync_oxidized, "fetch_nodes",
                        lambda *a, **k: [{"name": "sw-01", "ip": "10.0.0.1", "model": "ios"}])
    monkeypatch.setattr(sync_oxidized, "sync_devices", lambda nb, records: [])
    monkeypatch.setattr(sync_oxidized, "connect_netbox", lambda url, token: MagicMock())
    sync_oxidized.main()
    assert "synced 1 device(s), 0 failure(s)" in capsys.readouterr().out
