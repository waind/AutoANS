# NetBox Foundation + Oxidized Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy NetBox (POC, docker-compose) and build a two-stage sync — Oxidized device list + config-backup metadata daily, read-only Ansible device facts weekly — making NetBox the source-of-truth data hub.

**Architecture:** NetBox runs as a self-contained `netbox-docker` compose stack on the existing Ubuntu server, isolated from the k3s/AWX stack. Stage 1 is a Python script (`netbox-sync/sync_oxidized.py`) run as an AWX job template that upserts Oxidized nodes into NetBox via pynetbox — additive only, never deletes. Stage 2 is an Ansible playbook run through AWX using the existing `oxidized.py` inventory that gathers read-only facts and writes version/serial/model to NetBox.

**Tech Stack:** Python 3 (stdlib + pynetbox), pytest, Ansible (cisco.ios, cisco.nxos, netbox.netbox collections), AWX, netbox-docker (NetBox v4.x), ssh-mcp for Ubuntu server steps.

**Spec:** `docs/superpowers/specs/2026-07-03-netbox-foundation-design.md`

## Global Constraints

- **POC scope is the 3 allowlisted devices only** — `OXIDIZED_HOST_ALLOWLIST` is enforced in code in every path that touches Oxidized data. Everything else in Oxidized is production and out of bounds.
- **The sync never deletes NetBox objects.** Devices missing from Oxidized get tagged `stale`.
- **Stage 2 is strictly read-only on devices:** only `cisco.ios.ios_facts` / `cisco.nxos.nxos_facts` — no config module anywhere in the play.
- **No secrets in the repo.** All credentials via env vars injected by AWX credential types. `.env.awx` is gitignored.
- **Match existing code style:** stdlib `urllib` for the Oxidized API, module-level functions, stderr warnings, non-zero exit on failure — see `playbooks/network-patching/inventory/oxidized.py`.
- **Portability:** NetBox compose stack owns its volumes and network at `/opt/netbox-docker`; nothing shared with k3s/AWX; all cross-service references are URLs in config.
- Ubuntu server: `185.203.60.118`, user `secops12`, via `mcp__ssh-mcp__exec` / `mcp__ssh-mcp__sudo-exec`. AWX UI: `https://185.203.60.118` (admin credentials in `.env.awx`).
- Python tests run from repo root: `pytest tests/netbox_sync/ -v`.

## File Structure

```
netbox-sync/
├── sync_oxidized.py      # Stage 1: Oxidized → NetBox upsert (Tasks 1-3)
├── sync_oxidized.yml     # AWX wrapper playbook for the script (Task 3)
├── gather_facts.yml      # Stage 2: read-only facts → NetBox (Task 6)
└── requirements.txt      # pynetbox pin for local dev (Task 3)
tests/netbox_sync/
└── test_sync_oxidized.py # pytest suite (Tasks 1-3)
playbooks/network-patching/collections/requirements.yml  # + netbox.netbox (Task 6)
```

---

### Task 1: Stage 1 pure functions — fetch, parse, build records

**Files:**
- Create: `netbox-sync/sync_oxidized.py`
- Test: `tests/netbox_sync/test_sync_oxidized.py`

**Interfaces:**
- Consumes: nothing (first task)
- Produces:
  - `fetch_nodes(url: str, user: str|None = None, password: str|None = None) -> list[dict]`
  - `normalize_timestamp(value: str|None) -> str|None` — returns `"%Y-%m-%dT%H:%M:%S"` or None
  - `parse_last_backup(node: dict) -> str|None`
  - `build_device_records(nodes: list[dict], allowlist: set[str]|None = None) -> list[dict]` — each record: `{"name": str, "ip": str|None, "oxidized_model": str, "role": {"name": str, "slug": str}, "config_last_backup": str|None}`
  - Module constants: `MODEL_ROLE_MAP`, `SITE`, `MANUFACTURER`, `PLACEHOLDER_DEVICE_TYPE`, `SYNC_TAG`, `STALE_TAG`

- [ ] **Step 1: Write the failing tests**

Create `tests/netbox_sync/test_sync_oxidized.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: FAIL at import — `ModuleNotFoundError: No module named 'sync_oxidized'`

- [ ] **Step 3: Write the implementation**

Create `netbox-sync/sync_oxidized.py`:

```python
#!/usr/bin/env python3
"""One-way sync: Oxidized device list -> NetBox (Stage 1).

Reads nodes from the Oxidized REST API and upserts devices, mgmt IPs and
config-backup metadata into NetBox. Additive only — never deletes; devices
that disappear from Oxidized are tagged 'stale'.

Required env vars (injected by AWX credentials):
  OXIDIZED_URL             base URL of Oxidized instance
  NETBOX_URL               base URL of NetBox instance
  NETBOX_TOKEN             NetBox API token (scoped: DCIM/IPAM/Extras write only)
  OXIDIZED_HOST_ALLOWLIST  comma-separated device names — only these devices are
                           synced. Required: an unscoped sync would write the
                           entire production estate into NetBox.

Optional env vars:
  OXIDIZED_USER  Oxidized API username
  OXIDIZED_PASS  Oxidized API password
"""
import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime

