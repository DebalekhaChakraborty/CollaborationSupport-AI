import json
import re
from typing import Any, Dict, Optional

from google.adk.tools import FunctionTool, ToolContext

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
        nested = payload.get("details")
        if isinstance(nested, dict):
            return nested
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
            product_context="SFS",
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
            message = details.get("summary") or details.get("error_message") or details.get("error")
            if message:
                return str(message)
        return str(execution.get("user_message") or "Action execution failed.")
    return None


def _extract_unc_path(text: str) -> str:
    if not text:
        return ""
    for token in (text or "").split():
        cleaned = token.strip(".,;:!?\"'()[]{}")
        if "\\" not in cleaned and "/" not in cleaned:
            continue
        candidate = cleaned.replace("/", "\\")
        parts = [part for part in candidate.split("\\") if part]
        if len(parts) < 2:
            continue
        if not candidate.startswith("\\\\"):
            candidate = "\\\\" + candidate.lstrip("\\")
        return candidate.rstrip("\\")
    return ""


def _extract_user_identity(text: str) -> str:
    if not text:
        return ""
    email_match = re.search(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b", text)
    if email_match:
        return email_match.group(0)
    # Accept simple principal hints when explicitly typed.
    for token in text.split():
        cleaned = token.strip(".,;:!?\"'()[]{}")
        if not cleaned:
            continue
        if "." in cleaned and "\\" not in cleaned and "/" not in cleaned and "@" not in cleaned:
            return cleaned
    return ""


def _normalize_expected_access(value: str) -> str:
    access = (value or "read").strip().lower()
    if access not in {"read", "modify"}:
        return "read"
    return access


def _resolve_target_user(
    user_text: str,
    session_user: str,
    target_user: str,
    target_email: str,
    target_upn: str,
    primary_email: str,
) -> Dict[str, str]:
    explicit_candidates = [
        (target_user or "").strip(),
        (target_email or "").strip(),
        (target_upn or "").strip(),
        (primary_email or "").strip(),
    ]
    for value in explicit_candidates:
        if value:
            return {"user": value, "source": "explicit_action_param_override"}

    extracted_user = _extract_user_identity(user_text)
    if extracted_user:
        return {"user": extracted_user, "source": "prompt_user_override"}

    default_session_user = (session_user or "").strip()
    if default_session_user:
        return {"user": default_session_user, "source": "session_identity_context_default"}

    return {"user": "", "source": "missing"}


def _resolution_state(diagnosis_code: str) -> str:
    if diagnosis_code in {"missing_entitlement", "group_membership_missing"}:
        return "diagnosed_missing_entitlement"
    if diagnosis_code == "access_expected":
        return "needs_confirmation"
    if diagnosis_code in {"invalid_unc_path", "path_not_found"}:
        return "not_resolved"
    if diagnosis_code == "ntfs_mismatch":
        return "diagnosed_permission_mismatch"
    return "diagnosed"


def _final_message(diagnosis_code: str, payload: Dict[str, Any]) -> str:
    required_groups = payload.get("required_groups") or []
    required_groups_text = ", ".join(str(g) for g in required_groups) if required_groups else "configured access groups"

    if diagnosis_code in {"missing_entitlement", "group_membership_missing"}:
        return (
            "Diagnosis: the folder exists and permissions are configured, but the user is missing required AD entitlement "
            f"group membership ({required_groups_text}). Next step: raise an IIQ/access request for required groups, "
            "then remap the share after approval."
        )
    if diagnosis_code == "ntfs_mismatch":
        return (
            "Diagnosis: share access appears configured, but NTFS ACL evidence still blocks the requested access. "
            "Next step: request folder ACL review."
        )
    if diagnosis_code == "path_not_found":
        return (
            "Diagnosis: the UNC format is valid, but the target folder path was not found. "
            "Next step: verify path spelling and provisioning."
        )
    if diagnosis_code == "invalid_unc_path":
        return (
            "Diagnosis: UNC path format is invalid. Next step: provide a valid path such as "
            "\\\\dev-windows-instance\\Finance\\Budget."
        )
    if diagnosis_code == "access_expected":
        return (
            "Diagnosis: current evidence indicates access should be available. "
            "Next step: retry from client and capture exact error text if denial persists."
        )
    return "Diagnosis completed with partial evidence. Next step: rerun checks or collect escalation artifacts."


def sfs_access_demo_flow(
    user_text: str = "",
    session_user: str = "",
    target_user: str = "",
    target_email: str = "",
    target_upn: str = "",
    primary_email: str = "",
    unc_path: str = "",
    expected_access: str = "read",
) -> str:
    """
    Deterministic, single-scenario SFS demo flow for:
    Shared Folder Access Denied -> missing entitlement diagnosis.
    """
    resolved_path = (unc_path or "").strip() or _extract_unc_path(user_text)
    if not resolved_path:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "sfs_shared_folder_access_denied_demo",
                "summary": "UNC path is required to run SFS access diagnosis.",
                "next_question": "What is the exact UNC path (for example \\\\dev-windows-instance\\Finance\\Budget)?",
                "steps": [],
            }
        )

    user_resolution = _resolve_target_user(
        user_text=user_text,
        session_user=session_user,
        target_user=target_user,
        target_email=target_email,
        target_upn=target_upn,
        primary_email=primary_email,
    )
    resolved_user = user_resolution.get("user", "")
    identity_resolution_source = user_resolution.get("source", "missing")
    if not resolved_user:
        return json.dumps(
            {
                "status": "blocked",
                "flow_id": "sfs_shared_folder_access_denied_demo",
                "summary": "Target user identity is required for SFS entitlement diagnosis.",
                "next_question": "Which user should I validate for this path (email/UPN/user ID)?",
                "identity_resolution_source": identity_resolution_source,
                "steps": [],
            }
        )
    normalized_access = _normalize_expected_access(expected_access)
    step_context: Dict[str, Any] = {
        "unc_path": resolved_path,
        "expected_access": normalized_access,
    }
    if identity_resolution_source == "session_identity_context_default":
        step_context["identity_context"] = {"sam_account_name": resolved_user}
    else:
        step_context["target_user"] = resolved_user

    step = _run_step(
        action_id="sfs.check_access",
        context=step_context,
        issue_type="sfs_access_security_issue",
    )

    error = _step_error(step)
    if error:
        return json.dumps(
            {
                "status": "failed",
                "flow_id": "sfs_shared_folder_access_denied_demo",
                "summary": f"SFS access diagnosis failed: {error}",
                "identity_resolution_source": identity_resolution_source,
                "inputs": {
                    "target_user": resolved_user,
                    "unc_path": resolved_path,
                    "expected_access": normalized_access,
                },
                "steps": [step],
                "final_resolution_state": "not_resolved",
                "final_user_message": "I could not complete the SFS entitlement diagnosis automatically.",
            }
        )

    payload = _execution_payload(step.get("execution") or {})
    diagnosis_code = str(payload.get("diagnosis_code") or "insufficient_evidence")

    return json.dumps(
        {
            "status": "success",
            "flow_id": "sfs_shared_folder_access_denied_demo",
            "summary": "SFS shared-folder access diagnosis completed.",
            "identity_resolution_source": identity_resolution_source,
            "checked_logged_in_user_by_default": identity_resolution_source == "session_identity_context_default",
            "inputs": {
                "target_user": resolved_user,
                "unc_path": resolved_path,
                "expected_access": normalized_access,
            },
            "diagnosis": {
                "user": payload.get("user"),
                "path": payload.get("path"),
                "server": payload.get("server"),
                "share": payload.get("share"),
                "path_valid": payload.get("path_valid"),
                "path_exists": payload.get("path_exists"),
                "required_groups": payload.get("required_groups") or [],
                "user_groups": payload.get("user_groups") or [],
                "share_permissions": payload.get("share_permissions"),
                "ntfs_permissions": payload.get("ntfs_permissions"),
                "root_cause": payload.get("root_cause"),
                "diagnosis_code": diagnosis_code,
            },
            "verification_result": step.get("verification"),
            "final_resolution_state": _resolution_state(diagnosis_code),
            "final_user_message": _final_message(diagnosis_code, payload),
            "steps": [step],
        }
    )


