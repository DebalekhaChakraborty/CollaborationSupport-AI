from typing import Any, Dict

from collab_chat.tools.aad_device_tool import aad_get_my_devices


class _DummyToolContext:
    def __init__(self, state: Dict[str, Any]):
        self.state = state


def test_aad_get_my_devices_updates_allowed_hosts(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    ctx = _DummyToolContext(
        {
            "identity_context": {
                "upn": "user@example.com",
                "aad_object_id": "abc-123",
            }
        }
    )

    monkeypatch.setattr(
        entra_module.entra_adapter,
        "get_registered_devices",
        lambda user_id_or_upn: {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "devices": [
                    {"displayName": "WINDOWS-01"},
                    {"dnsHostName": "windows-02.corp.local"},
                ],
                "allowed_hosts": ["windows-01", "windows-02.corp.local"],
                "device_count": 2,
            },
            "error": None,
        },
    )

    result = aad_get_my_devices(ctx)
    assert result["ok"] is True
    assert result["allowed_hosts"] == ["windows-01", "windows-02.corp.local"]
    assert ctx.state["allowed_hosts"] == ["windows-01", "windows-02.corp.local"]
    assert ctx.state["identity_context"]["allowed_hosts"] == ["windows-01", "windows-02.corp.local"]


def test_aad_get_my_devices_returns_error_when_identity_missing():
    ctx = _DummyToolContext({})
    result = aad_get_my_devices(ctx)
    assert result["ok"] is False
    assert result["allowed_hosts"] == []
    assert "identity context" in result["error"].lower()


def test_aad_get_my_devices_falls_back_to_identity_devices_when_graph_fails(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    ctx = _DummyToolContext(
        {
            "identity_context": {
                "upn": "user@example.com",
                "devices": [
                    {"displayName": "DEV-WINDOWS-INSTANCE"},
                    {"dnsHostName": "dev-win-02.corp.local"},
                ],
            }
        }
    )

    monkeypatch.setattr(
        entra_module.entra_adapter,
        "get_registered_devices",
        lambda user_id_or_upn: {
            "success": False,
            "http_status": 403,
            "integration": "entra_id",
            "data": {"attempts": [{"path": "/users/user@example.com/registeredDevices", "success": False}]},
            "error": "Insufficient privileges to complete the operation.",
        },
    )

    result = aad_get_my_devices(ctx)
    assert result["ok"] is True
    assert result["source"] == "identity_context.devices_fallback"
    assert "dev-windows-instance" in result["allowed_hosts"]
    assert "dev-win-02.corp.local" in result["allowed_hosts"]
    assert ctx.state["allowed_hosts"] == result["allowed_hosts"]


def test_aad_get_my_devices_tries_upn_then_email_then_object_id(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    calls = []
    ctx = _DummyToolContext(
        {
            "identity_context": {
                "upn": "user@corp.com",
                "primary_email": "user.alias@corp.com",
                "aad_object_id": "11111111-2222-3333-4444-555555555555",
            }
        }
    )

    def _fake_get_registered_devices(identity_value):
        calls.append(identity_value)
        if identity_value == "user.alias@corp.com":
            return {
                "success": True,
                "http_status": 200,
                "integration": "entra_id",
                "data": {
                    "devices": [{"displayName": "DEV-WINDOWS-INSTANCE"}],
                    "allowed_hosts": ["dev-windows-instance"],
                    "device_count": 1,
                },
                "error": None,
            }
        return {
            "success": False,
            "http_status": 404,
            "integration": "entra_id",
            "data": {"attempts": [{"path": f"/users/{identity_value}/registeredDevices", "success": False}]},
            "error": "UnknownError",
        }

    monkeypatch.setattr(entra_module.entra_adapter, "get_registered_devices", _fake_get_registered_devices)

    result = aad_get_my_devices(ctx)
    assert result["ok"] is True
    assert result["allowed_hosts"] == ["dev-windows-instance"]
    assert result["attempted_identity_values"] == ["user@corp.com", "user.alias@corp.com"]
    assert calls == ["user@corp.com", "user.alias@corp.com"]


def test_aad_get_my_devices_uses_endpoint_host_fallback_on_graph_404(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    ctx = _DummyToolContext(
        {
            "identity_context": {
                "upn": "debalekha.chakraborty@debalekhachakrabortyoutlook.onmicrosoft.com",
                "aad_object_id": "f4a38b4f-f5f2-4e51-826e-19340fa8a44c",
            }
        }
    )
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "dev-windows-instance")
    monkeypatch.setattr(
        entra_module.entra_adapter,
        "get_registered_devices",
        lambda user_id_or_upn: {
            "success": False,
            "http_status": 404,
            "integration": "entra_id",
            "data": {"attempts": [{"path": f"/users/{user_id_or_upn}/registeredDevices", "success": False}]},
            "error": "UnknownError",
        },
    )

    result = aad_get_my_devices(ctx)
    assert result["ok"] is True
    assert result["source"] == "endpoint_config_fallback"
    assert result["allowed_hosts"] == ["dev-windows-instance"]
    assert ctx.state["allowed_hosts"] == ["dev-windows-instance"]
    assert ctx.state["allowed_hosts_source"] == "endpoint_config_fallback"


def test_aad_get_my_devices_marks_configured_host_fallback_when_graph_has_no_devices(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    ctx = _DummyToolContext(
        {"identity_context": {"upn": "user@example.com"}}
    )
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    monkeypatch.setattr(
        entra_module.entra_adapter,
        "get_registered_devices",
        lambda user_id_or_upn: {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"devices": [], "allowed_hosts": [], "device_count": 0},
            "error": None,
        },
    )

    result = aad_get_my_devices(ctx)

    assert result["ok"] is True
    assert result["allowed_hosts"] == ["demo-win-host"]
    assert result["source"] == "endpoint_config_fallback"
    assert ctx.state["allowed_hosts_source"] == "endpoint_config_fallback"
