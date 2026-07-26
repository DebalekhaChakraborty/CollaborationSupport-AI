import os
import requests
from typing import Any, Dict, List, Optional

from collab_chat.config import (
    SLACK_BASE_URL,
    SLACK_BOT_TOKEN,
    SLACK_USER_TOKEN,
)


class SlackAdapter:
    """Thin Slack Web API adapter with normalized responses."""

    def __init__(self):
        self.base_url = SLACK_BASE_URL
        self.bot_token = SLACK_BOT_TOKEN
        self.user_token = SLACK_USER_TOKEN

    def _refresh_runtime_settings(self):
        self.base_url = os.environ.get("SLACK_BASE_URL", self.base_url)
        self.bot_token = os.environ.get("SLACK_BOT_TOKEN", self.bot_token)
        self.user_token = os.environ.get("SLACK_USER_TOKEN", self.user_token)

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
            "integration": "slack_api",
            "data": data,
            "error": error,
        }

    def _get_token(self) -> Optional[str]:
        self._refresh_runtime_settings()
        token = (self.bot_token or self.user_token or "").strip()
        return token or None

    def _api_request(
        self,
        endpoint: str,
        method: str = "POST",
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        token = self._get_token()
        if not token:
            return self._normalized(
                success=False,
                error="Missing SLACK_BOT_TOKEN/SLACK_USER_TOKEN.",
                http_status=401,
            )

        url = f"{self.base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }

        try:
            response = requests.request(
                method=method.upper(),
                url=url,
                headers=headers,
                params=params,
                data=data,
                timeout=15,
            )

            payload: Dict[str, Any]
            try:
                payload = response.json()
            except Exception:
                payload = {}

            if response.status_code >= 400:
                err = payload.get("error") or response.text or f"HTTP {response.status_code}"
                return self._normalized(
                    success=False,
                    error=f"Slack API HTTP error: {err}",
                    http_status=response.status_code,
                    data=payload or None,
                )

            if payload.get("ok") is not True:
                return self._normalized(
                    success=False,
                    error=payload.get("error", "Slack API returned ok=false."),
                    http_status=response.status_code,
                    data=payload,
                )

            return self._normalized(
                success=True,
                data=payload,
                http_status=response.status_code,
                error=None,
            )
        except requests.RequestException as e:
            return self._normalized(
                success=False,
                error=f"Slack API request failed: {str(e)}",
                http_status=500,
            )

    def auth_test(self) -> Dict[str, Any]:
        return self._api_request("auth.test", method="POST")

    def lookup_user_by_email(self, email: str) -> Dict[str, Any]:
        if not email:
            return self._normalized(False, error="email is required.", http_status=400)

        res = self._api_request("users.lookupByEmail", method="POST", data={"email": email})
        if (res.get("error") or "").lower() in {"users_not_found", "user_not_found"}:
            return self._normalized(
                success=True,
                http_status=res.get("http_status"),
                data={"user": None, "found": False},
                error=None,
            )
        if not res.get("success"):
            return res

        payload = res.get("data", {})
        return self._normalized(
            success=True,
            http_status=res.get("http_status"),
            data={"user": payload.get("user"), "found": bool(payload.get("user"))},
        )

    def list_users(self) -> Dict[str, Any]:
        res = self._api_request(
            "users.list",
            method="GET",
            params={"limit": 1000},
        )
        if not res.get("success"):
            return res

        members = res.get("data", {}).get("members", [])
        return self._normalized(True, http_status=res.get("http_status"), data={"members": members})

    def list_channels(self) -> Dict[str, Any]:
        res = self._api_request(
            "conversations.list",
            method="GET",
            params={"types": "public_channel,private_channel", "exclude_archived": "true", "limit": 1000},
        )
        if not res.get("success"):
            return res

        channels = res.get("data", {}).get("channels", [])
        return self._normalized(True, http_status=res.get("http_status"), data={"channels": channels})

    def check_channel_exists(self, channel_name: str) -> Dict[str, Any]:
        if not channel_name:
            return self._normalized(False, error="channel_name is required.", http_status=400)

        normalized_name = channel_name.lstrip("#").strip().lower()
        channels_res = self.list_channels()
        if not channels_res.get("success"):
            return channels_res

        channels = channels_res.get("data", {}).get("channels", [])
        matched = next((c for c in channels if c.get("name", "").lower() == normalized_name), None)

        return self._normalized(
            True,
            http_status=channels_res.get("http_status"),
            data={"exists": matched is not None, "channel": matched},
        )

    def create_channel(self, channel_name: str, is_private: bool) -> Dict[str, Any]:
        if not channel_name:
            return self._normalized(False, error="channel_name is required.", http_status=400)

        res = self._api_request(
            "conversations.create",
            method="POST",
            data={
                "name": channel_name.lstrip("#").strip(),
                "is_private": "true" if is_private else "false",
            },
        )
        if not res.get("success"):
            return res

        channel = res.get("data", {}).get("channel")
        return self._normalized(True, http_status=res.get("http_status"), data={"channel": channel})

    def invite_user_to_channel(self, channel_id: str, user_id: str) -> Dict[str, Any]:
        if not channel_id or not user_id:
            return self._normalized(False, error="channel_id and user_id are required.", http_status=400)

        res = self._api_request(
            "conversations.invite",
            method="POST",
            data={"channel": channel_id, "users": user_id},
        )
        if not res.get("success"):
            return res

        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={"channel": res.get("data", {}).get("channel")},
        )

    def get_channel_info(self, channel_id: str) -> Dict[str, Any]:
        if not channel_id:
            return self._normalized(False, error="channel_id is required.", http_status=400)

        res = self._api_request(
            "conversations.info",
            method="GET",
            params={"channel": channel_id},
        )
        if not res.get("success"):
            return res

        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={"channel": res.get("data", {}).get("channel")},
        )

    def list_usergroups(self) -> Dict[str, Any]:
        res = self._api_request("usergroups.list", method="GET", params={"include_users": "true"})
        if not res.get("success"):
            return res

        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={"usergroups": res.get("data", {}).get("usergroups", [])},
        )

    def get_usergroups_for_user(self, user_id: str) -> Dict[str, Any]:
        if not user_id:
            return self._normalized(False, error="user_id is required.", http_status=400)

        groups_res = self.list_usergroups()
        if not groups_res.get("success"):
            return groups_res

        matched: List[Dict[str, Any]] = []
        for grp in groups_res.get("data", {}).get("usergroups", []):
            if user_id in (grp.get("users") or []):
                matched.append(grp)

        return self._normalized(
            True,
            http_status=groups_res.get("http_status"),
            data={"usergroups": matched},
        )


slack_adapter = SlackAdapter()
