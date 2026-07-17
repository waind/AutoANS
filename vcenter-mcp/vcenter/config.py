import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

# VM deployment credentials live in .env.vmdeploy (repo root, gitignored) —
# separate from .env.awx, which belongs to the network patching project.
# Values already present in the environment (e.g. from .mcp.json) win.
_PKG_ROOT = Path(__file__).resolve().parent.parent
for _env in (_PKG_ROOT / ".env.vmdeploy", _PKG_ROOT.parent / ".env.vmdeploy"):
    if _env.exists():
        load_dotenv(_env)
        break
load_dotenv()


def _vcenters_file() -> Path | None:
    """Locate vcenters.yml — VCENTERS_FILE override, else repo root / config dir."""
    override = os.getenv("VCENTERS_FILE")
    if override is not None:
        path = Path(override)
        return path if path.exists() else None
    for candidate in (_PKG_ROOT.parent / "vcenters.yml", _PKG_ROOT / "config" / "vcenters.yml"):
        if candidate.exists():
            return candidate
    return None


def _load_vcenters() -> list[dict]:
    path = _vcenters_file()
    if not path:
        return []
    import yaml
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    entries = data.get("vcenters") or []
    for entry in entries:
        entry["key"] = str(entry["key"]).lower()
    return entries


def list_vcenters() -> list[dict]:
    """Registered vCenter instances — the front-end dropdown source.

    Reads the vcenters.yml array (first entry = default). Falls back to a
    single unnamed entry when only legacy VCENTER_HOST env vars are set.
    """
    entries = _load_vcenters()
    if entries:
        return [{"key": e["key"], "name": e.get("name", e["key"]), "host": e.get("host", "")}
                for e in entries]
    if os.getenv("VCENTER_HOST"):
        return [{"key": "default", "name": "Default", "host": os.environ["VCENTER_HOST"]}]
    return []


@dataclass
class VCenterConfig:
    host: str
    user: str
    password: str
    port: int
    verify_ssl: bool
    name: str = "Default"

    @classmethod
    def from_env(cls, vcenter: str | None = None) -> "VCenterConfig":
        entries = _load_vcenters()
        if entries:
            keys = [e["key"] for e in entries]
            key = (vcenter or keys[0]).lower()
            if key not in keys:
                raise ValueError(f"Unknown vCenter '{vcenter}'. Registered: {', '.join(keys)}")
            entry = next(e for e in entries if e["key"] == key)
            missing = [f for f in ("host", "user", "password") if not entry.get(f)]
            if missing:
                raise ValueError(
                    f"vcenters.yml entry '{key}' is missing required fields: {', '.join(missing)}"
                )
            return cls(
                host=entry["host"],
                user=entry["user"],
                password=str(entry["password"]),
                port=int(entry.get("port", 443)),
                verify_ssl=bool(entry.get("verify_ssl", True)),
                name=entry.get("name", key),
            )

        # Legacy single-vCenter variables
        if vcenter and vcenter.lower() != "default":
            raise ValueError(f"Unknown vCenter '{vcenter}'. Only the default vCenter is configured.")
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
