# vCenter MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a pyVmomi-based MCP server that lets an AI deploy VMs from traditional vSphere templates with resource-aware placement discovery.

**Architecture:** Three-layer design: MCP tool interface → abstract HypervisorProvider → vCenter pyVmomi implementation. The tool layer never touches pyVmomi directly, so the provider can be swapped for Proxmox/Nutanix in future without changing the MCP interface.

**Tech Stack:** Python 3.11+, pyVmomi 8+, mcp (FastMCP), pydantic 2, python-dotenv, pytest

---

## File Map

| File | Responsibility |
|---|---|
| `vcenter-mcp/requirements.txt` | Dependencies |
| `vcenter-mcp/.env.example` | Config documentation |
| `vcenter-mcp/models.py` | Shared dataclasses: VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult |
| `vcenter-mcp/config.py` | Load and validate env vars |
| `vcenter-mcp/providers/__init__.py` | Empty |
| `vcenter-mcp/providers/base.py` | Abstract HypervisorProvider base class |
| `vcenter-mcp/providers/vcenter.py` | pyVmomi implementation |
| `vcenter-mcp/exceptions.py` | Custom exception types |
| `vcenter-mcp/server.py` | FastMCP entry point, tool definitions |
| `vcenter-mcp/tests/test_models.py` | Model construction and serialisation tests |
| `vcenter-mcp/tests/test_config.py` | Config validation tests |
| `vcenter-mcp/tests/test_vcenter.py` | Provider tests with mocked pyVmomi |
| `vcenter-mcp/tests/test_server.py` | MCP tool routing tests |

---

## Task 1: Project Scaffold

**Files:**
- Create: `vcenter-mcp/requirements.txt`
- Create: `vcenter-mcp/.env.example`
- Create: `vcenter-mcp/tests/__init__.py`
- Create: `vcenter-mcp/providers/__init__.py`

- [ ] **Step 1: Create the project directory and files**

```
vcenter-mcp/
├── requirements.txt
├── .env.example
├── providers/
│   └── __init__.py
└── tests/
    └── __init__.py
```

`vcenter-mcp/requirements.txt`:
```
mcp>=1.0
pyVmomi>=8.0
pydantic>=2.0
python-dotenv>=1.0
pytest>=8.0
pytest-asyncio>=0.23
```

`vcenter-mcp/.env.example`:
```
# Required
VCENTER_HOST=vcenter.example.com
VCENTER_USER=administrator@vsphere.local
VCENTER_PASSWORD=your-password-here

# Optional
VCENTER_PORT=443
VCENTER_VERIFY_SSL=true
```

`vcenter-mcp/providers/__init__.py`: empty file

`vcenter-mcp/tests/__init__.py`: empty file

- [ ] **Step 2: Install dependencies**

Run from inside `vcenter-mcp/`:
```
pip install -r requirements.txt
```

Expected: all packages install without error. pyVmomi and mcp are the important ones.

- [ ] **Step 3: Commit**

```bash
git add vcenter-mcp/
git commit -m "feat: scaffold vcenter-mcp project"
```

---

## Task 2: Shared Models

**Files:**
- Create: `vcenter-mcp/models.py`
- Create: `vcenter-mcp/tests/test_models.py`

- [ ] **Step 1: Write the failing tests**

`vcenter-mcp/tests/test_models.py`:
```python
import pytest
from models import (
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
```

- [ ] **Step 2: Run tests — verify they fail**

```
cd vcenter-mcp
pytest tests/test_models.py -v
```

Expected: `ModuleNotFoundError: No module named 'models'`

- [ ] **Step 3: Write models.py**

`vcenter-mcp/models.py`:
```python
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
    features: list = field(default_factory=list)
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_models.py -v
```

Expected: all 7 tests PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/models.py vcenter-mcp/tests/test_models.py
git commit -m "feat: add shared models"
```

---

## Task 3: Configuration

**Files:**
- Create: `vcenter-mcp/config.py`
- Create: `vcenter-mcp/tests/test_config.py`

- [ ] **Step 1: Write the failing tests**

`vcenter-mcp/tests/test_config.py`:
```python
import os
import pytest
from unittest.mock import patch


