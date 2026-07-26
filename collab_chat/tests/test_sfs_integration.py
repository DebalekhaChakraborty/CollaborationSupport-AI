import json
import pytest

from collab_chat.action_registry.registry_loader import registry
from collab_chat.integrations.sfs_adapter import SFSAdapter
from collab_chat.planner.action_selector import _action_selector
from collab_chat.tools.action_execution_tool import _action_execution_tool
from collab_chat.tools.precondition_checker_tool import _precondition_checker_tool
from collab_chat.tools.sfs_access_demo_flow import _sfs_access_demo_flow
from collab_chat.tools.verification_tool import _verification_tool


@pytest.fixture(autouse=True)
def _force_mock_sfs_mode(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "mock")


def _all_mock_users(adapter: SFSAdapter):
    return adapter._load_mock_json("users.json")


def _pick_user_with_group(adapter: SFSAdapter, group_name: str) -> str:
    group_key = str(group_name or "").strip().lower()
    for entry in _all_mock_users(adapter):
        groups = [str(g).strip().lower() for g in (entry.get("groups") or [])]
        if group_key in groups:
            return entry.get("user")
    raise AssertionError(f"No mock user found with group {group_name}")


def _pick_user_without_groups(adapter: SFSAdapter, disallowed_groups: set[str]) -> str:
    disallowed = {str(g).strip().lower() for g in disallowed_groups}
    for entry in _all_mock_users(adapter):
        user_groups = {str(g).strip().lower() for g in (entry.get("groups") or [])}
        if user_groups.isdisjoint(disallowed):
            return entry.get("user")
    raise AssertionError(f"No mock user found outside groups {sorted(disallowed_groups)}")


def _pick_user_by_mapping_issue(adapter: SFSAdapter, issue_code: str) -> str:
    mapping_rows = adapter._load_mock_json("mappings.json")
    for row in mapping_rows:
        if str(row.get("issue") or "").strip().lower() == str(issue_code or "").strip().lower():
            return row.get("user")
    raise AssertionError(f"No mapping row found for issue {issue_code}")


def test_sfs_action_registry_loading():
    expected_actions = [
        "sfs.validate_unc_path",
        "sfs.check_access",
        "sfs.check_share_permissions",
        "sfs.check_ntfs_permissions",
        "sfs.check_group_membership",
        "sfs.get_entitlement_details",
        "sfs.answer_faq",
        "sfs.test_dns",
        "sfs.test_connectivity",
        "sfs.check_mapping_issue",
        "sfs.suggest_net_use",
        "sfs.collect_escalation_artifacts",
        "sfs.validate_drive_mapping",
    ]
    for action_id in expected_actions:
        action = registry.get_action(action_id)
        assert action is not None, f"Missing SFS action: {action_id}"
        assert action.product == "SFS"
        assert action.integration_target is not None


def test_sfs_flow_group_action_selection():
    access = json.loads(
        _action_selector(
            "SFS",
            "sfs_access_security_issue",
            recommended_action_id="sfs.check_access",
        )
    )
    assert access["status"] == "success"
    assert access["selected_action"]["flow_group"] == "Access / Security issue"

    enquiry = json.loads(
        _action_selector(
            "SFS",
            "sfs_enquiry_help",
            recommended_action_id="sfs.answer_faq",
        )
    )
    assert enquiry["status"] == "success"
    assert enquiry["selected_action"]["flow_group"] == "Enquiry / Help"

    mapping = json.loads(
        _action_selector(
            "SFS",
            "sfs_mapping_issue",
            recommended_action_id="sfs.check_mapping_issue",
        )
    )
    assert mapping["status"] == "success"
    assert mapping["selected_action"]["flow_group"] == "Mapping Issues"


def test_unc_parsing_and_validation_mock():
    adapter = SFSAdapter()
    good = adapter.validate_unc_path("\\\\dev-windows-instance\\Finance\\Budget")
    assert good["ok"] is True
    assert good["details"]["is_valid"] is True

    parsed = adapter.parse_unc_path("\\\\dev-windows-instance\\Finance\\Budget")
    assert parsed["ok"] is True
    assert parsed["details"]["server"] == "dev-windows-instance"
    assert parsed["details"]["share"] == "Finance"

    bad = adapter.validate_unc_path("fs01\\Finance\\Budget")
    assert bad["ok"] is False


