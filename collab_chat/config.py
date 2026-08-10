import os
import json
from dotenv import dotenv_values, load_dotenv
from typing import Any, Dict, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_ENV_PATH = os.path.join(HERE, ".env")
load_dotenv(BASE_ENV_PATH)

def _load_env_overlay(env_var_name: str, default_filename: str):
    env_file = os.environ.get(env_var_name, default_filename)
    env_path = env_file if os.path.isabs(env_file) else os.path.join(HERE, env_file)
    loaded = False
    if os.path.exists(env_path):
        # Fill missing/blank values from overlay file without clobbering
        # explicitly provided environment variables.
        for key, value in dotenv_values(env_path).items():
            if value is None:
                continue
            if os.environ.get(key) in (None, ""):
                os.environ[key] = value
        loaded = True
    return env_file, env_path, loaded


TEAMS_ENV_FILE, TEAMS_ENV_PATH, TEAMS_ENV_LOADED = _load_env_overlay(
    "TEAMS_ENV_FILE",
    ".env.teams",
)
ONEDRIVE_ENV_FILE, ONEDRIVE_ENV_PATH, ONEDRIVE_ENV_LOADED = _load_env_overlay(
    "ONEDRIVE_ENV_FILE",
    ".env.onedrive",
)
ENTRA_ENV_FILE, ENTRA_ENV_PATH, ENTRA_ENV_LOADED = _load_env_overlay(
    "ENTRA_ENV_FILE",
    ".env.entra",
)
SHAREPOINT_ENV_FILE, SHAREPOINT_ENV_PATH, SHAREPOINT_ENV_LOADED = _load_env_overlay(
    "SHAREPOINT_ENV_FILE",
    ".env.sharepoint",
)
SLACK_ENV_FILE, SLACK_ENV_PATH, SLACK_ENV_LOADED = _load_env_overlay(
    "SLACK_ENV_FILE",
    ".env.slack",
)
SFS_ENV_FILE, SFS_ENV_PATH, SFS_ENV_LOADED = _load_env_overlay(
    "SFS_ENV_FILE",
    ".env.sfs",
)
WEBEX_ENV_FILE, WEBEX_ENV_PATH, WEBEX_ENV_LOADED = _load_env_overlay(
    "WEBEX_ENV_FILE",
    ".env.webex",
)
SNOW_ENV_FILE, SNOW_ENV_PATH, SNOW_ENV_LOADED = _load_env_overlay(
    "SNOW_ENV_FILE",
    ".env.servicenow",
)

# Vertex AI settings
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION")

# RAG settings
DEFAULT_CHUNK_SIZE = 512
DEFAULT_CHUNK_OVERLAP = 100
DEFAULT_TOP_K = 3
DEFAULT_DISTANCE_THRESHOLD = 0.5
DEFAULT_EMBEDDING_MODEL = "publishers/google/models/text-embedding-005"
DEFAULT_EMBEDDING_REQUESTS_PER_MIN = 1000

# MS Graph specific integration settings for OneDrive testing
MS_AUTH_MODE = os.environ.get("MS_AUTH_MODE", "delegated")
MS_ACCESS_TOKEN = os.environ.get("MS_ACCESS_TOKEN", "")
MS_TENANT_ID = os.environ.get("MS_TENANT_ID", "consumers")
MS_CLIENT_ID = os.environ.get("MS_CLIENT_ID", "")
MS_CLIENT_SECRET = os.environ.get("MS_CLIENT_SECRET", "")
MS_GRAPH_BASE_URL = os.environ.get("MS_GRAPH_BASE_URL", "https://graph.microsoft.com/v1.0")
ONEDRIVE_AUTO_LOGIN_ON_START = os.environ.get("ONEDRIVE_AUTO_LOGIN_ON_START", "true").lower() == "true"
ONEDRIVE_TEST_UPLOAD_FOLDER_PATH = os.environ.get("ONEDRIVE_TEST_UPLOAD_FOLDER_PATH", "/collab-chat-demo")
ONEDRIVE_EXPECTED_ACCOUNT_HINT = os.environ.get("ONEDRIVE_EXPECTED_ACCOUNT_HINT", "")

