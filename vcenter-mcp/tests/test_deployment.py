import json
import pytest

from vcenter.naming import NamingStandard, NamingError
from vcenter.ipam import MockNetBox, IPAMError
from vcenter.awx import MockAWX, AWXError
from vcenter.features import validate_features, load_features, FeatureError
from vcenter.models import DeployParams, GuestCustomization
from vcenter.providers.mock import MockProvider
from vcenter.exceptions import TemplateNotFoundError, VMAlreadyExistsError, ResourceNotFoundError


@pytest.fixture(autouse=True)
def fresh_state():
    MockProvider.reset()
    MockNetBox.reset()
    MockAWX.reset()
    yield
    MockProvider.reset()
    MockNetBox.reset()
    MockAWX.reset()


# --- naming ---

def test_generate_next_sequence():
    naming = NamingStandard()
    name = naming.generate("sl1", "web", ["sl1advxwebv01", "sl1advxwebv02"])
    assert name == "sl1advxwebv03"


def test_generate_fills_gaps():
    naming = NamingStandard()
    name = naming.generate("sl1", "web", ["sl1advxwebv02"])
    assert name == "sl1advxwebv01"


def test_generate_is_case_insensitive():
    naming = NamingStandard()
    assert naming.generate("SL1", "SQL", ["SL1ADVXSQLV01"]) == "sl1advxsqlv02"


def test_unknown_site_and_role():
    naming = NamingStandard()
    with pytest.raises(NamingError, match="Unknown site"):
        naming.generate("zz9", "web", [])
    with pytest.raises(NamingError, match="Unknown role"):
        naming.generate("sl1", "nope", [])


# --- ipam ---

def test_allocate_skips_gateway_dns_and_existing():
    ipam = MockNetBox(shared=False)
    result = ipam.allocate_ip("sl1", "sl1advxsqlv02")
    # .1 gateway, .10/.11 dns+active, .31-.34 active -> first free is .2
    assert result["ip"] == "10.120.10.2"
    assert result["status"] == "reserved"
    assert result["gateway"] == "10.120.10.1"
    assert result["prefix_length"] == 24


def test_allocations_are_sequential_and_recorded():
    ipam = MockNetBox(shared=False)
    first = ipam.allocate_ip("sl1", "vm-a")["ip"]
    second = ipam.allocate_ip("sl1", "vm-b")["ip"]
    assert first != second
    descriptions = {a["description"] for a in ipam.list_allocations("sl1")}
    assert {"vm-a", "vm-b"} <= descriptions


def test_reserved_lifecycle():
    ipam = MockNetBox(shared=False)
    ip = ipam.allocate_ip("sl1", "vm-a")["ip"]
    active = ipam.activate_ip("sl1", ip, "vm-a")
    assert active["status"] == "active"
    with pytest.raises(IPAMError, match="active"):
        ipam.release_ip("sl1", ip)


def test_release_reserved_ip():
    ipam = MockNetBox(shared=False)
    ip = ipam.allocate_ip("sl1", "vm-a")["ip"]
    assert ipam.release_ip("sl1", ip)["released"] is True
    assert ip not in {a["ip"] for a in ipam.list_allocations("sl1")}


def test_unknown_site():
    with pytest.raises(IPAMError, match="Unknown IPAM site"):
        MockNetBox(shared=False).allocate_ip("zz9", "vm-a")


# --- awx mock ---

def test_windows_job_progresses_through_stages():
    awx = MockAWX()
    job = awx.launch_workflow("vm-provisioning", {
        "vm_name": "sl1advxsqlv02", "ip": "10.120.10.2", "os_type": "windows",
        "site": "sl1", "features": ["domain-join", "sql-tools"],
    })
    assert job["status"] == "pending"
    stage_names = []
    for _ in range(10):
        status = awx.get_job(job["job_id"])
        if status["status"] == "successful":
            break
    assert status["status"] == "successful"
    stage_names = [s["stage"] for s in status["stages"]]
    assert "Join Active Directory domain" in stage_names
    assert any("sl1advxsqlv02" in line for line in status["output"])
    assert any("domain-join, sql-tools" in line for line in status["output"])


def test_linux_job_has_no_domain_join():
    awx = MockAWX()
    job = awx.launch_workflow("vm-provisioning", {
        "vm_name": "sl1advxdkrv01", "ip": "10.120.10.3", "os_type": "linux",
        "site": "sl1", "features": ["docker"],
    })
    status = awx.get_job(job["job_id"])
    assert all("Domain" not in s["stage"] for s in status["stages"])


def test_unknown_workflow_and_job():
    awx = MockAWX()
    with pytest.raises(AWXError):
        awx.launch_workflow("nope", {})
    with pytest.raises(AWXError):
        awx.get_job(99999)


# --- features ---

def test_feature_validation():
    validate_features(["domain-join", "iis"], "windows")
    with pytest.raises(FeatureError, match="does not apply"):
        validate_features(["domain-join"], "linux")
    with pytest.raises(FeatureError, match="Unknown feature"):
        validate_features(["quake-server"], "windows")
    assert "docker" in load_features()


# --- mock provider ---

