"""Generate a deploy-request.yml pre-populated with the LIVE options for a
specific vCenter + cluster — datastores, networks and templates differ per
cluster, so the form must be regenerated whenever the target changes.

Usage:
    python generate_deploy_config.py --list                       # vCenters + clusters
    python generate_deploy_config.py --vcenter sl1_vsi --list      # clusters on sl1_vsi
    python generate_deploy_config.py --vcenter sl1_vsi --cluster "SL1 VSI Cluster" \\
        --site sl1 --role sql --output deploy-request.yml

Reuses the exact same `vcenter` package (and PROVIDER_MODE mock/live
selection via server.get_provider) that the MCP server and chat-driven
deploys use — one code path, whether the request comes from chat or a
future front end.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

import server
from vcenter.naming import NamingStandard, NamingError

TOP_N_DATASTORES = 10
TOP_N_NETWORKS = 15


def _fmt_datastores(datastores, net_filter=None):
    rows = sorted(datastores, key=lambda d: d.free_gb, reverse=True)
    lines = [f"# Datastores on this cluster ({len(rows)} total), by free space:"]
    for d in rows[:TOP_N_DATASTORES]:
        lines.append(f"#   {d.name:<38} free {d.free_gb:>9,.0f} / {d.capacity_gb:>9,.0f} GB "
                      f"({d.free_pct:.0f}%)  {d.type}")
    if len(rows) > TOP_N_DATASTORES:
        lines.append(f"#   ... {len(rows) - TOP_N_DATASTORES} more (rerun with --net-filter/--list for the full set)")
    return lines


def _fmt_networks(networks, net_filter=None):
    rows = networks
    matched = [n for n in rows if net_filter and net_filter.lower() in n.name.lower()]
    lines = []
    if net_filter:
        lines.append(f"# Networks matching '{net_filter}' ({len(matched)} of {len(rows)} total):")
        shown = matched or rows
    else:
        lines.append(f"# Networks on this cluster ({len(rows)} total, showing first {TOP_N_NETWORKS}):")
        shown = rows
    for n in shown[:TOP_N_NETWORKS]:
        vlan = f"vlan {n.vlan_id}" if n.vlan_id is not None else "no vlan tag"
        lines.append(f"#   {n.name:<38} {n.type:<12} {vlan}")
    if len(shown) > TOP_N_NETWORKS:
        lines.append(f"#   ... {len(shown) - TOP_N_NETWORKS} more (use --net-filter to narrow)")
    return lines


def _fmt_templates(templates):
    lines = [f"# Templates on this vCenter ({len(templates)} total):"]
    for t in templates:
        lines.append(f"#   {t.name:<32} {t.os_fullname}")
    return lines


def _fmt_folders(folders):
    if not folders:
        return ["# No VM folders found under this datacenter besides the root."]
    lines = [f"# Folders in this datacenter ({len(folders)} total):"]
    for f in folders:
        lines.append(f"#   {f.path}")
    return lines


def _mgmt_candidates(networks):
    return [n for n in networks if "mgmt" in n.name.lower()]


def render_deploy_config(*, vcenter, cluster, datastores, networks, templates,
                          vm_names=(), site=None, role=None, net_filter=None,
                          mgmt_nic=False, folders=(), generated_at=None):
    """Pure function: live discovery data in, YAML form text out. No I/O —
    keeps this testable without a real (or even mock) provider connection."""
    generated_at = generated_at or datetime.now().isoformat(timespec="seconds")

    suggested_name = None
    naming_error = None
    if site and role:
        try:
            suggested_name = NamingStandard().generate(site, role, list(vm_names))
        except NamingError as e:
            naming_error = str(e)

    lines = [
        "# ============================================================",
        "#  VM DEPLOYMENT REQUEST FORM",
        f"#  Generated {generated_at} for vcenter={vcenter} cluster=\"{cluster}\"",
        "#  Regenerate this file whenever you target a different vCenter or",
        "#  cluster — datastores/networks/templates are specific to each.",
        "#  Fill in the <required> fields, save, then tell Claude \"deploy it\".",
        "# ============================================================",
        "",
        "# --- Placement (already chosen) ---",
        f"vcenter: {vcenter}",
        f"cluster: {cluster}",
        "",
        "# --- Template (pick one) ---",
        *_fmt_templates(templates),
        "template: <required>",
        "",
        "# --- Datastore (pick one) ---",
        *_fmt_datastores(datastores),
        "datastore: <required>",
        "",
        "# --- Network (pick one) ---",
        *_fmt_networks(networks, net_filter),
        "network: <required>",
        "",
        "# --- Folder (optional — omit to place the VM alongside its source template) ---",
        *_fmt_folders(folders),
        "#folder: <optional>",
        "",
        "# --- Identity ---",
    ]
    if suggested_name:
        lines.append(f"vm_name: {suggested_name}                   # suggested by the naming standard ({site}/{role}) — edit if needed")
    else:
        lines.append("vm_name: <required>                         # max 15 chars (Windows)")
        if naming_error:
            lines.append(f"                                             # (naming suggestion unavailable: {naming_error})")
        elif not (site or role):
            lines.append("                                             # tip: rerun with --site/--role for a suggested name")
    lines += [
        "",
        "# --- IP configuration (static, applied at first boot via sysprep) ---",
        "ip_address: <required>                # e.g. 10.x.x.x",
        "prefix_length: 24                     # subnet bits, e.g. 24 = 255.255.255.0",
        "gateway: <required>",
        "dns_servers:",
        "  - <required>",
        "  - <optional-second>",
        "#primary_nic_name: Production          # Windows-visible adapter name for this NIC",
        "",
    ]
    if mgmt_nic:
        candidates = _mgmt_candidates(networks)
        lines += [
            "# --- Second NIC: management ---",
            "# No gateway/DNS on this NIC — the primary NIC owns those.",
        ]
        if candidates:
            lines.append(f"# Portgroups with 'mgmt' in the name ({len(candidates)} of {len(networks)} total):")
            for n in candidates[:TOP_N_NETWORKS]:
                vlan = f"vlan {n.vlan_id}" if n.vlan_id is not None else "no vlan tag"
                lines.append(f"#   {n.name:<38} {n.type:<12} {vlan}")
        lines += [
            "additional_networks:",
            "  - <required>                        # management portgroup name",
            "additional_nic_ips:",
            "  - <required>                        # ip/prefix, e.g. 10.x.x.x/24",
            "#nic_name: Management                  # Windows-visible adapter name for this NIC",
            "",
        ]
    else:
        lines += [
            "# --- Second NIC: management (optional — delete this block for a single NIC) ---",
            "# No gateway/DNS on this NIC — the primary NIC owns those.",
            "#additional_networks:",
            "#  - <management-portgroup-name>",
            "#additional_nic_ips:",
            "#  - <ip>/<prefix>                    # e.g. 10.x.x.x/24",
            "#nic_name: Management                  # Windows-visible adapter name for this NIC",
            "",
        ]
    lines += [
        "# --- Domain join ---",
        "join_domain: false                    # true joins AD_DOMAIN at first boot",
        "                                      # (domain, join account & password come from .env.vmdeploy)",
        "",
        "# --- Sizing (optional — omit to inherit the template's CPU/RAM) ---",
        "#cpu_count: 4",
        "#memory_mb: 16384",
        "#additional_disks_gb: [100]           # extra thin-provisioned disks",
        "power_on: true",
        "",
    ]
    return "\n".join(lines)


def _print_list(vcenter_key, provider_cls_hint=None):
    import json
    vcs = json.loads(server.list_vcenters())
    if isinstance(vcs, dict):
        print(f"error: {vcs.get('error', vcs)}", file=sys.stderr)
        sys.exit(1)
    if not vcenter_key:
        print("Registered vCenters:")
        for v in vcs:
            print(f"  {v['key']:<12} {v['name']:<28} {v['host']}")
        print("\nRerun with --vcenter <key> --list to see its clusters.")
        return
    with server.get_provider(vcenter_key) as provider:
        clusters = provider.list_clusters()
    print(f"Clusters on '{vcenter_key}':")
    for c in clusters:
        print(f"  {c.name:<24} hosts={c.host_count:<3} cpu={c.cpu_pct:.0f}% mem={c.memory_pct:.0f}%")
    print("\nRerun with --cluster \"<name>\" to generate the form.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vcenter", help="vCenter key from vcenters.yml (default: registry default)")
    parser.add_argument("--cluster", help="Target cluster name")
    parser.add_argument("--site", help="Naming standard site code (for a suggested vm_name)")
    parser.add_argument("--role", help="Naming standard role code (for a suggested vm_name)")
    parser.add_argument("--net-filter", help="Only list networks whose name contains this substring")
    parser.add_argument("--mgmt-nic", action="store_true",
                         help="Include an active (not commented-out) second/management NIC section")
    parser.add_argument("--output", default="deploy-request.yml", help="Output path (default: deploy-request.yml)")
    parser.add_argument("--list", action="store_true", help="List vCenters (or clusters, with --vcenter) and exit")
    args = parser.parse_args()

    if args.list:
        _print_list(args.vcenter)
        return

    if not args.cluster:
        parser.error("--cluster is required (use --list to see available clusters first)")

    try:
        with server.get_provider(args.vcenter) as provider:
            cluster_names = {c.name for c in provider.list_clusters()}
            if args.cluster not in cluster_names:
                print(f"error: cluster '{args.cluster}' not found on '{args.vcenter or 'default'}'. "
                      f"Available: {', '.join(sorted(cluster_names))}", file=sys.stderr)
                sys.exit(1)
            datastores = provider.list_datastores(args.cluster)
            networks = provider.list_networks(args.cluster)
            templates = provider.list_templates()
            folders = provider.list_folders(args.cluster)
            vm_names = provider.list_vm_names()
    except Exception as e:
        print(f"error: could not query '{args.vcenter or 'default'}': {e}", file=sys.stderr)
        print("Run --list to see registered vCenters, or --vcenter <key> --list for its clusters.",
              file=sys.stderr)
        sys.exit(1)

    text = render_deploy_config(
        vcenter=args.vcenter or "default", cluster=args.cluster,
        datastores=datastores, networks=networks, templates=templates,
        vm_names=vm_names, site=args.site, role=args.role, net_filter=args.net_filter,
        mgmt_nic=args.mgmt_nic, folders=folders,
    )
    Path(args.output).write_text(text, encoding="utf-8")
    print(f"Wrote {args.output} — {len(datastores)} datastores, {len(networks)} networks, "
          f"{len(templates)} templates, {len(folders)} folders for '{args.cluster}' on '{args.vcenter or 'default'}'.")


if __name__ == "__main__":
    main()
