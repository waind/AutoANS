---
name: deploying-vms
description: Use when asked to deploy, provision, or troubleshoot a VM through this repo's vcenter-mcp platform — covers the mock-vs-live distinction, cluster-specific placement, static IP/dual-NIC/AD-join customization, and confirming a deploy actually completed.
---

# Deploying VMs (vcenter-mcp)

## Overview
This repo deploys VMs from vSphere templates via `vcenter-mcp/` — an MCP server (`mcp__vcenter__*` tools) backed by importable Python (`server.py`, `vcenter/`). Hostname, static IP(s) and AD domain join are applied via a vSphere sysprep customization spec at first boot — no NetBox/AWX involved in that part.

## STOP: mock vs live — check this first
There is no dry-run flag on the connected `mcp__vcenter__*` tools. If the platform is in **live mode**, every `deploy_vm` call creates a **real VM** in a **real vCenter**.

Check `e:/Scripts/Claude/.env.vmdeploy`:
- `PROVIDER_MODE=vcenter` (or absent, with `vcenters.yml` present) → **LIVE**. Registered vCenters are in `vcenters.yml` (repo root, gitignored); keys are lowercased (`sl1_mgmt`, `sl1_vsi`), each with real credentials.
- `PROVIDER_MODE=mock` → safe offline demo, backed by fictional data in `sample_data/*.json` (site keys `sl1`/`ma1`, clusters like `SL1-PROD-01`). **These do not overlap with the real `vcenters.yml` names** — never substitute one set for the other.

To test safely without touching real infrastructure: don't use the connected MCP tools (no dry-run mode). Instead run `server.py`'s functions directly from `vcenter-mcp/` with `PROVIDER_MODE=mock` forced as a subprocess env var (`python-dotenv` never overrides an already-set var), e.g. `PROVIDER_MODE=mock python -c "import server; ..."`. Never edit `.env.vmdeploy`'s `PROVIDER_MODE` to test something — that changes it for the live connection too.

## What's live vs mock right now
| Capability | Status |
|---|---|
| Discovery, deploy, sysprep customization (hostname, static IP(s), domain join) | **LIVE** |
| `allocate_ip` / IPAM | **MOCK** — no NetBox connected. Get the real static IP from wherever IPAM lives today; pass it straight to `deploy_vm`. |
| `configure_vm` / `get_job_status` (AWX post-deploy config) | **MOCK** — no AWX workflow exists for this yet. Anything beyond domain join is manual for now. |

So a **real deploy today** needs only `deploy_vm` with customization params — skip `allocate_ip`/`configure_vm`, they're demo-only until NetBox/AWX are wired up.

## vCenter prerequisite: service account & role
The account in each `vcenters.yml` entry (`user`/`password`) needs a custom role, **`VM_provisioning`**, assigned at the **top vCenter level** (root, propagates to everything below):

| Category | Privileges granted |
|---|---|
| Datastore | Allocate space, Browse datastore |
| Network | Assign network |
| Resource | Assign virtual machine to resource pool |
| Virtual machine | **All** privileges |

**Security note — this is broader than the platform needs.** The code only ever clones from template, marks templates/VMs, snapshots, powers on/off, applies guest customization, and changes CPU/memory/disk/device config. "Virtual machine: All" additionally grants **Guest Operations** (execute arbitrary commands inside *any* VM on the vCenter via VMware Tools, not just ones this platform deployed) and **Inventory → Remove/Unregister/Move** (delete or unregister *any* VM) — neither of which the code calls. Root-level assignment also means the grant covers every datacenter/cluster on the vCenter, not just the ones actually deployed into.

If tightening this later: scope "Virtual machine" to Provisioning (Clone/Deploy template, Customize guest, Read customization specifications, Mark as template, Mark as virtual machine), Interaction (Power on, Power off only), Configuration (Add new disk, Add or remove device, Change CPU count, Change Memory, Change Settings), and Snapshot management (Create/Remove/Revert) — explicitly leaving Guest Operations and Inventory Remove/Unregister/Move unticked — and assign at the datacenter level with Propagate to children instead of the vCenter root.