def test_mock_deploy_with_customization():
    p = MockProvider(shared=False)
    result = p.deploy_vm(DeployParams(
        template_name="WIN2022-SQL-TMPL", vm_name="sl1advxsqlv02",
        cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
        customization=GuestCustomization(hostname="sl1advxsqlv02", ip_address="10.120.10.2"),
    ))
    assert result.ip_address == "10.120.10.2"
    assert result.power_state == "poweredOn"
    assert "sl1advxsqlv02" in p.list_vm_names()
    with pytest.raises(VMAlreadyExistsError):
        p.deploy_vm(DeployParams(
            template_name="WIN2022-SQL-TMPL", vm_name="SL1ADVXSQLV02",
            cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
        ))


def test_mock_deploy_validates_placement():
    p = MockProvider(shared=False)
    with pytest.raises(TemplateNotFoundError):
        p.deploy_vm(DeployParams(
            template_name="NOPE", vm_name="x", cluster="SL1-PROD-01",
            datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod"))
    with pytest.raises(ResourceNotFoundError):
        p.deploy_vm(DeployParams(
            template_name="WIN2022-STD-TMPL", vm_name="x", cluster="SL1-PROD-01",
            datastore="NOPE", network="VLAN120-Servers-Prod"))


def test_template_refresh_lifecycle():
    p = MockProvider(shared=False)
    p.convert_template_to_vm("WIN2022-STD-TMPL")
    assert "WIN2022-STD-TMPL" not in {t.name for t in p.list_templates()}

    p.snapshot_vm("WIN2022-STD-TMPL", "pre-update")
    p.power_on_vm("WIN2022-STD-TMPL")
    ip = p.get_guest_ip("WIN2022-STD-TMPL")
    assert ip["ip"] is not None  # maintenance DHCP address

    p.shutdown_vm("WIN2022-STD-TMPL")
    p.delete_snapshot("WIN2022-STD-TMPL", "pre-update")
    result = p.convert_vm_to_template("WIN2022-STD-TMPL")
    assert result["action"] == "converted_to_template"
    # Original template metadata preserved on round-trip
    tmpl = next(t for t in p.list_templates() if t.name == "WIN2022-STD-TMPL")
    assert tmpl.moid == "vm-2001"


def test_convert_to_template_requires_powered_off():
    p = MockProvider(shared=False)
    p.convert_template_to_vm("WIN2022-STD-TMPL")
    p.power_on_vm("WIN2022-STD-TMPL")
    with pytest.raises(ResourceNotFoundError):
        p.convert_vm_to_template("WIN2022-STD-TMPL")


def test_rollback_via_snapshot():
    p = MockProvider(shared=False)
    p.convert_template_to_vm("WIN2022-STD-TMPL")
    p.snapshot_vm("WIN2022-STD-TMPL", "pre-update")
    p.power_on_vm("WIN2022-STD-TMPL")
    reverted = p.revert_snapshot("WIN2022-STD-TMPL", "pre-update")
    assert reverted["power_state"] == "poweredOff"
    assert p.convert_vm_to_template("WIN2022-STD-TMPL")["action"] == "converted_to_template"


# --- server integration (mock mode end to end) ---

def test_server_end_to_end_mock_mode(monkeypatch):
    import server
    monkeypatch.setenv("PROVIDER_MODE", "mock")
    monkeypatch.setenv("IPAM_MODE", "mock")
    monkeypatch.setenv("AWX_MODE", "mock")

    name = json.loads(server.generate_vm_name(site="sl1", role="sql"))
    assert name["vm_name"] == "sl1advxsqlv02"

    ip = json.loads(server.allocate_ip(site="sl1", vm_name=name["vm_name"]))
    assert ip["status"] == "reserved"

    deployed = json.loads(server._dispatch("deploy_vm", {
        "template_name": "WIN2022-SQL-TMPL", "vm_name": name["vm_name"],
        "cluster": "SL1-PROD-01", "datastore": "SL1-VSAN-PROD",
        "network": "VLAN120-Servers-Prod", "hostname": name["vm_name"],
        "ip_address": ip["ip"], "prefix_length": ip["prefix_length"],
        "gateway": ip["gateway"], "dns_servers": ip["dns"], "domain_suffix": ip["domain"],
    }))
    assert deployed["ip_address"] == ip["ip"]

    job = json.loads(server.configure_vm(
        vm_name=name["vm_name"], ip=ip["ip"], os_type="windows", site="sl1",
        features=["domain-join", "baseline"]))
    assert "job_id" in job

    for _ in range(10):
        status = json.loads(server.get_job_status(job_id=job["job_id"]))
        if status["status"] == "successful":
            break
    assert status["status"] == "successful"

    # Workflow success flips the IP from reserved to active in IPAM
    allocations = json.loads(server.list_ip_allocations(site="sl1"))
    ours = next(a for a in allocations if a["ip"] == ip["ip"])
    assert ours["status"] == "active"
    assert ours["description"] == name["vm_name"]

    # Next name for the same role advances
    next_name = json.loads(server.generate_vm_name(site="sl1", role="sql"))
    assert next_name["vm_name"] == "sl1advxsqlv03"
