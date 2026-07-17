import os
import pytest
from unittest.mock import patch

# Point file discovery away from any real vcenters.yml so the legacy
# single-vCenter env path is what's exercised here.
NO_REGISTRY = {"VCENTERS_FILE": "does-not-exist.yml"}


def test_config_loads_required_vars():
    env = {
        **NO_REGISTRY,
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
    }
    with patch.dict(os.environ, env, clear=True):
        from vcenter.config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.host == "vc.example.com"
    assert cfg.user == "admin@vsphere.local"
    assert cfg.password == "secret"
    assert cfg.port == 443
    assert cfg.verify_ssl is True


def test_config_optional_port_override():
    env = {
        **NO_REGISTRY,
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
        "VCENTER_PORT": "8443",
    }
    with patch.dict(os.environ, env, clear=True):
        from vcenter.config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.port == 8443


def test_config_verify_ssl_false():
    env = {
        **NO_REGISTRY,
        "VCENTER_HOST": "vc.example.com",
        "VCENTER_USER": "admin@vsphere.local",
        "VCENTER_PASSWORD": "secret",
        "VCENTER_VERIFY_SSL": "false",
    }
    with patch.dict(os.environ, env, clear=True):
        from vcenter.config import VCenterConfig
        cfg = VCenterConfig.from_env()
    assert cfg.verify_ssl is False


def test_config_raises_on_missing_required():
    with patch.dict(os.environ, dict(NO_REGISTRY), clear=True):
        from vcenter.config import VCenterConfig
        with pytest.raises(ValueError, match="VCENTER_HOST"):
            VCenterConfig.from_env()
