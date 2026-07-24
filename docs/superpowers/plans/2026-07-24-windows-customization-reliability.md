# Windows Guest Customization Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Windows guest customization in `vcenter-mcp` reliable and correct — domain join self-heals instead of racing vSphere's early "specialize" pass, DNS suffixes are never left stale, NICs get meaningful configurable names, and IPv6 is disabled — all via one PowerShell script run through vSphere's native `GuiRunOnce` mechanism.

**Architecture:** `VCenterProvider._build_customization_spec` stops using the native `Identification.joinDomain` field (which races the network with no retry) and stops setting per-adapter/global DNS suffix fields. Instead it always uses workgroup identity, enables `autoLogon`, and wires a new self-contained PowerShell script (built by a new pure function, `_build_post_customization_script`) into `Sysprep.guiRunOnce.commandList` — vSphere's native "run once after first logon" mechanism. That script renames NICs, disables IPv6, clears stale DNS suffixes, and (if requested) waits for the domain to become reachable before joining and restarting.

**Tech Stack:** Python (pyVmomi `vim.vm.customization.*`), PowerShell (generated script text), pytest.

**Spec:** `docs/superpowers/specs/2026-07-24-windows-customization-reliability-design.md`

## Global Constraints

- Windows deploys only — the Linux (`LinuxPrep`) customization path is untouched by every task in this plan.
- No new file-delivery mechanism — the script travels entirely through vSphere's existing `guiRunOnce.commandList` field, base64-encoded (UTF-16LE, per PowerShell's `-EncodedCommand` requirement).
- Domain-join wait loop: retry every 15 seconds for up to 10 minutes, then give up (bounded, never infinite).
- Log path in the guest: `C:\Windows\Temp\post-customization.log`.
- NIC name defaults: primary → `"Production"`, first additional NIC → `"Management"`, further additional NICs → `"NIC{n}"` where `n` is the 1-based NIC position (e.g. the second additional NIC, third NIC overall, is `"NIC3"`). All overridable.
- Every task's tests run via `pytest vcenter-mcp/tests/<file>.py -v` from the repo root (existing convention — see `_spec_provider()`/`_template()`/`_params()` helpers already in `test_deployment.py`).
- Follow existing code style exactly: dataclasses in `models.py`, pure functions returning vim objects/strings in `vcenter.py`, the `_dispatch` dict-building pattern in `server.py`.

## File Structure

```
vcenter-mcp/
├── vcenter/
│   ├── models.py                    # + GuestCustomization.primary_nic_name, AdditionalNicSettings.name (Task 1)
│   └── providers/
│       └── vcenter.py               # + _build_post_customization_script (Task 2); _build_customization_spec rewired (Task 3)
├── server.py                        # deploy_vm MCP tool + _dispatch: + primary_nic_name/additional_nic_names (Task 4)
├── generate_deploy_config.py         # render_deploy_config: + commented nic-name fields (Task 5)
└── tests/
    ├── test_deployment.py            # Tasks 1, 2, 3, 4 append/modify here
    └── test_generate_deploy_config.py # Task 5 appends here
```

---

### Task 1: NIC-naming fields on the data model

**Files:**
- Modify: `vcenter-mcp/vcenter/models.py`
- Test: `vcenter-mcp/tests/test_deployment.py`

**Interfaces:**
- Consumes: nothing (first task)
- Produces: `GuestCustomization.primary_nic_name: str = "Production"`, `AdditionalNicSettings.name: Optional[str] = None`

- [ ] **Step 1: Write the failing tests**

Append to `vcenter-mcp/tests/test_deployment.py` (near the other `# --- vSphere guest customization spec ---` tests, after `test_customization_rejects_long_windows_name_and_partial_ip`):

```python
def test_guest_customization_defaults_primary_nic_name_to_production():
    cust = GuestCustomization(hostname="x")
    assert cust.primary_nic_name == "Production"
    custom = GuestCustomization(hostname="x", primary_nic_name="Custom-Prod")
    assert custom.primary_nic_name == "Custom-Prod"


def test_additional_nic_settings_name_defaults_to_none():
    from vcenter.models import AdditionalNicSettings
    nic = AdditionalNicSettings(ip_address="10.1.1.1", prefix_length=24)
    assert nic.name is None
    named = AdditionalNicSettings(ip_address="10.1.1.1", prefix_length=24, name="Custom-Mgmt")
    assert named.name == "Custom-Mgmt"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "primary_nic_name or additional_nic_settings_name" -v`
