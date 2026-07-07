import ipaddress
import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "sample_data" / "ipam.json"


class IPAMError(Exception):
    """Raised for unknown sites, exhausted prefixes, or bad IP operations."""


class IPAMClient(ABC):
    """Interface the real NetBox client will implement identically."""

    @abstractmethod
    def site_network(self, site: str) -> dict:
        """Return prefix, gateway, DNS and domain for a site."""

    @abstractmethod
    def allocate_ip(self, site: str, vm_name: str) -> dict:
        """Reserve the next free IP in the site's prefix for vm_name."""

    @abstractmethod
    def activate_ip(self, site: str, ip: str, vm_name: str) -> dict:
        """Flip a reserved IP to active once provisioning completes."""

    @abstractmethod
    def release_ip(self, site: str, ip: str) -> dict:
        """Remove a reservation (deploy failed / rolled back)."""

    @abstractmethod
    def list_allocations(self, site: str) -> list[dict]:
        """Return current allocations for a site."""


class MockNetBox(IPAMClient):
    """Demo-mode IPAM: a thin reader over sample_data/ipam.json.

    Allocations made during a session are held in shared module state so
    successive MCP tool calls see a coherent picture.
    """

    _shared: Optional[dict] = None

    def __init__(self, data_path: Optional[Path] = None, shared: bool = True):
        if shared:
            if MockNetBox._shared is None:
                MockNetBox._shared = self._load(data_path)
            self._data = MockNetBox._shared
        else:
            self._data = self._load(data_path)

    @staticmethod
    def _load(data_path: Optional[Path]) -> dict:
        path = Path(data_path) if data_path else DEFAULT_DATA
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def reset(cls) -> None:
        cls._shared = None

    def _site(self, site: str) -> dict:
        site = site.lower()
        if site not in self._data["sites"]:
            raise IPAMError(f"Unknown IPAM site '{site}'. Known: {', '.join(sorted(self._data['sites']))}")
        return self._data["sites"][site]

    def site_network(self, site: str) -> dict:
        s = self._site(site)
        return {
            "site": site.lower(),
            "netbox_site": s["netbox_site"],
            "prefix": s["prefix"],
            "gateway": s["gateway"],
            "dns": s["dns"],
            "domain": s["domain"],
        }

    def allocate_ip(self, site: str, vm_name: str) -> dict:
        s = self._site(site)
        network = ipaddress.ip_network(s["prefix"])
        used = {a["ip"] for a in s["allocations"]}
        used.add(s["gateway"])
        used.update(s["dns"])
        for host in network.hosts():
            ip = str(host)
            if ip in used:
                continue
            allocation = {"ip": ip, "status": "reserved", "description": vm_name}
            s["allocations"].append(allocation)
            return {
                **allocation,
                "prefix_length": network.prefixlen,
                "gateway": s["gateway"],
                "dns": s["dns"],
                "domain": s["domain"],
                "netbox_url": f"{self._data['netbox_url']}/ipam/ip-addresses/?q={ip}",
            }
        raise IPAMError(f"Prefix {s['prefix']} for site '{site}' has no free addresses.")

    def activate_ip(self, site: str, ip: str, vm_name: str) -> dict:
        for a in self._site(site)["allocations"]:
            if a["ip"] == ip:
                a["status"] = "active"
                a["description"] = vm_name
                return dict(a)
        raise IPAMError(f"IP {ip} has no allocation in site '{site}'.")

    def release_ip(self, site: str, ip: str) -> dict:
        allocations = self._site(site)["allocations"]
        for a in allocations:
            if a["ip"] == ip:
                if a["status"] == "active":
                    raise IPAMError(f"IP {ip} is active — refusing to release. Deactivate it in NetBox first.")
                allocations.remove(a)
                return {"ip": ip, "released": True}
        raise IPAMError(f"IP {ip} has no allocation in site '{site}'.")

    def list_allocations(self, site: str) -> list[dict]:
        return [dict(a) for a in self._site(site)["allocations"]]