def test_config_loads_required_vars():
    env = {
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
    }
    with patch.dict(os.environ, env, clear=True):
        from config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.host == "vc.example.com"
    assert cfg.user == "admin@vsphere.local"
    assert cfg.password == "secret"
    assert cfg.port == 443
    assert cfg.verify_ssl is True


def test_config_optional_port_override():
    env = {
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
        "VCENTER_PORT": "8443",
    }
    with patch.dict(os.environ, env, clear=True):
        from config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.port == 8443


def test_config_verify_ssl_false():
    env = {
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
        "VCENTER_VERIFY_SSL": "false",
    }
    with patch.dict(os.environ, env, clear=True):
        from config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.verify_ssl is False


def test_config_raises_on_missing_required():
    with patch.dict(os.environ, {}, clear=True):
        from config import VCenterConfig
        with pytest.raises(ValueError, match="VCENTER_HOST"):
            VCenterConfig.from_env()
```

- [ ] **Step 2: Run tests — verify they fail**

```
pytest tests/test_config.py -v
```

Expected: `ModuleNotFoundError: No module named 'config'`

- [ ] **Step 3: Write config.py**

`vcenter-mcp/config.py`:
```python
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class VCenterConfig:
    host: str
    user: str
    password: str
    port: int
    verify_ssl: bool

    @classmethod
    def from_env(cls) -> "VCenterConfig":
        missing = [v for v in ("VCENTER_HOST", "VCENTER_USER", "VCENTER_PASSWORD") if not os.getenv(v)]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

        return cls(
            host=os.environ["VCENTER_HOST"],
            user=os.environ["VCENTER_USER"],
            password=os.environ["VCENTER_PASSWORD"],
            port=int(os.getenv("VCENTER_PORT", "443")),
            verify_ssl=os.getenv("VCENTER_VERIFY_SSL", "true").lower() != "false",
        )
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_config.py -v
```

Expected: all 4 tests PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/config.py vcenter-mcp/tests/test_config.py
git commit -m "feat: add config loading"
```

---

## Task 4: Custom Exceptions

**Files:**
- Create: `vcenter-mcp/exceptions.py`

No dedicated test file — exceptions are tested via the provider tests in later tasks.

- [ ] **Step 1: Write exceptions.py**

`vcenter-mcp/exceptions.py`:
```python
class VCenterConnectionError(Exception):
    """Raised when pyVmomi cannot connect to vCenter."""


class AuthenticationError(Exception):
    """Raised when vCenter rejects credentials."""


class TemplateNotFoundError(Exception):
    def __init__(self, name: str, available: list[str]):
        self.name = name
        self.available = available
        super().__init__(f"Template '{name}' not found. Available: {', '.join(available)}")


class DatastoreFullError(Exception):
    def __init__(self, name: str, free_gb: float):
        super().__init__(f"Datastore '{name}' has only {free_gb:.1f} GB free.")


class VMAlreadyExistsError(Exception):
    def __init__(self, name: str):
        super().__init__(f"A VM named '{name}' already exists in vCenter.")


class ClusterNotFoundError(Exception):
    def __init__(self, name: str):
        super().__init__(f"Cluster '{name}' not found.")


class ResourceNotFoundError(Exception):
    def __init__(self, resource_type: str, name: str):
        super().__init__(f"{resource_type} '{name}' not found.")


class VCenterTaskError(Exception):
    """Raised when a vCenter async task fails."""
```

- [ ] **Step 2: Commit**

```bash
git add vcenter-mcp/exceptions.py
git commit -m "feat: add custom exception types"
```

---

## Task 5: Provider Base Class

**Files:**
- Create: `vcenter-mcp/providers/base.py`

- [ ] **Step 1: Write providers/base.py**

