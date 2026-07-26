from collab_chat.tools.identity_context_tool import ensure_identity_context_in_state


def test_identity_context_uses_manager_from_persona():
    state = {
        "persona": {
            "displayName": "Test User",
            "mail": "test.user@example.com",
            "userPrincipalName": "test.user@example.com",
            "manager": {
                "displayName": "Manager One",
                "mail": "manager.one@example.com",
            },
        }
    }

    result = ensure_identity_context_in_state(state)
    assert result["ok"] is True
    manager = result["identity"]["manager"]
    assert manager["name"] == "Manager One"
    assert manager["email"] == "manager.one@example.com"


def test_identity_context_manager_defaults_to_none_when_missing():
    state = {
        "persona": {
            "displayName": "No Manager User",
            "mail": "nomgr.user@example.com",
            "userPrincipalName": "nomgr.user@example.com",
        }
    }

    result = ensure_identity_context_in_state(state)
    assert result["ok"] is True
    manager = result["identity"]["manager"]
    assert manager["name"] is None
    assert manager["email"] is None
