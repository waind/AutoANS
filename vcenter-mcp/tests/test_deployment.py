import json
import pytest

from vcenter.naming import NamingStandard, NamingError
from vcenter.ipam import MockNetBox, IPAMError
from vcenter.awx import MockAWX, AWXError
from vcenter.features import validate_features, load_features, FeatureError
from vcenter.models import DeployParams, GuestCustomization
from vcenter.providers.mock import MockProvider
from vcenter.exceptions import (
    TemplateNotFoundError, VMAlreadyExistsError, ResourceNotFoundError, ClusterNotFoundError,
)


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


def test_mock_get_guest_ip_reports_domain_joined_hostname():
    p = MockProvider(shared=False)
    p.deploy_vm(DeployParams(
        template_name="WIN2022-STD-TMPL", vm_name="sl1advxwebv09",
        cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
        customization=GuestCustomization(
            hostname="sl1advxwebv09", ip_address="10.120.10.9",
            join_domain=True, domain_suffix="ad.advancedito.com"),
    ))
    result = p.get_guest_ip("sl1advxwebv09")
    assert result["guest_hostname"] == "sl1advxwebv09.ad.advancedito.com"


def test_mock_get_guest_ip_workgroup_hostname_has_no_domain_suffix():
    p = MockProvider(shared=False)
    p.deploy_vm(DeployParams(
        template_name="WIN2022-STD-TMPL", vm_name="sl1advxwebv10",
        cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
        customization=GuestCustomization(hostname="sl1advxwebv10", ip_address="10.120.10.10"),
    ))
    result = p.get_guest_ip("sl1advxwebv10")
    assert result["guest_hostname"] == "sl1advxwebv10"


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


def test_mock_list_folders():
    p = MockProvider(shared=False)
    folders = p.list_folders("SL1-PROD-01")
    assert {"Production", "Production/SQL", "Customers"} <= {f.path for f in folders}


def test_mock_deploy_with_folder():
    p = MockProvider(shared=False)
    result = p.deploy_vm(DeployParams(
        template_name="WIN2022-SQL-TMPL", vm_name="sl1advxsqlv02",
        cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
        folder="Production/SQL",
    ))
    assert result.folder == "Production/SQL"


def test_mock_deploy_rejects_unknown_folder():
    p = MockProvider(shared=False)
    with pytest.raises(ResourceNotFoundError):
        p.deploy_vm(DeployParams(
            template_name="WIN2022-SQL-TMPL", vm_name="sl1advxsqlv02",
            cluster="SL1-PROD-01", datastore="SL1-VSAN-PROD", network="VLAN120-Servers-Prod",
            folder="Nope/Nowhere",
        ))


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


# --- vSphere guest customization spec (real provider, no connection needed) ---

def _spec_provider():
    from vcenter.config import VCenterConfig
    from vcenter.providers.vcenter import VCenterProvider
    return VCenterProvider(VCenterConfig(host="x", user="u", password="p", port=443, verify_ssl=False))


def _template(guest_id, nics=1):
    from unittest.mock import MagicMock
    from pyVmomi import vim
    t = MagicMock()
    t.config.guestId = guest_id
    t.config.hardware.device = [MagicMock(spec=vim.vm.device.VirtualVmxnet3) for _ in range(nics)]
    return t


def _params(**cust_kwargs):
    return DeployParams(
        template_name="T", vm_name="sl1advxsqlv02", cluster="C", datastore="D", network="N",
        customization=GuestCustomization(**cust_kwargs),
    )


