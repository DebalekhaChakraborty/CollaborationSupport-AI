import json
import pytest
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.verification_tool import _verification_tool
from collab_chat.action_registry.registry_loader import registry

def test_precondition_checker_ready():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    # Provide the required inputs
    result_json = _precondition_checker_tool(action_json, ["target_email"])
    result = json.loads(result_json)
    
    assert result["action_allowed"] is True
    assert result["precondition_status"] == "ready"

def test_precondition_checker_missing_inputs():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    # Missing 'target_email'
    result_json = _precondition_checker_tool(action_json, ["other_context"])
    result = json.loads(result_json)
    
    assert result["action_allowed"] is False
    assert result["precondition_status"] == "not_ready"
    assert "target_email" in result["missing_inputs"]


def test_precondition_checker_accepts_context_dict():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})

    result_json = _precondition_checker_tool(action_json, {"target_email": "test@domain.com"})
    result = json.loads(result_json)

    assert result["action_allowed"] is True
    assert result["precondition_status"] == "ready"


def test_precondition_checker_accepts_context_json_string():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})

    result_json = _precondition_checker_tool(action_json, '[\"target_email\"]')
    result = json.loads(result_json)

    assert result["action_allowed"] is True
    assert result["precondition_status"] == "ready"

def test_action_execution_abstraction():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    context = {"target_email": "test@domain.com"}
    result_json = _action_execution_tool(action_json, context)
    result = json.loads(result_json)
    
    assert result["action_id"] == "sharepoint.resend_guest_invite"
    assert result["status"] == "simulated_success"
    assert "test@domain.com" in result["details"]["details"]
    assert "start_time" in result["execution_audit"]
    assert "end_time" in result["execution_audit"]

def test_action_execution_onedrive_quota_mock():
    from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter
    ms_graph_adapter.is_test_mode = True
    
    action = registry.get_action("onedrive.check_cloud_quota")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    context = {"target_user_id": "user@domain.com"}
    result_json = _action_execution_tool(action_json, context)
    result = json.loads(result_json)
    
    assert result["action_id"] == "onedrive.check_cloud_quota"
    assert result["status"] == "success"
    assert "microsoft_graph" in result["integration_target"]
    assert "total" in result["details"]["data"]["quota"]
    assert result["details"]["data"]["quota"]["total"] == 100

def test_action_execution_onedrive_upload_mock():
    from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter
    ms_graph_adapter.is_test_mode = True
    
    action = registry.get_action("onedrive.upload_small_test_file")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    context = {"target_user_id": "user@domain.com"}
    result_json = _action_execution_tool(action_json, context)
    result = json.loads(result_json)
    
    assert result["action_id"] == "onedrive.upload_small_test_file"
    assert result["status"] == "success"
    assert "microsoft_graph" in result["integration_target"]
    assert result["details"]["details"]["data"]["id"] == "mock-id"

def test_verification_logic_onedrive_quota():
    action = registry.get_action("onedrive.check_cloud_quota")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    exec_result_json = json.dumps({
        "status": "simulated_success",
        "details": {"quota": {"total": 100, "used": 50}}
    })
    
    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)
    
    assert result["verification_status"] == "not_resolved" # Quota alone doesnt close a ticket
    assert result["likely_resolved"] is False
    assert "Based on the quota, how would you like to proceed?" in result["follow_up_prompt"]

def test_verification_logic():
    action = registry.get_action("sharepoint.resend_guest_invite")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    exec_result_json = json.dumps({
        "status": "simulated_success",
        "details": "Invitation sent"
    })
    
    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)
    
    # Ensure verification strictly parses the success_criteria dynamically from the action schema 
    assert result["verification_status"] == "needs_confirmation"
    assert result["likely_resolved"] is True
    assert "User successfully clicks link and authenticates." in result["follow_up_prompt"]

