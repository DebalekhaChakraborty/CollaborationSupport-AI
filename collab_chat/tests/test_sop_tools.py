import json

from collab_chat.tools.sop_tools import _sop_retriever


def test_sop_retriever_matches_product_alias_for_onedrive():
    sop = json.loads(_sop_retriever("onedrive sync issue", ""))
    assert sop["product"] == "OneDrive"
    assert "files_not_syncing" in sop["issue_types"]


def test_sop_retriever_returns_product_sop_when_issue_type_unknown():
    sop = json.loads(_sop_retriever("OneDrive", "nonexistent_issue_type"))
    assert sop["product"] == "OneDrive"
    assert sop["requested_issue_type"] == "nonexistent_issue_type"
    assert sop["issue_type_matched"] is False
    assert len(sop.get("action_candidates", [])) > 0
