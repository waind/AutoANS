# Windows Guest Customization Reliability — Design Spec

**Date:** 2026-07-24
**Status:** Approved
**Component:** `vcenter-mcp` (VM Deployment POC)

---

## Context

This is a reliability/correctness fix to the existing, already-live VM deployment platform (`vcenter-mcp/`), not a new feature. It doesn't affect the earlier NetBox/Oxidized/AWX work in this repo — different sub-project, same repo.

## Incident that prompted this

Deploying `SL1FALMRCAV01` (Windows Server 2025, `SL1_W25_STD_Template`, `sl1_vsi` vCenter) with `join_domain: true` produced a VM stuck at a blank/black console screen for over an hour. Investigation (via `setuperr.log` and manual testing inside the guest) found:

- `[DJOIN.EXE] Unattended Join: NetJoinDomain failed error code is [1355]` (`ERROR_NO_SUCH_DOMAIN`) — the automated domain join, which vSphere runs very early in Windows Setup's **specialize pass**, failed.
- A manual `netdom join` run minutes later, from an interactive session, **succeeded immediately** — proving DNS, network routing, ports, and credentials were all fine. The failure was a **timing race**: the automated join ran before the network stack (and possibly IPv6 configuration processing, which was also throwing errors in the same log around the same time) had fully settled, and there is no retry.
- Separately, the VM's **primary DNS suffix** showed `bapensions.local` — a stale value baked into the template from an unrelated prior customer's build, not touched by the current customization code at all.
- Also flagged during the same investigation: Windows-visible NIC names default to generic `Ethernet0`/`Ethernet1`, and IPv6 remains enabled on all adapters — neither desired.

## Goal

Make Windows guest customization fully reliable and correct for every future deploy: domain join self-heals instead of racing, DNS suffixes are never left stale, NICs get meaningful names, and IPv6 is disabled — all without adding any new delivery mechanism beyond what vSphere's customization API already provides.

---

## Architecture

`_build_customization_spec` (`vcenter-mcp/vcenter/providers/vcenter.py`) changes in four ways, for **Windows deploys only** (Linux `LinuxPrep` path is untouched):

1. **Domain join removed from `Identification.joinDomain` entirely.** Windows identity always uses `joinWorkgroup="WORKGROUP"`, regardless of `join_domain`. The actual join is performed later, by the script in point 4.
2. **Per-adapter and global DNS suffix fields removed.** Stop setting `primary.dnsDomain` and `global_ip.dnsSuffixList` from `domain_suffix`. The `domain_suffix` field itself stays — it's still needed as the domain-to-join value — it's just no longer wired into these two settings.
3. **`autoLogon`/`autoLogonCount` flipped on** (currently `False`/`0` → `True`/`1`) for every Windows deploy, so there is a first interactive logon to trigger RunOnce.
4. **A new self-contained PowerShell script is generated and wired into `Sysprep.guiRunOnce.commandList`**, base64-encoded as a single `powershell -EncodedCommand ...` entry — vSphere's native "run once after first logon" mechanism. No new file-delivery mechanism is introduced.

This applies to **every** Windows deploy, not only domain-joined ones — NIC renaming, IPv6 disable, and DNS suffix clearing are wanted regardless of `join_domain`.

### Why this approach over pushing/executing a script via Guest Operations post-boot

Considered and rejected: polling for VMware Tools readiness ourselves (as `get_guest_ip` already does) and pushing/executing the script externally via the Guest Operations API. That would let the *caller* retry the whole thing on failure, but adds a second delivery mechanism, its own timing/credential complexity, and no benefit over the script retrying internally (see error handling below). `GuiRunOnce` is simpler, already native to the API, and sufficient.

---

## Components

### Data model changes (`vcenter-mcp/vcenter/models.py`)

- `GuestCustomization.primary_nic_name: str = "Production"` — new field.
- `AdditionalNicSettings.name: Optional[str] = None` — new field. Resolution when unset: the first additional NIC defaults to `"Management"`; any further additional NICs default to a generic fallback (e.g. `"NIC3"`, `"NIC4"`, ...). This default resolution happens in the script-builder (point below), not as a dataclass default, since it depends on position.

### New function: `_build_post_customization_script(cust, additional_nics) -> str`

Pure function, returns plain PowerShell source text — deliberately kept separate from `_build_customization_spec` (which only base64-encodes and wires the result into the vim object) so it can be unit-tested as a string, independent of pyVmomi. For every Windows deploy, the generated script:

