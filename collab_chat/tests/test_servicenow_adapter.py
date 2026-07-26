from collab_chat.integrations.servicenow_adapter import ServiceNowAdapter


def test_servicenow_adapter_not_configured(monkeypatch):
    monkeypatch.delenv("SNOW_INSTANCE_NAME", raising=False)
    monkeypatch.delenv("SNOW_USER", raising=False)
    monkeypatch.delenv("SNOW_PASSWORD", raising=False)

    adapter = ServiceNowAdapter()
    result = adapter.create_incident(
        short_description="Test escalation",
        description="Test description",
    )

    assert result["success"] is False
    assert result["integration"] == "servicenow_itsm"
    assert "SNOW_INSTANCE_NAME" in (result.get("error") or "")