`vcenter-mcp/providers/base.py`:
```python
from abc import ABC, abstractmethod
from models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult


class HypervisorProvider(ABC):

    @abstractmethod
    def list_templates(self) -> list[VMTemplate]:
        """Return all VM templates available in the inventory."""

    @abstractmethod
    def list_clusters(self) -> list[Cluster]:
        """Return all compute clusters with CPU and RAM utilisation."""

    @abstractmethod
    def list_datastores(self, cluster: str) -> list[Datastore]:
        """Return datastores accessible from the cluster, sorted by free space descending."""

    @abstractmethod
    def list_networks(self, cluster: str) -> list[Network]:
        """Return portgroups accessible from the cluster."""

    @abstractmethod
    def list_resource_pools(self, cluster: str) -> list[ResourcePool]:
        """Return resource pools within the cluster, including the root pool."""

    @abstractmethod
    def deploy_vm(self, params: DeployParams) -> DeployResult:
        """Clone a template to a new VM. Raises specific exceptions on failure."""

    def post_deploy_hook(self, result: DeployResult) -> None:
        """Phase 2 Ansible hook — intentionally no-op in this build."""
```

- [ ] **Step 2: Verify the abstract class cannot be instantiated**

```python
# Quick sanity check — run in python -c
python -c "
import sys; sys.path.insert(0, '.')
from providers.base import HypervisorProvider
try:
    HypervisorProvider()
    print('FAIL — should have raised TypeError')
except TypeError:
    print('PASS — abstract class cannot be instantiated')
"
```

Expected output: `PASS — abstract class cannot be instantiated`

- [ ] **Step 3: Commit**

```bash
git add vcenter-mcp/providers/base.py
git commit -m "feat: add abstract HypervisorProvider base class"
```

---

## Task 6: vCenter Provider — Connection Management

**Files:**
- Create: `vcenter-mcp/providers/vcenter.py`
- Create: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Write the failing connection test**

`vcenter-mcp/tests/test_vcenter.py`:
```python
import pytest
from unittest.mock import MagicMock, patch
from config import VCenterConfig
from providers.vcenter import VCenterProvider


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
    with patch("providers.vcenter.SmartConnect", return_value=si) as mock_connect, \
         patch("providers.vcenter.Disconnect") as mock_disconnect:
        provider = VCenterProvider(cfg)
        provider.connect()
        assert provider._si is not None
        provider.disconnect()
        mock_disconnect.assert_called_once_with(si)


def test_provider_context_manager(cfg, mock_si):
    si, content = mock_si
    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect") as mock_disconnect:
        with VCenterProvider(cfg) as provider:
            assert provider._si is not None
        mock_disconnect.assert_called_once()
```

- [ ] **Step 2: Run tests — verify they fail**

```
pytest tests/test_vcenter.py::test_provider_connects_and_disconnects tests/test_vcenter.py::test_provider_context_manager -v
```

Expected: `ModuleNotFoundError: No module named 'providers.vcenter'`

- [ ] **Step 3: Write providers/vcenter.py with connection only**

`vcenter-mcp/providers/vcenter.py`:
```python
import ssl
import time
from pyVim.connect import SmartConnect, Disconnect
from pyVmomi import vim
from config import VCenterConfig
from exceptions import (
    VCenterConnectionError, AuthenticationError, VCenterTaskError,
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError,
)
from models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult
from providers.base import HypervisorProvider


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

    # Stub implementations — filled in subsequent tasks
    def list_templates(self) -> list[VMTemplate]:
        raise NotImplementedError

    def list_clusters(self) -> list[Cluster]:
        raise NotImplementedError

    def list_datastores(self, cluster: str) -> list[Datastore]:
        raise NotImplementedError

    def list_networks(self, cluster: str) -> list[Network]:
        raise NotImplementedError

    def list_resource_pools(self, cluster: str) -> list[ResourcePool]:
        raise NotImplementedError

    def deploy_vm(self, params: DeployParams) -> DeployResult:
        raise NotImplementedError
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_vcenter.py::test_provider_connects_and_disconnects tests/test_vcenter.py::test_provider_context_manager -v
```