# Slack integration settings
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN", "")
SLACK_USER_TOKEN = os.environ.get("SLACK_USER_TOKEN", "")
SLACK_BASE_URL = os.environ.get("SLACK_BASE_URL", "https://slack.com/api")
SLACK_DEFAULT_WORKSPACE_NAME = os.environ.get("SLACK_DEFAULT_WORKSPACE_NAME", "")
SLACK_EXPECTED_ACCESS_GROUP = os.environ.get(
    "SLACK_EXPECTED_ACCESS_GROUP",
    "GD-ADS-AXP-SLACK-WORKSPACENAME",
)
SLACK_ADMIN_ACCESS_GROUP = (
    os.environ.get("SLACK_ADMIN_ACCESS_GROUP")
    or os.environ.get("SLACK_ADMIN_AD_GROUP")
    or "GD-ADS-AXP-SLACK-ADMINS"
)
# Backward compatibility alias; prefer SLACK_ADMIN_ACCESS_GROUP.
SLACK_ADMIN_AD_GROUP = SLACK_ADMIN_ACCESS_GROUP
SLACK_ENFORCE_ADMIN_GROUP_AUTH = os.environ.get(
    "SLACK_ENFORCE_ADMIN_GROUP_AUTH",
    "false",
).lower() == "true"

# Entra ID integration settings
ENTRA_AUTH_MODE = os.environ.get("ENTRA_AUTH_MODE", "delegated")
ENTRA_ACCESS_TOKEN = os.environ.get("ENTRA_ACCESS_TOKEN", "")
ENTRA_TENANT_ID = os.environ.get("ENTRA_TENANT_ID") or os.environ.get("AAD_TENANT_ID", "")
ENTRA_CLIENT_ID = os.environ.get("ENTRA_CLIENT_ID") or os.environ.get("AAD_CLIENT_ID", "")
ENTRA_CLIENT_SECRET = os.environ.get("ENTRA_CLIENT_SECRET") or os.environ.get("AAD_CLIENT_SECRET", "")
ENTRA_GRAPH_BASE_URL = os.environ.get("ENTRA_GRAPH_BASE_URL", "https://graph.microsoft.com/v1.0")

# SFS / NAS integration settings
SFS_MODE = os.environ.get("SFS_MODE", "mock").lower()
SFS_DEFAULT_SERVER = os.environ.get("SFS_DEFAULT_SERVER", "dev-windows-instance")
SFS_WINRM_HOST = os.environ.get("SFS_WINRM_HOST", "")
SFS_WINRM_PORT = int(os.environ.get("SFS_WINRM_PORT", "5985"))
SFS_WINRM_USE_SSL = os.environ.get("SFS_WINRM_USE_SSL", "false").lower() == "true"
SFS_WINRM_VALIDATE_CERT = os.environ.get("SFS_WINRM_VALIDATE_CERT", "false").lower() == "true"
SFS_WINRM_TRANSPORT = os.environ.get("SFS_WINRM_TRANSPORT", "ntlm")
SFS_WINRM_USERNAME = os.environ.get("SFS_WINRM_USERNAME", "")
SFS_WINRM_PASSWORD = os.environ.get("SFS_WINRM_PASSWORD", "")
SFS_WINRM_AUTH_MODE = os.environ.get("SFS_WINRM_AUTH_MODE", "local")
SFS_MOCK_DATA_DIR = os.environ.get("SFS_MOCK_DATA_DIR", "knowledge/sfs")
SFS_WINDOWS_ACCOUNT_MAP_MODE = os.environ.get("SFS_WINDOWS_ACCOUNT_MAP_MODE", "sam_or_localpart")
SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX = os.environ.get("SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX", "")
SFS_IDENTITY_SOURCE = os.environ.get("SFS_IDENTITY_SOURCE", "ad").lower()
SFS_AD_QUERY_MODE = os.environ.get("SFS_AD_QUERY_MODE", "winrm_powershell").lower()
SFS_AD_QUERY_HOST = os.environ.get("SFS_AD_QUERY_HOST", "")
SFS_AD_DOMAIN = os.environ.get("SFS_AD_DOMAIN", "")
SFS_AD_USE_UPN = os.environ.get("SFS_AD_USE_UPN", "true").lower() == "true"
SFS_ALLOW_LOCAL_GROUP_FALLBACK = os.environ.get("SFS_ALLOW_LOCAL_GROUP_FALLBACK", "false").lower() == "true"
SFS_ENABLE_WRITE_ACTIONS = os.environ.get("SFS_ENABLE_WRITE_ACTIONS", "false").lower() == "true"

# Windows endpoint remediation settings for OneDrive local actions
ENDPOINT_MODE = os.environ.get("ENDPOINT_MODE", "winrm").lower()
ENDPOINT_EXECUTION_MODE = os.environ.get("ENDPOINT_EXECUTION_MODE", "mini_agent_file_queue").lower()
ENDPOINT_WINRM_HOST = os.environ.get("ENDPOINT_WINRM_HOST", "")
ENDPOINT_WINRM_PORT = int(os.environ.get("ENDPOINT_WINRM_PORT", os.environ.get("WINRM_PORT", "5985")))
_endpoint_use_ssl_raw = os.environ.get("ENDPOINT_WINRM_USE_SSL")
if _endpoint_use_ssl_raw is None:
    ENDPOINT_WINRM_USE_SSL = str(ENDPOINT_WINRM_PORT) == "5986"
