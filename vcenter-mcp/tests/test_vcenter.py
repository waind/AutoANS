import pytest
from unittest.mock import MagicMock, patch
from vcenter.config import VCenterConfig
from vcenter.providers.vcenter import VCenterProvider
from pyVmomi import vim
from vcenter.models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult
from vcenter.exceptions import TemplateNotFoundError, VMAlreadyExistsError, ResourceNotFoundError


@pytest.fixture
def cfg():
    return VCenterConfig(
        host="vc.example.com", user="admin@vsphere.local",
        password="secret", port=443, verify_ssl=False,
    )


@pytest.fixture
def mock_si():
    si = MagicMock()
    content = MagicMock()
    si.RetrieveContent.return_value = content
    return si, content


def test_provider_connects_and_disconnects(cfg, mock_si):
    si, content = mock_si
    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si) as mock_connect, \
         patch("vcenter.providers.vcenter.Disconnect") as mock_disconnect:
        provider = VCenterProvider(cfg)
        provider.connect()
        assert provider._si is not None
        provider.disconnect()
        mock_disconnect.assert_called_once_with(si)


def test_provider_context_manager(cfg, mock_si):
    si, content = mock_si
    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect") as mock_disconnect:
        with VCenterProvider(cfg) as provider:
            assert provider._si is not None
        mock_disconnect.assert_called_once()


def test_list_templates(cfg, mock_si):
    si, content = mock_si

    mock_template = MagicMock()
    mock_template.config.template = True
    mock_template.config.name = "win2022-base"
    mock_template.config.guestId = "windows9Server64Guest"
    mock_template.config.guestFullName = "Windows Server 2022"
    mock_template._moId = "vm-101"

    mock_non_template = MagicMock()
    mock_non_template.config.template = False

    container = MagicMock()
    container.view = [mock_template, mock_non_template]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            templates = provider.list_templates()

    assert len(templates) == 1
    assert templates[0].name == "win2022-base"
    assert templates[0].moid == "vm-101"
    assert templates[0].guest_id == "windows9Server64Guest"
    assert templates[0].os_fullname == "Windows Server 2022"


def _make_mock_host(cpu_hz=2_000_000_000, cpu_cores=8, mem_bytes=34_359_738_368, cpu_usage_mhz=4000, mem_usage_mb=8192):
    host = MagicMock()
    host.hardware.cpuInfo.hz = cpu_hz
    host.hardware.cpuInfo.numCpuCores = cpu_cores
    host.hardware.memorySize = mem_bytes
    host.summary.quickStats.overallCpuUsage = cpu_usage_mhz
    host.summary.quickStats.overallMemoryUsage = mem_usage_mb
    return host


def test_list_clusters(cfg, mock_si):
    si, content = mock_si

    mock_host = _make_mock_host(
        cpu_hz=2_000_000_000, cpu_cores=8,  # 16000 MHz total per host
        mem_bytes=34_359_738_368,            # 32768 MB
        cpu_usage_mhz=4000, mem_usage_mb=8192,
    )

    mock_cluster = MagicMock()
    mock_cluster.name = "Cluster-Prod"
    mock_cluster.host = [mock_host, mock_host]  # 2 identical hosts

    # Make datacenter traversal work: walk up to find vim.Datacenter
    mock_cluster.parent = MagicMock(spec=vim.Datacenter)
    mock_cluster.parent.name = "DC1"

    container = MagicMock()
    container.view = [mock_cluster]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            clusters = provider.list_clusters()

    assert len(clusters) == 1
    c = clusters[0]
    assert c.name == "Cluster-Prod"
    assert c.host_count == 2
    assert c.cpu_total_mhz == 32000   # 2 hosts × 8 cores × 2000 MHz
    assert c.cpu_used_mhz == 8000     # 2 hosts × 4000 MHz
    assert c.memory_total_mb == 65536 # 2 hosts × 32768 MB
    assert c.memory_used_mb == 16384  # 2 hosts × 8192 MB


