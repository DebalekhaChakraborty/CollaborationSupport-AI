import json
import os
from typing import Any, Dict, Optional

from google.adk.tools import FunctionTool

from collab_chat.config import SLACK_EXPECTED_ACCESS_GROUP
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
                message = nested.get("error_message") or nested.get("error")
                if message:
                    return str(message)
        return str(execution.get("user_message") or "Action execution failed.")
    return None


def _normalize_diagnosis(diagnosis_code: str) -> str:
    if diagnosis_code == "no_blocker_detected":
        return "provisioning_looks_ok"
    return diagnosis_code or "provisioning_validation_required"


def _final_resolution_state(diagnosis_code: str, requires_admin_action: bool, guidance_added: bool) -> str:
    if requires_admin_action and guidance_added:
        return "routed_for_correction"
    if requires_admin_action:
        return "needs_manual_correction"
    if diagnosis_code == "provisioning_looks_ok":
        return "likely_resolved"
    return "diagnosed"


def slack_provisioning_demo_flow(
    target_email: str = "",
    expected_entra_group_name: str = "",
    target_upn: str = "",
    workspace_name: str = "",
    requester_email: str = "",
    requester_upn: str = "",
    enforce_admin_auth: bool = True,
) -> str:
    """
    Deterministic Slack provisioning diagnosis + correction-routing demo flow.
    """
    email = (target_email or "").strip().lower()
    group_name = (expected_entra_group_name or "").strip() or os.environ.get(
        "SLACK_EXPECTED_ACCESS_GROUP",
        SLACK_EXPECTED_ACCESS_GROUP,
    )
    upn = (target_upn or email).strip().lower()
    workspace = (workspace_name or "").strip()
    requester = (requester_email or "").strip().lower()
    requester_upn = (requester_upn or requester).strip().lower()

    if not email:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_provisioning_demo",
                "summary": "target_email is required.",
                "next_question": "What is the user's email address?",
                "steps": [],
            }
        )
    if not group_name:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "slack_provisioning_demo",
                "summary": "expected_entra_group_name is required.",
                "next_question": "What is the expected Entra access group name?",
                "steps": [],
            }
        )

    issue_type = "slack_provisioning_access"
    steps = []

    if enforce_admin_auth:
        auth_step = _run_step(
            action_id="slack.authorize_requester_admin",
            context={
                "requester_email": requester,
                "requester_upn": requester_upn,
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
                    "flow_id": "slack_provisioning_demo",
                    "summary": "Requester is not authorized to run Slack provisioning actions.",
                    "requester_email": requester or None,
                    "requester_upn": requester_upn or None,
                    "authorization": auth_payload or {"authorized": False, "error": auth_error},
                    "next_question": (
                        "Please provide a requester email that belongs to the configured Slack admin group."
                        if not requester and not requester_upn
                        else None
                    ),
                    "steps": steps,
                    "final_resolution_state": "not_authorized",
                    "final_user_message": (
                        "Slack provisioning actions are restricted to authorized Slack admin requesters."
                    ),
                }
            )

    diagnose_step = _run_step(
        action_id="slack.diagnose_slack_provisioning_issue",
        context={
            "target_email": email,
            "target_upn": upn,
            "expected_entra_group_name": group_name,
            "workspace_name": workspace,
            "requester_email": requester,
            "requester_upn": requester_upn,
            "enforce_admin_auth": bool(enforce_admin_auth),
        },
        issue_type=issue_type,
    )
    steps.append(diagnose_step)

    diagnose_error = _step_error(diagnose_step)
    if diagnose_error:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "slack_provisioning_demo",
                "summary": f"Provisioning diagnosis failed: {diagnose_error}",
                "target_email": email,
                "target_upn": upn,
                "expected_entra_group_name": group_name,
                "expected_workspace": workspace or None,
                "steps": steps,
                "final_resolution_state": "not_resolved",
                "final_user_message": "I could not complete automated provisioning diagnosis. Please retry or escalate.",
            }
        )

    diagnose_payload = _execution_payload(diagnose_step.get("execution") or {})
    diagnosis_code = _normalize_diagnosis(str(diagnose_payload.get("diagnosis_code") or ""))
    requires_admin_action = bool(diagnose_payload.get("requires_admin_action"))

    correction_guidance = None
    guidance_step = None
    if requires_admin_action:
        guidance_step = _run_step(
            action_id="slack.route_provisioning_correction_guidance",
            context={
                "diagnosis_code": diagnosis_code,
                "target_email": email,
                "target_upn": upn,
                "expected_entra_group_name": group_name,
                "workspace_name": workspace,
                "requester_email": requester,
                "requester_upn": requester_upn,
                "enforce_admin_auth": bool(enforce_admin_auth),
            },
            issue_type=issue_type,
        )
        steps.append(guidance_step)
        guidance_payload = _execution_payload(guidance_step.get("execution") or {})
        correction_guidance = {
            "message": guidance_payload.get("message"),
            "diagnosis_code": guidance_payload.get("diagnosis_code"),
            "steps": guidance_payload.get("steps") or [],
        }

    final_state = _final_resolution_state(
        diagnosis_code=diagnosis_code,
        requires_admin_action=requires_admin_action,
        guidance_added=correction_guidance is not None,
    )

    if requires_admin_action:
        final_user_message = (
            f"I identified the provisioning blocker: {diagnosis_code}. "
            "I have included correction guidance for Entra/Slack admin follow-up."
        )
    else:
        final_user_message = (
            "Provisioning checks look healthy based on current Entra and Slack signals. "
            "If access still fails, proceed with deeper workspace/admin validation."
        )

    return json.dumps(
        {
            "status": "success",
            "flow_id": "slack_provisioning_demo",
            "summary": "Slack provisioning diagnosis completed.",
            "target_email": email,
            "target_upn": upn,
            "expected_entra_group_name": group_name,
            "expected_workspace": workspace or None,
            "entra_user_found": diagnose_payload.get("entra_user_found"),
            "entra_user_enabled": diagnose_payload.get("entra_user_enabled"),
            "entra_group_member": diagnose_payload.get("entra_group_member"),
            "slack_user_found": diagnose_payload.get("slack_user_found"),
            "slack_user_active": diagnose_payload.get("slack_user_active"),
            "slack_email": diagnose_payload.get("slack_email"),
            "email_mismatch": diagnose_payload.get("email_mismatch"),
            "diagnosis_code": diagnosis_code,
            "requires_admin_action": requires_admin_action,
            "correction_guidance": correction_guidance,
            "verification_result": diagnose_step.get("verification"),
            "final_resolution_state": final_state,
            "final_user_message": final_user_message,
            "steps": steps,
        }
    )


_slack_provisioning_demo_flow = slack_provisioning_demo_flow
slack_provisioning_demo_flow_tool = FunctionTool(func=slack_provisioning_demo_flow)
