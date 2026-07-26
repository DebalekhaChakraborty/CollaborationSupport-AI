import requests
import json
import logging
import os
from typing import Dict, Any, List, Optional
from collab_chat.config import (
    MS_TENANT_ID,
    MS_CLIENT_ID,
    MS_CLIENT_SECRET,
    MS_GRAPH_BASE_URL
)

logger = logging.getLogger(__name__)

class MicrosoftGraphAdapter:
    """
    Adapter for Microsoft Graph API focusing on OneDrive interactions.
    Requires App-only permissions for full automation or delegated permissions via user token.
    For this POC, we use a mock implementation unless credentials are provided.
    """
    
    def __init__(self):
        from collab_chat.config import MS_AUTH_MODE, MS_ACCESS_TOKEN, MS_TENANT_ID, MS_CLIENT_ID, MS_CLIENT_SECRET, MS_GRAPH_BASE_URL
        self.auth_mode = MS_AUTH_MODE.lower()
        self.access_token_env = MS_ACCESS_TOKEN
        self.tenant_id = MS_TENANT_ID
        self.client_id = MS_CLIENT_ID
        self.client_secret = MS_CLIENT_SECRET
        self.base_url = MS_GRAPH_BASE_URL
        
        self.is_test_mode = True if os.environ.get("ONEDRIVE_TEST_MODE", "true").lower() == "true" else False
        self._access_token = None

    def _refresh_runtime_settings(self):
        """Refresh runtime auth settings from environment for long-lived server processes."""
        self.auth_mode = os.environ.get("MS_AUTH_MODE", self.auth_mode).lower()
        self.access_token_env = os.environ.get("MS_ACCESS_TOKEN", self.access_token_env)
        self.tenant_id = os.environ.get("MS_TENANT_ID", self.tenant_id)
        self.client_id = os.environ.get("MS_CLIENT_ID", self.client_id)
        self.client_secret = os.environ.get("MS_CLIENT_SECRET", self.client_secret)
        self.base_url = os.environ.get("MS_GRAPH_BASE_URL", self.base_url)

    def _hydrate_access_token_from_env_overlay(self) -> Optional[str]:
        """
        Best-effort fallback for long-lived/local sessions:
        if MS_ACCESS_TOKEN is blank in process env, re-read it from ONEDRIVE_ENV_FILE.
        """
        env_file = os.environ.get("ONEDRIVE_ENV_FILE", ".env.onedrive")
        try:
            from dotenv import dotenv_values
            from collab_chat.config import HERE as CONFIG_DIR
        except Exception:
            return None

        env_path = env_file if os.path.isabs(env_file) else os.path.join(CONFIG_DIR, env_file)
        if not os.path.exists(env_path):
            return None

        try:
            token = (dotenv_values(env_path).get("MS_ACCESS_TOKEN") or "").strip()
        except Exception:
            return None

        if token:
            os.environ["MS_ACCESS_TOKEN"] = token
            self.access_token_env = token
            logger.info("Hydrated MS_ACCESS_TOKEN from %s", env_path)
            return token
        return None

    def _get_access_token(self) -> Optional[str]:
        """Fetch token based on auth mode (delegated vs app-only)."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            logger.info("Graph Adapter running in test mode. No real token fetched.")
            return "mock_token"

        if self.auth_mode == "delegated":
            delegated_token = (self.access_token_env or "").strip()
            if not delegated_token:
                delegated_token = (self._hydrate_access_token_from_env_overlay() or "").strip()
            if not delegated_token:
                logger.warning("MS_AUTH_MODE is delegated but MS_ACCESS_TOKEN is missing in env.")
                return None
            return delegated_token

        # Fallback to app-only (client credentials)
        if not (self.tenant_id and self.client_id and self.client_secret):
            logger.warning("Missing credentials for app-only Graph token.")
            return None

        token_url = f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token"
        token_data = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scope": "https://graph.microsoft.com/.default"
        }
        
        try:
            response = requests.post(token_url, data=token_data)
            response.raise_for_status()
            self._access_token = response.json().get("access_token")
            return self._access_token
        except Exception as e:
            logger.error(f"Failed to acquire Graph API token via client_credentials: {e}")
            return None

    def _get_headers(self) -> Dict[str, str]:
        self._refresh_runtime_settings()
        if self.auth_mode == "delegated":
            token = self._get_access_token()
        else:
            token = self._access_token or self._get_access_token()
        if not token:
            raise ValueError("Authentication to Microsoft Graph failed or token missing.")
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }

    def _handle_graph_response(self, response: requests.Response) -> Dict[str, Any]:
        """Normalize graph errors."""
        try:
            response.raise_for_status()
            return {
                "success": True,
                "http_status": response.status_code,
                "integration": "microsoft_graph",
                "data": response.json() if response.content else None,
                "error": None
            }
        except requests.exceptions.HTTPError as e:
            error_data = {}
            try:
                error_data = response.json()
            except:
                pass
            
            error_msg = f"HTTP {response.status_code}"
            if response.status_code == 401:
                error_msg = "401 Unauthorized: Invalid or missing token."
            elif response.status_code == 403:
                error_msg = "403 Forbidden: Token lacks required permissions."
            elif response.status_code == 404:
                error_msg = "404 Not Found: The requested resource does not exist."
            elif response.status_code == 507:
                error_msg = "507 Insufficient Storage: Quota exceeded."
                
            return {
                "success": False,
                "http_status": response.status_code,
                "integration": "microsoft_graph",
                "data": error_data,
                "error": error_msg
            }
        except Exception as e:
             return {
                "success": False,
                "http_status": 500,
                "integration": "microsoft_graph",
                "data": None,
                "error": str(e)
            }

    # ==========================================
    # API Executions
    # ==========================================
    
    def get_me(self) -> Dict[str, Any]:
        """Get the current authenticated user profile (Delegated only)."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": {"displayName": "Test User", "id": "test-id"}, "error": None}
            
        url = f"{self.base_url}/me"
        try:
            response = requests.get(url, headers=self._get_headers())
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}
            
    def get_drive(self, user_id: str = None) -> Dict[str, Any]:
        """Get the user's default drive."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": {"id": "drive-id", "quota": {"total": 100, "used": 50}}, "error": None}
            
        url = f"{self.base_url}/users/{user_id}/drive" if user_id and self.auth_mode != "delegated" else f"{self.base_url}/me/drive"
        try:
            response = requests.get(url, headers=self._get_headers())
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}
            
    def list_root_children(self, user_id: str = None) -> Dict[str, Any]:
        """List contents of the drive root."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": {"value": [{"name": "Document.docx"}]}, "error": None}
            
        url = f"{self.base_url}/users/{user_id}/drive/root/children" if user_id and self.auth_mode != "delegated" else f"{self.base_url}/me/drive/root/children"
        try:
            response = requests.get(url, headers=self._get_headers())
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}

    def delete_test_file(self, user_id: str, file_id: str) -> Dict[str, Any]:
        """Delete a specific file."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": None, "error": None}
            
        url = f"{self.base_url}/users/{user_id}/drive/items/{file_id}" if user_id and self.auth_mode != "delegated" else f"{self.base_url}/me/drive/items/{file_id}"
        try:
            response = requests.delete(url, headers=self._get_headers())
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}

    def check_cloud_quota(self, target_user: str) -> Dict[str, Any]:
        """Check OneDrive cloud quota usage for a specific user."""
        res = self.get_drive(target_user)
        if res.get("success"):
            return {
                "success": True,
                "integration": "microsoft_graph",
                "data": {"quota": res.get("data", {}).get("quota", {})}
            }
        return res

    def check_drive_item_metadata(self, target_user: str, item_path: str) -> Dict[str, Any]:
        """Check specific file/folder metadata in the user's OneDrive."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": {"name": item_path.split('/')[-1]}, "error": None}
            
        formatted_path = f"/root:/{item_path.strip('/')}"
        url = f"{self.base_url}/users/{target_user}/drive{formatted_path}" if target_user and self.auth_mode != "delegated" else f"{self.base_url}/me/drive{formatted_path}"
        
        try:
            response = requests.get(url, headers=self._get_headers())
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}

    def upload_small_test_file(self, target_user: str, upload_folder: str) -> Dict[str, Any]:
        """Uploads a small test file to verify cloud reachability and write permissions."""
        self._refresh_runtime_settings()
        if self.is_test_mode:
            return {"success": True, "integration": "microsoft_graph", "data": {"id": "mock-id"}, "error": None}
            
        file_name = "sync_test_artifact.txt"
        file_content = b"This is a test artifact generated by the Collaboration Support Copilot to verify sync capabilities."
        formatted_path = f"/root:/{upload_folder.strip('/')}/{file_name}:/content"
        url = f"{self.base_url}/users/{target_user}/drive{formatted_path}" if target_user and self.auth_mode != "delegated" else f"{self.base_url}/me/drive{formatted_path}"
        
        try:
            headers = self._get_headers()
            headers["Content-Type"] = "text/plain"
            response = requests.put(url, headers=headers, data=file_content)
            return self._handle_graph_response(response)
        except Exception as e:
            return {"success": False, "integration": "microsoft_graph", "error": str(e)}

# Export singleton instance
ms_graph_adapter = MicrosoftGraphAdapter()
