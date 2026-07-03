# NetBox Foundation + Oxidized Sync — Design Spec (POC)

**Date:** 2026-07-03
**Status:** Approved
**Related:** `docs/superpowers/specs/2026-06-11-network-patching-revised-design.md` (AWX patching platform — unchanged by this spec)

---

## Platform Context

This is sub-project 1 of a unified **infrastructure management platform** covering network devices, servers/VMs, and IPAM. NetBox is the data hub and source of truth; every other tool (frontend, reporting, Ansible/AWX, future consumers) reads it through its REST/GraphQL API. The platform is API-first: nothing is locked into a UI.

Planned sub-projects, each with its own spec → plan → build cycle:

1. **NetBox foundation + Oxidized sync** — *this spec*
2. **NetBox as the frontend** — topology map plugin (`netbox-topology-views`), config-age views, deep links to Oxidized (config content/diffs) and AWX (job templates). Custom UI is built only if NetBox's UI demonstrably falls short.
3. **vCenter → NetBox sync** — server/VM inventory joins the same hub (NetBox Virtualization model)
4. **Server configuration via Ansible/AWX** — reusing the existing AWX platform against NetBox inventory
5. **AWX inventory migration** — network patching switches from `oxidized.py` to NetBox's inventory plugin once NetBox is proven trustworthy

Reporting is deliberately not a component: NetBox export templates and custom scripts cover first-tier reporting, and the API supports Grafana or bespoke tooling later. Good data first; reports are cheap on top of good data.

This spec reverses the v1 decision to drop NetBox (2026-06-11 spec): NetBox returns as the **derived, enriched source of truth**, populated by one-way sync from Oxidized — never by manual entry of device inventory. Oxidized remains the system that talks to devices and holds configs. The existing AWX patching pipeline is untouched.

---

## Overview

Deploy NetBox as a POC on the existing Ubuntu server and build a two-stage sync:

- **Stage 1** pulls the device list and config-backup metadata from the Oxidized REST API into NetBox. No device contact. Runs daily.
- **Stage 2** enriches those NetBox records with live facts (OS version, serial, hardware model) gathered read-only via Ansible through AWX. Runs weekly and on demand.

**POC scope is the 3 allowlisted devices only.** Every other node in Oxidized is a production system and out of bounds — enforced in code, not by convention (see Blast Radius).

---

## Architecture

```
Ubuntu Server (185.203.60.118)
├── k3s / AWX            (existing — untouched)
└── /opt/netbox-docker   (new — self-contained compose stack)
      ├── netbox         (UI + REST/GraphQL API, port 8000, bound to host)
      ├── postgres       (own volume — THE source-of-truth dataset)
      └── redis          (own volume)

Oxidized (existing)  ──API──▶  Stage 1 sync  ──pynetbox──▶  NetBox
3 POC devices        ──SSH──▶  Stage 2 (AWX, read-only facts) ──▶ NetBox
```

### Portability requirements (POC → dedicated box later)

The POC co-locates NetBox with AWX for convenience, but the design must unpick cleanly:

- NetBox runs from the official `netbox-docker` compose project (pinned NetBox version) in its own compose project directory with its own volumes and its own internal Docker network — nothing shared with the k3s/AWX stack
- All cross-service references (sync job → NetBox, sync job → Oxidized, AWX → NetBox) are URLs in configuration, never `localhost` assumptions
- Migration procedure to a dedicated box: restore the postgres volume from backup, bring up the same compose stack, update the NetBox URL in AWX/sync configuration. Nothing else changes.

---

## Data Model

Native NetBox fields are used wherever one exists; custom fields only fill genuine gaps.

| Data | Where it lives | Source |
|---|---|---|
| Device name | native (join key with Oxidized) | Stage 1 |
| Site | native — single site `POC` for now | Stage 1 |
| Device role | native — `router` / `switch` / `firewall` | Stage 1 (mapped from Oxidized model) |
| Manufacturer | native — `Cisco` | Stage 1 |
| Management IP | IPAM `IPAddress` attached to a `mgmt` stub interface, set as primary IP | Stage 1 (seeds IPAM) |
| Oxidized model | custom field `oxidized_model` (ios / iosxe / nxos / asa) | Stage 1 |
| Config last backup | custom field `config_last_backup` (datetime) | Stage 1 (Oxidized last-backup status) |
| OS version | custom field `os_version` (text) | Stage 2 |
| Serial number | native `serial` | Stage 2 |
| Device type (hardware model) | native `device_type` | Stage 2 |
| Staleness | tag `stale` | Stage 1 (device no longer in Oxidized) |

**Config age is computed at read time** from `config_last_backup` (export template / report / API consumer) — never stored, so it can't go stale.

---

## Stage 1 — Oxidized → NetBox Sync

A Python script at `netbox-sync/sync_oxidized.py`:

