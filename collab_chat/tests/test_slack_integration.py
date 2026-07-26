import json
import os

from collab_chat.action_registry.registry_loader import registry
from collab_chat.planner.action_selector import _action_selector
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.slack_channel_demo_flow import _slack_channel_demo_flow
from collab_chat.tools.slack_channel_access_demo_flow import _slack_channel_access_demo_flow
from collab_chat.tools.slack_provisioning_demo_flow import _slack_provisioning_demo_flow
from collab_chat.tools.verification_tool import _verification_tool


def _load_slack_knowledge():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "..", "knowledge", "products", "slack.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_slack_flow_group_coverage_in_knowledge_and_registry():
    knowledge = _load_slack_knowledge()
    expected_flow_groups = {
        "User Access & Provisioning",
        "Channel Management",
        "Workflow Builder Access & Automation",
    }

    assert expected_flow_groups.issubset(set(knowledge.get("supported_flow_groups", [])))

    slack_actions = registry.get_actions_by_product("Slack")
    registry_flow_groups = {a.flow_group for a in slack_actions if a.flow_group}
    assert expected_flow_groups.issubset(registry_flow_groups)


def test_slack_action_metadata_is_consistent_and_explicit():
    allowed_exec_types = {"slack_api", "entra_graph", "guided_manual", "hybrid"}
    slack_actions = registry.get_actions_by_product("Slack")
    assert slack_actions, "No Slack actions loaded."

    for action in slack_actions:
        assert action.execution_type in allowed_exec_types, (
            f"{action.action_id} has unsupported execution_type={action.execution_type}"
        )
        assert action.integration_target, f"{action.action_id} is missing integration_target"
        assert (
            action.future_automation_requirements or action.notes_for_future_real_integration
        ), f"{action.action_id} is missing future enterprise metadata"

        if action.execution_type == "slack_api":
            assert "slack_api" in action.integration_target
        elif action.execution_type == "entra_graph":
            assert "entra_id" in action.integration_target
        elif action.execution_type == "guided_manual":
            assert (
                "manual_provisioning_workflow" in action.integration_target
                or "slack_workflow_guidance" in action.integration_target
            )
        elif action.execution_type == "hybrid":
            assert (
                "+" in action.integration_target
                or action.integration_target in {"slack_workflow_guidance", "entra_id"}
            )


def test_slack_action_registry_loading():
    expected_actions = [
        "slack.validate_entra_group_membership",
        "slack.check_entra_user_enabled",
        "slack.validate_entra_email_alignment",
        "slack.lookup_slack_user_by_email",
        "slack.check_slack_user_active_state",
        "slack.diagnose_slack_provisioning_issue",
        "slack.route_provisioning_correction_guidance",
        "slack.check_channel_name_availability",
        "slack.create_public_channel",
        "slack.create_private_channel",
        "slack.invite_creator_to_channel",
        "slack.get_channel_details",
        "slack.route_channel_name_conflict_guidance",
        "slack.diagnose_workflow_builder_access",
        "slack.provide_workflow_builder_navigation_guidance",
        "slack.provide_workflow_creation_guidance",
        "slack.route_workflow_access_wait_guidance",
    ]
    for action_id in expected_actions:
        action = registry.get_action(action_id)
        assert action is not None, f"Missing action: {action_id}"
        assert action.product == "Slack"


def test_planner_selector_slack_provisioning_channel_workflow():
    provisioning = json.loads(
        _action_selector(
            "Slack",
            "slack_provisioning_access",
            "slack.diagnose_slack_provisioning_issue",
        )
    )
    assert provisioning["status"] == "success"
    assert provisioning["selected_action"]["action_id"] == "slack.diagnose_slack_provisioning_issue"
    assert provisioning["selected_action"]["flow_group"] == "User Access & Provisioning"

    channel = json.loads(
        _action_selector(
            "Slack",
            "slack_channel_create_public",
            "slack.create_public_channel",
        )
    )
    assert channel["status"] == "success"
    assert "slack_channel_create_public" in channel["selected_action"]["issue_types"]
    assert channel["selected_action"]["flow_group"] == "Channel Management"

    workflow = json.loads(
        _action_selector(
            "Slack",
            "slack_workflow_builder_access_delay",
            "slack.diagnose_workflow_builder_access",
        )
    )
    assert workflow["status"] == "success"
    assert "slack_workflow_builder_access_delay" in workflow["selected_action"]["issue_types"]
    assert workflow["selected_action"]["flow_group"] == "Workflow Builder Access & Automation"


