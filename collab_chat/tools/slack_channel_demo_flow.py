import json
import re
from typing import Any, Dict, Optional

from google.adk.tools import FunctionTool

from collab_chat.action_registry.registry_loader import registry
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.verification_tool import _verification_tool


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
    match = re.search(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", text)
    return (match.group(1) if match else "").strip().lower()


def _sanitize_channel_name(channel_name: str) -> str:
    if not channel_name:
        return ""
    normalized = channel_name.strip().lstrip("#").replace(" ", "-").lower()
    normalized = re.sub(r"[^a-z0-9._-]", "-", normalized)
    return normalized.strip("-_.")


def _extract_channel_name(text: str) -> str:
    if not text:
        return ""

    patterns = [
        r'(?:called|named)\s+[\'"]?#?([A-Za-z0-9._-]+)',
        r'channel\s+[\'"]?#?([A-Za-z0-9._-]+)',
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _sanitize_channel_name(match.group(1))
    return ""


def _resolve_channel_visibility(channel_visibility: str, user_text: str) -> str:
    visibility = (channel_visibility or "").strip().lower()
    if visibility in {"public", "private"}:
        return visibility

    lower_text = (user_text or "").lower()
    if "private" in lower_text:
        return "private"
    if "public" in lower_text:
        return "public"
    return "public"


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


def _first_step_error(step: Dict[str, Any]) -> Optional[str]:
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
                message = nested.get("error_message") or nested.get("error")
                if message:
                    return str(message)
        return str(execution.get("user_message") or "Action execution failed.")
    return None


def slack_channel_demo_flow(
    user_text: str = "",
    channel_name: str = "",
    channel_visibility: str = "",
    creator_email: str = "",
    requester_email: str = "",
) -> str:
    """
    Deterministic demo flow for Slack channel management.
    Reuses action registry + preconditions + execution + verification tools.
    """
    resolved_channel_name = _sanitize_channel_name(channel_name) or _extract_channel_name(user_text)
    resolved_visibility = _resolve_channel_visibility(channel_visibility, user_text)
    resolved_creator_email = (creator_email or "").strip().lower()
    if not resolved_creator_email:
        resolved_creator_email = _extract_email(user_text)
    if not resolved_creator_email and "add me" in (user_text or "").lower():
        resolved_creator_email = (requester_email or "").strip().lower()

    if not resolved_channel_name:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_channel_management_demo",
                "summary": "Channel name is required for Slack channel management.",
                "next_question": "What channel name should I use?",
                "inputs": {
                    "channel_name": "",
                    "channel_visibility": resolved_visibility,
                    "creator_email": resolved_creator_email or None,
                },
                "steps": [],
                "verification_result": None,
                "result": {
                    "channel_name_available": None,
                    "channel_created": False,
                    "channel_id": None,
                    "channel_details": None,
                    "invite_status": "skipped",
                },
            }
        )

    issue_type = (
        "slack_channel_create_private" if resolved_visibility == "private" else "slack_channel_create_public"
    )
    steps = []

    # 1) Availability check (always first)
    availability_step = _run_step(
        action_id="slack.check_channel_name_availability",
        context={"channel_name": resolved_channel_name},
        issue_type=issue_type,
    )
    steps.append(availability_step)

    availability_error = _first_step_error(availability_step)
    if availability_error:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_management_demo",
                "summary": f"Failed during channel availability check: {availability_error}",
                "next_question": None,
                "inputs": {
                    "channel_name": resolved_channel_name,
                    "channel_visibility": resolved_visibility,
                    "creator_email": resolved_creator_email or None,
                },
                "steps": steps,
                "verification_result": availability_step.get("verification"),
                "result": {
                    "channel_name_available": None,
                    "channel_created": False,
                    "channel_id": None,
                    "channel_details": None,
                    "invite_status": "skipped",
                },
            }
        )

    availability_payload = _execution_payload(availability_step.get("execution") or {})
    channel_exists = bool(availability_payload.get("exists"))
    if channel_exists:
        conflict_step = _run_step(
            action_id="slack.route_channel_name_conflict_guidance",
            context={"channel_name": resolved_channel_name},
            issue_type="slack_channel_name_conflict",
        )
        steps.append(conflict_step)
        return json.dumps(
            {
                "status": "conflict",
                "flow_id": "slack_channel_management_demo",
                "summary": f"Channel '{resolved_channel_name}' already exists. Creation was not attempted.",
                "next_question": "Please provide a different channel name.",
                "inputs": {
                    "channel_name": resolved_channel_name,
                    "channel_visibility": resolved_visibility,
                    "creator_email": resolved_creator_email or None,
                },
                "steps": steps,
                "verification_result": conflict_step.get("verification") or availability_step.get("verification"),
                "result": {
                    "channel_name_available": False,
                    "existing_channel": availability_payload.get("existing_channel"),
                    "channel_created": False,
                    "channel_id": None,
                    "channel_details": availability_payload.get("existing_channel"),
                    "invite_status": "skipped",
                },
            }
        )

    # 2) Create channel
    create_action_id = (
        "slack.create_private_channel" if resolved_visibility == "private" else "slack.create_public_channel"
    )
    create_step = _run_step(
        action_id=create_action_id,
        context={"channel_name": resolved_channel_name},
        issue_type=issue_type,
    )
    steps.append(create_step)

    create_error = _first_step_error(create_step)
    create_payload = _execution_payload(create_step.get("execution") or {})
    channel_created = bool(create_payload.get("channel_created"))
    channel_id = create_payload.get("channel_id")
    if create_error or not channel_created or not channel_id:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_channel_management_demo",
                "summary": f"Channel creation failed for '{resolved_channel_name}'.",
                "error": create_error or "Slack channel was not created.",
                "next_question": None,
                "inputs": {
                    "channel_name": resolved_channel_name,
                    "channel_visibility": resolved_visibility,
                    "creator_email": resolved_creator_email or None,
                },
                "steps": steps,
                "verification_result": create_step.get("verification"),
                "result": {
                    "channel_name_available": True,
                    "channel_created": False,
                    "channel_id": channel_id,
                    "channel_details": create_payload.get("channel"),
                    "invite_status": "skipped",
                },
            }
        )

    # 3) Optional creator invite
    invite_status = "skipped"
    invite_step = None
    if resolved_creator_email:
        invite_step = _run_step(
            action_id="slack.invite_creator_to_channel",
            context={
                "channel_id": channel_id,
                "creator_email": resolved_creator_email,
            },
            issue_type=issue_type,
        )
        steps.append(invite_step)
        invite_error = _first_step_error(invite_step)
        invite_payload = _execution_payload(invite_step.get("execution") or {})
        if not invite_error and invite_payload.get("already_in_channel"):
            invite_status = "already_in_channel"
        elif not invite_error and invite_payload.get("invited"):
            invite_status = "invited"
        elif invite_error:
            invite_status = "failed"
        else:
            invite_status = "unknown"
    offer_add_requester = invite_status == "skipped" and not bool(resolved_creator_email)

    # 4) Fetch channel details
    details_step = _run_step(
        action_id="slack.get_channel_details",
        context={"channel_id": channel_id, "channel_name": resolved_channel_name},
        issue_type=issue_type,
    )
    steps.append(details_step)
    details_error = _first_step_error(details_step)
    details_payload = _execution_payload(details_step.get("execution") or {})
    channel_found = bool(details_payload.get("channel_found"))
    channel_info = details_payload.get("channel")

    final_status = "success"
    final_summary = f"Slack channel '{resolved_channel_name}' created successfully."
    if details_error:
        final_status = "partial_success"
        final_summary = (
            f"Slack channel '{resolved_channel_name}' was created, but fetching channel details failed."
        )
    elif invite_status in {"failed", "unknown"}:
        final_status = "success"
        final_summary = (
            f"Slack channel '{resolved_channel_name}' was created successfully. "
            "Please provide who should be added as channel manager."
        )
    elif not channel_found:
        final_status = "partial_success"
        final_summary = (
            f"Slack channel '{resolved_channel_name}' was created, but details could not be confirmed."
        )
    elif offer_add_requester:
        final_summary = (
            f"Slack channel '{resolved_channel_name}' was created successfully. "
            "No target user was provided for auto-invite."
        )

    verification_result = create_step.get("verification")
    if details_step.get("verification"):
        verification_result = details_step.get("verification")
    if final_status == "success":
        verification_result = create_step.get("verification") or details_step.get("verification")

    return json.dumps(
        {
            "status": final_status,
            "flow_id": "slack_channel_management_demo",
            "summary": final_summary,
            "next_question": (
                "I have created the channel. Do you want me to add you?"
                if final_status == "success" and offer_add_requester
                else "I have created the channel. Whom do you want me to add as channel manager (email)?"
                if final_status == "success" and invite_status in {"failed", "unknown"}
                else None
                if final_status == "success"
                else "Would you like me to retry or escalate?"
            ),
            "inputs": {
                "channel_name": resolved_channel_name,
                "channel_visibility": resolved_visibility,
                "creator_email": resolved_creator_email or None,
            },
            "steps": steps,
            "verification_result": verification_result,
            "result": {
                "channel_name_available": True,
                "channel_created": True,
                "channel_id": channel_id,
                "channel_name": resolved_channel_name,
                "visibility": resolved_visibility,
                "channel_details": channel_info,
                "invite_status": invite_status,
                "offer_add_requester": offer_add_requester,
                "needs_manager_email": invite_status in {"failed", "unknown"} or offer_add_requester,
            },
        }
    )


_slack_channel_demo_flow = slack_channel_demo_flow
slack_channel_demo_flow_tool = FunctionTool(func=slack_channel_demo_flow)