## Procedure
1. **Prerequisites**: `vcenters.yml` has the target vCenter; if domain-joining, `.env.vmdeploy` has `AD_DOMAIN`/`AD_JOIN_USER`/`AD_JOIN_PASSWORD` (qualify `AD_JOIN_USER` as `user@domain` — a bare username is the most common sysprep join failure).
2. **Placement**: `list_vcenters` → `list_clusters(vcenter=...)` (skip any with `host_count: 0` — can't deploy there) → `list_datastores`/`list_networks`/`list_folders(cluster=...)`.
3. **Generate the form**: `python generate_deploy_config.py --vcenter <key> --cluster "<name>" --site <site> --role <role> --output deploy-request.yml`. Regenerate whenever the target cluster changes — datastores/networks/templates/folders are cluster-specific. Add `--mgmt-nic` for a dual-NIC deploy (management NIC section becomes active/required); omit it for a single-NIC VM (the default — that section is generated commented-out). Let the user fill in `<required>` fields, or fill them from what they gave you in chat.
4. **Pre-flight validate** against the live discovery data: template exists; `vm_name` unique (case-insensitive), ≤15 chars if Windows; datastore/network belong to the chosen cluster; static IP has `prefix_length` + `gateway`; additional/management NICs get IP + prefix only; `folder` (if given) exists under that cluster's datacenter. There's no dry-run — always check the actual `list_*` output against the form before calling `deploy_vm`, not just what looks plausible.
5. **Confirm with the user before deploying** — this is real infrastructure whenever the platform is live. When deploying a batch of similar VMs, deploy one first as a canary before running the rest, even if the user has pre-authorized the whole batch — catches a bad template/customization choice before it's repeated N times.
6. **Deploy**: `deploy_vm(...)` with `hostname`, `ip_address`/`prefix_length`/`gateway`/`dns_servers`, `additional_networks`/`additional_nic_ips` for a management NIC, `join_domain=true` if applicable, `folder=...` to place it somewhere other than alongside its source template (omit for that default).
7. **Confirm the guest came up**: poll `get_guest_ip(vm_name=..., vcenter=...)` every ~30s for up to ~15 min. Success = `ip` populated **and** `guest_hostname` shows `<name>.<domain>` — that's what proves sysprep *and* domain join both completed, not just that the guest booted. **Don't treat an early check as a failure**: it's normal for guest tools to come up and report the correct IP(s) on all NICs several minutes before sysprep's rename+domain-join reboot cycle finishes — until then `guest_hostname` still shows the template's autogenerated default (e.g. `WIN-XXXXXXXXXXX`), not the target name. Keep polling rather than concluding the customization failed.

## Key tools & files
| Item | Path / tool |
|---|---|
| vCenter registry (live, gitignored) | `vcenters.yml` |
| Deploy config (live, gitignored) | `.env.vmdeploy` |
| Naming standard | `vcenter-mcp/config/naming.yml` |
| Features catalog | `vcenter-mcp/config/features.yml` |
| Form generator | `vcenter-mcp/generate_deploy_config.py` |
| MCP tools (live) | `list_vcenters`, `list_clusters`, `list_datastores`, `list_networks`, `list_folders`, `list_templates`, `generate_vm_name`, `deploy_vm`, `get_guest_ip` |
| MCP tools (mock-only today) | `allocate_ip`, `configure_vm`, `get_job_status` |
| No such tool | there's no MCP tool to list existing VMs directly — confirm a deploy via `get_guest_ip`/`get_job_status`, not an inventory query |

## Common mistakes
| Mistake | Fix |
|---|---|
| Trying to test "in mock mode" via the connected MCP tools | No dry-run switch exists — use direct Python invocation with `PROVIDER_MODE=mock` instead |
| Assuming mock sample data matches real vCenter/cluster names | They're separate fictional datasets — ask the user rather than silently substituting |
| Bare `AD_JOIN_USER` (no domain qualifier) | Use the `user@domain` form |
| Giving the management NIC a gateway or DNS | Only the primary NIC gets those |
| Deploying to a 0-host cluster | Check `host_count` from `list_clusters` first |
| Treating `allocate_ip`/`configure_vm` as real in production | They're mock until NetBox/AWX are connected — source the IP elsewhere, apply post-deploy config manually for now |
| Deploying, then querying `get_guest_ip` in a **separate** `python -c` call and seeing "VM not found" | Mock state (`MockProvider`/`MockNetBox`/`MockAWX`) is in-process only — do deploy-then-confirm inside one script/process, not two invocations |
| Concluding a deploy failed because `guest_hostname` isn't the target name yet | Check `tools_status`/`ip` first — if those are populated, sysprep is likely still mid-reboot-cycle; keep polling before assuming failure |
| Passing a bare folder name when the target folder is nested | `folder` accepts either the full path (`"Customers/BAP"`) or a bare name if it's unambiguous — `list_folders` shows the real paths, prefer those over guessing |
