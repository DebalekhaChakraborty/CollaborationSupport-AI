import base64
import os
import time
from typing import Any, Dict, Optional

import requests


class ServiceNowAdapter:
    """Minimal ServiceNow incident adapter for escalation fallback."""

    def __init__(self):
        self._oauth_cache: Dict[str, Any] = {"token": None, "exp": 0.0}
        self._refresh_settings()

    def _refresh_settings(self):
        self.instance_name = os.getenv("SNOW_INSTANCE_NAME", "").strip()
        self.auth_mode = os.getenv("SNOW_AUTH_MODE", "basic").strip().lower()
        self.user = os.getenv("SNOW_USER", "").strip()
        self.password = os.getenv("SNOW_PASSWORD", "").strip()
        self.client_id = os.getenv("SNOW_CLIENT_ID", "").strip()
        self.client_secret = os.getenv("SNOW_CLIENT_SECRET", "").strip()
        self.token_url = os.getenv(
            "SNOW_TOKEN_URL",
            f"https://{self.instance_name}/oauth_token.do" if self.instance_name else "",
        ).strip()
        self.timeout = float(os.getenv("SNOW_REQUEST_TIMEOUT", "20"))

    def _not_configured(self, reason: str) -> Dict[str, Any]:
        return {
            "success": False,
            "http_status": None,
            "integration": "servicenow_itsm",
            "data": None,
            "error": reason,
        }

    def _get_oauth_bearer_header(self) -> Dict[str, str]:
        now = time.time()
        cached = self._oauth_cache
        if cached.get("token") and now < float(cached.get("exp", 0.0)) - 60:
            return {"Authorization": f"Bearer {cached['token']}"}

        if not self.token_url or not self.client_id or not self.client_secret:
            raise RuntimeError("SNOW OAuth credentials are missing.")

        response = requests.post(
            self.token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        token_payload = response.json()
        token = token_payload.get("access_token")
        if not token:
            raise RuntimeError("SNOW OAuth token response missing access_token.")

        self._oauth_cache["token"] = token
        self._oauth_cache["exp"] = now + int(token_payload.get("expires_in", 1800))
        return {"Authorization": f"Bearer {token}"}

    def _headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.auth_mode == "basic":
            if not self.user or not self.password:
                raise RuntimeError("SNOW basic auth credentials are missing.")
            token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("utf-8")
            headers["Authorization"] = f"Basic {token}"
            return headers
        if self.auth_mode == "client_credentials":
            headers.update(self._get_oauth_bearer_header())
            return headers
        raise RuntimeError(f"Unsupported SNOW_AUTH_MODE: {self.auth_mode}")

    def create_incident(
        self,
        short_description: str,
        description: str,
        caller_id: Optional[str] = None,
        category: str = "Collaboration",
        subcategory: str = "AI Escalation",
        impact: str = "3",
        urgency: str = "3",
        assignment_group: Optional[str] = None,
        additional_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Create a ServiceNow incident if configured.
        Returns normalized integration response.
        """
        self._refresh_settings()
        if not self.instance_name:
            return self._not_configured("SNOW_INSTANCE_NAME is not configured.")

        payload: Dict[str, Any] = {
            "short_description": short_description,
            "description": description,
            "impact": impact,
            "urgency": urgency,
            "category": category,
            "subcategory": subcategory,
        }
        if assignment_group:
            payload["assignment_group"] = assignment_group
        if caller_id:
            payload["caller_id"] = caller_id
        if additional_fields:
            payload.update(additional_fields)

        url = f"https://{self.instance_name}/api/now/table/incident"
        try:
            response = requests.post(url, headers=self._headers(), json=payload, timeout=self.timeout)
            response.raise_for_status()
            body = response.json() if response.content else {}
            result = body.get("result", {}) if isinstance(body, dict) else {}
            return {
                "success": True,
                "http_status": response.status_code,
                "integration": "servicenow_itsm",
                "data": {
                    "number": result.get("number"),
                    "sys_id": result.get("sys_id"),
                    "result": result,
                },
                "error": None,
            }
        except Exception as e:
            return {
                "success": False,
                "http_status": getattr(getattr(e, "response", None), "status_code", None),
                "integration": "servicenow_itsm",
                "data": None,
                "error": str(e),
            }


servicenow_adapter = ServiceNowAdapter()

