# Network Patching Platform — Revised Design Spec

**Date:** 2026-06-11
**Status:** Approved
**Supersedes:** `docs/superpowers/specs/2026-06-05-ansible-network-patching-design.md`

---

## Overview

An automated network OS/firmware upgrade platform for Cisco IOS/IOS-XE and NX-OS devices. AWX provides a browser-based UI, job scheduler, and credential vault. Oxidized is the single source of truth for device inventory — a scheduled inventory sync pulls the device list from the Oxidized REST API and caches it in AWX. No IPAM solution (NetBox) is required for v1.

The platform runs on an existing Ubuntu server via k3s (lightweight Kubernetes) and the AWX Operator. The Windows Server is used only as a management workstation (browser access to AWX, SSH to Ubuntu).

---

## Architecture

```
Windows Server (workstation)
  │
  ├── Browser → AWX Web UI (port 30080)
  └── SSH     → Ubuntu Server (management)

Ubuntu Server
  └── AWX Stack (k3s + AWX Operator)
        ├── awx_web   — Web UI, REST API, job scheduling
        ├── awx_task  — Ansible runner (cisco.ios + cisco.nxos collections)
        ├── postgres  — AWX database (jobs, inventory cache, credentials)
        └── redis     — Message broker
  └── /opt/firmware/
        ├── ios/      — Cisco IOS/IOS-XE images
        └── nxos/     — Cisco NX-OS images
  └── /opt/awx/vault-pass — Ansible Vault password file (mode 600)

Oxidized Server (existing — no changes)
  └── REST API — device list with hostname, IP, model, group

Cisco Devices (IOS/IOS-XE/NX-OS)
  └── SSH ← awx_task (playbook execution)
  └── SCP ← awx_task (firmware image transfer)
```

---

## Services

### AWX (k3s + AWX Operator)

| Component | Purpose |
|---|---|
| `awx_web` | Browser UI, REST API, job management, inventory cache |
| `awx_task` | Executes Ansible playbooks, holds Cisco collections |
| `postgres` | AWX database (jobs, templates, credentials, inventory), Docker volume |
| `redis` | Message broker between awx_web and awx_task |

- Port 30080 (NodePort) exposed on Ubuntu host
- `awx_task` mounts `/opt/firmware` for SCP access during upgrade jobs
- `awx_task` mounts `/opt/awx/vault-pass` (read-only) for Vault decryption

### NetBox

Not deployed. Removed from scope for v1.

---

## Inventory Strategy

AWX uses a **scheduled inventory sync** backed by the Oxidized REST API.

### How it works

1. AWX inventory source points to `inventory/oxidized.py` in the playbook repo
2. A nightly schedule (02:00) triggers AWX to run the script
3. The script calls the Oxidized API with basic auth credentials (injected from AWX vault as env vars)
4. AWX stores the result in its internal postgres database
5. Patching jobs use this cached inventory — Oxidized does not need to be reachable at patch time
6. After a change control event, an operator clicks **Sync** in AWX to refresh immediately

### Model → Group mapping

| Oxidized model field | Ansible group | Notes |
|---|---|---|
| `ios`, `iosxe` | `ios` | IOS/IOS-XE upgrade playbook |
| `nxos` | `nxos` | NX-OS upgrade playbook |
| `asa` | `asa` | Inventoried only — no upgrade playbook in v1 |
| `firepower` | — | Skipped entirely, logged |
| anything else | — | Skipped, logged |

### oxidized.py inventory script

Located at `playbooks/network-patching/inventory/oxidized.py`. Responsibilities:

1. Read `OXIDIZED_USER` and `OXIDIZED_PASS` from environment variables
2. HTTPS GET to Oxidized `/nodes` endpoint with basic auth
3. Filter devices: only include those with a known model (see mapping table above)
4. Map Oxidized model field to Ansible group
5. Set `ansible_host` to the device IP from Oxidized
6. Output standard Ansible dynamic inventory JSON

---

## Credentials & Secrets

| Secret | Storage | Access |
|---|---|---|
| Oxidized API username | AWX credential store (custom type) | Injected as `OXIDIZED_USER` env var at sync time |
| Oxidized API password | AWX credential store (custom type, secret) | Injected as `OXIDIZED_PASS` env var at sync time |
| Device SSH credentials | AWX credential store (Machine type) | Injected at job runtime |
| Device enable passwords | Ansible Vault (`vault.yml` per group) | Decrypted via `/opt/awx/vault-pass` |
| Vault password | `/opt/awx/vault-pass` (mode 600, root only) | Mounted read-only into awx_task |

