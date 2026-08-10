import json
import os
from google.adk.tools import FunctionTool, ToolContext
from typing import Any, List
from urllib.parse import urlparse

from collab_chat.config import (
    ENDPOINT_AGENT_POLL_INTERVAL_SEC,
    ENDPOINT_COMMAND_DIR,
    ENDPOINT_EXECUTION_MODE,
    ENDPOINT_RESULT_DIR,
    ENDPOINT_RESULT_TIMEOUT_SEC,
)


_INPUT_QUESTION_MAP = {
    "target_email": "What is the user's email address?",
    "target_upn": "What is the user's UPN?",
    "expected_entra_group_name": "What is the expected Entra access group name?",
    "workspace_name": "Which Slack workspace is this for?",
    "channel_name": "What channel name should be used?",
    "channel_visibility": "Should the channel be public or private?",
    "creator_email": "What is the creator/requester email?",
    "requester_email": "What is your (requester) corporate email address?",
    "requester_upn": "What is your (requester) UPN?",
    "channel_id": "What is the Slack channel ID?",
    "workflow_issue_subtype": "Is this a workflow access-delay issue or a create/publish issue?",
    "target_user": "Which user is affected (user ID or email)?",
    "unc_path": "What is the exact UNC path (for example \\\\dev-windows-instance\\Finance\\Budget)?",
    "required_groups": "Which entitlement groups should be checked?",
    "server": "Which file server should be tested (for example fs01)?",
    "question": "What shared-drive question should I answer?",
    "drive_letter": "Which drive letter is involved (for example Z)?",
    "expected_access": "What access level is needed (read or modify)?",
    "meeting_id": "What is the Webex meeting ID or meeting link?",
    "webex_site": "Which Webex site or org is affected?",
    "organizer_email": "What is the organizer or mailbox email?",
    "recording_id": "What is the recording ID (if known)?",
    "issue_subtype": "Which subtype best matches this issue (for example host_access, calendar_sync, recording_missing, integration_failure)?",
    "host_email": "What is the host email address?",
    "slack_user_email": "What is the Slack user email linked to this issue?",
    "target_host": "Which Windows endpoint host should I run this action on?",
}


def _merge_session_endpoint_context(context_vars: Any, tool_context: ToolContext) -> dict:
    """Inject trusted identity/device context that the model omitted."""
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


def _missing_input_questions(missing_inputs: List[str]) -> List[str]:
    questions: List[str] = []
    for key in missing_inputs:
        q = _INPUT_QUESTION_MAP.get(key)
        if q:
            questions.append(q)
    return questions


def _normalize_context_keys(context_vars) -> List[str]:
    if context_vars is None:
        return []

    if isinstance(context_vars, dict):
        return [str(k) for k in context_vars.keys()]

    if isinstance(context_vars, str):
        raw = context_vars.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return [str(k) for k in parsed.keys()]
            if isinstance(parsed, list):
                return [str(k) for k in parsed]
        except Exception:
            pass
        # treat plain string as a single context key, not char-by-char
        return [raw]

    if isinstance(context_vars, list):
        return [str(k) for k in context_vars]

    return []


def _normalize_context_dict(context_vars) -> dict:
    if isinstance(context_vars, dict):
        return context_vars
    if isinstance(context_vars, str):
        raw = context_vars.strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def _extract_allowed_hosts(context_data: dict) -> List[str]:
    hosts = context_data.get("allowed_hosts")
    if not isinstance(hosts, list):
        identity = context_data.get("identity_context")
        if isinstance(identity, dict):
            hosts = identity.get("allowed_hosts")
    if not isinstance(hosts, list):
        return []
    normalized: List[str] = []
    for host in hosts:
        if isinstance(host, str):
            value = host.strip().lower()
            if value:
                normalized.append(value)
    # deterministic dedupe
    return list(dict.fromkeys(normalized))


def _extract_teams_allowed_hosts(context_data: dict) -> List[str]:
    """Return registered-device hosts, excluding the legacy endpoint-config fallback."""
    source = context_data.get("allowed_hosts_source")
    identity = context_data.get("identity_context")
    if not source and isinstance(identity, dict):
        source = identity.get("allowed_hosts_source")
    prefetch = context_data.get("device_prefetch_result")
    if not source and isinstance(prefetch, dict):
        source = prefetch.get("source")
    if str(source or "").strip().lower() == "endpoint_config_fallback":
        return []
    return _extract_allowed_hosts(context_data)


