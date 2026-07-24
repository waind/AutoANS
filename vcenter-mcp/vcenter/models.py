from dataclasses import dataclass, field
from typing import Optional


@dataclass
class VMTemplate:
    name: str
    moid: str
    guest_id: str
    os_fullname: str


@dataclass
class Cluster:
    name: str
    datacenter: str
    cpu_total_mhz: int
    cpu_used_mhz: int
    cpu_pct: float
    memory_total_mb: int
    memory_used_mb: int
    memory_pct: float
    host_count: int


@dataclass
class Datastore:
    name: str
    capacity_gb: float
    free_gb: float
    free_pct: float
    type: str


@dataclass
class Network:
    name: str
    type: str  # "standard" or "distributed"
    vlan_id: Optional[int]


@dataclass
class ResourcePool:
    name: str
    cpu_limit_mhz: Optional[int]
    memory_limit_mb: Optional[int]


@dataclass
class Folder:
    name: str
    path: str  # full path under the datacenter's VM folder, e.g. "Customers/BAP"


@dataclass
class AdditionalNicSettings:
    """Static settings for a non-primary NIC (e.g. management). No gateway or
    DNS — those belong to the primary NIC only. None ip_address means DHCP."""
    ip_address: Optional[str] = None
    prefix_length: Optional[int] = None
    # Windows adapter display name. When None, VCenterProvider._build_post_
    # customization_script resolves a positional default ("Management" for
    # the first additional NIC, "NIC{n}" beyond that) — not here, since the
    # default depends on position among additional_nics.
    name: Optional[str] = None


@dataclass
class GuestCustomization:
    hostname: str
    ip_address: Optional[str] = None
    prefix_length: Optional[int] = None
    gateway: Optional[str] = None
    dns_servers: list[str] = field(default_factory=list)
    domain_suffix: Optional[str] = None
    primary_nic_name: str = "Production"  # Windows adapter display name for the primary NIC
    # Index-aligned with DeployParams.additional_networks
    additional_nics: list[AdditionalNicSettings] = field(default_factory=list)
    # Windows AD join at first boot (sysprep). Joins the default Computers
    # container — vSphere customization cannot target an OU; move via AD/Ansible.
    join_domain: bool = False
    domain_join_user: Optional[str] = None
    domain_join_password: Optional[str] = None
    # Local Administrator password on the template, needed so vSphere sysprep's
    # autoLogon can actually fire — without it, the post-customization RunOnce
    # script (NIC rename, IPv6 disable, DNS suffix clear, domain join) may never
    # run on first boot. None = template's local admin has no password.
    local_admin_password: Optional[str] = None


@dataclass
class DeployParams:
    template_name: str
    vm_name: str
    cluster: str
    datastore: str
    network: str
    resource_pool: str = "Resources"
    folder: Optional[str] = None  # None = same folder as the source template
    cpu_count: Optional[int] = None
    memory_mb: Optional[int] = None
    power_on: bool = True
    additional_networks: list[str] = field(default_factory=list)
    additional_disks_gb: list[int] = field(default_factory=list)
    customization: Optional[GuestCustomization] = None


@dataclass
class VMInfo:
    name: str
    power_state: str
    is_template: bool
    cluster: str
    datacenter: str
    cpu_count: int
    memory_mb: int
    disk_count: int
    total_disk_gb: float
    networks: list[str]
    datastores: list[str]
    guest_os: str
    guest_fullname: str
    tools_status: str
    moid: str


@dataclass
class DeployResult:
    vm_name: str
    moid: str
    power_state: str
    cluster: str
    datastore: str
    network: str
    features: list[str] = field(default_factory=list)
    ip_address: Optional[str] = None
    folder: Optional[str] = None