def test_windows_customization_spec():
    from pyVmomi import vim
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest"),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1", dns_servers=["10.120.10.10", "10.120.10.11"],
                domain_suffix="ad.advancedito.com"),
    )
    assert isinstance(spec.identity, vim.vm.customization.Sysprep)
    assert spec.identity.userData.computerName.name == "sl1advxsqlv02"
    assert spec.identity.identification.joinWorkgroup == "WORKGROUP"  # AD join stays in Ansible
    assert spec.identity.guiUnattended.autoLogon is True
    assert spec.identity.guiUnattended.autoLogonCount == 1
    assert spec.identity.guiUnattended.password is None  # no local_admin_password given
    # Chunked across many short commands — vSphere's GuiRunOnce silently
    # corrupts the answer file above ~255 chars in a single command.
    assert len(spec.identity.guiRunOnce.commandList) > 1
    assert all(len(c) < 250 for c in spec.identity.guiRunOnce.commandList)
    nic = spec.nicSettingMap[0].adapter
    assert nic.ip.ipAddress == "10.120.10.2"
    assert nic.subnetMask == "255.255.255.0"
    assert nic.gateway == ["10.120.10.1"]
    assert spec.globalIPSettings.dnsServerList == ["10.120.10.10", "10.120.10.11"]


def test_windows_local_admin_password_enables_autologon_password():
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest"),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1", local_admin_password="AdminP@ss1"),
    )
    password = spec.identity.guiUnattended.password
    assert password.plainText is True
    assert password.value == "AdminP@ss1"


def test_linux_customization_spec_and_dhcp():
    from pyVmomi import vim
    spec = _spec_provider()._build_customization_spec(
        _template("ubuntu64Guest"),
        _params(hostname="sl1advxdkrv01", domain_suffix="ad.advancedito.com"),
    )
    assert isinstance(spec.identity, vim.vm.customization.LinuxPrep)
    assert spec.identity.hostName.name == "sl1advxdkrv01"
    assert isinstance(spec.nicSettingMap[0].adapter.ip, vim.vm.customization.DhcpIpGenerator)


def test_customization_adapter_per_nic():
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest", nics=2),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1"),
    )
    assert len(spec.nicSettingMap) == 2  # primary static + second NIC DHCP


def test_second_nic_static_without_gateway():
    from pyVmomi import vim
    from vcenter.models import AdditionalNicSettings
    params = DeployParams(
        template_name="T", vm_name="x", cluster="C", datastore="D", network="N",
        additional_networks=["MGMT_VLAN"],
        customization=GuestCustomization(
            hostname="sl1bapmsqlv01", ip_address="10.120.10.2", prefix_length=24,
            gateway="10.120.10.1", dns_servers=["10.120.10.10"],
            additional_nics=[AdditionalNicSettings(ip_address="10.99.1.5", prefix_length=24)],
        ),
    )
    spec = _spec_provider()._build_customization_spec(_template("windows2019srvNext_64Guest"), params)
    assert len(spec.nicSettingMap) == 2
    mgmt = spec.nicSettingMap[1].adapter
    assert mgmt.ip.ipAddress == "10.99.1.5"
    assert mgmt.subnetMask == "255.255.255.0"
    assert not mgmt.gateway          # management NIC: no gateway
    assert not mgmt.dnsServerList    # and no DNS
    # primary keeps its gateway
    assert spec.nicSettingMap[0].adapter.gateway == ["10.120.10.1"]


def test_second_nic_ip_requires_prefix():
    from vcenter.exceptions import VCenterTaskError
    from vcenter.models import AdditionalNicSettings
    params = DeployParams(
        template_name="T", vm_name="x", cluster="C", datastore="D", network="N",
        additional_networks=["MGMT_VLAN"],
        customization=GuestCustomization(
            hostname="x", ip_address="10.120.10.2", prefix_length=24, gateway="10.120.10.1",
            additional_nics=[AdditionalNicSettings(ip_address="10.99.1.5")],
        ),
    )
    with pytest.raises(VCenterTaskError, match="prefix_length"):
        _spec_provider()._build_customization_spec(_template("windows2019srvNext_64Guest"), params)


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
    # Chunked across many short commands (see test_windows_customization_spec) —
    # reassemble them the same way the guest-side decode command does, to prove
    # the real script (including the domain join) survives the round trip.
    from vcenter.providers.vcenter import _RUNONCE_CHUNK_FILE
    commands = spec.identity.guiRunOnce.commandList
    assert len(commands) > 1
    assert all(len(c) < 250 for c in commands)
    *chunk_commands, final_command = commands
    encoded = "".join(
        c.split("cmd.exe /c echo ", 1)[1].split(f">>{_RUNONCE_CHUNK_FILE}", 1)[0]
        for c in chunk_commands
    )
    assert _RUNONCE_CHUNK_FILE in final_command
    decoded = base64.b64decode(encoded).decode("utf-16-le")
    assert "Add-Computer -DomainName $domain -Credential $cred -Restart -Force" in decoded

    with pytest.raises(VCenterTaskError, match="AD_JOIN_USER"):
        _spec_provider()._build_customization_spec(
            _template("windows2019srvNext_64Guest"),
            _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                    gateway="10.120.10.1", domain_suffix="ad.advancedito.com",
                    join_domain=True))


