import ssl
import time
from pyVim.connect import SmartConnect, Disconnect
from pyVmomi import vim
from vcenter.config import VCenterConfig
from vcenter.exceptions import (
    VCenterConnectionError, AuthenticationError, VCenterTaskError,
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError,
)
from vcenter.models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult
from vcenter.providers.base import HypervisorProvider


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

        task = template_obj.Clone(folder=template_obj.parent, name=params.vm_name, spec=clone_spec)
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
        )
