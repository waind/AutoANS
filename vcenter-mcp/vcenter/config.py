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