### AWX Custom Credential Type — Oxidized API

**Input configuration:**
```yaml
fields:
  - id: oxidized_username
    type: string
    label: Oxidized Username
  - id: oxidized_password
    type: string
    label: Oxidized Password
    secret: true
required:
  - oxidized_username
  - oxidized_password
```

**Injector configuration:**
```yaml
env:
  OXIDIZED_USER: "{{ oxidized_username }}"
  OXIDIZED_PASS: "{{ oxidized_password }}"
```

---

## Playbook Structure

```
playbooks/network-patching/
├── inventory/
│   └── oxidized.py             # Oxidized dynamic inventory script
├── collections/
│   └── requirements.yml        # cisco.ios, cisco.nxos, ansible.netcommon, ansible.utils
├── group_vars/
│   ├── ios/
│   │   ├── vars.yml            # IOS-specific variables (target version, image filename)
│   │   └── vault.yml           # Encrypted enable passwords
│   └── nxos/
│       ├── vars.yml
│       └── vault.yml
├── preflight_check.yml         # Pre-upgrade health checks (version + flash space)
├── upgrade_ios.yml             # IOS/IOS-XE upgrade playbook
├── upgrade_nxos.yml            # NX-OS upgrade playbook
└── site.yml                    # Top-level entry point
```

**Removed vs original plan:** `inventory/netbox.yml`, `group_vars/ios/vault.yml` netbox references, `netbox.netbox` collection.

---

## AWX Configuration Objects

| Object | Type | Details |
|---|---|---|
| Oxidized API | Credential Type (custom) | Username + password → env vars |
| Oxidized Login | Credential | Instance of Oxidized API type |
| Cisco Device SSH | Credential (Machine) | SSH username/password for devices |
| Ansible Vault | Credential (Vault) | Vault password |
| Network Patching | Project | Git repo on Ubuntu, update on launch |
| Network Inventory | Inventory | Source: `inventory/oxidized.py`, nightly schedule |
| Preflight Check | Job Template | Runs `preflight_check.yml`, all devices |
| Upgrade IOS Devices | Job Template | Runs `upgrade_ios.yml`, limit: `ios` group |
| Upgrade NX-OS Devices | Job Template | Runs `upgrade_nxos.yml`, limit: `nxos` group |

---

## Upgrade Workflow

1. **Change control approved** — operator opens AWX, clicks Sync on the inventory source. AWX fetches from Oxidized and caches the updated device list (~5 seconds).
2. **SCP firmware to Ubuntu** — operator copies the target `.bin` to `/opt/firmware/ios/` or `/opt/firmware/nxos/` on the Ubuntu server.
3. **Update target version** — edit `group_vars/ios/vars.yml` (or `nxos`) with the new `target_version` and `target_image`, commit and push to the git repo.
4. **Run Preflight Check** — AWX job checks current OS version and available flash/bootflash space on all devices before any changes are made.
5. **Run Upgrade job** — SCP image to device flash, MD5 verify, set boot statement, schedule reload, wait for device to return, confirm new version matches target. Runs one device at a time (`serial: 1`).
6. **Review in AWX** — job output shows pass/fail per device. All output retained for audit. Failed devices are flagged with reason; the device is left in a safe running state.

---

## Error Handling

| Failure | Behaviour |
|---|---|
| Oxidized API unreachable at sync time | Sync fails with error in AWX; existing cached inventory continues to be used for jobs |
| Device unreachable at job time | Job marks device failed, continues to remaining devices |
| Insufficient flash space | Preflight fails for that device; no image transfer attempted |
| SCP failure | Retries once, then marks device failed; no reload triggered |
| MD5 mismatch | Image deleted from device flash, device marked failed; no reload triggered |
| Post-upgrade version mismatch | Flagged as failed in AWX; device left running (safe state) |

---

## Ubuntu Server Requirements

| Resource | Minimum |
|---|---|
| RAM | 6 GB (AWX on k3s needs ~4 GB) |
| Disk | 40 GB+ (OS images can be 500 MB–1 GB each) |
| Docker | 24+ with Docker Compose v2 |
| k3s | Latest stable |
| OS | Ubuntu 22.04 LTS |

---

## Out of Scope (v1)

- NetBox / IPAM (deferred — can be added later; Oxidized device list can seed it via CSV import)
- ASA upgrade playbooks (ASA is inventoried but not patched in v1)
- Firepower support
- Multi-vendor support (Juniper, Palo Alto, Arista)
- Automated rollback (operator-triggered only via AWX)
- Config compliance / drift detection
- GitOps / CI pipeline for playbook changes
