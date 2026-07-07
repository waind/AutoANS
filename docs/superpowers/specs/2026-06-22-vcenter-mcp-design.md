# vCenter MCP Server — Design Spec

**Date:** 2026-06-22
**Status:** Approved

---

## Overview

A Model Context Protocol (MCP) server that allows an AI agent (or Claude Code) to connect to a VMware vCenter estate, discover available infrastructure resources, and deploy virtual machines from traditional VM templates.

No suitable open-source MCP server exists for this purpose. Existing projects either omit template deployment entirely or falsely advertise it. This server is built from scratch using pyVmomi against the vCenter SOAP API.

---

## Goals

- Deploy VMs from traditional vSphere VM templates (`.vmtx`) via pyVmomi
- Expose resource-aware discovery tools so the AI can recommend optimal placement
- Abstract the hypervisor provider so the vCenter implementation can be swapped in the future (Proxmox, Nutanix, etc.) without changing the MCP tool interface
- Standard deploy parameters: name, cluster, datastore, network, resource pool, CPU, RAM, power-on
- Guest OS customisation (hostname, IP, domain join) is explicitly out of scope — handled by Ansible in Phase 2

---

## Out of Scope (This Build)

- Content library / OVF template deployment
- Guest OS customisation specs
- VM power management (on/off/reset)
- VM deletion
- Ansible integration (Phase 2 — extension points are designed in, not implemented)

---

## Architecture

Three layers with clean separation:

```
MCP Tools (stable public interface)
        ↓
Provider Interface (abstract base class)
        ↓
vCenter Provider (pyVmomi implementation)   ← only layer that changes for new hypervisors
```

MCP tools call only the provider interface. They have no knowledge of pyVmomi, vCenter API calls, or vSphere object types. When migrating to a different hypervisor, a new provider class is written implementing the same interface, and the config is updated to point at it.

---

## Project Structure

```
vcenter-mcp/
├── server.py               # MCP entry point — tool definitions and routing
├── providers/
│   ├── __init__.py
│   ├── base.py             # Abstract HypervisorProvider base class
│   └── vcenter.py          # pyVmomi implementation of HypervisorProvider
├── models.py               # Shared dataclasses: VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployResult
├── config.py               # Env var loading and validation
└── requirements.txt        # mcp, pyVmomi, pydantic
```

---

## Configuration

All configuration via environment variables:

| Variable | Required | Default | Description |
|---|---|---|---|
| `VCENTER_HOST` | Yes | — | vCenter FQDN or IP |
| `VCENTER_USER` | Yes | — | vCenter username (e.g. `administrator@vsphere.local`) |
| `VCENTER_PASSWORD` | Yes | — | vCenter password |
| `VCENTER_PORT` | No | `443` | vCenter HTTPS port |
| `VCENTER_VERIFY_SSL` | No | `true` | Set to `false` for self-signed certs in lab environments |

---

## MCP Tools

### Discovery Tools

#### `list_templates`
Returns all traditional VM templates in the vCenter inventory.

**Parameters:** none

**Returns:** list of `{ name, moid, guest_id, os_fullname }`

---

#### `list_clusters`
Returns all compute clusters with resource utilisation. The AI uses this to recommend the best placement target.

**Parameters:** none

**Returns:** list of `{ name, datacenter, cpu_total_mhz, cpu_used_mhz, cpu_pct, memory_total_mb, memory_used_mb, memory_pct, host_count }`

---

#### `list_datastores(cluster)`
Returns datastores accessible from the specified cluster, sorted by free space descending.

**Parameters:**
- `cluster` (string) — cluster name from `list_clusters`

**Returns:** list of `{ name, capacity_gb, free_gb, free_pct, type }`

---

#### `list_networks(cluster)`
Returns portgroups accessible from the specified cluster.

**Parameters:**
- `cluster` (string) — cluster name

**Returns:** list of `{ name, type, vlan_id }` where type is `standard` or `distributed`

---

#### `list_resource_pools(cluster)`
Returns resource pools within the specified cluster.

**Parameters:**
- `cluster` (string) — cluster name

**Returns:** list of `{ name, cpu_limit_mhz, memory_limit_mb }`. Includes the implicit root pool as `"Resources"`.

