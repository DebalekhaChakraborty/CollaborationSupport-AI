import pytest

from collab_chat.integrations.windows_endpoint_adapter import WindowsEndpointAdapter


def _configure_endpoint(monkeypatch, *, execution_mode="mini_agent_file_queue", reinstall_enabled="false"):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_EXECUTION_MODE", execution_mode)
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "windows-01")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-admin")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-password")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true")
    monkeypatch.setenv("ENDPOINT_COMMAND_DIR", r"C:\CollabDemo\commands")
    monkeypatch.setenv("ENDPOINT_RESULT_DIR", r"C:\CollabDemo\results")
    monkeypatch.setenv("ENDPOINT_ARCHIVE_DIR", r"C:\CollabDemo\archive")
    monkeypatch.setenv("ENDPOINT_LOG_DIR", r"C:\CollabDemo\logs")
    monkeypatch.setenv("TEAMS_REINSTALL_ENABLED", reinstall_enabled)
    monkeypatch.setenv(
        "TEAMS_BOOTSTRAPPER_URL",
        "https://go.microsoft.com/fwlink/?clcid=0x409&linkid=2243204",
    )


@pytest.mark.parametrize(
    ("method_name", "adapter_action", "mini_action", "mutating"),
    [
        ("collect_teams_diagnostics", "teams.collect_client_diagnostics", "collect_teams_diagnostics", False),
        ("clear_teams_cache", "teams.clear_cache", "clear_teams_cache", True),
        ("verify_teams_client_health", "teams.verify_client_health", "verify_teams_local_health", False),
    ],
)
def test_teams_user_session_methods_dispatch_to_mini_agent(
    monkeypatch,
    method_name,
    adapter_action,
    mini_action,
    mutating,
):
    _configure_endpoint(monkeypatch)
    adapter = WindowsEndpointAdapter()
    captured = {}

    def _fake_run(adapter_action, mini_action, target_host, params=None, mutating=False):
        captured.update(
            adapter_action=adapter_action,
            mini_action=mini_action,
            target_host=target_host,
            mutating=mutating,
        )
        return {"ok": True, "action": adapter_action, "target_host": target_host}

    monkeypatch.setattr(adapter, "_run_via_mini_agent", _fake_run)
    result = getattr(adapter, method_name)("windows-01")
    assert result["ok"] is True
    assert captured == {
        "adapter_action": adapter_action,
        "mini_action": mini_action,
        "target_host": "windows-01",
        "mutating": mutating,
    }


def test_teams_user_session_action_rejects_direct_winrm_mode(monkeypatch):
    _configure_endpoint(monkeypatch, execution_mode="direct_winrm")
    adapter = WindowsEndpointAdapter()
    result = adapter.clear_teams_cache("windows-01")
    assert result["ok"] is False
    assert "mini-agent" in result["summary"]


def test_teams_reinstall_is_disabled_by_default(monkeypatch):
    _configure_endpoint(monkeypatch, reinstall_enabled="false")
    adapter = WindowsEndpointAdapter()
    result = adapter.reinstall_teams_client("windows-01")
    assert result["ok"] is False
    assert result["details"]["TEAMS_REINSTALL_ENABLED"] is False


def test_teams_reinstall_rejects_non_microsoft_source(monkeypatch):
    _configure_endpoint(monkeypatch, reinstall_enabled="true")
    monkeypatch.setenv("TEAMS_BOOTSTRAPPER_URL", "https://example.com/teamsbootstrapper.exe")
    adapter = WindowsEndpointAdapter()
    result = adapter.reinstall_teams_client("windows-01")
    assert result["ok"] is False
    assert result["details"]["error_code"] == "bootstrapper_url_not_allowed"


def test_teams_reinstall_uses_bounded_signed_bootstrapper_flow(monkeypatch):
    _configure_endpoint(monkeypatch, reinstall_enabled="true")
    adapter = WindowsEndpointAdapter()
    captured = {"script": ""}

    def _fake_run(action, target_host, script):
        captured["script"] = script
        return {
            "ok": True,
            "payload": {
                "action_success": True,
                "admin_context": True,
                "signature_status": "Valid",
                "signature_subject_is_microsoft": True,
                "package_present_before": True,
                "uninstall_attempted": True,
                "uninstall_exit_code": 0,
                "install_attempted": True,
                "install_exit_code": 0,
                "new_teams_package_present": True,
                "new_teams_package_version": "25123.100.1.2",
                "error_code": None,
                "error_message": None,
            },
            "raw_response": {"status_code": 0, "stdout": "{}", "stderr": ""},
            "error": None,
        }

    monkeypatch.setattr(adapter, "_run_json_ps", _fake_run)
    result = adapter.reinstall_teams_client("windows-01")
    script = captured["script"]
    assert result["ok"] is True
    assert result["details"]["new_teams_package_present"] is True
    assert "Get-AuthenticodeSignature" in script
    assert "'-x' '-m'" in script
    assert "'-p'" in script
    assert "Get-AppxPackage -Name MSTeams -AllUsers" in script
    assert "winget" not in script.lower()


@pytest.mark.parametrize(
    "error_code",
    [
        "admin_permission_required",
        "bootstrapper_download_failed",
        "bootstrapper_signature_invalid",
        "teams_uninstall_failed",
        "teams_install_failed",
        "msteams_package_missing_after_install",
    ],
)
def test_teams_reinstall_failures_are_surfaced(monkeypatch, error_code):
    _configure_endpoint(monkeypatch, reinstall_enabled="true")
    adapter = WindowsEndpointAdapter()
    monkeypatch.setattr(
        adapter,
        "_run_json_ps",
        lambda *args, **kwargs: {
            "ok": True,
            "payload": {
                "action_success": False,
                "admin_context": error_code != "admin_permission_required",
                "new_teams_package_present": False,
                "error_code": error_code,
                "error_message": "bounded test failure",
            },
            "raw_response": {"status_code": 0, "stdout": "{}", "stderr": ""},
            "error": None,
        },
    )
    result = adapter.reinstall_teams_client("windows-01")
    assert result["ok"] is False
    assert result["details"]["error_code"] == error_code