Expected: FAIL with `TypeError: GuestCustomization.__init__() got an unexpected keyword argument 'primary_nic_name'` (and similarly for `AdditionalNicSettings`' `name`)

- [ ] **Step 3: Add the fields**

In `vcenter-mcp/vcenter/models.py`, modify `AdditionalNicSettings`:

```python
@dataclass
class AdditionalNicSettings:
    """Static settings for a non-primary NIC (e.g. management). No gateway or
    DNS — those belong to the primary NIC only. None ip_address means DHCP."""
    ip_address: Optional[str] = None
    prefix_length: Optional[int] = None
    # Windows adapter display name. When None, VCenterProvider._build_post_
    # customization_script resolves a positional default ("Management" for
    # the first additional NIC, "NIC{n}" beyond that) — not here, since the
    # default depends on position among additional_nics.
    name: Optional[str] = None
```

And modify `GuestCustomization` (add the new field after `domain_suffix`, before `additional_nics`):

```python
@dataclass
class GuestCustomization:
    hostname: str
    ip_address: Optional[str] = None
    prefix_length: Optional[int] = None
    gateway: Optional[str] = None
    dns_servers: list[str] = field(default_factory=list)
    domain_suffix: Optional[str] = None
    primary_nic_name: str = "Production"  # Windows adapter display name for the primary NIC
    # Index-aligned with DeployParams.additional_networks
    additional_nics: list[AdditionalNicSettings] = field(default_factory=list)
    # Windows AD join at first boot (sysprep). Joins the default Computers
    # container — vSphere customization cannot target an OU; move via AD/Ansible.
    join_domain: bool = False
    domain_join_user: Optional[str] = None
    domain_join_password: Optional[str] = None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "primary_nic_name or additional_nic_settings_name" -v`
Expected: 2 passed

- [ ] **Step 5: Run the full test file to check for regressions**

Run: `pytest vcenter-mcp/tests/test_deployment.py -v`
Expected: all tests pass (no existing test references these fields yet, so none should be affected)

- [ ] **Step 6: Commit**

```bash
git add vcenter-mcp/vcenter/models.py vcenter-mcp/tests/test_deployment.py
git commit -m "feat: add primary_nic_name and AdditionalNicSettings.name fields"
```

---

### Task 2: `_build_post_customization_script` — the PowerShell generator

**Files:**
- Modify: `vcenter-mcp/vcenter/providers/vcenter.py`
- Test: `vcenter-mcp/tests/test_deployment.py`

**Interfaces:**
- Consumes: `GuestCustomization.primary_nic_name`, `AdditionalNicSettings.name` (Task 1); `GuestCustomization.ip_address`, `.additional_nics`, `.join_domain`, `.domain_suffix`, `.domain_join_user`, `.domain_join_password`
- Produces: `VCenterProvider._build_post_customization_script(cust: GuestCustomization) -> str` — returns plain PowerShell source text (not yet wired into the customization spec — that's Task 3)

- [ ] **Step 1: Write the failing tests**

Append to `vcenter-mcp/tests/test_deployment.py`:

```python
# --- post-customization script (NIC rename, IPv6 disable, DNS suffix clear, domain join) ---

def test_post_customization_script_renames_nics_by_matching_ip():
    from vcenter.models import AdditionalNicSettings
    cust = GuestCustomization(
        hostname="x", ip_address="10.1.1.5",
        additional_nics=[AdditionalNicSettings(ip_address="10.2.2.5", prefix_length=24)],
    )
    script = _spec_provider()._build_post_customization_script(cust)
    assert "'10.1.1.5'" in script
    assert "-NewName 'Production'" in script
    assert "'10.2.2.5'" in script
    assert "-NewName 'Management'" in script


def test_post_customization_script_third_nic_gets_generic_fallback_name():
    from vcenter.models import AdditionalNicSettings
    cust = GuestCustomization(
        hostname="x", ip_address="10.1.1.5",
        additional_nics=[
            AdditionalNicSettings(ip_address="10.2.2.5", prefix_length=24),
            AdditionalNicSettings(ip_address="10.3.3.5", prefix_length=24),
        ],
    )
    script = _spec_provider()._build_post_customization_script(cust)
    assert "-NewName 'Management'" in script
    assert "-NewName 'NIC3'" in script


def test_post_customization_script_respects_custom_nic_names():
    from vcenter.models import AdditionalNicSettings
    cust = GuestCustomization(
        hostname="x", ip_address="10.1.1.5", primary_nic_name="Custom-Prod",
        additional_nics=[AdditionalNicSettings(ip_address="10.2.2.5", prefix_length=24, name="Custom-Mgmt")],
    )
    script = _spec_provider()._build_post_customization_script(cust)
    assert "-NewName 'Custom-Prod'" in script
    assert "-NewName 'Custom-Mgmt'" in script


def test_post_customization_script_always_disables_ipv6_and_clears_dns_suffix():
    cust = GuestCustomization(hostname="x", ip_address="10.1.1.5")
    script = _spec_provider()._build_post_customization_script(cust)
    assert "Disable-NetAdapterBinding -ComponentID ms_tcpip6" in script
    assert "Set-DnsClientGlobalSetting -SuffixSearchList @()" in script
    assert "'NV Domain'" in script
    assert "Add-Computer" not in script  # no join_domain requested


def test_post_customization_script_joins_domain_with_wait_and_restart():
    cust = GuestCustomization(
        hostname="x", ip_address="10.1.1.5", join_domain=True,
        domain_suffix="ad.advancedito.com", domain_join_user="svc@ad.advancedito.com",
        domain_join_password="pw",
    )
    script = _spec_provider()._build_post_customization_script(cust)
    assert "$domain = 'ad.advancedito.com'" in script
    assert "_ldap._tcp.dc._msdcs.$domain" in script
    assert "Add-Computer -DomainName $domain -Credential $cred -Restart -Force" in script
    assert "AddMinutes(10)" in script
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k post_customization_script -v`
Expected: FAIL with `AttributeError: 'VCenterProvider' object has no attribute '_build_post_customization_script'`

- [ ] **Step 3: Write the implementation**

In `vcenter-mcp/vcenter/providers/vcenter.py`, add this new method directly above `_build_customization_spec` (i.e. before line 326, `def _build_customization_spec`):

```python
    def _build_post_customization_script(self, cust: "GuestCustomization") -> str:
        """PowerShell run once at first logon (vSphere GuiRunOnce) to do what the
        native customization API cannot: rename NICs, disable IPv6, clear stale
        DNS suffixes, and (if requested) join the domain with retry — replacing
        the racy Identification.joinDomain path, which fails during Windows
        Setup's early "specialize" pass before networking has reliably settled,
        with no retry on failure. See
        docs/superpowers/specs/2026-07-24-windows-customization-reliability-design.md.
        """
        nic_names = []
        if cust.ip_address:
            nic_names.append((cust.ip_address, cust.primary_nic_name))
        for i, nic in enumerate(cust.additional_nics):
            if nic.ip_address:
                default_name = "Management" if i == 0 else f"NIC{i + 2}"
                nic_names.append((nic.ip_address, nic.name or default_name))

        lines = [
            "$ErrorActionPreference = 'Continue'",
            "$log = 'C:\\Windows\\Temp\\post-customization.log'",
            "function Log($msg) { \"$(Get-Date -Format o)  $msg\" | Out-File -FilePath $log -Append }",
            "Log 'post-customization script starting'",
            "",
            "# --- Rename NICs by matching their configured static IP ---",
        ]
        for ip, name in nic_names:
            lines += [
                f"$adapter = Get-NetIPAddress -IPAddress '{ip}' -ErrorAction SilentlyContinue | "
                f"Select-Object -First 1 -ExpandProperty InterfaceAlias",
                "if ($adapter) {",
                f"    Rename-NetAdapter -Name $adapter -NewName '{name}' -ErrorAction SilentlyContinue",
                f"    Log 'renamed adapter with IP {ip} to {name}'",
                "} else {",
                f"    Log 'WARNING: no adapter found with IP {ip} - skipping rename to {name}'",
                "}",
            ]

        lines += [
            "",
            "# --- Disable IPv6 on every adapter ---",
            "Get-NetAdapter | Disable-NetAdapterBinding -ComponentID ms_tcpip6 -ErrorAction SilentlyContinue",
            "Log 'disabled IPv6 binding on all adapters'",
            "",
            "# --- Clear DNS suffixes (per-adapter and system-wide primary) ---",
            "Set-DnsClientGlobalSetting -SuffixSearchList @()",
            "Get-NetAdapter | ForEach-Object { "
            "Set-DnsClient -InterfaceIndex $_.IfIndex -ConnectionSpecificSuffix '' -ErrorAction SilentlyContinue }",
            "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters' -Name 'Domain' -Value ''",
            "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters' -Name 'NV Domain' -Value ''",
            "Log 'cleared per-adapter and primary DNS suffixes'",
        ]

        if cust.join_domain:
            lines += [
                "",
                "# --- Wait for the domain to become reachable, then join and restart ---",
                f"$domain = '{cust.domain_suffix}'",
                f"$joinUser = '{cust.domain_join_user}'",
                f"$joinPass = ConvertTo-SecureString '{cust.domain_join_password}' -AsPlainText -Force",
                "$cred = New-Object System.Management.Automation.PSCredential($joinUser, $joinPass)",
                "$deadline = (Get-Date).AddMinutes(10)",
                "$joined = $false",
                "while ((Get-Date) -lt $deadline) {",
                "    try {",
                "        $result = Resolve-DnsName -Name \"_ldap._tcp.dc._msdcs.$domain\" -Type SRV -ErrorAction Stop",
                "        if ($result) {",
                "            Log 'domain controller found via SRV record, attempting join'",
                "            Add-Computer -DomainName $domain -Credential $cred -Restart -Force",
                "            $joined = $true",
                "            break",
                "        }",
                "    } catch {",
                "        Log \"domain not yet reachable: $($_.Exception.Message)\"",
                "    }",
                "    Start-Sleep -Seconds 15",
                "}",
                "if (-not $joined) { Log 'ERROR: gave up waiting for domain after 10 minutes - VM left in workgroup' }",
            ]

        lines.append("Log 'post-customization script complete'")
        return "\n".join(lines)

```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k post_customization_script -v`
Expected: 5 passed

- [ ] **Step 5: Run the full test file to check for regressions**

Run: `pytest vcenter-mcp/tests/test_deployment.py -v`
Expected: all tests pass

- [ ] **Step 6: Commit**

```bash
git add vcenter-mcp/vcenter/providers/vcenter.py vcenter-mcp/tests/test_deployment.py
git commit -m "feat: add _build_post_customization_script (NIC rename, IPv6 disable, DNS suffix clear, self-healing domain join)"
```

---

### Task 3: Wire the script into `_build_customization_spec`

**Files:**
- Modify: `vcenter-mcp/vcenter/providers/vcenter.py`
- Test: `vcenter-mcp/tests/test_deployment.py`

**Interfaces:**
- Consumes: `_build_post_customization_script` (Task 2)
- Produces: modified `_build_customization_spec` behavior — Windows identity is always `joinWorkgroup="WORKGROUP"`; `autoLogon`/`autoLogonCount` always on for Windows; `guiRunOnce.commandList` carries the encoded script; no `dnsDomain`/`dnsSuffixList` values are ever set

- [ ] **Step 1: Write the failing/modified tests**

In `vcenter-mcp/tests/test_deployment.py`, **replace** `test_windows_domain_join_identity` (the existing test asserting `ident.joinDomain == "ad.advancedito.com"`) with:

```python
def test_windows_domain_join_uses_workgroup_identity_and_runonce_script():
    import base64
    from vcenter.exceptions import VCenterTaskError
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest"),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1", domain_suffix="ad.advancedito.com",
                join_domain=True, domain_join_user="svc_join@ad.advancedito.com",
                domain_join_password="pw"),
    )
    ident = spec.identity.identification
    # Identity is always workgroup — Identification.joinDomain races the
    # network during Windows Setup's early specialize pass and cannot retry.
    # The real join happens post-boot via the GuiRunOnce script instead.
    assert ident.joinWorkgroup == "WORKGROUP"
    assert ident.joinDomain is None
    assert spec.identity.guiUnattended.autoLogon is True
    assert spec.identity.guiUnattended.autoLogonCount == 1
    assert len(spec.identity.guiRunOnce.commandList) == 1
    command = spec.identity.guiRunOnce.commandList[0]
    assert command.startswith("powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand ")
    encoded = command.rsplit(" ", 1)[-1]
    decoded = base64.b64decode(encoded).decode("utf-16-le")
    assert "Add-Computer -DomainName $domain -Credential $cred -Restart -Force" in decoded

    with pytest.raises(VCenterTaskError, match="AD_JOIN_USER"):
        _spec_provider()._build_customization_spec(
            _template("windows2019srvNext_64Guest"),
            _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                    gateway="10.120.10.1", domain_suffix="ad.advancedito.com",
                    join_domain=True))