def test_mock_access_case_missing_entitlement():
    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": missing_user,
            "unc_path": "\\\\fs01\\Finance\\Budget",
            "expected_access": "read",
        },
    )
    assert result["ok"] is True
    assert result["details"]["diagnosis_code"] == "missing_entitlement"
    assert result["details"]["path_valid"] is True
    assert result["details"]["path_exists"] is True
    assert result["details"]["root_cause"] == "missing_entitlement"
    assert set(result["details"]["required_groups"]) == {"Finance_Read", "Finance_Modify"}
    assert "Finance_Read" not in result["details"]["user_groups"]
    assert "Finance_Modify" not in result["details"]["user_groups"]


def test_mock_access_case_uses_session_identity_by_default():
    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    result = adapter.execute(
        "sfs.check_access",
        {
            "identity_context": {"sam_account_name": missing_user},
            "unc_path": "\\\\fs01\\Finance\\Budget",
            "expected_access": "read",
        },
    )
    assert result["ok"] is True
    assert result["details"]["resolved_target_user"] == missing_user
    assert result["details"]["identity_resolution_source"] == "session_identity_context_default"
    assert result["details"]["checked_logged_in_user_by_default"] is True
    assert result["details"]["diagnosis_code"] == "missing_entitlement"


def test_mock_access_case_user_with_read_group_has_access():
    adapter = SFSAdapter()
    read_user = _pick_user_with_group(adapter, "Finance_Read")
    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": read_user,
            "unc_path": "\\\\fs01\\Finance\\Budget",
            "expected_access": "read",
        },
    )
    assert result["ok"] is True
    assert result["details"]["diagnosis_code"] == "access_expected"
    assert result["details"]["root_cause"] == "none"


def test_mock_access_case_user_with_modify_group_has_access():
    adapter = SFSAdapter()
    modify_user = _pick_user_with_group(adapter, "Finance_Modify")
    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": modify_user,
            "unc_path": "\\\\fs01\\Finance\\Budget",
            "expected_access": "modify",
        },
    )
    assert result["ok"] is True
    assert result["details"]["diagnosis_code"] == "access_expected"
    assert result["details"]["root_cause"] == "none"


def test_mock_access_case_ntfs_mismatch():
    adapter = SFSAdapter()
    permissions = adapter._load_mock_json("permissions.json")
    alpha_perm = next(
        (row for row in permissions if str(row.get("path") or "").lower().endswith("\\projects\\alpha")),
        None,
    )
    assert alpha_perm is not None
    share_modify_groups = set(alpha_perm.get("share_access", {}).get("modify_groups", []))
    ntfs_modify_groups = set(alpha_perm.get("ntfs_access", {}).get("modify_groups", []))
    mismatch_user = None
    for entry in _all_mock_users(adapter):
        groups = set(entry.get("groups") or [])
        if groups.intersection(share_modify_groups) and groups.isdisjoint(ntfs_modify_groups):
            mismatch_user = entry.get("user")
            break
    assert mismatch_user, "No mock user found for NTFS mismatch scenario."
    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": mismatch_user,
            "unc_path": "\\\\fs01\\Projects\\Alpha",
            "expected_access": "modify",
        },
    )
    assert result["ok"] is True
    assert result["details"]["diagnosis_code"] == "ntfs_mismatch"


def test_mock_mapping_issue_case_dns_fallback():
    adapter = SFSAdapter()
    mapping_user = _pick_user_by_mapping_issue(adapter, "dns_resolution_flaky")
    result = adapter.execute(
        "sfs.check_mapping_issue",
        {
            "target_user": mapping_user,
            "unc_path": "\\\\fs01\\Finance",
            "drive_letter": "Z",
        },
    )
    assert result["ok"] is True
    assert result["details"]["issue"] == "dns_resolution_flaky"
    assert any("FQDN" in item for item in result["recommendations"])


