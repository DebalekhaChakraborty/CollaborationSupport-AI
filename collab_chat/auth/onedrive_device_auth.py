import os
import json
import requests
import logging
from typing import List, Optional

logger = logging.getLogger(__name__)

_RESERVED_OIDC_SCOPES = {"offline_access", "openid", "profile"}

def validate_existing_token(access_token: str, base_url: str = "https://graph.microsoft.com/v1.0") -> bool:
    """Verify the token is valid by making a simple /me request."""
    if not access_token:
        return False
        
    try:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        }
        response = requests.get(f"{base_url}/me", headers=headers, timeout=5)
        return response.status_code == 200
    except requests.RequestException:
        return False

def update_env_access_token(env_path: str, access_token: str):
    """Update or append MS_ACCESS_TOKEN in the specified .env file."""
    lines = []
    found = False
    
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
            
    with open(env_path, "w", encoding="utf-8") as f:
        for line in lines:
            if line.startswith("MS_ACCESS_TOKEN="):
                f.write(f"MS_ACCESS_TOKEN={access_token}\n")
                found = True
            else:
                f.write(line)
        if not found:
            f.write(f"\nMS_ACCESS_TOKEN={access_token}\n")

def run_device_code_flow(client_id: str, tenant_id: str, scopes: List[str]) -> Optional[str]:
    """Execute the MSAL device code flow and return the access token."""
    try:
        import msal
    except ImportError:
        logger.error("msal package is not installed. Please install msal to use device code auth.")
        return None

    authority = f"https://login.microsoftonline.com/{tenant_id}"
    app = msal.PublicClientApplication(client_id, authority=authority)

    flow = app.initiate_device_flow(scopes=scopes)
    if "user_code" not in flow:
        logger.error(f"Failed to create device flow. Err: {json.dumps(flow.get('error'), indent=4)}")
        return None

    print("\n" + "="*60)
    print("ACTION REQUIRED: Microsoft Graph Authentication")
    print(flow["message"])
    print("="*60 + "\n")
    
    result = app.acquire_token_by_device_flow(flow)
    
    if "access_token" in result:
        return result["access_token"]
    else:
        logger.error(f"Failed to acquire token: {result.get('error')}")
        logger.error(result.get("error_description"))
        return None

def ensure_access_token(
    env_file: str, 
    client_id: str, 
    tenant_id: str = "consumers", 
    current_token: str = None
) -> bool:
    """
    Main entrypoint: validates existing token, and runs device flow if needed.
    """
    print(f"[OneDrive Auth] Validating OneDrive delegated token...")
    
    if validate_existing_token(current_token):
        print("[OneDrive Auth] Token is valid. Proceeding.")
        return True
        
    print("[OneDrive Auth] Token missing or expired. Launching device-code login...")
    
    raw_scopes = os.environ.get("MS_SCOPES", "User.Read Files.ReadWrite")
    scopes = [s.strip() for s in raw_scopes.replace(",", " ").split() if s.strip()]
    scopes = [s for s in scopes if s.lower() not in _RESERVED_OIDC_SCOPES]
    if not scopes:
        scopes = ["User.Read", "Files.ReadWrite"]

    new_token = run_device_code_flow(client_id, tenant_id, scopes)
    
    if new_token:
        # Update current process environment
        os.environ["MS_ACCESS_TOKEN"] = new_token
        # Persist to disk
        update_env_access_token(env_file, new_token)
        print(f"[OneDrive Auth] Token updated successfully in {env_file}.")
        return True
    else:
        print("[OneDrive Auth] Device flow failed or was cancelled.")
        return False