```

Modify `test_windows_customization_spec` to add two assertions (append these two lines right after the existing `assert spec.identity.identification.joinWorkgroup == "WORKGROUP"` line):

```python
    assert spec.identity.guiUnattended.autoLogon is True
    assert spec.identity.guiUnattended.autoLogonCount == 1
```

Add a new test asserting DNS suffixes are never set, placed anywhere in the customization-spec test section:

```python
def test_customization_spec_never_sets_dns_suffix():
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest"),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1", domain_suffix="ad.advancedito.com"),
    )
    assert spec.globalIPSettings.dnsSuffixList in (None, [])
    assert spec.nicSettingMap[0].adapter.dnsDomain is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "domain_join or windows_customization_spec or never_sets_dns_suffix" -v`
Expected: FAIL — `test_windows_domain_join_uses_workgroup_identity_and_runonce_script` fails with `AttributeError: 'Identification' object has no attribute 'joinWorkgroup'` or an assertion mismatch (current code sets `joinDomain`, not `joinWorkgroup`, when `join_domain=True`); `test_windows_customization_spec` fails on the new `autoLogon is True` assertion (currently `False`); `test_customization_spec_never_sets_dns_suffix` fails (currently `dnsDomain`/`dnsSuffixList` ARE set)

- [ ] **Step 3: Add the `base64` import**

In `vcenter-mcp/vcenter/providers/vcenter.py`, modify the top of the file:

```python
import base64
import ipaddress
import ssl
import time
```

- [ ] **Step 4: Rewrite the Windows identity block**

In `vcenter-mcp/vcenter/providers/vcenter.py`, replace this block (originally lines 343–371, the `if cust.join_domain: ... else: ...` through the end of the `identity = vim.vm.customization.Sysprep(...)` call):

```python
            if cust.join_domain:
                if not (cust.domain_suffix and cust.domain_join_user and cust.domain_join_password):
                    raise VCenterTaskError(
                        "Domain join requires domain_suffix plus AD_JOIN_USER/AD_JOIN_PASSWORD "
                        "in .env.vmdeploy."
                    )
                identification = vim.vm.customization.Identification(
                    joinDomain=cust.domain_suffix,
                    domainAdmin=cust.domain_join_user,
                    domainAdminPassword=vim.vm.customization.Password(
                        plainText=True, value=cust.domain_join_password,
                    ),
                )
            else:
                identification = vim.vm.customization.Identification(joinWorkgroup="WORKGROUP")
            identity = vim.vm.customization.Sysprep(
                guiUnattended=vim.vm.customization.GuiUnattended(
                    autoLogon=False,
                    autoLogonCount=0,
                    timeZone=self._SYSPREP_TIMEZONE_GMT,
                ),
                identification=identification,
                userData=vim.vm.customization.UserData(
                    computerName=vim.vm.customization.FixedName(name=cust.hostname),
                    fullName="Advanced ITO",
                    orgName="Advanced ITO",
                    productId="",
                ),
            )