def _make_mock_cluster_with_datastores():
    ds1 = MagicMock()
    ds1.summary.name = "DS-SSD-01"
    ds1.summary.capacity = 2 * 1024**3   # 2 GB
    ds1.summary.freeSpace = 1 * 1024**3  # 1 GB free
    ds1.summary.type = "VMFS"

    ds2 = MagicMock()
    ds2.summary.name = "DS-SSD-02"
    ds2.summary.capacity = 2 * 1024**3
    ds2.summary.freeSpace = 500 * 1024**2  # 0.5 GB free
    ds2.summary.type = "VMFS"

    host = MagicMock()
    host.datastore = [ds1, ds2]

    cluster = MagicMock()
    cluster.name = "Cluster-Prod"
    cluster.host = [host]
    return cluster


def test_list_datastores_sorted_by_free(cfg, mock_si):
    si, content = mock_si
    mock_cluster = _make_mock_cluster_with_datastores()

    container = MagicMock()
    container.view = [mock_cluster]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            datastores = provider.list_datastores("Cluster-Prod")

    assert len(datastores) == 2
    # Should be sorted by free_gb descending — DS-SSD-01 has more free space
    assert datastores[0].name == "DS-SSD-01"
    assert datastores[0].free_gb == 1.0
    assert datastores[1].name == "DS-SSD-02"


def test_list_datastores_unknown_cluster(cfg, mock_si):
    si, content = mock_si
    container = MagicMock()
    container.view = []
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            from vcenter.exceptions import ClusterNotFoundError
            with pytest.raises(ClusterNotFoundError):
                provider.list_datastores("NonExistent")


def test_list_networks(cfg, mock_si):
    si, content = mock_si

    # Standard portgroup
    std_net = MagicMock(spec=vim.Network)
    std_net.name = "VM Network"

    # Distributed portgroup with VLAN
    dvpg = MagicMock(spec=vim.dvs.DistributedVirtualPortgroup)
    dvpg.name = "VLAN-100-Prod"
    dvpg.config.defaultPortConfig.vlan = MagicMock(
        spec=vim.dvs.VmwareDistributedVirtualSwitch.VlanIdSpec
    )
    dvpg.config.defaultPortConfig.vlan.vlanId = 100
    dvpg.config.distributedVirtualSwitch.uuid = "dvs-uuid-123"
    dvpg.key = "dvportgroup-101"

    host = MagicMock()
    host.network = [std_net, dvpg]

    cluster = MagicMock()
    cluster.name = "Cluster-Prod"
    cluster.host = [host]

    container = MagicMock()
    container.view = [cluster]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            networks = provider.list_networks("Cluster-Prod")

    assert len(networks) == 2
    std = next(n for n in networks if n.name == "VM Network")
    assert std.type == "standard"
    assert std.vlan_id is None

    dvs = next(n for n in networks if n.name == "VLAN-100-Prod")
    assert dvs.type == "distributed"
    assert dvs.vlan_id == 100


def test_list_resource_pools(cfg, mock_si):
    si, content = mock_si

    child_pool = MagicMock()
    child_pool.name = "Prod-Pool"
    child_pool.config.cpuAllocation.limit = 8000
    child_pool.config.memoryAllocation.limit = 16384
    child_pool.resourcePool = []  # no nested pools

    root_pool = MagicMock()
    root_pool.name = "Resources"
    root_pool.config.cpuAllocation.limit = -1   # -1 means unlimited
    root_pool.config.memoryAllocation.limit = -1
    root_pool.resourcePool = [child_pool]

    cluster = MagicMock()
    cluster.name = "Cluster-Prod"
    cluster.resourcePool = root_pool

    container = MagicMock()
    container.view = [cluster]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            pools = provider.list_resource_pools("Cluster-Prod")

    assert len(pools) == 2
    root = next(p for p in pools if p.name == "Resources")
    assert root.cpu_limit_mhz is None  # -1 mapped to None
    assert root.memory_limit_mb is None

    child = next(p for p in pools if p.name == "Prod-Pool")
    assert child.cpu_limit_mhz == 8000
    assert child.memory_limit_mb == 16384


