import json
from pathlib import Path
from typing import Optional

from vcenter.exceptions import (
    ClusterNotFoundError,
    ResourceNotFoundError,
    TemplateNotFoundError,
    VMAlreadyExistsError,
)
from vcenter.models import (
    Cluster,
    Datastore,
    DeployParams,
    DeployResult,
    Folder,
    Network,
    ResourcePool,
    VMTemplate,
)
from vcenter.providers.base import HypervisorProvider

DEFAULT_DATA = Path(__file__).resolve().parent.parent.parent / "sample_data" / "inventory.json"


class MockProvider(HypervisorProvider):
    """Demo-mode hypervisor: serves sample_data/inventory.json.

    Deploys, snapshots, power changes and template conversions update the
    shared in-memory copy so successive MCP tool calls stay coherent.
    No connectivity of any kind is required.
    """

    _shared: Optional[dict] = None
    _next_moid: int = 9001

    def __init__(self, data_path: Optional[Path] = None, shared: bool = True,
                 vcenter: Optional[str] = None):
        if shared:
            if MockProvider._shared is None:
                MockProvider._shared = self._load(data_path)
            self._d = MockProvider._shared
        else:
            self._d = self._load(data_path)
        self._vcenter = vcenter.lower() if vcenter else None
        if self._vcenter and self._vcenter not in {v["key"] for v in self._d.get("vcenters", [])}:
            raise ResourceNotFoundError("vCenter", vcenter)

    @staticmethod
    def _load(data_path: Optional[Path]) -> dict:
        path = Path(data_path) if data_path else DEFAULT_DATA
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for vm in data["vms"]:
            vm.setdefault("snapshots", [])
        return data

    @classmethod
    def reset(cls) -> None:
        cls._shared = None
        cls._next_moid = 9001

    # Providers are used as context managers by the dispatcher; the mock
    # has nothing to connect to.
    def __enter__(self) -> "MockProvider":
        return self

    def __exit__(self, *_) -> None:
        pass

    # --- discovery ---

    def list_vcenters(self) -> list[dict]:
        return [dict(v) for v in self._d.get("vcenters", [])]

    def _visible_clusters(self) -> list[dict]:
        clusters = self._d["clusters"]
        if self._vcenter:
            clusters = [c for c in clusters if c.get("vcenter") == self._vcenter]
        return clusters

    def list_templates(self) -> list[VMTemplate]:
        return [VMTemplate(**t) for t in self._d["templates"]]

    def list_clusters(self) -> list[Cluster]:
        return [Cluster(**{k: v for k, v in c.items() if k != "vcenter"})
                for c in self._visible_clusters()]

    def _cluster(self, name: str) -> str:
        if name not in {c["name"] for c in self._visible_clusters()}:
            raise ClusterNotFoundError(name)
        return name

    def list_datastores(self, cluster: str) -> list[Datastore]:
        self._cluster(cluster)
        stores = [Datastore(**d) for d in self._d["datastores"].get(cluster, [])]
        return sorted(stores, key=lambda d: d.free_gb, reverse=True)

    def list_networks(self, cluster: str) -> list[Network]:
        self._cluster(cluster)
        return [Network(**n) for n in self._d["networks"].get(cluster, [])]

    def list_resource_pools(self, cluster: str) -> list[ResourcePool]:
        self._cluster(cluster)
        return [ResourcePool(**p) for p in self._d["resource_pools"].get(cluster, [])]

    def list_folders(self, cluster: str) -> list[Folder]:
        self._cluster(cluster)
        return [Folder(**f) for f in self._d.get("folders", {}).get(cluster, [])]

    def list_vm_names(self) -> list[str]:
        return [vm["name"] for vm in self._d["vms"]] + [t["name"] for t in self._d["templates"]]

    # --- deploy ---

    def deploy_vm(self, params: DeployParams) -> DeployResult:
        templates = {t["name"] for t in self._d["templates"]}
        if params.template_name not in templates:
            raise TemplateNotFoundError(params.template_name, sorted(templates))
        if params.vm_name.lower() in {n.lower() for n in self.list_vm_names()}:
            raise VMAlreadyExistsError(params.vm_name)
        self._cluster(params.cluster)
        if params.datastore not in {d["name"] for d in self._d["datastores"].get(params.cluster, [])}:
            raise ResourceNotFoundError("Datastore", params.datastore)
        if params.network not in {n["name"] for n in self._d["networks"].get(params.cluster, [])}:
            raise ResourceNotFoundError("Network", params.network)
        if params.folder is not None:
            folders = self._d.get("folders", {}).get(params.cluster, [])
            if params.folder not in {f["path"] for f in folders} and params.folder not in {f["name"] for f in folders}:
                raise ResourceNotFoundError("Folder", params.folder)

        moid = f"vm-{MockProvider._next_moid}"
        MockProvider._next_moid += 1
        cust = params.customization
        ip = cust.ip_address if cust else None
        guest_hostname = None
        if cust:
            guest_hostname = f"{cust.hostname}.{cust.domain_suffix}" if cust.join_domain and cust.domain_suffix else cust.hostname
        self._d["vms"].append({
            "name": params.vm_name,
            "moid": moid,
            "power_state": "poweredOn" if params.power_on else "poweredOff",
            "cluster": params.cluster,
            "ip": ip,
            "guest_hostname": guest_hostname,
            "snapshots": [],
            "folder": params.folder,
        })
        return DeployResult(
            vm_name=params.vm_name,
            moid=moid,
            power_state="poweredOn" if params.power_on else "poweredOff",
            cluster=params.cluster,
            datastore=params.datastore,
            network=params.network,
            features=[],
            ip_address=ip,
            folder=params.folder,
        )

    # --- template lifecycle ---

    def _vm(self, name: str) -> dict:
        for vm in self._d["vms"]:
            if vm["name"].lower() == name.lower():
                return vm
        raise ResourceNotFoundError("VM", name)

    def convert_template_to_vm(self, template_name: str) -> dict:
        for t in self._d["templates"]:
            if t["name"].lower() == template_name.lower():
                self._d["templates"].remove(t)
                self._d["vms"].append({
                    "name": t["name"],
                    "moid": t["moid"],
                    "power_state": "poweredOff",
                    "cluster": self._d["clusters"][0]["name"],
                    "ip": None,
                    "snapshots": [],
                    "was_template": t,
                })
                return {"name": t["name"], "action": "converted_to_vm", "power_state": "poweredOff"}
        raise TemplateNotFoundError(template_name, sorted(t["name"] for t in self._d["templates"]))

    def convert_vm_to_template(self, vm_name: str) -> dict:
        vm = self._vm(vm_name)
        if vm["power_state"] != "poweredOff":
            raise ResourceNotFoundError("Powered-off VM", f"{vm_name} (currently {vm['power_state']})")
        template = vm.get("was_template") or {
            "name": vm["name"],
            "moid": vm["moid"],
            "guest_id": "otherGuest64",
            "os_fullname": "Unknown",
        }
        self._d["vms"].remove(vm)
        self._d["templates"].append(template)
        return {"name": vm["name"], "action": "converted_to_template"}

    def snapshot_vm(self, vm_name: str, snapshot_name: str) -> dict:
        vm = self._vm(vm_name)
        vm["snapshots"].append(snapshot_name)
        return {"name": vm_name, "action": "snapshot_created", "snapshot": snapshot_name}

    def _snapshot(self, vm: dict, snapshot_name: str) -> str:
        if snapshot_name not in vm["snapshots"]:
            raise ResourceNotFoundError("Snapshot", f"{snapshot_name} on {vm['name']}")
        return snapshot_name

    def revert_snapshot(self, vm_name: str, snapshot_name: str) -> dict:
        vm = self._vm(vm_name)
        self._snapshot(vm, snapshot_name)
        vm["power_state"] = "poweredOff"
        return {"name": vm_name, "action": "snapshot_reverted", "snapshot": snapshot_name,
                "power_state": "poweredOff"}

    def delete_snapshot(self, vm_name: str, snapshot_name: str) -> dict:
        vm = self._vm(vm_name)
        vm["snapshots"].remove(self._snapshot(vm, snapshot_name))
        return {"name": vm_name, "action": "snapshot_deleted", "snapshot": snapshot_name}

    def power_on_vm(self, vm_name: str) -> dict:
        vm = self._vm(vm_name)
        vm["power_state"] = "poweredOn"
        if not vm.get("ip"):
            vm["ip"] = self._d.get("maintenance_dhcp_ip")
        return {"name": vm_name, "action": "powered_on", "power_state": "poweredOn"}

    def shutdown_vm(self, vm_name: str) -> dict:
        vm = self._vm(vm_name)
        vm["power_state"] = "poweredOff"
        return {"name": vm_name, "action": "guest_shutdown", "power_state": "poweredOff"}

    def get_guest_ip(self, vm_name: str) -> dict:
        vm = self._vm(vm_name)
        if vm["power_state"] != "poweredOn" or not vm.get("ip"):
            return {"name": vm_name, "ip": None,
                    "hint": "Guest has no reported IP yet — is it powered on with tools running?"}
        return {
            "name": vm_name,
            "ip": vm["ip"],
            "guest_hostname": vm.get("guest_hostname"),
            "source": "guest tools",
        }
