import pytest
from unittest.mock import MagicMock, patch
from pyVmomi import vim
from vcenter.config import VCenterConfig
from vcenter.providers.vcenter import VCenterProvider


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


def _make_mock_vm(name="web-01", power_state="poweredOn", is_template=False,
                  cpu=4, mem_mb=8192, num_disks=1, disk_gb=40):
    vm = MagicMock()
    vm.config.name = name
    vm.config.template = is_template
    vm.config.guestId = "windows9Server64Guest"
    vm.config.guestFullName = "Windows Server 2022"
    vm.config.hardware.numCPU = cpu
    vm.config.hardware.memoryMB = mem_mb
    vm._moId = "vm-999"

    disk = MagicMock(spec=vim.vm.device.VirtualDisk)
    disk.capacityInBytes = disk_gb * 1024**3
    nic = MagicMock(spec=vim.vm.device.VirtualEthernetCard)
    vm.config.hardware.device = [disk] * num_disks + [nic]

    vm.runtime.powerState = power_state
    cluster = MagicMock(spec=vim.ClusterComputeResource)
    cluster.name = "Cluster-Prod"
    cluster.parent = MagicMock(spec=vim.Datacenter)
    cluster.parent.name = "DC1"
    vm.runtime.host = MagicMock()
    vm.runtime.host.parent = cluster

    net = MagicMock()
    net.name = "VLAN-100-Prod"
    vm.network = [net]

    ds = MagicMock()
    ds.summary.name = "DS-SSD-01"
    vm.datastore = [ds]

    vm.guest.toolsStatus = "toolsOk"

    return vm


def test_list_vms_excludes_templates_by_default(cfg, mock_si):
    si, content = mock_si
    live_vm = _make_mock_vm(name="web-01", is_template=False)
    template_vm = _make_mock_vm(name="win2022-template", is_template=True)

    container = MagicMock()
    container.view = [live_vm, template_vm]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            vms = provider.list_vms()

    assert len(vms) == 1
    assert vms[0].name == "web-01"
    assert vms[0].is_template is False


def test_list_vms_includes_templates_when_requested(cfg, mock_si):
    si, content = mock_si
    live_vm = _make_mock_vm(name="web-01")
    template_vm = _make_mock_vm(name="win2022-template", is_template=True)

    container = MagicMock()
    container.view = [live_vm, template_vm]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            vms = provider.list_vms(include_templates=True)

    assert len(vms) == 2


def test_list_vms_fields(cfg, mock_si):
    si, content = mock_si
    vm = _make_mock_vm(name="db-01", cpu=8, mem_mb=16384, num_disks=2, disk_gb=100)

    container = MagicMock()
    container.view = [vm]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            vms = provider.list_vms()

    v = vms[0]
    assert v.name == "db-01"
    assert v.cpu_count == 8
    assert v.memory_mb == 16384
    assert v.disk_count == 2
    assert v.total_disk_gb == 200.0
    assert v.cluster == "Cluster-Prod"
    assert v.datacenter == "DC1"
    assert v.networks == ["VLAN-100-Prod"]
    assert v.datastores == ["DS-SSD-01"]
    assert v.tools_status == "toolsOk"


def test_list_vms_skips_vms_without_config(cfg, mock_si):
    si, content = mock_si
    good_vm = _make_mock_vm(name="web-01")
    bad_vm = MagicMock()
    bad_vm.config = None

    container = MagicMock()
    container.view = [good_vm, bad_vm]
    content.viewManager.CreateContainerView.return_value = container

    with patch("vcenter.providers.vcenter.SmartConnect", return_value=si), \
         patch("vcenter.providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            vms = provider.list_vms()

    assert len(vms) == 1