Expected: 2 PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: add vCenter provider with connection management"
```

---

## Task 7: list_templates

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing test**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            templates = provider.list_templates()

    assert len(templates) == 1
    assert templates[0].name == "win2022-base"
    assert templates[0].moid == "vm-101"
    assert templates[0].guest_id == "windows9Server64Guest"
    assert templates[0].os_fullname == "Windows Server 2022"
```

- [ ] **Step 2: Run test — verify it fails**

```
pytest tests/test_vcenter.py::test_list_templates -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement list_templates in providers/vcenter.py**

Replace the `list_templates` stub:
```python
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
```

- [ ] **Step 4: Run test — verify it passes**

```
pytest tests/test_vcenter.py::test_list_templates -v
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement list_templates"
```

---

## Task 8: list_clusters

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing test**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    mock_dc = MagicMock()
    mock_dc.name = "DC1"
    mock_dc.hostFolder.childEntity = [mock_cluster]
    mock_cluster.parent.parent = mock_dc

    container = MagicMock()
    container.view = [mock_cluster]
    content.viewManager.CreateContainerView.return_value = container

    # Make datacenter traversal work: walk up to find vim.Datacenter
    mock_cluster.parent = MagicMock(spec=vim.Datacenter)
    mock_cluster.parent.name = "DC1"

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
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
```

- [ ] **Step 2: Run test — verify it fails**

```
pytest tests/test_vcenter.py::test_list_clusters -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement list_clusters in providers/vcenter.py**

Add helper method `_find_datacenter_name` and replace the `list_clusters` stub:
```python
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
```

- [ ] **Step 4: Run test — verify it passes**

```
pytest tests/test_vcenter.py::test_list_clusters -v
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement list_clusters"
```

---

## Task 9: list_datastores

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing test**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            from exceptions import ClusterNotFoundError
            with pytest.raises(ClusterNotFoundError):
                provider.list_datastores("NonExistent")
```

- [ ] **Step 2: Run tests — verify they fail**

```
pytest tests/test_vcenter.py::test_list_datastores_sorted_by_free tests/test_vcenter.py::test_list_datastores_unknown_cluster -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement list_datastores in providers/vcenter.py**

Add helper `_find_cluster_obj` and replace the `list_datastores` stub:
```python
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
    raise ClusterNotFoundError(cluster_name)

def list_datastores(self, cluster: str) -> list[Datastore]:
    cluster_obj = self._find_cluster_obj(cluster)
    seen = set()
    results = []
    for host in cluster_obj.host:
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
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_vcenter.py::test_list_datastores_sorted_by_free tests/test_vcenter.py::test_list_datastores_unknown_cluster -v
```

Expected: 2 PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement list_datastores"
```

---

## Task 10: list_networks

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing tests**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            networks = provider.list_networks("Cluster-Prod")

    assert len(networks) == 2
    std = next(n for n in networks if n.name == "VM Network")
    assert std.type == "standard"
    assert std.vlan_id is None

    dvs = next(n for n in networks if n.name == "VLAN-100-Prod")
    assert dvs.type == "distributed"
    assert dvs.vlan_id == 100
```

- [ ] **Step 2: Run test — verify it fails**

```
pytest tests/test_vcenter.py::test_list_networks -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement list_networks in providers/vcenter.py**

Replace the `list_networks` stub:
```python
def list_networks(self, cluster: str) -> list[Network]:
    cluster_obj = self._find_cluster_obj(cluster)
    seen = set()
    results = []
    for host in cluster_obj.host:
        for net in host.network:
            if net.name in seen:
                continue
            seen.add(net.name)
            if isinstance(net, vim.dvs.DistributedVirtualPortgroup):
                vlan_id = None
                cfg = net.config.defaultPortConfig
                if (hasattr(cfg, "vlan") and
                        isinstance(cfg.vlan, vim.dvs.VmwareDistributedVirtualSwitch.VlanIdSpec)):
                    vlan_id = cfg.vlan.vlanId
                results.append(Network(name=net.name, type="distributed", vlan_id=vlan_id))
            else:
                results.append(Network(name=net.name, type="standard", vlan_id=None))
    return sorted(results, key=lambda n: n.name)
```

