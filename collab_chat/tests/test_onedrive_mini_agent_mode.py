from collab_chat.integrations.windows_endpoint_adapter import WindowsEndpointAdapter


def _configure_mini_mode(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_EXECUTION_MODE", "mini_agent_file_queue")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true")
    monkeypatch.setenv("ENDPOINT_COMMAND_DIR", r"C:\CollabDemo\commands")
    monkeypatch.setenv("ENDPOINT_RESULT_DIR", r"C:\CollabDemo\results")
    monkeypatch.setenv("ENDPOINT_ARCHIVE_DIR", r"C:\CollabDemo\archive")
    monkeypatch.setenv("ENDPOINT_LOG_DIR", r"C:\CollabDemo\logs")
    monkeypatch.setenv("ENDPOINT_RESULT_TIMEOUT_SEC", "60")
    monkeypatch.setenv("ENDPOINT_AGENT_POLL_INTERVAL_SEC", "3")


def test_prepare_mini_agent_command_shape(monkeypatch):
    _configure_mini_mode(monkeypatch)
    adapter = WindowsEndpointAdapter()
    cmd = adapter._prepare_mini_agent_command("restart_onedrive", {"close_apps_first": True})
    assert cmd["action"] == "restart_onedrive"
    assert cmd["requested_by"] == "collab_chat"
    assert cmd["params"]["close_apps_first"] is True
    assert cmd["command_id"].startswith("cmd-")


def test_normalize_mini_agent_result_parses_json():
    adapter = WindowsEndpointAdapter()
    payload = adapter._normalize_mini_agent_result('{"ok":true,"summary":"done","details":{"x":1}}')
    assert payload["ok"] is True
    assert payload["details"]["x"] == 1


def test_mini_agent_dispatch_for_restart(monkeypatch):
    _configure_mini_mode(monkeypatch)
    adapter = WindowsEndpointAdapter()
    called = {"mini": False}

    def _fake_run_via_mini_agent(adapter_action, mini_action, target_host, params=None, mutating=False):
        called["mini"] = True
        assert adapter_action == "onedrive.restart_sync"
        assert mini_action == "restart_onedrive"
        assert target_host == "demo-win-host"
        return {
            "ok": True,
            "action": adapter_action,
            "summary": "ok",
            "details": {"action_success": True, "onedrive_running_after": True},
            "evidence": [],
            "recommendations": [],
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(adapter, "_run_via_mini_agent", _fake_run_via_mini_agent)
    result = adapter.restart_onedrive("demo-win-host")
    assert called["mini"] is True
    assert result["ok"] is True


def test_mini_agent_poll_timeout(monkeypatch):
    _configure_mini_mode(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "_enqueue_mini_agent_command",
        lambda target_host, command: {
            "ok": True,
            "payload": {"queued": True, "command_id": command["command_id"]},
            "raw_response": {"status_code": 0},
            "error": None,
        },
    )
    monkeypatch.setattr(
        adapter,
        "_poll_mini_agent_result",
        lambda target_host, command_id: {
            "ok": True,
            "payload": {"found": False, "command_id": command_id, "timeout_sec": 60, "result_path": r"C:\CollabDemo\results\cmd.json"},
            "raw_response": {"status_code": 0},
            "error": None,
        },
    )

    result = adapter._run_via_mini_agent(
        adapter_action="onedrive.restart_sync",
        mini_action="restart_onedrive",
        target_host="demo-win-host",
        params={},
        mutating=True,
    )
    assert result["ok"] is False
    assert "Timed out waiting" in result["summary"]