```

with:

```python
            if cust.join_domain and not (cust.domain_suffix and cust.domain_join_user and cust.domain_join_password):
                raise VCenterTaskError(
                    "Domain join requires domain_suffix plus AD_JOIN_USER/AD_JOIN_PASSWORD "
                    "in .env.vmdeploy."
                )
            # Identity is always workgroup — Identification.joinDomain runs during
            # Windows Setup's early "specialize" pass, before networking has
            # reliably settled, and cannot retry on failure. The real join (when
            # requested) happens post-boot instead, via the GuiRunOnce script
            # below, which waits for the domain and retries.
            identification = vim.vm.customization.Identification(joinWorkgroup="WORKGROUP")
            script = self._build_post_customization_script(cust)
            encoded_script = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            identity = vim.vm.customization.Sysprep(
                guiUnattended=vim.vm.customization.GuiUnattended(
                    autoLogon=True,
                    autoLogonCount=1,
                    timeZone=self._SYSPREP_TIMEZONE_GMT,
                ),
                identification=identification,
                userData=vim.vm.customization.UserData(
                    computerName=vim.vm.customization.FixedName(name=cust.hostname),
                    fullName="Advanced ITO",
                    orgName="Advanced ITO",
                    productId="",
                ),
                guiRunOnce=vim.vm.customization.GuiRunOnce(
                    commandList=[
                        f"powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded_script}"
                    ],
                ),
            )