def test_action_selector_requires_recommended_action_for_ambiguous_issue():
    result = json.loads(_action_selector("Slack", "slack_provisioning_access"))
    assert result["status"] == "ambiguous_action_match"
    assert "candidate_action_ids" in result


def test_execution_routes_slack_and_entra_actions_via_adapters(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module
    from collab_chat.integrations import entra_adapter as entra_module

    slack_called = {"check_channel_exists": False}
    entra_called = {"check_user_enabled": False}

    def fake_exists(channel_name):
        slack_called["check_channel_exists"] = True
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_enabled(identifier):
        entra_called["check_user_enabled"] = True
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "u1", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)

    slack_action = registry.get_action("slack.check_channel_name_availability")
    slack_result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": slack_action.model_dump()}),
            {"channel_name": "proj-alpha"},
        )
    )
    assert slack_called["check_channel_exists"] is True
    assert slack_result["execution_type"] == "slack_api"

    entra_action = registry.get_action("slack.check_entra_user_enabled")
    entra_result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": entra_action.model_dump()}),
            {"target_email": "person@example.com"},
        )
    )
    assert entra_called["check_user_enabled"] is True
    assert entra_result["execution_type"] == "entra_graph"


def test_precondition_slack_requires_email_for_lookup():
    action = registry.get_action("slack.lookup_slack_user_by_email")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=[],
            issue_type="slack_provisioning_access",
        )
    )
    assert result["action_allowed"] is False
    assert "target_email" in result["missing_inputs"]


def test_precondition_slack_invite_requires_channel_and_creator():
    action = registry.get_action("slack.invite_creator_to_channel")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["channel_id"],
            issue_type="slack_channel_create_public",
        )
    )
    assert result["action_allowed"] is False
    assert "creator_email" in result["missing_inputs"]


def test_execution_slack_invite_creator_unresolved_prompts_for_target(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_lookup(email):
        return {
            "success": False,
            "http_status": 404,
            "integration": "slack_api",
            "data": None,
            "error": "users_not_found",
        }

    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    action = registry.get_action("slack.invite_creator_to_channel")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"channel_id": "C123", "creator_email": "missing@example.com"},
        )
    )

    assert result["status"] == "failure"
    assert "whom do you want me to add" in (result["next_question"] or "").lower()
    assert "whom do you want me to add" in str(result["user_message"]).lower()


def test_slack_adapter_result_shape_missing_token(monkeypatch):
    from collab_chat.integrations.slack_adapter import SlackAdapter

    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("SLACK_USER_TOKEN", raising=False)

    adapter = SlackAdapter()
    adapter.bot_token = ""
    adapter.user_token = ""

    result = adapter.auth_test()
    assert set(result.keys()) == {"success", "http_status", "integration", "data", "error"}
    assert result["integration"] == "slack_api"
    assert result["success"] is False


def test_entra_adapter_result_shape_missing_credentials(monkeypatch):
    from collab_chat.integrations.entra_adapter import EntraAdapter

    monkeypatch.setenv("ENTRA_AUTH_MODE", "delegated")
    monkeypatch.delenv("ENTRA_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MS_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("ENTRA_TENANT_ID", raising=False)
    monkeypatch.delenv("ENTRA_CLIENT_ID", raising=False)
    monkeypatch.delenv("ENTRA_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("AAD_TENANT_ID", raising=False)
    monkeypatch.delenv("AAD_CLIENT_ID", raising=False)
    monkeypatch.delenv("AAD_CLIENT_SECRET", raising=False)

    adapter = EntraAdapter()
    adapter.access_token = ""
    adapter.tenant_id = ""
    adapter.client_id = ""
    adapter.client_secret = ""
    result = adapter.get_user_by_email("person@example.com")
    assert set(result.keys()) == {"success", "http_status", "integration", "data", "error"}
    assert result["integration"] == "entra_id"
    assert result["success"] is False


def test_execution_result_shape_slack_api_action(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)

    action = registry.get_action("slack.check_channel_name_availability")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"channel_name": "proj-alpha"},
        )
    )

    assert result["status"] == "success"
    assert result["integration_target"] == "slack_api"
    assert result["execution_type"] == "slack_api"