- [ ] **Step 4: Run test — verify it passes**

```
pytest tests/test_vcenter.py::test_list_networks -v
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement list_networks"
```

---

## Task 11: list_resource_pools

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing test**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            pools = provider.list_resource_pools("Cluster-Prod")

    assert len(pools) == 2
    root = next(p for p in pools if p.name == "Resources")
    assert root.cpu_limit_mhz is None  # -1 mapped to None
    assert root.memory_limit_mb is None

    child = next(p for p in pools if p.name == "Prod-Pool")
    assert child.cpu_limit_mhz == 8000
    assert child.memory_limit_mb == 16384
```

- [ ] **Step 2: Run test — verify it fails**

```
pytest tests/test_vcenter.py::test_list_resource_pools -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement list_resource_pools in providers/vcenter.py**

Replace the `list_resource_pools` stub:
```python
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
```

- [ ] **Step 4: Run test — verify it passes**

```
pytest tests/test_vcenter.py::test_list_resource_pools -v
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement list_resource_pools"
```

---

## Task 12: deploy_vm

**Files:**
- Modify: `vcenter-mcp/providers/vcenter.py`
- Modify: `vcenter-mcp/tests/test_vcenter.py`

- [ ] **Step 1: Add failing tests**

Append to `vcenter-mcp/tests/test_vcenter.py`:
```python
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

    template = MagicMock()
    template.config.template = True
    template.config.name = name
    template.config.guestId = "windows9Server64Guest"
    template.config.guestFullName = "Windows Server 2022"
    template._moId = "vm-101"
    template.config.hardware.device = [nic]
    template.parent = MagicMock()  # folder

    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    task.info.error = None
    template.Clone.return_value = task
    return template


def _make_mock_vcenter_objects(content, template, cluster_name="Cluster-Prod", ds_name="DS-SSD-01", net_name="VLAN-100-Prod"):
    # Template container view
    template_container = MagicMock()
    template_container.view = [template]

    # Cluster container view
    ds = MagicMock()
    ds.summary.name = ds_name

    net = MagicMock(spec=vim.Network)
    net.name = net_name

    host = MagicMock()
    host.datastore = [ds]
    host.network = [net]

    root_pool = MagicMock()
    root_pool.name = "Resources"
    root_pool.resourcePool = []

    cluster = MagicMock()
    cluster.name = cluster_name
    cluster.host = [host]
    cluster.resourcePool = root_pool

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

    result_container = MagicMock()
    result_container.view = [result_vm]

    return result_vm


def test_deploy_vm_success(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    result_vm = _make_mock_vcenter_objects(content, template)

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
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

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            from exceptions import TemplateNotFoundError
            with pytest.raises(TemplateNotFoundError):
                provider.deploy_vm(_make_deploy_params(template_name="missing"))


def test_deploy_vm_name_conflict(cfg, mock_si):
    si, content = mock_si
    template = _make_mock_template()
    _make_mock_vcenter_objects(content, template)

    with patch("providers.vcenter.SmartConnect", return_value=si), \
         patch("providers.vcenter.Disconnect"):
        with VCenterProvider(cfg) as provider:
            existing_vm = MagicMock()
            existing_vm.config.template = False
            existing_vm.config.name = "web-01"
            with patch.object(provider, "_find_vm_by_name", return_value=existing_vm):
                from exceptions import VMAlreadyExistsError
                with pytest.raises(VMAlreadyExistsError):
                    provider.deploy_vm(_make_deploy_params())
```

- [ ] **Step 2: Run tests — verify they fail**

