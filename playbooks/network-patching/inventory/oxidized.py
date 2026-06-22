#!/usr/bin/env python3
"""Ansible dynamic inventory sourced from the Oxidized REST API.

Called by AWX automatically:
  oxidized.py --list        returns full inventory JSON
  oxidized.py --host NAME   returns empty dict (hostvars are in _meta)

Required env vars (injected by AWX credential):
  OXIDIZED_URL   base URL of Oxidized instance, e.g. https://oxidized.example.com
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

MODEL_GROUP_MAP = {
    "ios": "ios",
    "iosxe": "ios",
    "nxos": "nxos",
    "asa": "asa",
}


def fetch_nodes(url, user, password):
    """Fetch device list from Oxidized REST API. Returns list of node dicts."""
    credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
    req = urllib.request.Request(
        f"{url}/nodes",
        headers={
            "Authorization": f"Basic {credentials}",
            "Accept": "application/json",
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx) as resp:
        return json.loads(resp.read())


def build_inventory(nodes):
    """Convert a list of Oxidized node dicts to Ansible inventory JSON."""
    inventory = {
        "_meta": {"hostvars": {}},
        "all": {"children": ["ios", "nxos", "asa"]},
        "ios": {"hosts": []},
        "nxos": {"hosts": []},
        "asa": {"hosts": []},
    }

    for node in nodes:
        name = node.get("name") or node.get("full_name", "")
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

    missing = [
        v
        for v in ("OXIDIZED_URL", "OXIDIZED_USER", "OXIDIZED_PASS")
        if not os.environ.get(v)
    ]
    if missing:
        print(f"ERROR: missing env vars: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    try:
        nodes = fetch_nodes(
            os.environ["OXIDIZED_URL"].rstrip("/"),
            os.environ["OXIDIZED_USER"],
            os.environ["OXIDIZED_PASS"],
        )
        print(json.dumps(build_inventory(nodes), indent=2))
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