def test_execution_result_shape_entra_action(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "u1", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)

    action = registry.get_action("slack.validate_entra_group_membership")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"target_email": "person@example.com", "expected_entra_group_name": "GD-ADS-AXP-SLACK-WORKSPACENAME"},
        )
    )

    assert result["status"] == "success"
    assert result["integration_target"] == "entra_id"


def test_execution_result_shape_guided_manual_workflow_action():
    action = registry.get_action("slack.provide_workflow_builder_navigation_guidance")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"target_email": "person@example.com"},
        )
    )

    assert result["status"] == "simulated_success"
    assert result["simulated"] is True
    assert result["execution_type"] == "guided_manual"
    assert result["execution_classification"] == "guided_manual"
    assert result["integration_target"] == "slack_workflow_guidance"


def test_execution_response_exposes_slack_execution_aware_fields(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)

    action = registry.get_action("slack.check_channel_name_availability")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"channel_name": "proj-alpha"},
        )
    )

    expected_fields = {
        "flow_group",
        "product",
        "issue_type",
        "next_question",
        "selected_action",
        "action_result",
        "verification_result",
        "escalation_summary",
        "resolution_state",
        "integration_target",
        "execution_type",
        "execution_classification",
        "future_automation_requirements",
        "notes_for_future_real_integration",
    }
    assert expected_fields.issubset(set(result.keys()))
    assert result["selected_action"]["action_id"] == "slack.check_channel_name_availability"
    assert result["future_automation_requirements"]
    assert result["notes_for_future_real_integration"]


def test_verification_channel_creation_provisioning_workflow():
    channel_action = registry.get_action("slack.create_public_channel")
    channel_exec = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "channel_created": True,
                    "channel_id": "C123",
                    "channel_name": "proj-alpha",
                }
            },
        }
    )
    channel_ver = json.loads(_verification_tool(json.dumps({"selected_action": channel_action.model_dump()}), channel_exec))
    assert channel_ver["verification_status"] == "created"

    prov_action = registry.get_action("slack.diagnose_slack_provisioning_issue")
    prov_exec = json.dumps(
        {
            "status": "success",
            "details": {
                "details": {
                    "diagnosis_code": "missing_entra_group_membership",
                    "requires_admin_action": True,
                    "target_email": "person@example.com",
                }
            },
        }
    )
    prov_ver = json.loads(_verification_tool(json.dumps({"selected_action": prov_action.model_dump()}), prov_exec))
    assert prov_ver["verification_status"] == "escalate"

    wf_action = registry.get_action("slack.provide_workflow_builder_navigation_guidance")
    wf_exec = json.dumps(
        {
            "status": "simulated_success",
            "details": {
                "details": {
                    "diagnosis_code": "workflow_navigation_guidance_needed",
                    "target_email": "person@example.com",
                }
            },
        }
    )
    wf_ver = json.loads(_verification_tool(json.dumps({"selected_action": wf_action.model_dump()}), wf_exec))
    assert wf_ver["verification_status"] == "routed"


def test_basic_e2e_slack_channel_management_flow(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": "C111", "name": channel_name, "is_private": is_private}},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)

    action = registry.get_action("slack.create_public_channel")
    pre = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["channel_name"],
            issue_type="slack_channel_create_public",
        )
    )
    assert pre["precondition_status"] == "ready"

    exec_result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"channel_name": "proj-alpha"},
        )
    )
    assert exec_result["status"] == "success"

    verify = json.loads(_verification_tool(json.dumps({"selected_action": action.model_dump()}), json.dumps(exec_result)))
    assert verify["verification_status"] == "created"