```
pytest tests/test_vcenter.py::test_deploy_vm_success tests/test_vcenter.py::test_deploy_vm_template_not_found tests/test_vcenter.py::test_deploy_vm_name_conflict -v
```

Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement deploy_vm in providers/vcenter.py**

Add helpers and replace the `deploy_vm` stub:
```python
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
    for host in cluster_obj.host:
        for ds in host.datastore:
            if ds.summary.name == params.datastore:
                ds_obj = ds
                break
        if ds_obj:
            break
    if not ds_obj:
        raise ResourceNotFoundError("Datastore", params.datastore)

    net_obj = None
    for host in cluster_obj.host:
        for net in host.network:
            if net.name == params.network:
                net_obj = net
                break
        if net_obj:
            break
    if not net_obj:
        raise ResourceNotFoundError("Network", params.network)

    pool_obj = None
    pool_results = []
    self._collect_pools(cluster_obj.resourcePool, pool_results)
    target_pool_name = params.resource_pool or "Resources"
    # Find the actual pool MO by walking the tree
    pool_obj = self._find_resource_pool_obj(cluster_obj.resourcePool, target_pool_name)
    if not pool_obj:
        raise ResourceNotFoundError("ResourcePool", target_pool_name)

    # Build relocate spec
    relocate_spec = vim.vm.RelocateSpec(datastore=ds_obj, pool=pool_obj)

    # Build device changes — remap first NIC to target network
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

def _find_resource_pool_obj(self, pool, name: str):
    if pool.name == name:
        return pool
    for child in pool.resourcePool:
        result = self._find_resource_pool_obj(child, name)
        if result:
            return result
    return None
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_vcenter.py::test_deploy_vm_success tests/test_vcenter.py::test_deploy_vm_template_not_found tests/test_vcenter.py::test_deploy_vm_name_conflict -v
```

Expected: 3 PASS

- [ ] **Step 5: Run the full test suite**

```
pytest tests/ -v
```

Expected: all tests PASS

- [ ] **Step 6: Commit**

```bash
git add vcenter-mcp/providers/vcenter.py vcenter-mcp/tests/test_vcenter.py
git commit -m "feat: implement deploy_vm with CloneVM_Task"
```

---

## Task 13: MCP Server

**Files:**
- Create: `vcenter-mcp/server.py`
- Create: `vcenter-mcp/tests/test_server.py`

- [ ] **Step 1: Write failing server tests**

`vcenter-mcp/tests/test_server.py`:
```python
import json
import pytest
from unittest.mock import MagicMock, patch
from models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployResult


@pytest.fixture
def mock_provider():
    provider = MagicMock()
    provider.__enter__ = lambda s: provider
    provider.__exit__ = MagicMock(return_value=False)
    return provider


def call_tool(name, arguments, mock_provider):
    """Helper: import server tools and call them with a mocked provider."""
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
    from exceptions import TemplateNotFoundError
    mock_provider.deploy_vm.side_effect = TemplateNotFoundError("missing", ["win2022"])
    result = call_tool("deploy_vm", {
        "template_name": "missing", "vm_name": "web-01",
        "cluster": "Cluster-Prod", "datastore": "DS-SSD-01", "network": "VLAN-100",
    }, mock_provider)
    assert "missing" in result
    assert "win2022" in result
```

- [ ] **Step 2: Run tests — verify they fail**

```
pytest tests/test_server.py -v
```

Expected: `ModuleNotFoundError: No module named 'server'`

- [ ] **Step 3: Write server.py**

