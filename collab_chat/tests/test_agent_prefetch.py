from typing import Any, Dict

import collab_chat.agent as agent_module


class _DummyCallbackContext:
    def __init__(self, state: Dict[str, Any]):
        self.state = state


def test_ensure_persona_prefetches_devices_on_first_callback(monkeypatch):
    calls = {"identity": 0, "devices": 0}

    def _fake_identity_prefetch(state: Dict[str, Any]) -> Dict[str, Any]:
        calls["identity"] += 1
        state["identity_context"] = {"upn": "user@example.com", "aad_object_id": "abc-123"}
        return {"ok": True, "source": "session"}

    def _fake_device_prefetch(state: Dict[str, Any]) -> Dict[str, Any]:
        calls["devices"] += 1
        state["allowed_hosts"] = ["windows-01"]
        return {"ok": True, "allowed_hosts": ["windows-01"], "source": "graph.registeredDevices"}

    monkeypatch.setattr(agent_module, "ensure_identity_context_in_state", _fake_identity_prefetch)
    monkeypatch.setattr(agent_module, "hydrate_allowed_hosts_from_state", _fake_device_prefetch)

    ctx = _DummyCallbackContext({"session": {"state": {"persona": {"displayName": "Deba"}}}})
    agent_module.ensure_persona(ctx)

    assert calls["identity"] == 1
    assert calls["devices"] == 1
    assert ctx.state["device_prefetch_attempted"] is True
    assert ctx.state["device_prefetch_result"]["ok"] is True
    assert ctx.state["allowed_hosts"] == ["windows-01"]


def test_ensure_persona_skips_second_device_prefetch(monkeypatch):
    calls = {"identity": 0, "devices": 0}

    def _fake_identity_prefetch(state: Dict[str, Any]) -> Dict[str, Any]:
        calls["identity"] += 1
        return {"ok": True, "source": "session"}

    def _fake_device_prefetch(_: Dict[str, Any]) -> Dict[str, Any]:
        calls["devices"] += 1
        return {"ok": True}

    monkeypatch.setattr(agent_module, "ensure_identity_context_in_state", _fake_identity_prefetch)
    monkeypatch.setattr(agent_module, "hydrate_allowed_hosts_from_state", _fake_device_prefetch)

    ctx = _DummyCallbackContext(
        {
            "persona": {"displayName": "Deba"},
            "device_prefetch_attempted": True,
            "device_prefetch_result": {"ok": True, "allowed_hosts": ["windows-01"]},
        }
    )
    agent_module.ensure_persona(ctx)

    assert calls["identity"] == 1
    assert calls["devices"] == 0
    assert ctx.state["device_prefetch_result"]["allowed_hosts"] == ["windows-01"]


def test_ensure_persona_preserves_an_initially_empty_session_state(monkeypatch):
    def _fake_identity_prefetch(state: Dict[str, Any]) -> Dict[str, Any]:
        state["identity_context"] = {"primary_email": "user@example.com"}
        return {"ok": True}

    def _fake_device_prefetch(state: Dict[str, Any]) -> Dict[str, Any]:
        state["allowed_hosts"] = ["windows-01"]
        return {"ok": True, "allowed_hosts": ["windows-01"]}

    monkeypatch.setattr(agent_module, "ensure_identity_context_in_state", _fake_identity_prefetch)
    monkeypatch.setattr(agent_module, "hydrate_allowed_hosts_from_state", _fake_device_prefetch)

    ctx = _DummyCallbackContext({})
    agent_module.ensure_persona(ctx)

    assert ctx.state["identity_context"]["primary_email"] == "user@example.com"
    assert ctx.state["allowed_hosts"] == ["windows-01"]


def test_agent_exposes_the_tool_names_used_by_its_instruction():
    tool_names = {tool.name for tool in agent_module.collab_chat.tools}
    assert {"precondition_checker_tool", "action_execution_tool"}.issubset(tool_names)
