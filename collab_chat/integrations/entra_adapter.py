import os
import json
import requests
import time
from typing import Any, Dict, Optional
from urllib.parse import quote

from collab_chat.config import (
    ENTRA_AUTH_MODE,
    ENTRA_ACCESS_TOKEN,
    ENTRA_TENANT_ID,
    ENTRA_CLIENT_ID,
    ENTRA_CLIENT_SECRET,
    ENTRA_GRAPH_BASE_URL,
)


class EntraAdapter:
    """Microsoft Graph adapter focused on Entra ID user/group validation."""

    def __init__(self):
        self.auth_mode = ENTRA_AUTH_MODE.lower()
        self.access_token = ENTRA_ACCESS_TOKEN
        self.tenant_id = ENTRA_TENANT_ID
        self.client_id = ENTRA_CLIENT_ID
        self.client_secret = ENTRA_CLIENT_SECRET
        self.base_url = ENTRA_GRAPH_BASE_URL
        self._app_token_cache: Optional[str] = None
        self._app_token_expiry_epoch: float = 0.0
        self._last_auth_error: Optional[str] = None

    def _refresh_runtime_settings(self):
        self.auth_mode = os.environ.get("ENTRA_AUTH_MODE", self.auth_mode).lower()
        self.access_token = os.environ.get("ENTRA_ACCESS_TOKEN", self.access_token)
        self.tenant_id = os.environ.get("ENTRA_TENANT_ID") or os.environ.get("AAD_TENANT_ID") or self.tenant_id
        self.client_id = os.environ.get("ENTRA_CLIENT_ID") or os.environ.get("AAD_CLIENT_ID") or self.client_id
        self.client_secret = os.environ.get("ENTRA_CLIENT_SECRET") or os.environ.get("AAD_CLIENT_SECRET") or self.client_secret
        self.base_url = os.environ.get("ENTRA_GRAPH_BASE_URL", self.base_url)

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
            "integration": "entra_id",
            "data": data,
            "error": error,
        }

    def _has_app_credentials(self) -> bool:
        return bool(self.tenant_id and self.client_id and self.client_secret)

    def _invalidate_app_token_cache(self):
        self._app_token_cache = None
        self._app_token_expiry_epoch = 0.0

    def _get_app_access_token(self) -> Optional[str]:
        now = time.time()
        if self._app_token_cache and now < (self._app_token_expiry_epoch - 60):
            return self._app_token_cache

        if self._app_token_cache and now >= (self._app_token_expiry_epoch - 60):
            self._invalidate_app_token_cache()

        if not self._has_app_credentials():
            self._last_auth_error = "App credentials (tenant/client/secret) are not configured."
            return None

        token_url = f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token"
        token_data = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scope": "https://graph.microsoft.com/.default",
        }
        try:
            response = requests.post(token_url, data=token_data, timeout=15)
            response.raise_for_status()
            payload = response.json()
            self._app_token_cache = payload.get("access_token")
            if not self._app_token_cache:
                self._last_auth_error = "App token response did not include access_token."
                return None
            expires_in = int(payload.get("expires_in") or 3600)
            self._app_token_expiry_epoch = time.time() + max(expires_in, 60)
            self._last_auth_error = None
            return self._app_token_cache
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            body = getattr(getattr(exc, "response", None), "text", "")
            if body:
                body = body[:500]
            self._last_auth_error = (
                f"Failed to acquire app token (status={status}): {body or str(exc)}"
            )
            return None

    def _get_delegated_access_token(self) -> Optional[str]:
        delegated = (
            os.environ.get("ENTRA_ACCESS_TOKEN")
            or os.environ.get("MS_ACCESS_TOKEN")
            or self.access_token
            or ""
        ).strip()
        if not delegated:
            self._last_auth_error = "Delegated token is not set (ENTRA_ACCESS_TOKEN/MS_ACCESS_TOKEN)."
        return delegated or None

    def _get_access_token(self, force_app: bool = False) -> Optional[str]:
        self._refresh_runtime_settings()

        if force_app:
            return self._get_app_access_token()

        if self.auth_mode == "delegated":
            delegated = self._get_delegated_access_token()
            if delegated:
                return delegated
            # Fallback: if delegated token is unavailable, use app creds when configured
            # (same spirit as sd_chat Graph access pattern).
            return self._get_app_access_token()

        if self.auth_mode == "app":
            return self._get_app_access_token()

        return None

    def _get_headers(self, force_app: bool = False) -> Optional[Dict[str, str]]:
        token = self._get_access_token(force_app=force_app)
        if not token:
            return None
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def _extract_graph_error(self, payload: Dict[str, Any]) -> str:
        err = payload.get("error")
        if isinstance(err, dict):
            return err.get("message") or err.get("code") or "Graph API error"
        if isinstance(err, str):
            return err
        return "Graph API error"

    def _extract_graph_error_code(self, payload: Dict[str, Any]) -> str:
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "")
        if isinstance(err, str):
            return err
        return ""

    def _is_token_lifetime_error(self, payload: Dict[str, Any]) -> bool:
        code = self._extract_graph_error_code(payload)
        message = self._extract_graph_error(payload)
        normalized = f"{code} {message}".lower()
        return (
            "invalidauthenticationtoken" in normalized
            or "lifetime validation failed" in normalized
            or "token is expired" in normalized
            or "expired" in normalized
        )

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        headers = self._get_headers(force_app=False)
        if not headers:
            return self._normalized(
                False,
                error=(
                    "Missing Entra Graph authentication token/credentials. "
                    f"auth_mode={self.auth_mode}; detail={self._last_auth_error or 'not available'}"
                ),
                http_status=401,
                data={
                    "auth_mode": self.auth_mode,
                    "has_delegated_token": bool(self._get_delegated_access_token()),
                    "has_app_credentials": bool(self._has_app_credentials()),
                },
            )

        url = f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"

        def _do_request(request_headers: Dict[str, str]) -> requests.Response:
            return requests.request(
                method=method.upper(),
                url=url,
                headers=request_headers,
                params=params,
                json=json_body,
                timeout=15,
            )

        try:
            response = _do_request(headers)
            payload: Dict[str, Any]
            try:
                payload = response.json()
            except Exception:
                payload = {}

            # Delegated tokens can miss directory scopes for user/device reads.
            # Retry once with app token when available.
            # Also cover Graph's intermittent 404 UnknownError / Request_ResourceNotFound
            # for delegated calls that succeed with app credentials.
            error_code = self._extract_graph_error_code(payload)
            should_retry_with_app = (
                self.auth_mode == "delegated"
                and self._has_app_credentials()
                and (
                    response.status_code in {401, 403}
                    or (
                        response.status_code == 404
                        and error_code in {"UnknownError", "Request_ResourceNotFound", "ResourceNotFound"}
                    )
                )
            )
            if should_retry_with_app:
                app_headers = self._get_headers(force_app=True)
                if app_headers and app_headers.get("Authorization") != headers.get("Authorization"):
                    response = _do_request(app_headers)
                    try:
                        payload = response.json()
                    except Exception:
                        payload = {}

            # App mode: if cached app token expired or invalid, refresh once and retry.
            if (
                self.auth_mode == "app"
                and self._has_app_credentials()
                and response.status_code == 401
                and self._is_token_lifetime_error(payload)
            ):
                self._invalidate_app_token_cache()
                refreshed_headers = self._get_headers(force_app=True)
                if refreshed_headers:
                    response = _do_request(refreshed_headers)
                    try:
                        payload = response.json()
                    except Exception:
                        payload = {}

            if response.status_code >= 400:
                return self._normalized(
                    False,
                    error=self._extract_graph_error(payload) if payload else f"HTTP {response.status_code}",
                    http_status=response.status_code,
                    data=payload or None,
                )

            return self._normalized(True, data=payload, http_status=response.status_code)
        except requests.RequestException as e:
            return self._normalized(False, error=f"Entra Graph request failed: {str(e)}", http_status=500)

    def get_user_by_email(self, email: str) -> Dict[str, Any]:
        if not email:
            return self._normalized(False, error="email is required.", http_status=400)

        escaped = email.replace("'", "''")
        res = self._request(
            "GET",
            "/users",
            params={
                "$filter": f"mail eq '{escaped}' or userPrincipalName eq '{escaped}'",
                "$select": "id,displayName,mail,userPrincipalName,accountEnabled",
                "$top": "1",
            },
        )
        if not res.get("success"):
            return res

        users = (res.get("data") or {}).get("value", [])
        user = users[0] if users else None
        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={"found": user is not None, "user": user},
        )

    def get_user_by_upn(self, upn: str) -> Dict[str, Any]:
        if not upn:
            return self._normalized(False, error="upn is required.", http_status=400)

        path = f"/users/{quote(upn)}"
        res = self._request(
            "GET",
            path,
            params={"$select": "id,displayName,mail,userPrincipalName,accountEnabled"},
        )
        if not res.get("success"):
            return res

        user = res.get("data")
        return self._normalized(True, http_status=res.get("http_status"), data={"found": bool(user), "user": user})

    def check_user_enabled(self, email_or_upn: str) -> Dict[str, Any]:
        if not email_or_upn:
            return self._normalized(False, error="email_or_upn is required.", http_status=400)

        user_res = self.get_user_by_email(email_or_upn)
        if user_res.get("success") and user_res.get("data", {}).get("found"):
            user = user_res["data"]["user"]
            return self._normalized(
                True,
                http_status=user_res.get("http_status"),
                data={"found": True, "enabled": bool(user.get("accountEnabled")), "user": user},
            )

        upn_res = self.get_user_by_upn(email_or_upn)
        if upn_res.get("success") and upn_res.get("data", {}).get("found"):
            user = upn_res["data"]["user"]
            return self._normalized(
                True,
                http_status=upn_res.get("http_status"),
                data={"found": True, "enabled": bool(user.get("accountEnabled")), "user": user},
            )

        if not user_res.get("success") and not upn_res.get("success"):
            # Return the original Graph failure when both lookup attempts fail.
            return user_res

        return self._normalized(True, http_status=200, data={"found": False, "enabled": False, "user": None})

    def get_user_group_memberships(self, user_id: str) -> Dict[str, Any]:
        if not user_id:
            return self._normalized(False, error="user_id is required.", http_status=400)

        res = self._request(
            "GET",
            f"/users/{quote(user_id)}/memberOf",
            params={"$select": "id,displayName"},
        )
        if not res.get("success"):
            return res

        groups = (res.get("data") or {}).get("value", [])
        return self._normalized(True, http_status=res.get("http_status"), data={"groups": groups})

    def is_user_in_group(self, user_id: str, group_name: str) -> Dict[str, Any]:
        if not user_id or not group_name:
            return self._normalized(False, error="user_id and group_name are required.", http_status=400)

        groups_res = self.get_user_group_memberships(user_id)
        if not groups_res.get("success"):
            return groups_res

        group_name_norm = group_name.strip().lower()
        groups = groups_res.get("data", {}).get("groups", [])
        matched = next((g for g in groups if (g.get("displayName") or "").strip().lower() == group_name_norm), None)

        return self._normalized(
            True,
            http_status=groups_res.get("http_status"),
            data={
                "is_member": matched is not None,
                "matched_group": matched,
                "group_count": len(groups),
            },
        )

    def get_group_by_name(self, group_name: str) -> Dict[str, Any]:
        if not group_name:
            return self._normalized(False, error="group_name is required.", http_status=400)

        escaped = group_name.replace("'", "''")
        res = self._request(
            "GET",
            "/groups",
            params={
                "$filter": f"displayName eq '{escaped}'",
                "$select": "id,displayName",
                "$top": "1",
            },
        )
        if not res.get("success"):
            return res

        groups = (res.get("data") or {}).get("value", [])
        group = groups[0] if groups else None
        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={"found": group is not None, "group": group},
        )

    def add_user_to_group(self, user_id: str, group_name: str) -> Dict[str, Any]:
        if not user_id or not group_name:
            return self._normalized(False, error="user_id and group_name are required.", http_status=400)

        group_res = self.get_group_by_name(group_name)
        if not group_res.get("success"):
            return group_res

        group_data = group_res.get("data") or {}
        group = group_data.get("group")
        if not group_data.get("found") or not isinstance(group, dict):
            return self._normalized(
                False,
                error=f"Group '{group_name}' was not found in Entra.",
                http_status=404,
                data={"found": False, "group_name": group_name},
            )

        group_id = str(group.get("id") or "").strip()
        if not group_id:
            return self._normalized(
                False,
                error=f"Group '{group_name}' has no resolvable id.",
                http_status=500,
                data={"group": group},
            )

        add_res = self._request(
            "POST",
            f"/groups/{quote(group_id)}/members/$ref",
            json_body={
                "@odata.id": f"{self.base_url.rstrip('/')}/directoryObjects/{quote(user_id)}"
            },
        )
        if add_res.get("success"):
            return self._normalized(
                True,
                http_status=add_res.get("http_status"),
                data={
                    "group": group,
                    "group_name": group_name,
                    "user_id": user_id,
                    "added": True,
                    "already_member": False,
                },
            )

        raw_error = (add_res.get("error") or "").lower()
        raw_payload = json.dumps(add_res.get("data") or {}, ensure_ascii=True).lower()
        if (
            "already exist" in raw_error
            or "already exist" in raw_payload
            or "object references already exist" in raw_error
            or "object references already exist" in raw_payload
        ):
            return self._normalized(
                True,
                http_status=200,
                data={
                    "group": group,
                    "group_name": group_name,
                    "user_id": user_id,
                    "added": False,
                    "already_member": True,
                },
            )
        return add_res

    def get_registered_devices(self, user_id_or_upn: str) -> Dict[str, Any]:
        """
        Fetch a user's registered devices from Microsoft Graph and derive host candidates.
        """
        if not user_id_or_upn:
            return self._normalized(False, error="user_id_or_upn is required.", http_status=400)

        select = {"$select": "id,displayName,deviceId,operatingSystem,dnsHostName"}

        lookup_attempts = []

        def _extract_devices(dev_res: Dict[str, Any]) -> list:
            items = (dev_res.get("data") or {}).get("value", [])
            return items if isinstance(items, list) else []

        # Attempt 1: direct identifier
        res = self._request("GET", f"/users/{quote(user_id_or_upn)}/registeredDevices", params=select)
        lookup_attempts.append({"path": f"/users/{user_id_or_upn}/registeredDevices", "success": bool(res.get("success")), "http_status": res.get("http_status")})

        raw_devices = _extract_devices(res) if res.get("success") else []

        # Attempt 2: resolve explicit user object first, then query by object id
        if not raw_devices:
            resolved_user = None
            upn_res = self.get_user_by_upn(user_id_or_upn)
            if upn_res.get("success") and upn_res.get("data", {}).get("found"):
                resolved_user = upn_res.get("data", {}).get("user")
            if not resolved_user:
                mail_res = self.get_user_by_email(user_id_or_upn)
                if mail_res.get("success") and mail_res.get("data", {}).get("found"):
                    resolved_user = mail_res.get("data", {}).get("user")

            resolved_user_id = (resolved_user or {}).get("id") if isinstance(resolved_user, dict) else None
            if resolved_user_id:
                by_id = self._request("GET", f"/users/{quote(str(resolved_user_id))}/registeredDevices", params=select)
                lookup_attempts.append({"path": f"/users/{resolved_user_id}/registeredDevices", "success": bool(by_id.get("success")), "http_status": by_id.get("http_status")})
                if by_id.get("success"):
                    res = by_id
                    raw_devices = _extract_devices(by_id)

        # Attempt 3: delegated self lookup (works when user token cannot query /users/{id})
        if not raw_devices and self.auth_mode == "delegated":
            me_res = self._request("GET", "/me/registeredDevices", params=select)
            lookup_attempts.append({"path": "/me/registeredDevices", "success": bool(me_res.get("success")), "http_status": me_res.get("http_status")})
            if me_res.get("success"):
                res = me_res
                raw_devices = _extract_devices(me_res)

        if not res.get("success") and not raw_devices:
            err_data = res.get("data") if isinstance(res.get("data"), dict) else {}
            return self._normalized(
                False,
                error=res.get("error") or "Failed to retrieve registered devices.",
                http_status=res.get("http_status"),
                data={
                    "attempts": lookup_attempts,
                    "graph_error": err_data,
                },
            )

        if not isinstance(raw_devices, list):
            raw_devices = []

        allowed_hosts = []
        seen = set()
        for device in raw_devices:
            if not isinstance(device, dict):
                continue
            for key in ("dnsHostName", "displayName", "deviceName", "name"):
                value = (device.get(key) or "").strip().lower()
                if not value:
                    continue
                normalized = value.replace("\\\\", "").split("/")[0].split(":")[0].rstrip(".")
                if normalized and normalized not in seen:
                    seen.add(normalized)
                    allowed_hosts.append(normalized)

        return self._normalized(
            True,
            http_status=res.get("http_status"),
            data={
                "devices": raw_devices,
                "allowed_hosts": allowed_hosts,
                "device_count": len(raw_devices),
                "attempts": lookup_attempts,
            },
        )


entra_adapter = EntraAdapter()