def _resolve_session_user(tool_context: ToolContext) -> str:
    state = tool_context.state or {}
    identity = state.get("identity_context") or {}
    if not isinstance(identity, dict):
        identity = {}

    for key in (
        "sam_account_name",
        "windows_account_name",
        "user_name",
        "username",
        "primary_email",
        "upn",
    ):
        value = identity.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    persona = state.get("persona") or state.get("user:persona") or {}
    if isinstance(persona, dict):
        for key in ("samAccountName", "sam_account_name", "userPrincipalName", "mail"):
            value = persona.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def sfs_access_demo_flow_with_context(
    tool_context: ToolContext,
    user_text: str = "",
    target_user: str = "",
    target_email: str = "",
    target_upn: str = "",
    primary_email: str = "",
    unc_path: str = "",
    expected_access: str = "read",
) -> str:
    session_user = _resolve_session_user(tool_context)
    return sfs_access_demo_flow(
        user_text=user_text,
        session_user=session_user,
        target_user=target_user,
        target_email=target_email,
        target_upn=target_upn,
        primary_email=primary_email,
        unc_path=unc_path,
        expected_access=expected_access,
    )


_sfs_access_demo_flow = sfs_access_demo_flow
sfs_access_demo_flow_tool = FunctionTool(func=sfs_access_demo_flow_with_context)
