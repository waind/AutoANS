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
class DeployParams:
    template_name: str
    vm_name: str
    cluster: str
    datastore: str
    network: str
    resource_pool: str = "Resources"
    cpu_count: Optional[int] = None
    memory_mb: Optional[int] = None
    power_on: bool = True


@dataclass
class DeployResult:
    vm_name: str
    moid: str
    power_state: str
    cluster: str
    datastore: str
    network: str
    features: list[str] = field(default_factory=list)