def test_mock_enquiry_case_owner_lookup():
    adapter = SFSAdapter()
    result = adapter.execute(
        "sfs.answer_faq",
        {
            "question": "who owns this share path?",
            "unc_path": "\\\\fs01\\HR\\Policies",
        },
    )
    assert result["ok"] is True
    assert "Owner:" in result["details"]["answer"]


def test_action_execution_routes_to_sfs_adapter(monkeypatch):
    called = {"execute": False}

    def fake_execute(action_name, params):
        called["execute"] = True
        return {
            "ok": True,
            "mode": "mock",
            "action": action_name,
            "summary": "fake sfs execution",
            "details": {"diagnosis_code": "mapping_ok"},
            "evidence": [],
            "recommendations": [],
        }

    from collab_chat.integrations import sfs_adapter as sfs_module

    monkeypatch.setattr(sfs_module.sfs_adapter, "execute", fake_execute)
    action = registry.get_action("sfs.check_mapping_issue")
    adapter = SFSAdapter()
    mapping_user = _pick_user_by_mapping_issue(adapter, "dns_resolution_flaky")
    result = json.loads(
        _action_execution_tool(
            json.dumps({"selected_action": action.model_dump()}),
            {"target_user": mapping_user, "unc_path": "\\\\fs01\\Finance"},
        )
    )

    assert called["execute"] is True
    assert result["status"] == "success"
    assert result["execution_classification"] == "sfs_adapter"


def test_precondition_sfs_missing_required_inputs():
    action = registry.get_action("sfs.check_access")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["target_user"],
            issue_type="sfs_access_security_issue",
        )
    )
    assert result["action_allowed"] is False
    assert "unc_path" in result["missing_inputs"]


def test_precondition_sfs_accepts_identity_context_for_target_user(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "mock")
    adapter = SFSAdapter()
    session_user = _all_mock_users(adapter)[0]
    identity_primary = session_user.get("email") or session_user.get("user")
    action = registry.get_action("sfs.check_access")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars={
                "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
                "identity_context": {"primary_email": identity_primary},
            },
            issue_type="sfs_access_security_issue",
        )
    )
    assert result["action_allowed"] is True


def test_precondition_sfs_winrm_configuration_guard(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "winrm")
    monkeypatch.delenv("SFS_WINRM_HOST", raising=False)
    monkeypatch.delenv("SFS_WINRM_USERNAME", raising=False)
    monkeypatch.delenv("SFS_WINRM_PASSWORD", raising=False)

    action = registry.get_action("sfs.check_access")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars=["target_user", "unc_path"],
            issue_type="sfs_access_security_issue",
        )
    )
    assert result["action_allowed"] is False
    assert any("WinRM mode is enabled" in reason for reason in result["blocking_reasons"])


