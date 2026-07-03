#!/usr/bin/env python3
"""Ansible dynamic inventory sourced from the Oxidized REST API.

Called by AWX automatically:
  oxidized.py --list        returns full inventory JSON
  oxidized.py --host NAME   returns empty dict (hostvars are in _meta)

Required env vars (injected by AWX credential):
  OXIDIZED_URL   base URL of Oxidized instance, e.g. https://oxidized.example.com

Optional env vars:
  OXIDIZED_USER          Oxidized API username (omit if using an IP-based bypass)
  OXIDIZED_PASS          Oxidized API password (omit if using an IP-based bypass)
  OXIDIZED_HOST_ALLOWLIST  comma-separated device names — when set, only these
                           devices are included in the inventory. Used to scope
                           a POC/test run to a handful of devices.
"""
import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

MODEL_GROUP_MAP = {
    "ios": "ios",
    "iosxe": "ios",
    "nxos": "nxos",
    "asa": "asa",
}


def fetch_nodes(url, user=None, password=None):
    """Fetch device list from Oxidized REST API. Returns list of node dicts."""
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


def build_inventory(nodes, allowlist=None):
    """Convert a list of Oxidized node dicts to Ansible inventory JSON.

    allowlist, when given, restricts the inventory to devices whose name is
    in the set — used to scope a POC/test run to a handful of devices.
    """
    inventory = {
        "_meta": {"hostvars": {}},
        "all": {"children": ["ios", "nxos", "asa"]},
        "ios": {"hosts": []},
        "nxos": {"hosts": []},
        "asa": {"hosts": []},
    }

    for node in nodes:
        name = node.get("name") or node.get("full_name", "")
        if allowlist is not None and name not in allowlist:
            continue

        ip = node.get("ip") or name  # fall back to name for DNS-resolved devices
        model = (node.get("model") or "").lower()

        group = MODEL_GROUP_MAP.get(model)
        if group is None:
            print(
                f"WARNING: skipping {name!r} — unknown model {model!r}",
                file=sys.stderr,
            )
            continue

        inventory[group]["hosts"].append(name)
        inventory["_meta"]["hostvars"][name] = {"ansible_host": ip}

    return inventory


def main():
    if "--host" in sys.argv:
        print(json.dumps({}))
        return

    if not os.environ.get("OXIDIZED_URL"):
        print("ERROR: missing env vars: OXIDIZED_URL", file=sys.stderr)
        sys.exit(1)

    allowlist_raw = os.environ.get("OXIDIZED_HOST_ALLOWLIST", "").strip()
    allowlist = (
        {name.strip() for name in allowlist_raw.split(",") if name.strip()}
        if allowlist_raw
        else None
    )

    try:
        nodes = fetch_nodes(
            os.environ["OXIDIZED_URL"].rstrip("/"),
            os.environ.get("OXIDIZED_USER"),
            os.environ.get("OXIDIZED_PASS"),
        )
        print(json.dumps(build_inventory(nodes, allowlist), indent=2))
    except urllib.error.HTTPError as exc:
        print(f"ERROR: Oxidized API returned HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"ERROR: Oxidized API unreachable: {exc}", file=sys.stderr)
        sys.exit(1)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: Oxidized API returned invalid JSON: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
