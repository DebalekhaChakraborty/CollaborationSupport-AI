import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

try:
    import winrm  # type: ignore
except Exception:  # pragma: no cover - optional dependency in some environments
    winrm = None


logger = logging.getLogger(__name__)


@dataclass
class WinRMConfig:
    """Connection details for WinRM-based PowerShell execution."""

    hostname: str
    username: str
    password: str
    port: int = 5985
    use_ssl: bool = False
    transport: str = "ntlm"
    validate_cert: bool = False
    operation_timeout_sec: int = 30
    read_timeout_sec: int = 45

    @property
    def endpoint(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        return f"{scheme}://{self.hostname}:{self.port}/wsman"


class WinRMClient:
    """Thin wrapper around pywinrm with structured, non-throwing results."""

    def __init__(self, config: WinRMConfig):
        self.config = config

    def run_ps(self, script: str) -> Dict[str, Any]:
        """
        Execute a PowerShell script over WinRM.

        Returns a structured response and never raises to callers.
        """
        if not self.config.hostname:
            return {
                "ok": False,
                "status_code": None,
                "stdout": "",
                "stderr": "",
                "error": "SFS_WINRM_HOST is not configured.",
            }
        if not self.config.username or not self.config.password:
            return {
                "ok": False,
                "status_code": None,
                "stdout": "",
                "stderr": "",
                "error": "SFS WinRM credentials are missing.",
            }
        if winrm is None:
            return {
                "ok": False,
                "status_code": None,
                "stdout": "",
                "stderr": "",
                "error": "pywinrm is not installed. Add 'pywinrm' to dependencies for winrm mode.",
            }

        cert_validation = "validate" if self.config.validate_cert else "ignore"
        try:
            session = winrm.Session(
                target=self.config.endpoint,
                auth=(self.config.username, self.config.password),
                transport=self.config.transport,
                server_cert_validation=cert_validation,
                operation_timeout_sec=self.config.operation_timeout_sec,
                read_timeout_sec=self.config.read_timeout_sec,
            )
            result = session.run_ps(script)
            stdout = (result.std_out or b"").decode(errors="ignore").strip()
            stderr = (result.std_err or b"").decode(errors="ignore").strip()
            status_code = int(getattr(result, "status_code", -1))
            ok = status_code == 0
            if not ok:
                logger.warning("WinRM command failed (status=%s): %s", status_code, stderr or stdout)

            return {
                "ok": ok,
                "status_code": status_code,
                "stdout": stdout,
                "stderr": stderr,
                "error": None if ok else (stderr or stdout or "WinRM command failed."),
            }
        except Exception as exc:
            logger.exception("WinRM execution error.")
            return {
                "ok": False,
                "status_code": None,
                "stdout": "",
                "stderr": "",
                "error": f"WinRM execution error: {exc}",
            }
