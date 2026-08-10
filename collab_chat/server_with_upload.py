import os
import sys
import uuid
import logging
import uvicorn
from fastapi import UploadFile, File, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from google.adk.cli.fast_api import get_fast_api_app

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, ".."))
if REPO_ROOT not in sys.path:
    # Ensure package imports like `collab_chat.*` work whether this file is
    # run from repo root or directly from the collab_chat directory.
    sys.path.insert(0, REPO_ROOT)


class _SuppressOpenTelemetryAttrNoise(logging.Filter):
    """
    Suppress noisy OpenTelemetry attribute warnings for missing GenAI token counts.
    Keep all other warnings/errors intact.
    """

    _NOISE_PATTERNS = (
        "Invalid type NoneType for attribute 'gen_ai.usage.output_tokens' value",
        "Invalid type NoneType for attribute 'gen_ai.usage.input_tokens' value",
        "Warning: there are non-text parts in the response:",
        "there are non-text parts in the response:",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage() if record else ""
        return not any(pattern in message for pattern in self._NOISE_PATTERNS)


def _configure_logging_filters():
    noise_filter = _SuppressOpenTelemetryAttrNoise()
    logging.getLogger("opentelemetry.attributes").addFilter(noise_filter)
    logging.getLogger("google_genai.types").addFilter(noise_filter)
    logging.getLogger("vertexai_genai.types").addFilter(noise_filter)


_configure_logging_filters()

try:
    from dotenv import dotenv_values, load_dotenv  # type: ignore

    env_path = os.path.join(HERE, ".env")
    load_dotenv(env_path)
    print(f"[server] loaded .env: {env_path}")

    def _load_env_overlay(env_var_name: str, default_filename: str):
        overlay_file = os.environ.get(env_var_name, default_filename)
        overlay_path = (
            overlay_file
            if os.path.isabs(overlay_file)
            else os.path.join(HERE, overlay_file)
        )
        if os.path.exists(overlay_path):
            overlay_values = dotenv_values(overlay_path)
            for key, value in overlay_values.items():
                if value is None:
                    continue
                if os.environ.get(key) in (None, ""):
                    os.environ[key] = value
            print(f"[server] loaded {default_filename}: {overlay_path}")
        else:
            print(f"[server] {default_filename} not found: {overlay_path}")

    _load_env_overlay("TEAMS_ENV_FILE", ".env.teams")
    _load_env_overlay("ONEDRIVE_ENV_FILE", ".env.onedrive")
    _load_env_overlay("ENTRA_ENV_FILE", ".env.entra")
    _load_env_overlay("SHAREPOINT_ENV_FILE", ".env.sharepoint")
    _load_env_overlay("SLACK_ENV_FILE", ".env.slack")
    _load_env_overlay("SFS_ENV_FILE", ".env.sfs")
    _load_env_overlay("WEBEX_ENV_FILE", ".env.webex")
    _load_env_overlay("SNOW_ENV_FILE", ".env.servicenow")

    # Support sd_chat-style AAD variable names as first-class aliases for
    # collaboration Entra integration.
    alias_pairs = (
        ("AAD_TENANT_ID", "ENTRA_TENANT_ID"),
        ("AAD_CLIENT_ID", "ENTRA_CLIENT_ID"),
        ("AAD_CLIENT_SECRET", "ENTRA_CLIENT_SECRET"),
    )
    for source_key, target_key in alias_pairs:
        source_val = os.environ.get(source_key, "")
        target_val = os.environ.get(target_key, "")
        if source_val and not target_val:
            os.environ[target_key] = source_val
            print(f"[server] mapped {source_key} -> {target_key}")
except Exception as e:
    load_dotenv = None  # type: ignore[assignment]
    print("[server] dotenv not loaded (ok if env already set):", e)

# Prefer Vertex AI backend when project/location are configured and no API key
# is provided. This prevents ADK from attempting Gemini API mode without a key.
if (
    os.environ.get("GOOGLE_CLOUD_PROJECT")
    and os.environ.get("GOOGLE_CLOUD_LOCATION")
    and not os.environ.get("GOOGLE_API_KEY")
    and not os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")
):
    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "true"
    print("[server] set GOOGLE_GENAI_USE_VERTEXAI=true (derived from GOOGLE_CLOUD_PROJECT/LOCATION)")

# --------------------------------------------------------------------------------------
# 0) Optional OneDrive Device-Code Auth Flow for Local Demo
# --------------------------------------------------------------------------------------
APP_ENV = os.environ.get("APP_ENV", "local")
MS_AUTH_MODE = os.environ.get("MS_AUTH_MODE", "delegated").lower()
ONEDRIVE_AUTO_LOGIN = os.environ.get("ONEDRIVE_AUTO_LOGIN_ON_START", "true").lower() == "true"

if APP_ENV == "local" and MS_AUTH_MODE == "delegated" and ONEDRIVE_AUTO_LOGIN:
    try:
        from collab_chat.auth.onedrive_device_auth import ensure_access_token
        from collab_chat.config import MS_CLIENT_ID, MS_TENANT_ID, ONEDRIVE_ENV_FILE, MS_ACCESS_TOKEN

        env_path = (
            ONEDRIVE_ENV_FILE
            if os.path.isabs(ONEDRIVE_ENV_FILE)
            else os.path.join(HERE, ONEDRIVE_ENV_FILE)
        )

        if MS_CLIENT_ID:
            current_token = os.environ.get("MS_ACCESS_TOKEN", MS_ACCESS_TOKEN)

            print("[server] validating token")
            print("[server] launching device login if needed")
            ensure_access_token(
                env_file=env_path,
                client_id=MS_CLIENT_ID,
                tenant_id=MS_TENANT_ID,
                current_token=current_token
            )
        else:
            print("[server] skipped OneDrive auto-login: MS_CLIENT_ID is not set.")
    except Exception as e:
        print(f"[server] Error running OneDrive auto-login: {e}")

# --------------------------------------------------------------------------------------
# 1) Build the ADK FastAPI app
# --------------------------------------------------------------------------------------
AGENTS_DIR = os.getenv("ADK_AGENTS_DIR") or os.path.abspath(os.path.join(HERE, ".."))

app = get_fast_api_app(
    agents_dir=AGENTS_DIR,
    web=False,
)

# --------------------------------------------------------------------------------------
# 2) Upload directory
# --------------------------------------------------------------------------------------
ATTACHMENT_FILE_DIR = os.getenv("ATTACHMENT_FILE_DIR") or os.path.join(HERE, "attachment_files")
UPLOAD_DIR = os.path.join(ATTACHMENT_FILE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

print("[server] FILE =", __file__)
print("[server] CWD =", os.getcwd())
print("[server] AGENTS_DIR =", AGENTS_DIR)
print("[server] ATTACHMENT_FILE_DIR =", ATTACHMENT_FILE_DIR)
print("[server] UPLOAD_DIR =", UPLOAD_DIR)


class SFSAccessRequest(BaseModel):
    target_user: str
    unc_path: str
    expected_access: str = "read"


class SFSMappingRequest(BaseModel):
    target_user: str
    unc_path: str
    drive_letter: str | None = None


class SFSFaqRequest(BaseModel):
    question: str
    unc_path: str | None = None


def _get_sfs_adapter():
    # Lazy import so env overlays load before adapter/config initialization.
    from collab_chat.integrations.sfs_adapter import sfs_adapter
    return sfs_adapter

# --------------------------------------------------------------------------------------
# 3) Upload endpoint
# --------------------------------------------------------------------------------------
@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    """
    Upload an attachment (image) for screenshot-driven troubleshooting.
    """
    try:
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp"):
            raise HTTPException(status_code=400, detail="Unsupported file type. Upload PNG/JPG/WEBP.")

        safe = f"{uuid.uuid4().hex}{ext}"
        file_path = os.path.join(UPLOAD_DIR, safe)

        content = await file.read()
        with open(file_path, "wb") as f:
            f.write(content)

        return {
            "ok": True,
            "originalName": file.filename,
            "filename": safe,
            "filePath": file_path,  # absolute path on backend
            "size": len(content),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# --------------------------------------------------------------------------------------
# 4) Download endpoint
# --------------------------------------------------------------------------------------
@app.get("/api/download")
async def download(filename: str):
    try:
        filename = os.path.basename(filename)  # security

        candidates = [
            os.path.join(UPLOAD_DIR, filename),
            os.path.join(ATTACHMENT_FILE_DIR, filename),
            os.path.join(HERE, filename),
        ]

        file_path = next((p for p in candidates if os.path.isfile(p)), None)

        if not file_path:
            return JSONResponse(
                status_code=404,
                content={
                    "error": "File not found",
                    "filename": filename
                },
            )

        return FileResponse(file_path, filename=filename)

    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/sfs/health")
async def sfs_health():
    sfs_adapter = _get_sfs_adapter()
    sfs_adapter._refresh_runtime_settings()
    winrm_configured = bool(
        sfs_adapter.winrm_host and sfs_adapter.winrm_username and sfs_adapter.winrm_password
    )
    return {
        "ok": True,
        "mode": sfs_adapter.mode,
        "default_server": sfs_adapter.default_server,
        "read_only_default": not sfs_adapter.enable_write_actions,
        "winrm_configured": winrm_configured,
    }


@app.post("/api/sfs/check-access")
async def sfs_check_access(request: SFSAccessRequest):
    sfs_adapter = _get_sfs_adapter()
    result = sfs_adapter.execute(
        "sfs.check_access",
        {
            "target_user": request.target_user,
            "unc_path": request.unc_path,
            "expected_access": request.expected_access,
        },
    )
    return result


@app.post("/api/sfs/check-mapping")
async def sfs_check_mapping(request: SFSMappingRequest):
    sfs_adapter = _get_sfs_adapter()
    result = sfs_adapter.execute(
        "sfs.check_mapping_issue",
        {
            "target_user": request.target_user,
            "unc_path": request.unc_path,
            "drive_letter": request.drive_letter,
        },
    )
    return result


@app.post("/api/sfs/faq")
async def sfs_faq(request: SFSFaqRequest):
    sfs_adapter = _get_sfs_adapter()
    result = sfs_adapter.execute(
        "sfs.answer_faq",
        {
            "question": request.question,
            "unc_path": request.unc_path,
        },
    )
    return result

# --------------------------------------------------------------------------------------
# 5) Run
# --------------------------------------------------------------------------------------
if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host=host, port=port)
