import json
import logging
import os
from typing import Any, Dict
from google.adk.tools import FunctionTool, ToolContext
from datetime import datetime

from collab_chat.config import (
    SLACK_ADMIN_ACCESS_GROUP,
    SLACK_ENFORCE_ADMIN_GROUP_AUTH,
    SLACK_EXPECTED_ACCESS_GROUP,
)


# Simulated/real remediation execution engine.
# This should be accessed through the wrapper tool to preserve audit structure.
logger = logging.getLogger(__name__)


def _merge_session_endpoint_context(context_vars: Any, tool_context: ToolContext) -> Dict[str, Any]:
    """Add verified session identity/device data omitted by a model tool call.

    The model may provide only action-specific fields (for example an empty
    ``target_host``).  The session state is the trusted source for identity
    and registered-device evidence; it never overwrites explicit action input.
    """
    if isinstance(context_vars, str):
        try:
            context_vars = json.loads(context_vars)
        except Exception:
            context_vars = {}
    merged = dict(context_vars) if isinstance(context_vars, dict) else {}
    state = tool_context.state
    if state is None or not hasattr(state, "get"):
        return merged
    for key in (
        "identity_context",
        "allowed_hosts",
        "allowed_hosts_source",
        "device_prefetch_result",
    ):
        if key not in merged and key in state:
            merged[key] = state[key]
    identity = state.get("identity_context")
    if isinstance(identity, dict):
        for key in ("primary_email", "upn", "aad_object_id"):
            if key not in merged and identity.get(key):
                merged[key] = identity[key]
    return merged


def _utcnow_iso() -> str:
    return datetime.utcnow().isoformat()


def _guided_manual_result(action_id: str, message: str, integration_target: str, extras: Dict[str, Any] = None) -> Dict[str, Any]:
    details = {
        "type": "guided_manual",
        "message": message,
    }
    if extras:
        details.update(extras)
    return {
        "status": "simulated_success",
        "action_id": action_id,
        "timestamp": _utcnow_iso(),
        "details": details,
        "integration_target": integration_target,
        "execution_type": "guided_manual",
    }


def _execution_classification(execution_type: str, integration_target: str) -> str:
    normalized_exec = (execution_type or "").lower()
    normalized_target = (integration_target or "").lower()

    if normalized_exec == "hybrid":
        return "hybrid"
    if normalized_exec == "guided_manual":
        return "guided_manual"
    if normalized_exec == "sfs_adapter" or "sfs_adapter" in normalized_target or normalized_target.startswith("sfs"):
        return "sfs_adapter"
    if normalized_exec == "slack_api" or "slack_api" in normalized_target:
        return "slack_api_executable"
    if normalized_exec == "entra_graph" or "entra_id" in normalized_target:
        return "entra_backed"
    if normalized_exec == "graph_api":
        return "graph_api_executable"
    if normalized_exec == "webex_api" or "webex_api" in normalized_target:
        return "webex_api_executable"
    if normalized_exec == "winrm_ps" or "windows_endpoint_adapter" in normalized_target:
        return "endpoint_winrm_executable"
    return "other"


def _set_adapter_failure(result: Dict[str, Any], adapter_result: Dict[str, Any], failure_prefix: str):
    result["status"] = "failure"
    result["error"] = adapter_result.get("error")
    result["http_status"] = adapter_result.get("http_status")
    result["details"] = {
        "error_message": f"{failure_prefix}: {adapter_result.get('error')}"
    }
    result["raw_response"] = adapter_result


def _set_endpoint_result(
    result: Dict[str, Any],
    adapter_result: Dict[str, Any],
    execution_transport: str | None = None,
):
    result["details"] = adapter_result
    result["raw_response"] = adapter_result
    result["integration_target"] = "windows_endpoint_adapter"
    result["execution_type"] = "winrm_ps"
    if execution_transport:
        result["execution_transport"] = execution_transport
    if adapter_result.get("ok"):
        result["status"] = "success"
    else:
        result["status"] = "failure"
        result["error"] = adapter_result.get("summary") or adapter_result.get("error")
        result["http_status"] = 400
        details = adapter_result.get("details") or {}
        raw = adapter_result.get("raw_response") or {}
        logger.error(
            "[execution] endpoint action failed action=%s host=%s summary=%s error_code=%s error_message=%s winrm_status=%s stderr=%s",
            adapter_result.get("action"),
            adapter_result.get("target_host"),
            adapter_result.get("summary"),
            details.get("error_code"),
            details.get("error_message") or details.get("error"),
            raw.get("status_code"),
            (raw.get("stderr") or "")[:500],
        )
        try:
            print(
                "[execution] endpoint action failed",
                {
                    "action": adapter_result.get("action"),
                    "host": adapter_result.get("target_host"),
                    "summary": adapter_result.get("summary"),
                    "error_code": details.get("error_code"),
                    "error_message": details.get("error_message") or details.get("error"),
                    "winrm_status": raw.get("status_code"),
                    "stderr": (raw.get("stderr") or "")[:500],
                },
            )
        except Exception:
            pass


def _to_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
        if normalized in {"false", "0", "no", "n", "off"}:
            return False
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _extract_allowed_hosts_from_payload(payload: Dict[str, Any]) -> list[str]:
    hosts = payload.get("allowed_hosts")
    if not isinstance(hosts, list):
        identity = payload.get("identity_context")
        if isinstance(identity, dict):
            hosts = identity.get("allowed_hosts")
    if not isinstance(hosts, list):
        return []
    normalized: list[str] = []
    for host in hosts:
        if isinstance(host, str):
            candidate = host.strip().lower()
            if candidate:
                normalized.append(candidate)
    return list(dict.fromkeys(normalized))


def _extract_teams_allowed_hosts_from_payload(payload: Dict[str, Any]) -> list[str]:
    """Return registered-device hosts, excluding the legacy endpoint-config fallback."""
    source = payload.get("allowed_hosts_source")
    identity = payload.get("identity_context")
    if not source and isinstance(identity, dict):
        source = identity.get("allowed_hosts_source")
    prefetch = payload.get("device_prefetch_result")
    if not source and isinstance(prefetch, dict):
        source = prefetch.get("source")
    if str(source or "").strip().lower() == "endpoint_config_fallback":
        return []
    return _extract_allowed_hosts_from_payload(payload)


