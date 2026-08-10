import pytest

from endpoint_mini_agent.handlers import (
    HANDLERS,
    TEAMS_CACHE_RELATIVE_PATH,
    dispatch_command,
    handle_clear_teams_cache,
    handle_collect_teams_diagnostics,
    handle_verify_teams_local_health,
)
from endpoint_mini_agent.models import MiniAgentCommand


def _cmd(action: str, params=None) -> MiniAgentCommand:
    return MiniAgentCommand(
        command_id="cmd-teams-1",
        action=action,
        requested_by="test",
        timestamp="2026-08-10T00:00:00Z",
        params=params or {},
    )


def test_teams_handlers_are_explicitly_allowlisted():
    expected = {
        "collect_teams_diagnostics",
        "clear_teams_cache",
        "verify_teams_local_health",
    }
    assert {name for name in HANDLERS if "teams" in name} == expected
    assert "reinstall_teams_client" not in HANDLERS
    unknown = dispatch_command(_cmd("run_arbitrary_powershell"))
    assert unknown["ok"] is False
    assert unknown["details"]["error"] == "action_not_allowed"


def test_teams_cache_path_is_exact_documented_subtree():
    assert TEAMS_CACHE_RELATIVE_PATH == (
        r"AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams"
    )


def test_collect_teams_diagnostics_returns_structured_metrics(monkeypatch):
    import endpoint_mini_agent.handlers as handlers

    captured = {"script": ""}

    def _fake_run(script, timeout_sec=45):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "action_success": True,
                "new_teams_package_present": True,
                "new_teams_package_version": "25123.100.1.2",
                "classic_teams_present": False,
                "teams_running": True,
                "teams_process_count": 1,
                "cache_path_exists": True,
                "cache_item_count": 24,
                "c_drive_free_gb": 40.5,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        }

    monkeypatch.setattr(handlers, "_run_powershell_json", _fake_run)
    result = handle_collect_teams_diagnostics(_cmd("collect_teams_diagnostics"))
    assert result["ok"] is True
    assert result["final_verdict"] == "diagnosed"
    assert result["details"]["new_teams_package_version"] == "25123.100.1.2"
    assert "Get-AppxPackage -Name MSTeams" in captured["script"]
    assert "Get-Process -Name 'ms-teams','msteams','teams'" in captured["script"]
    assert TEAMS_CACHE_RELATIVE_PATH in captured["script"]
    assert "Get-ChildItem -LiteralPath $cachePath" in captured["script"]
    assert "Get-Content" not in captured["script"]
    assert "FullName" not in captured["script"]


def test_clear_teams_cache_is_path_and_process_bounded(monkeypatch):
    import endpoint_mini_agent.handlers as handlers

    captured = {"script": ""}

    def _fake_run(script, timeout_sec=75):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "action_success": True,
                "teams_running_before": True,
                "teams_running_after": True,
                "stopped_process_count": 1,
                "allowed_processes": ["ms-teams", "msteams", "teams"],
                "cache_path": r"C:\Users\demo\AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams",
                "cache_path_exists": True,
                "cache_path_approved": True,
                "items_before": 16,
                "items_after": 0,
                "removed_items": 16,
                "error_code": None,
                "error_message": None,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        }

    monkeypatch.setattr(handlers, "_run_powershell_json", _fake_run)
    result = handle_clear_teams_cache(
        _cmd("clear_teams_cache", {"process": "notepad", "cache_path": r"C:\Windows"})
    )
    script = captured["script"]
    assert result["ok"] is True
    assert result["details"]["removed_items"] == 16
    assert "LocalCache\\Microsoft\\MSTeams" in script
    assert "Get-ChildItem -LiteralPath $cachePath" in script
    assert "Remove-Item -LiteralPath $packageRoot" not in script
    assert "Get-ChildItem -LiteralPath $cachePath -Force -ErrorAction Stop | Remove-Item" in script
    assert "'ms-teams','msteams','teams'" in script
    assert "notepad" not in script.lower()
    assert r"C:\Windows" not in script


def test_clear_teams_cache_failure_is_not_reported_as_success(monkeypatch):
    import endpoint_mini_agent.handlers as handlers

    monkeypatch.setattr(
        handlers,
        "_run_powershell_json",
        lambda script, timeout_sec=75: {
            "ok": True,
            "payload": {
                "action_success": False,
                "cache_path_exists": True,
                "cache_path_approved": True,
                "items_before": 4,
                "items_after": 4,
                "removed_items": 0,
                "error_code": "teams_cache_cleanup_failed",
                "error_message": "Access denied",
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        },
    )
    result = handle_clear_teams_cache(_cmd("clear_teams_cache"))
    assert result["ok"] is False
    assert result["final_verdict"] == "not_resolved"
    assert result["details"]["error_code"] == "teams_cache_cleanup_failed"


@pytest.mark.parametrize(
    ("verdict", "expected_final"),
    [("healthy", "needs_confirmation"), ("partial", "improved"), ("unhealthy", "not_resolved")],
)
def test_verify_teams_local_health_returns_conservative_verdict(monkeypatch, verdict, expected_final):
    import endpoint_mini_agent.handlers as handlers

    monkeypatch.setattr(
        handlers,
        "_run_powershell_json",
        lambda script, timeout_sec=45: {
            "ok": True,
            "payload": {
                "action_success": True,
                "teams_health_verdict": verdict,
                "new_teams_package_present": verdict != "unhealthy",
                "new_teams_package_version": "25123.100.1.2" if verdict != "unhealthy" else None,
                "teams_running": verdict == "healthy",
                "teams_launchable": verdict != "unhealthy",
                "cache_path_exists": True,
                "cache_item_count": 0,
            },
            "error": None,
            "stdout": "{}",
            "stderr": "",
            "returncode": 0,
        },
    )
    result = handle_verify_teams_local_health(_cmd("verify_teams_local_health"))
    assert result["ok"] is True
    assert result["final_verdict"] == expected_final
