import json

import pytest

from collab_chat.action_registry.registry_loader import registry
from collab_chat.planner.action_selector import _action_selector
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.sop_tools import _get_supported_use_cases, _sop_retriever
from collab_chat.tools.verification_tool import _verification_tool


TEAMS_ACTION_IDS = {
    "teams.collect_client_diagnostics",
    "teams.clear_cache",
    "teams.reinstall_client",
    "teams.verify_client_health",
}


def _action_json(action_id: str) -> str:
    action = registry.get_action(action_id)
    assert action is not None
    return json.dumps({"selected_action": action.model_dump()})


def _configure_teams_mini_agent(monkeypatch, *, write_enabled: bool = True):
    monkeypatch.setenv("ENDPOINT_MODE", "winrm")
    monkeypatch.setenv("ENDPOINT_EXECUTION_MODE", "mini_agent_file_queue")
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "")
    monkeypatch.setenv("ENDPOINT_WINRM_USERNAME", "demo-admin")
    monkeypatch.setenv("ENDPOINT_WINRM_PASSWORD", "demo-password")
    monkeypatch.setenv("ENDPOINT_ENABLE_WRITE_ACTIONS", "true" if write_enabled else "false")
    monkeypatch.setenv("ENDPOINT_COMMAND_DIR", r"C:\CollabDemo\commands")
    monkeypatch.setenv("ENDPOINT_RESULT_DIR", r"C:\CollabDemo\results")
    monkeypatch.setenv("ENDPOINT_ARCHIVE_DIR", r"C:\CollabDemo\archive")
    monkeypatch.setenv("ENDPOINT_LOG_DIR", r"C:\CollabDemo\logs")
    monkeypatch.setenv("ENDPOINT_RESULT_TIMEOUT_SEC", "60")
    monkeypatch.setenv("ENDPOINT_AGENT_POLL_INTERVAL_SEC", "3")


@pytest.mark.parametrize("alias", ["Teams", "MS Teams", "Microsoft Teams", "teams performance issue"])
def test_teams_sop_aliases_resolve(alias):
    sop = json.loads(_sop_retriever(alias, "teams_freezing"))
    assert sop["product"] == "Microsoft Teams"
    assert sop["use_case_id"] == "teams_performance_v1"
    assert sop["kb_id"] is None
    assert sop["issue_type_matched"] is True
    assert TEAMS_ACTION_IDS.issubset(set(sop["action_candidates"]))


def test_supported_use_cases_includes_teams():
    use_cases = json.loads(_get_supported_use_cases())
    teams = next(item for item in use_cases if item["product"] == "Microsoft Teams")
    assert "teams_performance_issue" in teams["issue_types"]
    assert "microsoft teams keeps freezing" in teams["trigger_phrases"]


def test_teams_registry_definitions_load_with_governance_metadata():
    actions = {action.action_id: action for action in registry.get_actions_by_product("Microsoft Teams")}
    assert set(actions) == TEAMS_ACTION_IDS
    assert actions["teams.collect_client_diagnostics"].required_inputs == ["target_host"]
    assert actions["teams.collect_client_diagnostics"].requires_approval is False
    assert actions["teams.clear_cache"].requires_approval is True
    assert "endpoint_write_actions_enabled" in actions["teams.clear_cache"].preconditions
    assert actions["teams.reinstall_client"].requires_approval is True
    assert actions["teams.reinstall_client"].risk_level == "high"
    assert "endpoint_admin_winrm_configured" in actions["teams.reinstall_client"].preconditions
    assert actions["teams.verify_client_health"].requires_approval is False


def test_action_selector_accepts_planner_recommended_teams_action():
    result = json.loads(
        _action_selector(
            "Microsoft Teams",
            "teams_freezing",
            "teams.collect_client_diagnostics",
        )
    )
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "teams.collect_client_diagnostics"


def test_teams_planner_uses_registry_action(monkeypatch):
    import collab_chat.planner.reasoning_composer as composer

    sop_json = _sop_retriever("Teams", "teams_freezing")

    def _fake_map(step_texts, actions, min_confidence=0.6):
        available = {action.action_id for action in actions}
        assert TEAMS_ACTION_IDS.issubset(available)
        ordered = [
            "teams.collect_client_diagnostics",
            "teams.clear_cache",
            "teams.verify_client_health",
            "teams.reinstall_client",
        ]
        mapped = [
            {"action_id": action_id, "score": 0.95, "source": "llm", "step_text": step_texts[index]}
            for index, action_id in enumerate(ordered)
        ]
        return mapped, []

    monkeypatch.setattr(composer, "_llm_map_steps_to_actions", _fake_map)
    result = json.loads(
        composer._propose_plan(
            "My Teams keeps freezing.",
            ctx_vars=["target_host", "allowed_hosts"],
            sop_texts=[sop_json],
        )
    )
    assert result["status"] == "ok"
    assert result["plan"]["product"] == "Microsoft Teams"
    assert result["plan"]["selected_action"]["action_id"] == "teams.collect_client_diagnostics"
    assert result["plan"]["can_execute_fully"] is True