def _extract_identity_identifier_from_payload(payload: Dict[str, Any]) -> str:
    for key in ("target_upn", "target_email", "target_user_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    identity = payload.get("identity_context")
    if isinstance(identity, dict):
        for key in ("aad_object_id", "upn", "primary_email"):
            value = identity.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    # The chat session currently supplies the signed-in account as a flat
    # primary_email.  Treat it as the target only when no explicit target was
    # provided; the resolved host is still constrained to Entra-registered
    # devices below.
    for key in ("aad_object_id", "upn", "primary_email"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _extract_requester_identifier_from_payload(payload: Dict[str, Any]) -> str:
    for key in ("requester_email", "requester_upn", "requester_user_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    identity = payload.get("identity_context")
    if isinstance(identity, dict):
        for key in ("primary_email", "upn", "aad_object_id"):
            value = identity.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    for key in ("primary_email", "upn"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _is_slack_admin_auth_enforced(payload: Dict[str, Any]) -> bool:
    if "enforce_admin_auth" in payload:
        return _to_bool(payload.get("enforce_admin_auth"), default=False)
    return bool(
        _to_bool(
            os.environ.get(
                "SLACK_ENFORCE_ADMIN_GROUP_AUTH",
                "true" if SLACK_ENFORCE_ADMIN_GROUP_AUTH else "false",
            ),
            default=SLACK_ENFORCE_ADMIN_GROUP_AUTH,
        )
    )


def _authorize_slack_requester(payload: Dict[str, Any]) -> Dict[str, Any]:
    from collab_chat.integrations.entra_adapter import entra_adapter

    requester_identifier = _extract_requester_identifier_from_payload(payload)
    admin_group = (
        (payload.get("admin_group_name") or "").strip()
        or os.environ.get("SLACK_ADMIN_ACCESS_GROUP")
        or os.environ.get("SLACK_ADMIN_AD_GROUP")
        or SLACK_ADMIN_ACCESS_GROUP
    )
    if not requester_identifier:
        return {
            "authorized": False,
            "diagnosis_code": "requester_identity_missing",
            "error": "Requester identity is required for Slack admin authorization.",
            "requester_identifier": None,
            "admin_group_name": admin_group,
        }
    if not admin_group:
        return {
            "authorized": False,
            "diagnosis_code": "admin_group_not_configured",
            "error": "SLACK_ADMIN_ACCESS_GROUP is not configured.",
            "requester_identifier": requester_identifier,
            "admin_group_name": None,
        }

    requester_res = entra_adapter.check_user_enabled(requester_identifier)
    if not requester_res.get("success"):
        return {
            "authorized": False,
            "diagnosis_code": "requester_lookup_failed",
            "error": requester_res.get("error") or "Requester Entra lookup failed.",
            "requester_identifier": requester_identifier,
            "admin_group_name": admin_group,
            "raw_response": {"requester": requester_res},
        }

    requester_data = requester_res.get("data") or {}
    requester_user = requester_data.get("user") or {}
    requester_found = bool(requester_data.get("found"))
    requester_enabled = bool(requester_data.get("enabled"))
    if not requester_found or not requester_enabled:
        return {
            "authorized": False,
            "diagnosis_code": "requester_identity_not_active",
            "error": "Requester is missing or disabled in Entra.",
            "requester_identifier": requester_identifier,
            "requester_found": requester_found,
            "requester_enabled": requester_enabled,
            "admin_group_name": admin_group,
            "raw_response": {"requester": requester_res},
        }

    requester_user_id = requester_user.get("id")
    group_res = entra_adapter.is_user_in_group(str(requester_user_id), admin_group)
    if not group_res.get("success"):
        return {
            "authorized": False,
            "diagnosis_code": "requester_admin_group_check_failed",
            "error": group_res.get("error") or "Requester admin-group check failed.",
            "requester_identifier": requester_identifier,
            "requester_found": requester_found,
            "requester_enabled": requester_enabled,
            "admin_group_name": admin_group,
            "raw_response": {"requester": requester_res, "group": group_res},
        }

    is_admin = bool((group_res.get("data") or {}).get("is_member"))
    return {
        "authorized": is_admin,
        "diagnosis_code": "requester_authorized" if is_admin else "requester_not_in_slack_admin_group",
        "error": None if is_admin else "Requester is not authorized for Slack actions.",
        "requester_identifier": requester_identifier,
        "requester_found": requester_found,
        "requester_enabled": requester_enabled,
        "requester_user_id": requester_user_id,
        "admin_group_name": admin_group,
        "raw_response": {"requester": requester_res, "group": group_res},
    }


def _resolve_target_host(payload: Dict[str, Any]) -> str | None:
    explicit = (
        payload.get("target_host")
        or payload.get("instance_name")
        or payload.get("hostname")
        or payload.get("device_name")
        or payload.get("host")
    )
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    allowed_hosts = _extract_allowed_hosts_from_payload(payload)
    if len(allowed_hosts) == 1:
        return allowed_hosts[0]

    identifier = _extract_identity_identifier_from_payload(payload)
    if identifier:
        try:
            from collab_chat.integrations.entra_adapter import entra_adapter

            device_res = entra_adapter.get_registered_devices(identifier)
            if device_res.get("success"):
                hosts = ((device_res.get("data") or {}).get("allowed_hosts")) or []
                if isinstance(hosts, list):
                    normalized = []
                    for host in hosts:
                        if isinstance(host, str) and host.strip():
                            normalized.append(host.strip().lower())
                    normalized = list(dict.fromkeys(normalized))
                    if len(normalized) == 1:
                        return normalized[0]
        except Exception:
            return None
    return None


def _resolve_teams_target_host(payload: Dict[str, Any]) -> str | None:
    """Resolve Teams targets without overriding registered-device constraints."""
    explicit = (
        payload.get("target_host")
        or payload.get("instance_name")
        or payload.get("hostname")
        or payload.get("device_name")
        or payload.get("host")
    )
    explicit_host = (
        explicit.strip().lower().split(":", 1)[0].rstrip(".")
        if isinstance(explicit, str) and explicit.strip()
        else ""
    )
    allowed_hosts = _extract_teams_allowed_hosts_from_payload(payload)

    def _matches_allowed(candidate: str) -> bool:
        candidate = (candidate or "").strip().lower().rstrip(".")
        candidate_forms = {candidate, candidate.split(".", 1)[0]} if candidate else set()
        for allowed in allowed_hosts:
            normalized = (allowed or "").strip().lower().rstrip(".")
            if normalized and candidate_forms.intersection({normalized, normalized.split(".", 1)[0]}):
                return True
        return False

    if not allowed_hosts:
        identifier = _extract_identity_identifier_from_payload(payload)
    else:
        identifier = ""
    if identifier:
        try:
            from collab_chat.integrations.entra_adapter import entra_adapter

            device_res = entra_adapter.get_registered_devices(identifier)
            if device_res.get("success"):
                hosts = ((device_res.get("data") or {}).get("allowed_hosts")) or []
                normalized = [str(host).strip().lower() for host in hosts if str(host).strip()]
                allowed_hosts = list(dict.fromkeys(normalized))
        except Exception:
            return None

    if explicit_host:
        return explicit_host if _matches_allowed(explicit_host) else None
    if len(allowed_hosts) == 1:
        return allowed_hosts[0]
    return None


def _teams_target_error(action_id: str) -> Dict[str, Any]:
    return {
        "ok": False,
        "action": action_id,
        "summary": "A registered Microsoft Teams target device could not be resolved.",
        "details": {
            "error_code": "teams_target_host_not_resolved",
            "error_message": "Select a target_host from the caller's registered allowed_hosts.",
        },
        "evidence": [],
        "recommendations": ["Fetch registered devices from Entra and select an allowed host."],
        "target_host": "",
        "mode": os.environ.get("ENDPOINT_MODE", "winrm"),
    }


def _simulate_execution(action_id: str, payload: dict) -> dict:
    """Internal execution logic handling registry mapping."""
    timestamp = _utcnow_iso()

    result = {
        "status": "simulated_success",
        "action_id": action_id,
        "timestamp": timestamp,
        "details": {}
    }

    if action_id.startswith("slack.") and action_id != "slack.authorize_requester_admin" and _is_slack_admin_auth_enforced(payload):
        auth = _authorize_slack_requester(payload)
        if not auth.get("authorized"):
            result["status"] = "failure"
            result["error"] = auth.get("error") or "Requester is not authorized for Slack actions."
            result["http_status"] = 403
            result["details"] = {
                "error_message": result["error"],
                "diagnosis_code": auth.get("diagnosis_code"),
                "requester_identifier": auth.get("requester_identifier"),
                "admin_group_name": auth.get("admin_group_name"),
                "requester_found": auth.get("requester_found"),
                "requester_enabled": auth.get("requester_enabled"),
                "admin_authorized": False,
            }
            result["raw_response"] = auth.get("raw_response") or auth
            result["integration_target"] = "entra_id"
            result["execution_type"] = "entra_graph"
            return result

        payload.setdefault("requester_admin_authorized", True)
        payload.setdefault("requester_admin_group_name", auth.get("admin_group_name"))
        payload.setdefault("requester_user_id", auth.get("requester_user_id"))

    # ----------------------------------------------------------------------------------
    # Existing SharePoint / OneDrive / SFS logic
    # ----------------------------------------------------------------------------------
    if action_id == "sharepoint.resend_guest_invite":
        target = payload.get("target_email")
        result["details"] = f"Guest invitation resent to the external user's email address: {target}."

    elif action_id == "sharepoint.validate_permission_assignment":
        target = payload.get("target_email")
        result["details"] = f"Validated permissions for {target}. Found missing read access and applied correct policy."

    elif action_id == "sharepoint.check_external_sharing_enabled":
        site_url = payload.get("site_url")
        result["details"] = f"Checked external sharing settings for site {site_url}. External sharing is ENABLED."

    elif action_id == "sharepoint.get_site_owner_details":
        site_url = payload.get("site_url")
        result["details"] = f"Retrieved site owners for {site_url} from AvePoint: admin@domain.com."

    elif action_id == "sharepoint.route_requester_to_site_owner":
        site_url = payload.get("site_url")
        requester = payload.get("requester_email")
        result["details"] = f"Emailed site owners for {site_url} on behalf of {requester} to request access."

    elif action_id == "sharepoint.delete_site_support":
        site_url = payload.get("site_url")
        result["details"] = f"Escalated site deletion request for {site_url} to SharePoint governance admins."

    elif action_id == "teams.collect_client_diagnostics":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_teams_target_host(payload)
        endpoint_result = (
            windows_endpoint_adapter.collect_teams_diagnostics(target_host)
            if target_host
            else _teams_target_error(action_id)
        )
        _set_endpoint_result(
            result,
            endpoint_result,
            execution_transport="mini_agent_file_queue",
        )

    elif action_id == "teams.clear_cache":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_teams_target_host(payload)
        endpoint_result = (
            windows_endpoint_adapter.clear_teams_cache(target_host)
            if target_host
            else _teams_target_error(action_id)
        )
        _set_endpoint_result(
            result,
            endpoint_result,
            execution_transport="mini_agent_file_queue",
        )

    elif action_id == "teams.reinstall_client":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_teams_target_host(payload)
        endpoint_result = (
            windows_endpoint_adapter.reinstall_teams_client(target_host)
            if target_host
            else _teams_target_error(action_id)
        )
        _set_endpoint_result(
            result,
            endpoint_result,
            execution_transport="direct_admin_winrm",
        )

    elif action_id == "teams.verify_client_health":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_teams_target_host(payload)
        endpoint_result = (
            windows_endpoint_adapter.verify_teams_client_health(target_host)
            if target_host
            else _teams_target_error(action_id)
        )
        _set_endpoint_result(
            result,
            endpoint_result,
            execution_transport="mini_agent_file_queue",
        )

    elif action_id == "onedrive.collect_local_sync_diagnostics":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        endpoint_result = windows_endpoint_adapter.collect_onedrive_diagnostics(target_host)
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.restart_sync":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        endpoint_result = windows_endpoint_adapter.restart_onedrive(target_host)
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.clear_office_cache":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        endpoint_result = windows_endpoint_adapter.clear_office_cache(target_host)
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.close_safe_locking_apps":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        allowed_processes = payload.get("allowed_processes")
        endpoint_result = windows_endpoint_adapter.close_safe_locking_apps(target_host, allowed_processes)
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.verify_local_sync_health":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        endpoint_result = windows_endpoint_adapter.verify_onedrive_local_health(target_host)
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.processing_changes_auto_fix":
        from collab_chat.integrations.windows_endpoint_adapter import windows_endpoint_adapter

        target_host = _resolve_target_host(payload)
        close_apps_first = _to_bool(payload.get("close_apps_first", True), default=True)
        endpoint_result = windows_endpoint_adapter.processing_changes_auto_fix(
            target_host=target_host,
            close_apps_first=close_apps_first,
        )
        _set_endpoint_result(result, endpoint_result)

    elif action_id == "onedrive.check_cloud_quota":
        from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter

        user_id = payload.get("target_user_id")
        graph_result = ms_graph_adapter.check_cloud_quota(user_id)

        if graph_result.get("success") is True:
            result["status"] = "success"
            graph_data = graph_result.get("data") or {}
            result["data"] = graph_data
            result["details"] = {
                "data": graph_data,
                "quota": graph_data.get("quota", {}),
            }
        else:
            _set_adapter_failure(result, graph_result, "Graph API call failed")

        result["integration_target"] = "microsoft_graph"
        result["execution_type"] = "graph_api"
        result["raw_response"] = graph_result

    elif action_id == "onedrive.upload_small_test_file":
        from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter

        user_id = payload.get("target_user_id")
        folder = payload.get("upload_folder_path", "Agent_Test_Uploads")
        graph_result = ms_graph_adapter.upload_small_test_file(user_id, folder)

        if graph_result.get("success") is True:
            result["status"] = "success"
            result["details"] = {"data": graph_result.get("data")}
        else:
            _set_adapter_failure(result, graph_result, "Graph API call failed")

        result["integration_target"] = "microsoft_graph"
        result["execution_type"] = "graph_api"
        result["raw_response"] = graph_result

    elif action_id == "onedrive.validate_path_and_filename":
        from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter

        user_id = payload.get("target_user_id")
        path = payload.get("target_file_path", "/")
        graph_result = ms_graph_adapter.check_drive_item_metadata(user_id, path)

        if graph_result.get("success") is True:
            result["status"] = "success"
            result["details"] = {"data": graph_result.get("data")}
        else:
            _set_adapter_failure(result, graph_result, "Graph API call failed")

        result["integration_target"] = "microsoft_graph"
        result["execution_type"] = "graph_api"
        result["raw_response"] = graph_result

    elif action_id == "onedrive.reset_client_guidance":
        result = _guided_manual_result(
            action_id,
            "Please open your command prompt and run: `%localappdata%\\Microsoft\\OneDrive\\OneDrive.exe /reset` to clear the local sync database.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.pause_resume_sync_guidance":
        result = _guided_manual_result(
            action_id,
            "Please right-click the OneDrive icon, select 'Pause syncing', wait 2 minutes, and select 'Resume syncing'.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.unlink_relink_guidance":
        result = _guided_manual_result(
            action_id,
            "Please open OneDrive Settings > Account > 'Unlink this PC'. Once unlinked, sign in again to re-sync.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.close_locking_apps_guidance":
        result = _guided_manual_result(
            action_id,
            "Please close all Office applications or backup tools that might be keeping your files locked.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.clear_office_upload_cache_guidance":
        result = _guided_manual_result(
            action_id,
            "Please clear the Office cache by navigating to `%localappdata%\\Microsoft\\Office\\16.0\\OfficeFileCache` and deleting the contents.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.reinstall_onedrive_guidance":
        result = _guided_manual_result(
            action_id,
            "Please uninstall OneDrive via 'Add or remove programs', download the latest version, and reinstall.",
            "guided_manual_local_device",
        )

    elif action_id == "onedrive.repair_office_guidance":
        result = _guided_manual_result(
            action_id,
            "Please navigate to 'Add or remove programs', find Microsoft Office, and run 'Quick Repair'.",
            "guided_manual_local_device",
        )

    elif action_id == "slack.recheck_channel_membership":
        user_email = payload.get("target_email") or payload.get("user_email")
        channel = payload.get("channel_name")
        result = _guided_manual_result(
            action_id,
            f"Channel membership recheck for {user_email} in #{channel} should be completed by a Slack admin workflow.",
            "manual_provisioning_workflow",
            extras={
                "target_email": user_email,
                "channel_name": channel,
                "diagnosis_code": "channel_membership_admin_recheck_required",
                "steps": [
                    "Confirm the user is active in the workspace.",
                    "Confirm the channel exists and user has permission to be invited.",
                    "Invite/add the user to the channel via approved admin path.",
                    "Ask the user to verify channel visibility and posting access.",
                ],
            },
        )

    elif action_id.startswith("sfs."):
        from collab_chat.integrations.sfs_adapter import sfs_adapter

        adapter_result = sfs_adapter.execute(action_id, payload)
        result["details"] = adapter_result
        result["raw_response"] = adapter_result
        if adapter_result.get("ok"):
            result["status"] = "success"
        else:
            result["status"] = "failure"
            result["error"] = adapter_result.get("summary")
            result["http_status"] = 400

    # ----------------------------------------------------------------------------------
    # Slack Flow Group 1 - User Access & Provisioning
    # ----------------------------------------------------------------------------------
    elif action_id == "slack.authorize_requester_admin":
        auth = _authorize_slack_requester(payload)
        result["integration_target"] = "entra_id"
        result["execution_type"] = "entra_graph"
        if auth.get("authorized"):
            result["status"] = "success"
        else:
            result["status"] = "failure"
            result["error"] = auth.get("error") or "Requester is not authorized for Slack actions."
            result["http_status"] = 403
        result["details"] = auth
        result["raw_response"] = auth.get("raw_response")

    elif action_id == "slack.validate_entra_group_membership":
        from collab_chat.integrations.entra_adapter import entra_adapter

        identifier = payload.get("target_email") or payload.get("target_upn")
        expected_group = payload.get("expected_entra_group_name")
        enabled_res = entra_adapter.check_user_enabled(identifier)

        if not enabled_res.get("success"):
            _set_adapter_failure(result, enabled_res, "Entra lookup failed")
        else:
            identity = enabled_res.get("data", {})
            user = identity.get("user") or {}
            found = bool(identity.get("found"))
            enabled = bool(identity.get("enabled"))

            group_res = None
            is_member = False
            if found and expected_group:
                group_res = entra_adapter.is_user_in_group(user.get("id", ""), expected_group)
                if not group_res.get("success"):
                    _set_adapter_failure(result, group_res, "Entra group membership check failed")
                else:
                    is_member = bool(group_res.get("data", {}).get("is_member"))

            if result.get("status") != "failure":
                result["status"] = "success"
                result["details"] = {
                    "identifier": identifier,
                    "user_found": found,
                    "user_enabled": enabled,
                    "expected_entra_group_name": expected_group,
                    "group_membership_valid": is_member,
                    "diagnosis_code": "missing_entra_group_membership" if found and expected_group and not is_member else "entra_group_membership_ok",
                    "entra_user": user,
                }
                result["raw_response"] = {
                    "identity": enabled_res,
                    "group": group_res,
                }

        result["integration_target"] = "entra_id"
        result["execution_type"] = "entra_graph"

    elif action_id == "slack.check_entra_user_enabled":
        from collab_chat.integrations.entra_adapter import entra_adapter

        identifier = payload.get("target_email") or payload.get("target_upn")
        enabled_res = entra_adapter.check_user_enabled(identifier)

        if enabled_res.get("success"):
            data = enabled_res.get("data", {})
            result["status"] = "success"
            result["details"] = {
                "identifier": identifier,
                "user_found": bool(data.get("found")),
                "user_enabled": bool(data.get("enabled")),
                "entra_user": data.get("user"),
                "diagnosis_code": "disabled_or_misaligned_entra_identity" if data.get("found") and not data.get("enabled") else "entra_user_enabled_or_missing",
            }
            result["raw_response"] = enabled_res
        else:
            _set_adapter_failure(result, enabled_res, "Entra user enabled check failed")

        result["integration_target"] = "entra_id"
        result["execution_type"] = "entra_graph"

    elif action_id == "slack.validate_entra_email_alignment":
        from collab_chat.integrations.entra_adapter import entra_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        target_upn = (payload.get("target_upn") or target_email).strip().lower()
        lookup_res = entra_adapter.check_user_enabled(target_upn or target_email)

        if lookup_res.get("success"):
            data = lookup_res.get("data", {})
            user = data.get("user") or {}
            entra_mail = (user.get("mail") or "").strip().lower()
            entra_upn = (user.get("userPrincipalName") or "").strip().lower()
            email_aligned = bool(target_email and target_email in {entra_mail, entra_upn})
            upn_aligned = bool(target_upn and target_upn == entra_upn)
            alignment_ok = email_aligned or upn_aligned

            result["status"] = "success"
            result["details"] = {
                "user_found": bool(data.get("found")),
                "target_email": target_email,
                "target_upn": target_upn,
                "entra_mail": entra_mail,
                "entra_upn": entra_upn,
                "alignment_ok": alignment_ok,
                "diagnosis_code": "email_mismatch_blocking_provisioning" if data.get("found") and not alignment_ok else "entra_email_alignment_ok_or_user_missing",
            }
            result["raw_response"] = lookup_res
        else:
            _set_adapter_failure(result, lookup_res, "Entra email alignment check failed")

        result["integration_target"] = "entra_id"
        result["execution_type"] = "entra_graph"

    elif action_id == "slack.lookup_slack_user_by_email":
        from collab_chat.integrations.slack_adapter import slack_adapter

        target_email = payload.get("target_email")
        slack_res = slack_adapter.lookup_user_by_email(target_email)

        if slack_res.get("success"):
            user = (slack_res.get("data") or {}).get("user")
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": bool(user),
                "slack_user_id": (user or {}).get("id"),
                "slack_user": user,
                "diagnosis_code": "slack_user_missing" if not user else "slack_user_found",
            }
            result["raw_response"] = slack_res
        elif (slack_res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": False,
                "slack_user_id": None,
                "slack_user": None,
                "diagnosis_code": "slack_user_missing",
            }
            result["raw_response"] = slack_res
        else:
            _set_adapter_failure(result, slack_res, "Slack user lookup failed")

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id == "slack.check_slack_user_active_state":
        from collab_chat.integrations.slack_adapter import slack_adapter

        target_email = payload.get("target_email")
        slack_res = slack_adapter.lookup_user_by_email(target_email)

        if slack_res.get("success"):
            user = (slack_res.get("data") or {}).get("user")
            found = bool(user)
            deleted = bool((user or {}).get("deleted"))
            active = found and not deleted
            diagnosis_code = "slack_user_missing"
            if found and deleted:
                diagnosis_code = "slack_user_deactivated"
            elif active:
                diagnosis_code = "slack_user_active"

            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": found,
                "active": active,
                "deactivated": deleted,
                "slack_user": user,
                "diagnosis_code": diagnosis_code,
            }
            result["raw_response"] = slack_res
        elif (slack_res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": False,
                "active": False,
                "deactivated": False,
                "slack_user": None,
                "diagnosis_code": "slack_user_missing",
            }
            result["raw_response"] = slack_res
        else:
            _set_adapter_failure(result, slack_res, "Slack user state check failed")

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id == "slack.diagnose_slack_provisioning_issue":
        from collab_chat.integrations.entra_adapter import entra_adapter
        from collab_chat.integrations.slack_adapter import slack_adapter

        target_email = payload.get("target_email")
        target_upn = payload.get("target_upn") or target_email
        expected_group = (
            (payload.get("expected_entra_group_name") or "").strip()
            or os.environ.get("SLACK_EXPECTED_ACCESS_GROUP", SLACK_EXPECTED_ACCESS_GROUP)
        )
        expected_workspace = payload.get("workspace_name")

        identity_res = entra_adapter.check_user_enabled(target_upn or target_email)
        if not identity_res.get("success"):
            _set_adapter_failure(result, identity_res, "Provisioning diagnosis failed during Entra lookup")
        else:
            identity = identity_res.get("data", {})
            entra_user = identity.get("user") or {}
            entra_found = bool(identity.get("found"))
            entra_enabled = bool(identity.get("enabled"))

            group_res = None
            group_member = None
            if entra_found and expected_group:
                group_res = entra_adapter.is_user_in_group(entra_user.get("id", ""), expected_group)
                if group_res.get("success"):
                    group_member = bool(group_res.get("data", {}).get("is_member"))
                else:
                    _set_adapter_failure(result, group_res, "Provisioning diagnosis failed during Entra group check")

            slack_res = slack_adapter.lookup_user_by_email(target_email) if target_email else {
                "success": False,
                "error": "target_email is required for Slack lookup",
                "http_status": 400,
                "integration": "slack_api",
                "data": None,
            }

            if result.get("status") != "failure":
                slack_user = None
                slack_found = False
                slack_active = False
                slack_error = None

                if slack_res.get("success"):
                    slack_user = (slack_res.get("data") or {}).get("user")
                    slack_found = bool(slack_user)
                    slack_active = slack_found and not bool((slack_user or {}).get("deleted"))
                elif (slack_res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
                    slack_found = False
                    slack_active = False
                else:
                    slack_error = slack_res.get("error")

                slack_email = ((slack_user or {}).get("profile") or {}).get("email", "")
                email_mismatch = bool(target_email and slack_email and target_email.lower() != slack_email.lower())

                diagnosis_code = "provisioning_looks_ok"
                requires_admin_action = False
                if not entra_found:
                    diagnosis_code = "disabled_or_misaligned_entra_identity"
                    requires_admin_action = True
                elif not entra_enabled:
                    diagnosis_code = "disabled_or_misaligned_entra_identity"
                    requires_admin_action = True
                elif expected_group and group_member is False:
                    diagnosis_code = "missing_entra_group_membership"
                    requires_admin_action = True
                elif not slack_found:
                    diagnosis_code = "slack_user_missing"
                    requires_admin_action = True
                elif not slack_active:
                    diagnosis_code = "slack_user_deactivated"
                    requires_admin_action = True
                elif email_mismatch:
                    diagnosis_code = "email_mismatch_blocking_provisioning"
                    requires_admin_action = True

                result["status"] = "success"
                result["details"] = {
                    "target_email": target_email,
                    "target_upn": target_upn,
                    "expected_workspace": expected_workspace,
                    "expected_entra_group_name": expected_group,
                    "entra_user_found": entra_found,
                    "entra_user_enabled": entra_enabled,
                    "entra_group_member": group_member,
                    "slack_user_found": slack_found,
                    "slack_user_active": slack_active,
                    "slack_email": slack_email,
                    "email_mismatch": email_mismatch,
                    "diagnosis_code": diagnosis_code,
                    "requires_admin_action": requires_admin_action,
                    "slack_error": slack_error,
                }
                result["raw_response"] = {
                    "entra_identity": identity_res,
                    "entra_group": group_res,
                    "slack_lookup": slack_res,
                }

        result["integration_target"] = "entra_id+slack_api"
        result["execution_type"] = "hybrid"

    elif action_id == "slack.add_user_to_expected_entra_group":
        from collab_chat.integrations.entra_adapter import entra_adapter

        identifier = (payload.get("target_email") or payload.get("target_upn") or "").strip()
        expected_group = (
            (payload.get("expected_entra_group_name") or "").strip()
            or os.environ.get("SLACK_EXPECTED_ACCESS_GROUP", SLACK_EXPECTED_ACCESS_GROUP)
        )

        if not identifier:
            result["status"] = "failure"
            result["http_status"] = 400
            result["error"] = "target_email_or_upn_required"
            result["details"] = {
                "error_message": "target_email or target_upn is required to add user to expected Entra group."
            }
        elif not expected_group:
            result["status"] = "failure"
            result["http_status"] = 400
            result["error"] = "expected_group_required"
            result["details"] = {
                "error_message": "expected_entra_group_name is required."
            }
        else:
            user_res = entra_adapter.check_user_enabled(identifier)
            if not user_res.get("success"):
                _set_adapter_failure(result, user_res, "Entra user lookup failed")
            else:
                data = user_res.get("data") or {}
                user = data.get("user") or {}
                found = bool(data.get("found"))
                enabled = bool(data.get("enabled"))
                user_id = str(user.get("id") or "").strip()

                if not found or not enabled or not user_id:
                    result["status"] = "failure"
                    result["http_status"] = 404
                    result["error"] = "target_user_not_active"
                    result["details"] = {
                        "target_identifier": identifier,
                        "target_user_found": found,
                        "target_user_enabled": enabled,
                        "expected_entra_group_name": expected_group,
                        "diagnosis_code": "disabled_or_misaligned_entra_identity",
                    }
                    result["raw_response"] = {"target_user": user_res}
                else:
                    membership_res = entra_adapter.is_user_in_group(user_id, expected_group)
                    if not membership_res.get("success"):
                        _set_adapter_failure(result, membership_res, "Entra membership pre-check failed")
                        result["raw_response"] = {
                            "target_user": user_res,
                            "membership": membership_res,
                        }
                    else:
                        already_member = bool((membership_res.get("data") or {}).get("is_member"))
                        if already_member:
                            result["status"] = "success"
                            result["details"] = {
                                "target_identifier": identifier,
                                "target_user_id": user_id,
                                "target_user_found": True,
                                "target_user_enabled": True,
                                "expected_entra_group_name": expected_group,
                                "group_member_before": True,
                                "group_member_after": True,
                                "added_to_group": False,
                                "already_member": True,
                                "diagnosis_code": "already_in_expected_group",
                            }
                            result["raw_response"] = {
                                "target_user": user_res,
                                "membership": membership_res,
                            }
                        else:
                            add_res = entra_adapter.add_user_to_group(user_id, expected_group)
                            if not add_res.get("success"):
                                _set_adapter_failure(result, add_res, "Entra group-add failed")
                                result["raw_response"] = {
                                    "target_user": user_res,
                                    "membership": membership_res,
                                    "add": add_res,
                                }
                            else:
                                add_data = add_res.get("data") or {}
                                result["status"] = "success"
                                result["details"] = {
                                    "target_identifier": identifier,
                                    "target_user_id": user_id,
                                    "target_user_found": True,
                                    "target_user_enabled": True,
                                    "expected_entra_group_name": expected_group,
                                    "group_member_before": False,
                                    "group_member_after": True,
                                    "added_to_group": bool(add_data.get("added")),
                                    "already_member": bool(add_data.get("already_member")),
                                    "diagnosis_code": "added_to_expected_group",
                                }
                                result["raw_response"] = {
                                    "target_user": user_res,
                                    "membership": membership_res,
                                    "add": add_res,
                                }

        result["integration_target"] = "entra_id"
        result["execution_type"] = "entra_graph"

    elif action_id == "slack.route_provisioning_correction_guidance":
        diagnosis_code = payload.get("diagnosis_code", "provisioning_validation_required")
        result = _guided_manual_result(
            action_id,
            "Slack provisioning correction requires admin-side identity validation and group correction."
            " Please validate Entra user state, group membership, and Slack account status before reprovisioning.",
            "manual_provisioning_workflow",
            extras={
                "diagnosis_code": diagnosis_code,
                "steps": [
                    "Confirm user exists and is enabled in Entra.",
                    "Validate membership in the expected Slack access group.",
                    "Confirm Slack account state (missing/deactivated/active).",
                    "If email mismatch exists, align UPN/mail and retry provisioning.",
                    "If still blocked, escalate to Slack/identity administrators.",
                ],
            },
        )

    # ----------------------------------------------------------------------------------
    # Slack Flow Group 2 - Channel Management
    # ----------------------------------------------------------------------------------
    elif action_id == "slack.check_channel_name_availability":
        from collab_chat.integrations.slack_adapter import slack_adapter

        channel_name = payload.get("channel_name")
        slack_res = slack_adapter.check_channel_exists(channel_name)

        if slack_res.get("success"):
            exists = bool((slack_res.get("data") or {}).get("exists"))
            result["status"] = "success"
            result["details"] = {
                "channel_name": channel_name,
                "available": not exists,
                "exists": exists,
                "existing_channel": (slack_res.get("data") or {}).get("channel"),
                "diagnosis_code": "channel_name_conflict" if exists else "channel_name_available",
            }
            result["raw_response"] = slack_res
        else:
            _set_adapter_failure(result, slack_res, "Slack channel availability check failed")

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id in {"slack.create_public_channel", "slack.create_private_channel"}:
        from collab_chat.integrations.slack_adapter import slack_adapter

        channel_name = payload.get("channel_name")
        creator_email = (payload.get("creator_email") or "").strip().lower()
        is_private = action_id == "slack.create_private_channel"
        visibility = "private" if is_private else "public"

        availability_res = slack_adapter.check_channel_exists(channel_name)
        if availability_res.get("success") and (availability_res.get("data") or {}).get("exists"):
            result["status"] = "success"
            result["details"] = {
                "channel_name": channel_name,
                "channel_created": False,
                "created": False,
                "conflict": True,
                "visibility": visibility,
                "is_private": is_private,
                "is_public": not is_private,
                "diagnosis_code": "channel_name_conflict",
                "existing_channel": (availability_res.get("data") or {}).get("channel"),
                "summary": f"Channel name '{channel_name}' is already taken. Please provide a different channel name.",
                "next_question": "What channel name should I use instead?",
            }
            result["raw_response"] = {"availability": availability_res}
        elif not availability_res.get("success"):
            _set_adapter_failure(result, availability_res, "Slack channel availability pre-check failed")
        else:
            create_res = slack_adapter.create_channel(channel_name, is_private=is_private)
            if create_res.get("success"):
                channel = (create_res.get("data") or {}).get("channel") or {}
                result["status"] = "success"
                result["details"] = {
                    "channel_name": channel_name,
                    "channel_created": True,
                    "created": True,
                    "channel_id": channel.get("id"),
                    "visibility": visibility,
                    "is_private": bool(channel.get("is_private", is_private)),
                    "is_public": not bool(channel.get("is_private", is_private)),
                    "channel": channel,
                    "diagnosis_code": "channel_created",
                    "summary": (
                        f"I have created the {visibility} channel #{channel_name}. "
                        "Whom do you want me to add as channel manager (email)?"
                        if not creator_email
                        else f"I have created the {visibility} channel #{channel_name}."
                    ),
                    "next_question": (
                        "Whom do you want me to add as channel manager (email)?"
                        if not creator_email
                        else None
                    ),
                }
                result["raw_response"] = {
                    "availability": availability_res,
                    "create": create_res,
                }
            else:
                _set_adapter_failure(result, create_res, "Slack channel create failed")
                result["raw_response"] = {
                    "availability": availability_res,
                    "create": create_res,
                }

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id == "slack.invite_creator_to_channel":
        from collab_chat.integrations.slack_adapter import slack_adapter

        channel_id = payload.get("channel_id")
        creator_user_id = payload.get("creator_user_id")
        creator_email = payload.get("creator_email")

        lookup_res = None
        if not creator_user_id and creator_email:
            lookup_res = slack_adapter.lookup_user_by_email(creator_email)
            if lookup_res.get("success"):
                creator = (lookup_res.get("data") or {}).get("user") or {}
                creator_user_id = creator.get("id")
            elif (lookup_res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
                creator_user_id = None
            else:
                _set_adapter_failure(result, lookup_res, "Slack creator lookup failed")

        if result.get("status") != "failure" and not creator_user_id:
            result["status"] = "failure"
            result["details"] = {
                "error_message": "Creator Slack user ID could not be resolved.",
                "creator_email": creator_email,
                "diagnosis_code": "creator_identity_unresolved",
                "summary": "I created the channel. Whom do you want me to add to the channel?",
                "next_question": "Whom do you want me to add to the channel (email)?",
            }
            result["error"] = "creator_not_found"
            result["http_status"] = 404

        if result.get("status") != "failure":
            invite_res = slack_adapter.invite_user_to_channel(channel_id=channel_id, user_id=creator_user_id)
            if invite_res.get("success"):
                result["status"] = "success"
                result["details"] = {
                    "channel_id": channel_id,
                    "creator_email": creator_email,
                    "creator_user_id": creator_user_id,
                    "invited": True,
                    "diagnosis_code": "creator_invited_to_channel",
                    "membership_state": "added_to_channel",
                    "invite_delivery_mode": "in_app_direct_membership",
                    "requires_email_acceptance": False,
                }
                result["raw_response"] = {
                    "lookup": lookup_res,
                    "invite": invite_res,
                }
            elif (invite_res.get("error") or "").lower() == "already_in_channel":
                result["status"] = "success"
                result["details"] = {
                    "channel_id": channel_id,
                    "creator_email": creator_email,
                    "creator_user_id": creator_user_id,
                    "invited": False,
                    "already_in_channel": True,
                    "diagnosis_code": "creator_already_member",
                    "membership_state": "already_member",
                    "invite_delivery_mode": "in_app_direct_membership",
                    "requires_email_acceptance": False,
                }
                result["raw_response"] = {
                    "lookup": lookup_res,
                    "invite": invite_res,
                }
            else:
                _set_adapter_failure(result, invite_res, "Slack channel invite failed")

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id == "slack.get_channel_details":
        from collab_chat.integrations.slack_adapter import slack_adapter

        channel_id = payload.get("channel_id")
        requested_channel_name = payload.get("channel_name")

        if not channel_id and requested_channel_name:
            exists_res = slack_adapter.check_channel_exists(requested_channel_name)
            if exists_res.get("success"):
                matched = (exists_res.get("data") or {}).get("channel") or {}
                channel_id = matched.get("id")
                if not channel_id:
                    result["status"] = "success"
                    result["details"] = {
                        "channel_found": False,
                        "channel_name": requested_channel_name,
                        "channel_id": None,
                        "channel": None,
                        "diagnosis_code": "channel_not_found",
                    }
                    result["raw_response"] = {"exists": exists_res}
            else:
                _set_adapter_failure(result, exists_res, "Slack channel details pre-check failed")

        if result.get("status") != "failure" and channel_id:
            info_res = slack_adapter.get_channel_info(channel_id)
            if info_res.get("success"):
                channel = (info_res.get("data") or {}).get("channel")
                resolved_channel_name = requested_channel_name or ((channel or {}).get("name"))
                result["status"] = "success"
                result["details"] = {
                    "channel_found": bool(channel),
                    "channel_id": channel_id,
                    "channel_name": resolved_channel_name,
                    "channel": channel,
                    "diagnosis_code": "channel_details_retrieved" if channel else "channel_not_found",
                }
                result["raw_response"] = {"info": info_res}
            else:
                _set_adapter_failure(result, info_res, "Slack channel details lookup failed")

        result["integration_target"] = "slack_api"
        result["execution_type"] = "slack_api"

    elif action_id == "slack.route_channel_name_conflict_guidance":
        channel_name = payload.get("channel_name")
        result = _guided_manual_result(
            action_id,
            f"The channel name '{channel_name}' is already in use. Choose a different name and retry channel creation.",
            "manual_provisioning_workflow",
            extras={
                "channel_name": channel_name,
                "diagnosis_code": "channel_name_conflict",
                "steps": [
                    "Try a unique channel name (for example with team or project suffix).",
                    "Re-run channel availability check.",
                    "Create channel once availability is confirmed.",
                ],
            },
        )

    # ----------------------------------------------------------------------------------
    # Slack Flow Group 3 - Workflow Builder Access & Automation Issues
    # ----------------------------------------------------------------------------------
    elif action_id == "slack.diagnose_workflow_builder_access":
        from collab_chat.integrations.slack_adapter import slack_adapter

        target_email = payload.get("target_email")
        issue_subtype = payload.get("workflow_issue_subtype", "workflow_access_delay")
        can_see_workflows_menu = payload.get("can_see_workflows_menu")
        reported_delay_hours = float(payload.get("reported_delay_hours", 0) or 0)
        workspace_plan = payload.get("workspace_plan", "unknown")
        needs_navigation_only = bool(payload.get("needs_navigation_only", False))

        auth_res = slack_adapter.auth_test()
        if not auth_res.get("success"):
            _set_adapter_failure(result, auth_res, "Slack workflow diagnosis failed during auth test")
        else:
            user_res = slack_adapter.lookup_user_by_email(target_email) if target_email else {
                "success": False,
                "error": "target_email is required for workflow diagnosis",
                "http_status": 400,
                "integration": "slack_api",
                "data": None,
            }

            user_found = False
            if user_res.get("success"):
                user_found = bool((user_res.get("data") or {}).get("user"))
            elif (user_res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
                user_found = False
            else:
                _set_adapter_failure(result, user_res, "Slack workflow diagnosis failed during user lookup")

            if result.get("status") != "failure":
                diagnosis_code = "workflow_creation_or_publish_guidance_needed"
                requires_admin_action = False

                if not user_found:
                    diagnosis_code = "provisioning_or_membership_issue"
                    requires_admin_action = True
                elif issue_subtype == "workflow_access_delay" and reported_delay_hours < 24:
                    diagnosis_code = "workflow_access_propagation_wait"
                elif can_see_workflows_menu is False:
                    diagnosis_code = "workflow_menu_not_visible_permission_or_plan"
                    requires_admin_action = True
                elif needs_navigation_only:
                    diagnosis_code = "workflow_navigation_guidance_needed"

                result["status"] = "success"
                result["details"] = {
                    "target_email": target_email,
                    "workflow_issue_subtype": issue_subtype,
                    "can_see_workflows_menu": can_see_workflows_menu,
                    "reported_delay_hours": reported_delay_hours,
                    "workspace_plan": workspace_plan,
                    "user_found": user_found,
                    "requires_admin_action": requires_admin_action,
                    "diagnosis_code": diagnosis_code,
                }
                result["raw_response"] = {
                    "auth": auth_res,
                    "user": user_res,
                }

        result["integration_target"] = "slack_api+slack_workflow_guidance"
        result["execution_type"] = "hybrid"

    elif action_id == "slack.provide_workflow_builder_navigation_guidance":
        result = _guided_manual_result(
            action_id,
            "In Slack, open More > Workflows, then select templates or build from scratch based on your requirement.",
            "slack_workflow_guidance",
            extras={
                "diagnosis_code": "workflow_navigation_guidance_needed",
                "steps": [
                    "Open Slack desktop/web client.",
                    "Click More in the left nav.",
                    "Open Workflows.",
                    "Choose template or start new workflow.",
                    "Save and publish once configured.",
                ],
            },
        )

    elif action_id == "slack.provide_workflow_creation_guidance":
        result = _guided_manual_result(
            action_id,
            "Use Workflow Builder templates or create a custom workflow, then validate triggers and publish.",
            "slack_workflow_guidance",
            extras={
                "diagnosis_code": "workflow_creation_or_publish_guidance_needed",
                "steps": [
                    "Choose a workflow template close to your scenario.",
                    "Configure trigger, steps, and destination channel.",
                    "Validate permissions for all required apps.",
                    "Publish and run a small test.",
                ],
            },
        )

    elif action_id == "slack.route_workflow_access_wait_guidance":
        result = _guided_manual_result(
            action_id,
            "Workflow Builder access can take up to 24 hours after provisioning or entitlement changes."
            " Please retry after propagation and escalate only if still blocked.",
            "slack_workflow_guidance",
            extras={
                "diagnosis_code": "workflow_access_propagation_wait",
                "steps": [
                    "Wait for up to 24 hours from entitlement/provisioning update.",
                    "Sign out/in to refresh workspace grants.",
                    "Re-check Workflows menu visibility.",
                    "Escalate to Slack admin if still unavailable.",
                ],
            },
        )

    # ----------------------------------------------------------------------------------
    # Webex Flow Group - Access, Scheduling, Recordings, Integrations
    # ----------------------------------------------------------------------------------
    elif action_id == "webex.lookup_user_by_email":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = payload.get("target_email") or payload.get("host_email")
        webex_res = webex_adapter.lookup_user_by_email(target_email)
        if webex_res.get("success"):
            user = (webex_res.get("data") or {}).get("user")
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": bool((webex_res.get("data") or {}).get("found")),
                "webex_user_id": (user or {}).get("id"),
                "webex_user": user,
                "user_status": (user or {}).get("status"),
                "diagnosis_code": (webex_res.get("data") or {}).get("diagnosis_code", "webex_user_lookup_completed"),
            }
            result["raw_response"] = webex_res
        else:
            _set_adapter_failure(result, webex_res, "Webex user lookup failed")

        result["integration_target"] = "webex_api"
        result["execution_type"] = "webex_api"

    elif action_id == "webex.check_host_entitlement":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = payload.get("target_email") or payload.get("host_email")
        webex_res = webex_adapter.check_host_entitlement(target_email)
        if webex_res.get("success"):
            data = webex_res.get("data") or {}
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": bool(data.get("found")),
                "host_entitled": data.get("host_entitled"),
                "confidence": data.get("confidence"),
                "note": data.get("note"),
                "diagnosis_code": data.get("diagnosis_code", "host_entitlement_checked"),
                "webex_user": data.get("user"),
            }
            result["raw_response"] = webex_res
        else:
            _set_adapter_failure(result, webex_res, "Webex host entitlement check failed")

        result["integration_target"] = "webex_api"
        result["execution_type"] = "webex_api"

    elif action_id == "webex.diagnose_host_access_issue":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = (payload.get("target_email") or payload.get("host_email") or "").strip().lower()
        organizer_email = (payload.get("organizer_email") or "").strip().lower()

        lookup_res = webex_adapter.lookup_user_by_email(target_email)
        if not lookup_res.get("success"):
            _set_adapter_failure(result, lookup_res, "Host access diagnosis failed during Webex identity lookup")
        else:
            user = (lookup_res.get("data") or {}).get("user")
            user_found = bool((lookup_res.get("data") or {}).get("found"))
            entitlement_res = webex_adapter.check_host_entitlement(target_email) if target_email else None

            if entitlement_res and not entitlement_res.get("success"):
                _set_adapter_failure(result, entitlement_res, "Host access diagnosis failed during entitlement check")
            else:
                host_entitled = None
                entitlement_confidence = None
                if entitlement_res:
                    ent_data = entitlement_res.get("data") or {}
                    host_entitled = ent_data.get("host_entitled")
                    entitlement_confidence = ent_data.get("confidence")

                user_status = str((user or {}).get("status") or "").lower()
                diagnosis_code = "host_access_uncertain"
                requires_admin_action = False

                if not user_found:
                    diagnosis_code = "missing_webex_account"
                    requires_admin_action = True
                elif user_status in {"pending_provisioning", "pending", "invited"}:
                    diagnosis_code = "provisioning_delay"
                    requires_admin_action = False
                elif host_entitled is False:
                    diagnosis_code = "missing_host_entitlement"
                    requires_admin_action = True
                elif organizer_email and target_email and organizer_email != target_email:
                    diagnosis_code = "organizer_mismatch"
                    requires_admin_action = True
                elif host_entitled is True:
                    diagnosis_code = "host_entitlement_present_or_client_side_issue"

                result["status"] = "success"
                result["details"] = {
                    "target_email": target_email,
                    "organizer_email": organizer_email or None,
                    "user_found": user_found,
                    "user_status": (user or {}).get("status"),
                    "host_entitled": host_entitled,
                    "entitlement_confidence": entitlement_confidence,
                    "requires_admin_action": requires_admin_action,
                    "diagnosis_code": diagnosis_code,
                    "webex_user": user,
                }
                result["raw_response"] = {
                    "lookup": lookup_res,
                    "entitlement": entitlement_res,
                }

        result["integration_target"] = "webex_api+identity_diagnostics"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.check_outlook_calendar_context":
        from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        organizer_email = (payload.get("organizer_email") or "").strip().lower()
        graph_res = ms_graph_adapter.get_me()

        if graph_res.get("success"):
            graph_data = graph_res.get("data") or {}
            mailbox_email = (
                (graph_data.get("mail") or graph_data.get("userPrincipalName") or organizer_email or target_email)
                if isinstance(graph_data, dict)
                else (organizer_email or target_email)
            )
            identity_alignment = not (target_email and organizer_email and target_email != organizer_email)
            diagnosis_code = "calendar_context_available"
            if not identity_alignment:
                diagnosis_code = "organizer_mailbox_mismatch"

            result["status"] = "success"
            result["details"] = {
                "target_email": target_email or None,
                "organizer_email": organizer_email or None,
                "graph_context_available": True,
                "mailbox_email": mailbox_email,
                "identity_alignment": identity_alignment,
                "diagnosis_code": diagnosis_code,
            }
            result["raw_response"] = graph_res
        else:
            _set_adapter_failure(result, graph_res, "Graph calendar context check failed")

        result["integration_target"] = "microsoft_graph"
        result["execution_type"] = "graph_api"

    elif action_id == "webex.diagnose_outlook_calendar_integration":
        from collab_chat.integrations.microsoft_graph_adapter import ms_graph_adapter
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        organizer_email = (payload.get("organizer_email") or target_email).strip().lower()

        webex_lookup = webex_adapter.lookup_user_by_email(target_email)
        graph_context = ms_graph_adapter.get_me()

        webex_found = bool(((webex_lookup.get("data") or {}).get("found"))) if webex_lookup.get("success") else False
        webex_user = (webex_lookup.get("data") or {}).get("user") if webex_lookup.get("success") else None
        webex_email = ""
        if isinstance(webex_user, dict):
            emails = webex_user.get("emails") or []
            if isinstance(emails, list) and emails:
                webex_email = str(emails[0]).strip().lower()

        graph_available = bool(graph_context.get("success"))
        graph_data = graph_context.get("data") if graph_available else {}
        mailbox_email = (
            (graph_data or {}).get("mail")
            or (graph_data or {}).get("userPrincipalName")
            or organizer_email
            or target_email
        )

        organizer_mismatch = bool(target_email and organizer_email and target_email != organizer_email)
        identity_mismatch = bool(webex_email and target_email and webex_email != target_email)

        diagnosis_code = "outlook_webex_diagnosis_incomplete"
        requires_admin_action = False
        if organizer_mismatch:
            diagnosis_code = "organizer_mailbox_mismatch"
            requires_admin_action = True
        elif not webex_found:
            diagnosis_code = "missing_webex_account"
            requires_admin_action = True
        elif not graph_available:
            diagnosis_code = "calendar_scope_or_mailbox_access_limitation"
            requires_admin_action = True
        elif identity_mismatch:
            diagnosis_code = "identity_alignment_mismatch"
            requires_admin_action = True
        else:
            diagnosis_code = "likely_webex_scheduler_or_addin_issue"

        result["status"] = "success"
        result["details"] = {
            "target_email": target_email or None,
            "organizer_email": organizer_email or None,
            "webex_user_found": webex_found,
            "webex_email": webex_email or None,
            "graph_context_available": graph_available,
            "mailbox_email": mailbox_email,
            "organizer_mismatch": organizer_mismatch,
            "identity_mismatch": identity_mismatch,
            "requires_admin_action": requires_admin_action,
            "diagnosis_code": diagnosis_code,
        }
        result["raw_response"] = {
            "webex_lookup": webex_lookup,
            "graph_context": graph_context,
        }
        result["integration_target"] = "webex_api+microsoft_graph"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.lookup_recording_status":
        from collab_chat.integrations.webex_adapter import webex_adapter

        host_email = payload.get("host_email") or payload.get("target_email")
        meeting_id = payload.get("meeting_id")
        recording_res = webex_adapter.get_meeting_recordings(host_email=host_email, meeting_id=meeting_id)

        if recording_res.get("success"):
            data = recording_res.get("data") or {}
            items = data.get("items") or []
            statuses = sorted(
                list(
                    {
                        str(item.get("status", "unknown")).lower()
                        for item in items
                        if isinstance(item, dict)
                    }
                )
            )
            diagnosis_code = data.get("diagnosis_code", "recording_lookup_completed")
            if items and "available" in statuses:
                diagnosis_code = "recording_available"
            elif items and "processing" in statuses:
                diagnosis_code = "recording_processing_delay"

            result["status"] = "success"
            result["details"] = {
                "host_email": host_email,
                "meeting_id": meeting_id,
                "recordings_found": bool(data.get("recordings_found")),
                "recording_count": len(items),
                "recording_statuses": statuses,
                "recordings": items,
                "diagnosis_code": diagnosis_code,
            }
            result["raw_response"] = recording_res
        else:
            _set_adapter_failure(result, recording_res, "Webex recording lookup failed")

        result["integration_target"] = "webex_api"
        result["execution_type"] = "webex_api"

    elif action_id == "webex.diagnose_recording_issue":
        from collab_chat.integrations.webex_adapter import webex_adapter

        host_email = (payload.get("host_email") or payload.get("target_email") or "").strip().lower()
        meeting_id = payload.get("meeting_id")
        lookup_res = webex_adapter.get_meeting_recordings(host_email=host_email or None, meeting_id=meeting_id)

        if not lookup_res.get("success"):
            _set_adapter_failure(result, lookup_res, "Recording diagnosis failed during Webex lookup")
        else:
            data = lookup_res.get("data") or {}
            items = data.get("items") or []
            statuses = [str((item or {}).get("status") or "").lower() for item in items if isinstance(item, dict)]
            requires_admin_action = False
            diagnosis_code = "recording_diagnosis_incomplete"

            if not items:
                diagnosis_code = "recording_not_found_or_delay"
                requires_admin_action = True
            elif "processing" in statuses:
                diagnosis_code = "recording_processing_delay"
            elif "available" in statuses:
                unique_hosts = {
                    str((item or {}).get("hostEmail") or "").strip().lower()
                    for item in items
                    if isinstance(item, dict)
                }
                if host_email and unique_hosts and host_email not in unique_hosts:
                    diagnosis_code = "recording_host_mismatch_or_permission_issue"
                    requires_admin_action = True
                else:
                    diagnosis_code = "recording_available"
            else:
                diagnosis_code = "recording_permission_or_policy_issue"
                requires_admin_action = True

            recommendations = []
            if diagnosis_code == "recording_processing_delay":
                recommendations = [
                    "Wait and retry after processing completes.",
                    "Confirm meeting had recording enabled.",
                ]
            elif diagnosis_code == "recording_available":
                recommendations = [
                    "Use the recording link from Webex recordings list.",
                    "Verify access as host or approved viewer.",
                ]
            else:
                recommendations = [
                    "Verify host ownership and recording policy in Control Hub.",
                    "Escalate to Webex admin if recording still cannot be located.",
                ]

            result["status"] = "success"
            result["details"] = {
                "host_email": host_email or None,
                "meeting_id": meeting_id,
                "recording_count": len(items),
                "recordings": items,
                "diagnosis_code": diagnosis_code,
                "requires_admin_action": requires_admin_action,
                "recommendations": recommendations,
            }
            result["raw_response"] = lookup_res

        result["integration_target"] = "webex_api+recording_guidance"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.diagnose_slack_webex_integration":
        from collab_chat.integrations.slack_adapter import slack_adapter
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        slack_user_email = (payload.get("slack_user_email") or target_email).strip().lower()
        workspace_name = payload.get("workspace_name")
        channel_name = payload.get("channel_name")

        webex_res = webex_adapter.diagnose_slack_integration(
            email=target_email or None,
            workspace_name=workspace_name,
            channel_name=channel_name,
            slack_user_email=slack_user_email or None,
        )
        slack_auth = slack_adapter.auth_test()
        slack_lookup = None
        slack_user_found = None

        if slack_auth.get("success") and slack_user_email:
            slack_lookup = slack_adapter.lookup_user_by_email(slack_user_email)
            if slack_lookup.get("success"):
                slack_user_found = bool((slack_lookup.get("data") or {}).get("user"))
            elif (slack_lookup.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
                slack_user_found = False

        requires_admin_action = False
        diagnosis_code = "slack_webex_diagnosis_incomplete"

        if not slack_auth.get("success"):
            diagnosis_code = "slack_api_auth_or_scope_issue"
            requires_admin_action = True
        elif slack_user_found is False:
            diagnosis_code = "slack_identity_missing_or_not_provisioned"
            requires_admin_action = True
        elif webex_res.get("success"):
            webex_diag = (webex_res.get("data") or {}).get("diagnosis_code")
            if webex_diag == "webex_identity_not_linked_to_slack":
                diagnosis_code = "webex_linkage_missing"
                requires_admin_action = True
            elif webex_diag == "manual_scope_validation_required":
                diagnosis_code = "integration_scope_validation_required"
                requires_admin_action = True
            elif webex_diag == "likely_slack_side_or_channel_scope_issue":
                diagnosis_code = "slack_channel_or_scope_issue"
            else:
                diagnosis_code = webex_diag or "identity_alignment_or_linkage_unknown"
        else:
            diagnosis_code = "webex_diagnostic_unavailable"
            requires_admin_action = True

        result["status"] = "success"
        result["details"] = {
            "target_email": target_email or None,
            "slack_user_email": slack_user_email or None,
            "workspace_name": workspace_name,
            "channel_name": channel_name,
            "slack_auth_ok": bool(slack_auth.get("success")),
            "slack_user_found": slack_user_found,
            "requires_admin_action": requires_admin_action,
            "diagnosis_code": diagnosis_code,
        }
        result["raw_response"] = {
            "webex_diagnosis": webex_res,
            "slack_auth": slack_auth,
            "slack_lookup": slack_lookup,
        }
        result["integration_target"] = "slack_api+webex_api"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.validate_identity_alignment":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        target_upn = (payload.get("target_upn") or "").strip().lower()
        organizer_email = (payload.get("organizer_email") or "").strip().lower()
        slack_user_email = (payload.get("slack_user_email") or "").strip().lower()

        lookup_identifier = target_email or target_upn
        lookup_res = (
            webex_adapter.lookup_user_by_email(lookup_identifier)
            if lookup_identifier
            else {"success": True, "data": {"found": False, "user": None}}
        )
        if not lookup_res.get("success"):
            _set_adapter_failure(result, lookup_res, "Identity alignment check failed during Webex lookup")
        else:
            webex_user = (lookup_res.get("data") or {}).get("user") or {}
            webex_emails = webex_user.get("emails") or []
            webex_email = ""
            if isinstance(webex_emails, list) and webex_emails:
                webex_email = str(webex_emails[0]).strip().lower()

            mismatches = []
            if target_email and target_upn and target_email != target_upn:
                mismatches.append("target_email_vs_target_upn")
            if organizer_email and target_email and organizer_email != target_email:
                mismatches.append("organizer_email_vs_target_email")
            if slack_user_email and target_email and slack_user_email != target_email:
                mismatches.append("slack_user_email_vs_target_email")
            if webex_email and target_email and webex_email != target_email:
                mismatches.append("webex_email_vs_target_email")

            alignment_ok = len(mismatches) == 0
            diagnosis_code = "identity_alignment_ok" if alignment_ok else "identity_alignment_mismatch"
            if not (lookup_res.get("data") or {}).get("found"):
                diagnosis_code = "missing_webex_account_or_identity_mapping"

            result["status"] = "success"
            result["details"] = {
                "target_email": target_email or None,
                "target_upn": target_upn or None,
                "organizer_email": organizer_email or None,
                "slack_user_email": slack_user_email or None,
                "webex_email": webex_email or None,
                "alignment_ok": alignment_ok,
                "mismatch_fields": mismatches,
                "diagnosis_code": diagnosis_code,
            }
            result["raw_response"] = lookup_res

        result["integration_target"] = "webex_api+identity_diagnostics"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.diagnose_provisioning_delay":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = (payload.get("target_email") or "").strip().lower()
        target_upn = (payload.get("target_upn") or "").strip().lower()
        identifier = target_email or target_upn
        provision_res = webex_adapter.diagnose_provisioning(identifier)

        if not provision_res.get("success"):
            _set_adapter_failure(result, provision_res, "Provisioning diagnosis failed")
        else:
            data = provision_res.get("data") or {}
            diagnosis_code = data.get("diagnosis_code", "provisioning_diagnosis_incomplete")
            requires_admin_action = bool(data.get("requires_admin_action"))

            if target_email and target_upn and target_email != target_upn:
                diagnosis_code = "identity_alignment_mismatch"
                requires_admin_action = True

            result["status"] = "success"
            result["details"] = {
                "target_email": target_email or None,
                "target_upn": target_upn or None,
                "diagnosis_code": diagnosis_code,
                "requires_admin_action": requires_admin_action,
                "iiq_connection": "not_connected",
                "iiq_note": "IIQ/manual provisioning system is not directly connected; diagnosis is based on available Webex and identity signals.",
                "note": data.get("note"),
                "user": data.get("user"),
            }
            result["raw_response"] = provision_res

        result["integration_target"] = "webex_api+identity_diagnostics"
        result["execution_type"] = "hybrid"

    elif action_id == "webex.provide_audio_video_guidance":
        issue_subtype = payload.get("issue_subtype", "audio_video_general")
        result = _guided_manual_result(
            action_id,
            "Follow guided Webex media troubleshooting: verify device selection, app permissions, and network quality before rejoining.",
            "guided_manual_media_troubleshooting",
            extras={
                "issue_subtype": issue_subtype,
                "diagnosis_code": "guided_media_troubleshooting_routed",
                "steps": [
                    "In Webex settings, confirm the correct microphone/camera/speaker devices are selected.",
                    "Verify OS-level permissions for microphone and camera access.",
                    "Run Webex audio/video test before joining the meeting.",
                    "Switch network or disable VPN temporarily if media quality is unstable.",
                    "Capture logs/screenshots and meeting details if issue persists.",
                ],
                "escalation_artifacts": [
                    "meeting_link_or_id",
                    "affected_user_email",
                    "device_os_and_webex_version",
                    "timestamp_and_error_message",
                    "network_context_vpn_or_remote",
                ],
            },
        )

    elif action_id == "webex.check_personal_room_details":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = payload.get("target_email") or payload.get("host_email")
        webex_res = webex_adapter.get_personal_room(target_email)
        if webex_res.get("success"):
            data = webex_res.get("data") or {}
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": bool(data.get("found")),
                "personal_room_available": bool(data.get("personal_room_available")),
                "personal_room_link": data.get("personal_room_link"),
                "diagnosis_code": data.get("diagnosis_code", "personal_room_lookup_completed"),
            }
            result["raw_response"] = webex_res
        else:
            _set_adapter_failure(result, webex_res, "Personal room lookup failed")

        result["integration_target"] = "webex_api"
        result["execution_type"] = "webex_api"

    elif action_id == "webex.check_webinar_entitlement":
        from collab_chat.integrations.webex_adapter import webex_adapter

        target_email = payload.get("target_email") or payload.get("host_email")
        webex_res = webex_adapter.get_webinar_entitlement(target_email)
        if webex_res.get("success"):
            data = webex_res.get("data") or {}
            result["status"] = "success"
            result["details"] = {
                "target_email": target_email,
                "user_found": bool(data.get("found")) if data.get("found") is not None else None,
                "webinar_entitled": data.get("webinar_entitled"),
                "diagnosis_code": data.get("diagnosis_code", "webinar_entitlement_checked"),
                "note": data.get("note"),
            }
            result["raw_response"] = webex_res
        else:
            _set_adapter_failure(result, webex_res, "Webinar entitlement check failed")

        result["integration_target"] = "webex_api"
        result["execution_type"] = "webex_api"

    elif action_id == "webex.collect_escalation_artifacts":
        result = _guided_manual_result(
            action_id,
            "Collected the required Webex escalation evidence checklist for admin/Tech Care handoff.",
            "webex_escalation_guidance",
            extras={
                "diagnosis_code": "escalation_artifacts_collected",
                "artifacts": [
                    "affected_user_email",
                    "webex_site_or_org",
                    "meeting_id_or_link",
                    "error_screenshot_or_text",
                    "timestamp_with_timezone",
                    "outlook_mailbox_context_if_applicable",
                    "slack_workspace_channel_context_if_applicable",
                ],
            },
        )

    elif action_id == "webex.route_admin_escalation_guidance":
        issue_subtype = payload.get("issue_subtype", "webex_admin_required")
        result = _guided_manual_result(
            action_id,
            "Route this case to Webex Control Hub/IAM admin with the collected diagnostics and clear blocker classification.",
            "webex_escalation_guidance",
            extras={
                "issue_subtype": issue_subtype,
                "diagnosis_code": "admin_escalation_routed",
                "steps": [
                    "Share affected user email, Webex org/site, and issue timeline.",
                    "Attach diagnostic classification and API/guided checks already attempted.",
                    "Request entitlement/provisioning/integration review in Control Hub.",
                    "Include mailbox/Slack context when integration issues are involved.",
                ],
            },
        )

    else:
        result["status"] = "simulated_failure"
        result["details"] = f"Unknown action: {action_id}"

    return result


def _map_result_code(exec_status: str) -> str:
    if exec_status in ["success", "simulated_success"]:
        return "execution_completed"
    if exec_status in ["failure", "simulated_failure"]:
        return "execution_failed"
    if exec_status == "error":
        return "execution_error"
    return "execution_failed"


def _resolution_state_from_result(result_code: str) -> str:
    if result_code == "execution_completed":
        return "action_in_progress"
    if result_code == "execution_failed":
        return "awaiting_input"
    return "escalated"


def _action_execution_tool(selected_action_json: str, context_vars: dict) -> str:
    """
    Executes the specified action and returns structured execution output.
    """
    start_time = _utcnow_iso()
    try:
        action = json.loads(selected_action_json)
        if "selected_action" in action:
            action = action["selected_action"]

        action_id = action.get("action_id", "unknown_action")

        # Ensure context is safe dict
        if isinstance(context_vars, str):
            try:
                context_vars = json.loads(context_vars)
            except Exception:
                context_vars = {}
        if not isinstance(context_vars, dict):
            context_vars = {}

        exec_result = _simulate_execution(action_id, context_vars)
        exec_status = exec_result.get("status")
        result_code = _map_result_code(exec_status)
        user_message: Any = exec_result.get("details", "Execution Finished")
        if isinstance(user_message, dict) and user_message.get("summary"):
            user_message = user_message.get("summary")

        end_time = _utcnow_iso()
        integration_target = exec_result.get("integration_target") or action.get("integration_target", "unknown_target")
        execution_type = exec_result.get("execution_type") or action.get("execution_type", "simulated")
        execution_transport = exec_result.get("execution_transport")

        response = {
            "action_id": action_id,
            "selected_action": action,
            "integration": action.get("integration"),
            "product": action.get("product"),
            "flow_group": action.get("flow_group"),
            "issue_type": (action.get("issue_types") or [None])[0],
            "status": exec_status,
            "result_code": result_code,
            "details": exec_result,
            "action_result": exec_result,
            "user_message": user_message,
            "simulated": str(exec_status).startswith("simulated_"),
            "integration_target": integration_target,
            "execution_type": execution_type,
            "execution_transport": execution_transport,
            "execution_classification": _execution_classification(execution_type, integration_target),
            "future_automation_requirements": action.get("future_automation_requirements"),
            "notes_for_future_real_integration": action.get("notes_for_future_real_integration"),
            "next_question": None,
            "verification_result": None,
            "escalation_summary": None,
            "resolution_state": _resolution_state_from_result(result_code),
            "execution_audit": {
                "start_time": start_time,
                "end_time": end_time,
                "context_provided": sorted(list(context_vars.keys())),
            },
        }

        details_obj = exec_result.get("details")
        if isinstance(details_obj, dict):
            inferred_next = details_obj.get("next_question")
            if isinstance(inferred_next, str) and inferred_next.strip():
                response["next_question"] = inferred_next.strip()

        if exec_status in {"failure", "simulated_failure", "error"}:
            details = exec_result.get("details") or {}
            raw_response = exec_result.get("raw_response") or {}
            error_code = None
            error_message = None
            stderr_excerpt = None

            if isinstance(details, dict):
                error_code = details.get("error_code") or details.get("diagnosis_code")
                error_message = details.get("error_message") or details.get("error")
                raw_nested = details.get("raw_response")
                if isinstance(raw_nested, dict):
                    stderr_excerpt = (raw_nested.get("stderr") or "")[:500]
            if isinstance(raw_response, dict):
                if not stderr_excerpt:
                    stderr_excerpt = (raw_response.get("stderr") or "")[:500]
                if not error_message:
                    error_message = raw_response.get("error")

            logger.warning(
                "[execution] action failed action=%s status=%s code=%s message=%s stderr=%s context_keys=%s",
                action_id,
                exec_status,
                error_code,
                error_message,
                stderr_excerpt,
                sorted(list(context_vars.keys())),
            )
            print(
                "[execution] action failed",
                {
                    "action_id": action_id,
                    "status": exec_status,
                    "error_code": error_code,
                    "error_message": error_message,
                    "stderr_excerpt": stderr_excerpt,
                },
            )

        return json.dumps(response)

    except Exception as e:
        end_time = _utcnow_iso()
        err_action_id = "unknown_action"
        if "action_id" in locals() and action_id:
            err_action_id = action_id

        return json.dumps(
            {
                "action_id": err_action_id,
                "selected_action": None,
                "integration": None,
                "status": "error",
                "result_code": "execution_error",
                "details": {"error_message": str(e)},
                "action_result": {"error_message": str(e)},
                "user_message": f"An error occurred trying to execute the remediation action: {e}",
                "simulated": True,
                "integration_target": "unknown",
                "execution_type": "unknown",
                "execution_transport": None,
                "execution_classification": "other",
                "future_automation_requirements": None,
                "notes_for_future_real_integration": None,
                "next_question": None,
                "verification_result": None,
                "escalation_summary": {
                    "reason": "execution_exception",
                    "error": str(e),
                },
                "resolution_state": "escalated",
                "execution_audit": {
                    "start_time": start_time,
                    "end_time": end_time,
                    "context_provided": [],
                },
            }
        )


def action_execution_tool(
    tool_context: ToolContext,
    selected_action_json: str,
    context_vars: dict,
) -> str:
    """Run an action with the authenticated session's verified endpoint context."""
    return _action_execution_tool(
        selected_action_json,
        _merge_session_endpoint_context(context_vars, tool_context),
    )


action_execution_tool = FunctionTool(func=action_execution_tool)
