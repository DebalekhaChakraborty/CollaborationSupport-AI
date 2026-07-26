from collab_chat.integrations.windows_endpoint_adapter import WindowsEndpointAdapter


def _configure_endpoint_env(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_EXECUTION_MODE", "direct_winrm")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true")


def test_restart_onedrive_success(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "_run_json_ps",
        lambda *args, **kwargs: {
            "ok": True,
            "payload": {
                "action_success": True,
                "error_code": None,
                "executable_path": r"C:\Users\demo\AppData\Local\Microsoft\OneDrive\OneDrive.exe",
                "before_process_count": 1,
                "onedrive_running_after": True,
                "onedrive_pid_after": 1111,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        },
    )

    result = adapter.restart_onedrive("demo-win-host")
    assert result["ok"] is True
    assert result["action"] == "onedrive.restart_sync"
    assert result["details"]["onedrive_running_after"] is True


def test_collect_diagnostics_contains_process_health_fields(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()
    captured = {"script": ""}

    def _fake_run_json_ps(action: str, target_host: str, script: str):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "local_health_verdict": "partial",
                "confidence": 0.7,
                "onedrive_running": True,
                "onedrive_pid": 1111,
                "onedrive_executable": r"C:\Program Files\Microsoft OneDrive\OneDrive.exe",
                "onedrive_executable_exists": True,
                "onedrive_folder_path": r"C:\Users\demo\OneDrive",
                "onedrive_folder_exists": True,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        }

    monkeypatch.setattr(adapter, "_run_json_ps", _fake_run_json_ps)
    result = adapter.collect_onedrive_diagnostics("demo-win-host")
    assert result["ok"] is True
    assert "Get-Process OneDrive" in captured["script"]
    assert result["details"]["onedrive_running"] is True


def test_restart_onedrive_script_contains_reset_flow(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()
    captured = {"script": ""}

    def _fake_run_json_ps(action: str, target_host: str, script: str):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "action_success": True,
                "error_code": None,
                "executable_path": r"C:\Users\demo\AppData\Local\Microsoft\OneDrive\OneDrive.exe",
                "before_process_count": 1,
                "onedrive_running_after": True,
                "onedrive_pid_after": 1111,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        }

    monkeypatch.setattr(adapter, "_run_json_ps", _fake_run_json_ps)

    result = adapter.restart_onedrive("demo-win-host")
    assert result["ok"] is True
    assert "Start-Process -FilePath $exe -ArgumentList '/reset'" in captured["script"]
    assert len(captured["script"]) < 3000
    assert result["details"]["onedrive_running_after"] is True


def test_verify_health_uses_process_signals(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "_run_json_ps",
        lambda *args, **kwargs: {
            "ok": True,
            "payload": {
                "local_health_verdict": "partial",
                "confidence": 0.6,
                "onedrive_running": True,
                "onedrive_pid": 1111,
                "onedrive_executable": r"C:\Program Files\Microsoft OneDrive\OneDrive.exe",
                "onedrive_executable_exists": True,
                "onedrive_folder_path": r"C:\Users\demo\OneDrive",
                "onedrive_folder_exists": True,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        },
    )
    result = adapter.verify_onedrive_local_health("demo-win-host")
    assert result["ok"] is True
    assert result["details"]["local_health_verdict"] == "partial"


def test_restart_onedrive_executable_not_found(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "_run_json_ps",
        lambda *args, **kwargs: {
            "ok": True,
            "payload": {
                "action_success": False,
                "error_code": "onedrive_executable_not_found",
                "executable_path": None,
                "before_process_count": 0,
                "onedrive_running_after": False,
                "onedrive_pid_after": None,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        },
    )

    result = adapter.restart_onedrive("demo-win-host")
    assert result["ok"] is False
    assert result["details"]["error_code"] == "onedrive_executable_not_found"
    assert any("executable" in rec.lower() for rec in result["recommendations"])


def test_clear_office_cache_success(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "_run_json_ps",
        lambda *args, **kwargs: {
            "ok": True,
            "payload": {
                "action_success": True,
                "error_code": None,
                "cache_path": r"C:\Users\demo\AppData\Local\Microsoft\Office\16.0\OfficeFileCache",
                "cache_path_exists": True,
                "items_before": 8,
                "items_after": 0,
                "removed_items": 8,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        },
    )

    result = adapter.clear_office_cache("demo-win-host")
    assert result["ok"] is True
    assert result["details"]["items_before"] == 8
    assert result["details"]["items_after"] == 0


def test_close_safe_locking_apps_only_allowlist(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()
    captured = {"script": ""}

    def _fake_run_json_ps(action: str, target_host: str, script: str):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "action_success": True,
                "allowed_processes": ["WINWORD", "EXCEL"],
                "found_processes": ["WINWORD"],
                "closed_instances": ["WINWORD:2222"],
                "closed_count": 1,
            },
            "raw_response": {"stdout": "{}", "stderr": "", "status_code": 0},
            "error": None,
        }

    monkeypatch.setattr(adapter, "_run_json_ps", _fake_run_json_ps)

    result = adapter.close_safe_locking_apps(
        "demo-win-host",
        allowed_processes=["WINWORD", "bad;cmd", "EXCEL"],
    )
    assert result["ok"] is True
    assert "bad;cmd" not in captured["script"]
    assert "'WINWORD'" in captured["script"]
    assert "'EXCEL'" in captured["script"]


def test_processing_changes_auto_fix_partial_success(monkeypatch):
    _configure_endpoint_env(monkeypatch)
    adapter = WindowsEndpointAdapter()

    monkeypatch.setattr(
        adapter,
        "collect_onedrive_diagnostics",
        lambda target_host: {
            "ok": True,
            "summary": "diag ok",
            "evidence": [],
            "recommendations": [],
            "details": {},
        },
    )
    monkeypatch.setattr(
        adapter,
        "close_safe_locking_apps",
        lambda target_host: {
            "ok": True,
            "summary": "close ok",
            "recommendations": [],
            "details": {"closed_count": 0},
        },
    )
    monkeypatch.setattr(
        adapter,
        "clear_office_cache",
        lambda target_host: {
            "ok": True,
            "summary": "cache ok",
            "recommendations": [],
            "details": {"action_success": True},
        },
    )
    monkeypatch.setattr(
        adapter,
        "restart_onedrive",
        lambda target_host: {
            "ok": False,
            "summary": "restart failed",
            "recommendations": [],
            "details": {"action_success": False},
        },
    )
    monkeypatch.setattr(
        adapter,
        "verify_onedrive_local_health",
        lambda target_host: {
            "ok": True,
            "summary": "health partial",
            "recommendations": [],
            "details": {"local_health_verdict": "partial"},
        },
    )

    result = adapter.processing_changes_auto_fix("demo-win-host", close_apps_first=True)
    assert result["ok"] is True
    assert result["details"]["final_verdict"] == "needs_confirmation"
    assert "restart_sync" in result["details"]["steps_failed"]


def test_normalize_ps_json_output_with_wrapped_text():
    adapter = WindowsEndpointAdapter()
    payload = adapter._normalize_ps_json_output("noise before {\"ok\":true,\"value\":1} noise after")
    assert payload == {"ok": True, "value": 1}
