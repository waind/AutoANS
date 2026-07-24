from vcenter.models import Cluster, Datastore, Folder, Network, VMTemplate
from generate_deploy_config import render_deploy_config

DATASTORES = [
    Datastore(name="DS_SMALL", capacity_gb=100.0, free_gb=10.0, free_pct=10.0, type="VMFS"),
    Datastore(name="DS_BIG", capacity_gb=1000.0, free_gb=900.0, free_pct=90.0, type="vsan"),
]
NETWORKS = [
    Network(name="BAP_CORP_VLAN_1242", type="distributed", vlan_id=1242),
    Network(name="OTHER_VLAN_99", type="distributed", vlan_id=99),
]
NETWORKS_WITH_MGMT = NETWORKS + [
    Network(name="BAP_CORP-MGMT_VLAN_1342", type="distributed", vlan_id=1342),
]
TEMPLATES = [
    VMTemplate(name="SL1_W22_STD_Template", moid="vm-1", guest_id="windows2019srvNext_64Guest",
               os_fullname="Microsoft Windows Server 2022 (64-bit)"),
]


def test_render_includes_placement_and_sorts_datastores_by_free_space():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="SL1 VSI Cluster",
        datastores=DATASTORES, networks=NETWORKS, templates=TEMPLATES,
        generated_at="2026-01-01T00:00:00",
    )
    assert "vcenter: sl1_vsi" in text
    assert 'cluster: SL1 VSI Cluster' in text
    assert text.index("DS_BIG") < text.index("DS_SMALL")  # 90% free listed first
    assert "SL1_W22_STD_Template" in text
    assert "vm_name: <required>" in text
    assert "tip: rerun with --site/--role" in text


def test_render_filters_networks():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=NETWORKS, templates=[],
        net_filter="BAP", generated_at="2026-01-01T00:00:00",
    )
    assert "BAP_CORP_VLAN_1242" in text
    assert "OTHER_VLAN_99" not in text
    assert "matching 'BAP' (1 of 2 total)" in text


def test_render_suggests_name_from_naming_standard():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=[], templates=[],
        vm_names=["sl1advxsqlv01"], site="sl1", role="sql",
        generated_at="2026-01-01T00:00:00",
    )
    assert "vm_name: sl1advxsqlv02" in text
    assert "suggested by the naming standard" in text


def test_render_mgmt_nic_off_by_default_is_commented_out():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=NETWORKS_WITH_MGMT, templates=[],
        generated_at="2026-01-01T00:00:00",
    )
    assert "#additional_networks:" in text
    assert "\nadditional_networks:" not in text


def test_render_mgmt_nic_active_lists_candidates():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=NETWORKS_WITH_MGMT, templates=[],
        mgmt_nic=True, generated_at="2026-01-01T00:00:00",
    )
    assert "\nadditional_networks:" in text
    assert "\nadditional_nic_ips:" in text
    assert "BAP_CORP-MGMT_VLAN_1342" in text
    assert "Portgroups with 'mgmt' in the name (1 of 3 total)" in text
    assert "#additional_networks:" not in text


def test_render_folders_section_lists_paths():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=[], templates=[],
        folders=[Folder(name="SQL", path="Production/SQL"), Folder(name="Customers", path="Customers")],
        generated_at="2026-01-01T00:00:00",
    )
    assert "Production/SQL" in text
    assert "Customers" in text
    assert "#folder: <optional>" in text


def test_render_no_folders_found_says_so():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=[], templates=[],
        generated_at="2026-01-01T00:00:00",
    )
    assert "No VM folders found" in text
    assert "#folder: <optional>" in text


def test_render_reports_unknown_site_without_crashing():
    text = render_deploy_config(
        vcenter="sl1_vsi", cluster="C", datastores=[], networks=[], templates=[],
        site="zz9", role="sql", generated_at="2026-01-01T00:00:00",
    )
    assert "vm_name: <required>" in text
    assert "naming suggestion unavailable" in text
    assert "Unknown site" in text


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