def test_verification_logic_sharepoint_admin_escalation():
    action = registry.get_action("sharepoint.delete_site_support")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    exec_result_json = json.dumps({
        "status": "simulated_success",
        "details": "Deletion triggered"
    })
    
    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)
    
    assert result["verification_status"] == "needs_confirmation"
    assert result["likely_resolved"] is True
    assert "Site successfully marked for deletion." in result["follow_up_prompt"]

def test_verification_logic_onedrive_reset_guidance():
    action = registry.get_action("onedrive.reset_client_guidance")
    action_json = json.dumps({"selected_action": action.model_dump()})
    
    exec_result_json = json.dumps({
        "status": "simulated_success",
        "details": "User guided"
    })
    
    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)
    
    assert result["verification_status"] == "not_resolved" # Not resolved until user does it locally
    assert result["likely_resolved"] is False
    assert "Did the local cache reset process properly?" in result["follow_up_prompt"]


def test_verification_failure_creates_itsm_ticket_when_available(monkeypatch):
    import importlib
    vt_module = importlib.import_module("collab_chat.tools.verification_tool")

    action = registry.get_action("onedrive.check_cloud_quota")
    action_json = json.dumps({"selected_action": action.model_dump()})
    exec_result_json = json.dumps(
        {
            "status": "failure",
            "details": {"details": {"target_email": "user@domain.com"}},
        }
    )

    monkeypatch.setattr(
        vt_module,
        "_create_itsm_fallback_ticket",
        lambda *args, **kwargs: {
            "success": True,
            "integration": "servicenow_itsm",
            "data": {"number": "INC0012345", "sys_id": "abc"},
            "error": None,
        },
    )

    result_json = vt_module._verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)

    assert result["verification_status"] == "not_resolved"
    assert "INC0012345" in result["follow_up_prompt"]
    assert result["escalation_summary"]["itsm_ticket"]["data"]["number"] == "INC0012345"


def test_precondition_blocks_onedrive_mutating_when_write_disabled(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "false")

    action = registry.get_action("onedrive.clear_office_cache")
    action_json = json.dumps({"selected_action": action.model_dump()})

    result_json = _precondition_checker_tool(action_json, {"target_host": "demo-win-host"})
    result = json.loads(result_json)

    assert result["action_allowed"] is False
    assert any("ENDPOINT_ENABLE_WRITE_ACTIONS" in reason for reason in result["blocking_reasons"])


def test_precondition_blocks_onedrive_mini_agent_when_dirs_missing(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_EXECUTION_MODE", "mini_agent_file_queue")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_COMMAND_DIR", "")
    monkeypatch.setenv("ENDPOINT_RESULT_DIR", "")

    action = registry.get_action("onedrive.collect_local_sync_diagnostics")
    action_json = json.dumps({"selected_action": action.model_dump()})

    result_json = _precondition_checker_tool(action_json, {"target_host": "demo-win-host"})
    result = json.loads(result_json)

    assert result["action_allowed"] is False
    assert any("ENDPOINT_COMMAND_DIR" in reason for reason in result["blocking_reasons"])
    assert any("ENDPOINT_RESULT_DIR" in reason for reason in result["blocking_reasons"])


def test_action_execution_dispatch_onedrive_restart_endpoint(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})

    monkeypatch.setattr(
        endpoint_module.windows_endpoint_adapter,
        "restart_onedrive",
        lambda target_host: {
            "ok": True,
            "action": "onedrive.restart_sync",
            "summary": "OneDrive reset/restart completed.",
            "details": {"action_success": True, "onedrive_running_after": True},
            "evidence": ["onedrive_running_after=True"],
            "recommendations": [],
            "target_host": target_host,
            "mode": "winrm",
        },
    )

    result_json = _action_execution_tool(action_json, {"target_host": "demo-win-host"})
    result = json.loads(result_json)

    assert result["status"] == "success"
    assert result["result_code"] == "execution_completed"
    assert result["integration_target"] == "windows_endpoint_adapter"
    assert result["execution_type"] == "winrm_ps"
    assert result["execution_classification"] == "endpoint_winrm_executable"


