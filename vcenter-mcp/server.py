import json
import os
import dataclasses
from typing import Optional
from mcp.server.fastmcp import FastMCP
from vcenter.config import VCenterConfig, list_vcenters as registry_vcenters
from vcenter.providers.base import HypervisorProvider
from vcenter.providers.vcenter import VCenterProvider
from vcenter.providers.mock import MockProvider
from vcenter.models import DeployParams, GuestCustomization, AdditionalNicSettings
from vcenter.naming import NamingStandard, NamingError
from vcenter.features import load_features, validate_features, FeatureError
from vcenter.ipam import IPAMClient, MockNetBox, IPAMError
from vcenter.awx import AWXClient, MockAWX, AWXError
from vcenter.exceptions import (
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError, VCenterTaskError, VCenterConnectionError, AuthenticationError,
    DatastoreFullError, InsufficientMemoryError,
)

mcp = FastMCP("vcenter-mcp")


def _provider_mode() -> str:
    # Demo mode by default when no vCenter is configured (vcenters.yml or
    # legacy env vars); set PROVIDER_MODE=mock explicitly to demo regardless.
    return os.getenv("PROVIDER_MODE") or ("vcenter" if registry_vcenters() else "mock")


def get_provider(vcenter: Optional[str] = None) -> HypervisorProvider:
    if _provider_mode() == "mock":
        return MockProvider(vcenter=vcenter)
    return VCenterProvider(VCenterConfig.from_env(vcenter))


def get_ipam() -> IPAMClient:
    mode = os.getenv("IPAM_MODE") or ("netbox" if os.getenv("NETBOX_URL") else "mock")
    if mode == "mock":
        return MockNetBox()
    raise NotImplementedError("Real NetBox client is not built yet — unset IPAM_MODE/NETBOX_URL for demo mode.")


def get_awx() -> AWXClient:
    mode = os.getenv("AWX_MODE") or ("awx" if os.getenv("AWX_API_URL") else "mock")
    if mode == "mock":
        return MockAWX()
    raise NotImplementedError("Real AWX REST client is not built yet — unset AWX_MODE/AWX_API_URL for demo mode.")


def _to_json(obj) -> str:
    if dataclasses.is_dataclass(obj):
        return json.dumps(dataclasses.asdict(obj), indent=2)
    if isinstance(obj, list):
        return json.dumps([dataclasses.asdict(o) if dataclasses.is_dataclass(o) else o for o in obj], indent=2)
    return json.dumps(obj, indent=2)