SITE = {"name": "POC", "slug": "poc"}
MANUFACTURER = {"name": "Cisco", "slug": "cisco"}
# Devices need a device_type at creation; Stage 2 replaces this with the real
# hardware model from live facts.
PLACEHOLDER_DEVICE_TYPE = {"model": "Unknown", "slug": "unknown"}
SYNC_TAG = {"name": "oxidized-sync", "slug": "oxidized-sync"}
STALE_TAG = {"name": "stale", "slug": "stale"}

# Oxidized can't distinguish routers from switches; ios/iosxe/nxos default to
# switch and operators refine the role in NetBox (Stage 1 never overwrites the
# role of an existing device).
MODEL_ROLE_MAP = {
    "ios": {"name": "Switch", "slug": "switch"},
    "iosxe": {"name": "Switch", "slug": "switch"},
    "nxos": {"name": "Switch", "slug": "switch"},
    "asa": {"name": "Firewall", "slug": "firewall"},
}

TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S %Z",
    "%Y-%m-%d %H:%M:%S %z",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S",
)


def fetch_nodes(url, user=None, password=None):
    """Fetch device list from Oxidized REST API. Returns list of node dicts.

    Deliberately duplicated from playbooks/network-patching/inventory/oxidized.py
    so the sync script and the inventory script stay independently deployable.
    """
    headers = {"Accept": "application/json"}
    if user or password:
        credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {credentials}"
    req = urllib.request.Request(f"{url}/nodes.json", headers=headers)
    # Oxidized serves a self-signed cert internally; verification is skipped
    # to match the rest of the toolchain's handling of this cert.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, context=ctx) as resp:
        return json.loads(resp.read())


def normalize_timestamp(value):
    """Normalize an Oxidized timestamp to naive ISO 8601 (assumed UTC)."""
    if not value:
        return None
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
    return None


def parse_last_backup(node):
    """Best-known config backup time: last successful run, else mtime."""
    last = node.get("last") or {}
    if last.get("status") == "success" and last.get("end"):
        return normalize_timestamp(last["end"])
    return normalize_timestamp(node.get("mtime"))


def build_device_records(nodes, allowlist=None):
    """Convert Oxidized node dicts to flat sync records.

    allowlist, when given, restricts the sync to devices whose name is in the
    set — the POC safety boundary against the production estate.
    """
    records = []
    for node in nodes:
        name = node.get("name") or node.get("full_name", "")
        if allowlist is not None and name not in allowlist:
            continue

        model = (node.get("model") or "").lower()
        role = MODEL_ROLE_MAP.get(model)
        if role is None:
            print(f"WARNING: skipping {name!r} — unknown model {model!r}", file=sys.stderr)
            continue

        records.append({
            "name": name,
            "ip": node.get("ip") or None,
            "oxidized_model": model,
            "role": role,
            "config_last_backup": parse_last_backup(node),
        })
    return records
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: all 13 tests PASS

- [ ] **Step 5: Commit**

```bash
git add netbox-sync/sync_oxidized.py tests/netbox_sync/test_sync_oxidized.py
git commit -m "feat: Stage 1 sync — fetch Oxidized nodes and build device records"
```

---

### Task 2: Stage 1 NetBox upsert layer

**Files:**
- Modify: `netbox-sync/sync_oxidized.py` (append below `build_device_records`)
- Test: `tests/netbox_sync/test_sync_oxidized.py` (append)

**Interfaces:**
- Consumes: record dicts and constants from Task 1
- Produces:
  - `get_or_create(endpoint, **attrs)` — pynetbox endpoint helper, looks up by `slug`
  - `ensure_prereqs(nb) -> dict` — keys: `site`, `device_type`, `roles` (slug→obj), `sync_tag`, `stale_tag`; also creates custom fields `oxidized_model` (text), `config_last_backup` (datetime), `os_version` (text) on `dcim.device`
  - `upsert_device(nb, record, prereqs) -> None`
  - `ensure_mgmt_ip(nb, device, ip: str|None) -> None`
  - `tag_stale(nb, seen_names: set[str]) -> None`
  - `sync_devices(nb, records) -> list[str]` — returns names of failed records

- [ ] **Step 1: Write the failing tests**

Append to `tests/netbox_sync/test_sync_oxidized.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: Task 1 tests PASS; new tests FAIL with `AttributeError: module 'sync_oxidized' has no attribute 'get_or_create'` (and similar)

- [ ] **Step 3: Write the implementation**

Append to `netbox-sync/sync_oxidized.py`:

```python
def get_or_create(endpoint, **attrs):
    """Fetch a NetBox object by slug or create it. Idempotent."""
    obj = endpoint.get(slug=attrs["slug"])
    if obj is not None:
        return obj
    return endpoint.create(**attrs)