```

- [ ] **Step 5: Remove the per-adapter DNS suffix assignment**

In the same file, remove this line (it directly follows `primary.dnsServerList = list(cust.dns_servers)` inside the `if cust.ip_address:` block):

```python
            if cust.domain_suffix:
                primary.dnsDomain = cust.domain_suffix
```

So that block reads:

```python
            if cust.dns_servers:
                primary.dnsServerList = list(cust.dns_servers)
```

- [ ] **Step 6: Remove the global DNS suffix list assignment**

In the same file, remove this line from the `GlobalIPSettings` construction:

```python
        if cust.domain_suffix:
            global_ip.dnsSuffixList = [cust.domain_suffix]
```

So that block reads:

```python
        global_ip = vim.vm.customization.GlobalIPSettings()
        if cust.dns_servers:
            global_ip.dnsServerList = list(cust.dns_servers)
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "domain_join or windows_customization_spec or never_sets_dns_suffix" -v`
Expected: all pass

- [ ] **Step 8: Run the full test file to check for regressions**

Run: `pytest vcenter-mcp/tests/test_deployment.py -v`
Expected: all tests pass (in particular `test_second_nic_static_without_gateway`, `test_customization_adapter_per_nic`, and `test_customization_rejects_long_windows_name_and_partial_ip` must still pass unmodified — they don't assert on identity/DNS-suffix fields, so should be unaffected)

- [ ] **Step 9: Commit**

```bash
git add vcenter-mcp/vcenter/providers/vcenter.py vcenter-mcp/tests/test_deployment.py
git commit -m "feat: wire post-customization script into GuiRunOnce; remove racy joinDomain and stale DNS suffix fields"
```

---

### Task 4: Expose NIC names through the `deploy_vm` MCP tool

**Files:**
- Modify: `vcenter-mcp/server.py`
- Test: `vcenter-mcp/tests/test_deployment.py`

**Interfaces:**
- Consumes: `GuestCustomization.primary_nic_name`, `AdditionalNicSettings.name` (Task 1)
- Produces: `deploy_vm(..., primary_nic_name: Optional[str] = None, additional_nic_names: Optional[list] = None, ...)` — new MCP tool parameters; `_dispatch("deploy_vm", ...)` populates them onto the constructed customization objects

- [ ] **Step 1: Write the failing tests**

Append to `vcenter-mcp/tests/test_deployment.py` (near `test_deploy_domain_defaults_from_env`):

```python
def test_deploy_threads_nic_names_through_dispatch():
    import server
    from unittest.mock import MagicMock, patch
    from vcenter.models import DeployResult
    provider = MagicMock()
    provider.__enter__ = lambda s: provider
    provider.__exit__ = MagicMock(return_value=False)
    provider.deploy_vm.return_value = DeployResult(
        vm_name="x", moid="vm-1", power_state="poweredOn",
        cluster="C", datastore="D", network="N")
    with patch("server.get_provider", return_value=provider):
        server._dispatch("deploy_vm", {
            "template_name": "T", "vm_name": "x", "cluster": "C",
            "datastore": "D", "network": "N",
            "hostname": "x", "ip_address": "10.0.0.5", "prefix_length": 24,
            "gateway": "10.0.0.1",
            "primary_nic_name": "Custom-Prod",
            "additional_networks": ["MGMT_VLAN"],
            "additional_nic_ips": ["10.1.1.5/24"],
            "additional_nic_names": ["Custom-Mgmt"],
        })
    params = provider.deploy_vm.call_args[0][0]
    assert params.customization.primary_nic_name == "Custom-Prod"
    assert params.customization.additional_nics[0].name == "Custom-Mgmt"