def _dispatch(tool_name: str, arguments: dict) -> str:
    """Internal dispatcher used by tests and the tool handlers."""
    try:
        provider = get_provider(arguments.get("vcenter"))
        with provider:
            if tool_name == "list_templates":
                return _to_json(provider.list_templates())
            elif tool_name == "list_clusters":
                return _to_json(provider.list_clusters())
            elif tool_name == "list_datastores":
                return _to_json(provider.list_datastores(arguments["cluster"]))
            elif tool_name == "list_networks":
                return _to_json(provider.list_networks(arguments["cluster"]))
            elif tool_name == "list_resource_pools":
                return _to_json(provider.list_resource_pools(arguments["cluster"]))
            elif tool_name == "list_folders":
                return _to_json(provider.list_folders(arguments["cluster"]))
            elif tool_name == "deploy_vm":
                additional_nics = []
                nic_names = arguments.get("additional_nic_names") or []
                for i, entry in enumerate(arguments.get("additional_nic_ips") or []):
                    name = nic_names[i] if i < len(nic_names) else None
                    if isinstance(entry, str) and entry.strip():
                        ip, _, plen = entry.partition("/")
                        additional_nics.append(AdditionalNicSettings(
                            ip_address=ip.strip(),
                            prefix_length=int(plen) if plen.strip() else None,
                            name=name,
                        ))
                    elif isinstance(entry, dict):
                        additional_nics.append(AdditionalNicSettings(
                            ip_address=entry.get("ip_address"),
                            prefix_length=entry.get("prefix_length"),
                            name=entry.get("name") or name,
                        ))
                    else:
                        additional_nics.append(AdditionalNicSettings(name=name))
                customization = None
                if arguments.get("ip_address") or arguments.get("hostname"):
                    customization = GuestCustomization(
                        hostname=arguments.get("hostname") or arguments["vm_name"],
                        ip_address=arguments.get("ip_address"),
                        prefix_length=arguments.get("prefix_length"),
                        gateway=arguments.get("gateway"),
                        dns_servers=arguments.get("dns_servers") or [],
                        domain_suffix=arguments.get("domain_suffix") or os.getenv("AD_DOMAIN"),
                        primary_nic_name=arguments.get("primary_nic_name") or "Production",
                        join_domain=bool(arguments.get("join_domain")),
                        # Join credentials come from .env.vmdeploy, never tool arguments.
                        domain_join_user=os.getenv("AD_JOIN_USER"),
                        domain_join_password=os.getenv("AD_JOIN_PASSWORD"),
                        # Needed for sysprep autoLogon (so the post-customization
                        # RunOnce script actually fires) — from .env.vmdeploy, never
                        # tool arguments. None if the template's local admin has no password.
                        local_admin_password=os.getenv("WINDOWS_LOCAL_ADMIN_PASSWORD"),
                        additional_nics=additional_nics,
                    )
                params = DeployParams(
                    template_name=arguments["template_name"],
                    vm_name=arguments["vm_name"],
                    cluster=arguments["cluster"],
                    datastore=arguments["datastore"],
                    network=arguments["network"],
                    resource_pool=arguments.get("resource_pool", "Resources"),
                    folder=arguments.get("folder"),
                    cpu_count=arguments.get("cpu_count"),
                    memory_mb=arguments.get("memory_mb"),
                    power_on=arguments.get("power_on", True),
                    additional_networks=arguments.get("additional_networks") or [],
                    additional_disks_gb=arguments.get("additional_disks_gb") or [],
                    customization=customization,
                )
                return _to_json(provider.deploy_vm(params))
            elif tool_name == "convert_template_to_vm":
                return _to_json(provider.convert_template_to_vm(arguments["template_name"]))
            elif tool_name == "convert_vm_to_template":
                return _to_json(provider.convert_vm_to_template(arguments["vm_name"]))
            elif tool_name == "snapshot_vm":
                return _to_json(provider.snapshot_vm(arguments["vm_name"], arguments["snapshot_name"]))
            elif tool_name == "revert_snapshot":
                return _to_json(provider.revert_snapshot(arguments["vm_name"], arguments["snapshot_name"]))
            elif tool_name == "delete_snapshot":
                return _to_json(provider.delete_snapshot(arguments["vm_name"], arguments["snapshot_name"]))
            elif tool_name == "power_on_vm":
                return _to_json(provider.power_on_vm(arguments["vm_name"]))
            elif tool_name == "shutdown_vm":
                return _to_json(provider.shutdown_vm(arguments["vm_name"]))
            elif tool_name == "get_guest_ip":
                return _to_json(provider.get_guest_ip(arguments["vm_name"]))
    except TemplateNotFoundError as e:
        return json.dumps({"error": str(e), "available_templates": e.available})
    except VMAlreadyExistsError as e:
        return json.dumps({"error": str(e), "hint": "Choose a different vm_name."})
    except ClusterNotFoundError as e:
        return json.dumps({"error": str(e), "hint": "Use list_clusters to see available clusters."})
    except ResourceNotFoundError as e:
        return json.dumps({"error": str(e)})
    except DatastoreFullError as e:
        return json.dumps({"error": str(e), "hint": "Use list_datastores to find a datastore with more free space."})
    except InsufficientMemoryError as e:
        return json.dumps({"error": str(e), "hint": "Use list_clusters to find a cluster with more available memory."})
    except AuthenticationError as e:
        return json.dumps({"error": str(e), "hint": "Check VCENTER_USER and VCENTER_PASSWORD."})
    except VCenterConnectionError as e:
        return json.dumps({"error": str(e)})
    except VCenterTaskError as e:
        return json.dumps({"error": f"vCenter task failed: {e}"})
    except NotImplementedError:
        return json.dumps({"error": f"The active provider does not support '{tool_name}' yet."})
    except ValueError as e:
        return json.dumps({"error": str(e), "hint": "Use list_vcenters to see registered vCenters."})
    return json.dumps({"error": f"Unknown tool: {tool_name}"})


@mcp.tool()
def list_vcenters() -> str:
    """List registered vCenter instances (key, name, host) — the source for the
    deployment front-end's vCenter dropdown. Pass a key as the 'vcenter'
    parameter on discovery/deploy tools to target that instance."""
    def run():
        if _provider_mode() == "mock":
            return MockProvider().list_vcenters()
        return registry_vcenters()
    return _guarded(run)