def test_basic_e2e_slack_provisioning_diagnosis_flow(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module
    from collab_chat.integrations import entra_adapter as entra_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "u1", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": False, "matched_group": None},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {
                "user": {
                    "id": "U22",
                    "deleted": False,
                    "profile": {"email": email},
                },
                "found": True
            },
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    action = registry.get_action("slack.diagnose_slack_provisioning_issue")
    pre = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["target_email", "expected_entra_group_name"],
            issue_type="slack_provisioning_access",
        )
    )
    assert pre["precondition_status"] == "ready"

    exec_result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {
                "target_email": "person@example.com",
                "target_upn": "person@example.com",
                "expected_entra_group_name": "GD-ADS-AXP-SLACK-WORKSPACENAME",
            },
        )
    )
    assert exec_result["status"] == "success"

    verify = json.loads(_verification_tool(json.dumps({"selected_action": action.model_dump()}), json.dumps(exec_result)))
    assert verify["verification_status"] == "escalate"


def test_slack_channel_demo_flow_available_create_details_verified_success(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": "CDEMO1", "name": channel_name, "is_private": is_private}},
            "error": None,
        }

    def fake_info(channel_id):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id, "name": "project-alpha", "is_private": False}},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)
    monkeypatch.setattr(slack_module.slack_adapter, "get_channel_info", fake_info)

    result = json.loads(
        _slack_channel_demo_flow(
            user_text="Create a public Slack channel called project-alpha",
        )
    )

    assert result["status"] == "success"
    assert result["result"]["channel_created"] is True
    assert result["result"]["channel_name"] == "project-alpha"
    assert result["result"]["channel_id"] == "CDEMO1"
    assert result["result"]["visibility"] == "public"
    assert result["result"]["channel_details"]["id"] == "CDEMO1"
    assert result["result"]["invite_status"] == "skipped"
    assert result["result"]["offer_add_requester"] is True
    assert "do you want me to add you" in (result["next_question"] or "").lower()
    assert result["verification_result"]["verification_status"] in {"created", "diagnosed", "needs_confirmation"}


def test_slack_channel_demo_flow_conflict_no_create_attempt(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    create_attempts = {"count": 0}

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": True, "channel": {"id": "CEXIST", "name": channel_name, "is_private": False}},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        create_attempts["count"] += 1
        return {
            "success": False,
            "http_status": 409,
            "integration": "slack_api",
            "data": None,
            "error": "name_taken",
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)

    result = json.loads(
        _slack_channel_demo_flow(
            user_text="Create a Slack channel called incident-bridge",
        )
    )

    assert result["status"] == "conflict"
    assert result["result"]["channel_name_available"] is False
    assert result["result"]["channel_created"] is False
    assert result["result"]["existing_channel"]["id"] == "CEXIST"
    assert create_attempts["count"] == 0


def test_execution_create_channel_prompts_for_manager_when_creator_missing(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": "CNEW1", "name": channel_name, "is_private": is_private}},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)

    action = registry.get_action("slack.create_public_channel")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"channel_name": "demo-test"},
        )
    )

    assert result["status"] == "success"
    assert "whom do you want me to add as channel manager" in (result["next_question"] or "").lower()
    assert "whom do you want me to add as channel manager" in str(result["user_message"]).lower()


def test_slack_channel_demo_flow_creator_invite_path(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    invite_calls = {"count": 0}

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": "CINV1", "name": channel_name, "is_private": True}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U111", "profile": {"email": email}}, "found": True},
            "error": None,
        }

    def fake_invite(channel_id, user_id):
        invite_calls["count"] += 1
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id}},
            "error": None,
        }

    def fake_info(channel_id):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id, "name": "finance-warroom", "is_private": True}},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(slack_module.slack_adapter, "invite_user_to_channel", fake_invite)
    monkeypatch.setattr(slack_module.slack_adapter, "get_channel_info", fake_info)

    result = json.loads(
        _slack_channel_demo_flow(
            user_text="Create a private Slack channel called finance-warroom and add me to it",
            creator_email="owner@example.com",
        )
    )

    assert result["status"] == "success"
    assert result["result"]["channel_created"] is True
    assert result["result"]["channel_id"] == "CINV1"
    assert result["result"]["visibility"] == "private"
    assert result["result"]["invite_status"] == "invited"
    assert result["result"]["offer_add_requester"] is False
    assert result["next_question"] is None
    assert invite_calls["count"] == 1


