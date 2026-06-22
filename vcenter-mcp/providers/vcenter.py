import ssl
import time
from pyVim.connect import SmartConnect, Disconnect
from pyVmomi import vim
from config import VCenterConfig
from exceptions import (
    VCenterConnectionError, AuthenticationError, VCenterTaskError,
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError,
)
from models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult
from providers.base import HypervisorProvider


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

    def deploy_vm(self, params: DeployParams) -> DeployResult:
        raise NotImplementedError