@mcp.tool()
def list_templates(vcenter: Optional[str] = None) -> str:
    """List all traditional VM templates in the vCenter inventory."""
    return _dispatch("list_templates", {"vcenter": vcenter})


@mcp.tool()
def list_clusters(vcenter: Optional[str] = None) -> str:
    """List all compute clusters with CPU and RAM utilisation for placement decisions."""
    return _dispatch("list_clusters", {"vcenter": vcenter})


@mcp.tool()
def list_datastores(cluster: str, vcenter: Optional[str] = None) -> str:
    """List datastores accessible from a cluster, sorted by free space descending."""
    return _dispatch("list_datastores", {"cluster": cluster, "vcenter": vcenter})


@mcp.tool()
def list_networks(cluster: str, vcenter: Optional[str] = None) -> str:
    """List portgroups (standard and distributed) accessible from a cluster."""
    return _dispatch("list_networks", {"cluster": cluster, "vcenter": vcenter})


@mcp.tool()
def list_resource_pools(cluster: str, vcenter: Optional[str] = None) -> str:
    """List resource pools within a cluster, including the root pool 'Resources'."""
    return _dispatch("list_resource_pools", {"cluster": cluster, "vcenter": vcenter})


@mcp.tool()
def list_folders(cluster: str, vcenter: Optional[str] = None) -> str:
    """List VM/template folders in the cluster's datacenter, as full paths
    (e.g. "Customers/BAP") for use as deploy_vm's folder parameter."""
    return _dispatch("list_folders", {"cluster": cluster, "vcenter": vcenter})


@mcp.tool()
def deploy_vm(
    template_name: str,
    vm_name: str,
    cluster: str,
    datastore: str,
    network: str,
    resource_pool: str = "Resources",
    folder: Optional[str] = None,
    cpu_count: Optional[int] = None,
    memory_mb: Optional[int] = None,
    power_on: bool = True,
    additional_networks: Optional[list] = None,
    additional_disks_gb: Optional[list] = None,
    additional_nic_ips: Optional[list] = None,
    additional_nic_names: Optional[list] = None,
    hostname: Optional[str] = None,
    ip_address: Optional[str] = None,
    prefix_length: Optional[int] = None,
    gateway: Optional[str] = None,
    dns_servers: Optional[list] = None,
    domain_suffix: Optional[str] = None,
    primary_nic_name: Optional[str] = None,
    join_domain: bool = False,
    vcenter: Optional[str] = None,
) -> str:
    """Deploy a VM from a traditional vSphere template using CloneVM_Task.

    Call list_templates, list_clusters, list_datastores, list_networks,
    list_resource_pools, and list_folders first to discover valid values for
    each parameter.
    folder: destination VM/template folder as a full path (e.g. "Customers/BAP"),
    from list_folders. Omit to place the clone in the same folder as its
    source template (the previous, only behaviour).
    additional_networks: list of extra network names to attach as additional NICs.
    additional_nic_ips: static IPs for those NICs as "ip/prefix" strings (e.g.
    "10.1.1.5/24"), index-aligned with additional_networks. No gateway/DNS —
    non-primary NICs (management) deliberately get address+mask only. Omit an
    entry (or the whole list) for DHCP.
    additional_nic_names: Windows-visible display names for additional NICs
    (e.g. "Management"), index-aligned with additional_networks/additional_nic_ips.
    Defaults to "Management" for the first additional NIC if omitted, "NIC{n}"
    beyond that.
    additional_disks_gb: list of disk sizes in GB to add as thin-provisioned disks.

    Recommended flow: generate_vm_name for the name, allocate_ip for the static
    IP details, then pass hostname/ip_address/prefix_length/gateway/dns_servers/
    domain_suffix here to apply a guest customization spec (sysprep on Windows).
    join_domain=True additionally joins Windows guests to domain_suffix at first
    boot (credentials from AD_JOIN_USER/AD_JOIN_PASSWORD in .env.vmdeploy;
    lands in the default Computers container — OU moves are an Ansible job).
    For Windows guests, WINDOWS_LOCAL_ADMIN_PASSWORD in .env.vmdeploy must match
    the template's local Administrator password, or vSphere sysprep's autoLogon
    won't fire and the post-customization script (NIC rename, IPv6 disable, DNS
    suffix clear, and the domain join above) may never run on first boot.
    primary_nic_name: Windows-visible display name for the primary NIC.
    Defaults to "Production" if omitted.
    After deploy, run configure_vm for software features.
    """
    return _dispatch("deploy_vm", {
        "template_name": template_name,
        "vm_name": vm_name,
        "cluster": cluster,
        "datastore": datastore,
        "network": network,
        "resource_pool": resource_pool,
        "folder": folder,
        "cpu_count": cpu_count,
        "memory_mb": memory_mb,
        "power_on": power_on,
        "additional_networks": additional_networks,
        "additional_disks_gb": additional_disks_gb,
        "additional_nic_ips": additional_nic_ips,
        "additional_nic_names": additional_nic_names,
        "hostname": hostname,
        "ip_address": ip_address,
        "prefix_length": prefix_length,
        "gateway": gateway,
        "dns_servers": dns_servers,
        "domain_suffix": domain_suffix,
        "primary_nic_name": primary_nic_name,
        "join_domain": join_domain,
        "vcenter": vcenter,
    })