def test_slack_channel_demo_flow_invite_failure_prompts_for_manager(monkeypatch):
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": False, "channel": None},
            "error": None,
        }

    def fake_create(channel_name, is_private):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": "CINV2", "name": channel_name, "is_private": False}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": False,
            "http_status": 404,
            "integration": "slack_api",
            "data": None,
            "error": "users_not_found",
        }

    def fake_info(channel_id):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id, "name": "demo-test", "is_private": False}},
            "error": None,
        }

    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "create_channel", fake_create)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(slack_module.slack_adapter, "get_channel_info", fake_info)

    result = json.loads(
        _slack_channel_demo_flow(
            user_text="Create a public Slack channel called demo-test and add owner@example.com",
            creator_email="owner@example.com",
        )
    )

    assert result["status"] == "success"
    assert result["result"]["invite_status"] == "failed"
    assert result["result"]["needs_manager_email"] is True
    assert "whom do you want me to add as channel manager" in (result["next_question"] or "").lower()


def test_slack_provisioning_demo_flow_missing_entra_group_membership(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "U-ENTRA-1", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": False, "matched_group": None},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-SLACK-1", "deleted": False, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_provisioning_demo_flow(
            target_email="person@example.com",
            expected_entra_group_name="GD-ADS-AXP-SLACK-WORKSPACENAME",
            enforce_admin_auth=False,
        )
    )

    assert result["status"] == "success"
    assert result["diagnosis_code"] == "missing_entra_group_membership"
    assert result["requires_admin_action"] is True
    assert result["correction_guidance"] is not None
    assert result["final_resolution_state"] == "routed_for_correction"


def test_slack_provisioning_demo_flow_slack_user_missing(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "U-ENTRA-2", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": None, "found": False},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_provisioning_demo_flow(
            target_email="person@example.com",
            expected_entra_group_name="GD-ADS-AXP-SLACK-WORKSPACENAME",
            enforce_admin_auth=False,
        )
    )

    assert result["status"] == "success"
    assert result["diagnosis_code"] == "slack_user_missing"
    assert result["requires_admin_action"] is True
    assert result["correction_guidance"] is not None


def test_slack_provisioning_demo_flow_email_mismatch(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "U-ENTRA-3", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-SLACK-3", "deleted": False, "profile": {"email": "other@example.com"}}, "found": True},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_provisioning_demo_flow(
            target_email="person@example.com",
            expected_entra_group_name="GD-ADS-AXP-SLACK-WORKSPACENAME",
            enforce_admin_auth=False,
        )
    )

    assert result["status"] == "success"
    assert result["diagnosis_code"] == "email_mismatch_blocking_provisioning"
    assert result["email_mismatch"] is True
    assert result["requires_admin_action"] is True


def test_slack_provisioning_demo_flow_provisioning_looks_ok(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "U-ENTRA-4", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-SLACK-4", "deleted": False, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_provisioning_demo_flow(
            target_email="person@example.com",
            expected_entra_group_name="GD-ADS-AXP-SLACK-WORKSPACENAME",
            workspace_name="demo-workspace",
            enforce_admin_auth=False,
        )
    )

    assert result["status"] == "success"
    assert result["diagnosis_code"] == "provisioning_looks_ok"
    assert result["requires_admin_action"] is False
    assert result["correction_guidance"] is None
    assert result["final_resolution_state"] == "likely_resolved"


def test_slack_provisioning_demo_flow_adds_correction_guidance_when_admin_needed(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "U-ENTRA-5", "mail": "person@example.com", "userPrincipalName": "person@example.com"},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-SLACK-5", "deleted": True, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_provisioning_demo_flow(
            target_email="person@example.com",
            expected_entra_group_name="GD-ADS-AXP-SLACK-WORKSPACENAME",
            enforce_admin_auth=False,
        )
    )

    assert result["status"] == "success"
    assert result["diagnosis_code"] == "slack_user_deactivated"
    assert result["requires_admin_action"] is True
    assert result["correction_guidance"] is not None
    assert result["correction_guidance"]["steps"]


def test_slack_authorize_requester_admin_execution(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module

    def fake_enabled(identifier):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": "REQ-1", "mail": identifier, "userPrincipalName": identifier},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": True, "matched_group": {"displayName": group_name}},
            "error": None,
        }

    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)

    action = registry.get_action("slack.authorize_requester_admin")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"requester_email": "admin@example.com", "enforce_admin_auth": True},
        )
    )

    assert result["status"] == "success"
    assert result["execution_type"] == "entra_graph"
    assert result["details"]["details"]["authorized"] is True


