# Ansible Network Patching Server — Design Spec

**Date:** 2026-06-05
**Status:** Approved

---

## Overview

An automated network OS/firmware upgrade platform for Cisco devices (IOS/IOS-XE and NX-OS). AWX provides a browser-based UI and job scheduler; NetBox is the source of truth for device inventory. Both services run on an existing Ubuntu server via Docker Compose. The Windows Server is used only as a management workstation (browser access to AWX, SSH to Ubuntu).

---

## Architecture

```
Windows Server (workstation)
  │
  ├── Browser → AWX Web UI (port 80/443)
  └── SSH → Ubuntu Server (management)

Ubuntu Server
  ├── AWX Stack (Docker Compose)
  │     ├── awx_web       — Web UI + REST API (port 80/443)
  │     ├── awx_task      — Ansible runner (cisco.ios + cisco.nxos collections)
  │     ├── postgres      — AWX database (Docker volume)
  │     └── redis         — Message broker
  │
  ├── NetBox Stack (Docker Compose)
  │     ├── netbox        — IPAM/DCIM web app + REST API (port 8000)
  │     ├── netbox-worker — Background job processor
  │     ├── postgres      — NetBox database (Docker volume)
  │     └── redis         — Cache + queue
  │
  ├── /opt/firmware/
  │     ├── ios/          — Cisco IOS/IOS-XE images
  │     └── nxos/         — Cisco NX-OS images
  │
  └── /opt/awx/vault-pass — Ansible Vault password file (mode 600)

Cisco Devices (IOS/IOS-XE/NX-OS)
  └── SSH ← awx_task (playbook execution)
  └── SCP ← awx_task (firmware image transfer)
```

---

## Services

### NetBox (Docker Compose — `/opt/netbox/docker-compose.yml`)

| Service | Purpose |
|---|---|
| `netbox` | Web app, REST API, dynamic inventory plugin endpoint |
| `netbox-worker` | Background jobs (webhooks, reports) |
| `postgres` | NetBox database, persisted via named Docker volume |
| `redis` | Cache and message queue |

- Port 8000 exposed on Ubuntu host
- Dynamic inventory consumed by AWX via the `netbox.netbox.nb_inventory` plugin
- Devices registered in NetBox with platform tag (`ios`, `nxos`) and SSH credentials group

### AWX (Docker Compose — `/opt/awx/docker-compose.yml`)

| Service | Purpose |
|---|---|
| `awx_web` | Browser UI, REST API, job management |
| `awx_task` | Executes Ansible playbooks, holds Cisco collections |
| `postgres` | AWX database (jobs, templates, credentials), Docker volume |
| `redis` | Message broker between awx_web and awx_task |

- Port 80/443 exposed on Ubuntu host
- `awx_task` mounts `/opt/firmware` for SCP access during upgrade jobs
- `awx_task` mounts `/opt/awx/vault-pass` (read-only) for Vault decryption

---

## Inventory

AWX uses a **dynamic inventory source** backed by NetBox via the `netbox.netbox.nb_inventory` plugin.

- Devices in NetBox are tagged with their platform (`ios` or `nxos`) and site
- Inventory groups map directly to playbook targets (`group_vars/ios/`, `group_vars/nxos/`)
- Credentials (SSH username/password or SSH key) are stored in AWX's credential store, encrypted at rest
- Ansible Vault encrypts any secrets stored in the playbook repo (e.g. enable passwords)

---

## Upgrade Workflow

1. **Operator opens AWX** in browser from Windows Server
2. **Selects a Job Template** (e.g. "Upgrade IOS Devices — Site A")
3. **AWX pulls inventory** from NetBox at job start — gets live device list, IPs, and platform
4. **Pre-upgrade check** — playbook SSHes to each device, captures current OS version and free flash space
5. **Firmware transfer** — SCP the target image from `/opt/firmware/ios/` to device flash
6. **MD5 verification** — playbook verifies image integrity on device before proceeding
7. **Boot statement update** — sets the new image as the boot target
8. **Scheduled reload** — device reboots at a maintenance window time (or immediate if approved)
9. **Post-upgrade check** — playbook re-SSHes after reload, confirms new OS version matches target
10. **Job report** — AWX records pass/fail per device; operator reviews in UI

---

## Playbook Structure

```
/opt/awx/projects/network-patching/
├── site.yml                    # Top-level entry point
├── upgrade_ios.yml             # IOS/IOS-XE upgrade playbook
├── upgrade_nxos.yml            # NX-OS upgrade playbook
├── preflight_check.yml         # Pre-upgrade health checks (reusable)
├── group_vars/
│   ├── ios/
│   │   ├── vars.yml            # IOS-specific variables (target version, image filename)
│   │   └── vault.yml           # Encrypted enable passwords
│   └── nxos/
│       ├── vars.yml
│       └── vault.yml
├── inventory/
│   └── netbox.yml              # NetBox dynamic inventory config
└── collections/
    └── requirements.yml        # cisco.ios, cisco.nxos, netbox.netbox
```

---

## Credentials & Secrets

| Secret | Storage | Access |
|---|---|---|
| Device SSH credentials | AWX credential store (encrypted) | Injected at job runtime |
| Device enable passwords | Ansible Vault (`vault.yml` per group) | Decrypted via `/opt/awx/vault-pass` |
| NetBox API token | AWX credential store | Used by inventory plugin |
| Vault password | `/opt/awx/vault-pass` (mode 600, root only) | Mounted read-only into awx_task |

---

## Error Handling

- **Pre-flight failures** (insufficient flash, unreachable device) — job aborts for that device, others continue; operator notified in AWX UI
- **SCP failure** — playbook retries once, then marks device failed and skips reload
- **MD5 mismatch** — image deleted from device flash, job fails for that device; no reload triggered
- **Post-upgrade version mismatch** — flagged as failed in AWX; device left running (safe state)
- All job output retained in AWX for audit review

---

## Ubuntu Server Requirements

| Resource | Minimum |
|---|---|
| RAM | 8 GB (AWX needs ~4 GB, NetBox ~1 GB) |
| Disk | 40 GB+ (OS images can be 500 MB–1 GB each) |
| Docker | 24+ with Docker Compose v2 |
| OS | Ubuntu 22.04 LTS recommended |

---

## Out of Scope (v1)

- Config compliance / drift detection (separate future project)
- Multi-vendor support (Juniper, Palo Alto, Arista)
- Automated rollback (operator-triggered only via AWX)
- GitOps / CI pipeline for playbook changes