def _extract_identity_identifier(context_data: dict) -> str:
    for key in ("target_upn", "target_email", "target_user_id"):
        value = context_data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    identity = context_data.get("identity_context")
    if isinstance(identity, dict):
        for key in ("aad_object_id", "upn", "primary_email"):
            value = identity.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    # Chat sessions can provide the authenticated user as a flat primary_email
    # rather than inside identity_context.  It remains subject to the same
    # Entra registered-device lookup as an explicit target identifier.
    for key in ("aad_object_id", "upn", "primary_email"):
        value = context_data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _lookup_allowed_hosts_from_entra(context_data: dict) -> tuple[list[str], str]:
    identifier = _extract_identity_identifier(context_data)
    if not identifier:
        return [], "identity_missing"
    try:
        from collab_chat.integrations.entra_adapter import entra_adapter

        res = entra_adapter.get_registered_devices(identifier)
    except Exception:
        return [], "lookup_error"

    if not res.get("success"):
        return [], "lookup_failed"
    data = res.get("data") or {}
    hosts = data.get("allowed_hosts") or []
    if not isinstance(hosts, list):
        hosts = []
    normalized = []
    for host in hosts:
        if isinstance(host, str):
            value = host.strip().lower()
            if value:
                normalized.append(value)
    return list(dict.fromkeys(normalized)), "ok"


def _context_target_host(context_data: dict) -> str:
    for key in ("target_host", "instance_name", "hostname", "device_name", "host"):
        value = context_data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower().split(":", 1)[0].rstrip(".")
    return ""


def _host_is_allowed(target_host: str, allowed_hosts: List[str]) -> bool:
    target = (target_host or "").strip().lower().rstrip(".")
    if not target:
        return False
    target_forms = {target, target.split(".", 1)[0]}
    for host in allowed_hosts:
        normalized = (host or "").strip().lower().rstrip(".")
        if normalized and target_forms.intersection({normalized, normalized.split(".", 1)[0]}):
            return True
    return False


def _context_truthy(context_data: dict, *keys: str) -> bool:
    for key in keys:
        value = context_data.get(key)
        if isinstance(value, bool) and value:
            return True
        if isinstance(value, str) and value.strip().lower() in {"true", "1", "yes", "y", "confirmed", "persisting"}:
            return True
        if isinstance(value, (int, float)) and bool(value):
            return True
    return False