def test_precondition_sfs_ad_guard_when_identity_source_not_ad(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "winrm")
    monkeypatch.setenv("SFS_WINRM_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_WINRM_USERNAME", "lab\\winrm_user")
    monkeypatch.setenv("SFS_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("SFS_IDENTITY_SOURCE", "local")
    monkeypatch.setenv("SFS_AD_QUERY_MODE", "winrm_powershell")
    monkeypatch.setenv("SFS_AD_QUERY_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_ALLOW_LOCAL_GROUP_FALLBACK", "false")

    action = registry.get_action("sfs.check_access")
    result = json.loads(
        _precondition_checker_tool(
            json.dumps({"selected_action": action.model_dump()}),
            context_vars={"target_user": "demo.user", "unc_path": "\\\\dev-windows-instance\\Finance\\Budget"},
            issue_type="sfs_access_security_issue",
        )
    )
    assert result["action_allowed"] is False
    assert any("SFS_IDENTITY_SOURCE=ad" in reason for reason in result["blocking_reasons"])


def test_winrm_mode_mocked_command_wrapper(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "winrm")
    monkeypatch.setenv("SFS_WINRM_HOST", "winvm01")
    monkeypatch.setenv("SFS_WINRM_USERNAME", "lab\\admin")
    monkeypatch.setenv("SFS_WINRM_PASSWORD", "demo-pass")

    adapter = SFSAdapter()

    class FakeWinRMClient:
        def run_ps(self, script):
            assert "Test-Connection" in script
            return {"ok": True, "status_code": 0, "stdout": "true", "stderr": "", "error": None}

    monkeypatch.setattr(adapter, "_winrm_client", lambda: FakeWinRMClient())
    result = adapter.test_connectivity("fs01")
    assert result["ok"] is True
    assert result["mode"] == "winrm"
    assert result["details"]["reachable"] is True


def test_sfs_structured_output_shape():
    adapter = SFSAdapter()
    result = adapter.execute("sfs.test_dns", {"server": "fs01"})
    assert set(result.keys()) == {"ok", "mode", "action", "summary", "steps", "details", "evidence", "recommendations"}


def test_winrm_check_access_missing_entitlement_diagnosis(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "winrm")
    monkeypatch.setenv("SFS_DEFAULT_SERVER", "dev-windows-instance")
    monkeypatch.setenv("SFS_WINRM_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_WINRM_USERNAME", "lab\\winrm_user")
    monkeypatch.setenv("SFS_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("SFS_IDENTITY_SOURCE", "ad")
    monkeypatch.setenv("SFS_AD_QUERY_MODE", "winrm_powershell")
    monkeypatch.setenv("SFS_AD_QUERY_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_ALLOW_LOCAL_GROUP_FALLBACK", "false")

    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    class FakeWinRMClient:
        def run_ps(self, script):
            if "Get-SmbShare" in script:
                payload = {
                    "server": "dev-windows-instance",
                    "share": "Finance",
                    "subpath": "Budget",
                    "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
                    "share_exists": True,
                    "share_path": "C:\\Shares\\Finance",
                    "folder_path": "C:\\Shares\\Finance\\Budget",
                    "folder_exists": True,
                    "share_access": [
                        {
                            "AccountName": "DEV-WINDOWS-INS\\Finance_Read",
                            "AccessControlType": "Allow",
                            "AccessRight": "Read",
                            "Name": "Finance",
                        },
                        {
                            "AccountName": "DEV-WINDOWS-INS\\Finance_Modify",
                            "AccessControlType": "Allow",
                            "AccessRight": "Change",
                            "Name": "Finance",
                        },
                    ],
                    "ntfs_permissions": [
                        {
                            "IdentityReference": "DEV-WINDOWS-INS\\Finance_Read",
                            "AccessControlType": "Allow",
                            "FileSystemRights": "ReadAndExecute",
                            "IsInherited": True,
                        },
                        {
                            "IdentityReference": "DEV-WINDOWS-INS\\Finance_Modify",
                            "AccessControlType": "Allow",
                            "FileSystemRights": "Modify",
                            "IsInherited": True,
                        },
                    ],
                    "candidate_groups": ["Finance_Read", "Finance_Modify"],
                    "has_get_smb_share": True,
                    "has_get_smb_share_access": True,
                }
                return {"ok": True, "status_code": 0, "stdout": json.dumps(payload), "stderr": "", "error": None}
            if "Get-ADUser" in script:
                ad_payload = {
                    "status": "ok",
                    "has_ad_cmdlets": True,
                    "attempted_identities": [missing_user],
                    "resolved_identity": missing_user,
                    "lookup_method": "identity",
                    "ad_user": {
                        "sam_account_name": missing_user,
                        "user_principal_name": f"{missing_user}@corp.local",
                        "mail": f"{missing_user}@corp.local",
                        "distinguished_name": "CN=Demo,OU=Users,DC=corp,DC=local",
                    },
                    "ad_groups": [],
                    "ad_group_names": [],
                    "matched_groups": [],
                    "missing_required_groups": ["Finance_Read", "Finance_Modify"],
                }
                return {"ok": True, "status_code": 0, "stdout": json.dumps(ad_payload), "stderr": "", "error": None}
            raise AssertionError("Unexpected script dispatched")

    monkeypatch.setattr(adapter, "_winrm_client", lambda: FakeWinRMClient())
    monkeypatch.setattr(adapter, "_ad_query_client", lambda: FakeWinRMClient())
    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": missing_user,
            "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
            "expected_access": "read",
        },
    )

    assert result["ok"] is True
    details = result["details"]
    assert details["path_valid"] is True
    assert details["server"] == "dev-windows-instance"
    assert details["share"] == "Finance"
    assert details["subpath"] == "Budget"
    assert details["share_exists"] is True
    assert details["folder_exists"] is True
    assert set(details["required_groups"]) == {"Finance_Read", "Finance_Modify"}
    assert details["user_ad_groups"] == []
    assert details["user_groups"] == []
    assert details["root_cause"] == "missing_entitlement"
    assert details["diagnosis_code"] == "missing_entitlement"
    assert details["ad_membership_validation"]["status"] == "ok"
    assert len(result["steps"]) >= 7