1. Reads `OXIDIZED_URL`, `OXIDIZED_USER`, `OXIDIZED_PASS`, `NETBOX_URL`, `NETBOX_TOKEN`, `OXIDIZED_HOST_ALLOWLIST` from environment variables (same convention as `playbooks/network-patching/inventory/oxidized.py`)
2. HTTPS GET to the Oxidized `/nodes` endpoint with basic auth
3. Applies the allowlist — devices not on it are never processed
4. For each device, **upserts** into NetBox via `pynetbox`: device record, mgmt interface + IP (primary), role/manufacturer, `oxidized_model`, `config_last_backup`
5. Devices present in NetBox (previously synced) but missing from Oxidized are tagged `stale` — **the sync never deletes**
6. Per-record errors are logged with the device name and the run continues; the job exits non-zero if any record failed

Properties: idempotent (safe to re-run), one-way (Oxidized → NetBox only), additive (no deletes).

**Execution:** AWX job template, scheduled daily, with credentials injected from the AWX credential store — an `Oxidized API` credential (existing custom type) plus a new `NetBox API` custom credential type (`NETBOX_URL`, `NETBOX_TOKEN` env vars). No cron, no creds on disk.

---

## Stage 2 — Live Facts → NetBox

An Ansible playbook `netbox-sync/gather_facts.yml`, run through AWX using the existing `oxidized.py` dynamic inventory (the allowlist is inherited automatically):

- **Strictly read-only:** `cisco.ios.ios_facts` and `cisco.nxos.nxos_facts` only. No config module is loaded anywhere in the play.
- Writes `os_version`, `serial`, and hardware model (`device_type`) to the matching NetBox device via the `netbox.netbox` collection, joined on device name
- A device that is unreachable or fails is marked failed and the run continues to the rest
- Schedule: weekly, plus on-demand before change work

New collection requirement: `netbox.netbox` added to `playbooks/network-patching/collections/requirements.yml`, since Stage 2 runs inside the same AWX project and AWX installs collections from that path.

---

## Security Baseline

Production is the destination; the POC establishes the pattern now and documents the hardening path.

| Concern | POC | Production path |
|---|---|---|
| Secrets | Nothing in the repo (existing practice). NetBox API token scoped to DCIM + IPAM + Extras write only. Oxidized creds read-only. All injected via AWX credential types. | Same pattern — no change needed |
| Network exposure | NetBox on port 8000 bound to the host; ufw restricts access to management IPs | Reverse proxy with TLS in front (one extra container — the compose design leaves the slot). Port 8000 closed externally. |
| Authentication | NetBox local admin account (strong password) | AD/LDAP with group-based roles (read-only operators vs admins), no shared accounts. NetBox supports this natively. |
| Blast radius | `OXIDIZED_HOST_ALLOWLIST` enforced at the inventory/sync layer — both stages inherit it. Stage 2 is read-only. Sync never deletes. | Allowlist widens deliberately, device group by device group |
| Audit | NetBox built-in changelog records every sync write; AWX retains all job output | Same, plus log shipping if required |
| Backups | Nightly `pg_dump` of the NetBox postgres database to a location off the container volume | Off-box backup destination; restore test before production cutover |

---

## Error Handling

| Failure | Behaviour |
|---|---|
| Oxidized API unreachable | Stage 1 fails loudly in AWX; NetBox keeps last-known data |
| NetBox API unreachable | Stage 1/2 fail loudly in AWX; nothing partially deleted (sync is additive) |
| Single record fails to upsert | Logged with device name, run continues, job exits non-zero |
| Device unreachable in Stage 2 | Marked failed in AWX output, run continues to remaining devices |
| Device in NetBox but not in Oxidized | Tagged `stale`, never deleted |
| Name mismatch between systems | Device name is the join key; anything unmatched is reported, never guessed |

---

## Testing

- **Unit (pytest):** `tests/netbox-sync/test_sync_oxidized.py` with mocked Oxidized and NetBox APIs, following the patterns in `tests/inventory/test_oxidized.py`. Must cover: allowlist enforcement (a non-allowlisted device is never written), upsert idempotency (second run makes no duplicate objects), stale-tagging, never-delete behaviour, per-record error continuation.
- **End-to-end (acceptance gate):** against the 3 POC devices — Stage 1 populates NetBox correctly; Stage 2 fills version/serial/model; re-running both changes nothing; the NetBox changelog shows the writes.

---

## Out of Scope (this sub-project)

- Topology map plugin and NetBox-as-frontend configuration (sub-project 2)
- vCenter → NetBox VM sync (sub-project 3)
- Server configuration via Ansible (sub-project 4)
- Migrating AWX's inventory source to NetBox (sub-project 5)
- Reverse proxy / TLS / AD-LDAP auth (production hardening pass — path documented above)
- Any custom UI, reporting tool, or Grafana integration
- Widening beyond the 3 allowlisted POC devices
