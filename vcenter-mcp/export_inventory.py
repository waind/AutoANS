#!/usr/bin/env python
"""Standalone vCenter VM inventory export — RVTools-style.

Usage:
    python export_inventory.py                        # CSV to stdout
    python export_inventory.py --output vms.csv
    python export_inventory.py --format json --output vms.json
    python export_inventory.py --power-state on
    python export_inventory.py --include-templates

Reads connection details from the same env vars as the MCP server:
    VCENTER_HOST, VCENTER_USER, VCENTER_PASSWORD, VCENTER_PORT, VCENTER_VERIFY_SSL
"""
import argparse
import csv
import dataclasses
import json
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from vcenter.config import VCenterConfig
from vcenter.providers.vcenter import VCenterProvider
from vcenter.models import VMInfo

POWER_STATE_MAP = {"on": "poweredOn", "off": "poweredOff", "suspended": "suspended"}

CSV_FIELDS = [
    "name", "power_state", "is_template", "cluster", "datacenter",
    "cpu_count", "memory_mb", "disk_count", "total_disk_gb",
    "networks", "datastores", "guest_os", "guest_fullname", "tools_status", "moid",
]


def vm_to_csv_row(vm: VMInfo) -> dict:
    row = dataclasses.asdict(vm)
    row["networks"] = "; ".join(vm.networks)
    row["datastores"] = "; ".join(vm.datastores)
    return row


def main():
    parser = argparse.ArgumentParser(
        description="Export vCenter VM inventory (RVTools-style)"
    )
    parser.add_argument("--format", choices=["csv", "json"], default="csv",
                        help="Output format (default: csv)")
    parser.add_argument("--output", metavar="FILE",
                        help="Write to file instead of stdout")
    parser.add_argument("--power-state", choices=["on", "off", "suspended", "all"],
                        default="all", dest="power_state",
                        help="Filter by power state (default: all)")
    parser.add_argument("--include-templates", action="store_true",
                        dest="include_templates",
                        help="Include VM templates in output")
    args = parser.parse_args()

    try:
        cfg = VCenterConfig.from_env()
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        with VCenterProvider(cfg) as provider:
            vms = provider.list_vms(include_templates=args.include_templates)
    except Exception as e:
        print(f"Error connecting to vCenter: {e}", file=sys.stderr)
        sys.exit(1)

    if args.power_state != "all":
        target = POWER_STATE_MAP[args.power_state]
        vms = [v for v in vms if v.power_state == target]

    out = open(args.output, "w", newline="", encoding="utf-8") if args.output else sys.stdout
    try:
        if args.format == "json":
            json.dump([dataclasses.asdict(v) for v in vms], out, indent=2)
            out.write("\n")
        else:
            writer = csv.DictWriter(out, fieldnames=CSV_FIELDS)
            writer.writeheader()
            for vm in vms:
                writer.writerow(vm_to_csv_row(vm))
    finally:
        if args.output:
            out.close()

    if args.output:
        print(f"Exported {len(vms)} VMs to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
