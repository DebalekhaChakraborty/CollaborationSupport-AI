import os
from typing import Any, Dict, List, Optional

import requests

from collab_chat.config import (
    WEBEX_ACCESS_TOKEN,
    WEBEX_ALLOW_REAL_WITHOUT_TOKEN,
    WEBEX_BASE_URL,
    WEBEX_INTEGRATION_MODE,
    WEBEX_ORG_ID,
    WEBEX_SITE_NAME,
    WEBEX_TIMEOUT_SECONDS,
)


class WebexAdapter:
    """Thin Webex Meetings/Control Hub adapter with mock-first diagnostics."""

    def __init__(self):
        self.base_url = WEBEX_BASE_URL
        self.access_token = WEBEX_ACCESS_TOKEN
        self.integration_mode = WEBEX_INTEGRATION_MODE
        self.org_id = WEBEX_ORG_ID
        self.site_name = WEBEX_SITE_NAME
        self.timeout_seconds = WEBEX_TIMEOUT_SECONDS
        self.allow_real_without_token = WEBEX_ALLOW_REAL_WITHOUT_TOKEN

        self._mock_people: List[Dict[str, Any]] = [
            {
                "id": "mock-person-001",
                "emails": ["user@company.com"],
                "displayName": "User Company",
                "status": "active",
                "host_entitled": False,
                "webinar_entitled": False,
                "personalRoomLink": "https://company.webex.com/meet/user",
                "slack_linked": True,
            },
            {
                "id": "mock-person-002",
                "emails": ["host.user@company.com"],
                "displayName": "Host User",
                "status": "active",
                "host_entitled": True,
                "webinar_entitled": True,
                "personalRoomLink": "https://company.webex.com/meet/host.user",
                "slack_linked": True,
            },
            {
                "id": "mock-person-003",
                "emails": ["delayed.user@company.com"],
                "displayName": "Delayed User",
                "status": "pending_provisioning",
                "host_entitled": False,
                "webinar_entitled": False,
                "personalRoomLink": None,
                "slack_linked": False,
            },
        ]
        self._mock_recordings: List[Dict[str, Any]] = [
            {
                "id": "rec-1001",
                "meetingId": "meet-123",
                "hostEmail": "host.user@company.com",
                "status": "available",
                "title": "Weekly Project Review",
                "downloadLink": "https://example.invalid/webex/recordings/rec-1001",
            },
            {
                "id": "rec-1002",
                "meetingId": "meet-456",
                "hostEmail": "host.user@company.com",
                "status": "processing",
                "title": "All Hands",
                "downloadLink": None,
            },
        ]

    def _refresh_runtime_settings(self):
        self.base_url = os.environ.get("WEBEX_BASE_URL", self.base_url)
        self.access_token = os.environ.get("WEBEX_ACCESS_TOKEN", self.access_token)
        self.integration_mode = os.environ.get("WEBEX_INTEGRATION_MODE", self.integration_mode).lower()
        self.org_id = os.environ.get("WEBEX_ORG_ID", self.org_id)
        self.site_name = os.environ.get("WEBEX_SITE_NAME", self.site_name)
        self.timeout_seconds = int(os.environ.get("WEBEX_TIMEOUT_SECONDS", str(self.timeout_seconds)))
        self.allow_real_without_token = os.environ.get(
            "WEBEX_ALLOW_REAL_WITHOUT_TOKEN",
            "true" if self.allow_real_without_token else "false",
        ).lower() == "true"

    def _normalized(
        self,
        success: bool,
        data: Any = None,
        error: Optional[str] = None,
        http_status: Optional[int] = None,
    ) -> Dict[str, Any]:
        return {
            "success": success,
            "http_status": http_status,
            "integration": "webex_api",
            "data": data,
            "error": error,
        }

    def _is_mock_mode(self) -> bool:
        self._refresh_runtime_settings()
        if self.integration_mode == "mock":
            return True
        if self.integration_mode == "real":
            return False
        # auto mode: fallback to mock if token is missing.
        return not bool((self.access_token or "").strip())

    def _headers(self) -> Optional[Dict[str, str]]:
        token = (self.access_token or "").strip()
        if not token and not self.allow_real_without_token:
            return None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _api_request(
        self,
        endpoint: str,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        headers = self._headers()
        if headers is None:
            return self._normalized(
                success=False,
                http_status=401,
                error="WEBEX_ACCESS_TOKEN is missing. Set WEBEX_INTEGRATION_MODE=mock for demo mode.",
            )

        url = f"{self.base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        try:
            response = requests.request(
                method=method.upper(),
                url=url,
                headers=headers,
                params=params,
                json=json_body,
                timeout=self.timeout_seconds,
            )
            payload: Dict[str, Any]
            try:
                payload = response.json()
            except Exception:
                payload = {}

            if response.status_code >= 400:
                error = (
                    payload.get("message")
                    or payload.get("errors", [{}])[0].get("description")
                    if isinstance(payload.get("errors"), list) and payload.get("errors")
                    else response.text
                )
                return self._normalized(
                    success=False,
                    http_status=response.status_code,
                    data=payload or None,
                    error=f"Webex API HTTP error: {error or f'HTTP {response.status_code}'}",
                )

            return self._normalized(
                success=True,
                http_status=response.status_code,
                data=payload if payload else None,
            )
        except requests.RequestException as exc:
            return self._normalized(
                success=False,
                http_status=500,
                error=f"Webex API request failed: {exc}",
            )

    def _mock_lookup_user(self, email: str) -> Optional[Dict[str, Any]]:
        key = (email or "").strip().lower()
        for person in self._mock_people:
            emails = [e.lower() for e in person.get("emails", [])]
            if key in emails:
                return person
        return None

    def auth_test(self) -> Dict[str, Any]:
        if self._is_mock_mode():
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "mode": "mock",
                    "authenticated": True,
                    "note": "Webex adapter running in mock mode.",
                },
            )

        me_res = self._api_request("/people/me", method="GET")
        if not me_res.get("success"):
            return me_res
        return self._normalized(
            success=True,
            http_status=me_res.get("http_status"),
            data={
                "mode": "real",
                "authenticated": True,
                "person": me_res.get("data"),
            },
        )

    def lookup_user_by_email(self, email: str) -> Dict[str, Any]:
        if not email:
            return self._normalized(False, http_status=400, error="email is required.")

        if self._is_mock_mode():
            person = self._mock_lookup_user(email)
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "mode": "mock",
                    "found": bool(person),
                    "user": person,
                    "diagnosis_code": "webex_user_found" if person else "webex_user_missing",
                },
            )

        res = self._api_request("/people", method="GET", params={"email": email, "max": 1})
        if not res.get("success"):
            return res
        items = (res.get("data") or {}).get("items", [])
        user = items[0] if items else None
        return self._normalized(
            success=True,
            http_status=res.get("http_status"),
            data={
                "mode": "real",
                "found": bool(user),
                "user": user,
                "diagnosis_code": "webex_user_found" if user else "webex_user_missing",
            },
        )

    def get_person_details(self, person_id: str = None, email: str = None) -> Dict[str, Any]:
        if email:
            lookup = self.lookup_user_by_email(email)
            if not lookup.get("success"):
                return lookup
            user = (lookup.get("data") or {}).get("user")
            if not user:
                return self._normalized(
                    success=True,
                    http_status=200,
                    data={"found": False, "person": None},
                )
            person_id = user.get("id")

        if not person_id:
            return self._normalized(False, http_status=400, error="person_id or email is required.")

        if self._is_mock_mode():
            person = next((p for p in self._mock_people if p.get("id") == person_id), None)
            return self._normalized(
                success=True,
                http_status=200,
                data={"mode": "mock", "found": bool(person), "person": person},
            )

        res = self._api_request(f"/people/{person_id}", method="GET")
        if not res.get("success"):
            return res
        return self._normalized(
            success=True,
            http_status=res.get("http_status"),
            data={"mode": "real", "found": True, "person": res.get("data")},
        )

    def check_host_entitlement(self, email: str) -> Dict[str, Any]:
        lookup = self.lookup_user_by_email(email)
        if not lookup.get("success"):
            return lookup

        data = lookup.get("data") or {}
        user = data.get("user")
        if not user:
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "found": False,
                    "host_entitled": False,
                    "confidence": "high",
                    "diagnosis_code": "missing_webex_account",
                    "note": "User was not found in Webex directory.",
                },
            )

        if self._is_mock_mode():
            host_entitled = bool(user.get("host_entitled"))
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "found": True,
                    "host_entitled": host_entitled,
                    "confidence": "high",
                    "diagnosis_code": "host_entitlement_present" if host_entitled else "missing_host_entitlement",
                    "user": user,
                },
            )

        # In real mode, host entitlement can be scope/field dependent.
        licenses = user.get("licenses") or []
        status = str(user.get("status") or "").lower()
        inferred_host = bool(licenses) and status in {"active", "actived"}
        return self._normalized(
            success=True,
            http_status=200,
            data={
                "found": True,
                "host_entitled": inferred_host if licenses else None,
                "confidence": "medium" if licenses else "low",
                "diagnosis_code": "host_entitlement_inferred" if licenses else "host_entitlement_unknown_scope_limited",
                "note": (
                    "Host entitlement is inferred from available profile/license fields."
                    if licenses
                    else "Direct host-license verification is not available with current scopes; manual admin validation is recommended."
                ),
                "user": user,
            },
        )

    def get_meeting_recordings(self, host_email: str = None, meeting_id: str = None) -> Dict[str, Any]:
        if not host_email and not meeting_id:
            return self._normalized(False, http_status=400, error="host_email or meeting_id is required.")

        if self._is_mock_mode():
            items = self._mock_recordings
            if host_email:
                items = [r for r in items if r.get("hostEmail", "").lower() == host_email.lower()]
            if meeting_id:
                items = [r for r in items if r.get("meetingId") == meeting_id]
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "mode": "mock",
                    "recordings_found": len(items) > 0,
                    "items": items,
                    "diagnosis_code": "recordings_found" if items else "recording_not_found_or_delayed",
                },
            )

        params: Dict[str, Any] = {}
        if host_email:
            params["hostEmail"] = host_email
        if meeting_id:
            params["meetingId"] = meeting_id
        res = self._api_request("/recordings", method="GET", params=params)
        if not res.get("success"):
            return res
        items = (res.get("data") or {}).get("items", [])
        return self._normalized(
            success=True,
            http_status=res.get("http_status"),
            data={
                "mode": "real",
                "recordings_found": len(items) > 0,
                "items": items,
                "diagnosis_code": "recordings_found" if items else "recording_not_found_or_delayed",
            },
        )

    def get_personal_room(self, email: str) -> Dict[str, Any]:
        lookup = self.lookup_user_by_email(email)
        if not lookup.get("success"):
            return lookup
        user = (lookup.get("data") or {}).get("user")
        if not user:
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "found": False,
                    "personal_room_available": False,
                    "diagnosis_code": "missing_webex_account",
                },
            )

        personal_room_link = user.get("personalRoomLink") or user.get("personalRoomLinks")
        return self._normalized(
            success=True,
            http_status=200,
            data={
                "found": True,
                "personal_room_available": bool(personal_room_link),
                "personal_room_link": personal_room_link,
                "diagnosis_code": "personal_room_available" if personal_room_link else "personal_room_missing_or_not_enabled",
                "user": user,
            },
        )

    def get_webinar_entitlement(self, email: str) -> Dict[str, Any]:
        if self._is_mock_mode():
            person = self._mock_lookup_user(email)
            entitled = bool(person and person.get("webinar_entitled"))
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "mode": "mock",
                    "found": bool(person),
                    "webinar_entitled": entitled if person else False,
                    "diagnosis_code": (
                        "webinar_entitlement_present"
                        if entitled
                        else "webinar_entitlement_missing_or_unknown"
                    ),
                },
            )

        # Direct webinar entitlement may require additional admin/license APIs.
        return self._normalized(
            success=True,
            http_status=200,
            data={
                "mode": "real",
                "webinar_entitled": None,
                "diagnosis_code": "manual_admin_validation_required",
                "note": "Direct webinar entitlement verification is not available with current API scopes; manual admin validation required.",
            },
        )

    def diagnose_provisioning(self, email: str) -> Dict[str, Any]:
        lookup = self.lookup_user_by_email(email)
        if not lookup.get("success"):
            return lookup
        data = lookup.get("data") or {}
        user = data.get("user")
        if not user:
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "diagnosis_code": "provisioning_delay_or_missing_account",
                    "requires_admin_action": True,
                    "note": "User not found in Webex directory. This may indicate provisioning delay or missing provisioning request.",
                },
            )

        status = str(user.get("status") or "").lower()
        if status in {"pending_provisioning", "invited", "pending"}:
            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "diagnosis_code": "provisioning_in_progress",
                    "requires_admin_action": False,
                    "note": "User appears to be in a provisioning state; wait-and-retry window may apply.",
                    "user": user,
                },
            )

        return self._normalized(
            success=True,
            http_status=200,
            data={
                "diagnosis_code": "provisioning_not_primary_blocker",
                "requires_admin_action": False,
                "note": "User exists in Webex. Investigate entitlement/identity alignment or integration-side issue.",
                "user": user,
            },
        )

    def diagnose_slack_integration(
        self,
        email: str = None,
        workspace_name: str = None,
        channel_name: str = None,
        slack_user_email: str = None,
    ) -> Dict[str, Any]:
        if self._is_mock_mode():
            person = self._mock_lookup_user(email or slack_user_email or "")
            if person and person.get("slack_linked"):
                diagnosis_code = "likely_slack_side_or_channel_scope_issue"
                note = "Webex identity appears linked; verify Slack channel app permissions and webhook scopes."
            elif person and not person.get("slack_linked"):
                diagnosis_code = "webex_identity_not_linked_to_slack"
                note = "Webex identity exists but linkage to Slack integration is not present in mock profile."
            else:
                diagnosis_code = "identity_alignment_or_linkage_unknown"
                note = "User linkage is unknown; validate Slack identity and Webex account mapping."

            return self._normalized(
                success=True,
                http_status=200,
                data={
                    "mode": "mock",
                    "workspace_name": workspace_name,
                    "channel_name": channel_name,
                    "diagnosis_code": diagnosis_code,
                    "note": note,
                },
            )

        return self._normalized(
            success=True,
            http_status=200,
            data={
                "mode": "real",
                "workspace_name": workspace_name,
                "channel_name": channel_name,
                "diagnosis_code": "manual_scope_validation_required",
                "note": "Direct Slack-Webex linkage verification is limited with current Webex scopes; validate Slack app permissions and Webex integration settings manually.",
            },
        )


webex_adapter = WebexAdapter()