def test_winrm_check_access_ad_cmdlets_missing(monkeypatch):
    monkeypatch.setenv("SFS_MODE", "winrm")
    monkeypatch.setenv("SFS_DEFAULT_SERVER", "dev-windows-instance")
    monkeypatch.setenv("SFS_WINRM_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_WINRM_USERNAME", "lab\\winrm_user")
    monkeypatch.setenv("SFS_WINRM_PASSWORD", "demo-pass")
    monkeypatch.setenv("SFS_IDENTITY_SOURCE", "ad")
    monkeypatch.setenv("SFS_AD_QUERY_MODE", "winrm_powershell")
    monkeypatch.setenv("SFS_AD_QUERY_HOST", "dev-windows-instance")
    monkeypatch.setenv("SFS_ALLOW_LOCAL_GROUP_FALLBACK", "false")

    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})

    class FakeWinRMClient:
        def run_ps(self, script):
            if "Get-SmbShare" in script:
                payload = {
                    "server": "dev-windows-instance",
                    "share": "Finance",
                    "subpath": "Budget",
                    "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
                    "share_exists": True,
                    "share_path": "C:\\Shares\\Finance",
                    "folder_path": "C:\\Shares\\Finance\\Budget",
                    "folder_exists": True,
                    "share_access": [
                        {
                            "AccountName": "DEV-WINDOWS-INS\\Finance_Read",
                            "AccessControlType": "Allow",
                            "AccessRight": "Read",
                            "Name": "Finance",
                        }
                    ],
                    "ntfs_permissions": [
                        {
                            "IdentityReference": "DEV-WINDOWS-INS\\Finance_Read",
                            "AccessControlType": "Allow",
                            "FileSystemRights": "ReadAndExecute",
                            "IsInherited": True,
                        }
                    ],
                    "candidate_groups": ["Finance_Read"],
                    "has_get_smb_share": True,
                    "has_get_smb_share_access": True,
                }
                return {"ok": True, "status_code": 0, "stdout": json.dumps(payload), "stderr": "", "error": None}
            if "Get-ADUser" in script:
                ad_payload = {
                    "status": "ad_cmdlets_missing",
                    "has_ad_cmdlets": False,
                    "attempted_identities": [missing_user],
                    "ad_user": None,
                    "ad_groups": [],
                    "matched_groups": [],
                    "missing_required_groups": [],
                    "error": "ActiveDirectory module is unavailable on AD query host.",
                }
                return {"ok": True, "status_code": 0, "stdout": json.dumps(ad_payload), "stderr": "", "error": None}
            raise AssertionError("Unexpected script dispatched")

    monkeypatch.setattr(adapter, "_winrm_client", lambda: FakeWinRMClient())
    monkeypatch.setattr(adapter, "_ad_query_client", lambda: FakeWinRMClient())

    result = adapter.execute(
        "sfs.check_access",
        {
            "target_user": missing_user,
            "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
            "expected_access": "read",
        },
    )

    assert result["ok"] is True
    assert result["details"]["diagnosis_code"] == "insufficient_evidence"
    assert result["details"]["root_cause"] == "insufficient_evidence"
    assert result["details"]["ad_membership_validation"]["status"] == "ad_cmdlets_missing"


