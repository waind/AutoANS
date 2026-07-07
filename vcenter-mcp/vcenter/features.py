from pathlib import Path
from typing import Optional

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "features.yml"


class FeatureError(Exception):
    """Raised when a requested feature is unknown or not valid for the OS."""


def load_features(config_path: Optional[Path] = None) -> dict:
    path = Path(config_path) if config_path else DEFAULT_CONFIG
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["features"]


def validate_features(requested: list[str], os_type: str, config_path: Optional[Path] = None) -> None:
    features = load_features(config_path)
    for name in requested:
        if name not in features:
            raise FeatureError(f"Unknown feature '{name}'. Available: {', '.join(sorted(features))}")
        if os_type not in features[name]["os"]:
            valid = [f for f, spec in features.items() if os_type in spec["os"]]
            raise FeatureError(
                f"Feature '{name}' does not apply to {os_type}. Valid for {os_type}: {', '.join(sorted(valid))}"
            )