def ensure_custom_field(nb, name, cf_type):
    if nb.extras.custom_fields.get(name=name) is None:
        nb.extras.custom_fields.create(name=name, type=cf_type, object_types=["dcim.device"])


def ensure_prereqs(nb):
    """Create the static objects the sync depends on. Idempotent."""
    site = get_or_create(nb.dcim.sites, name=SITE["name"], slug=SITE["slug"])
    manufacturer = get_or_create(nb.dcim.manufacturers, name=MANUFACTURER["name"], slug=MANUFACTURER["slug"])
    device_type = get_or_create(
        nb.dcim.device_types,
        model=PLACEHOLDER_DEVICE_TYPE["model"],
        slug=PLACEHOLDER_DEVICE_TYPE["slug"],
        manufacturer=manufacturer.id,
    )
    roles = {}
    for role in MODEL_ROLE_MAP.values():
        if role["slug"] not in roles:
            roles[role["slug"]] = get_or_create(nb.dcim.device_roles, name=role["name"], slug=role["slug"])
    sync_tag = get_or_create(nb.extras.tags, name=SYNC_TAG["name"], slug=SYNC_TAG["slug"])
    stale_tag = get_or_create(nb.extras.tags, name=STALE_TAG["name"], slug=STALE_TAG["slug"])
    ensure_custom_field(nb, "oxidized_model", "text")
    ensure_custom_field(nb, "config_last_backup", "datetime")
    ensure_custom_field(nb, "os_version", "text")  # written by Stage 2
    return {"site": site, "device_type": device_type, "roles": roles,
            "sync_tag": sync_tag, "stale_tag": stale_tag}


def ensure_mgmt_ip(nb, device, ip):
    """Attach the Oxidized mgmt IP to a stub interface and set it primary."""
    if not ip:
        return
    interface = nb.dcim.interfaces.get(device_id=device.id, name="mgmt")
    if interface is None:
        interface = nb.dcim.interfaces.create(device=device.id, name="mgmt", type="virtual")
    address = f"{ip}/32"
    ip_obj = nb.ipam.ip_addresses.get(address=address)
    if ip_obj is None:
        ip_obj = nb.ipam.ip_addresses.create(
            address=address,
            assigned_object_type="dcim.interface",
            assigned_object_id=interface.id,
        )
    if getattr(device.primary_ip4, "id", None) != ip_obj.id:
        device.update({"primary_ip4": ip_obj.id})


def upsert_device(nb, record, prereqs):
    """Create or refresh one device. Existing devices only get sync-owned
    fields refreshed (custom fields, tags) — role, site and device_type may
    have been refined by an operator or Stage 2 and are never clobbered."""
    device = nb.dcim.devices.get(name=record["name"])
    custom_fields = {
        "oxidized_model": record["oxidized_model"],
        "config_last_backup": record["config_last_backup"],
    }
    if device is None:
        device = nb.dcim.devices.create(
            name=record["name"],
            site=prereqs["site"].id,
            role=prereqs["roles"][record["role"]["slug"]].id,
            device_type=prereqs["device_type"].id,
            tags=[prereqs["sync_tag"].id],
            custom_fields=custom_fields,
        )
    else:
        tags = {t.id for t in device.tags} | {prereqs["sync_tag"].id}
        tags.discard(prereqs["stale_tag"].id)
        device.update({"custom_fields": custom_fields, "tags": sorted(tags)})
    ensure_mgmt_ip(nb, device, record["ip"])


def tag_stale(nb, seen_names):
    """Tag previously-synced devices that are gone from Oxidized. Never deletes."""
    stale = nb.extras.tags.get(slug=STALE_TAG["slug"])
    for device in nb.dcim.devices.filter(tag=SYNC_TAG["slug"]):
        if device.name in seen_names:
            continue
        tag_ids = {t.id for t in device.tags}
        if stale.id not in tag_ids:
            device.update({"tags": sorted(tag_ids | {stale.id})})
            print(f"WARNING: {device.name} no longer in Oxidized — tagged stale", file=sys.stderr)


def sync_devices(nb, records):
    """Upsert all records; per-record failures are logged and skipped.
    Returns the list of failed device names."""
    prereqs = ensure_prereqs(nb)
    failures = []
    # Stale means "missing from Oxidized" — a record that failed to upsert is
    # still present in Oxidized, so every fetched name counts as seen.
    seen = {record["name"] for record in records}
    for record in records:
        try:
            upsert_device(nb, record, prereqs)
        except Exception as exc:  # noqa: BLE001 — one bad record must not kill the run
            print(f"ERROR: failed to sync {record['name']!r}: {exc}", file=sys.stderr)
            failures.append(record["name"])
    tag_stale(nb, seen)
    return failures
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: all tests PASS (13 from Task 1 + 10 new)

