import json
import os
import re
from typing import Any, Dict, Optional

from google.adk.tools import FunctionTool

from collab_chat.action_registry.registry_loader import registry
from collab_chat.config import SLACK_EXPECTED_ACCESS_GROUP
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.verification_tool import _verification_tool


_EMAIL_PATTERN = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_CHANNEL_PATTERN = re.compile(r"#([a-zA-Z0-9._-]+)")


def _selected_action_json(action_id: str) -> str:
    action = registry.get_action(action_id)
    if not action:
        raise ValueError(f"Unknown action id: {action_id}")
    return json.dumps({"selected_action": action.model_dump()})


def _parse_json(raw: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {}


def _execution_payload(execution_result: Dict[str, Any]) -> Dict[str, Any]:
    details = execution_result.get("details")
    if not isinstance(details, dict):
        return {}
    payload = details.get("details")
    if isinstance(payload, dict):
        return payload
    return {}


def _extract_email(text: str) -> str:
    if not text:
        return ""
    match = _EMAIL_PATTERN.search(text)
    return (match.group(1) if match else "").strip().lower()


def _extract_channel_name(text: str) -> str:
    if not text:
        return ""
    tag = _CHANNEL_PATTERN.search(text)
    if tag:
        return tag.group(1).strip().lower()
    named = re.search(r"(?:channel|in)\s+([A-Za-z0-9._-]+)", text, flags=re.IGNORECASE)
    if named:
        return named.group(1).strip().lstrip("#").lower()
    return ""


def _run_step(action_id: str, context: Dict[str, Any], issue_type: str) -> Dict[str, Any]:
    selected_action = _selected_action_json(action_id)
    precondition = _parse_json(
        _precondition_checker_tool(
            selected_action_json=selected_action,
            context_vars=context,
            issue_type=issue_type,
        )
    )

    step: Dict[str, Any] = {
        "action_id": action_id,
        "precondition": precondition,
        "execution": None,
        "verification": None,
    }

    if not precondition.get("action_allowed"):
        return step

    execution = _parse_json(
        _action_execution_tool(
            selected_action_json=selected_action,
            context_vars=context,
        )
    )
    step["execution"] = execution

    verification = _parse_json(
        _verification_tool(
            selected_action_json=selected_action,
            execution_result_json=json.dumps(execution),
            product_context="Slack",
        )
    )
    step["verification"] = verification
    return step


def _step_error(step: Dict[str, Any]) -> Optional[str]:
    pre = step.get("precondition") or {}
    if not pre.get("action_allowed"):
        reasons = pre.get("blocking_reasons") or []
        if reasons:
            return "; ".join(str(item) for item in reasons)
        return "Action preconditions were not satisfied."

    execution = step.get("execution") or {}
    if execution.get("status") not in {"success", "simulated_success"}:
        details = execution.get("details") or {}
        if isinstance(details, dict):
            nested = details.get("details")
            if isinstance(nested, dict):
                msg = nested.get("error_message") or nested.get("error")
                if msg:
                    return str(msg)
        return str(execution.get("user_message") or "Action execution failed.")
    return None


def slack_channel_access_demo_flow(
    user_text: str = "",
    target_email: str = "",
    target_upn: str = "",
    channel_name: str = "",
    workspace_name: str = "",
    expected_entra_group_name: str = "",
    requester_email: str = "",
    requester_upn: str = "",
    confirm_add_to_group: bool = False,
) -> str:
    """
    Governed Slack channel access flow:
    authorize requester -> diagnose provisioning -> optional Entra group add -> channel invite.
    """
    issue_type = "slack_provisioning_access"
    steps = []

    resolved_target_email = (target_email or "").strip().lower() or _extract_email(user_text)
    resolved_target_upn = (target_upn or resolved_target_email).strip().lower()
    resolved_channel_name = (channel_name or "").strip().lstrip("#").lower() or _extract_channel_name(user_text)
    resolved_workspace = (workspace_name or "").strip()
    expected_group = (expected_entra_group_name or "").strip() or os.environ.get(
        "SLACK_EXPECTED_ACCESS_GROUP",
        SLACK_EXPECTED_ACCESS_GROUP,
    )
    resolved_requester_email = (requester_email or "").strip().lower()
    resolved_requester_upn = (requester_upn or resolved_requester_email).strip().lower()

    if not resolved_target_email:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_channel_access_demo",
                "summary": "target_email is required for Slack channel access flow.",
                "next_question": "What is the affected user's email address?",
                "steps": [],
            }
        )
    if not resolved_channel_name:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_channel_access_demo",
                "summary": "channel_name is required for channel-access flow.",
                "next_question": "Which Slack channel should the user be added to (for example #all-gcp-demo)?",
                "steps": [],
            }
        )

    # 1) Requester authorization gate
    auth_step = _run_step(
        action_id="slack.authorize_requester_admin",
        context={
            "requester_email": resolved_requester_email,
            "requester_upn": resolved_requester_upn,
            "enforce_admin_auth": True,
        },
        issue_type=issue_type,
    )
    steps.append(auth_step)
    auth_error = _step_error(auth_step)
    auth_payload = _execution_payload(auth_step.get("execution") or {})
    if auth_error or not auth_payload.get("authorized"):
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_channel_access_demo",
                "summary": "Requester is not authorized to run Slack access actions.",
                "authorization": auth_payload or {"authorized": False, "error": auth_error},
                "next_question": (
                    "Please provide requester_email/requester_upn that belongs to the configured Slack admin group."
                    if not resolved_requester_email and not resolved_requester_upn
                    else None
                ),
                "steps": steps,
                "final_resolution_state": "not_authorized",
            }
        )

    # 2) Provisioning diagnosis
    diagnose_step = _run_step(
        action_id="slack.diagnose_slack_provisioning_issue",
        context={
            "target_email": resolved_target_email,
            "target_upn": resolved_target_upn,
            "workspace_name": resolved_workspace,
            "expected_entra_group_name": expected_group,
            "requester_email": resolved_requester_email,
            "requester_upn": resolved_requester_upn,
            "enforce_admin_auth": True,
        },
        issue_type=issue_type,
    )
    steps.append(diagnose_step)
    diagnose_error = _step_error(diagnose_step)
    if diagnose_error:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_access_demo",
                "summary": f"Provisioning diagnosis failed: {diagnose_error}",
                "steps": steps,
                "final_resolution_state": "not_resolved",
            }
        )

    diagnose_payload = _execution_payload(diagnose_step.get("execution") or {})
    diagnosis_code = str(diagnose_payload.get("diagnosis_code") or "provisioning_validation_required")

    # 3) Optional group-add step (with confirmation)
    group_add_step = None
    if diagnosis_code == "missing_entra_group_membership":
        if not bool(confirm_add_to_group):
            return json.dumps(
                {
                    "status": "awaiting_confirmation",
                    "flow_id": "slack_channel_access_demo",
                    "summary": "User is not in expected Slack access Entra group.",
                    "next_question": (
                        f"User is missing Entra group '{expected_group}'. "
                        "Do you want me to add the user to that group now?"
                    ),
                    "diagnosis_code": diagnosis_code,
                    "target_email": resolved_target_email,
                    "channel_name": resolved_channel_name,
                    "expected_entra_group_name": expected_group,
                    "steps": steps,
                    "final_resolution_state": "needs_confirmation",
                }
            )

        group_add_step = _run_step(
            action_id="slack.add_user_to_expected_entra_group",
            context={
                "target_email": resolved_target_email,
                "target_upn": resolved_target_upn,
                "expected_entra_group_name": expected_group,
                "requester_email": resolved_requester_email,
                "requester_upn": resolved_requester_upn,
                "enforce_admin_auth": True,
            },
            issue_type=issue_type,
        )
        steps.append(group_add_step)
        add_error = _step_error(group_add_step)
        if add_error:
            return json.dumps(
                {
                    "status": "failed",
                    "flow_id": "slack_channel_access_demo",
                    "summary": f"Adding user to expected Entra group failed: {add_error}",
                    "diagnosis_code": diagnosis_code,
                    "target_email": resolved_target_email,
                    "channel_name": resolved_channel_name,
                    "steps": steps,
                    "final_resolution_state": "not_resolved",
                }
            )

    # 4) Channel existence + invite target user
    channel_step = _run_step(
        action_id="slack.check_channel_name_availability",
        context={
            "channel_name": resolved_channel_name,
            "requester_email": resolved_requester_email,
            "requester_upn": resolved_requester_upn,
            "enforce_admin_auth": True,
        },
        issue_type="slack_channel_create_public",
    )
    steps.append(channel_step)
    channel_error = _step_error(channel_step)
    if channel_error:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_access_demo",
                "summary": f"Channel lookup failed: {channel_error}",
                "steps": steps,
                "final_resolution_state": "not_resolved",
            }
        )
    channel_payload = _execution_payload(channel_step.get("execution") or {})
    existing_channel = channel_payload.get("existing_channel") or {}
    channel_exists = bool(channel_payload.get("exists"))
    channel_id = existing_channel.get("id")
    if not channel_exists or not channel_id:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_access_demo",
                "summary": f"Requested channel #{resolved_channel_name} was not found.",
                "target_email": resolved_target_email,
                "channel_name": resolved_channel_name,
                "steps": steps,
                "final_resolution_state": "not_resolved",
                "final_user_message": "Channel was not found. Please confirm the exact channel name.",
            }
        )

    invite_step = _run_step(
        action_id="slack.invite_creator_to_channel",
        context={
            "channel_id": channel_id,
            "creator_email": resolved_target_email,
            "requester_email": resolved_requester_email,
            "requester_upn": resolved_requester_upn,
            "enforce_admin_auth": True,
        },
        issue_type="slack_channel_create_public",
    )
    steps.append(invite_step)
    invite_error = _step_error(invite_step)
    if invite_error:
        if "creator slack user id could not be resolved" in invite_error.lower():
            return json.dumps(
                {
                    "status": "awaiting_input",
                    "flow_id": "slack_channel_access_demo",
                    "summary": "I created the channel. Whom do you want me to add to the channel?",
                    "next_question": "Whom do you want me to add to the channel (email)?",
                    "target_email": resolved_target_email,
                    "channel_name": resolved_channel_name,
                    "channel_id": channel_id,
                    "steps": steps,
                    "final_resolution_state": "needs_confirmation",
                }
            )
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_access_demo",
                "summary": f"Channel invite failed: {invite_error}",
                "target_email": resolved_target_email,
                "channel_name": resolved_channel_name,
                "channel_id": channel_id,
                "steps": steps,
                "final_resolution_state": "not_resolved",
            }
        )
    invite_payload = _execution_payload(invite_step.get("execution") or {})

    details_step = _run_step(
        action_id="slack.get_channel_details",
        context={
            "channel_id": channel_id,
            "channel_name": resolved_channel_name,
            "requester_email": resolved_requester_email,
            "requester_upn": resolved_requester_upn,
            "enforce_admin_auth": True,
        },
        issue_type="slack_channel_create_public",
    )
    steps.append(details_step)
    details_payload = _execution_payload(details_step.get("execution") or {})
    invite_status = (
        "already_in_channel"
        if invite_payload.get("already_in_channel")
        else "invited"
        if invite_payload.get("invited")
        else "unknown"
    )
    if invite_status == "already_in_channel":
        final_user_message = (
            f"I validated provisioning and confirmed {resolved_target_email} is already in "
            f"#{resolved_channel_name}. No email acceptance step is required."
        )
    elif invite_status == "invited":
        final_user_message = (
            f"I validated provisioning and added {resolved_target_email} directly to "
            f"#{resolved_channel_name}. Slack channel adds are in-app and do not require email acceptance."
        )
    else:
        final_user_message = (
            f"I validated provisioning and attempted channel access for {resolved_target_email}. "
            f"Please ask the user to re-open #{resolved_channel_name} and confirm access."
        )

    return json.dumps(
        {
            "status": "success",
            "flow_id": "slack_channel_access_demo",
            "summary": "Slack channel access flow completed.",
            "target_email": resolved_target_email,
            "target_upn": resolved_target_upn,
            "workspace_name": resolved_workspace or None,
            "channel_name": resolved_channel_name,
            "channel_id": channel_id,
            "expected_entra_group_name": expected_group,
            "diagnosis_code": diagnosis_code,
            "group_add_performed": group_add_step is not None,
            "invite_status": invite_status,
            "invite_delivery_mode": (
                "in_app_direct_membership"
                if invite_status in {"invited", "already_in_channel"}
                else "unknown"
            ),
            "requires_email_acceptance": False if invite_status in {"invited", "already_in_channel"} else None,
            "channel_details": details_payload.get("channel"),
            "verification_result": details_step.get("verification") or invite_step.get("verification"),
            "final_resolution_state": "needs_confirmation",
            "final_user_message": final_user_message,
            "steps": steps,
        }
    )


_slack_channel_access_demo_flow = slack_channel_access_demo_flow
slack_channel_access_demo_flow_tool = FunctionTool(func=slack_channel_access_demo_flow)