---

### Deploy Tool

#### `deploy_vm`
Clones a traditional VM template to a new VM using `CloneVM_Task`.

**Parameters:**

| Parameter | Type | Required | Notes |
|---|---|---|---|
| `template_name` | string | Yes | Must match a name from `list_templates` |
| `vm_name` | string | Yes | Desired VM name — must be unique in vCenter |
| `cluster` | string | Yes | Target cluster from `list_clusters` |
| `datastore` | string | Yes | Target datastore from `list_datastores` |
| `network` | string | Yes | Target portgroup from `list_networks` |
| `resource_pool` | string | No | Defaults to cluster root pool — in vCenter this is named `"Resources"` and always exists |
| `cpu_count` | int | No | Overrides template CPU count if provided |
| `memory_mb` | int | No | Overrides template RAM if provided |
| `power_on` | bool | No | Defaults to `true` |

**Returns:**

```json
{
  "vm_name": "web-server-01",
  "moid": "vm-1042",
  "power_state": "poweredOn",
  "cluster": "Cluster-Prod",
  "datastore": "DS-SSD-01",
  "network": "VLAN-100-Prod",
  "features": []
}
```

The `features` field is intentionally empty — it is the Phase 2 Ansible hook (see Future Extension Points).

---

## Error Handling

All errors are returned as structured MCP error responses so the AI can reason about them:

| Scenario | Response behaviour |
|---|---|
| vCenter unreachable | Message identifies which env var to check |
| Bad credentials | Clear auth failure message |
| Template not found | Lists available template names in the error |
| Datastore full | Reports free space; suggests using `list_datastores` to pick an alternative |
| Cluster resource constrained | Reports utilisation; suggests `list_clusters` to compare |
| VM name already exists | Prompts for a different name |
| Clone task fails | Returns vCenter task error message verbatim |

SSL errors when `VCENTER_VERIFY_SSL=true` surface clearly — lab users are instructed to set the env var to `false`.

---

## Provider Interface (`providers/base.py`)

The abstract class that all hypervisor providers must implement:

```python
class HypervisorProvider(ABC):
    def list_templates(self) -> list[VMTemplate]: ...
    def list_clusters(self) -> list[Cluster]: ...
    def list_datastores(self, cluster: str) -> list[Datastore]: ...
    def list_networks(self, cluster: str) -> list[Network]: ...
    def list_resource_pools(self, cluster: str) -> list[ResourcePool]: ...
    def deploy_vm(self, params: DeployParams) -> DeployResult: ...
```

A future Proxmox provider implements this same interface. The MCP tools in `server.py` are unchanged.

---

## Future Extension Points (Phase 2 — Ansible Integration)

These are design decisions made now to avoid rework when Phase 2 is built. No code is written for these yet.

### Feature Selection

`deploy_vm` already returns `features: []`. In Phase 2:

1. A new `list_features` tool returns available Ansible playbook tags (e.g. `domain-join`, `install-iis`, `install-sql`, `patching-baseline`)
2. The `deploy_vm` call (or a follow-up call) accepts `features: ["domain-join", "install-iis"]`
3. A `run_features(vm_name, features[])` tool invokes the relevant playbooks against the deployed VM

### Provider Hook

`HypervisorProvider` includes a `post_deploy_hook(result: DeployResult)` stub. Phase 2 implements this in the vCenter provider to pass VM metadata (name, MOID, IP once available) to the Ansible invocation layer.

### Ansible Invocation Contract

Ansible will be invoked with:
- Target host: VM name or IP (retrieved post-deploy via VMware tools / guest info)
- Playbook tags: from the `features` selection
- Inventory: dynamically generated from the deploy result

The MCP server does not manage Ansible inventory files — it passes the minimum required variables and delegates execution.

---

## Dependencies

```
mcp>=1.0
pyVmomi>=8.0
pydantic>=2.0
python-dotenv>=1.0
```

Python 3.11+ required.

---

## Not Designed For

- Multi-vCenter federation
- vCenter HA or SDRS
- Distributed vSwitch advanced configuration
- Content library or OVF workflows
- Any operation requiring vCenter 8.0+ exclusive APIs (the design targets 7.0+)