def test_list_folders(cfg, mock_si):
    si, content = mock_si
    dc, prod, leaf = _make_mock_datacenter_with_folders()

    cluster = MagicMock()
    cluster.name = "Cluster-Prod"
    cluster.parent = dc

    container = MagicMock()
    container.view = [cluster]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            folders = provider.list_folders("Cluster-Prod")

    assert {f.path for f in folders} == {"Production", "Production/SQL"}


def test_find_folder_obj_matches_by_path_or_name(cfg, mock_si):
    si, content = mock_si
    dc, prod, leaf = _make_mock_datacenter_with_folders()
    cluster = MagicMock()
    cluster.parent = dc

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            assert provider._find_folder_obj(cluster, "Production/SQL") is leaf
            assert provider._find_folder_obj(cluster, "SQL") is leaf
            with pytest.raises(ResourceNotFoundError):
                provider._find_folder_obj(cluster, "Nope")


def _make_deploy_params(**overrides):
    defaults = dict(
        template_name="win2022-base",
        vm_name="web-01",
        cluster="Cluster-Prod",
        datastore="DS-SSD-01",
        network="VLAN-100-Prod",
        resource_pool="Resources",
        power_on=True,
    )
    defaults.update(overrides)
    return DeployParams(**defaults)


def _make_mock_template(name="win2022-base"):
    nic = MagicMock(spec=vim.vm.device.VirtualEthernetCard)
    nic.backing = MagicMock()

    scsi_ctrl = MagicMock(spec=vim.vm.device.VirtualSCSIController)
    scsi_ctrl.key = 1000

    disk = MagicMock(spec=vim.vm.device.VirtualDisk)
    disk.capacityInBytes = 40 * 1024**3  # 40 GB
    disk.controllerKey = 1000
    disk.unitNumber = 0

    template = MagicMock()
    template.config.template = True
    template.config.name = name
    template.config.guestId = "windows9Server64Guest"
    template.config.guestFullName = "Windows Server 2022"
    template._moId = "vm-101"
    template.config.hardware.device = [nic, scsi_ctrl, disk]
    template.config.hardware.memoryMB = 4096
    template.parent = MagicMock()  # folder

    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    task.info.error = None
    template.Clone.return_value = task
    return template


def _make_mock_datacenter_with_folders():
    leaf = MagicMock(spec=vim.Folder)
    leaf.name = "SQL"
    leaf.childEntity = []

    prod = MagicMock(spec=vim.Folder)
    prod.name = "Production"
    prod.childEntity = [leaf]

    root = MagicMock(spec=vim.Folder)
    root.childEntity = [prod]

    dc = MagicMock(spec=vim.Datacenter)
    dc.vmFolder = root
    return dc, prod, leaf


def _make_mock_vcenter_objects(content, template, cluster_name="Cluster-Prod", ds_name="DS-SSD-01",
                                net_name="VLAN-100-Prod", datacenter=None):
    # Template container view
    template_container = MagicMock()
    template_container.view = [template]

    # Cluster container view
    ds = MagicMock(spec=vim.Datastore)
    ds.summary.name = ds_name
    ds.summary.freeSpace = 500 * 1024**3  # 500 GB free

    net = MagicMock(spec=vim.Network)
    net.name = net_name

    host = MagicMock()
    host.datastore = [ds]
    host.network = [net]
    host.hardware.memorySize = 34_359_738_368  # 32 GB
    host.summary.quickStats.overallMemoryUsage = 4096  # 4 GB used → 28 GB available

    root_pool = MagicMock(spec=vim.ResourcePool)
    root_pool.name = "Resources"
    root_pool.resourcePool = []

    cluster = MagicMock()
    cluster.name = cluster_name
    cluster.host = [host]
    cluster.resourcePool = root_pool
    if datacenter is not None:
        cluster.parent = datacenter

    cluster_container = MagicMock()
    cluster_container.view = [cluster]

    def side_effect(root, types, recursive):
        if vim.VirtualMachine in types:
            return template_container
        if vim.ClusterComputeResource in types:
            return cluster_container
        return MagicMock()

    content.viewManager.CreateContainerView.side_effect = side_effect

    # Result VM returned after clone
    result_vm = MagicMock()
    result_vm.config.name = "web-01"
    result_vm._moId = "vm-1042"
    result_vm.runtime.powerState = "poweredOn"

    return result_vm