def test_verification_processing_changes_auto_fix_improved():
    action = registry.get_action("onedrive.processing_changes_auto_fix")
    action_json = json.dumps({"selected_action": action.model_dump()})
    exec_result_json = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "final_verdict": "improved",
                    "steps_failed": ["restart_sync"],
                }
            },
        }
    )

    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)

    assert result["verification_status"] == "improved"
    assert result["likely_resolved"] is False


def test_verification_onedrive_restart_failure_includes_error_details():
    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})
    exec_result_json = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "action_success": False,
                    "onedrive_running_after": False,
                    "error_code": "restart_failed",
                    "error_message": "Access is denied",
                }
            },
        }
    )

    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)

    assert result["verification_status"] == "not_resolved"
    assert "restart_failed" in result["explanation"]
    assert "Access is denied" in result["explanation"]


def test_verification_onedrive_diagnostics_reads_nested_endpoint_fields():
    action = registry.get_action("onedrive.collect_local_sync_diagnostics")
    action_json = json.dumps({"selected_action": action.model_dump()})
    exec_result_json = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "ok": True,
                    "summary": "Collected local OneDrive diagnostics successfully.",
                    "details": {
                        "onedrive_running": True,
                        "onedrive_folder_exists": True,
                        "c_drive_free_gb": 44.9,
                    },
                }
            },
        }
    )

    result_json = _verification_tool(action_json, exec_result_json)
    result = json.loads(result_json)

    assert result["verification_status"] == "diagnosed"
    assert "Diagnostics look generally healthy" in result["follow_up_prompt"]


def test_precondition_allows_single_allowed_host_auto_selection(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true")

    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})
    context = {"allowed_hosts": ["windows-01"]}

    result_json = _precondition_checker_tool(action_json, context)
    result = json.loads(result_json)

    assert result["action_allowed"] is True
    assert result["precondition_status"] == "ready"


def test_precondition_blocks_multiple_allowed_hosts_without_target(monkeypatch):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-user")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true")

    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})
    context = {"allowed_hosts": ["windows-01", "windows-02"]}

    result_json = _precondition_checker_tool(action_json, context)
    result = json.loads(result_json)

    assert result["action_allowed"] is False
    assert any("Multiple allowed hosts" in reason for reason in result["blocking_reasons"])


def test_action_execution_autoselects_target_host_from_single_allowed_host(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})

    called = {"target_host": None}

    def _fake_restart(target_host):
        called["target_host"] = target_host
        return {
            "ok": True,
            "action": "onedrive.restart_sync",
            "summary": "OneDrive reset/restart completed.",
            "details": {"action_success": True, "onedrive_running_after": True},
            "evidence": ["onedrive_running_after=True"],
            "recommendations": [],
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "restart_onedrive", _fake_restart)

    result_json = _action_execution_tool(
        action_json,
        {"allowed_hosts": ["windows-01"]},
    )
    result = json.loads(result_json)

    assert result["status"] == "success"
    assert called["target_host"] == "windows-01"


def test_action_execution_uses_instance_name_alias_as_target_host(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    action = registry.get_action("onedrive.restart_sync")
    action_json = json.dumps({"selected_action": action.model_dump()})

    called = {"target_host": None}

    def _fake_restart(target_host):
        called["target_host"] = target_host
        return {
            "ok": True,
            "action": "onedrive.restart_sync",
            "summary": "OneDrive reset/restart completed.",
            "details": {"action_success": True, "onedrive_running_after": True},
            "evidence": [],
            "recommendations": [],
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "restart_onedrive", _fake_restart)

    result_json = _action_execution_tool(
        action_json,
        {"instance_name": "dev-windows-instance"},
    )
    result = json.loads(result_json)

    assert result["status"] == "success"
    assert called["target_host"] == "dev-windows-instance"