def test_deploy_nic_names_default_when_omitted():
    import server
    from unittest.mock import MagicMock, patch
    from vcenter.models import DeployResult
    provider = MagicMock()
    provider.__enter__ = lambda s: provider
    provider.__exit__ = MagicMock(return_value=False)
    provider.deploy_vm.return_value = DeployResult(
        vm_name="x", moid="vm-1", power_state="poweredOn",
        cluster="C", datastore="D", network="N")
    with patch("server.get_provider", return_value=provider):
        server._dispatch("deploy_vm", {
            "template_name": "T", "vm_name": "x", "cluster": "C",
            "datastore": "D", "network": "N",
            "hostname": "x", "ip_address": "10.0.0.5", "prefix_length": 24,
            "gateway": "10.0.0.1",
        })
    params = provider.deploy_vm.call_args[0][0]
    assert params.customization.primary_nic_name == "Production"
    assert params.customization.additional_nics == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "nic_names_through_dispatch or nic_names_default_when_omitted" -v`
Expected: FAIL — `test_deploy_threads_nic_names_through_dispatch` fails because `_dispatch` doesn't read `primary_nic_name`/`additional_nic_names` yet (assertion mismatch: `params.customization.primary_nic_name == "Production"` instead of `"Custom-Prod"`, since the field already defaults per Task 1 but nothing populates it from arguments yet)

- [ ] **Step 3: Wire the fields through `_dispatch`**

In `vcenter-mcp/server.py`, replace the `additional_nics` loop and `GuestCustomization` construction inside the `elif tool_name == "deploy_vm":` branch:

```python
                additional_nics = []
                for entry in arguments.get("additional_nic_ips") or []:
                    if isinstance(entry, str) and entry.strip():
                        ip, _, plen = entry.partition("/")
                        additional_nics.append(AdditionalNicSettings(
                            ip_address=ip.strip(),
                            prefix_length=int(plen) if plen.strip() else None,
                        ))
                    elif isinstance(entry, dict):
                        additional_nics.append(AdditionalNicSettings(
                            ip_address=entry.get("ip_address"),
                            prefix_length=entry.get("prefix_length"),
                        ))
                    else:
                        additional_nics.append(AdditionalNicSettings())
                customization = None
                if arguments.get("ip_address") or arguments.get("hostname"):
                    customization = GuestCustomization(
                        hostname=arguments.get("hostname") or arguments["vm_name"],
                        ip_address=arguments.get("ip_address"),
                        prefix_length=arguments.get("prefix_length"),
                        gateway=arguments.get("gateway"),
                        dns_servers=arguments.get("dns_servers") or [],
                        domain_suffix=arguments.get("domain_suffix") or os.getenv("AD_DOMAIN"),
                        join_domain=bool(arguments.get("join_domain")),
                        # Join credentials come from .env.vmdeploy, never tool arguments.
                        domain_join_user=os.getenv("AD_JOIN_USER"),
                        domain_join_password=os.getenv("AD_JOIN_PASSWORD"),
                        additional_nics=additional_nics,
                    )