def test_deploy_vm_success(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    result_vm = _make_mock_vcenter_objects(content, template)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            # _find_vm_by_name is called 3 times:
            #   1. conflict check → None (no existing VM)
            #   2. find template object → template
            #   3. post-clone result lookup → result_vm
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template, result_vm]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]):
                params = _make_deploy_params()
                result = provider.deploy_vm(params)

    assert result.vm_name == "web-01"
    assert result.moid == "vm-1042"
    assert result.features == []
    template.Clone.assert_called_once()


def test_deploy_vm_with_folder(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    dc, prod, leaf = _make_mock_datacenter_with_folders()
    result_vm = _make_mock_vcenter_objects(content, template, datacenter=dc)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template, result_vm]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]):
                params = _make_deploy_params(folder="Production/SQL")
                result = provider.deploy_vm(params)

    assert result.folder == "Production/SQL"
    template.Clone.assert_called_once()
    assert template.Clone.call_args.kwargs["folder"] is leaf


def test_deploy_vm_unknown_folder(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    dc, prod, leaf = _make_mock_datacenter_with_folders()
    _make_mock_vcenter_objects(content, template, datacenter=dc)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]):
                with pytest.raises(ResourceNotFoundError):
                    provider.deploy_vm(_make_deploy_params(folder="Nope/Nowhere"))


def test_deploy_vm_template_not_found(cfg, mock_si):
    si, content = mock_si

    template_container = MagicMock()
    template_container.view = []
    cluster_container = MagicMock()
    cluster_container.view = []

    def side_effect(root, types, recursive):
        if vim.VirtualMachine in types:
            return template_container
        return cluster_container

    content.viewManager.CreateContainerView.side_effect = side_effect

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with pytest.raises(TemplateNotFoundError):
                provider.deploy_vm(_make_deploy_params(template_name="missing"))


def test_deploy_vm_name_conflict(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    _make_mock_vcenter_objects(content, template)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            existing_vm = MagicMock()
            existing_vm.config.template = False
            existing_vm.config.name = "web-01"
            with patch.object(provider, "_find_vm_by_name", return_value=existing_vm):
                with pytest.raises(VMAlreadyExistsError):
                    provider.deploy_vm(_make_deploy_params())


def test_deploy_vm_with_additional_nic(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    result_vm = _make_mock_vcenter_objects(content, template)

    # Add a second network to the host
    mgmt_net = MagicMock(spec=vim.Network)
    mgmt_net.name = "Mgmt-Network"
    content.viewManager.CreateContainerView.side_effect  # already configured

    # Patch the cluster host to include the extra network
    cluster_container = content.viewManager.CreateContainerView.side_effect
    # Re-wire: add mgmt_net to host via a fresh setup
    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template, result_vm]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]), \
                 patch.object(provider, "_find_cluster_obj") as mock_cluster:
                cluster_obj = MagicMock()
                host = MagicMock()
                ds = MagicMock(spec=vim.Datastore)
                ds.summary.name = "DS-SSD-01"
                ds.summary.freeSpace = 500 * 1024**3
                primary_net = MagicMock(spec=vim.Network)
                primary_net.name = "VLAN-100-Prod"
                host.datastore = [ds]
                host.network = [primary_net, mgmt_net]
                host.hardware.memorySize = 34_359_738_368
                host.summary.quickStats.overallMemoryUsage = 4096
                root_pool = MagicMock(spec=vim.ResourcePool)
                root_pool.name = "Resources"
                root_pool.resourcePool = []
                cluster_obj.host = [host]
                cluster_obj.resourcePool = root_pool
                mock_cluster.return_value = cluster_obj

                params = _make_deploy_params(additional_networks=["Mgmt-Network"])
                result = provider.deploy_vm(params)

    assert result.vm_name == "web-01"
    clone_call = template.Clone.call_args
    device_changes = clone_call.kwargs["spec"].config.deviceChange
    add_ops = [
        s for s in device_changes
        if s.operation == vim.vm.device.VirtualDeviceSpec.Operation.add
        and isinstance(s.device, vim.vm.device.VirtualEthernetCard)
    ]
    assert len(add_ops) == 1