# --- Naming, IPAM and configuration tools (Phase 2) ---


def _guarded(fn) -> str:
    """Run fn(), converting deployment-layer errors to structured JSON."""
    try:
        return _to_json(fn())
    except (NamingError, IPAMError, AWXError, FeatureError) as e:
        return json.dumps({"error": str(e)})
    except NotImplementedError as e:
        return json.dumps({"error": str(e)})


@mcp.tool()
def list_sites() -> str:
    """List deployment sites with their naming codes and site network details (prefix, gateway, DNS, AD domain)."""
    def run():
        naming = NamingStandard()
        ipam = get_ipam()
        sites = []
        for code, site in naming.sites.items():
            entry = {"site": code, **site}
            try:
                entry.update(ipam.site_network(code))
            except IPAMError:
                entry["ipam"] = "no prefix defined for this site"
            sites.append(entry)
        return sites
    return _guarded(run)


@mcp.tool()
def list_roles() -> str:
    """List server role codes available in the naming standard (sql, web, app...)."""
    return _guarded(lambda: [{"role": code, **spec} for code, spec in NamingStandard().roles.items()])


@mcp.tool()
def generate_vm_name(site: str, role: str, vcenter: Optional[str] = None) -> str:
    """Generate the next free VM name for a site and role per the naming standard
    (pattern {site}{org}{role}{platform}{seq}, e.g. sl1advxsqlv02). Checks the
    hypervisor inventory and IPAM records for collisions."""
    def run():
        with get_provider(vcenter) as provider:
            existing = list(provider.list_vm_names())
        try:
            existing += [a["description"] for a in get_ipam().list_allocations(site)]
        except IPAMError:
            pass
        name = NamingStandard().generate(site, role, existing)
        return {"vm_name": name, "site": site.lower(), "role": role.lower()}
    return _guarded(run)


@mcp.tool()
def allocate_ip(site: str, vm_name: str) -> str:
    """Reserve the next free static IP for a VM from the site's IPAM (NetBox) prefix.
    Returns ip, prefix_length, gateway, dns and domain for use in deploy_vm.
    The IP stays 'reserved' until provisioning completes, then flips to 'active'."""
    return _guarded(lambda: get_ipam().allocate_ip(site, vm_name))


@mcp.tool()
def release_ip(site: str, ip: str) -> str:
    """Release a reserved IP back to IPAM (use when a deployment fails after allocation)."""
    return _guarded(lambda: get_ipam().release_ip(site, ip))


@mcp.tool()
def list_ip_allocations(site: str) -> str:
    """List current IPAM allocations for a site (reserved and active)."""
    return _guarded(lambda: get_ipam().list_allocations(site))


@mcp.tool()
def list_features() -> str:
    """List post-deploy configuration features (AD join, software roles) that
    configure_vm can apply, with the OS each applies to."""
    return _guarded(lambda: [{"feature": name, **spec} for name, spec in load_features().items()])


@mcp.tool()
def configure_vm(vm_name: str, ip: str, os_type: str, site: str, features: list[str]) -> str:
    """Launch the AWX 'VM Provisioning' workflow against a deployed VM:
    waits for guest connectivity, joins AD (Windows), installs the selected
    features, and finalizes the IPAM record. os_type: 'windows' or 'linux'.
    Poll progress with get_job_status. Idempotent — safe to re-run on failure."""
    def run():
        validate_features(features, os_type)
        return get_awx().launch_workflow("vm-provisioning", {
            "vm_name": vm_name, "ip": ip, "os_type": os_type, "site": site, "features": features,
        })
    return _guarded(run)