`vcenter-mcp/server.py`:
```python
import json
import dataclasses
from mcp.server.fastmcp import FastMCP
from config import VCenterConfig
from providers.vcenter import VCenterProvider
from models import DeployParams
from exceptions import (
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError, VCenterTaskError, VCenterConnectionError, AuthenticationError,
    DatastoreFullError,
)

mcp = FastMCP("vcenter-mcp")


def get_provider() -> VCenterProvider:
    return VCenterProvider(VCenterConfig.from_env())


def _to_json(obj) -> str:
    if dataclasses.is_dataclass(obj):
        return json.dumps(dataclasses.asdict(obj), indent=2)
    if isinstance(obj, list):
        return json.dumps([dataclasses.asdict(o) if dataclasses.is_dataclass(o) else o for o in obj], indent=2)
    return json.dumps(obj, indent=2)


def _dispatch(tool_name: str, arguments: dict) -> str:
    """Internal dispatcher used by tests and the tool handlers."""
    provider = get_provider()
    try:
        with provider:
            if tool_name == "list_templates":
                return _to_json(provider.list_templates())
            elif tool_name == "list_clusters":
                return _to_json(provider.list_clusters())
            elif tool_name == "list_datastores":
                return _to_json(provider.list_datastores(arguments["cluster"]))
            elif tool_name == "list_networks":
                return _to_json(provider.list_networks(arguments["cluster"]))
            elif tool_name == "list_resource_pools":
                return _to_json(provider.list_resource_pools(arguments["cluster"]))
            elif tool_name == "deploy_vm":
                params = DeployParams(
                    template_name=arguments["template_name"],
                    vm_name=arguments["vm_name"],
                    cluster=arguments["cluster"],
                    datastore=arguments["datastore"],
                    network=arguments["network"],
                    resource_pool=arguments.get("resource_pool", "Resources"),
                    cpu_count=arguments.get("cpu_count"),
                    memory_mb=arguments.get("memory_mb"),
                    power_on=arguments.get("power_on", True),
                )
                return _to_json(provider.deploy_vm(params))
    except TemplateNotFoundError as e:
        return json.dumps({"error": str(e), "available_templates": e.available})
    except VMAlreadyExistsError as e:
        return json.dumps({"error": str(e), "hint": "Choose a different vm_name."})
    except ClusterNotFoundError as e:
        return json.dumps({"error": str(e), "hint": "Use list_clusters to see available clusters."})
    except ResourceNotFoundError as e:
        return json.dumps({"error": str(e)})
    except DatastoreFullError as e:
        return json.dumps({"error": str(e), "hint": "Use list_datastores to find a datastore with more free space."})
    except AuthenticationError as e:
        return json.dumps({"error": str(e), "hint": "Check VCENTER_USER and VCENTER_PASSWORD."})
    except VCenterConnectionError as e:
        return json.dumps({"error": str(e)})
    except VCenterTaskError as e:
        return json.dumps({"error": f"vCenter task failed: {e}"})
    return json.dumps({"error": f"Unknown tool: {tool_name}"})


@mcp.tool()
def list_templates() -> str:
    """List all traditional VM templates in the vCenter inventory."""
    return _dispatch("list_templates", {})


@mcp.tool()
def list_clusters() -> str:
    """List all compute clusters with CPU and RAM utilisation for placement decisions."""
    return _dispatch("list_clusters", {})


@mcp.tool()
def list_datastores(cluster: str) -> str:
    """List datastores accessible from a cluster, sorted by free space descending."""
    return _dispatch("list_datastores", {"cluster": cluster})


@mcp.tool()
def list_networks(cluster: str) -> str:
    """List portgroups (standard and distributed) accessible from a cluster."""
    return _dispatch("list_networks", {"cluster": cluster})


@mcp.tool()
def list_resource_pools(cluster: str) -> str:
    """List resource pools within a cluster, including the root pool 'Resources'."""
    return _dispatch("list_resource_pools", {"cluster": cluster})


@mcp.tool()
def deploy_vm(
    template_name: str,
    vm_name: str,
    cluster: str,
    datastore: str,
    network: str,
    resource_pool: str = "Resources",
    cpu_count: int = None,
    memory_mb: int = None,
    power_on: bool = True,
) -> str:
    """Deploy a VM from a traditional vSphere template using CloneVM_Task.

    Call list_templates, list_clusters, list_datastores, list_networks, and
    list_resource_pools first to discover valid values for each parameter.
    """
    return _dispatch("deploy_vm", {
        "template_name": template_name,
        "vm_name": vm_name,
        "cluster": cluster,
        "datastore": datastore,
        "network": network,
        "resource_pool": resource_pool,
        "cpu_count": cpu_count,
        "memory_mb": memory_mb,
        "power_on": power_on,
    })


if __name__ == "__main__":
    mcp.run()
```

