import os
from typing import Any, Dict

from google.adk.tools import FunctionTool, ToolContext

from collab_chat.config import ENDPOINT_WINRM_HOST
from collab_chat.integrations.entra_adapter import entra_adapter
from collab_chat.tools.identity_context_tool import (
    _extract_allowed_hosts_from_devices,
    ensure_identity_context_in_state,
)


def _read_identity_context(state: Dict[str, Any]) -> Dict[str, Any]:
    identity = state.get("identity_context") or {}
    if not isinstance(identity, dict):
        return {}
    return identity


def _configured_endpoint_host() -> str:
    return (
        os.environ.get("ENDPOINT_WINRM_HOST")
        or os.environ.get("WINRM_HOST")
        or ENDPOINT_WINRM_HOST
        or ""
    ).strip().lower()


def hydrate_allowed_hosts_from_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Shared implementation to fetch devices and populate allowed_hosts in state.
    Useful both for tool calls and eager callback prefetch.
    """
    if "identity_context" not in state:
        ensure_identity_context_in_state(state)

    identity = _read_identity_context(state)
    id_candidates = []
    for value in (
        identity.get("upn"),
        identity.get("primary_email"),
        identity.get("aad_object_id"),
    ):
        s = str(value or "").strip()
        if s and s not in id_candidates:
            id_candidates.append(s)

    if not id_candidates:
        return {
            "ok": False,
            "allowed_hosts": [],
            "source": "none",
            "error": "Missing identity context (aad_object_id/upn). Call identity_context_tool first.",
        }

    response: Dict[str, Any] = {}
    attempted: list[str] = []
    for identity_value in id_candidates:
        attempted.append(identity_value)
        candidate_res = entra_adapter.get_registered_devices(identity_value)
        if candidate_res.get("success"):
            response = candidate_res
            break
        response = candidate_res

    if not response.get("success"):
        fallback_devices = identity.get("devices") or []
        fallback_hosts = _extract_allowed_hosts_from_devices(fallback_devices)
        if fallback_hosts:
            state["allowed_hosts"] = fallback_hosts
            state["allowed_hosts_source"] = "identity_context.devices_fallback"
            identity["allowed_hosts"] = fallback_hosts
            identity["allowed_hosts_source"] = "identity_context.devices_fallback"
            state["identity_context"] = identity
            return {
                "ok": True,
                "allowed_hosts": fallback_hosts,
                "devices_count": len(fallback_devices) if isinstance(fallback_devices, list) else 0,
                "source": "identity_context.devices_fallback",
                "warning": response.get("error") or "Graph device lookup failed; using identity_context devices.",
                "attempted_identity_values": attempted,
                "error": None,
            }

        endpoint_host = _configured_endpoint_host()
        if endpoint_host:
            state["allowed_hosts"] = [endpoint_host]
            state["allowed_hosts_source"] = "endpoint_config_fallback"
            identity["allowed_hosts"] = [endpoint_host]
            identity["allowed_hosts_source"] = "endpoint_config_fallback"
            state["identity_context"] = identity
            return {
                "ok": True,
                "allowed_hosts": [endpoint_host],
                "devices_count": 0,
                "source": "endpoint_config_fallback",
                "warning": (
                    response.get("error")
                    or "Graph device lookup failed; using ENDPOINT_WINRM_HOST fallback."
                ),
                "attempted_identity_values": attempted,
                "error": None,
            }

        try:
            print(
                "[aad_get_my_devices] Graph lookup failed",
                {
                    "attempted_identity_values": attempted,
                    "http_status": response.get("http_status"),
                    "error": response.get("error"),
                },
            )
        except Exception:
            pass
        return {
            "ok": False,
            "allowed_hosts": [],
            "source": "graph.registeredDevices",
            "error": response.get("error") or "Failed to read registered devices from Entra.",
            "http_status": response.get("http_status"),
            "attempted_identity_values": attempted,
        }

    payload = response.get("data") or {}
    devices = payload.get("devices") or []
    allowed_hosts = payload.get("allowed_hosts") or _extract_allowed_hosts_from_devices(devices)
    if not isinstance(allowed_hosts, list):
        allowed_hosts = []
    allowed_hosts_source = "graph.registeredDevices"
    if not allowed_hosts:
        endpoint_host = _configured_endpoint_host()
        if endpoint_host:
            allowed_hosts = [endpoint_host]
            allowed_hosts_source = "endpoint_config_fallback"

    # Update state for downstream endpoint actions.
    state["allowed_hosts"] = allowed_hosts
    state["allowed_hosts_source"] = allowed_hosts_source
    identity["allowed_hosts"] = allowed_hosts
    identity["allowed_hosts_source"] = allowed_hosts_source
    identity["devices"] = devices
    state["identity_context"] = identity

    return {
        "ok": True,
        "allowed_hosts": allowed_hosts,
        "devices_count": len(devices) if isinstance(devices, list) else 0,
        "source": allowed_hosts_source,
        "attempted_identity_values": attempted,
        "error": None,
    }


def aad_get_my_devices(tool_context: ToolContext) -> Dict[str, Any]:
    """
    Fetch current caller registered devices from Entra/Graph and populate allowed hosts.
    """
    state: Dict[str, Any] = tool_context.state or {}
    if tool_context.state is None:
        tool_context.state = state
    return hydrate_allowed_hosts_from_state(state)


aad_get_my_devices_tool = FunctionTool(func=aad_get_my_devices)
