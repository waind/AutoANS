from pathlib import Path
from typing import Optional

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "naming.yml"
MAX_SEQ = 99


class NamingError(Exception):
    """Raised for unknown sites/roles or an exhausted sequence range."""


class NamingStandard:
    """Site-keyed VM naming standard driven by config/naming.yml."""

    def __init__(self, config_path: Optional[Path] = None):
        path = Path(config_path) if config_path else DEFAULT_CONFIG
        with open(path, encoding="utf-8") as f:
            self._cfg = yaml.safe_load(f)

    @property
    def sites(self) -> dict:
        return self._cfg["sites"]

    @property
    def roles(self) -> dict:
        return self._cfg["roles"]

    def site(self, code: str) -> dict:
        code = code.lower()
        if code not in self.sites:
            raise NamingError(f"Unknown site '{code}'. Known sites: {', '.join(sorted(self.sites))}")
        return self.sites[code]

    def generate(self, site: str, role: str, existing_names: list[str]) -> str:
        """Return the lowest-sequence free name for site+role.

        existing_names should cover every source a name could collide with
        (hypervisor inventory and IPAM descriptions).
        """
        site = site.lower()
        role = role.lower()
        self.site(site)
        if role not in self.roles:
            raise NamingError(f"Unknown role '{role}'. Known roles: {', '.join(sorted(self.roles))}")

        taken = {n.lower() for n in existing_names}
        for seq in range(1, MAX_SEQ + 1):
            candidate = self._cfg["pattern"].format(
                site=site,
                org=self._cfg["org"],
                role=role,
                platform=self._cfg["platform"],
                seq=seq,
            )
            if candidate.lower() not in taken:
                return candidate
        raise NamingError(f"No free sequence number for site '{site}' role '{role}' (1-{MAX_SEQ} all taken).")
