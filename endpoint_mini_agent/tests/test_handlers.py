from endpoint_mini_agent.handlers import (
    dispatch_command,
    handle_collect_onedrive_diagnostics,
    handle_processing_changes_auto_fix,
    handle_restart_onedrive,
    handle_verify_onedrive_local_health,
)
from endpoint_mini_agent.models import MiniAgentCommand


def _cmd(action: str, params=None) -> MiniAgentCommand:
    return MiniAgentCommand(
        command_id="cmd-1",
        action=action,
        requested_by="test",
        timestamp="2026-03-18T00:00:00Z",
        params=params or {},
    )


def test_dispatch_rejects_unknown_action():
    result = dispatch_command(_cmd("unknown_action"))
    assert result["ok"] is False
    assert result["details"]["error"] == "action_not_allowed"


def test_restart_onedrive_result_normalization(monkeypatch):
    import endpoint_mini_agent.handlers as mod

    monkeypatch.setattr(
        mod,
        "_run_powershell_json",
        lambda script, timeout_sec=60: {
            "ok": True,
            "payload": {
                "action_success": True,
                "error_code": None,
                "error_message": None,
                "before_process_count": 1,
                "onedrive_running_after": True,
                "onedrive_pid_after": 1001,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        },
    )
    result = handle_restart_onedrive(_cmd("restart_onedrive"))
    assert result["ok"] is True
    assert result["details"]["onedrive_running_after"] is True
    assert result["final_verdict"] == "needs_confirmation"


def test_collect_diagnostics_contains_process_fields(monkeypatch):
    import endpoint_mini_agent.handlers as mod

    monkeypatch.setattr(
        mod,
        "_run_powershell_json",
        lambda script, timeout_sec=45: {
            "ok": True,
            "payload": {
                "onedrive_running": True,
                "office_cache_exists": False,
                "c_drive_free_gb": 44.95,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        },
    )
    result = handle_collect_onedrive_diagnostics(_cmd("collect_onedrive_diagnostics"))
    assert result["ok"] is True
    assert result["details"]["onedrive_running"] is True


def test_verify_health_uses_process_fields(monkeypatch):
    import endpoint_mini_agent.handlers as mod

    monkeypatch.setattr(
        mod,
        "_run_powershell_json",
        lambda script, timeout_sec=45: {
            "ok": True,
            "payload": {
                "local_health_verdict": "partial",
                "onedrive_running": True,
                "onedrive_folder_exists": True,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        },
    )
    result = handle_verify_onedrive_local_health(_cmd("verify_onedrive_local_health"))
    assert result["ok"] is True
    assert result["details"]["local_health_verdict"] == "partial"


def test_processing_changes_auto_fix_partial_success(monkeypatch):
    import endpoint_mini_agent.handlers as mod

    monkeypatch.setattr(
        mod,
        "handle_collect_onedrive_diagnostics",
        lambda command: {"ok": True, "summary": "diag ok", "details": {}, "recommendations": []},
    )
    monkeypatch.setattr(
        mod,
        "handle_close_safe_locking_apps",
        lambda command: {"ok": True, "summary": "close ok", "details": {"closed_instances": []}, "recommendations": []},
    )
    monkeypatch.setattr(
        mod,
        "handle_clear_office_cache",
        lambda command: {"ok": True, "summary": "cache ok", "details": {"items_before": 8, "items_after": 0}, "recommendations": []},
    )
    monkeypatch.setattr(
        mod,
        "handle_restart_onedrive",
        lambda command: {"ok": True, "summary": "restart ran", "details": {"onedrive_running_after": False}, "recommendations": []},
    )
    monkeypatch.setattr(
        mod,
        "handle_verify_onedrive_local_health",
        lambda command: {"ok": True, "summary": "health partial", "details": {"local_health_verdict": "partial"}, "recommendations": []},
    )

    result = handle_processing_changes_auto_fix(_cmd("processing_changes_auto_fix", {"close_apps_first": True}))
    assert result["ok"] is True
    assert result["final_verdict"] == "improved"
    assert "restart_sync" in result["steps_succeeded"]
