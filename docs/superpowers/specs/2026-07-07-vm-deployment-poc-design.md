# VM Deployment & Configuration POC — Design Spec

**Date:** 2026-07-07
**Status:** Approved (demo-mode build)

---

## Overview

An end-to-end VM deployment and configuration system, proven first as an **offline demo-mode POC**. The system deploys VMs from hypervisor templates, names them from a site-keyed standard, allocates static IPs from IPAM (NetBox), and hands post-deploy configuration (AD join, software installation) to Ansible via AWX. It also manages the template maintenance lifecycle (convert template → VM, patch, convert back).

Because network connectivity to vCenter, NetBox, and AWX is not yet available, **every external system is simulated behind the same interface the real integration will use**. The demo runs entirely inside the MCP server process. Swapping a mock for the real backend is a config change (`*_MODE` env vars), not a code change.

This is Phase 2 of the vcenter-mcp project and fulfils the extension points reserved in `2026-06-22-vcenter-mcp-design.md`.

---

## Goals

- Demonstrate the full deployment flow live in chat, with zero external connectivity
- Real logic where logic matters (naming, IP allocation, orchestration sequencing); simulated I/O everywhere else
- Windows track: deploy → name → static IP → AD join → software install
- Linux track: deploy → name → static IP → service/software install (no domain join)
- Template refresh lifecycle: convert to VM → snapshot → power on → update (AWX) → shut down → convert back, with snapshot rollback on failure
- Keep the hypervisor abstraction intact for a future Hyper-V provider

## Out of Scope (POC)

- Real vCenter/NetBox/AWX connectivity (interfaces are built; real clients are follow-up work)
- Multi-NIC, IPv6, Linux AD join
- Scheduled/unattended template refresh
- Approval workflows, self-service portal, VM decommissioning
- Hyper-V provider implementation (design-compatible only)

---

## Architecture

```
Claude (chat orchestrator)
        │  MCP tools
        ▼
vcenter-mcp server.py ── stable tool surface
        │
        ├── naming.py     ← naming.yml (site-keyed pattern)      [real logic]
        ├── ipam.py       ← IPAMClient: MockNetBox | NetBox API  [mock now]
        ├── awx.py        ← AWXClient:  MockAWX    | AWX REST    [mock now]
        └── providers/
             ├── base.py      HypervisorProvider ABC (+ lifecycle methods)
             ├── vcenter.py   pyVmomi implementation              [existing]
             └── mock.py      simulated estate                    [mock now]
```

Backend selection via env vars, all defaulting to demo mode when unset:

| Variable | Values | Default |
|---|---|---|
| `PROVIDER_MODE` | `mock` / `vcenter` | `mock` |
| `IPAM_MODE` | `mock` / `netbox` | `mock` |
| `AWX_MODE` | `mock` / `awx` | `mock` |

### End-to-end deployment flow

1. `list_clusters` / `list_datastores` / `list_networks` → placement recommendation
2. `generate_vm_name(site, role, os)` → e.g. `sl1advxsqlv02` (checks hypervisor inventory + IPAM for collisions)
3. `allocate_ip(site, vm_name)` → next free IP in the site's prefix, created as *reserved*
4. `deploy_vm(...)` with guest customization (hostname, IP, gateway, DNS, domain suffix) → clone, customize, power on
5. `configure_vm(vm_name, ip, os, features)` → launches AWX "VM Provisioning" workflow with extra_vars; returns job id/URL
6. `get_job_status(job_id)` → staged progress (wait for guest → domain join → software → IPAM finalize: reserved → active)

AD join happens in Ansible (OU control, credentials in AWX), **not** in the sysprep customization spec. Templates stay non-sysprepped; sysprep happens per-deployment via the customization spec.

### Template refresh flow

`convert_template_to_vm` → `snapshot_vm("pre-update")` → `power_on_vm` → wait for guest IP (DHCP, maintenance only — no IPAM record) → AWX "Update Windows Template" job (win_updates, cleanup, clean shutdown) → on success `delete_snapshot` + `convert_vm_to_template`; on failure `revert_snapshot` + convert back + report job URL. Claude orchestrates the steps via individual MCP tools so each stage is visible in the demo.

---

## Components

### 1. Naming (`vcenter/naming.py` + `config/naming.yml`) — real logic

Site-keyed, pattern-driven config:

```yaml
pattern: "{site}{org}{role}{platform}{seq:02d}"   # → sl1advxsqlv02
org: advx
platform: v
sites:
  sl1:
    description: Slough 1
    netbox_site: slough-1
roles:
  sql: {code: sql, description: SQL Server}
  web: {code: web, description: Web server}
  app: {code: app, description: App server}
  ans: {code: ans, description: Ansible/automation}
```

`generate_vm_name(site, role, os)` validates site/role against config, then finds the lowest free sequence number by checking existing hypervisor inventory names and IPAM descriptions. Adding a site or role is a config edit only. (Field semantics inferred from `sl1advxansv01`; adjust the config, not the code, if the standard differs.)

### 2. IPAM (`vcenter/ipam.py`)

`IPAMClient` interface: `allocate_ip(site, vm_name)`, `release_ip(ip)`, `activate_ip(ip, vm_name)`, `list_allocations(site)`.