```

with:

```python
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
                        additional_nics=additional_nics,
                    )
```

- [ ] **Step 4: Add the parameters to the `deploy_vm` MCP tool signature**

In `vcenter-mcp/server.py`, modify the `deploy_vm` function signature (currently lines 213–235):

```python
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
    hostname: Optional[str] = None,
    ip_address: Optional[str] = None,
    prefix_length: Optional[int] = None,
    gateway: Optional[str] = None,
    dns_servers: Optional[list] = None,
    domain_suffix: Optional[str] = None,
    join_domain: bool = False,
    vcenter: Optional[str] = None,
) -> str:
```

with:

```python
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
```

Then add two lines to its docstring, directly after the existing `additional_nic_ips:` docstring line:

```python
    additional_nic_names: Windows-visible display names for additional NICs
    (e.g. "Management"), index-aligned with additional_networks/additional_nic_ips.
    Defaults to "Management" for the first additional NIC if omitted, "NIC{n}"
    beyond that.
```

And add one line directly after the `join_domain=True additionally joins...` docstring paragraph:

```python
    primary_nic_name: Windows-visible display name for the primary NIC.
    Defaults to "Production" if omitted.
```

Then modify the `_dispatch` call at the end of the function to include the two new arguments:

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest vcenter-mcp/tests/test_deployment.py -k "nic_names_through_dispatch or nic_names_default_when_omitted" -v`
Expected: 2 passed

- [ ] **Step 6: Run the full test file to check for regressions**

