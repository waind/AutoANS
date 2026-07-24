import base64
import ipaddress
import ssl
import time
from pyVim.connect import SmartConnect, Disconnect
from pyVmomi import vim
from vcenter.config import VCenterConfig
from vcenter.exceptions import (
    VCenterConnectionError, AuthenticationError, VCenterTaskError,
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError, DatastoreFullError, InsufficientMemoryError,
)
from vcenter.models import (
    VMTemplate, Cluster, Datastore, Network, ResourcePool, Folder, DeployParams, DeployResult, VMInfo,
    GuestCustomization,
)
from vcenter.providers.base import HypervisorProvider


def _ps_single_quoted(value: str) -> str:
    """Escape a value for safe interpolation into a single-quoted PowerShell
    string literal — PowerShell escapes an embedded single quote by doubling
    it (`'` -> `''`), the same convention SQL uses."""
    return value.replace("'", "''")


# vSphere's structured GuiRunOnce.commandList silently corrupts the generated
# unattend.xml when a single command exceeds ~255 characters (undocumented,
# empirically confirmed: https://github.com/vmware/terraform-provider-vsphere/issues/738).
# A full post-customization script, base64/UTF-16 encoded, is routinely several
# thousand characters — nowhere close to fitting in one command. Instead, the
# encoded script is split into many short `cmd.exe echo >>` commands that each
# append one chunk to a temp file, followed by one final command that reads,
# decodes, and executes the reassembled file. Kept well under the ~255 limit
# for real margin.
_RUNONCE_CHUNK_SIZE = 200
_RUNONCE_CHUNK_FILE = "C:\\Windows\\Temp\\pcs.b64"


def _build_chunked_runonce_commands(encoded_script: str) -> list[str]:
    """Split a base64-encoded script into GuiRunOnce commands that stay under
    vSphere's undocumented per-command length limit (see module comment above).
    Returns one `cmd.exe /c echo` command per chunk, plus a final command that
    reassembles, decodes, and executes the script via PowerShell."""
    commands = [
        f"cmd.exe /c echo {encoded_script[i:i + _RUNONCE_CHUNK_SIZE]}>>{_RUNONCE_CHUNK_FILE}"
        for i in range(0, len(encoded_script), _RUNONCE_CHUNK_SIZE)
    ]
    # cmd.exe's echo appends a newline per invocation, so the reassembled file
    # has embedded CR/LF between chunks — stripped here before decoding rather
    # than relying on a no-newline echo trick, which is less portable.
    commands.append(
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "
        f"\"$b = [IO.File]::ReadAllText('{_RUNONCE_CHUNK_FILE}') -replace '\\s','';"
        "iex ([Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($b)))\""
    )
    return commands


