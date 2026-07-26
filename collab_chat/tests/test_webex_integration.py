import json
import os

from collab_chat.action_registry.registry_loader import registry
from collab_chat.planner.action_selector import _action_selector
from collab_chat.tools.sop_tools import _sop_retriever
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.verification_tool import _verification_tool


def _load_webex_knowledge():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "..", "knowledge", "products", "webex.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_webex_knowledge_is_available_for_sop_retrieval():
    knowledge = _load_webex_knowledge()
    assert knowledge["product"] == "Webex"
    assert "webex_host_access_issue" in knowledge["issue_types"]
    assert "Slack-Webex Integration" in knowledge["supported_flow_groups"]

    sop = json.loads(_sop_retriever("Webex", "webex_host_access_issue"))
    assert sop["product"] == "Webex"
    assert "webex_host_access_issue" in sop["issue_types"]


def test_webex_action_registry_loading_and_metadata():
    expected_actions = [
        "webex.lookup_user_by_email",
        "webex.check_host_entitlement",
        "webex.diagnose_host_access_issue",
        "webex.check_outlook_calendar_context",
        "webex.diagnose_outlook_calendar_integration",
        "webex.lookup_recording_status",
        "webex.diagnose_recording_issue",
        "webex.diagnose_slack_webex_integration",
        "webex.validate_identity_alignment",
        "webex.diagnose_provisioning_delay",
        "webex.provide_audio_video_guidance",
        "webex.check_personal_room_details",
        "webex.check_webinar_entitlement",
        "webex.collect_escalation_artifacts",
        "webex.route_admin_escalation_guidance",
    ]
    allowed_exec_types = {"webex_api", "graph_api", "hybrid", "guided_manual"}

    for action_id in expected_actions:
        action = registry.get_action(action_id)
        assert action is not None, f"Missing Webex action: {action_id}"
        assert action.product == "Webex"
        assert action.execution_type in allowed_exec_types
        assert action.integration_target
        assert action.future_automation_requirements or action.notes_for_future_real_integration


def test_action_selector_can_distinguish_webex_flows():
    host = json.loads(
        _action_selector(
            "Webex",
            "webex_host_access_issue",
            "webex.diagnose_host_access_issue",
        )
    )
    assert host["status"] == "success"
    assert host["selected_action"]["flow_group"] == "Access & Entitlement"

    calendar = json.loads(
        _action_selector(
            "Webex",
            "webex_outlook_calendar_integration_failure",
            "webex.diagnose_outlook_calendar_integration",
        )
    )
    assert calendar["status"] == "success"
    assert calendar["selected_action"]["flow_group"] == "Calendar & Scheduling Integration"

    recording = json.loads(
        _action_selector(
            "Webex",
            "webex_recording_query_or_failure",
            "webex.diagnose_recording_issue",
        )
    )
    assert recording["status"] == "success"
    assert recording["selected_action"]["flow_group"] == "Recording & Webinar Support"

    slack = json.loads(
        _action_selector(
            "Webex",
            "webex_slack_integration_issue",
            "webex.diagnose_slack_webex_integration",
        )
    )
    assert slack["status"] == "success"
    assert slack["selected_action"]["flow_group"] == "Slack-Webex Integration"


def test_precondition_webex_lookup_requires_identity():
    action = registry.get_action("webex.lookup_user_by_email")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=[],
            issue_type="webex_host_access_issue",
        )
    )
    assert result["action_allowed"] is False
    assert "target_email" in result["missing_inputs"]


def test_precondition_webex_recording_requires_host_or_meeting():
    action = registry.get_action("webex.lookup_recording_status")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=[],
            issue_type="webex_recording_query_or_failure",
        )
    )
    assert result["action_allowed"] is False
    assert any("Recording diagnostics require" in reason for reason in result["blocking_reasons"])


def test_webex_adapter_result_shape_mock_mode():
    from collab_chat.integrations.webex_adapter import WebexAdapter

    adapter = WebexAdapter()
    adapter.integration_mode = "mock"
    result = adapter.auth_test()
    assert set(result.keys()) == {"success", "http_status", "integration", "data", "error"}
    assert result["integration"] == "webex_api"
    assert result["success"] is True


def test_execution_webex_lookup_mock_mode():
    action = registry.get_action("webex.lookup_user_by_email")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"target_email": "host.user@company.com"},
        )
    )
    assert result["status"] == "success"
    assert result["execution_type"] == "webex_api"
    assert result["integration_target"] == "webex_api"
    assert result["execution_classification"] == "webex_api_executable"
    assert result["details"]["details"]["user_found"] is True