Run: `pytest vcenter-mcp/tests/test_deployment.py -v`
Expected: all tests pass (in particular `test_deploy_domain_defaults_from_env` and `test_server_end_to_end_mock_mode`, which exercise the same `_dispatch` code path)

- [ ] **Step 7: Commit**

```bash
git add vcenter-mcp/server.py vcenter-mcp/tests/test_deployment.py
git commit -m "feat: expose primary_nic_name/additional_nic_names on the deploy_vm MCP tool"
```

---

### Task 5: Surface NIC names in the generated deploy-request form

**Files:**
- Modify: `vcenter-mcp/generate_deploy_config.py`
- Test: `vcenter-mcp/tests/test_generate_deploy_config.py`

**Interfaces:**
- Consumes: nothing new (pure text template change)
- Produces: generated YAML forms now include commented `#primary_nic_name: Production` and `#nic_name: Management` lines

- [ ] **Step 1: Write the failing tests**

Append to `vcenter-mcp/tests/test_generate_deploy_config.py`:

```python
def test_render_includes_primary_nic_name_default():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=[], templates=[],
        generated_at="2026-01-01T00:00:00",
    )
    assert "#primary_nic_name: Production" in text


def test_render_mgmt_nic_active_includes_nic_name_default():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=NETWORKS_WITH_MGMT, templates=[],
        mgmt_nic=True, generated_at="2026-01-01T00:00:00",
    )
    assert "#nic_name: Management" in text


def test_render_mgmt_nic_off_includes_commented_nic_name():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=NETWORKS_WITH_MGMT, templates=[],
        generated_at="2026-01-01T00:00:00",
    )
    assert "#nic_name: Management" in text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest vcenter-mcp/tests/test_generate_deploy_config.py -k "primary_nic_name or nic_name" -v`
Expected: FAIL — none of the three assertions find their expected text in the current output

- [ ] **Step 3: Add the fields to the rendered template**

In `vcenter-mcp/generate_deploy_config.py`, modify the IP configuration block (inside `render_deploy_config`, currently):

```python
    lines += [
        "",
        "# --- IP configuration (static, applied at first boot via sysprep) ---",
        "ip_address: <required>                # e.g. 10.x.x.x",
        "prefix_length: 24                     # subnet bits, e.g. 24 = 255.255.255.0",
        "gateway: <required>",
        "dns_servers:",
        "  - <required>",
        "  - <optional-second>",
        "",
    ]
```

to:

```python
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
```

Modify the `mgmt_nic` active branch:

```python
        lines += [
            "additional_networks:",
            "  - <required>                        # management portgroup name",
            "additional_nic_ips:",
            "  - <required>                        # ip/prefix, e.g. 10.x.x.x/24",
            "",
        ]
```

to:

```python
        lines += [
            "additional_networks:",
            "  - <required>                        # management portgroup name",
            "additional_nic_ips:",
            "  - <required>                        # ip/prefix, e.g. 10.x.x.x/24",
            "#nic_name: Management                  # Windows-visible adapter name for this NIC",
            "",
        ]
```

And the commented-out (single-NIC) branch:

```python
        lines += [
            "# --- Second NIC: management (optional — delete this block for a single NIC) ---",
            "# No gateway/DNS on this NIC — the primary NIC owns those.",
            "#additional_networks:",
            "#  - <management-portgroup-name>",
            "#additional_nic_ips:",
            "#  - <ip>/<prefix>                    # e.g. 10.x.x.x/24",
            "",
        ]
```

to:

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest vcenter-mcp/tests/test_generate_deploy_config.py -v`
Expected: all pass (existing tests + the 3 new ones — the existing `test_render_mgmt_nic_off_by_default_is_commented_out` and `test_render_mgmt_nic_active_lists_candidates` assertions are unaffected since they check `additional_networks:`/`#additional_networks:`, not `nic_name`)

- [ ] **Step 5: Run the full test suite**

Run: `pytest vcenter-mcp/tests/ -v`
Expected: all tests pass across every test file touched in this plan (`test_deployment.py`, `test_generate_deploy_config.py`)

- [ ] **Step 6: Commit**

```bash
git add vcenter-mcp/generate_deploy_config.py vcenter-mcp/tests/test_generate_deploy_config.py
git commit -m "feat: surface primary_nic_name/nic_name defaults in the generated deploy-request form"
```