- [ ] **Step 5: Commit**

```bash
git add netbox-sync/sync_oxidized.py tests/netbox_sync/test_sync_oxidized.py
git commit -m "feat: Stage 1 sync — NetBox upsert, prereq bootstrap, stale tagging"
```

---

### Task 3: Stage 1 entrypoint + AWX wrapper playbook

**Files:**
- Modify: `netbox-sync/sync_oxidized.py` (append `main()`)
- Create: `netbox-sync/sync_oxidized.yml`
- Create: `netbox-sync/requirements.txt`
- Test: `tests/netbox_sync/test_sync_oxidized.py` (append)

**Interfaces:**
- Consumes: `fetch_nodes`, `build_device_records`, `sync_devices` from Tasks 1-2
- Produces: `main() -> None` (exits 1 on missing env or any record failure); AWX-runnable playbook `netbox-sync/sync_oxidized.yml`

- [ ] **Step 1: Write the failing tests**

Append to `tests/netbox_sync/test_sync_oxidized.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: earlier tests PASS; new tests FAIL with `AttributeError: ... no attribute 'main'`

- [ ] **Step 3: Write the implementation**

Append to `netbox-sync/sync_oxidized.py`:

```python
def connect_netbox(url, token):
    """Isolated so tests never import pynetbox."""
    import pynetbox

    return pynetbox.api(url, token=token)