def test_execution_webex_hybrid_outlook_case(monkeypatch):
    from collab_chat.integrations import microsoft_graph_adapter as graph_module
    from collab_chat.integrations import webex_adapter as webex_module

    def fake_graph_me():
        return {
            "success": True,
            "http_status": 200,
            "integration": "microsoft_graph",
            "data": {"mail": "user@company.com", "userPrincipalName": "user@company.com"},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "webex_api",
            "data": {
                "found": True,
                "user": {"id": "p1", "emails": [email], "status": "active"},
                "diagnosis_code": "webex_user_found",
            },
            "error": None,
        }

    monkeypatch.setattr(graph_module.ms_graph_adapter, "get_me", fake_graph_me)
    monkeypatch.setattr(webex_module.webex_adapter, "lookup_user_by_email", fake_lookup)

    action = registry.get_action("webex.diagnose_outlook_calendar_integration")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {
                "target_email": "user@company.com",
                "organizer_email": "different.organizer@company.com",
            },
        )
    )
    assert result["status"] == "success"
    assert result["execution_type"] == "hybrid"
    assert result["integration_target"] == "webex_api+microsoft_graph"
    assert result["details"]["details"]["diagnosis_code"] == "organizer_mailbox_mismatch"
    assert result["details"]["details"]["requires_admin_action"] is True


def test_execution_webex_slack_hybrid_case(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module
    from collab_chat.integrations import webex_adapter as webex_module

    def fake_auth():
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"ok": True},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U1", "profile": {"email": email}}},
            "error": None,
        }

    def fake_diag(**kwargs):
        return {
            "success": True,
            "http_status": 200,
            "integration": "webex_api",
            "data": {
                "diagnosis_code": "likely_slack_side_or_channel_scope_issue",
                "workspace_name": kwargs.get("workspace_name"),
                "channel_name": kwargs.get("channel_name"),
            },
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "auth_test", fake_auth)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(webex_module.webex_adapter, "diagnose_slack_integration", fake_diag)

    action = registry.get_action("webex.diagnose_slack_webex_integration")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {
                "target_email": "user@company.com",
                "workspace_name": "proj-ws",
                "channel_name": "project-channel",
            },
        )
    )
    assert result["status"] == "success"
    assert result["execution_type"] == "hybrid"
    assert result["integration_target"] == "slack_api+webex_api"
    assert result["details"]["details"]["diagnosis_code"] == "slack_channel_or_scope_issue"


def test_verification_webex_nuanced_statuses():
    provisioning_action = registry.get_action("webex.diagnose_provisioning_delay")
    provisioning_exec = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "target_email": "user@company.com",
                    "diagnosis_code": "provisioning_delay_or_missing_account",
                    "requires_admin_action": True,
                }
            },
        }
    )
    provisioning_ver = json.loads(
        _verification_tool(
            json.dumps({"selected_action": provisioning_action.model_dump()}),
            provisioning_exec,
        )
    )
    assert provisioning_ver["verification_status"] == "escalate"

    guidance_action = registry.get_action("webex.provide_audio_video_guidance")
    guidance_exec = json.dumps(
        {
            "status": "simulated_success",
            "details": {"details": {"diagnosis_code": "guided_media_troubleshooting_routed"}},
        }
    )
    guidance_ver = json.loads(
        _verification_tool(
            json.dumps({"selected_action": guidance_action.model_dump()}),
            guidance_exec,
        )
    )
    assert guidance_ver["verification_status"] == "routed"
    assert guidance_ver["likely_resolved"] is False


def test_basic_e2e_webex_host_diagnosis_flow(monkeypatch):
    from collab_chat.integrations import webex_adapter as webex_module

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "webex_api",
            "data": {
                "found": True,
                "user": {"id": "p2", "emails": [email], "status": "active"},
                "diagnosis_code": "webex_user_found",
            },
            "error": None,
        }

    def fake_entitlement(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "webex_api",
            "data": {
                "found": True,
                "host_entitled": True,
                "confidence": "high",
                "diagnosis_code": "host_entitlement_present",
                "user": {"id": "p2", "emails": [email], "status": "active"},
            },
            "error": None,
        }

    monkeypatch.setattr(webex_module.webex_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(webex_module.webex_adapter, "check_host_entitlement", fake_entitlement)

    action = registry.get_action("webex.diagnose_host_access_issue")
    pre = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["target_email"],
            issue_type="webex_host_access_issue",
        )
    )
    assert pre["precondition_status"] == "ready"

    exec_result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {
                "target_email": "host.user@company.com",
                "organizer_email": "host.user@company.com",
            },
        )
    )
    assert exec_result["status"] == "success"
    assert exec_result["details"]["details"]["diagnosis_code"] == "host_entitlement_present_or_client_side_issue"

    verify = json.loads(
        _verification_tool(
            json.dumps({"selected_action": action.model_dump()}),
            json.dumps(exec_result),
        )
    )
    assert verify["verification_status"] == "needs_confirmation"
