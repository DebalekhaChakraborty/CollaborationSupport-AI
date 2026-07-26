from collab_chat.tools.itsm_ticket_tool import create_itsm_ticket


def test_create_itsm_ticket_success(monkeypatch):
    import collab_chat.integrations.servicenow_adapter as snow_module

    monkeypatch.setattr(
        snow_module.servicenow_adapter,
        "create_incident",
        lambda **kwargs: {
            "success": True,
            "http_status": 201,
            "integration": "servicenow_itsm",
            "data": {"number": "INC0012345", "sys_id": "abc"},
            "error": None,
        },
    )

    result = create_itsm_ticket(
        user_request="My OneDrive is not syncing",
        error_summary="planner mapping failed",
        context_json='{"target_host":"dev-windows-instance","target_email":"user@example.com"}',
    )

    assert result["status"] == "ticket_created"
    assert result["ticket_number"] == "INC0012345"
    assert result["integration"] == "servicenow_itsm"


def test_create_itsm_ticket_failure(monkeypatch):
    import collab_chat.integrations.servicenow_adapter as snow_module

    monkeypatch.setattr(
        snow_module.servicenow_adapter,
        "create_incident",
        lambda **kwargs: {
            "success": False,
            "http_status": None,
            "integration": "servicenow_itsm",
            "data": None,
            "error": "SNOW_INSTANCE_NAME is not configured.",
        },
    )

    result = create_itsm_ticket(
        user_request="My OneDrive is not syncing",
        error_summary="planner mapping failed",
        context_json='{"target_host":"dev-windows-instance"}',
    )

    assert result["status"] == "ticket_failed"
    assert result["ticket_number"] is None
    assert "Could not create ServiceNow incident" in result["message"]