1. **Renames NICs.** Matches each configured static IP to its actual Windows adapter via `Get-NetIPAddress`, then `Rename-NetAdapter` to the resolved name (primary → `cust.primary_nic_name`, defaulting to `"Production"`; additional NICs → their resolved names per above).
2. **Disables IPv6.** `Disable-NetAdapterBinding -ComponentID ms_tcpip6` on every adapter — unbinds the protocol without removing it (the standard non-destructive method).
3. **Clears DNS suffixes.** Both the per-adapter connection-specific suffix and the system-wide primary DNS suffix (the registry-level value that showed the stale `bapensions.local`) are blanked. This runs regardless of `join_domain` — a clean slate either way. If domain join subsequently succeeds (point 4), Windows will set the correct suffix itself as a normal side effect of joining, overriding the blank value.
4. **Only if `cust.join_domain` is true:** loops checking domain reachability (e.g. resolving the domain's `_ldap._tcp.dc._msdcs.<domain>` SRV record), retrying every 15 seconds for up to 10 minutes before giving up — bounded, not infinite — then performs the join, then restarts the VM automatically on success.
5. **Logs every step** to `C:\Windows\Temp\post-customization.log` — the same kind of log this whole investigation relied on, available without adding any new tooling.

### Form generator changes (`vcenter-mcp/generate_deploy_config.py`)

Add commented, editable fields to the generated YAML form:
- Near Identity: `#primary_nic_name: Production`
- In the management-NIC block (both the active and the commented-out single-NIC variants): `#nic_name: Management`

---

## Data flow

Deploy request → `DeployParams`/`GuestCustomization` (NIC names, no DNS-suffix propagation) → `_build_customization_spec` builds a `Specification` with workgroup identity + autologon + the encoded RunOnce script → template clone applies static IPs (unchanged — this already works correctly) → VM boots → specialize pass completes with **no domain-join attempt at all** (the race is removed, not relocated) → OOBE → automatic first logon (`autoLogonCount: 1`) fires RunOnce → script renames NICs, disables IPv6, clears DNS suffixes, and (if requested) joins the domain reliably → restart.

---

## Error handling

| Failure | Behavior |
|---|---|
| Domain-join loop exhausts its retries/timeout | Logged clearly; VM is left correctly configured (renamed NICs, IPv6 disabled, blank DNS suffix) but in workgroup state, rather than hanging. `get_guest_ip`'s existing FQDN-based success check (unchanged) simply won't show an FQDN — already the signal operators watch for. |
| `Get-NetIPAddress` finds no adapter for a configured IP (shouldn't happen — customization already applied it) | Logged and skipped; does not abort the rest of the script. |
| Script raises an unhandled exception | RunOnce fires once by default; failure is captured in the log file for postmortem, matching the exact manual diagnostic process used for this incident. |

---

## Testing

- Extend the existing offline `_build_customization_spec` tests (`vcenter-mcp/tests/test_deployment.py`, which already call this method directly without a live vCenter connection):
  - Identity is always `joinWorkgroup`, never `joinDomain`, even when `join_domain=True`.
  - `autoLogon`/`autoLogonCount` are set for every Windows deploy (not conditional on `join_domain`).
  - No `dnsDomain`/`dnsSuffixList` values are set anywhere in the returned spec.
- New unit tests directly on `_build_post_customization_script`'s returned text, for various NIC-count/`join_domain` combinations:
  - Correct `Rename-NetAdapter` calls with the right name/IP pairings (primary + each additional NIC, including the generic fallback name for a 3rd+ NIC).
  - IPv6-disable and DNS-suffix-clear commands are always present.
  - The domain-join wait-loop/join/restart block is present only when `join_domain=True`, and absent otherwise.
- Linux (`LinuxPrep`) path: no test changes — confirm existing tests still pass unmodified.

---

## Out of scope

- Linux customization (`LinuxPrep` is unaffected).
- The AWX/Ansible post-deploy configuration phase (separate, already-flagged future work in `project_vm_deployment` memory).
- How static IPs get applied via the customization spec's `IPSettings`/`AdapterMapping` (already works correctly; untouched by this change).
- The `folder` deploy parameter (already fully implemented end-to-end; no changes needed).
- Implementation-time risk to flag: the exact `vim.vm.customization.Sysprep.guiRunOnce` / `GuiUnattended.autoLogon` field shapes should be confirmed against the actually-installed pyVmomi version as the first implementation step, before writing tests around them.
