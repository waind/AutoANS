# VM Deployment POC — Demo Run Book

The POC demonstrates the full end-to-end deployment and configuration flow
**with zero connectivity**: vCenter, NetBox and AWX are all simulated inside
the MCP server from JSON sample data (`sample_data/`). When connectivity is
available, each mock swaps for the real backend via an env var — the tools,
the flow, and this demo script do not change.

## Setup

Configuration lives in `.env.vmdeploy` at the repo root (gitignored — copy
`.env.vmdeploy.example` to create it). This file is dedicated to VM deployment;
`.env.awx` belongs to the network device patching project. The server loads it
automatically at startup.

The server auto-selects demo mode when no real backend is configured:

| Backend | Env var | Demo mode when |
|---|---|---|
| Hypervisor | `PROVIDER_MODE=mock` | `VCENTER_HOST` unset |
| IPAM | `IPAM_MODE=mock` | `NETBOX_URL` unset |
| AWX | `AWX_MODE=mock` | `AWX_API_URL` unset |

With vCenter credentials present in `.env.vmdeploy`, keep `PROVIDER_MODE=mock`
in that file to stay in demo mode; delete the line to go live.

Restart Claude Code (or `/mcp` reconnect) so the server picks up config changes.

## Demo 1 — Deploy and configure a Windows SQL server

Say to Claude:

> "Deploy a new SQL server at the SL1 site. Pick the best placement, follow the
> naming standard, allocate an IP, and configure it with domain join and SQL tools."

What happens (all visible as tool calls):

1. `list_clusters` / `list_datastores` / `list_networks` — Claude recommends
   `SL1-PROD-01` + `SL1-VSAN-PROD` + `VLAN120-Servers-Prod`
2. `generate_vm_name(site=sl1, role=sql)` → `sl1advxsqlv02`
   (sequence computed against existing `sl1advxsqlv01`)
3. `allocate_ip(site=sl1, vm_name=sl1advxsqlv02)` → `10.120.10.2` **reserved**
   in NetBox with gateway/DNS/domain details
4. `deploy_vm(template=WIN2022-SQL-TMPL, ... hostname + static IP customization)`
5. `configure_vm(features=["domain-join", "sql-tools", "baseline"])` → AWX job URL
6. `get_job_status(job_id)` polled — stages progress:
   wait for guest → **AD join** → software features → **IPAM reserved → active**

Then show the audit trail:

> "Show the IP allocations for SL1" → `list_ip_allocations` shows the new IP active against the VM.

## Demo 1b — Multiple vCenters (front-end dropdown)

> "Which vCenters can we deploy to?" → `list_vcenters` returns the registry
> (Slough + Manchester in demo mode) — this is the data source for the future
> front end's vCenter dropdown.

> "Deploy a web server at MA1 on the Manchester vCenter" → same pipeline with
> `vcenter="ma1"`: only Manchester clusters are offered, name `ma1advxwebv01`,
> IP from the MA1 prefix. Real vCenters are registered as an array in
> `vcenters.yml` (repo root, gitignored — see vcenters.yml.example); adding
> one is a new array entry, no code.

## Demo 2 — Linux service host (no domain join)

> "Deploy an Ubuntu docker host at SL1 with the docker feature."

Same flow; naming gives `sl1advxdkrv01`, and the AWX stages show the Linux
track: SSH wait → features → IPAM finalize. No AD join stage.

## Demo 3 — Failure and rollback

> "Try to configure it with the iis feature." → structured error: `iis` is
> Windows-only, with the valid Linux feature list.

> "Release the IP for a failed deploy" → `release_ip` removes the reservation
> (and refuses if the IP is already active).

## Demo 4 — Template refresh lifecycle

> "Run a patch refresh on the WIN2022-STD-TMPL template."

1. `convert_template_to_vm` — template becomes a VM
2. `snapshot_vm("pre-update")` — rollback point
3. `power_on_vm` → `get_guest_ip` — maintenance DHCP address
4. `update_template_guest` → AWX job: Windows updates → cleanup → clean shutdown
5. `delete_snapshot` → `convert_vm_to_template` — refreshed template back in service

(If the update job fails: `revert_snapshot` instead, then convert back — nothing lost.)

## Talking points

- **Naming standard is config** — `config/naming.yml`; new site or role = one line, no code.
- **Features are config** — `config/features.yml` is shared between the
  `list_features` tool and the real Ansible playbooks in `playbooks/vm-provisioning/`.
- **The playbooks are real** — what the mock AWX narrates is what
  `provision_windows.yml` / `provision_linux.yml` actually do once connectivity exists.
- **Hypervisor-agnostic** — tools only touch the `HypervisorProvider` interface;
  a future Hyper-V provider slots in without changing the flow (the mock provider
  is itself proof of the abstraction).
- **Swap-in plan**: real NetBox client and AWX REST client implement the same
  `IPAMClient` / `AWXClient` interfaces; `VCENTER_HOST`/`NETBOX_URL`/`AWX_API_URL`
  env vars flip each layer live.