- [ ] **Step 4: Run tests — verify they pass**

```
pytest tests/test_server.py -v
```

Expected: 4 PASS

- [ ] **Step 5: Run the full test suite**

```
pytest tests/ -v
```

Expected: all tests PASS with 0 failures

- [ ] **Step 6: Commit**

```bash
git add vcenter-mcp/server.py vcenter-mcp/tests/test_server.py
git commit -m "feat: add MCP server with all tools"
```

---

## Task 14: Claude Code MCP Registration

**Files:**
- Modify: `.claude/settings.local.json` (in the parent repo, not inside vcenter-mcp/)

This registers the server so Claude Code can use it as a connected MCP tool.

- [ ] **Step 1: Register the MCP server**

Add the server to `.claude/settings.local.json` under the `mcpServers` key. If the file doesn't have that key yet, add it:

```json
{
  "mcpServers": {
    "vcenter": {
      "command": "python",
      "args": ["e:/Scripts/Claude/vcenter-mcp/server.py"],
      "env": {
        "VCENTER_HOST": "your-vcenter-host",
        "VCENTER_USER": "administrator@vsphere.local",
        "VCENTER_PASSWORD": "your-password",
        "VCENTER_VERIFY_SSL": "false"
      }
    }
  }
}
```

Replace the env values with your real vCenter credentials, or omit the `env` block and rely on a `.env` file in `vcenter-mcp/`.

- [ ] **Step 2: Verify Claude Code picks up the server**

Restart Claude Code (or reload the window). Run:
```
/mcp
```

Expected: `vcenter` appears in the list of connected MCP servers with status `connected`.

- [ ] **Step 3: Smoke-test the tools against real vCenter**

In a Claude Code session, ask:
```
Use the vcenter MCP to list all clusters and their resource usage.
```

Expected: Claude calls `list_clusters` and returns a table of clusters with CPU/RAM percentages.

Then:
```
List the templates available and deploy a VM called "test-mcp-01" from the
<template-name> template on the least-loaded cluster.
```

Expected: Claude chains `list_templates` → `list_clusters` → `list_datastores` → `list_networks` → `deploy_vm` and returns the DeployResult with moid and power_state.

- [ ] **Step 4: Commit the settings**

```bash
git add .claude/settings.local.json
git commit -m "feat: register vcenter MCP server in Claude Code settings"
```

---

## Task 15: Final Test Run and Cleanup

- [ ] **Step 1: Run the full test suite one last time**

```
cd vcenter-mcp
pytest tests/ -v --tb=short
```

Expected: all tests PASS, 0 failures, 0 errors.

- [ ] **Step 2: Verify server starts without errors**

```
cd vcenter-mcp
python server.py
```

Expected: server starts and waits for MCP connections (no import errors, no config errors if env vars are set).

- [ ] **Step 3: Commit any final fixes**

```bash
git add -A
git commit -m "chore: final cleanup and verified test run"
```

---

## Future: Phase 2 Ansible Integration

When ready to add Ansible post-deploy feature selection, the extension points are:

1. Add `list_features() -> list[str]` to `HypervisorProvider` — returns available playbook tags
2. Implement `post_deploy_hook(result: DeployResult)` in `VCenterProvider` — invokes `ansible-playbook` with the VM name and selected tags
3. Add `features: list[str]` parameter to `deploy_vm` MCP tool
4. Add `run_features(vm_name: str, features: list[str])` MCP tool for post-deploy application

No changes required to models, config, or the existing tool signatures.
