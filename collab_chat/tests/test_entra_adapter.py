from collab_chat.integrations.entra_adapter import EntraAdapter


def test_get_registered_devices_fallbacks_to_resolved_user_id(monkeypatch):
    adapter = EntraAdapter()
    adapter.auth_mode = "delegated"

    def _fake_request(method, path, params=None, json_body=None):
        if path.startswith("/users/user@example.com/registeredDevices") or path.startswith("/users/user%40example.com/registeredDevices"):
            return {
                "success": False,
                "http_status": 404,
                "integration": "entra_id",
                "data": {"error": {"code": "Request_ResourceNotFound"}},
                "error": "Resource not found",
            }
        if path.startswith("/users/abc-123/registeredDevices"):
            return {
                "success": True,
                "http_status": 200,
                "integration": "entra_id",
                "data": {
                    "value": [
                        {"displayName": "DEV-WINDOWS-INSTANCE"},
                        {"dnsHostName": "dev-win-02.corp.local"},
                    ]
                },
                "error": None,
            }
        raise AssertionError(f"Unexpected path: {path}")

    monkeypatch.setattr(adapter, "_request", _fake_request)
    monkeypatch.setattr(
        adapter,
        "get_user_by_upn",
        lambda upn: {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"found": True, "user": {"id": "abc-123"}},
            "error": None,
        },
    )
    monkeypatch.setattr(
        adapter,
        "get_user_by_email",
        lambda email: {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"found": False, "user": None},
            "error": None,
        },
    )

    result = adapter.get_registered_devices("user@example.com")
    assert result["success"] is True
    assert "dev-windows-instance" in result["data"]["allowed_hosts"]
    assert any(a["path"] == "/users/abc-123/registeredDevices" for a in result["data"]["attempts"])


def test_get_registered_devices_fallbacks_to_me_when_delegated(monkeypatch):
    adapter = EntraAdapter()
    adapter.auth_mode = "delegated"

    def _fake_request(method, path, params=None, json_body=None):
        if path.startswith("/users/user@example.com/registeredDevices") or path.startswith("/users/user%40example.com/registeredDevices"):
            return {
                "success": False,
                "http_status": 403,
                "integration": "entra_id",
                "data": {"error": {"code": "Authorization_RequestDenied"}},
                "error": "Insufficient privileges",
            }
        if path.startswith("/me/registeredDevices"):
            return {
                "success": True,
                "http_status": 200,
                "integration": "entra_id",
                "data": {"value": [{"displayName": "DEV-WINDOWS-INSTANCE"}]},
                "error": None,
            }
        raise AssertionError(f"Unexpected path: {path}")

    monkeypatch.setattr(adapter, "_request", _fake_request)
    monkeypatch.setattr(
        adapter,
        "get_user_by_upn",
        lambda upn: {"success": True, "http_status": 200, "integration": "entra_id", "data": {"found": False, "user": None}, "error": None},
    )
    monkeypatch.setattr(
        adapter,
        "get_user_by_email",
        lambda email: {"success": True, "http_status": 200, "integration": "entra_id", "data": {"found": False, "user": None}, "error": None},
    )

    result = adapter.get_registered_devices("user@example.com")
    assert result["success"] is True
    assert result["data"]["allowed_hosts"] == ["dev-windows-instance"]
    assert any(a["path"] == "/me/registeredDevices" for a in result["data"]["attempts"])


def test_request_retries_with_app_token_on_delegated_404_unknown_error(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module

    adapter = EntraAdapter()
    adapter.auth_mode = "delegated"
    adapter.tenant_id = "tenant"
    adapter.client_id = "client"
    adapter.client_secret = "secret"

    monkeypatch.setattr(adapter, "_get_headers", lambda force_app=False: {"Authorization": "Bearer app"} if force_app else {"Authorization": "Bearer delegated"})

    class _Resp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    calls = {"n": 0}

    def _fake_request(**kwargs):
        calls["n"] += 1
        auth = (kwargs.get("headers") or {}).get("Authorization")
        if auth == "Bearer delegated":
            return _Resp(404, {"error": {"code": "UnknownError", "message": "not found"}})
        return _Resp(200, {"value": []})

    monkeypatch.setattr(entra_module.requests, "request", _fake_request)

    result = adapter._request("GET", "/users/user@example.com/registeredDevices")
    assert result["success"] is True
    assert result["http_status"] == 200
    assert calls["n"] == 2