def test_teams_precondition_blocks_missing_target_host(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert "target_host" in result["missing_inputs"]


@pytest.mark.parametrize("target_host", ["windows-01", "windows-02"])
def test_teams_precondition_allows_registered_target(monkeypatch, target_host):
    _configure_teams_mini_agent(monkeypatch)
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {"target_host": target_host, "allowed_hosts": ["windows-01", "windows-02"]},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "ready"
    assert result["requires_approval"] is False


def test_teams_precondition_blocks_unregistered_target(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {"target_host": "unknown-host", "allowed_hosts": ["windows-01"]},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert any("registered allowed_hosts" in reason for reason in result["blocking_reasons"])


def test_teams_precondition_blocks_explicit_target_without_allowed_hosts(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {"target_host": "windows-01", "allowed_hosts": []},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert any("without registered allowed_hosts" in reason for reason in result["blocking_reasons"])


def test_teams_precondition_blocks_configured_host_without_allowed_hosts(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "windows-01")
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {"allowed_hosts": []},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert any("registered allowed_hosts" in reason for reason in result["blocking_reasons"])


def test_teams_precondition_rejects_endpoint_config_fallback_provenance(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "windows-01")
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            {
                "target_host": "windows-01",
                "allowed_hosts": ["windows-01"],
                "allowed_hosts_source": "endpoint_config_fallback",
            },
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"


def test_teams_exactly_one_entra_device_resolves_in_both_layers(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    _configure_teams_mini_agent(monkeypatch)
    identifiers = []

    def _registered_devices(identifier):
        identifiers.append(identifier)
        return {
            "success": True,
            "data": {"allowed_hosts": ["windows-01"]},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "get_registered_devices", _registered_devices)

    # This matches the context shape produced by an authenticated chat session.
    context = {"primary_email": "demo@example.com", "target_host": ""}
    precondition = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            context,
            "teams_freezing",
        )
    )
    assert precondition["precondition_status"] == "ready"

    called = {"host": None}

    def _fake_diagnostics(target_host):
        called["host"] = target_host
        return {
            "ok": True,
            "action": "teams.collect_client_diagnostics",
            "summary": "Teams diagnostics collected.",
            "details": {"action_success": True},
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "collect_teams_diagnostics", _fake_diagnostics)
    execution = json.loads(
        _action_execution_tool(
            _action_json("teams.collect_client_diagnostics"),
            context,
        )
    )
    assert execution["status"] == "success"
    assert called["host"] == "windows-01"
    assert identifiers == ["demo@example.com", "demo@example.com"]


def test_teams_multiple_entra_devices_require_selection_in_both_layers(monkeypatch):
    import collab_chat.integrations.entra_adapter as entra_module
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setattr(
        entra_module.entra_adapter,
        "get_registered_devices",
        lambda identifier: {
            "success": True,
            "data": {"allowed_hosts": ["windows-01", "windows-02"]},
            "error": None,
        },
    )
    context = {"target_upn": "demo@example.com"}
    precondition = json.loads(
        _precondition_checker_tool(
            _action_json("teams.collect_client_diagnostics"),
            context,
            "teams_freezing",
        )
    )
    assert precondition["precondition_status"] == "not_ready"
    assert any("Multiple registered hosts" in reason for reason in precondition["blocking_reasons"])

    called = {"value": False}

    def _unexpected_call(target_host):
        called["value"] = True
        return {"ok": True}

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "collect_teams_diagnostics", _unexpected_call)
    execution = json.loads(
        _action_execution_tool(
            _action_json("teams.collect_client_diagnostics"),
            context,
        )
    )
    assert execution["status"] == "failure"
    assert called["value"] is False


def test_teams_precondition_blocks_cache_write_when_disabled(monkeypatch):
    _configure_teams_mini_agent(monkeypatch, write_enabled=False)
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.clear_cache"),
            {"target_host": "windows-01", "allowed_hosts": ["windows-01"]},
            "teams_cache_issue",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert result["requires_approval"] is True
    assert any("ENDPOINT_ENABLE_WRITE_ACTIONS" in reason for reason in result["blocking_reasons"])


def test_teams_reinstall_precondition_requires_prior_cache_attempt(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("TEAMS_REINSTALL_ENABLED", "true")
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.reinstall_client"),
            {"target_host": "windows-01", "allowed_hosts": ["windows-01"]},
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "not_ready"
    assert any("teams.clear_cache" in reason for reason in result["blocking_reasons"])
    assert any("issue persists" in reason for reason in result["blocking_reasons"])


def test_teams_reinstall_precondition_ready_with_separate_approval_metadata(monkeypatch):
    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("TEAMS_REINSTALL_ENABLED", "true")
    result = json.loads(
        _precondition_checker_tool(
            _action_json("teams.reinstall_client"),
            {
                "target_host": "windows-01",
                "allowed_hosts": ["windows-01"],
                "actions_attempted": ["teams.clear_cache"],
                "issue_persists": True,
            },
            "teams_freezing",
        )
    )
    assert result["precondition_status"] == "ready"
    assert result["requires_approval"] is True


@pytest.mark.parametrize(
    ("action_id", "method_name", "expected_transport"),
    [
        ("teams.collect_client_diagnostics", "collect_teams_diagnostics", "mini_agent_file_queue"),
        ("teams.clear_cache", "clear_teams_cache", "mini_agent_file_queue"),
        ("teams.reinstall_client", "reinstall_teams_client", "direct_admin_winrm"),
        ("teams.verify_client_health", "verify_teams_client_health", "mini_agent_file_queue"),
    ],
)
def test_action_execution_dispatches_teams_actions(monkeypatch, action_id, method_name, expected_transport):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    called = {"host": None}

    def _fake_method(target_host):
        called["host"] = target_host
        return {
            "ok": True,
            "action": action_id,
            "summary": "Teams endpoint operation completed.",
            "details": {"action_success": True},
            "evidence": [],
            "recommendations": [],
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, method_name, _fake_method)
    result = json.loads(
        _action_execution_tool(
            _action_json(action_id),
            {"target_host": "windows-01", "allowed_hosts": ["windows-01"]},
        )
    )
    assert result["status"] == "success"
    assert result["action_id"] == action_id
    assert result["integration_target"] == "windows_endpoint_adapter"
    assert result["execution_type"] == "winrm_ps"
    assert result["execution_transport"] == expected_transport
    assert called["host"] == "windows-01"


def test_action_execution_does_not_convert_teams_adapter_failure_to_success(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    monkeypatch.setattr(
        endpoint_module.windows_endpoint_adapter,
        "reinstall_teams_client",
        lambda target_host: {
            "ok": False,
            "action": "teams.reinstall_client",
            "summary": "Teams install failed.",
            "details": {"action_success": False, "error_code": "teams_install_failed"},
            "target_host": target_host,
            "mode": "winrm",
        },
    )
    result = json.loads(
        _action_execution_tool(
            _action_json("teams.reinstall_client"),
            {"target_host": "windows-01", "allowed_hosts": ["windows-01"]},
        )
    )
    assert result["status"] == "failure"
    assert result["result_code"] == "execution_failed"
    assert result["details"]["details"]["details"]["error_code"] == "teams_install_failed"


def test_action_execution_rejects_unregistered_teams_target(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    called = {"value": False}

    def _unexpected_call(target_host):
        called["value"] = True
        return {"ok": True}

    monkeypatch.setattr(
        endpoint_module.windows_endpoint_adapter,
        "collect_teams_diagnostics",
        _unexpected_call,
    )
    result = json.loads(
        _action_execution_tool(
            _action_json("teams.collect_client_diagnostics"),
            {"target_host": "unknown-host", "allowed_hosts": ["windows-01"]},
        )
    )
    assert result["status"] == "failure"
    assert called["value"] is False
    assert (
        result["details"]["details"]["details"]["error_code"]
        == "teams_target_host_not_resolved"
    )


@pytest.mark.parametrize(
    "context",
    [
        {"target_host": "windows-01", "allowed_hosts": []},
        {"allowed_hosts": []},
        {
            "target_host": "windows-01",
            "allowed_hosts": ["windows-01"],
            "allowed_hosts_source": "endpoint_config_fallback",
        },
    ],
)
def test_action_execution_rejects_teams_target_without_registered_evidence(monkeypatch, context):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "windows-01")
    called = {"value": False}

    def _unexpected_call(target_host):
        called["value"] = True
        return {"ok": True}

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "collect_teams_diagnostics", _unexpected_call)
    result = json.loads(
        _action_execution_tool(
            _action_json("teams.collect_client_diagnostics"),
            context,
        )
    )
    assert result["status"] == "failure"
    assert called["value"] is False


def test_onedrive_configured_demo_host_behavior_is_unchanged(monkeypatch):
    import collab_chat.integrations.windows_endpoint_adapter as endpoint_module

    _configure_teams_mini_agent(monkeypatch)
    monkeypatch.setenv("ENDPOINT_WINRM_HOST", "demo-win-host")
    precondition = json.loads(
        _precondition_checker_tool(
            _action_json("onedrive.collect_local_sync_diagnostics"),
            {},
            "files_not_syncing",
        )
    )
    assert precondition["precondition_status"] == "ready"

    called = {"host": None}

    def _fake_run(adapter_action, mini_action, target_host, params=None, mutating=False):
        called["host"] = target_host
        return {
            "ok": True,
            "action": adapter_action,
            "summary": "OneDrive diagnostics collected.",
            "details": {"action_success": True},
            "target_host": target_host,
            "mode": "winrm",
        }

    monkeypatch.setattr(endpoint_module.windows_endpoint_adapter, "_run_via_mini_agent", _fake_run)
    execution = json.loads(
        _action_execution_tool(
            _action_json("onedrive.collect_local_sync_diagnostics"),
            {},
        )
    )
    assert execution["status"] == "success"
    assert called["host"] == "demo-win-host"


def test_verification_teams_diagnostics_is_diagnosed():
    result = json.loads(
        _verification_tool(
            _action_json("teams.collect_client_diagnostics"),
            json.dumps(
                {
                    "status": "success",
                    "details": {
                        "details": {
                            "details": {
                                "new_teams_package_present": True,
                                "teams_running": True,
                                "cache_path_exists": True,
                                "cache_item_count": 12,
                            }
                        }
                    },
                }
            ),
        )
    )
    assert result["verification_status"] == "diagnosed"
    assert result["likely_resolved"] is False


def test_verification_teams_cache_cleanup_never_marks_resolved():
    result = json.loads(
        _verification_tool(
            _action_json("teams.clear_cache"),
            json.dumps(
                {
                    "status": "success",
                    "details": {
                        "details": {
                            "details": {
                                "action_success": True,
                                "cache_path_exists": True,
                                "cache_path_approved": True,
                                "items_before": 18,
                                "items_after": 0,
                            }
                        }
                    },
                }
            ),
        )
    )
    assert result["verification_status"] == "improved"
    assert result["likely_resolved"] is False
    assert "working normally" in result["follow_up_prompt"]


def test_verification_teams_reinstall_success_needs_confirmation():
    result = json.loads(
        _verification_tool(
            _action_json("teams.reinstall_client"),
            json.dumps(
                {
                    "status": "success",
                    "details": {
                        "details": {
                            "details": {
                                "action_success": True,
                                "install_exit_code": 0,
                                "new_teams_package_present": True,
                            }
                        }
                    },
                }
            ),
        )
    )
    assert result["verification_status"] == "needs_confirmation"
    assert result["likely_resolved"] is True


def test_verification_teams_reinstall_failure_uses_existing_itsm_fallback(monkeypatch):
    import importlib

    verification_module = importlib.import_module("collab_chat.tools.verification_tool")

    monkeypatch.setattr(
        verification_module,
        "_create_itsm_fallback_ticket",
        lambda *args, **kwargs: {
            "success": True,
            "integration": "servicenow_itsm",
            "data": {"number": "INC0099999"},
            "error": None,
        },
    )
    result = json.loads(
        verification_module._verification_tool(
            _action_json("teams.reinstall_client"),
            json.dumps(
                {
                    "status": "failure",
                    "details": {
                        "details": {
                            "target_host": "windows-01",
                            "details": {"error_code": "teams_install_failed"},
                        }
                    },
                }
            ),
        )
    )
    assert result["verification_status"] == "not_resolved"
    assert result["escalation_summary"]["itsm_ticket"]["data"]["number"] == "INC0099999"


def test_verification_teams_unhealthy_is_not_resolved():
    result = json.loads(
        _verification_tool(
            _action_json("teams.verify_client_health"),
            json.dumps(
                {
                    "status": "success",
                    "details": {
                        "details": {
                            "details": {
                                "teams_health_verdict": "unhealthy",
                                "new_teams_package_present": False,
                                "teams_launchable": False,
                            }
                        }
                    },
                }
            ),
        )
    )
    assert result["verification_status"] == "not_resolved"
    assert result["likely_resolved"] is False


def test_agent_root_export_is_unchanged():
    from collab_chat.agent import collab_chat, root_agent

    assert root_agent is collab_chat
    assert root_agent.name == "collab_chat"
