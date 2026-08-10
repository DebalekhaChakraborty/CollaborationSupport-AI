import json
import pytest
from collab_chat.action_registry.registry_loader import registry
from collab_chat.planner.action_selector import action_selector
from collab_chat.planner.reasoning_composer import (
    _filter_actions_by_products,
    _first_missing_input_question,
    _resolve_canonical_issue_type,
)

def test_registry_loads_correctly():
    actions = registry.get_all_actions()
    # Now we have 10 actions loaded (4 initial + 4 new SharePoint actions + 2 new OneDrive)
    assert len(actions) >= 10
    
    # Verify exact action schema keys mapped correctly
    sp_action = registry.get_action("sharepoint.resend_guest_invite")
    assert sp_action is not None
    assert sp_action.product == "SharePoint"
    assert "external_access" in sp_action.issue_types
    assert "target_email" in sp_action.required_inputs
    assert sp_action.requires_approval is True

def test_action_selector_picks_by_id():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("SharePoint", "external_access", "sharepoint.resend_guest_invite")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "sharepoint.resend_guest_invite"
    
def test_action_selector_picks_by_issue_type():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("OneDrive", "sync_error_red_x", "onedrive.check_cloud_quota")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "onedrive.check_cloud_quota"

def test_action_selector_picks_quota():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("OneDrive", "quota_exceeded_error")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "onedrive.check_cloud_quota"

def test_action_selector_picks_sharepoint_get_owner():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("SharePoint", "site_owner_lookup")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "sharepoint.get_site_owner_details"
    
def test_action_selector_picks_sharepoint_admin_deletion():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("SharePoint", "site_deletion_support")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "sharepoint.delete_site_support"


def test_action_selector_ambiguous_without_recommended_action():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("Slack", "slack_provisioning_access")
    result = json.loads(result_json)
    assert result["status"] == "ambiguous_action_match"
    assert len(result["candidate_action_ids"]) > 1


def test_action_selector_accepts_planner_recommended_action_when_issue_type_mismatch():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("OneDrive", "quota_exceeded_error", "onedrive.restart_sync")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "onedrive.restart_sync"
    assert "selection_warning" in result


def test_action_selector_restart_sync_supports_files_not_syncing_issue_type():
    from collab_chat.planner.action_selector import _action_selector
    result_json = _action_selector("OneDrive", "files_not_syncing", "onedrive.restart_sync")
    result = json.loads(result_json)
    assert result["status"] == "success"
    assert result["selected_action"]["action_id"] == "onedrive.restart_sync"


def test_reasoning_composer_filters_actions_by_sop_product():
    all_actions = registry.get_all_actions()
    filtered = _filter_actions_by_products(all_actions, ["Webex"])
    assert filtered
    assert all(a.product == "Webex" for a in filtered)


def test_first_missing_input_question_for_target_host():
    q = _first_missing_input_question(["target_host"], ["Is the OneDrive client running?"])
    assert q == "Which registered Windows endpoint should I run diagnostics on?"


def test_first_missing_input_question_for_target_user_id():
    q = _first_missing_input_question(["target_user_id"], ["Is the OneDrive client running?"])
    assert q == "Which user account should I validate in OneDrive (email/UPN)?"


def test_resolve_canonical_issue_type_uses_matched_requested_issue():
    action = registry.get_action("onedrive.restart_sync")
    sop_payloads = [
        {
            "product": "OneDrive",
            "issue_types": ["files_not_syncing", "processing_changes_stuck"],
            "requested_issue_type": "processing_changes_stuck",
            "issue_type_matched": True,
        }
    ]
    issue, pool, source = _resolve_canonical_issue_type(
        sop_payloads=sop_payloads,
        sop_issue_types=["files_not_syncing", "processing_changes_stuck"],
        selected_action=action,
        actions=registry.get_actions_by_product("OneDrive"),
    )
    assert issue == "processing_changes_stuck"
    assert "files_not_syncing" in pool
    assert source == "requested_issue_type_matched"


def test_resolve_canonical_issue_type_avoids_unknown_requested_label():
    action = registry.get_action("onedrive.restart_sync")
    sop_payloads = [
        {
            "product": "OneDrive",
            "issue_types": ["files_not_syncing", "processing_changes_stuck"],
            "requested_issue_type": "sync_issue",
            "issue_type_matched": False,
        }
    ]
    issue, _, source = _resolve_canonical_issue_type(
        sop_payloads=sop_payloads,
        sop_issue_types=["files_not_syncing", "processing_changes_stuck"],
        selected_action=action,
        actions=registry.get_actions_by_product("OneDrive"),
    )
    assert issue in {"files_not_syncing", "processing_changes_stuck"}
    assert source in {"selected_action_intersection", "canonical_pool_fallback"}
