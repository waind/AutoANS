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


def list_vcenters() -> list[dict]:
    """Registered vCenter instances — the front-end dropdown source.

    Multi-vCenter format: VCENTERS=sl1,ma1 plus VCENTER_<KEY>_HOST/_USER/... vars.
    Falls back to a single unnamed entry when only legacy VCENTER_HOST is set.
    """
    raw = os.getenv("VCENTERS", "").strip()
    if raw:
        entries = []
        for key in (k.strip().lower() for k in raw.split(",") if k.strip()):
            prefix = f"VCENTER_{key.upper()}_"
            entries.append({
                "key": key,
                "name": os.getenv(prefix + "NAME", key),
                "host": os.getenv(prefix + "HOST", ""),
            })
        return entries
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
        registry = list_vcenters()
        if os.getenv("VCENTERS", "").strip():
            keys = [e["key"] for e in registry]
            key = (vcenter or keys[0]).lower()
            if key not in keys:
                raise ValueError(f"Unknown vCenter '{vcenter}'. Registered: {', '.join(keys)}")
            prefix = f"VCENTER_{key.upper()}_"
            missing = [prefix + v for v in ("HOST", "USER", "PASSWORD") if not os.getenv(prefix + v)]
            if missing:
                raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
            return cls(
                host=os.environ[prefix + "HOST"],
                user=os.environ[prefix + "USER"],
                password=os.environ[prefix + "PASSWORD"],
                port=int(os.getenv(prefix + "PORT", "443")),
                verify_ssl=os.getenv(prefix + "VERIFY_SSL", "true").lower() != "false",
                name=os.getenv(prefix + "NAME", key),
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
