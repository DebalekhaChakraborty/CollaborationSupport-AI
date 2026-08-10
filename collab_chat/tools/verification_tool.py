import json
from google.adk.tools import FunctionTool
from typing import Any, Dict


_SUCCESS_STATUSES = {"success", "simulated_success"}


def _nested_execution_details(execution: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return execution details in a flattened, verifier-friendly shape.

    Current action_execution payloads often look like:
      execution.details -> exec_result
      exec_result.details -> adapter_result
      adapter_result.details -> action-specific fields

    For endpoint flows we merge adapter_result + adapter_result.details so
    verification rules can read both top-level summary fields and nested metrics.
    """
    details = execution.get("details", {})
    if not isinstance(details, dict):
        return {}

    nested = details.get("details")
    if not isinstance(nested, dict):
        return {}

    flattened = dict(nested)
    inner = nested.get("details")
    if isinstance(inner, dict):
        # Keep explicit nested keys while exposing action-specific metrics at top-level.
        for key, value in inner.items():
            flattened.setdefault(key, value)
    return flattened


def _build_escalation_summary(action: Dict[str, Any], execution: Dict[str, Any], reason: str) -> Dict[str, Any]:
    details = _nested_execution_details(execution)
    return {
        "flow_group": action.get("flow_group"),
        "issue_type": (action.get("issue_types") or [None])[0],
        "user_context": {
            "target_email": details.get("target_email"),
            "target_upn": details.get("target_upn"),
            "creator_email": details.get("creator_email"),
            "host_email": details.get("host_email"),
            "organizer_email": details.get("organizer_email"),
            "slack_user_email": details.get("slack_user_email"),
        },
        "channel_context": {
            "channel_name": details.get("channel_name"),
            "channel_id": details.get("channel_id"),
            "workspace_name": details.get("workspace_name"),
        },
        "meeting_context": {
            "meeting_id": details.get("meeting_id"),
            "recording_id": details.get("recording_id"),
        },
        "endpoint_context": {
            "target_host": details.get("target_host"),
        },
        "actions_attempted": [action.get("action_id")],
        "verification_outcome": "escalate",
        "why_escalation_required": reason,
    }

def _create_itsm_fallback_ticket(action: Dict[str, Any], execution: Dict[str, Any], reason: str) -> Dict[str, Any]:
    details = _nested_execution_details(execution)
    issue_type = (action.get("issue_types") or [None])[0] or "collaboration_issue"
    action_id = action.get("action_id", "unknown_action")
    flow_group = action.get("flow_group", "Unknown Flow")

    caller_hint = (
        details.get("target_email")
        or details.get("organizer_email")
        or details.get("creator_email")
        or details.get("slack_user_email")
        or details.get("host_email")
    )

    short_description = f"[Collab] Escalation required: {issue_type}"
    description = (
        f"Automation escalation from Collaboration Support agent.\n"
        f"Flow group: {flow_group}\n"
        f"Issue type: {issue_type}\n"
        f"Action attempted: {action_id}\n"
        f"Reason: {reason}\n"
        f"Context: {json.dumps(details, ensure_ascii=True)}"
    )

    try:
        from collab_chat.integrations.servicenow_adapter import servicenow_adapter

        return servicenow_adapter.create_incident(
            short_description=short_description,
            description=description,
            caller_id=caller_hint,
            category="Collaboration",
            subcategory="AI Escalation",
            impact="3",
            urgency="3",
            assignment_group="Help Desk",
        )
    except Exception as e:
        return {
            "success": False,
            "http_status": None,
            "integration": "servicenow_itsm",
            "data": None,
            "error": str(e),
        }


def _verification_tool(selected_action_json: str, execution_result_json: str, product_context: str = "") -> str:
    """
    Verifies action execution outcomes against action intent and success criteria.
    """
    try:
        action = json.loads(selected_action_json)
        if "selected_action" in action:
            action = action["selected_action"]

        execution = json.loads(execution_result_json)
        status = execution.get("status")
        action_id = action.get("action_id", "unknown_action")
        success_criteria = action.get("success_criteria", "")

        # Common failure branch
        if status not in _SUCCESS_STATUSES:
            escalation_summary = _build_escalation_summary(
                action,
                execution,
                reason=f"Execution failed with status '{status}'.",
            )
            ticket_result = _create_itsm_fallback_ticket(
                action,
                execution,
                reason=f"Execution failed with status '{status}'.",
            )
            escalation_summary["itsm_ticket"] = ticket_result
            ticket_number = ((ticket_result.get("data") or {}).get("number") if ticket_result.get("success") else None)
            if ticket_number:
                follow_up = (
                    f"The automated remediation failed. I created ServiceNow incident {ticket_number} and escalated this to support."
                )
            else:
                follow_up = (
                    "The automated remediation failed. I prepared escalation details, but ServiceNow auto-ticket creation is not configured or failed."
                )
            return json.dumps(
                {
                    "verification_status": "not_resolved",
                    "likely_resolved": False,
                    "confidence_delta": -20,
                    "explanation": f"Execution failed with status: {status}.",
                    "follow_up_prompt": follow_up,
                    "escalation_summary": escalation_summary,
                }
            )

        exec_details = _nested_execution_details(execution)
        explanation = f"Action '{action_id}' executed successfully."
        follow_up = "Could you check if the issue is fixed?"

        verification_status = "needs_confirmation"
        likely_resolved = False
        confidence_delta = 5
        escalation_summary = None

        # ----------------------------------------------------------------------
        # Existing domains
        # ----------------------------------------------------------------------
        if action_id == "sharepoint.resend_guest_invite":
            likely_resolved = True
            confidence_delta = 10
            explanation += " Guest invitation was sent."
            follow_up = f"{success_criteria} Has the guest received the new invite?"

        elif action_id == "sharepoint.get_site_owner_details":
            likely_resolved = False
            verification_status = "diagnosed"
            explanation += " Successfully pulled owner metadata but access is not granted yet."
            follow_up = f"{success_criteria} Let me provide this info so you can request access directly."

        elif action_id == "sharepoint.route_requester_to_site_owner":
            likely_resolved = True
            confidence_delta = 10
            explanation += " Requester successfully routed to the owner for approval."
            follow_up = f"{success_criteria} The site owners have been contacted on your behalf."

        elif action_id == "sharepoint.delete_site_support":
            likely_resolved = True
            confidence_delta = 10
            explanation += " Site deletion escalated properly."
            follow_up = f"{success_criteria} Your request is in the hands of the governance team."

        elif action_id == "onedrive.collect_local_sync_diagnostics":
            likely_resolved = False
            verification_status = "diagnosed"
            confidence_delta = 0
            running = exec_details.get("onedrive_running")
            folder_exists = exec_details.get("onedrive_folder_exists")
            free_gb = exec_details.get("c_drive_free_gb")
            explanation += " Local OneDrive diagnostics were collected."
            if running and folder_exists:
                follow_up = "Diagnostics look generally healthy. Should I run cloud checks or a restart to confirm sync recovery?"
            elif free_gb is not None and float(free_gb) < 2:
                follow_up = "Low disk space detected. Please free space first, then re-run sync validation."
            else:
                follow_up = "Diagnostics found a likely local issue. Should I run restart_sync or processing_changes_auto_fix next?"

        elif action_id == "onedrive.restart_sync":
            action_success = bool(exec_details.get("action_success"))
            running_after = bool(exec_details.get("onedrive_running_after"))
            error_code = exec_details.get("error_code")
            error_message = exec_details.get("error_message") or exec_details.get("error")
            if action_success and running_after:
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 10
                explanation += " OneDrive restart/reset completed and process is running."
                follow_up = f"{success_criteria} Is OneDrive now processing changes again?"
            elif action_success and not running_after:
                likely_resolved = False
                verification_status = "improved"
                confidence_delta = 3
                explanation += (
                    " Restart command executed, but OneDrive is not running after relaunch."
                    f" Error code: {error_code or 'onedrive_not_running_after_restart'}."
                )
                follow_up = "Restart partially completed. Please verify user session context and launch OneDrive interactively."
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += f" Restart failed ({error_code or 'restart_failed'})."
                if error_message:
                    explanation += f" Details: {error_message}."
                follow_up = "Restart failed. Should I collect diagnostics and route guided escalation steps?"

        elif action_id == "onedrive.check_cloud_quota":
            likely_resolved = False
            verification_status = "not_resolved"
            confidence_delta = 0
            explanation += f" Quota results captured: {json.dumps(exec_details)}."
            follow_up = f"{success_criteria} Based on the quota, how would you like to proceed?"

        elif action_id == "onedrive.upload_small_test_file":
            likely_resolved = True
            confidence_delta = 10
            explanation += " Test file successfully uploaded, proving write capability."
            follow_up = f"{success_criteria} Has the red X icon gone away?"

        elif action_id == "onedrive.clear_office_cache":
            likely_resolved = False
            cache_exists = bool(exec_details.get("cache_path_exists"))
            items_before = int(exec_details.get("items_before") or 0)
            items_after = int(exec_details.get("items_after") or 0)
            action_success = bool(exec_details.get("action_success"))
            if action_success and cache_exists and items_before >= items_after:
                verification_status = "improved"
                confidence_delta = 8
                explanation += " Office cache cleanup completed."
                follow_up = "Cache cleanup completed. Please retry sync and confirm if processing improves."
            elif action_success and not cache_exists:
                verification_status = "diagnosed"
                confidence_delta = 0
                explanation += " Office cache path was not present."
                follow_up = "No Office cache path found. Should I continue with restart_sync or local health verification?"
            else:
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += " Office cache cleanup failed."
                follow_up = "Cache cleanup failed. Validate endpoint permissions or use guided manual cleanup."

        elif action_id == "onedrive.close_safe_locking_apps":
            closed_count = int(exec_details.get("closed_count") or 0)
            if closed_count > 0:
                verification_status = "improved"
                confidence_delta = 6
                explanation += f" Closed {closed_count} allowlisted locking app instance(s)."
                follow_up = "Locking apps were closed. Please retry sync and confirm whether file-lock errors are gone."
            else:
                verification_status = "diagnosed"
                confidence_delta = 0
                explanation += " No allowlisted locking apps were running."
                follow_up = "No safe locking apps were found. Should I continue with cache cleanup/restart?"

        elif action_id == "onedrive.verify_local_sync_health":
            verdict = (exec_details.get("local_health_verdict") or "degraded").lower()
            if verdict == "healthy":
                likely_resolved = True
                verification_status = "resolved"
                confidence_delta = 15
                explanation += " Local OneDrive health is healthy."
                follow_up = "Local health looks good. Can the user confirm sync is now stable?"
            elif verdict == "partial":
                likely_resolved = False
                verification_status = "improved"
                confidence_delta = 5
                explanation += " Local OneDrive health is partial."
                follow_up = "Local health improved but is not fully healthy. Should I run processing_changes_auto_fix?"
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                confidence_delta = -3
                explanation += " Local OneDrive health is degraded."
                follow_up = "Local health remains degraded. Do you want guided escalation or deeper endpoint checks?"

        elif action_id == "onedrive.processing_changes_auto_fix":
            final_verdict = (exec_details.get("final_verdict") or "not_resolved").lower()
            steps_failed = exec_details.get("steps_failed") or []
            if final_verdict == "resolved":
                likely_resolved = True
                verification_status = "resolved"
                confidence_delta = 20
                explanation += " Auto-fix completed and local health is healthy."
                follow_up = "Auto-fix indicates resolved state. Can the user confirm syncing is now normal?"
            elif final_verdict == "improved":
                likely_resolved = False
                verification_status = "improved"
                confidence_delta = 10
                explanation += " Auto-fix completed with improvement."
                follow_up = "Issue appears improved. Please confirm whether sync is progressing normally now."
            elif final_verdict == "needs_confirmation":
                likely_resolved = False
                verification_status = "needs_confirmation"
                confidence_delta = 5
                explanation += " Auto-fix partially completed and needs user confirmation."
                follow_up = "Auto-fix was partially successful. Please verify if processing changes is now moving."
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += " Auto-fix did not fully resolve local sync."
                follow_up = "Auto-fix did not resolve the issue. Should I route guided escalation with endpoint evidence?"
                if steps_failed:
                    escalation_summary = _build_escalation_summary(
                        action,
                        execution,
                        f"OneDrive auto-fix failed steps: {', '.join(steps_failed)}.",
                    )

        elif action_id == "onedrive.reset_client_guidance":
            likely_resolved = False
            verification_status = "not_resolved"
            confidence_delta = 0
            explanation += " User was guided to run the manual reset command locally."
            follow_up = f"{success_criteria} Did the local cache reset process properly?"

        # ----------------------------------------------------------------------
        # Microsoft Teams performance remediation
        # ----------------------------------------------------------------------
        elif action_id == "teams.collect_client_diagnostics":
            likely_resolved = False
            verification_status = "diagnosed"
            confidence_delta = 0
            package_present = bool(exec_details.get("new_teams_package_present"))
            teams_running = bool(exec_details.get("teams_running"))
            cache_exists = bool(exec_details.get("cache_path_exists"))
            cache_count = int(exec_details.get("cache_item_count") or 0)
            explanation += " Microsoft Teams client diagnostics were collected."
            if not package_present:
                follow_up = "The New Teams package was not found. If cache remediation was already attempted, I can offer an approval-gated reinstall."
            elif cache_exists and cache_count > 0:
                follow_up = "I found a populated local Teams cache. I can stop Teams and clear only the approved cache subtree. Should I proceed?"
            elif not teams_running:
                follow_up = "New Teams is installed but not running. I can verify client health before proposing remediation."
            else:
                follow_up = "Teams is installed and running. I can clear its local cache after your approval, then verify performance."

        elif action_id == "teams.clear_cache":
            likely_resolved = False
            action_success = bool(exec_details.get("action_success"))
            cache_exists = bool(exec_details.get("cache_path_exists"))
            path_approved = bool(exec_details.get("cache_path_approved", True))
            items_before = int(exec_details.get("items_before") or 0)
            items_after = int(exec_details.get("items_after") or 0)
            if action_success and cache_exists and path_approved and items_after <= items_before:
                verification_status = "improved"
                confidence_delta = 8
                explanation += " Only the approved New Teams cache subtree was cleaned and client relaunch was attempted."
                follow_up = "The Teams cache was cleared and the client restart was attempted. Is Teams working normally now?"
            elif action_success and not cache_exists:
                verification_status = "diagnosed"
                confidence_delta = 0
                explanation += " The approved New Teams cache path was not present, so no cache files were removed."
                follow_up = "No New Teams cache was present. Is the issue still occurring?"
            else:
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += " Teams cache cleanup did not complete successfully."
                follow_up = "Teams cache cleanup failed. I can prepare the existing support escalation path with this endpoint evidence."

        elif action_id == "teams.reinstall_client":
            package_present = bool(exec_details.get("new_teams_package_present"))
            action_success = bool(exec_details.get("action_success"))
            install_exit_code = exec_details.get("install_exit_code")
            if action_success and package_present and install_exit_code in {0, "0", None}:
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 15
                explanation += " The Microsoft-signed TeamsBootstrapper completed and the New Teams package is present."
                follow_up = "Microsoft Teams was reinstalled successfully. Please launch Teams and confirm that performance is back to normal."
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                confidence_delta = -10
                error_code = exec_details.get("error_code") or "teams_reinstall_failed"
                explanation += f" Teams reinstall could not be verified ({error_code})."
                follow_up = "Teams reinstall failed. Use the existing ServiceNow escalation path with the collected install evidence."

        elif action_id == "teams.verify_client_health":
            verdict = str(exec_details.get("teams_health_verdict") or "unhealthy").lower()
            package_present = bool(exec_details.get("new_teams_package_present"))
            launchable = bool(exec_details.get("teams_launchable"))
            if verdict == "healthy" and package_present and launchable:
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 12
                explanation += " New Teams is installed, launchable, and running."
                follow_up = "Teams health evidence looks good. Please use the client briefly and confirm that performance is normal."
            elif verdict == "partial" and package_present:
                likely_resolved = False
                verification_status = "needs_confirmation"
                confidence_delta = 3
                explanation += " New Teams is installed and launchable but is not currently running."
                follow_up = "Please launch Teams and confirm whether it opens and performs normally."
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += " New Teams package or runtime health evidence is missing."
                follow_up = "Teams remains unhealthy. If approved remediation is exhausted, continue through the existing ServiceNow escalation path."

        # ----------------------------------------------------------------------
        # SFS / NAS flows
        # ----------------------------------------------------------------------
        elif action_id == "sfs.validate_unc_path":
            likely_resolved = False
            verification_status = "diagnosed"
            path_valid = bool(exec_details.get("is_valid"))
            if path_valid:
                explanation += " UNC path format is valid."
                follow_up = "UNC format is valid. Should I continue with access or mapping diagnostics?"
            else:
                verification_status = "not_resolved"
                explanation += " UNC path format is invalid."
                follow_up = "Please provide a corrected UNC path so we can continue diagnostics."

        elif action_id == "sfs.check_access":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code")
            explanation += f" Access diagnosis result: {diagnosis}."
            follow_up = "I identified the likely access blocker. Do you want remediation guidance or escalation artifacts?"
            if diagnosis == "access_expected":
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Diagnostics indicate access should work. Can the user retry now and confirm?"
            elif diagnosis in {"missing_entitlement", "group_membership_missing", "ntfs_mismatch"}:
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"SFS access requires entitlement/ACL administrative correction ({diagnosis}).",
                )
                verification_status = "escalate"
            elif diagnosis in {"invalid_unc_path", "path_not_found"}:
                verification_status = "not_resolved"
                follow_up = "Path validation failed. Please confirm the exact UNC path."

        elif action_id in {"sfs.check_share_permissions", "sfs.check_ntfs_permissions", "sfs.check_group_membership"}:
            likely_resolved = False
            verification_status = "diagnosed"
            allowed = exec_details.get("allowed")
            is_member = exec_details.get("is_member")
            if allowed is False or is_member is False:
                explanation += " Permission/membership mismatch detected."
                follow_up = "The entitlement check indicates a mismatch. Should I prepare escalation details?"
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    "SFS entitlement/ACL mismatch requires admin-side correction.",
                )
                verification_status = "escalate"
            else:
                explanation += " Permission/membership check completed."
                follow_up = "Check completed. Should I continue with end-to-end access diagnosis?"

        elif action_id in {"sfs.get_entitlement_details", "sfs.answer_faq"}:
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Guidance and entitlement details were provided."
            follow_up = "Would you like me to run a live access/mapping diagnostic next?"

        elif action_id in {"sfs.test_dns", "sfs.test_connectivity"}:
            likely_resolved = False
            verification_status = "diagnosed"
            explanation += " Infrastructure diagnostic check completed."
            follow_up = "Would you like to continue with mapping diagnostics or collect escalation artifacts?"

        elif action_id in {"sfs.check_mapping_issue", "sfs.validate_drive_mapping"}:
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code") or exec_details.get("issue")
            explanation += f" Mapping diagnosis result: {diagnosis}."
            if diagnosis in {"mapping_ok", None}:
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Mapping appears healthy. Can the user confirm access now?"
            else:
                follow_up = "Mapping issue was diagnosed. Should I provide net use guidance or escalation artifacts?"

        elif action_id == "sfs.suggest_net_use":
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Provided mapping command guidance."
            follow_up = "Please run the suggested command and confirm if the drive is now accessible."

        elif action_id == "sfs.collect_escalation_artifacts":
            likely_resolved = False
            verification_status = "escalate"
            confidence_delta = 0
            explanation += " Escalation artifact package was collected."
            follow_up = "I can now route this evidence package to storage/infrastructure support."
            escalation_summary = _build_escalation_summary(
                action,
                execution,
                "SFS diagnostics collected and escalation package is ready.",
            )

        # ----------------------------------------------------------------------
        # Slack Flow Group 1 - Provisioning
        # ----------------------------------------------------------------------
        elif action_id == "slack.validate_entra_group_membership":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("group_membership_valid"):
                explanation += " Entra group membership is valid."
                follow_up = "Entra group membership is valid. Should I continue Slack-side validation?"
            else:
                explanation += " Missing Entra group membership likely explains access failure."
                follow_up = "User is not in expected Entra group. Do you want provisioning correction guidance?"

        elif action_id == "slack.check_entra_user_enabled":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("user_found") and exec_details.get("user_enabled"):
                explanation += " Entra user exists and is enabled."
                follow_up = "Entra identity looks healthy. Should I check Slack-side account state?"
            else:
                explanation += " Disabled/missing Entra identity likely explains provisioning failure."
                follow_up = "Entra identity needs correction before Slack provisioning can complete."

        elif action_id == "slack.validate_entra_email_alignment":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("alignment_ok"):
                explanation += " Entra email/UPN alignment looks correct."
                follow_up = "Identity alignment is valid. Should I validate Slack user existence next?"
            else:
                explanation += " Email mismatch likely blocks provisioning."
                follow_up = "Email/UPN mismatch detected. Do you want identity correction guidance?"

        elif action_id == "slack.lookup_slack_user_by_email":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("user_found"):
                explanation += " Slack user exists."
                follow_up = "Slack user was found. Should I validate active/deactivated state?"
            else:
                explanation += " Slack user is missing."
                follow_up = "Slack user was not found. Do you want provisioning correction guidance?"

        elif action_id == "slack.check_slack_user_active_state":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("active"):
                explanation += " Slack user is active."
                follow_up = "Slack user is active. Should I continue with channel/workflow checks?"
            elif exec_details.get("deactivated"):
                explanation += " Slack user is deactivated, likely blocking access."
                follow_up = "Slack user is deactivated and requires admin reactivation."
                escalation_summary = _build_escalation_summary(action, execution, "Slack user deactivated and admin action is required.")
            else:
                explanation += " Slack user is missing."
                follow_up = "Slack user missing. Provisioning/admin action is required."

        elif action_id == "slack.diagnose_slack_provisioning_issue":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "provisioning_validation_required")
            explanation += f" Provisioning diagnosis result: {diagnosis}."
            follow_up = "Provisioning blocker identified. Do you want routed correction guidance?"
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Provisioning diagnosis requires admin action ({diagnosis}).",
                )

        elif action_id == "slack.route_provisioning_correction_guidance":
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Routed to manual provisioning correction workflow."
            follow_up = "Please follow the guided provisioning correction steps and confirm once done."

        elif action_id == "slack.authorize_requester_admin":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("authorized"):
                verification_status = "likely_resolved"
                confidence_delta = 8
                explanation += " Requester authorization for Slack actions is valid."
                follow_up = "Requester is authorized. Should I continue with the requested Slack action?"
            else:
                verification_status = "escalate"
                confidence_delta = -10
                explanation += " Requester is not authorized for Slack actions."
                follow_up = "Slack actions are restricted to approved admin group members."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    "Requester failed Slack admin-group authorization.",
                )

        elif action_id == "slack.add_user_to_expected_entra_group":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("group_member_after"):
                verification_status = "likely_resolved"
                confidence_delta = 10
                explanation += " Target user is now a member of the expected Entra access group."
                follow_up = "Group membership is now aligned. Should I continue with Slack channel access verification?"
            else:
                verification_status = "not_resolved"
                confidence_delta = -5
                explanation += " Group-add remediation did not complete."
                follow_up = "Entra group add failed or could not be verified. Please escalate to identity admins."

        # ----------------------------------------------------------------------
        # Slack Flow Group 2 - Channel management
        # ----------------------------------------------------------------------
        elif action_id == "slack.check_channel_name_availability":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("available"):
                explanation += " Channel name is available."
                follow_up = "Channel name is available. Should I create the channel now?"
            else:
                explanation += " Channel name conflict detected."
                follow_up = "The requested channel name already exists. Do you want conflict guidance?"

        elif action_id in {"slack.create_public_channel", "slack.create_private_channel"}:
            if exec_details.get("channel_created"):
                likely_resolved = True
                verification_status = "created"
                confidence_delta = 10
                explanation += " Channel was created successfully."
                follow_up = "Channel created. Do you want me to invite the creator/initial members?"
            else:
                likely_resolved = False
                verification_status = "diagnosed"
                explanation += " Channel was not created because the name is already in use."
                follow_up = "Name conflict detected. Please provide an alternative channel name."

        elif action_id == "slack.invite_creator_to_channel":
            if exec_details.get("invited") or exec_details.get("already_in_channel"):
                likely_resolved = True
                verification_status = "needs_confirmation"
                confidence_delta = 10
                explanation += " Creator invitation step completed."
                follow_up = "Can the creator now access and manage channel membership as expected?"
            else:
                likely_resolved = False
                verification_status = "not_resolved"
                explanation += " Creator invite did not complete."
                follow_up = "Creator could not be invited. Please verify creator identity and channel permissions."

        elif action_id == "slack.get_channel_details":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("channel_found"):
                explanation += " Channel metadata was retrieved successfully."
                follow_up = "Channel details retrieved. Do you want to continue with membership actions?"
            else:
                explanation += " Channel was not found."
                follow_up = "Channel not found. Please confirm the channel name/ID."

        elif action_id == "slack.route_channel_name_conflict_guidance":
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Routed to channel naming conflict guidance."
            follow_up = "Please choose a new channel name and retry creation."

        # ----------------------------------------------------------------------
        # Slack Flow Group 3 - Workflow builder
        # ----------------------------------------------------------------------
        elif action_id == "slack.diagnose_workflow_builder_access":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "workflow_diagnosis_incomplete")
            explanation += f" Workflow diagnosis result: {diagnosis}."
            follow_up = "Would you like navigation guidance, wait guidance, or escalation?"
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Workflow Builder access appears blocked by plan/permission ({diagnosis}).",
                )

        elif action_id in {
            "slack.provide_workflow_builder_navigation_guidance",
            "slack.provide_workflow_creation_guidance",
            "slack.route_workflow_access_wait_guidance",
        }:
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Routed to guided/manual workflow builder support steps."
            follow_up = "Please complete the guided steps and confirm whether your workflow issue is resolved."

        # ----------------------------------------------------------------------
        # Webex Flows
        # ----------------------------------------------------------------------
        elif action_id == "webex.lookup_user_by_email":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("user_found"):
                explanation += " Webex user identity was found."
                follow_up = "Webex user was found. Should I continue with entitlement or provisioning diagnostics?"
            else:
                explanation += " Webex user was not found."
                follow_up = "Webex account appears missing. Should I route provisioning/admin guidance?"

        elif action_id == "webex.check_host_entitlement":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("host_entitled") is True:
                explanation += " Host entitlement appears present."
                follow_up = "Host entitlement is present. Should I continue with organizer/alignment checks?"
            elif exec_details.get("host_entitled") is False:
                explanation += " Missing host entitlement likely explains the issue."
                follow_up = "Host entitlement appears missing and likely needs admin update."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    "Webex host entitlement/license update appears required.",
                )
                verification_status = "escalate"
            else:
                explanation += " Host entitlement could not be directly confirmed with current scopes."
                follow_up = "Entitlement signal is uncertain. Should I route admin validation guidance?"

        elif action_id == "webex.diagnose_host_access_issue":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "host_access_uncertain")
            explanation += f" Host access diagnosis result: {diagnosis}."
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                follow_up = "Host access issue appears to require admin action."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Host access diagnosis indicates admin-side change is required ({diagnosis}).",
                )
            elif diagnosis in {"host_entitlement_present_or_client_side_issue"}:
                verification_status = "needs_confirmation"
                confidence_delta = 10
                likely_resolved = True
                follow_up = "Diagnostics suggest entitlement is present. Can the user retry host controls and confirm?"
            else:
                follow_up = "I identified a likely host-access blocker. Do you want guided next steps?"

        elif action_id == "webex.check_outlook_calendar_context":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code")
            explanation += f" Calendar context check completed ({diagnosis})."
            if diagnosis == "organizer_mailbox_mismatch":
                follow_up = "Organizer and mailbox context appear mismatched. Do you want identity alignment guidance?"
            else:
                follow_up = "Calendar context was collected. Should I run full Outlook-Webex diagnosis?"

        elif action_id == "webex.diagnose_outlook_calendar_integration":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "outlook_webex_diagnosis_incomplete")
            explanation += f" Outlook-Webex diagnosis result: {diagnosis}."
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                follow_up = "This Outlook/Webex issue likely needs mailbox/admin remediation."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Outlook-Webex diagnosis indicates admin/scoped remediation ({diagnosis}).",
                )
            else:
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Likely cause identified. Can you retry scheduling and confirm behavior now?"

        elif action_id == "webex.lookup_recording_status":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "recording_lookup_completed")
            explanation += f" Recording lookup result: {diagnosis}."
            if diagnosis == "recording_available":
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Recording appears available. Can the user access it now?"
            elif diagnosis == "recording_processing_delay":
                follow_up = "Recording is still processing. Please retry later and confirm."
            else:
                follow_up = "Recording was not found from current context. Should I run full recording diagnosis or escalate?"

        elif action_id == "webex.diagnose_recording_issue":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "recording_diagnosis_incomplete")
            explanation += f" Recording diagnosis result: {diagnosis}."
            if diagnosis == "recording_available":
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Recording appears available. Can the user verify playback/access?"
            elif diagnosis == "recording_processing_delay":
                follow_up = "Recording appears delayed in processing. Please retry after some time."
            elif exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                follow_up = "Recording issue likely requires Webex admin/policy intervention."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Recording diagnosis indicates policy/ownership intervention ({diagnosis}).",
                )
            else:
                follow_up = "Recording diagnosis completed. Should I route admin escalation guidance?"

        elif action_id == "webex.diagnose_slack_webex_integration":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "slack_webex_diagnosis_incomplete")
            explanation += f" Slack-Webex integration diagnosis result: {diagnosis}."
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                follow_up = "Integration issue likely requires admin app/scope remediation."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Slack-Webex integration likely needs admin remediation ({diagnosis}).",
                )
            else:
                follow_up = "Likely failure side identified. Should I provide next guided remediation steps?"

        elif action_id == "webex.validate_identity_alignment":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("alignment_ok"):
                explanation += " Identity alignment appears consistent."
                follow_up = "Identity alignment looks good. Should I continue with entitlement/provisioning diagnosis?"
            else:
                explanation += " Identity mismatch likely contributes to the issue."
                follow_up = "Identity mismatch detected. Should I route admin correction guidance?"

        elif action_id == "webex.diagnose_provisioning_delay":
            likely_resolved = False
            verification_status = "diagnosed"
            diagnosis = exec_details.get("diagnosis_code", "provisioning_diagnosis_incomplete")
            explanation += f" Provisioning diagnosis result: {diagnosis}."
            if exec_details.get("requires_admin_action"):
                verification_status = "escalate"
                follow_up = "Provisioning appears blocked and likely requires IAM/Webex admin action."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    f"Provisioning diagnosis requires manual/admin action ({diagnosis}).",
                )
            else:
                verification_status = "needs_confirmation"
                confidence_delta = 10
                follow_up = "Provisioning appears in progress or non-blocking. Can the user retry and confirm?"

        elif action_id in {
            "webex.provide_audio_video_guidance",
            "webex.route_admin_escalation_guidance",
        }:
            likely_resolved = False
            verification_status = "routed"
            confidence_delta = 0
            explanation += " Guided/manual Webex support path was provided."
            follow_up = "Please complete the guided/admin steps and confirm whether the issue is resolved."

        elif action_id == "webex.check_personal_room_details":
            likely_resolved = False
            verification_status = "diagnosed"
            if exec_details.get("personal_room_available"):
                verification_status = "needs_confirmation"
                confidence_delta = 10
                explanation += " Personal Room details were found."
                follow_up = "Personal Room details were retrieved. Can the user access the room now?"
            else:
                explanation += " Personal Room details are missing or not enabled."
                follow_up = "Personal Room may need admin enablement/reset. Should I route escalation guidance?"

        elif action_id == "webex.check_webinar_entitlement":
            likely_resolved = False
            verification_status = "diagnosed"
            entitlement = exec_details.get("webinar_entitled")
            if entitlement is True:
                verification_status = "needs_confirmation"
                confidence_delta = 10
                explanation += " Webinar entitlement appears present."
                follow_up = "Entitlement appears present. Can the user retry webinar actions and confirm?"
            elif entitlement is False:
                explanation += " Webinar entitlement appears missing."
                follow_up = "Webinar entitlement appears missing and likely requires admin assignment."
                escalation_summary = _build_escalation_summary(
                    action,
                    execution,
                    "Webinar entitlement appears missing and requires admin assignment.",
                )
                verification_status = "escalate"
            else:
                explanation += " Webinar entitlement could not be directly verified with available scopes."
                follow_up = "Direct entitlement verification is scope-limited. Should I route admin validation guidance?"

        elif action_id == "webex.collect_escalation_artifacts":
            likely_resolved = False
            verification_status = "escalate"
            confidence_delta = 0
            explanation += " Escalation artifacts were collected."
            follow_up = "Evidence package is ready for Webex admin/Tech Care escalation."
            escalation_summary = _build_escalation_summary(
                action,
                execution,
                "Webex escalation artifacts collected and ready for handoff.",
            )

        else:
            likely_resolved = True
            verification_status = "needs_confirmation"
            confidence_delta = 10
            follow_up = f"{success_criteria} Are things working properly now?"

        if verification_status == "escalate":
            reason = (
                escalation_summary.get("why_escalation_required")
                if isinstance(escalation_summary, dict)
                else explanation
            )
            ticket_result = _create_itsm_fallback_ticket(action, execution, reason or "Escalation requested.")
            if escalation_summary is None:
                escalation_summary = _build_escalation_summary(action, execution, reason or "Escalation requested.")
            escalation_summary["itsm_ticket"] = ticket_result

            ticket_number = ((ticket_result.get("data") or {}).get("number") if ticket_result.get("success") else None)
            if ticket_number:
                follow_up = f"{follow_up} ServiceNow incident {ticket_number} was created for support follow-up."
            else:
                follow_up = f"{follow_up} ServiceNow auto-ticket creation is not configured or failed."

        return json.dumps(
            {
                "verification_status": verification_status,
                "likely_resolved": likely_resolved,
                "confidence_delta": confidence_delta,
                "explanation": explanation,
                "follow_up_prompt": follow_up,
                "escalation_summary": escalation_summary,
            }
        )

    except Exception as e:
        return json.dumps(
            {
                "verification_status": "error",
                "likely_resolved": False,
                "confidence_delta": 0,
                "explanation": f"Failed to verify action: {str(e)}",
                "follow_up_prompt": "I encountered an error verifying the resolution. Let me escalate this.",
                "escalation_summary": {
                    "flow_group": None,
                    "issue_type": None,
                    "actions_attempted": [],
                    "verification_outcome": "escalate",
                    "why_escalation_required": f"verification_exception: {str(e)}",
                },
            }
        )


verification_tool = FunctionTool(func=_verification_tool)