def test_deploy_vm_with_additional_disk(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    result_vm = _make_mock_vcenter_objects(content, template)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template, result_vm]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]):
                params = _make_deploy_params(additional_disks_gb=[100])
                result = provider.deploy_vm(params)

    assert result.vm_name == "web-01"
    clone_call = template.Clone.call_args
    device_changes = clone_call.kwargs["spec"].config.deviceChange
    disk_adds = [
        s for s in device_changes
        if s.operation == vim.vm.device.VirtualDeviceSpec.Operation.add
        and isinstance(s.device, vim.vm.device.VirtualDisk)
    ]
    assert len(disk_adds) == 1
    assert disk_adds[0].device.capacityInKB == 100 * 1024 * 1024


def test_deploy_vm_datastore_full(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    result_vm = _make_mock_vcenter_objects(content, template)

    # Override ds free space to less than template disk (40 GB)
    for call in [content.viewManager.CreateContainerView]:
        pass  # side_effect already wired; patch via _find_cluster_obj

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]), \
                 patch.object(provider, "_find_cluster_obj") as mock_cluster:
                cluster_obj = MagicMock()
                host = MagicMock()
                ds = MagicMock(spec=vim.Datastore)
                ds.summary.name = "DS-SSD-01"
                ds.summary.freeSpace = 10 * 1024**3  # only 10 GB free, template needs 40 GB
                net = MagicMock(spec=vim.Network)
                net.name = "VLAN-100-Prod"
                host.datastore = [ds]
                host.network = [net]
                host.hardware.memorySize = 34_359_738_368
                host.summary.quickStats.overallMemoryUsage = 4096
                root_pool = MagicMock(spec=vim.ResourcePool)
                root_pool.name = "Resources"
                root_pool.resourcePool = []
                cluster_obj.host = [host]
                cluster_obj.resourcePool = root_pool
                mock_cluster.return_value = cluster_obj

                from vcenter.exceptions import DatastoreFullError
                with pytest.raises(DatastoreFullError):
                    provider.deploy_vm(_make_deploy_params())


def test_deploy_vm_insufficient_memory(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    _make_mock_vcenter_objects(content, template)

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            with patch.object(provider, "_find_vm_by_name", side_effect=[None, template]), \
                 patch.object(provider, "list_templates", return_value=[
                     VMTemplate(name="win2022-base", moid="vm-101",
                                guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
                 ]), \
                 patch.object(provider, "_find_cluster_obj") as mock_cluster:
                cluster_obj = MagicMock()
                host = MagicMock()
                ds = MagicMock(spec=vim.Datastore)
                ds.summary.name = "DS-SSD-01"
                ds.summary.freeSpace = 500 * 1024**3
                net = MagicMock(spec=vim.Network)
                net.name = "VLAN-100-Prod"
                host.datastore = [ds]
                host.network = [net]
                # Only 1 GB free per host — template needs 4 GB
                host.hardware.memorySize = 5 * 1024**3   # 5 GB total
                host.summary.quickStats.overallMemoryUsage = 4096 + 512  # 4.5 GB used → 512 MB free
                root_pool = MagicMock(spec=vim.ResourcePool)
                root_pool.name = "Resources"
                root_pool.resourcePool = []
                cluster_obj.host = [host]
                cluster_obj.resourcePool = root_pool
                mock_cluster.return_value = cluster_obj

                from vcenter.exceptions import InsufficientMemoryError
                with pytest.raises(InsufficientMemoryError):
                    provider.deploy_vm(_make_deploy_params())