`MockNetBox` is a thin reader over `sample_data/ipam.json` (per-site prefixes, gateway, DNS, existing allocations). Allocation returns the next IP not already in the sample allocation list and records it in memory for session coherence. The future `NetBoxClient` implements the same interface against `POST /api/ipam/prefixes/{id}/available-ips/` (reserve) and PATCH (activate), authenticated by API token.

### 3. AWX (`vcenter/awx.py`)

`AWXClient` interface: `launch_workflow(name, extra_vars)`, `get_job(job_id)`.

`MockAWX` returns canned job data from `sample_data/jobs.json`: launching a workflow returns a job id and sample URL; each `get_job` poll steps through the pre-written stage list for that workflow/OS (pending → waiting for guest → domain join → installing features → finalizing IPAM → successful) with sample output lines. Windows stage lists include domain join; Linux ones don't. The future `AWXRestClient` hits `POST /api/v2/workflow_job_templates/{id}/launch/` with an OAuth token.

### 4. Provider lifecycle extensions (`providers/base.py`, `providers/mock.py`)

New methods on `HypervisorProvider` (hypervisor-neutral vocabulary; base provides `NotImplementedError` defaults so the existing vCenter provider stays valid until real implementations are added):

- `convert_template_to_vm(template_name)` / `convert_vm_to_template(vm_name)`
- `snapshot_vm(vm_name, snapshot_name)` / `revert_snapshot` / `delete_snapshot`
- `power_on_vm(vm_name)` / `shutdown_vm(vm_name)` (guest-clean)
- `get_guest_ip(vm_name)`
- `deploy_vm` gains optional `GuestCustomization` (hostname, ip, netmask, gateway, dns, domain_suffix)

`MockProvider` serves a realistic estate from `sample_data/inventory.json`: 2 clusters, datastores, VLAN-tagged networks, templates (`WIN2022-STD-TMPL`, `WIN2022-SQL-TMPL`, `UBUNTU2404-TMPL`), and existing VMs (so name sequencing demonstrates collision handling). Deploys, snapshots, power changes, and template conversions just update the in-memory copy and return sample-shaped JSON results — no simulation engine.

### 5. MCP tools added to `server.py`

`generate_vm_name`, `allocate_ip`, `release_ip`, `list_features`, `configure_vm`, `get_job_status`, `convert_template_to_vm`, `convert_vm_to_template`, `snapshot_vm`, `revert_snapshot`, `delete_snapshot`, `power_on_vm`, `shutdown_vm`, `get_guest_ip`. Existing discovery/deploy tools unchanged apart from the optional customization parameters on `deploy_vm`.

### 6. Features config (`config/features.yml`)

Maps feature names to Ansible roles/tags and OS applicability, e.g. `domain-join` (windows), `baseline` (both), `iis` (windows), `sql-tools` (windows), `docker` (linux), `nginx` (linux). `list_features` reads this file; MockAWX uses it to render job stages — one source of truth shared with the real playbooks.

### 7. Provisioning playbooks (`playbooks/vm-provisioning/`) — real YAML, not executed in demo

- `provision_windows.yml` — localhost play `add_host`s the VM from extra_vars, waits for WinRM 5986, joins AD via `microsoft.ad.membership` (OU from extra_vars), reboots, installs selected features (Chocolatey / `win_package` roles), finalizes NetBox IP to active via `netbox.netbox`
- `provision_linux.yml` — same shape over SSH, no domain join, service roles (docker, nginx)
- `update_windows_template.yml` — `win_updates` install+reboot loop, disk cleanup, clean shutdown
- `collections/requirements.yml` — `microsoft.ad`, `chocolatey.chocolatey`, `netbox.netbox`, `ansible.windows`, `community.windows`

These are shown in the demo as "what AWX will run" and become live once connectivity exists.

---

## Error Handling

- Name collision at clone (race): hypervisor error surfaces; regenerate and retry
- Deploy fails after IP reserved: `release_ip` cleans up the reservation
- Guest unreachable (Tools/WinRM timeout): AWX job fails at a named stage; VM left for diagnosis; `configure_vm` is idempotent and re-runnable
- Template refresh failure: revert snapshot, convert back to template, report job URL
- Mock backends raise the same structured errors the real clients will, so error-path demos are honest

## Security

- NetBox/AWX tokens via gitignored env (same pattern as vCenter creds today); mocks need none
- Guest credentials (local admin, domain-join account, SSH key) exist only in AWX's credential store — never in this repo or the MCP server

## Testing

pytest, matching existing `vcenter-mcp/tests/` style:
- naming: pattern rendering, sequence gap-filling, collision handling, unknown site/role errors
- ipam: next-free allocation, reserve→active transitions, release, exhaustion error
- awx mock: stage progression, windows-vs-linux stage sets, failure injection
- mock provider: deploy uniqueness, customization capture, template convert/snapshot state machine
- server: new tools routed and JSON-shaped correctly

## Future: Hyper-V

MCP tools only touch `HypervisorProvider`; a Hyper-V/SCVMM provider implements the same interface ("template" = golden image; customization via unattend.xml/cloud-init instead of vSphere specs). Naming, IPAM, and the AWX layer are hypervisor-independent. In-guest Ansible is identical.

## Demo artefacts

`vcenter-mcp/DEMO.md` — run book: env setup (mock modes), suggested chat prompts, expected outputs for the deployment demo, the failure/rollback demo, and the template refresh demo.