def test_customization_spec_never_sets_dns_suffix():
    spec = _spec_provider()._build_customization_spec(
        _template("windows2019srvNext_64Guest"),
        _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2", prefix_length=24,
                gateway="10.120.10.1", domain_suffix="ad.advancedito.com"),
    )
    assert spec.globalIPSettings.dnsSuffixList in (None, [])
    assert spec.nicSettingMap[0].adapter.dnsDomain is None


def test_customization_rejects_long_windows_name_and_partial_ip():
    from vcenter.exceptions import VCenterTaskError
    p = _spec_provider()
    with pytest.raises(VCenterTaskError, match="15 characters"):
        p._build_customization_spec(
            _template("windows2019srvNext_64Guest"),
            _params(hostname="averylongwindowshostname"))
    with pytest.raises(VCenterTaskError, match="prefix_length and gateway"):
        p._build_customization_spec(
            _template("windows2019srvNext_64Guest"),
            _params(hostname="sl1advxsqlv02", ip_address="10.120.10.2"))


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


# --- multi-vCenter registry ---

REGISTRY_YAML = """
vcenters:
  - key: sl1
    name: Slough vCenter
    host: sl1-vc.example.com
    user: svc@sso.local
    password: pw1
  - key: ma1
    host: ma1-vc.example.com
    user: svc@sso.local
    password: pw2
    verify_ssl: false
"""


def test_vcenter_registry_from_yaml(monkeypatch, tmp_path):
    from vcenter.config import VCenterConfig, list_vcenters
    registry = tmp_path / "vcenters.yml"
    registry.write_text(REGISTRY_YAML, encoding="utf-8")
    monkeypatch.setenv("VCENTERS_FILE", str(registry))

    entries = list_vcenters()
    assert [e["key"] for e in entries] == ["sl1", "ma1"]
    assert entries[0]["name"] == "Slough vCenter"

    default = VCenterConfig.from_env()
    assert default.host == "sl1-vc.example.com"  # first entry is the default
    assert default.port == 443
    assert default.verify_ssl is True

    ma1 = VCenterConfig.from_env("ma1")
    assert ma1.host == "ma1-vc.example.com"
    assert ma1.verify_ssl is False

    with pytest.raises(ValueError, match="Unknown vCenter"):
        VCenterConfig.from_env("zz9")


def test_vcenter_registry_missing_fields(monkeypatch, tmp_path):
    from vcenter.config import VCenterConfig
    registry = tmp_path / "vcenters.yml"
    registry.write_text("vcenters:\n  - key: sl1\n    host: sl1-vc.example.com\n", encoding="utf-8")
    monkeypatch.setenv("VCENTERS_FILE", str(registry))
    with pytest.raises(ValueError, match="missing required fields: user, password"):
        VCenterConfig.from_env("sl1")


def test_mock_provider_scopes_to_vcenter():
    all_clusters = {c.name for c in MockProvider(shared=False).list_clusters()}
    assert {"SL1-PROD-01", "SL1-DEV-01", "MA1-PROD-01"} <= all_clusters

    ma1 = MockProvider(shared=False, vcenter="ma1")
    assert [c.name for c in ma1.list_clusters()] == ["MA1-PROD-01"]
    with pytest.raises(ClusterNotFoundError):
        ma1.list_datastores("SL1-PROD-01")  # not visible from ma1

    vcenters = MockProvider(shared=False).list_vcenters()
    assert [v["key"] for v in vcenters] == ["sl1", "ma1"]

    with pytest.raises(ResourceNotFoundError):
        MockProvider(shared=False, vcenter="zz9")