@mcp.tool()
def update_template_guest(vm_name: str, ip: str, os_type: str = "windows") -> str:
    """Launch the AWX 'Update Template' job against a template that has been
    converted to a VM and powered on (part of the template refresh lifecycle:
    convert_template_to_vm -> snapshot_vm -> power_on_vm -> this -> shutdown ->
    delete_snapshot -> convert_vm_to_template). Poll with get_job_status."""
    return _guarded(lambda: get_awx().launch_workflow("template-update", {
        "vm_name": vm_name, "ip": ip, "os_type": os_type, "features": [],
    }))


@mcp.tool()
def get_job_status(job_id: int) -> str:
    """Get AWX job status: overall state, per-stage progress, and output log."""
    def run():
        job = get_awx().get_job(job_id)
        # The provisioning playbook's final stage sets the IP active in NetBox;
        # mirror that in the IPAM layer once the workflow reports success.
        ev = job.pop("extra_vars", None) or {}
        if job.get("status") == "successful" and job.get("workflow") == "vm-provisioning" and ev.get("ip"):
            try:
                get_ipam().activate_ip(ev["site"], ev["ip"], ev["vm_name"])
            except IPAMError:
                pass
        return job
    return _guarded(run)


@mcp.tool()
def activate_ip(site: str, ip: str, vm_name: str) -> str:
    """Mark a reserved IP as active in IPAM (normally done by the AWX workflow's
    final stage — exposed for manual correction)."""
    return _guarded(lambda: get_ipam().activate_ip(site, ip, vm_name))


# --- Template lifecycle tools (Phase 2) ---


@mcp.tool()
def convert_template_to_vm(template_name: str, vcenter: Optional[str] = None) -> str:
    """Convert a template to a regular VM so it can be powered on and patched
    (first step of the template refresh lifecycle)."""
    return _dispatch("convert_template_to_vm", {"template_name": template_name, "vcenter": vcenter})


@mcp.tool()
def convert_vm_to_template(vm_name: str, vcenter: Optional[str] = None) -> str:
    """Convert a powered-off VM back into a template (final step of the refresh lifecycle)."""
    return _dispatch("convert_vm_to_template", {"vm_name": vm_name, "vcenter": vcenter})


@mcp.tool()
def snapshot_vm(vm_name: str, snapshot_name: str, vcenter: Optional[str] = None) -> str:
    """Create a named snapshot (rollback point before updating a template VM)."""
    return _dispatch("snapshot_vm", {"vm_name": vm_name, "snapshot_name": snapshot_name, "vcenter": vcenter})


@mcp.tool()
def revert_snapshot(vm_name: str, snapshot_name: str, vcenter: Optional[str] = None) -> str:
    """Revert a VM to a named snapshot (rollback a failed template update)."""
    return _dispatch("revert_snapshot", {"vm_name": vm_name, "snapshot_name": snapshot_name, "vcenter": vcenter})


@mcp.tool()
def delete_snapshot(vm_name: str, snapshot_name: str, vcenter: Optional[str] = None) -> str:
    """Delete a named snapshot (after a successful template update)."""
    return _dispatch("delete_snapshot", {"vm_name": vm_name, "snapshot_name": snapshot_name, "vcenter": vcenter})


@mcp.tool()
def power_on_vm(vm_name: str, vcenter: Optional[str] = None) -> str:
    """Power on a VM."""
    return _dispatch("power_on_vm", {"vm_name": vm_name, "vcenter": vcenter})


@mcp.tool()
def shutdown_vm(vm_name: str, vcenter: Optional[str] = None) -> str:
    """Cleanly shut down the guest OS via VMware Tools."""
    return _dispatch("shutdown_vm", {"vm_name": vm_name, "vcenter": vcenter})


@mcp.tool()
def get_guest_ip(vm_name: str, vcenter: Optional[str] = None) -> str:
    """Get the guest's primary IP address as reported by VMware Tools."""
    return _dispatch("get_guest_ip", {"vm_name": vm_name, "vcenter": vcenter})


if __name__ == "__main__":
    mcp.run()