def main():
    # OXIDIZED_HOST_ALLOWLIST is REQUIRED here (unlike the inventory script):
    # during the POC an unscoped sync would write the entire production estate
    # into NetBox. Widening is a deliberate act — set the var to more names.
    required = ("OXIDIZED_URL", "NETBOX_URL", "NETBOX_TOKEN", "OXIDIZED_HOST_ALLOWLIST")
    missing = [v for v in required if not os.environ.get(v, "").strip()]
    if missing:
        print(f"ERROR: missing env vars: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    allowlist = {
        name.strip()
        for name in os.environ["OXIDIZED_HOST_ALLOWLIST"].split(",")
        if name.strip()
    }

    try:
        nodes = fetch_nodes(
            os.environ["OXIDIZED_URL"].rstrip("/"),
            os.environ.get("OXIDIZED_USER"),
            os.environ.get("OXIDIZED_PASS"),
        )
    except urllib.error.HTTPError as exc:
        print(f"ERROR: Oxidized API returned HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"ERROR: Oxidized API unreachable: {exc}", file=sys.stderr)
        sys.exit(1)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: Oxidized API returned invalid JSON: {exc}", file=sys.stderr)
        sys.exit(1)

    records = build_device_records(nodes, allowlist)
    nb = connect_netbox(os.environ["NETBOX_URL"].rstrip("/"), os.environ["NETBOX_TOKEN"])
    failures = sync_devices(nb, records)

    print(f"synced {len(records) - len(failures)} device(s), {len(failures)} failure(s)")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/netbox_sync/test_sync_oxidized.py -v`
Expected: all tests PASS

- [ ] **Step 5: Create the AWX wrapper playbook and requirements file**

Create `netbox-sync/sync_oxidized.yml`:

```yaml
---
# Stage 1: Oxidized -> NetBox sync. Runs on the AWX execution node; env vars
# come from the Oxidized API and NetBox API credentials attached to the job
# template. The allowlist keeps this scoped to the POC devices.
- name: Sync Oxidized inventory into NetBox (Stage 1)
  hosts: localhost
  connection: local
  gather_facts: false

  tasks:
    - name: Ensure pynetbox is available (POC — production hardening moves this into a custom EE)
      ansible.builtin.pip:
        name: pynetbox>=7.0
        extra_args: --user

    - name: Run Oxidized -> NetBox sync
      ansible.builtin.command:
        cmd: "python3 {{ playbook_dir }}/sync_oxidized.py"
      register: sync_result
      changed_when: true

    - name: Show sync summary
      ansible.builtin.debug:
        var: sync_result.stdout_lines
```

Create `netbox-sync/requirements.txt`:

```
pynetbox>=7.0
```

- [ ] **Step 6: Syntax-check the playbook**

Run: `ansible-playbook --syntax-check netbox-sync/sync_oxidized.yml -i localhost,`
Expected: `playbook: netbox-sync/sync_oxidized.yml` (no errors). If `ansible-playbook` is not installed on Windows, run this check on the Ubuntu server via `mcp__ssh-mcp__exec` after Task 5's repo push instead — note it in the task report.

- [ ] **Step 7: Commit**

```bash
git add netbox-sync/sync_oxidized.py netbox-sync/sync_oxidized.yml netbox-sync/requirements.txt tests/netbox_sync/test_sync_oxidized.py
git commit -m "feat: Stage 1 sync — entrypoint, AWX wrapper playbook, requirements"
```

---

### Task 4: Deploy NetBox on the Ubuntu server (docker-compose POC)

**Files:** none in this repo — all steps run on `185.203.60.118` via `mcp__ssh-mcp__exec` / `mcp__ssh-mcp__sudo-exec`.

**Interfaces:**
- Consumes: nothing from earlier tasks
- Produces: NetBox reachable at `http://185.203.60.118:8000`; superuser `admin`; sync user `oxidized-sync` with a scoped API token; nightly pg_dump backups. Record the NetBox URL and token — Task 5 needs them.

- [ ] **Step 1: Verify Docker + compose plugin are present (install if missing)**

```bash
docker --version && docker compose version
```
Expected: version strings for both. If missing:
```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
```

- [ ] **Step 2: Clone netbox-docker and pin the latest release**

```bash
sudo git clone https://github.com/netbox-community/netbox-docker.git /opt/netbox-docker
cd /opt/netbox-docker && sudo git checkout $(git describe --tags --abbrev=0)
git describe --tags
```
Expected: a release tag (e.g. `3.x.x`). **Record the tag** — it is the version pin; include it in the Task 5 commit message or task report.

- [ ] **Step 3: Configure the port override**

Create `/opt/netbox-docker/docker-compose.override.yml`:

```yaml
services:
  netbox:
    ports:
      - "8000:8080"
```

```bash
sudo tee /opt/netbox-docker/docker-compose.override.yml > /dev/null <<'EOF'
services:
  netbox:
    ports:
      - "8000:8080"
EOF
```

- [ ] **Step 4: Start the stack and wait for healthy**

```bash
cd /opt/netbox-docker && sudo docker compose pull && sudo docker compose up -d
sudo docker compose ps
```
Expected: `netbox` container eventually `healthy` (first boot runs DB migrations — allow several minutes; re-run `docker compose ps` rather than assuming).

Verify: `curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/api/` → `403` (API up, auth required) or `200`.

- [ ] **Step 5: Create the superuser**

```bash
cd /opt/netbox-docker && sudo docker compose exec netbox /opt/netbox/netbox/manage.py createsuperuser --username admin --email dave.wain@advancedito.com --noinput
sudo docker compose exec netbox /opt/netbox/netbox/manage.py shell -c "
from users.models import User
u = User.objects.get(username='admin')
import secrets; pw = secrets.token_urlsafe(18)
u.set_password(pw); u.save(); print('admin password:', pw)"
```
Expected: prints the generated admin password. **Report it to the user to store in their password manager — do not write it to any file in the repo.**

- [ ] **Step 6: Create the scoped sync user and token**

```bash
cd /opt/netbox-docker && sudo docker compose exec netbox /opt/netbox/netbox/manage.py shell -c "
from users.models import User, ObjectPermission, Token
from django.contrib.contenttypes.models import ContentType
import secrets

user, _ = User.objects.get_or_create(username='oxidized-sync', defaults={'is_staff': False})
user.set_password(secrets.token_urlsafe(24)); user.save()  # login unused; API token only

perm, created = ObjectPermission.objects.get_or_create(
    name='oxidized-sync-write',
    defaults={'actions': ['view', 'add', 'change']},
)
models = [
    ('dcim', 'device'), ('dcim', 'interface'), ('dcim', 'devicetype'),
    ('dcim', 'devicerole'), ('dcim', 'site'), ('dcim', 'manufacturer'),
    ('ipam', 'ipaddress'), ('extras', 'tag'), ('extras', 'customfield'),
]
perm.object_types.set([ContentType.objects.get(app_label=a, model=m) for a, m in models])
perm.users.add(user)

token = Token.objects.create(user=user, write_enabled=True)
print('sync token:', token.key)"
```
Expected: prints the sync token. **Record it for Task 5 (AWX credential) — never commit it.** Note: no `delete` action in the permission — the token physically cannot delete, enforcing the spec's never-delete rule at the API layer too.

- [ ] **Step 7: Restrict access and set up backups**

```bash
sudo ufw status
```
If ufw is `active`, allow only the management workstation (the SSH client IP) to reach NetBox:
```bash
sudo ufw allow from $(echo $SSH_CONNECTION | awk '{print $1}') to any port 8000 proto tcp
sudo ufw deny 8000/tcp
```
If ufw is `inactive`, report that in the task summary — enabling a firewall on a shared production box is an operator decision, not one to make unilaterally.

Backups:
```bash
sudo mkdir -p /opt/backups/netbox
sudo tee /etc/cron.d/netbox-backup > /dev/null <<'EOF'
0 1 * * * root cd /opt/netbox-docker && docker compose exec -T postgres pg_dump -U netbox netbox | gzip > /opt/backups/netbox/netbox-$(date +\%F).sql.gz && find /opt/backups/netbox -name '*.sql.gz' -mtime +14 -delete
EOF
```
Verify the command works before trusting cron:
```bash
cd /opt/netbox-docker && sudo docker compose exec -T postgres pg_dump -U netbox netbox | gzip | sudo tee /opt/backups/netbox/netbox-manual-test.sql.gz > /dev/null && ls -lh /opt/backups/netbox/
```
Expected: a non-trivially-sized `.sql.gz` file listed.

- [ ] **Step 8: Verify API access with the sync token from the workstation side**

```bash
curl -s -H "Authorization: Token <sync-token>" http://185.203.60.118:8000/api/dcim/devices/ | head -c 200
```
Expected: JSON starting `{"count":0,` — API reachable, token valid, no devices yet.

---

### Task 5: AWX wiring + Stage 1 end-to-end

**Files:** none in this repo (AWX configuration + repo push). AWX UI at `https://185.203.60.118`, admin credentials in `.env.awx`.

**Interfaces:**
- Consumes: NetBox URL + sync token from Task 4; `netbox-sync/sync_oxidized.yml` from Task 3
- Produces: AWX credential type `NetBox API`, credential `NetBox Sync`, job template `Sync Oxidized to NetBox` on a daily 02:30 schedule; 3 POC devices present in NetBox

- [ ] **Step 1: Push the repo so AWX can see netbox-sync/**

```bash
git push origin main
```
Then push to the Ubuntu bare repo remote that the AWX Project uses (check `git remote -v` for the `git://185.203.60.118/...` or ssh remote configured during the patching project) and confirm the push succeeded.

- [ ] **Step 2: Create the NetBox API credential type in AWX**

AWX UI → Administration → Credential Types → Add:
- Name: `NetBox API`
- Input configuration:
```yaml
fields:
  - id: netbox_url
    type: string
    label: NetBox URL
  - id: netbox_token
    type: string
    label: NetBox API Token
    secret: true
required:
  - netbox_url
  - netbox_token
```
- Injector configuration:
```yaml
env:
  NETBOX_URL: "{{ netbox_url }}"
  NETBOX_TOKEN: "{{ netbox_token }}"
```

- [ ] **Step 3: Create the credential**

AWX UI → Resources → Credentials → Add:
- Name: `NetBox Sync`, Type: `NetBox API`
- NetBox URL: `http://185.203.60.118:8000`
- NetBox API Token: the sync token from Task 4 Step 6

- [ ] **Step 4: Sync the AWX Project and create the job template**

AWX UI → Resources → Projects → `Network Patching` → Sync, wait for success (this pulls `netbox-sync/` into AWX).

AWX UI → Resources → Templates → Add job template:
- Name: `Sync Oxidized to NetBox`
- Inventory: `Network Inventory`
- Project: `Network Patching`
- Playbook: `netbox-sync/sync_oxidized.yml`
- Credentials: `Oxidized Login` + `NetBox Sync`
- Schedule (template → Schedules → Add): `Daily NetBox Sync`, 02:30 daily (after the 02:00 inventory sync)

If the playbook dropdown does not list `netbox-sync/sync_oxidized.yml`, the AWX project root is `playbooks/network-patching/`, not the repo root — in that case move the `netbox-sync/` directory into `playbooks/network-patching/netbox-sync/` (git mv, update the test's `sys.path.insert` accordingly, commit, re-push, re-sync) and use that path.

- [ ] **Step 5: Run Stage 1 end-to-end**

Launch `Sync Oxidized to NetBox` in AWX. Expected: job succeeds; stdout shows `synced 3 device(s), 0 failure(s)`.

- [ ] **Step 6: Verify NetBox contents**

```bash
curl -s -H "Authorization: Token <sync-token>" "http://185.203.60.118:8000/api/dcim/devices/?tag=oxidized-sync" | python3 -m json.tool | head -60
```
Expected: `"count": 3`; each device has site `POC`, a role, device type `Unknown`, a primary IPv4, and custom fields `oxidized_model` + `config_last_backup` populated.

- [ ] **Step 7: Verify idempotency**

Launch the job template a second time. Expected: success again, `synced 3 device(s), 0 failure(s)`, and the device count in NetBox is still 3 (no duplicates). Check NetBox UI → Operations → Changelog: the second run should show no create entries for devices.

- [ ] **Step 8: Commit any path fixes made in Step 4**

```bash
git status   # only if files moved; otherwise nothing to commit
```

---

### Task 6: Stage 2 playbook — read-only facts → NetBox

> **Execution errata (2026-07-14):** two deviations from the listing below were required at execution time and are authoritative over this section's code:
> 1. AWX job pods have **no internet egress**, so the `ansible.builtin.pip` pre-task cannot work. pynetbox is vendored at `netbox-sync/vendor/` and each play sets `environment: PYTHONPATH: "{{ playbook_dir }}/vendor"` (plus a vendor-presence sanity check), mirroring `sync_oxidized.yml`.
> 2. The `nb_lookup`-based existence guard is replaced with an `ansible.builtin.uri` GET against `/api/dcim/devices/?name=<host>` asserting `json.count == 1` — lookup plugins execute in the controller process and do NOT inherit play `environment:`, so `nb_lookup` would ImportError on pynetbox in the no-egress pods.

**Files:**
- Create: `netbox-sync/gather_facts.yml`
- Modify: `playbooks/network-patching/collections/requirements.yml`

**Interfaces:**
- Consumes: NetBox devices created by Stage 1 (joined on `inventory_hostname` = Oxidized name = NetBox device name); env vars `NETBOX_URL`/`NETBOX_TOKEN` from the `NetBox API` credential; `ios`/`nxos` groups from the existing `oxidized.py` inventory
- Produces: NetBox devices updated with native `serial`, real `device_type`, and custom field `os_version`

- [ ] **Step 1: Add the netbox.netbox collection**

In `playbooks/network-patching/collections/requirements.yml` add:

```yaml
  - name: netbox.netbox
    version: ">=3.20.0"
```

- [ ] **Step 2: Write the playbook**

Create `netbox-sync/gather_facts.yml`:

```yaml
---
# Stage 2: read-only device facts -> NetBox enrichment.
# STRICTLY READ-ONLY on devices: ios_facts/nxos_facts only — no config module
# may ever be added to this play. Inventory comes from oxidized.py, so the
# POC allowlist is inherited automatically.
- name: Gather live facts and update NetBox — IOS/IOS-XE
  hosts: ios
  gather_facts: false

  tasks:
    - name: Gather IOS facts (read-only)
      cisco.ios.ios_facts:
        gather_subset:
          - hardware
      register: ios_facts

    - name: Set NetBox update facts
      ansible.builtin.set_fact:
        nb_model: "{{ ios_facts.ansible_facts.ansible_net_model }}"
        nb_model_slug: "{{ ios_facts.ansible_facts.ansible_net_model | lower | regex_replace('[^a-z0-9]+', '-') }}"
        nb_serial: "{{ ios_facts.ansible_facts.ansible_net_serialnum }}"
        nb_version: "{{ ios_facts.ansible_facts.ansible_net_version }}"

    - name: Confirm device exists in NetBox (Stage 2 never creates — run Stage 1 first)
      ansible.builtin.assert:
        that:
          - query('netbox.netbox.nb_lookup', 'devices',
                  api_filter='name=' ~ inventory_hostname,
                  api_endpoint=lookup('env', 'NETBOX_URL'),
                  token=lookup('env', 'NETBOX_TOKEN')) | length == 1
        fail_msg: "{{ inventory_hostname }} not found in NetBox — run Stage 1 sync first"
      delegate_to: localhost

    - name: Ensure real device type exists in NetBox
      netbox.netbox.netbox_device_type:
        netbox_url: "{{ lookup('env', 'NETBOX_URL') }}"
        netbox_token: "{{ lookup('env', 'NETBOX_TOKEN') }}"
        data:
          model: "{{ nb_model }}"
          slug: "{{ nb_model_slug }}"
          manufacturer: Cisco
        state: present
      delegate_to: localhost

    - name: Update NetBox device with live facts
      netbox.netbox.netbox_device:
        netbox_url: "{{ lookup('env', 'NETBOX_URL') }}"
        netbox_token: "{{ lookup('env', 'NETBOX_TOKEN') }}"
        data:
          name: "{{ inventory_hostname }}"
          device_type: "{{ nb_model_slug }}"
          serial: "{{ nb_serial }}"
          custom_fields:
            os_version: "{{ nb_version }}"
        state: present
      delegate_to: localhost

- name: Gather live facts and update NetBox — NX-OS
  hosts: nxos
  gather_facts: false

  tasks:
    - name: Gather NX-OS facts (read-only)
      cisco.nxos.nxos_facts:
        gather_subset:
          - hardware
      register: nxos_facts

    - name: Set NetBox update facts
      ansible.builtin.set_fact:
        nb_model: "{{ nxos_facts.ansible_facts.ansible_net_model }}"
        nb_model_slug: "{{ nxos_facts.ansible_facts.ansible_net_model | lower | regex_replace('[^a-z0-9]+', '-') }}"
        nb_serial: "{{ nxos_facts.ansible_facts.ansible_net_serialnum }}"
        nb_version: "{{ nxos_facts.ansible_facts.ansible_net_version }}"

    - name: Confirm device exists in NetBox (Stage 2 never creates — run Stage 1 first)
      ansible.builtin.assert:
        that:
          - query('netbox.netbox.nb_lookup', 'devices',
                  api_filter='name=' ~ inventory_hostname,
                  api_endpoint=lookup('env', 'NETBOX_URL'),
                  token=lookup('env', 'NETBOX_TOKEN')) | length == 1
        fail_msg: "{{ inventory_hostname }} not found in NetBox — run Stage 1 sync first"
      delegate_to: localhost

    - name: Ensure real device type exists in NetBox
      netbox.netbox.netbox_device_type:
        netbox_url: "{{ lookup('env', 'NETBOX_URL') }}"
        netbox_token: "{{ lookup('env', 'NETBOX_TOKEN') }}"
        data:
          model: "{{ nb_model }}"
          slug: "{{ nb_model_slug }}"
          manufacturer: Cisco
        state: present
      delegate_to: localhost

    - name: Update NetBox device with live facts
      netbox.netbox.netbox_device:
        netbox_url: "{{ lookup('env', 'NETBOX_URL') }}"
        netbox_token: "{{ lookup('env', 'NETBOX_TOKEN') }}"
        data:
          name: "{{ inventory_hostname }}"
          device_type: "{{ nb_model_slug }}"
          serial: "{{ nb_serial }}"
          custom_fields:
            os_version: "{{ nb_version }}"
        state: present
      delegate_to: localhost
```

Add a pynetbox pre-step at the top of EACH play's tasks (the netbox.netbox modules require it on the execution node):

```yaml
    - name: Ensure pynetbox is available (POC — production hardening moves this into a custom EE)
      ansible.builtin.pip:
        name: pynetbox>=7.0
        extra_args: --user
      delegate_to: localhost
      run_once: true
```

- [ ] **Step 3: Verify read-only guarantee and syntax**

Run: `grep -E 'ios_config|nxos_config|cli_config|netconf_config' netbox-sync/gather_facts.yml`
Expected: no output (no config module present).

Run: `ansible-playbook --syntax-check netbox-sync/gather_facts.yml -i localhost,`
Expected: `playbook: netbox-sync/gather_facts.yml`. (Same Windows fallback as Task 3 Step 6 — check on Ubuntu after push if needed.)

- [ ] **Step 4: Commit**

```bash
git add netbox-sync/gather_facts.yml playbooks/network-patching/collections/requirements.yml
git commit -m "feat: Stage 2 playbook — read-only device facts to NetBox"
```

---

### Task 7: Stage 2 AWX wiring + final acceptance

**Files:** none in this repo (AWX configuration + verification).

**Interfaces:**
- Consumes: everything — this is the acceptance gate for the whole spec
- Produces: job template `Gather Device Facts to NetBox` on a weekly schedule; fully populated NetBox records for the 3 POC devices

- [ ] **Step 1: Push and re-sync**

```bash
git push origin main
```
Push to the AWX git remote as in Task 5 Step 1, then AWX UI → Projects → `Network Patching` → Sync.

- [ ] **Step 2: Create the Stage 2 job template**

AWX UI → Resources → Templates → Add job template:
- Name: `Gather Device Facts to NetBox`
- Inventory: `Network Inventory`
- Project: `Network Patching`
- Playbook: `netbox-sync/gather_facts.yml`
- Credentials: the device Machine credential(s) used by `Preflight Check` + `NetBox Sync`
- Schedule: `Weekly Facts Sync`, Sundays 03:00

- [ ] **Step 3: Run Stage 2 end-to-end**

Launch the template. Expected: job succeeds; per-device tasks show facts gathered and NetBox updated; any unreachable device shows as failed for that host while the others complete.

- [ ] **Step 4: Verify enriched NetBox records**

```bash
curl -s -H "Authorization: Token <sync-token>" "http://185.203.60.118:8000/api/dcim/devices/?tag=oxidized-sync" | python3 -m json.tool | grep -E '"name"|"serial"|"model"|os_version'
```
Expected: all 3 devices show a real serial, a real device type (no longer `Unknown`), and `os_version` populated.

- [ ] **Step 5: Full idempotency + safety re-check (acceptance gate)**

1. Re-run `Sync Oxidized to NetBox` → succeeds, still 3 devices, and the Stage 2 `device_type`/`serial`/`os_version` values are **unchanged** (Stage 1 must not clobber them).
2. Re-run `Gather Device Facts to NetBox` → succeeds, no duplicate device types created.
3. NetBox UI → Operations → Changelog → confirm every sync write is attributed to the `oxidized-sync` user.
4. Confirm NetBox device count is exactly 3 — nothing outside the allowlist ever appeared.

- [ ] **Step 6: Run the whole test suite one final time**

Run: `pytest tests/ -v`
Expected: all tests pass (existing inventory tests + new netbox_sync tests).

- [ ] **Step 7: Update project memory and report**

Update `C:\Users\dave.wain\.claude\projects\e--Scripts-Claude\memory\project_ansible_patching.md` with: NetBox deployed (URL, pinned version), sync job templates live, and what sub-project 2 (NetBox as frontend) needs next. Report results to the user including the admin password handling from Task 4.
