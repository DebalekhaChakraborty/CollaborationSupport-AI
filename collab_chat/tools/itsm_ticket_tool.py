import json
from typing import Any, Dict, Optional

from google.adk.tools import FunctionTool

from collab_chat.integrations.servicenow_adapter import servicenow_adapter


def _safe_context(context_json: str) -> Dict[str, Any]:
    if not context_json:
        return {}
    try:
        parsed = json.loads(context_json)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {}


def create_itsm_ticket(
    user_request: str,
    error_summary: str = "",
    context_json: str = "",
    short_description: str = "",
    assignment_group: str = "Help Desk",
) -> Dict[str, Any]:
    """
    Create a ServiceNow ticket for unresolved collaboration issues.

    This tool is intended for planner/SOP failures or unresolved flow gaps where
    execution could not proceed.
    """
    context = _safe_context(context_json)

    caller_hint = (
        context.get("target_email")
        or context.get("organizer_email")
        or context.get("creator_email")
        or context.get("slack_user_email")
        or context.get("host_email")
        or context.get("user_email")
    )

    short = (short_description or "").strip()
    if not short:
        request_label = (user_request or "Collaboration support issue").strip()
        short = f"[Collab] Support escalation: {request_label[:90]}"

    description = (
        "Automation escalation from Collaboration Support agent.\n"
        f"User request: {user_request}\n"
        f"Error summary: {error_summary or 'Planning/diagnosis could not complete.'}\n"
        f"Context: {json.dumps(context, ensure_ascii=True)}"
    )

    result = servicenow_adapter.create_incident(
        short_description=short,
        description=description,
        caller_id=caller_hint,
        category="Collaboration",
        subcategory="AI Gap",
        impact="3",
        urgency="3",
        assignment_group=assignment_group,
    )

    if result.get("success"):
        number = ((result.get("data") or {}).get("number") or "").strip()
        return {
            "status": "ticket_created",
            "ticket_number": number or None,
            "message": (
                f"Created ServiceNow incident {number}."
                if number
                else "ServiceNow incident created successfully."
            ),
            "integration": "servicenow_itsm",
            "raw_response": result,
        }

    return {
        "status": "ticket_failed",
        "ticket_number": None,
        "message": "Could not create ServiceNow incident automatically.",
        "integration": "servicenow_itsm",
        "error": result.get("error"),
        "raw_response": result,
    }


create_itsm_ticket_tool = FunctionTool(func=create_itsm_ticket)