def test_sfs_verification_is_nuanced():
    action = registry.get_action("sfs.check_access")
    execution = {
        "status": "success",
        "details": {
            "details": {
                "details": {
                    "diagnosis_code": "missing_entitlement"
                }
            }
        },
    }
    result = json.loads(
        _verification_tool(
            json.dumps({"selected_action": action.model_dump()}),
            json.dumps(execution),
        )
    )
    assert result["verification_status"] in {"diagnosed", "escalate", "not_resolved"}
    assert result["likely_resolved"] is False


def test_sfs_adapter_resolve_target_user_uses_session_default_when_no_override():
    adapter = SFSAdapter()
    resolved = adapter._resolve_target_user(
        {
            "identity_context": {"sam_account_name": "demo.user"},
            "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
        }
    )
    assert resolved["user"] == "demo.user"
    assert resolved["source"] == "session_identity_context_default"


def test_sfs_adapter_resolve_target_user_explicit_override_beats_session_default():
    adapter = SFSAdapter()
    resolved = adapter._resolve_target_user(
        {
            "identity_context": {"sam_account_name": "session.user"},
            "target_user": "explicit.user",
            "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
        }
    )
    assert resolved["user"] == "explicit.user"
    assert resolved["source"] == "explicit_action_param_override"


def test_sfs_adapter_resolve_target_user_maps_email_to_windows_localpart():
    adapter = SFSAdapter()
    resolved = adapter._resolve_target_user(
        {
            "target_email": "john.smith@company.com",
            "unc_path": "\\\\dev-windows-instance\\Finance\\Budget",
        }
    )
    assert resolved["user"] == "john.smith"
    assert resolved["source"] == "explicit_action_param_override"


def test_sfs_access_demo_flow_requires_target_user_when_missing():
    response = json.loads(
        _sfs_access_demo_flow(
            user_text="I cannot access \\\\fs01\\Finance\\Budget",
        )
    )
    assert response["status"] == "blocked"
    assert response["flow_id"] == "sfs_shared_folder_access_denied_demo"
    assert "Target user identity is required" in response["summary"]


def test_sfs_access_demo_flow_uses_session_user_by_default():
    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    response = json.loads(
        _sfs_access_demo_flow(
            user_text="I cannot access \\\\fs01\\Finance\\Budget",
            session_user=missing_user,
        )
    )
    assert response["status"] == "success"
    assert response["identity_resolution_source"] == "session_identity_context_default"
    assert response["checked_logged_in_user_by_default"] is True
    assert response["diagnosis"]["diagnosis_code"] == "missing_entitlement"


def test_sfs_access_demo_flow_missing_entitlement_with_explicit_user():
    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    response = json.loads(
        _sfs_access_demo_flow(
            user_text="I cannot access \\\\fs01\\Finance\\Budget",
            target_user=missing_user,
        )
    )
    assert response["status"] == "success"
    assert response["diagnosis"]["diagnosis_code"] == "missing_entitlement"
    assert response["diagnosis"]["root_cause"] == "missing_entitlement"


def test_sfs_access_demo_flow_explicit_user_overrides_session_default():
    adapter = SFSAdapter()
    missing_user = _pick_user_without_groups(adapter, {"Finance_Read", "Finance_Modify"})
    read_user = _pick_user_with_group(adapter, "Finance_Read")
    response = json.loads(
        _sfs_access_demo_flow(
            user_text="I cannot access \\\\fs01\\Finance\\Budget",
            session_user=read_user,
            target_user=missing_user,
        )
    )
    assert response["status"] == "success"
    assert response["identity_resolution_source"] == "explicit_action_param_override"
    assert response["inputs"]["target_user"] == missing_user
    assert response["diagnosis"]["diagnosis_code"] == "missing_entitlement"