def test_slack_channel_access_demo_flow_requires_confirmation_for_group_add(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        normalized = (identifier or "").lower()
        user_id = "REQ-1" if "admin" in normalized else "TARGET-1"
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": user_id, "mail": identifier, "userPrincipalName": identifier},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        is_admin_group = "admin" in (group_name or "").lower()
        if user_id == "REQ-1":
            is_member = is_admin_group
        else:
            is_member = False
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": is_member, "matched_group": {"displayName": group_name} if is_member else None},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-TARGET-1", "deleted": False, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    monkeypatch.setenv("SLACK_ENFORCE_ADMIN_GROUP_AUTH", "true")
    monkeypatch.setenv("SLACK_ADMIN_ACCESS_GROUP", "GCP Demo Slack Admin")
    monkeypatch.setenv("SLACK_EXPECTED_ACCESS_GROUP", "GCP Demo Slack Access")
    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)

    result = json.loads(
        _slack_channel_access_demo_flow(
            user_text="John cannot access #all-gcp-demo",
            target_email="john@example.com",
            requester_email="admin@example.com",
            channel_name="all-gcp-demo",
        )
    )

    assert result["status"] == "awaiting_confirmation"
    assert result["diagnosis_code"] == "missing_entra_group_membership"
    assert "Do you want me to add the user to that group now?" in result["next_question"]


def test_slack_channel_access_demo_flow_adds_group_and_invites_user(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    added_calls = {"count": 0}
    invite_calls = {"count": 0}

    def fake_enabled(identifier):
        normalized = (identifier or "").lower()
        user_id = "REQ-1" if "admin" in normalized else "TARGET-1"
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": user_id, "mail": identifier, "userPrincipalName": identifier},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        lower_group = (group_name or "").lower()
        if user_id == "REQ-1":
            is_member = "admin" in lower_group
        else:
            is_member = False
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": is_member, "matched_group": {"displayName": group_name} if is_member else None},
            "error": None,
        }

    def fake_add(user_id, group_name):
        added_calls["count"] += 1
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "group_name": group_name,
                "user_id": user_id,
                "added": True,
                "already_member": False,
            },
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-TARGET-1", "deleted": False, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": True, "channel": {"id": "C-ALL-GCP", "name": channel_name, "is_private": False}},
            "error": None,
        }

    def fake_invite(channel_id, user_id):
        invite_calls["count"] += 1
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id}},
            "error": None,
        }

    def fake_info(channel_id):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id, "name": "all-gcp-demo", "is_private": False}},
            "error": None,
        }

    monkeypatch.setenv("SLACK_ENFORCE_ADMIN_GROUP_AUTH", "true")
    monkeypatch.setenv("SLACK_ADMIN_ACCESS_GROUP", "GCP Demo Slack Admin")
    monkeypatch.setenv("SLACK_EXPECTED_ACCESS_GROUP", "GCP Demo Slack Access")
    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(entra_module.entra_adapter, "add_user_to_group", fake_add)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "invite_user_to_channel", fake_invite)
    monkeypatch.setattr(slack_module.slack_adapter, "get_channel_info", fake_info)

    result = json.loads(
        _slack_channel_access_demo_flow(
            user_text="John cannot access #all-gcp-demo",
            target_email="john@example.com",
            requester_email="admin@example.com",
            channel_name="all-gcp-demo",
            confirm_add_to_group=True,
        )
    )

    assert result["status"] == "success"
    assert result["group_add_performed"] is True
    assert result["invite_status"] in {"invited", "already_in_channel"}
    assert result["invite_delivery_mode"] == "in_app_direct_membership"
    assert result["requires_email_acceptance"] is False
    assert "check their email" not in result["final_user_message"].lower()
    assert "added john@example.com directly" in result["final_user_message"].lower()
    assert result["channel_id"] == "C-ALL-GCP"
    assert added_calls["count"] == 1
    assert invite_calls["count"] == 1