class VCenterProvider(HypervisorProvider):

    def __init__(self, config: VCenterConfig):
        self._config = config
        self._si = None

    def connect(self) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if not self._config.verify_ssl:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        try:
            self._si = SmartConnect(
                host=self._config.host,
                user=self._config.user,
                pwd=self._config.password,
                port=self._config.port,
                sslContext=context,
            )
        except vim.fault.InvalidLogin:
            raise AuthenticationError(f"Invalid credentials for {self._config.user}@{self._config.host}")
        except Exception as e:
            raise VCenterConnectionError(
                f"Cannot connect to {self._config.host}:{self._config.port}. "
                f"Check VCENTER_HOST and VCENTER_PORT. Error: {e}"
            )

    def disconnect(self) -> None:
        if self._si:
            Disconnect(self._si)
            self._si = None

    def __enter__(self) -> "VCenterProvider":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.disconnect()

    def _content(self):
        return self._si.RetrieveContent()

    def list_templates(self) -> list[VMTemplate]:
        content = self._content()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.VirtualMachine], True
        )
        try:
            return [
                VMTemplate(
                    name=obj.config.name,
                    moid=obj._moId,
                    guest_id=obj.config.guestId,
                    os_fullname=obj.config.guestFullName,
                )
                for obj in container.view
                if obj.config and obj.config.template
            ]
        finally:
            container.Destroy()

    def list_vms(self, include_templates: bool = False) -> list[VMInfo]:
        content = self._content()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.VirtualMachine], True
        )
        try:
            results = []
            for vm in container.view:
                if not vm.config:
                    continue
                if vm.config.template and not include_templates:
                    continue

                cluster_name = "unknown"
                datacenter_name = "unknown"
                if vm.runtime.host:
                    parent = vm.runtime.host.parent
                    if isinstance(parent, vim.ClusterComputeResource):
                        cluster_name = parent.name
                        datacenter_name = self._find_datacenter_name(parent)

                disks = [d for d in vm.config.hardware.device if isinstance(d, vim.vm.device.VirtualDisk)]
                total_disk_bytes = sum(
                    (getattr(d, "capacityInBytes", None) or getattr(d, "capacityInKB", 0) * 1024)
                    for d in disks
                )

                tools_status = "unknown"
                if vm.guest and vm.guest.toolsStatus:
                    tools_status = str(vm.guest.toolsStatus)

                results.append(VMInfo(
                    name=vm.config.name,
                    power_state=str(vm.runtime.powerState),
                    is_template=vm.config.template,
                    cluster=cluster_name,
                    datacenter=datacenter_name,
                    cpu_count=vm.config.hardware.numCPU,
                    memory_mb=vm.config.hardware.memoryMB,
                    disk_count=len(disks),
                    total_disk_gb=round(total_disk_bytes / 1024**3, 1),
                    networks=[net.name for net in (vm.network or [])],
                    datastores=[ds.summary.name for ds in (vm.datastore or [])],
                    guest_os=vm.config.guestId or "",
                    guest_fullname=vm.config.guestFullName or "",
                    tools_status=tools_status,
                    moid=vm._moId,
                ))
            return results
        finally:
            container.Destroy()

    def _find_datacenter_name(self, obj) -> str:
        current = obj.parent
        while current is not None:
            if isinstance(current, vim.Datacenter):
                return current.name
            current = current.parent
        return "unknown"

    def list_clusters(self) -> list[Cluster]:
        content = self._content()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.ClusterComputeResource], True
        )
        try:
            results = []
            for cluster in container.view:
                hosts = cluster.host or []
                cpu_total = sum(
                    int(h.hardware.cpuInfo.hz * h.hardware.cpuInfo.numCpuCores) // 1_000_000
                    for h in hosts
                )
                cpu_used = sum(h.summary.quickStats.overallCpuUsage or 0 for h in hosts)
                mem_total = sum(h.hardware.memorySize for h in hosts) // (1024 * 1024)
                mem_used = sum(h.summary.quickStats.overallMemoryUsage or 0 for h in hosts)
                results.append(Cluster(
                    name=cluster.name,
                    datacenter=self._find_datacenter_name(cluster),
                    cpu_total_mhz=cpu_total,
                    cpu_used_mhz=cpu_used,
                    cpu_pct=round(cpu_used / cpu_total * 100, 1) if cpu_total else 0.0,
                    memory_total_mb=mem_total,
                    memory_used_mb=mem_used,
                    memory_pct=round(mem_used / mem_total * 100, 1) if mem_total else 0.0,
                    host_count=len(hosts),
                ))
            return results
        finally:
            container.Destroy()

    def _find_cluster_obj(self, cluster_name: str):
        content = self._content()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.ClusterComputeResource], True
        )
        try:
            for cluster in container.view:
                if cluster.name == cluster_name:
                    return cluster
        finally:
            container.Destroy()
        raise ClusterNotFoundError(cluster_name)  # reached only when no name match found

    def list_datastores(self, cluster: str) -> list[Datastore]:
        cluster_obj = self._find_cluster_obj(cluster)
        seen = set()
        results = []
        for host in (cluster_obj.host or []):
            for ds in host.datastore:
                ds_name = ds.summary.name
                if ds_name in seen:
                    continue
                seen.add(ds_name)
                capacity_gb = ds.summary.capacity / 1024**3
                free_gb = ds.summary.freeSpace / 1024**3
                results.append(Datastore(
                    name=ds_name,
                    capacity_gb=round(capacity_gb, 1),
                    free_gb=round(free_gb, 1),
                    free_pct=round(free_gb / capacity_gb * 100, 1) if capacity_gb else 0.0,
                    type=ds.summary.type,
                ))
        return sorted(results, key=lambda d: d.free_gb, reverse=True)

    def list_networks(self, cluster: str) -> list[Network]:
        cluster_obj = self._find_cluster_obj(cluster)
        seen = set()
        results = []
        for host in (cluster_obj.host or []):
            for net in host.network:
                if net.name in seen:
                    continue
                seen.add(net.name)
                if isinstance(net, vim.dvs.DistributedVirtualPortgroup):
                    vlan_id = None
                    port_config = net.config.defaultPortConfig
                    if (hasattr(port_config, "vlan") and
                            isinstance(port_config.vlan, vim.dvs.VmwareDistributedVirtualSwitch.VlanIdSpec)):
                        vlan_id = port_config.vlan.vlanId
                    results.append(Network(name=net.name, type="distributed", vlan_id=vlan_id))
                else:
                    results.append(Network(name=net.name, type="standard", vlan_id=None))
        return sorted(results, key=lambda n: n.name)

    def list_resource_pools(self, cluster: str) -> list[ResourcePool]:
        cluster_obj = self._find_cluster_obj(cluster)
        results = []
        self._collect_pools(cluster_obj.resourcePool, results)
        return results

    def _collect_pools(self, pool, results: list) -> None:
        cpu_limit = pool.config.cpuAllocation.limit
        mem_limit = pool.config.memoryAllocation.limit
        results.append(ResourcePool(
            name=pool.name,
            cpu_limit_mhz=cpu_limit if cpu_limit != -1 else None,
            memory_limit_mb=mem_limit if mem_limit != -1 else None,
        ))
        for child in pool.resourcePool:
            self._collect_pools(child, results)

    def _find_datacenter_obj(self, obj):
        current = obj.parent
        while current is not None:
            if isinstance(current, vim.Datacenter):
                return current
            current = current.parent
        return None

    def _collect_folder_objs(self, folder, base_path: str, results: list) -> None:
        for child in folder.childEntity:
            if isinstance(child, vim.Folder):
                path = f"{base_path}/{child.name}" if base_path else child.name
                results.append((path, child))
                self._collect_folder_objs(child, path, results)

    def list_folders(self, cluster: str) -> list[Folder]:
        cluster_obj = self._find_cluster_obj(cluster)
        dc_obj = self._find_datacenter_obj(cluster_obj)
        results = []
        self._collect_folder_objs(dc_obj.vmFolder, "", results)
        return sorted((Folder(name=f.name, path=path) for path, f in results), key=lambda x: x.path)

    def _find_folder_obj(self, cluster_obj, folder_path: str):
        dc_obj = self._find_datacenter_obj(cluster_obj)
        results = []
        self._collect_folder_objs(dc_obj.vmFolder, "", results)
        for path, f in results:
            if path == folder_path or f.name == folder_path:
                return f
        raise ResourceNotFoundError("Folder", folder_path)

    def _find_vm_by_name(self, name: str, template_only: bool = False):
        content = self._content()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.VirtualMachine], True
        )
        try:
            for obj in container.view:
                if obj.config and obj.config.name == name:
                    if template_only and not obj.config.template:
                        continue
                    return obj
        finally:
            container.Destroy()
        return None

    def _wait_for_task(self, task) -> None:
        while task.info.state in (vim.TaskInfo.State.queued, vim.TaskInfo.State.running):
            time.sleep(2)
        if task.info.state == vim.TaskInfo.State.error:
            raise VCenterTaskError(str(task.info.error.msg))

    def _find_resource_pool_obj(self, pool, name: str):
        if pool.name == name:
            return pool
        for child in pool.resourcePool:
            result = self._find_resource_pool_obj(child, name)
            if result:
                return result
        return None

    def list_vm_names(self) -> list[str]:
        return [vm.name for vm in self.list_vms(include_templates=True)]

    def get_guest_ip(self, vm_name: str) -> dict:
        vm = self._find_vm_by_name(vm_name)
        if not vm:
            raise ResourceNotFoundError("VM", vm_name)
        guest = vm.guest
        nics = [
            {"network": n.network, "ips": list(n.ipAddress or [])}
            for n in (guest.net or [])
        ]
        result = {
            "name": vm_name,
            "ip": guest.ipAddress or None,
            "guest_hostname": guest.hostName or None,
            "tools_status": str(guest.toolsRunningStatus),
            "nics": nics,
        }
        if not result["ip"]:
            result["hint"] = "Guest has no reported IP yet — tools starting or customization still running."
        return result

    # GMT Standard Time (London) — Microsoft sysprep timezone index
    _SYSPREP_TIMEZONE_GMT = 85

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
                f"$adapter = Get-NetIPAddress -IPAddress '{_ps_single_quoted(ip)}' -ErrorAction SilentlyContinue | "
                f"Select-Object -First 1 -ExpandProperty InterfaceAlias",
                "if ($adapter) {",
                f"    Rename-NetAdapter -Name $adapter -NewName '{_ps_single_quoted(name)}' -ErrorAction SilentlyContinue",
                f"    Log 'renamed adapter with IP {_ps_single_quoted(ip)} to {_ps_single_quoted(name)}'",
                "} else {",
                f"    Log 'WARNING: no adapter found with IP {_ps_single_quoted(ip)} - skipping rename to {_ps_single_quoted(name)}'",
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
                f"$domain = '{_ps_single_quoted(cust.domain_suffix)}'",
                f"$joinUser = '{_ps_single_quoted(cust.domain_join_user)}'",
                f"$joinPass = ConvertTo-SecureString '{_ps_single_quoted(cust.domain_join_password)}' -AsPlainText -Force",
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

    def _build_customization_spec(self, template_obj, params: DeployParams):
        """vSphere guest customization: hostname + static IP applied on first boot.

        Windows templates always get a workgroup sysprep identity — domain join
        via the native Identification.joinDomain field raced the network during
        Windows Setup's early "specialize" pass with no retry, so it's never
        used. When params.customization.join_domain is set, the actual join
        happens post-boot instead, via a GuiRunOnce script (see
        _build_post_customization_script) that waits for the domain and
        retries. Linux templates get LinuxPrep (no domain join).
        """
        cust = params.customization
        guest_id = (template_obj.config.guestId or "").lower()
        is_windows = "win" in guest_id

        if is_windows:
            if len(cust.hostname) > 15:
                raise VCenterTaskError(
                    f"Windows computer names are limited to 15 characters: '{cust.hostname}' is {len(cust.hostname)}."
                )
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
                    password=(
                        vim.vm.customization.Password(plainText=True, value=cust.local_admin_password)
                        if cust.local_admin_password else None
                    ),
                ),
                identification=identification,
                userData=vim.vm.customization.UserData(
                    computerName=vim.vm.customization.FixedName(name=cust.hostname),
                    fullName="Advanced ITO",
                    orgName="Advanced ITO",
                    productId="",
                ),
                guiRunOnce=vim.vm.customization.GuiRunOnce(
                    commandList=_build_chunked_runonce_commands(encoded_script),
                ),
            )
        else:
            identity = vim.vm.customization.LinuxPrep(
                hostName=vim.vm.customization.FixedName(name=cust.hostname),
                domain=cust.domain_suffix or "localdomain",
            )

        if cust.ip_address:
            if not cust.prefix_length or not cust.gateway:
                raise VCenterTaskError(
                    "Static IP customization requires prefix_length and gateway "
                    "(allocate_ip returns both)."
                )
            primary = vim.vm.customization.IPSettings(
                ip=vim.vm.customization.FixedIp(ipAddress=cust.ip_address),
                subnetMask=str(ipaddress.ip_network(f"0.0.0.0/{cust.prefix_length}").netmask),
                gateway=[cust.gateway],
            )
            if cust.dns_servers:
                primary.dnsServerList = list(cust.dns_servers)
        else:
            primary = vim.vm.customization.IPSettings(ip=vim.vm.customization.DhcpIpGenerator())

        # One adapter mapping per NIC on the resulting VM: the primary gets the
        # full static settings; additional NICs get their own static IP (no
        # gateway/DNS — management networks) or DHCP when none was given.
        template_nics = sum(
            1 for d in template_obj.config.hardware.device
            if isinstance(d, vim.vm.device.VirtualEthernetCard)
        )
        additional = params.additional_networks or []
        total_nics = max(1, template_nics + len(additional))
        mappings = [vim.vm.customization.AdapterMapping(adapter=primary)]
        extra_settings = list(cust.additional_nics or [])
        # Template NICs beyond the primary have no per-NIC settings -> DHCP;
        # additional_networks NICs consume extra_settings in order.
        for i in range(total_nics - 1):
            settings_index = i - (template_nics - 1)
            nic = extra_settings[settings_index] if 0 <= settings_index < len(extra_settings) else None
            if nic and nic.ip_address:
                if not nic.prefix_length:
                    raise VCenterTaskError(
                        f"Additional NIC {nic.ip_address} needs a prefix_length (e.g. 10.0.0.5/24)."
                    )
                adapter = vim.vm.customization.IPSettings(
                    ip=vim.vm.customization.FixedIp(ipAddress=nic.ip_address),
                    subnetMask=str(ipaddress.ip_network(f"0.0.0.0/{nic.prefix_length}").netmask),
                )
            else:
                adapter = vim.vm.customization.IPSettings(ip=vim.vm.customization.DhcpIpGenerator())
            mappings.append(vim.vm.customization.AdapterMapping(adapter=adapter))

        global_ip = vim.vm.customization.GlobalIPSettings()
        if cust.dns_servers:
            global_ip.dnsServerList = list(cust.dns_servers)

        return vim.vm.customization.Specification(
            identity=identity,
            globalIPSettings=global_ip,
            nicSettingMap=mappings,
        )

    def deploy_vm(self, params: DeployParams) -> DeployResult:
        # Validate no name conflict
        existing = self._find_vm_by_name(params.vm_name)
        if existing:
            raise VMAlreadyExistsError(params.vm_name)

        # Find template
        all_templates = self.list_templates()
        template_obj = self._find_vm_by_name(params.template_name, template_only=True)
        if not template_obj:
            raise TemplateNotFoundError(params.template_name, [t.name for t in all_templates])

        # Find cluster, datastore, network, resource pool
        cluster_obj = self._find_cluster_obj(params.cluster)

        ds_obj = None
        for host in (cluster_obj.host or []):
            for ds in host.datastore:
                if ds.summary.name == params.datastore:
                    ds_obj = ds
                    break
            if ds_obj:
                break
        if not ds_obj:
            raise ResourceNotFoundError("Datastore", params.datastore)

        # Pre-flight: datastore space (template disks + any additional disks)
        disk_bytes = sum(
            (getattr(d, "capacityInBytes", None) or getattr(d, "capacityInKB", 0) * 1024)
            for d in template_obj.config.hardware.device
            if isinstance(d, vim.vm.device.VirtualDisk)
        )
        additional_disk_bytes = sum(gb * 1024**3 for gb in (params.additional_disks_gb or []))
        total_required_bytes = disk_bytes + additional_disk_bytes
        free_bytes = ds_obj.summary.freeSpace
        if total_required_bytes > 0 and free_bytes < total_required_bytes:
            raise DatastoreFullError(
                params.datastore,
                free_gb=round(free_bytes / 1024**3, 1),
                required_gb=round(total_required_bytes / 1024**3, 1),
            )

        # Pre-flight: check each host individually — cluster aggregate is misleading
        hosts = cluster_obj.host or []
        required_memory_mb = params.memory_mb if params.memory_mb is not None else template_obj.config.hardware.memoryMB
        if required_memory_mb and hosts:
            host_available = [
                h.hardware.memorySize // (1024 * 1024) - (h.summary.quickStats.overallMemoryUsage or 0)
                for h in hosts
            ]
            if not any(avail >= required_memory_mb for avail in host_available):
                raise InsufficientMemoryError(params.cluster, max(host_available), required_memory_mb)

        net_obj = None
        for host in (cluster_obj.host or []):
            for net in host.network:
                if net.name == params.network:
                    net_obj = net
                    break
            if net_obj:
                break
        if not net_obj:
            raise ResourceNotFoundError("Network", params.network)

        pool_obj = self._find_resource_pool_obj(cluster_obj.resourcePool, params.resource_pool or "Resources")
        if not pool_obj:
            raise ResourceNotFoundError("ResourcePool", params.resource_pool)

        dest_folder = self._find_folder_obj(cluster_obj, params.folder) if params.folder else template_obj.parent

        # Relocate spec
        relocate_spec = vim.vm.RelocateSpec(datastore=ds_obj, pool=pool_obj)

        # Remap first NIC to target network
        devices = []
        for device in template_obj.config.hardware.device:
            if isinstance(device, vim.vm.device.VirtualEthernetCard):
                nic_spec = vim.vm.device.VirtualDeviceSpec()
                nic_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.edit
                nic_spec.device = device
                if isinstance(net_obj, vim.dvs.DistributedVirtualPortgroup):
                    device.backing = vim.vm.device.VirtualEthernetCard.DistributedVirtualPortBackingInfo(
                        port=vim.dvs.PortConnection(
                            portgroupKey=net_obj.key,
                            switchUuid=net_obj.config.distributedVirtualSwitch.uuid,
                        )
                    )
                else:
                    device.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
                        deviceName=net_obj.name, network=net_obj,
                    )
                devices.append(nic_spec)
                break  # first NIC only

        # Additional NICs — VMXNET3 (best practice for modern VMs)
        for extra_net_name in (params.additional_networks or []):
            extra_net_obj = None
            for host in (cluster_obj.host or []):
                for net in host.network:
                    if net.name == extra_net_name:
                        extra_net_obj = net
                        break
                if extra_net_obj:
                    break
            if not extra_net_obj:
                raise ResourceNotFoundError("Network", extra_net_name)

            new_nic = vim.vm.device.VirtualVmxnet3()
            if isinstance(extra_net_obj, vim.dvs.DistributedVirtualPortgroup):
                new_nic.backing = vim.vm.device.VirtualEthernetCard.DistributedVirtualPortBackingInfo(
                    port=vim.dvs.PortConnection(
                        portgroupKey=extra_net_obj.key,
                        switchUuid=extra_net_obj.config.distributedVirtualSwitch.uuid,
                    )
                )
            else:
                new_nic.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
                    deviceName=extra_net_obj.name, network=extra_net_obj,
                )
            nic_add_spec = vim.vm.device.VirtualDeviceSpec()
            nic_add_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
            nic_add_spec.device = new_nic
            devices.append(nic_add_spec)

        # Additional disks — thin provisioned, attached to template's SCSI controller
        if params.additional_disks_gb:
            scsi_ctrl = next(
                (d for d in template_obj.config.hardware.device
                 if isinstance(d, vim.vm.device.VirtualSCSIController)),
                None,
            )
            if not scsi_ctrl:
                raise ResourceNotFoundError("SCSI controller", "template has no SCSI controller")

            used_units = {
                d.unitNumber for d in template_obj.config.hardware.device
                if isinstance(d, vim.vm.device.VirtualDisk) and d.controllerKey == scsi_ctrl.key
            }
            next_unit = 0
            for size_gb in params.additional_disks_gb:
                while next_unit == 7 or next_unit in used_units:
                    next_unit += 1
                if next_unit > 15:
                    raise ResourceNotFoundError("SCSI slots", "no unit numbers available (max 15 disks per controller)")

                disk = vim.vm.device.VirtualDisk()
                disk.backing = vim.vm.device.VirtualDisk.FlatVer2BackingInfo()
                disk.backing.diskMode = "persistent"
                disk.backing.thinProvisioned = True
                disk.capacityInKB = size_gb * 1024 * 1024
                disk.controllerKey = scsi_ctrl.key
                disk.unitNumber = next_unit

                disk_spec = vim.vm.device.VirtualDeviceSpec()
                disk_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
                disk_spec.fileOperation = vim.vm.device.VirtualDeviceSpec.FileOperation.create
                disk_spec.device = disk
                devices.append(disk_spec)

                used_units.add(next_unit)
                next_unit += 1

        config_spec = vim.vm.ConfigSpec(deviceChange=devices)
        if params.cpu_count is not None:
            config_spec.numCPUs = params.cpu_count
        if params.memory_mb is not None:
            config_spec.memoryMB = params.memory_mb

        clone_spec = vim.vm.CloneSpec(
            location=relocate_spec,
            powerOn=params.power_on,
            template=False,
            config=config_spec,
        )
        if params.customization:
            clone_spec.customization = self._build_customization_spec(template_obj, params)

        task = template_obj.Clone(folder=dest_folder, name=params.vm_name, spec=clone_spec)
        self._wait_for_task(task)

        new_vm = self._find_vm_by_name(params.vm_name)
        return DeployResult(
            vm_name=new_vm.config.name,
            moid=new_vm._moId,
            power_state=str(new_vm.runtime.powerState),
            cluster=params.cluster,
            datastore=params.datastore,
            network=params.network,
            features=[],
            ip_address=params.customization.ip_address if params.customization else None,
            folder=params.folder,
        )
