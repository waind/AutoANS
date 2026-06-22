import pytest
from vcenter.models import (
    VMTemplate, Cluster, Datastore, Network, ResourcePool,
    DeployParams, DeployResult,
)


def test_vm_template_fields():
    t = VMTemplate(name="win2022-base", moid="vm-101", guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
    assert t.name == "win2022-base"
    assert t.moid == "vm-101"
    assert t.guest_id == "windows9Server64Guest"
    assert t.os_fullname == "Windows Server 2022"


def test_cluster_fields():
    c = Cluster(
        name="Cluster-Prod", datacenter="DC1",
        cpu_total_mhz=40000, cpu_used_mhz=12000, cpu_pct=30.0,
        memory_total_mb=131072, memory_used_mb=65536, memory_pct=50.0,
        host_count=4,
    )
    assert c.cpu_pct == 30.0
    assert c.host_count == 4


def test_datastore_fields():
    d = Datastore(name="DS-SSD-01", capacity_gb=2048.0, free_gb=1024.0, free_pct=50.0, type="VMFS")
    assert d.free_gb == 1024.0


def test_network_fields():
    n = Network(name="VLAN-100-Prod", type="distributed", vlan_id=100)
    assert n.vlan_id == 100

    n2 = Network(name="VM Network", type="standard", vlan_id=None)
    assert n2.vlan_id is None


def test_resource_pool_fields():
    rp = ResourcePool(name="Resources", cpu_limit_mhz=None, memory_limit_mb=None)
    assert rp.name == "Resources"


def test_deploy_params_defaults():
    p = DeployParams(
        template_name="win2022-base",
        vm_name="web-01",
        cluster="Cluster-Prod",
        datastore="DS-SSD-01",
        network="VLAN-100-Prod",
    )
    assert p.resource_pool == "Resources"
    assert p.power_on is True
    assert p.cpu_count is None
    assert p.memory_mb is None


def test_deploy_result_fields():
    r = DeployResult(
        vm_name="web-01", moid="vm-1042", power_state="poweredOn",
        cluster="Cluster-Prod", datastore="DS-SSD-01", network="VLAN-100-Prod",
        features=[],
    )
    assert r.features == []