def test_slack_channel_access_demo_flow_already_member_message(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        normalized = (identifier or "").lower()
        user_id = "REQ-1" if "admin" in normalized else "TARGET-1"
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": user_id, "mail": identifier, "userPrincipalName": identifier},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        lower_group = (group_name or "").lower()
        if user_id == "REQ-1":
            is_member = "admin" in lower_group
        else:
            is_member = True
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": is_member, "matched_group": {"displayName": group_name} if is_member else None},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"user": {"id": "U-TARGET-1", "deleted": False, "profile": {"email": email}}, "found": True},
            "error": None,
        }

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": True, "channel": {"id": "C-ALL-GCP", "name": channel_name, "is_private": False}},
            "error": None,
        }

    def fake_invite(channel_id, user_id):
        return {
            "success": False,
            "http_status": 200,
            "integration": "slack_api",
            "data": {},
            "error": "already_in_channel",
        }

    def fake_info(channel_id):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"channel": {"id": channel_id, "name": "all-gcp-demo", "is_private": False}},
            "error": None,
        }

    monkeypatch.setenv("SLACK_ENFORCE_ADMIN_GROUP_AUTH", "true")
    monkeypatch.setenv("SLACK_ADMIN_ACCESS_GROUP", "GCP Demo Slack Admin")
    monkeypatch.setenv("SLACK_EXPECTED_ACCESS_GROUP", "GCP Demo Slack Access")
    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)
    monkeypatch.setattr(slack_module.slack_adapter, "invite_user_to_channel", fake_invite)
    monkeypatch.setattr(slack_module.slack_adapter, "get_channel_info", fake_info)

    result = json.loads(
        _slack_channel_access_demo_flow(
            user_text="John cannot access #all-gcp-demo",
            target_email="john@example.com",
            requester_email="admin@example.com",
            channel_name="all-gcp-demo",
            confirm_add_to_group=False,
        )
    )

    assert result["status"] == "success"
    assert result["invite_status"] == "already_in_channel"
    assert result["requires_email_acceptance"] is False
    assert "already in #all-gcp-demo" in result["final_user_message"].lower()


def test_slack_channel_access_demo_flow_invite_unresolved_prompts_for_whom(monkeypatch):
    from collab_chat.integrations import entra_adapter as entra_module
    from collab_chat.integrations import slack_adapter as slack_module

    def fake_enabled(identifier):
        normalized = (identifier or "").lower()
        user_id = "REQ-1" if "admin" in normalized else "TARGET-1"
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {
                "found": True,
                "enabled": True,
                "user": {"id": user_id, "mail": identifier, "userPrincipalName": identifier},
            },
            "error": None,
        }

    def fake_group(user_id, group_name):
        lower_group = (group_name or "").lower()
        is_member = "admin" in lower_group if user_id == "REQ-1" else True
        return {
            "success": True,
            "http_status": 200,
            "integration": "entra_id",
            "data": {"is_member": is_member, "matched_group": {"displayName": group_name} if is_member else None},
            "error": None,
        }

    def fake_lookup(email):
        return {
            "success": False,
            "http_status": 404,
            "integration": "slack_api",
            "data": None,
            "error": "users_not_found",
        }

    def fake_exists(channel_name):
        return {
            "success": True,
            "http_status": 200,
            "integration": "slack_api",
            "data": {"exists": True, "channel": {"id": "C-ALL-GCP", "name": channel_name, "is_private": False}},
            "error": None,
        }

    monkeypatch.setenv("SLACK_ENFORCE_ADMIN_GROUP_AUTH", "true")
    monkeypatch.setenv("SLACK_ADMIN_ACCESS_GROUP", "GCP Demo Slack Admin")
    monkeypatch.setenv("SLACK_EXPECTED_ACCESS_GROUP", "GCP Demo Slack Access")
    monkeypatch.setattr(entra_module.entra_adapter, "check_user_enabled", fake_enabled)
    monkeypatch.setattr(entra_module.entra_adapter, "is_user_in_group", fake_group)
    monkeypatch.setattr(slack_module.slack_adapter, "lookup_user_by_email", fake_lookup)
    monkeypatch.setattr(slack_module.slack_adapter, "check_channel_exists", fake_exists)

    result = json.loads(
        _slack_channel_access_demo_flow(
            user_text="user cannot access #all-gcp-demo",
            target_email="missing@example.com",
            requester_email="admin@example.com",
            channel_name="all-gcp-demo",
        )
    )

    assert result["status"] == "awaiting_input"
    assert "whom do you want me to add" in (result["next_question"] or "").lower()