else:
    ENDPOINT_WINRM_USE_SSL = _endpoint_use_ssl_raw.lower() == "true"

_endpoint_validate_raw = os.environ.get("ENDPOINT_WINRM_VALIDATE_CERT")
if _endpoint_validate_raw is None:
    ENDPOINT_WINRM_VALIDATE_CERT = os.environ.get("WINRM_CERT_VALIDATE", "ignore").lower() in {"true", "1", "yes", "validate"}
else:
    ENDPOINT_WINRM_VALIDATE_CERT = _endpoint_validate_raw.lower() == "true"

ENDPOINT_WINRM_TRANSPORT = os.environ.get("ENDPOINT_WINRM_TRANSPORT", os.environ.get("WINRM_TRANSPORT", "ntlm"))
ENDPOINT_WINRM_USERNAME = os.environ.get("ENDPOINT_WINRM_USERNAME", os.environ.get("WINRM_USERNAME", ""))
ENDPOINT_WINRM_PASSWORD = os.environ.get("ENDPOINT_WINRM_PASSWORD", os.environ.get("WINRM_PASSWORD", ""))
ENDPOINT_ENABLE_WRITE_ACTIONS = os.environ.get("ENDPOINT_ENABLE_WRITE_ACTIONS", "true").lower() == "true"
ENDPOINT_ALLOWED_APP_CLOSE_LIST = os.environ.get(
    "ENDPOINT_ALLOWED_APP_CLOSE_LIST",
    "WINWORD,EXCEL,POWERPNT,Acrobat",
)
ENDPOINT_COMMAND_DIR = os.environ.get("ENDPOINT_COMMAND_DIR", r"C:\CollabDemo\commands")
ENDPOINT_RESULT_DIR = os.environ.get("ENDPOINT_RESULT_DIR", r"C:\CollabDemo\results")
ENDPOINT_ARCHIVE_DIR = os.environ.get("ENDPOINT_ARCHIVE_DIR", r"C:\CollabDemo\archive")
ENDPOINT_LOG_DIR = os.environ.get("ENDPOINT_LOG_DIR", r"C:\CollabDemo\logs")
ENDPOINT_RESULT_TIMEOUT_SEC = int(os.environ.get("ENDPOINT_RESULT_TIMEOUT_SEC", "60"))
ENDPOINT_AGENT_POLL_INTERVAL_SEC = int(os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", "3"))

# Microsoft Teams endpoint remediation settings. Reinstall remains opt-in and
# reuses the governed endpoint WinRM credentials above.
TEAMS_BOOTSTRAPPER_URL = os.environ.get(
    "TEAMS_BOOTSTRAPPER_URL",
    "https://go.microsoft.com/fwlink/?clcid=0x409&linkid=2243204",
)
TEAMS_REINSTALL_ENABLED = os.environ.get("TEAMS_REINSTALL_ENABLED", "false").lower() == "true"

# Webex integration settings
WEBEX_BASE_URL = os.environ.get("WEBEX_BASE_URL", "https://webexapis.com/v1")
WEBEX_ACCESS_TOKEN = os.environ.get("WEBEX_ACCESS_TOKEN", "")
WEBEX_INTEGRATION_MODE = os.environ.get("WEBEX_INTEGRATION_MODE", "mock").lower()
WEBEX_ORG_ID = os.environ.get("WEBEX_ORG_ID", "")
WEBEX_SITE_NAME = os.environ.get("WEBEX_SITE_NAME", "")
WEBEX_TIMEOUT_SECONDS = int(os.environ.get("WEBEX_TIMEOUT_SECONDS", "15"))
WEBEX_ALLOW_REAL_WITHOUT_TOKEN = os.environ.get("WEBEX_ALLOW_REAL_WITHOUT_TOKEN", "false").lower() == "true"

# Tool Context for User Identity
DEV_MODE = os.environ.get("DEV_MODE", "false").lower() == "true"
_DEV_PERSONA_RAW = os.environ.get("DEV_DEFAULT_PERSONA_JSON", "")

def get_env_fallback_persona() -> Optional[Dict[str, Any]]:
    """
    Returns a persona dict from DEV_DEFAULT_PERSONA_JSON if configured and valid.
    Used as a fallback when no persona is provided by the frontend.
    """
    raw = os.environ.get("DEV_DEFAULT_PERSONA_JSON", "").strip()
    if not raw:
        return None

    try:
        persona = json.loads(raw)
        if isinstance(persona, dict):
            return persona
        print("[config] DEV_DEFAULT_PERSONA_JSON is not a JSON object; ignoring.")
        return None
    except Exception as e:
        print("[config] DEV_DEFAULT_PERSONA_JSON is not valid JSON; ignoring.", e)
        return None
