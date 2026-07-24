import json
import pytest
from unittest.mock import MagicMock, patch
from vcenter.models import VMTemplate, Cluster, Datastore, Network, ResourcePool, Folder, DeployResult


@pytest.fixture
def mock_provider():
    provider = MagicMock()
    provider.__enter__ = lambda s: provider
    provider.__exit__ = MagicMock(return_value=False)
    return provider


def call_tool(name, arguments, mock_provider):
    """Helper: call the server dispatch function with a mocked provider."""
    import server
    with patch("server.get_provider", return_value=mock_provider):
        return server._dispatch(name, arguments)


def test_list_templates_tool(mock_provider):
    mock_provider.list_templates.return_value = [
        VMTemplate(name="win2022", moid="vm-1", guest_id="windows9Server64Guest", os_fullname="Windows Server 2022")
    ]
    result = call_tool("list_templates", {}, mock_provider)
    data = json.loads(result)
    assert len(data) == 1
    assert data[0]["name"] == "win2022"


def test_list_clusters_tool(mock_provider):
    mock_provider.list_clusters.return_value = [
        Cluster(name="Prod", datacenter="DC1", cpu_total_mhz=32000, cpu_used_mhz=8000,
                cpu_pct=25.0, memory_total_mb=65536, memory_used_mb=16384, memory_pct=25.0, host_count=2)
    ]
    result = call_tool("list_clusters", {}, mock_provider)
    data = json.loads(result)
    assert data[0]["cpu_pct"] == 25.0


def test_list_folders_tool(mock_provider):
    mock_provider.list_folders.return_value = [
        Folder(name="SQL", path="Production/SQL"),
    ]
    result = call_tool("list_folders", {"cluster": "Cluster-Prod"}, mock_provider)
    data = json.loads(result)
    assert data[0]["path"] == "Production/SQL"
    mock_provider.list_folders.assert_called_once_with("Cluster-Prod")


def test_deploy_vm_tool_passes_folder(mock_provider):
    mock_provider.deploy_vm.return_value = DeployResult(
        vm_name="web-01", moid="vm-1042", power_state="poweredOn",
        cluster="Cluster-Prod", datastore="DS-SSD-01", network="VLAN-100", folder="Production/SQL",
    )
    result = call_tool("deploy_vm", {
        "template_name": "win2022", "vm_name": "web-01",
        "cluster": "Cluster-Prod", "datastore": "DS-SSD-01", "network": "VLAN-100",
        "folder": "Production/SQL",
    }, mock_provider)
    data = json.loads(result)
    assert data["folder"] == "Production/SQL"
    params = mock_provider.deploy_vm.call_args[0][0]
    assert params.folder == "Production/SQL"


def test_deploy_vm_tool(mock_provider):
    mock_provider.deploy_vm.return_value = DeployResult(
        vm_name="web-01", moid="vm-1042", power_state="poweredOn",
        cluster="Cluster-Prod", datastore="DS-SSD-01", network="VLAN-100", features=[],
    )
    result = call_tool("deploy_vm", {
        "template_name": "win2022", "vm_name": "web-01",
        "cluster": "Cluster-Prod", "datastore": "DS-SSD-01", "network": "VLAN-100",
    }, mock_provider)
    data = json.loads(result)
    assert data["vm_name"] == "web-01"
    assert data["features"] == []


def test_template_not_found_returns_error(mock_provider):
    from vcenter.exceptions import TemplateNotFoundError
    mock_provider.deploy_vm.side_effect = TemplateNotFoundError("missing", ["win2022"])
    result = call_tool("deploy_vm", {
        "template_name": "missing", "vm_name": "web-01",
        "cluster": "Cluster-Prod", "datastore": "DS-SSD-01", "network": "VLAN-100",
    }, mock_provider)
    assert "missing" in result
    assert "win2022" in result
