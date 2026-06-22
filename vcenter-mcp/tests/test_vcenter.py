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