def _precondition_checker_tool(selected_action_json: str, context_vars: List[str], issue_type: str = "") -> str:
    """
    Validates if the selected action is ready for execution.
    - Deterministically validates required inputs.
    - Enforces issue-type compatibility.
    - Adds Slack-specific readiness gates where needed.
    """
    try:
        action = json.loads(selected_action_json)
        if "selected_action" in action:
            action = action["selected_action"]

        context_data = _normalize_context_dict(context_vars)
        context_vars = _normalize_context_keys(context_vars)
        context_set = set(context_vars)
        # Alias normalization so downstream checks can use stable field names.
        if "target_email" in context_set:
            context_set.add("target_user")
        if "target_upn" in context_set or "primary_email" in context_set or "upn" in context_set:
            context_set.add("target_user")
        if "path" in context_set:
            context_set.add("unc_path")
        if "query" in context_set or "user_question" in context_set:
            context_set.add("question")
        if "host" in context_set:
            context_set.add("server")
        if "host_email" in context_set:
            context_set.add("target_email")
        if "email" in context_set:
            context_set.add("target_email")
        if (
            "host" in context_set
            or "hostname" in context_set
            or "instance_name" in context_set
            or "device_name" in context_set
        ):
            context_set.add("target_host")
        identity_ctx = context_data.get("identity_context")
        if isinstance(identity_ctx, dict):
            if any(
                isinstance(identity_ctx.get(k), str) and identity_ctx.get(k).strip()
                for k in (
                    "sam_account_name",
                    "windows_account_name",
                    "user_name",
                    "username",
                    "primary_email",
                    "upn",
                    "aad_object_id",
                )
            ):
                context_set.add("target_user")
        if os.environ.get("ENDPOINT_WINRM_HOST") or os.environ.get("WINRM_HOST"):
            # Allow endpoint host configured in environment to satisfy host precondition.
            context_set.add("target_host")
        allowed_hosts = _extract_allowed_hosts(context_data)
        if len(allowed_hosts) == 1:
            # deterministic auto-selection path (actual value resolved in execution tool)
            context_set.add("target_host")

        required_inputs = action.get("required_inputs", [])
        missing_inputs = [req for req in required_inputs if req not in context_set]
        blocking_reasons = []

        action_id = action.get("action_id", "")

        # Validate issue type is supported by this action (if defined and provided)
        action_issue_types = action.get("issue_types", [])
        if action_issue_types and issue_type and issue_type not in action_issue_types:
            blocking_reasons.append(
                f"Action '{action_id}' does not support issue type '{issue_type}'"
            )

        # Slack-specific deterministic guards
        if action_id.startswith("slack."):
            if action_id == "slack.authorize_requester_admin":
                if "requester_email" not in context_set and "requester_upn" not in context_set:
                    blocking_reasons.append(
                        "Requester authorization requires requester_email or requester_upn."
                    )

            if action_id == "slack.add_user_to_expected_entra_group":
                if "target_email" not in context_set and "target_upn" not in context_set:
                    blocking_reasons.append(
                        "Adding user to Slack access group requires target_email or target_upn."
                    )
                if "expected_entra_group_name" not in context_set:
                    blocking_reasons.append(
                        "Adding user to Slack access group requires expected_entra_group_name."
                    )

            if action_id in {
                "slack.lookup_slack_user_by_email",
                "slack.check_slack_user_active_state",
                "slack.validate_entra_group_membership",
                "slack.check_entra_user_enabled",
                "slack.validate_entra_email_alignment",
            } and "target_email" not in context_set and "target_upn" not in context_set:
                blocking_reasons.append(
                    "Slack identity validation requires at least one identifier: target_email or target_upn."
                )

            if action_id in {"slack.create_public_channel", "slack.create_private_channel"} and "channel_name" not in context_set:
                blocking_reasons.append("Slack channel creation requires channel_name.")

            if action_id == "slack.invite_creator_to_channel":
                if "channel_id" not in context_set:
                    blocking_reasons.append("Inviting creator requires channel_id.")
                if "creator_email" not in context_set and "creator_user_id" not in context_set:
                    blocking_reasons.append("Inviting creator requires creator_email or creator_user_id.")

            if action_id == "slack.validate_entra_group_membership" and "expected_entra_group_name" not in context_set:
                blocking_reasons.append("Entra membership validation requires expected_entra_group_name.")

        if action_id.startswith("sfs."):
            if action_id in {
                "sfs.check_access",
                "sfs.check_share_permissions",
                "sfs.check_ntfs_permissions",
                "sfs.get_entitlement_details",
                "sfs.check_mapping_issue",
                "sfs.collect_escalation_artifacts",
                "sfs.validate_drive_mapping",
                "sfs.suggest_net_use",
            } and "unc_path" not in context_set:
                blocking_reasons.append("SFS path-based action requires unc_path.")

            if action_id in {
                "sfs.check_access",
                "sfs.check_share_permissions",
                "sfs.check_ntfs_permissions",
                "sfs.check_group_membership",
                "sfs.get_entitlement_details",
                "sfs.check_mapping_issue",
                "sfs.collect_escalation_artifacts",
                "sfs.validate_drive_mapping",
            } and "target_user" not in context_set:
                blocking_reasons.append("SFS access/mapping diagnostics require target_user.")

            if action_id == "sfs.check_group_membership" and "required_groups" not in context_set:
                blocking_reasons.append("Group membership check requires required_groups.")

            if action_id in {"sfs.test_dns", "sfs.test_connectivity"} and "server" not in context_set:
                blocking_reasons.append("Server is required for DNS/connectivity checks.")

            if os.environ.get("SFS_MODE", "mock").lower() == "winrm":
                remote_actions = {
                    "sfs.check_access",
                    "sfs.check_share_permissions",
                    "sfs.check_ntfs_permissions",
                    "sfs.check_group_membership",
                    "sfs.get_entitlement_details",
                    "sfs.test_dns",
                    "sfs.test_connectivity",
                    "sfs.check_mapping_issue",
                    "sfs.collect_escalation_artifacts",
                    "sfs.validate_drive_mapping",
                }
                if action_id in remote_actions:
                    missing_env = [
                        name
                        for name in ["SFS_WINRM_HOST", "SFS_WINRM_USERNAME", "SFS_WINRM_PASSWORD"]
                        if not os.environ.get(name)
                    ]
                    if missing_env:
                        blocking_reasons.append(
                            "WinRM mode is enabled but missing configuration: " + ", ".join(missing_env)
                        )
                    ad_backed_actions = {
                        "sfs.check_access",
                        "sfs.check_group_membership",
                        "sfs.get_entitlement_details",
                        "sfs.collect_escalation_artifacts",
                    }
                    if action_id in ad_backed_actions:
                        identity_source = os.environ.get("SFS_IDENTITY_SOURCE", "ad").lower()
                        ad_query_mode = os.environ.get("SFS_AD_QUERY_MODE", "winrm_powershell").lower()
                        ad_query_host = os.environ.get("SFS_AD_QUERY_HOST", "").strip()
                        winrm_host = os.environ.get("SFS_WINRM_HOST", "").strip()
                        allow_local_fallback = os.environ.get("SFS_ALLOW_LOCAL_GROUP_FALLBACK", "false").lower() == "true"

                        if identity_source != "ad":
                            blocking_reasons.append(
                                "SFS AD-backed entitlement validation requires SFS_IDENTITY_SOURCE=ad."
                            )
                        if ad_query_mode != "winrm_powershell":
                            blocking_reasons.append(
                                "SFS AD-backed entitlement validation requires SFS_AD_QUERY_MODE=winrm_powershell."
                            )
                        if not (ad_query_host or winrm_host):
                            blocking_reasons.append(
                                "AD query host is missing. Set SFS_AD_QUERY_HOST or SFS_WINRM_HOST."
                            )
                        if allow_local_fallback:
                            blocking_reasons.append(
                                "SFS_ALLOW_LOCAL_GROUP_FALLBACK is enabled; disable it for strict AD-backed entitlement validation."
                            )

        if action_id.startswith("webex."):
            identity_actions = {
                "webex.lookup_user_by_email",
                "webex.check_host_entitlement",
                "webex.diagnose_host_access_issue",
                "webex.diagnose_provisioning_delay",
                "webex.check_personal_room_details",
                "webex.check_webinar_entitlement",
                "webex.validate_identity_alignment",
                "webex.provide_audio_video_guidance",
            }
            if action_id in identity_actions and not (
                "target_email" in context_set or "target_upn" in context_set
            ):
                blocking_reasons.append(
                    "Webex identity-driven action requires target_email or target_upn."
                )

            if action_id in {"webex.lookup_recording_status", "webex.diagnose_recording_issue"} and not (
                "meeting_id" in context_set or "host_email" in context_set or "target_email" in context_set
            ):
                blocking_reasons.append(
                    "Recording diagnostics require at least one of meeting_id, host_email, or target_email."
                )

            if action_id == "webex.check_outlook_calendar_context" and not (
                "target_email" in context_set or "organizer_email" in context_set
            ):
                blocking_reasons.append(
                    "Outlook/Webex calendar context check requires target_email or organizer_email."
                )

            if action_id == "webex.diagnose_outlook_calendar_integration" and not (
                "target_email" in context_set or "organizer_email" in context_set
            ):
                blocking_reasons.append(
                    "Outlook/Webex diagnosis requires target_email or organizer_email context."
                )

            if action_id == "webex.diagnose_slack_webex_integration" and not (
                "target_email" in context_set
                or "slack_user_email" in context_set
                or "workspace_name" in context_set
                or "channel_name" in context_set
            ):
                blocking_reasons.append(
                    "Slack-Webex diagnosis requires at least one of target_email, slack_user_email, workspace_name, or channel_name."
                )

        if action_id.startswith("teams."):
            user_session_actions = {
                "teams.collect_client_diagnostics",
                "teams.clear_cache",
                "teams.verify_client_health",
            }
            mutating_actions = {"teams.clear_cache", "teams.reinstall_client"}

            endpoint_mode = os.environ.get("ENDPOINT_MODE", "winrm").lower()
            if endpoint_mode != "winrm":
                blocking_reasons.append("Microsoft Teams endpoint actions require ENDPOINT_MODE=winrm.")

            target_host = _context_target_host(context_data)
            allowed_hosts = _extract_teams_allowed_hosts(context_data)
            lookup_status = "not_attempted"
            if not allowed_hosts and _extract_identity_identifier(context_data):
                looked_up_hosts, lookup_status = _lookup_allowed_hosts_from_entra(context_data)
                allowed_hosts = looked_up_hosts
                if lookup_status in {"lookup_failed", "lookup_error"}:
                    blocking_reasons.append("Could not fetch registered devices from Entra for this Teams action.")

            target_authorized = False
            if target_host and allowed_hosts and _host_is_allowed(target_host, allowed_hosts):
                target_authorized = True
            elif target_host and allowed_hosts:
                blocking_reasons.append(
                    "The selected target_host is not present in the caller's registered allowed_hosts."
                )
            elif target_host:
                blocking_reasons.append(
                    "The selected Teams target_host cannot be authorized without registered allowed_hosts evidence."
                )
            elif len(allowed_hosts) == 1:
                target_authorized = True
            elif len(allowed_hosts) > 1:
                blocking_reasons.append(
                    "Multiple registered hosts are available. Select one device from allowed_hosts before Teams execution."
                )
            elif lookup_status == "ok":
                blocking_reasons.append(
                    "No registered Entra device is available for this Teams action."
                )
            else:
                blocking_reasons.append(
                    "Teams endpoint actions require registered allowed_hosts or a successful Entra registered-device lookup."
                )

            if target_authorized:
                context_set.add("target_host")
            else:
                # Generic endpoint compatibility permits configured WinRM hosts,
                # but Teams requires registered-device authorization evidence.
                context_set.discard("target_host")

            missing_env = [
                label
                for label, present in (
                    (
                        "ENDPOINT_WINRM_USERNAME|WINRM_USERNAME",
                        bool(os.environ.get("ENDPOINT_WINRM_USERNAME") or os.environ.get("WINRM_USERNAME")),
                    ),
                    (
                        "ENDPOINT_WINRM_PASSWORD|WINRM_PASSWORD",
                        bool(os.environ.get("ENDPOINT_WINRM_PASSWORD") or os.environ.get("WINRM_PASSWORD")),
                    ),
                )
                if not present
            ]
            if missing_env:
                blocking_reasons.append("Endpoint WinRM configuration missing: " + ", ".join(missing_env))

            if action_id in user_session_actions:
                endpoint_execution_mode = os.environ.get(
                    "ENDPOINT_EXECUTION_MODE",
                    ENDPOINT_EXECUTION_MODE,
                ).lower()
                if endpoint_execution_mode != "mini_agent_file_queue":
                    blocking_reasons.append(
                        "Teams diagnostics, cache cleanup, and health verification require ENDPOINT_EXECUTION_MODE=mini_agent_file_queue."
                    )

                command_dir = os.environ.get("ENDPOINT_COMMAND_DIR", ENDPOINT_COMMAND_DIR)
                result_dir = os.environ.get("ENDPOINT_RESULT_DIR", ENDPOINT_RESULT_DIR)
                if not str(command_dir or "").strip():
                    blocking_reasons.append("Teams mini-agent execution requires ENDPOINT_COMMAND_DIR.")
                if not str(result_dir or "").strip():
                    blocking_reasons.append("Teams mini-agent execution requires ENDPOINT_RESULT_DIR.")

                for name, value in (
                    (
                        "ENDPOINT_RESULT_TIMEOUT_SEC",
                        os.environ.get("ENDPOINT_RESULT_TIMEOUT_SEC", str(ENDPOINT_RESULT_TIMEOUT_SEC)),
                    ),
                    (
                        "ENDPOINT_AGENT_POLL_INTERVAL_SEC",
                        os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", str(ENDPOINT_AGENT_POLL_INTERVAL_SEC)),
                    ),
                ):
                    try:
                        if int(value) <= 0:
                            blocking_reasons.append(f"{name} must be > 0.")
                    except Exception:
                        blocking_reasons.append(f"{name} must be an integer.")

            if action_id in mutating_actions:
                write_enabled = os.environ.get("ENDPOINT_ENABLE_WRITE_ACTIONS", "true").lower() == "true"
                if not write_enabled:
                    blocking_reasons.append(
                        "Teams cache clearing is disabled by the deliberate ENDPOINT_ENABLE_WRITE_ACTIONS=false safety setting. "
                        "It would stop Teams and remove local cache files; this is not a device registration or access failure."
                    )

            if action_id == "teams.reinstall_client":
                if os.environ.get("TEAMS_REINSTALL_ENABLED", "false").lower() != "true":
                    blocking_reasons.append(
                        "Teams reinstall is blocked because TEAMS_REINSTALL_ENABLED is false."
                    )
                bootstrapper_url = os.environ.get(
                    "TEAMS_BOOTSTRAPPER_URL",
                    "https://go.microsoft.com/fwlink/?clcid=0x409&linkid=2243204",
                )
                parsed_url = urlparse(bootstrapper_url)
                allowed_download_hosts = {
                    "go.microsoft.com",
                    "aka.ms",
                    "statics.teams.cdn.office.net",
                }
                if parsed_url.scheme.lower() != "https" or (parsed_url.hostname or "").lower() not in allowed_download_hosts:
                    blocking_reasons.append(
                        "TEAMS_BOOTSTRAPPER_URL must use HTTPS and an approved Microsoft-owned host."
                    )
                actions_attempted = context_data.get("actions_attempted")
                cache_attempted = _context_truthy(
                    context_data,
                    "cache_remediation_attempted",
                    "teams_cache_remediation_attempted",
                ) or (
                    isinstance(actions_attempted, list)
                    and "teams.clear_cache" in [str(item) for item in actions_attempted]
                )
                if not cache_attempted:
                    blocking_reasons.append(
                        "Teams reinstall is allowed only after teams.clear_cache has been attempted."
                    )
                if not _context_truthy(context_data, "issue_persists", "teams_issue_persists"):
                    blocking_reasons.append(
                        "Teams reinstall requires confirmation that the issue persists after cache remediation."
                    )

            # A single registered device may have satisfied target_host during
            # Teams-specific validation after the initial required-input pass.
            missing_inputs = [req for req in required_inputs if req not in context_set]

        if action_id.startswith("onedrive."):
            endpoint_actions = {
                "onedrive.collect_local_sync_diagnostics",
                "onedrive.restart_sync",
                "onedrive.clear_office_cache",
                "onedrive.close_safe_locking_apps",
                "onedrive.verify_local_sync_health",
                "onedrive.processing_changes_auto_fix",
            }
            mutating_actions = {
                "onedrive.restart_sync",
                "onedrive.clear_office_cache",
                "onedrive.close_safe_locking_apps",
                "onedrive.processing_changes_auto_fix",
            }

            if action_id in endpoint_actions:
                endpoint_mode = os.environ.get("ENDPOINT_MODE", "winrm").lower()
                if endpoint_mode != "winrm":
                    blocking_reasons.append(
                        "OneDrive endpoint actions require ENDPOINT_MODE=winrm."
                    )

                endpoint_execution_mode = (
                    os.environ.get("ENDPOINT_EXECUTION_MODE", ENDPOINT_EXECUTION_MODE).lower()
                )
                if endpoint_execution_mode not in {"direct_winrm", "mini_agent_file_queue"}:
                    blocking_reasons.append(
                        "ENDPOINT_EXECUTION_MODE must be either direct_winrm or mini_agent_file_queue."
                    )

                if (
                    "target_host" not in context_set
                    and not (os.environ.get("ENDPOINT_WINRM_HOST") or os.environ.get("WINRM_HOST"))
                    and len(allowed_hosts) == 0
                ):
                    looked_up_hosts, lookup_status = _lookup_allowed_hosts_from_entra(context_data)
                    if len(looked_up_hosts) == 1:
                        context_set.add("target_host")
                        allowed_hosts = looked_up_hosts
                    elif len(looked_up_hosts) > 1:
                        allowed_hosts = looked_up_hosts
                    elif lookup_status in {"lookup_failed", "lookup_error"}:
                        blocking_reasons.append(
                            "Could not fetch registered devices from Entra for this user context."
                        )

                missing_env = []
                for key, present in [
                    ("ENDPOINT_WINRM_USERNAME|WINRM_USERNAME", bool(os.environ.get("ENDPOINT_WINRM_USERNAME") or os.environ.get("WINRM_USERNAME"))),
                    ("ENDPOINT_WINRM_PASSWORD|WINRM_PASSWORD", bool(os.environ.get("ENDPOINT_WINRM_PASSWORD") or os.environ.get("WINRM_PASSWORD"))),
                ]:
                    if not present:
                        missing_env.append(key)
                if "target_host" not in context_set and not (os.environ.get("ENDPOINT_WINRM_HOST") or os.environ.get("WINRM_HOST")):
                    blocking_reasons.append(
                        "Endpoint action requires target_host (or ENDPOINT_WINRM_HOST/WINRM_HOST in environment)."
                    )
                if (
                    "target_host" not in context_set
                    and len(allowed_hosts) > 1
                    and not (os.environ.get("ENDPOINT_WINRM_HOST") or os.environ.get("WINRM_HOST"))
                ):
                    blocking_reasons.append(
                        "Multiple allowed hosts are available. Select one device from allowed_hosts before endpoint execution."
                    )
                if missing_env:
                    blocking_reasons.append(
                        "Endpoint WinRM configuration missing: " + ", ".join(missing_env)
                    )

                if endpoint_execution_mode == "mini_agent_file_queue":
                    command_dir = os.environ.get("ENDPOINT_COMMAND_DIR", ENDPOINT_COMMAND_DIR)
                    result_dir = os.environ.get("ENDPOINT_RESULT_DIR", ENDPOINT_RESULT_DIR)
                    timeout_sec_raw = os.environ.get("ENDPOINT_RESULT_TIMEOUT_SEC", str(ENDPOINT_RESULT_TIMEOUT_SEC))
                    poll_sec_raw = os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", str(ENDPOINT_AGENT_POLL_INTERVAL_SEC))

                    if not str(command_dir or "").strip():
                        blocking_reasons.append("Mini-agent execution requires ENDPOINT_COMMAND_DIR.")
                    if not str(result_dir or "").strip():
                        blocking_reasons.append("Mini-agent execution requires ENDPOINT_RESULT_DIR.")

                    try:
                        timeout_sec = int(timeout_sec_raw)
                        if timeout_sec <= 0:
                            blocking_reasons.append("ENDPOINT_RESULT_TIMEOUT_SEC must be > 0.")
                    except Exception:
                        blocking_reasons.append("ENDPOINT_RESULT_TIMEOUT_SEC must be an integer.")

                    try:
                        poll_sec = int(poll_sec_raw)
                        if poll_sec <= 0:
                            blocking_reasons.append("ENDPOINT_AGENT_POLL_INTERVAL_SEC must be > 0.")
                    except Exception:
                        blocking_reasons.append("ENDPOINT_AGENT_POLL_INTERVAL_SEC must be an integer.")

            if action_id in mutating_actions:
                write_enabled = os.environ.get("ENDPOINT_ENABLE_WRITE_ACTIONS", "true").lower() == "true"
                if not write_enabled:
                    blocking_reasons.append(
                        "Endpoint mutating actions are blocked because ENDPOINT_ENABLE_WRITE_ACTIONS is false."
                    )

        if missing_inputs:
            blocking_reasons.append("Missing required inputs: " + ", ".join(missing_inputs))

        is_ready = len(missing_inputs) == 0 and len(blocking_reasons) == 0
        guided_questions = _missing_input_questions(missing_inputs)

        return json.dumps(
            {
                "action_allowed": is_ready,
                "missing_inputs": missing_inputs,
                "requires_approval": action.get("requires_approval", False),
                "blocking_reasons": blocking_reasons,
                "precondition_status": "ready" if is_ready else "not_ready",
                "guided_questions": guided_questions,
                "next_question": guided_questions[0] if guided_questions else None,
            }
        )
    except Exception as e:
        return json.dumps(
            {
                "action_allowed": False,
                "missing_inputs": [],
                "requires_approval": False,
                "blocking_reasons": [f"Error parsing action: {str(e)}"],
                "precondition_status": "error",
                "guided_questions": [],
                "next_question": None,
            }
        )


def precondition_checker_tool(
    tool_context: ToolContext,
    selected_action_json: str,
    context_vars: dict,
    issue_type: str = "",
) -> str:
    """Check preconditions against the authenticated session's device state."""
    return _precondition_checker_tool(
        selected_action_json,
        _merge_session_endpoint_context(context_vars, tool_context),
        issue_type,
    )


precondition_checker_tool = FunctionTool(func=precondition_checker_tool)
