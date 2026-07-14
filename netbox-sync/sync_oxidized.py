#!/usr/bin/env python3
"""One-way sync: Oxidized device list -> NetBox (Stage 1).

Reads nodes from the Oxidized REST API and upserts devices, mgmt IPs and
config-backup metadata into NetBox. Additive only — never deletes; devices
that disappear from Oxidized are tagged 'stale'.

Required env vars (injected by AWX credentials):
  OXIDIZED_URL   base URL of Oxidized instance
  NETBOX_URL     base URL of NetBox instance
  NETBOX_TOKEN   NetBox API token (scoped: DCIM/IPAM/Extras write only)

Optional env vars:
  OXIDIZED_USER            Oxidized API username
  OXIDIZED_PASS            Oxidized API password
  OXIDIZED_HOST_ALLOWLIST  comma-separated device names — when set, only these
                           devices are synced. Used to scope the POC; everything
                           else in Oxidized is production and out of bounds.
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