def test_server_list_vcenters_and_scoping(monkeypatch):
    import server
    monkeypatch.setenv("PROVIDER_MODE", "mock")
    vcs = json.loads(server.list_vcenters())
    assert [v["key"] for v in vcs] == ["sl1", "ma1"]

    ma1_clusters = json.loads(server.list_clusters(vcenter="ma1"))
    assert [c["name"] for c in ma1_clusters] == ["MA1-PROD-01"]

    bad = json.loads(server.list_clusters(vcenter="zz9"))
    assert "error" in bad


def test_deploy_domain_defaults_from_env(monkeypatch):
    import server
    from unittest.mock import MagicMock, patch
    from vcenter.models import DeployResult
    monkeypatch.setenv("AD_DOMAIN", "ad.example.com")
    monkeypatch.setenv("AD_JOIN_USER", "svc_join@ad.example.com")
    monkeypatch.setenv("AD_JOIN_PASSWORD", "pw")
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
            "gateway": "10.0.0.1", "join_domain": True,
        })
    params = provider.deploy_vm.call_args[0][0]
    assert params.customization.domain_suffix == "ad.example.com"  # from AD_DOMAIN
    assert params.customization.join_domain is True
    assert params.customization.domain_join_user == "svc_join@ad.example.com"


def test_deploy_local_admin_password_from_env(monkeypatch):
    import server
    from unittest.mock import MagicMock, patch
    from vcenter.models import DeployResult
    monkeypatch.setenv("WINDOWS_LOCAL_ADMIN_PASSWORD", "AdminP@ss1")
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
    assert params.customization.local_admin_password == "AdminP@ss1"


def test_deploy_local_admin_password_none_when_unset(monkeypatch):
    import server
    from unittest.mock import MagicMock, patch
    from vcenter.models import DeployResult
    monkeypatch.delenv("WINDOWS_LOCAL_ADMIN_PASSWORD", raising=False)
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
    assert params.customization.local_admin_password is None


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


def test_post_customization_script_escapes_single_quotes_in_interpolated_values():
    cust = GuestCustomization(
        hostname="x", ip_address="10.1.1.5", primary_nic_name="O'Brien-Prod",
        join_domain=True, domain_suffix="ad.example.com",
        domain_join_user="svc@ad.example.com", domain_join_password="p'w'd",
    )
    script = _spec_provider()._build_post_customization_script(cust)
    assert "-NewName 'O''Brien-Prod'" in script
    assert "ConvertTo-SecureString 'p''w''d' -AsPlainText -Force" in script


# --- chunked GuiRunOnce delivery (vSphere's ~255-char-per-command limit) ---

def test_chunked_runonce_commands_all_stay_under_length_limit():
    from vcenter.providers.vcenter import _build_chunked_runonce_commands
    encoded = "A" * 7344  # realistic size for a full post-customization script
    commands = _build_chunked_runonce_commands(encoded)
    assert len(commands) > 1
    for cmd in commands:
        assert len(cmd) < 250, f"command exceeds safe length ({len(cmd)} chars): {cmd[:60]}..."


def test_chunked_runonce_commands_reassemble_to_original_encoded_string():
    from vcenter.providers.vcenter import _build_chunked_runonce_commands, _RUNONCE_CHUNK_FILE
    encoded = "QUJDREVGRw==" * 50  # arbitrary but realistic base64-alphabet content
    commands = _build_chunked_runonce_commands(encoded)
    *chunk_commands, final_command = commands
    reassembled = "".join(
        cmd.split(f"cmd.exe /c echo ", 1)[1].split(f">>{_RUNONCE_CHUNK_FILE}", 1)[0]
        for cmd in chunk_commands
    )
    assert reassembled == encoded
    assert _RUNONCE_CHUNK_FILE in final_command
    assert "FromBase64String" in final_command
    assert "-replace '\\s',''" in final_command  # strips the newlines each echo appends


def test_chunked_runonce_commands_handles_short_input():
    from vcenter.providers.vcenter import _build_chunked_runonce_commands
    commands = _build_chunked_runonce_commands("QQ==")
    assert len(commands) == 2  # one chunk command + the final decode/exec command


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
