import base64
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from collab_chat.config import (
    ENDPOINT_AGENT_POLL_INTERVAL_SEC,
    ENDPOINT_ALLOWED_APP_CLOSE_LIST,
    ENDPOINT_ARCHIVE_DIR,
    ENDPOINT_COMMAND_DIR,
    ENDPOINT_EXECUTION_MODE,
    ENDPOINT_ENABLE_WRITE_ACTIONS,
    ENDPOINT_LOG_DIR,
    ENDPOINT_MODE,
    ENDPOINT_RESULT_DIR,
    ENDPOINT_RESULT_TIMEOUT_SEC,
    ENDPOINT_WINRM_HOST,
    ENDPOINT_WINRM_PASSWORD,
    ENDPOINT_WINRM_PORT,
    ENDPOINT_WINRM_TRANSPORT,
    ENDPOINT_WINRM_USERNAME,
    ENDPOINT_WINRM_USE_SSL,
    ENDPOINT_WINRM_VALIDATE_CERT,
    TEAMS_BOOTSTRAPPER_URL,
    TEAMS_REINSTALL_ENABLED,
)
from collab_chat.integrations.winrm_client import WinRMClient, WinRMConfig


logger = logging.getLogger(__name__)


ENDPOINT_ALLOWED_EXECUTION_MODES = {"direct_winrm", "mini_agent_file_queue"}
TEAMS_BOOTSTRAPPER_ALLOWED_HOSTS = {
    "go.microsoft.com",
    "aka.ms",
    "statics.teams.cdn.office.net",
}


class WindowsEndpointAdapter:
    """
    Governed Windows endpoint automation adapter for collaboration client remediation.

    This adapter intentionally exposes only named, bounded operations (no arbitrary shell).
    """

    def __init__(self):
        self.mode = os.environ.get("ENDPOINT_MODE", ENDPOINT_MODE).lower()
        self.execution_mode = os.environ.get("ENDPOINT_EXECUTION_MODE", ENDPOINT_EXECUTION_MODE).lower()
        self.winrm_host = os.environ.get("ENDPOINT_WINRM_HOST", ENDPOINT_WINRM_HOST)
        self.winrm_port = int(os.environ.get("ENDPOINT_WINRM_PORT", str(ENDPOINT_WINRM_PORT)))
        self.winrm_use_ssl = os.environ.get(
            "ENDPOINT_WINRM_USE_SSL",
            "true" if ENDPOINT_WINRM_USE_SSL else "false",
        ).lower() == "true"
        self.winrm_validate_cert = os.environ.get(
            "ENDPOINT_WINRM_VALIDATE_CERT",
            "true" if ENDPOINT_WINRM_VALIDATE_CERT else "false",
        ).lower() == "true"
        self.winrm_transport = os.environ.get("ENDPOINT_WINRM_TRANSPORT", ENDPOINT_WINRM_TRANSPORT)
        self.winrm_username = os.environ.get("ENDPOINT_WINRM_USERNAME", ENDPOINT_WINRM_USERNAME)
        self.winrm_password = os.environ.get("ENDPOINT_WINRM_PASSWORD", ENDPOINT_WINRM_PASSWORD)
        self.enable_write_actions = os.environ.get(
            "ENDPOINT_ENABLE_WRITE_ACTIONS",
            "true" if ENDPOINT_ENABLE_WRITE_ACTIONS else "false",
        ).lower() == "true"
        self.allowed_app_close_list = os.environ.get(
            "ENDPOINT_ALLOWED_APP_CLOSE_LIST",
            ENDPOINT_ALLOWED_APP_CLOSE_LIST,
        )
        self.command_dir = os.environ.get("ENDPOINT_COMMAND_DIR", ENDPOINT_COMMAND_DIR)
        self.result_dir = os.environ.get("ENDPOINT_RESULT_DIR", ENDPOINT_RESULT_DIR)
        self.archive_dir = os.environ.get("ENDPOINT_ARCHIVE_DIR", ENDPOINT_ARCHIVE_DIR)
        self.log_dir = os.environ.get("ENDPOINT_LOG_DIR", ENDPOINT_LOG_DIR)
        self.result_timeout_sec = int(os.environ.get("ENDPOINT_RESULT_TIMEOUT_SEC", str(ENDPOINT_RESULT_TIMEOUT_SEC)))
        self.agent_poll_interval_sec = int(
            os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", str(ENDPOINT_AGENT_POLL_INTERVAL_SEC))
        )
        self.teams_bootstrapper_url = os.environ.get("TEAMS_BOOTSTRAPPER_URL", TEAMS_BOOTSTRAPPER_URL)
        self.teams_reinstall_enabled = os.environ.get(
            "TEAMS_REINSTALL_ENABLED",
            "true" if TEAMS_REINSTALL_ENABLED else "false",
        ).lower() == "true"

    def _refresh_runtime_settings(self):
        self.mode = os.environ.get("ENDPOINT_MODE", self.mode).lower()
        self.execution_mode = os.environ.get("ENDPOINT_EXECUTION_MODE", self.execution_mode).lower()
        self.winrm_host = os.environ.get("ENDPOINT_WINRM_HOST", self.winrm_host)
        self.winrm_port = int(os.environ.get("ENDPOINT_WINRM_PORT", os.environ.get("WINRM_PORT", str(self.winrm_port))))

        use_ssl_raw = os.environ.get("ENDPOINT_WINRM_USE_SSL")
        if use_ssl_raw is None:
            self.winrm_use_ssl = str(self.winrm_port) == "5986"
        else:
            self.winrm_use_ssl = use_ssl_raw.lower() == "true"

        validate_raw = os.environ.get("ENDPOINT_WINRM_VALIDATE_CERT")
        if validate_raw is None:
            self.winrm_validate_cert = os.environ.get("WINRM_CERT_VALIDATE", "ignore").lower() in {"true", "1", "yes", "validate"}
        else:
            self.winrm_validate_cert = validate_raw.lower() == "true"

        self.winrm_transport = os.environ.get("ENDPOINT_WINRM_TRANSPORT", os.environ.get("WINRM_TRANSPORT", self.winrm_transport))
        self.winrm_username = os.environ.get("ENDPOINT_WINRM_USERNAME", os.environ.get("WINRM_USERNAME", self.winrm_username))
        self.winrm_password = os.environ.get("ENDPOINT_WINRM_PASSWORD", os.environ.get("WINRM_PASSWORD", self.winrm_password))
        self.enable_write_actions = os.environ.get(
            "ENDPOINT_ENABLE_WRITE_ACTIONS",
            "true" if self.enable_write_actions else "false",
        ).lower() == "true"
        self.allowed_app_close_list = os.environ.get(
            "ENDPOINT_ALLOWED_APP_CLOSE_LIST",
            self.allowed_app_close_list,
        )
        self.command_dir = os.environ.get("ENDPOINT_COMMAND_DIR", self.command_dir)
        self.result_dir = os.environ.get("ENDPOINT_RESULT_DIR", self.result_dir)
        self.archive_dir = os.environ.get("ENDPOINT_ARCHIVE_DIR", self.archive_dir)
        self.log_dir = os.environ.get("ENDPOINT_LOG_DIR", self.log_dir)
        self.result_timeout_sec = int(os.environ.get("ENDPOINT_RESULT_TIMEOUT_SEC", str(self.result_timeout_sec)))
        self.agent_poll_interval_sec = int(os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", str(self.agent_poll_interval_sec)))
        self.teams_bootstrapper_url = os.environ.get("TEAMS_BOOTSTRAPPER_URL", self.teams_bootstrapper_url)
        self.teams_reinstall_enabled = os.environ.get(
            "TEAMS_REINSTALL_ENABLED",
            "true" if self.teams_reinstall_enabled else "false",
        ).lower() == "true"

    def _result(
        self,
        ok: bool,
        action: str,
        summary: str,
        target_host: str,
        details: Optional[Dict[str, Any]] = None,
        evidence: Optional[List[str]] = None,
        recommendations: Optional[List[str]] = None,
        raw_response: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload = {
            "ok": ok,
            "action": action,
            "summary": summary,
            "details": details or {},
            "evidence": evidence or [],
            "recommendations": recommendations or [],
            "target_host": target_host,
            "mode": self.mode,
        }
        if raw_response is not None:
            payload["raw_response"] = raw_response
        return payload

    def _effective_target_host(self, target_host: Optional[str]) -> str:
        return (target_host or "").strip() or self.winrm_host

    def _allowed_processes(self, override: Optional[List[str]] = None) -> List[str]:
        raw_items: List[str] = []
        if override:
            raw_items.extend([str(p).strip() for p in override if str(p).strip()])
        else:
            raw_items.extend([p.strip() for p in (self.allowed_app_close_list or "").split(",") if p.strip()])

        cleaned: List[str] = []
        for item in raw_items:
            if re.fullmatch(r"[A-Za-z0-9_.-]+", item):
                cleaned.append(item.upper())

        deduped = list(dict.fromkeys(cleaned))
        return deduped or ["WINWORD", "EXCEL", "POWERPNT", "ACROBAT"]

    def _winrm_client(self, target_host: str) -> WinRMClient:
        config = WinRMConfig(
            hostname=target_host,
            username=self.winrm_username,
            password=self.winrm_password,
            port=self.winrm_port,
            use_ssl=self.winrm_use_ssl,
            transport=self.winrm_transport,
            validate_cert=self.winrm_validate_cert,
        )
        return WinRMClient(config)

    def _normalize_ps_json_output(self, stdout: str) -> Optional[Dict[str, Any]]:
        text = (stdout or "").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
            return {"value": parsed}
        except Exception:
            pass

        # Best-effort extraction when additional console text surrounds JSON.
        first = text.find("{")
        last = text.rfind("}")
        if first >= 0 and last > first:
            candidate = text[first : last + 1]
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                return None
        return None

    def _run_json_ps(self, action: str, target_host: str, script: str) -> Dict[str, Any]:
        logger.info("[endpoint] executing action=%s host=%s mode=%s", action, target_host, self.mode)
        ps_result = self._winrm_client(target_host).run_ps(script)
        if not ps_result.get("ok"):
            logger.error(
                "[endpoint] winrm execution failed action=%s host=%s status_code=%s error=%s stderr=%s",
                action,
                target_host,
                ps_result.get("status_code"),
                ps_result.get("error"),
                (ps_result.get("stderr") or "")[:500],
            )
            return {
                "ok": False,
                "payload": None,
                "raw_response": ps_result,
                "error": ps_result.get("error") or "PowerShell execution failed.",
            }

        payload = self._normalize_ps_json_output(ps_result.get("stdout", ""))
        if payload is None:
            logger.error(
                "[endpoint] invalid json output action=%s host=%s status_code=%s stdout=%s stderr=%s",
                action,
                target_host,
                ps_result.get("status_code"),
                (ps_result.get("stdout") or "")[:500],
                (ps_result.get("stderr") or "")[:500],
            )
            return {
                "ok": False,
                "payload": None,
                "raw_response": ps_result,
                "error": "PowerShell output was not valid JSON.",
            }
        return {
            "ok": True,
            "payload": payload,
            "raw_response": ps_result,
            "error": None,
        }

    @staticmethod
    def _utc_now_iso() -> str:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _ps_single_quote(value: str) -> str:
        return (value or "").replace("'", "''")

    @staticmethod
    def _new_command_id() -> str:
        return f"cmd-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:10]}"

    def _prepare_mini_agent_command(
        self,
        mini_action: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return {
            "command_id": self._new_command_id(),
            "action": mini_action,
            "requested_by": "collab_chat",
            "timestamp": self._utc_now_iso(),
            "params": params or {},
        }

    def _enqueue_mini_agent_command(self, target_host: str, command: Dict[str, Any]) -> Dict[str, Any]:
        command_id = str(command.get("command_id") or "").strip()
        payload_json = json.dumps(command, separators=(",", ":"), ensure_ascii=True)
        payload_b64 = base64.b64encode(payload_json.encode("utf-8")).decode("ascii")
        command_dir = self._ps_single_quote(self.command_dir)
        result_dir = self._ps_single_quote(self.result_dir)
        archive_dir = self._ps_single_quote(self.archive_dir)
        log_dir = self._ps_single_quote(self.log_dir)
        command_file = self._ps_single_quote(f"{command_id}.json")

        script = f"""
$ErrorActionPreference = 'Stop'
$commandDir = '{command_dir}'
$resultDir = '{result_dir}'
$archiveDir = '{archive_dir}'
$logDir = '{log_dir}'
foreach ($dir in @($commandDir,$resultDir,$archiveDir,$logDir)) {{
  if (-not (Test-Path -LiteralPath $dir)) {{ New-Item -Path $dir -ItemType Directory -Force | Out-Null }}
}}
$commandPath = Join-Path $commandDir '{command_file}'
$payload = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{payload_b64}'))
[System.IO.File]::WriteAllText($commandPath, $payload, [System.Text.UTF8Encoding]::new($false))
[PSCustomObject]@{{ queued = $true; command_id = '{self._ps_single_quote(command_id)}'; command_path = $commandPath }} | ConvertTo-Json -Compress -Depth 5
"""
        return self._run_json_ps("endpoint.mini_agent.enqueue", target_host, script)

    def _poll_mini_agent_result(self, target_host: str, command_id: str) -> Dict[str, Any]:
        result_dir = self._ps_single_quote(self.result_dir)
        result_file = self._ps_single_quote(f"{command_id}.json")
        timeout_sec = max(1, int(self.result_timeout_sec))
        poll_sec = max(1, int(self.agent_poll_interval_sec))

        script = f"""
$ErrorActionPreference = 'Stop'
$resultPath = Join-Path '{result_dir}' '{result_file}'
$timeoutSec = {timeout_sec}
$pollSec = {poll_sec}
$start = Get-Date
while (((Get-Date) - $start).TotalSeconds -lt $timeoutSec) {{
  if (Test-Path -LiteralPath $resultPath) {{
    $content = [string](Get-Content -LiteralPath $resultPath -Raw -ErrorAction SilentlyContinue)
    [PSCustomObject]@{{ found = $true; result_path = $resultPath; command_id = '{self._ps_single_quote(command_id)}'; content = $content }} | ConvertTo-Json -Compress -Depth 6
    exit 0
  }}
  Start-Sleep -Seconds $pollSec
}}
[PSCustomObject]@{{ found = $false; result_path = $resultPath; command_id = '{self._ps_single_quote(command_id)}'; timeout_sec = $timeoutSec }} | ConvertTo-Json -Compress -Depth 5
"""
        return self._run_json_ps("endpoint.mini_agent.poll", target_host, script)

    def _normalize_mini_agent_result(self, raw_content: Any) -> Optional[Dict[str, Any]]:
        if isinstance(raw_content, dict):
            # PowerShell may wrap content into a PSCustomObject-like map with a "value" field.
            if "command_id" in raw_content and "action" in raw_content:
                return raw_content
            value = raw_content.get("value")
            if isinstance(value, str):
                raw_content = value
            else:
                raw_content = json.dumps(raw_content)
        elif isinstance(raw_content, list):
            raw_content = "\n".join(str(item) for item in raw_content)

        text = str(raw_content or "").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return self._normalize_ps_json_output(text)

    def _convert_mini_agent_output(
        self,
        adapter_action: str,
        target_host: str,
        command: Dict[str, Any],
        queued_payload: Dict[str, Any],
        polled_payload: Dict[str, Any],
        mini_payload: Dict[str, Any],
        queue_raw: Optional[Dict[str, Any]],
        poll_raw: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        details: Dict[str, Any] = {}
        nested_details = mini_payload.get("details")
        if isinstance(nested_details, dict):
            details.update(nested_details)

        for key in (
            "action_success",
            "error_code",
            "error_message",
            "executable_path",
            "before_process_count",
            "onedrive_running_after",
            "onedrive_pid_after",
            "cache_path",
            "cache_path_exists",
            "items_before",
            "items_after",
            "removed_items",
            "allowed_processes",
            "found_processes",
            "closed_instances",
            "closed_count",
            "local_health_verdict",
            "confidence",
            "onedrive_running",
            "onedrive_pid",
            "onedrive_executable",
            "onedrive_executable_exists",
            "onedrive_folder_path",
            "onedrive_folder_exists",
            "office_cache_path",
            "office_cache_exists",
            "office_cache_item_count",
            "c_drive_free_gb",
            "c_drive_total_gb",
            "latest_onedrive_log_name",
            "latest_onedrive_log_time",
            "close_apps_first",
            "steps_run",
            "steps_succeeded",
            "steps_failed",
            "step_results",
            "final_verdict",
            "new_teams_package_present",
            "new_teams_package_name",
            "new_teams_package_version",
            "classic_teams_present",
            "classic_teams_version",
            "teams_running",
            "teams_process_count",
            "teams_process_names",
            "cache_item_count",
            "teams_running_before",
            "teams_running_after",
            "stopped_process_count",
            "cache_path_approved",
            "relaunch_attempted",
            "relaunch_error",
            "teams_health_verdict",
            "teams_launchable",
        ):
            if key in mini_payload and key not in details:
                details[key] = mini_payload.get(key)

        evidence = mini_payload.get("evidence")
        normalized_evidence: List[str] = []
        if isinstance(evidence, list):
            normalized_evidence = [str(item) for item in evidence]
        elif isinstance(evidence, dict):
            normalized_evidence = [f"{k}={v}" for k, v in evidence.items()]
            details.setdefault("evidence_map", evidence)

        recommendations = mini_payload.get("recommendations")
        normalized_recommendations: List[str] = []
        if isinstance(recommendations, list):
            normalized_recommendations = [str(item) for item in recommendations if str(item).strip()]

        mini_ok = bool(mini_payload.get("ok"))
        summary = str(mini_payload.get("summary") or "Mini agent execution completed.")
        raw_response = {
            "command": command,
            "queued": queued_payload,
            "polled": polled_payload,
            "mini_agent_result": mini_payload,
            "queue_raw": queue_raw,
            "poll_raw": poll_raw,
        }
        return self._result(
            ok=mini_ok,
            action=adapter_action,
            summary=summary,
            target_host=target_host,
            details=details,
            evidence=normalized_evidence,
            recommendations=normalized_recommendations,
            raw_response=raw_response,
        )

    def _run_via_mini_agent(
        self,
        adapter_action: str,
        mini_action: str,
        target_host: str,
        params: Optional[Dict[str, Any]] = None,
        mutating: bool = False,
    ) -> Dict[str, Any]:
        guard = self._guard(adapter_action, target_host, mutating=mutating)
        if guard:
            return guard

        command = self._prepare_mini_agent_command(mini_action=mini_action, params=params)
        command_id = str(command.get("command_id"))

        queued = self._enqueue_mini_agent_command(target_host, command)
        if not queued.get("ok"):
            return self._result(
                ok=False,
                action=adapter_action,
                summary="Failed to enqueue endpoint mini-agent command over WinRM.",
                target_host=target_host,
                details={"error": queued.get("error"), "command_id": command_id},
                recommendations=[
                    "Validate WinRM connectivity and endpoint command directory permissions.",
                    "Ensure endpoint mini agent is installed and folder paths are correct.",
                ],
                raw_response={"command": command, "queue": queued},
            )

        queued_payload = queued.get("payload") or {}
        polled = self._poll_mini_agent_result(target_host, command_id)
        if not polled.get("ok"):
            return self._result(
                ok=False,
                action=adapter_action,
                summary="Failed while polling endpoint mini-agent result over WinRM.",
                target_host=target_host,
                details={"error": polled.get("error"), "command_id": command_id},
                recommendations=[
                    "Verify endpoint mini agent is running in user session.",
                    "Check endpoint log directory for mini-agent processing errors.",
                ],
                raw_response={"command": command, "queue": queued, "poll": polled},
            )

        polled_payload = polled.get("payload") or {}
        if not bool(polled_payload.get("found")):
            return self._result(
                ok=False,
                action=adapter_action,
                summary="Timed out waiting for endpoint mini-agent result.",
                target_host=target_host,
                details={
                    "command_id": command_id,
                    "timeout_sec": polled_payload.get("timeout_sec", self.result_timeout_sec),
                    "result_path": polled_payload.get("result_path"),
                },
                recommendations=[
                    "Confirm mini agent is running under the logged-in demo user.",
                    "Check endpoint mini-agent logs and command/result folder ACLs.",
                ],
                raw_response={"command": command, "queue": queued, "poll": polled},
            )

        mini_payload = self._normalize_mini_agent_result(polled_payload.get("content"))
        if not mini_payload:
            return self._result(
                ok=False,
                action=adapter_action,
                summary="Endpoint mini-agent returned invalid JSON result content.",
                target_host=target_host,
                details={"command_id": command_id, "result_path": polled_payload.get("result_path")},
                recommendations=[
                    "Review mini-agent handler output and ensure JSON serialization is valid.",
                ],
                raw_response={"command": command, "queue": queued, "poll": polled},
            )

        return self._convert_mini_agent_output(
            adapter_action=adapter_action,
            target_host=target_host,
            command=command,
            queued_payload=queued_payload,
            polled_payload=polled_payload,
            mini_payload=mini_payload,
            queue_raw=queued.get("raw_response"),
            poll_raw=polled.get("raw_response"),
        )

    def _guard(self, action: str, target_host: str, mutating: bool = False) -> Optional[Dict[str, Any]]:
        if self.mode != "winrm":
            return self._result(
                ok=False,
                action=action,
                summary="Endpoint action is only available when ENDPOINT_MODE=winrm.",
                target_host=target_host,
                details={"configured_mode": self.mode},
                recommendations=["Set ENDPOINT_MODE=winrm for endpoint remediation actions."],
            )
        if self.execution_mode not in ENDPOINT_ALLOWED_EXECUTION_MODES:
            return self._result(
                ok=False,
                action=action,
                summary="Unsupported endpoint execution mode.",
                target_host=target_host,
                details={
                    "configured_execution_mode": self.execution_mode,
                    "supported_execution_modes": sorted(ENDPOINT_ALLOWED_EXECUTION_MODES),
                },
                recommendations=[
                    "Set ENDPOINT_EXECUTION_MODE to 'direct_winrm' or 'mini_agent_file_queue'.",
                ],
            )
        if not target_host:
            return self._result(
                ok=False,
                action=action,
                summary="Target host is required for endpoint execution.",
                target_host=target_host,
                recommendations=["Provide target_host from identity context or action input."],
            )
        if not self.winrm_username or not self.winrm_password:
            return self._result(
                ok=False,
                action=action,
                summary="WinRM credentials are missing for endpoint execution.",
                target_host=target_host,
                details={
                    "configured": {
                        "ENDPOINT_WINRM_USERNAME": bool(self.winrm_username),
                        "ENDPOINT_WINRM_PASSWORD": bool(self.winrm_password),
                    }
                },
                recommendations=[
                    "Set ENDPOINT_WINRM_USERNAME and ENDPOINT_WINRM_PASSWORD.",
                    "Verify WinRM auth mode and target endpoint reachability.",
                ],
            )
        if self.execution_mode == "mini_agent_file_queue":
            missing_paths = []
            for name, value in (
                ("ENDPOINT_COMMAND_DIR", self.command_dir),
                ("ENDPOINT_RESULT_DIR", self.result_dir),
                ("ENDPOINT_ARCHIVE_DIR", self.archive_dir),
                ("ENDPOINT_LOG_DIR", self.log_dir),
            ):
                if not str(value or "").strip():
                    missing_paths.append(name)
            if missing_paths:
                return self._result(
                    ok=False,
                    action=action,
                    summary="Mini-agent file queue configuration is incomplete.",
                    target_host=target_host,
                    details={"missing": missing_paths},
                    recommendations=[
                        "Set endpoint mini-agent directories in environment.",
                        "Expected vars: ENDPOINT_COMMAND_DIR, ENDPOINT_RESULT_DIR, ENDPOINT_ARCHIVE_DIR, ENDPOINT_LOG_DIR.",
                    ],
                )
            if int(self.result_timeout_sec) <= 0 or int(self.agent_poll_interval_sec) <= 0:
                return self._result(
                    ok=False,
                    action=action,
                    summary="Mini-agent timeout/poll configuration is invalid.",
                    target_host=target_host,
                    details={
                        "ENDPOINT_RESULT_TIMEOUT_SEC": self.result_timeout_sec,
                        "ENDPOINT_AGENT_POLL_INTERVAL_SEC": self.agent_poll_interval_sec,
                    },
                    recommendations=[
                        "Set ENDPOINT_RESULT_TIMEOUT_SEC and ENDPOINT_AGENT_POLL_INTERVAL_SEC to positive integers.",
                    ],
                )
        if mutating and not self.enable_write_actions:
            return self._result(
                ok=False,
                action=action,
                summary="Write actions are disabled for endpoint remediation.",
                target_host=target_host,
                details={"ENDPOINT_ENABLE_WRITE_ACTIONS": False},
                recommendations=["Set ENDPOINT_ENABLE_WRITE_ACTIONS=true for approved remediation actions."],
            )
        return None

    def _teams_mini_agent_guard(self, action: str, target_host: str, mutating: bool) -> Optional[Dict[str, Any]]:
        if self.execution_mode != "mini_agent_file_queue":
            return self._result(
                ok=False,
                action=action,
                summary="Microsoft Teams user-session actions require the endpoint mini-agent file queue.",
                target_host=target_host,
                details={"configured_execution_mode": self.execution_mode},
                recommendations=["Set ENDPOINT_EXECUTION_MODE=mini_agent_file_queue and start the mini-agent as the logged-in user."],
            )
        return self._guard(action, target_host, mutating=mutating)

    def _validate_teams_bootstrapper_url(self, value: str) -> tuple[bool, str]:
        try:
            parsed = urlparse((value or "").strip())
        except Exception:
            return False, "TEAMS_BOOTSTRAPPER_URL is invalid."
        hostname = (parsed.hostname or "").lower()
        if parsed.scheme.lower() != "https" or hostname not in TEAMS_BOOTSTRAPPER_ALLOWED_HOSTS:
            return (
                False,
                "TEAMS_BOOTSTRAPPER_URL must use HTTPS and an approved Microsoft-owned host.",
            )
        return True, ""

    def _teams_admin_winrm_guard(self, action: str, target_host: str) -> Optional[Dict[str, Any]]:
        if self.mode != "winrm":
            return self._result(
                ok=False,
                action=action,
                summary="Teams reinstall requires ENDPOINT_MODE=winrm.",
                target_host=target_host,
                details={"configured_mode": self.mode},
            )
        if not target_host:
            return self._result(
                ok=False,
                action=action,
                summary="Target host is required for Teams reinstall.",
                target_host=target_host,
            )
        if not self.winrm_username or not self.winrm_password:
            return self._result(
                ok=False,
                action=action,
                summary="Administrative WinRM credentials are missing for Teams reinstall.",
                target_host=target_host,
                details={
                    "configured": {
                        "ENDPOINT_WINRM_USERNAME": bool(self.winrm_username),
                        "ENDPOINT_WINRM_PASSWORD": bool(self.winrm_password),
                    }
                },
            )
        if not self.enable_write_actions:
            return self._result(
                ok=False,
                action=action,
                summary="Write actions are disabled for endpoint remediation.",
                target_host=target_host,
                details={"ENDPOINT_ENABLE_WRITE_ACTIONS": False},
            )
        if not self.teams_reinstall_enabled:
            return self._result(
                ok=False,
                action=action,
                summary="Microsoft Teams reinstall is disabled by configuration.",
                target_host=target_host,
                details={"TEAMS_REINSTALL_ENABLED": False},
                recommendations=["Set TEAMS_REINSTALL_ENABLED=true only for an approved reinstall demo."],
            )
        valid_url, url_error = self._validate_teams_bootstrapper_url(self.teams_bootstrapper_url)
        if not valid_url:
            return self._result(
                ok=False,
                action=action,
                summary="Microsoft Teams bootstrapper source is not allowed.",
                target_host=target_host,
                details={"error_code": "bootstrapper_url_not_allowed", "error_message": url_error},
            )
        return None

    def collect_teams_diagnostics(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        guard = self._teams_mini_agent_guard(
            "teams.collect_client_diagnostics",
            effective_host,
            mutating=False,
        )
        if guard:
            return guard
        return self._run_via_mini_agent(
            adapter_action="teams.collect_client_diagnostics",
            mini_action="collect_teams_diagnostics",
            target_host=effective_host,
            params={},
            mutating=False,
        )

    def clear_teams_cache(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        guard = self._teams_mini_agent_guard("teams.clear_cache", effective_host, mutating=True)
        if guard:
            return guard
        return self._run_via_mini_agent(
            adapter_action="teams.clear_cache",
            mini_action="clear_teams_cache",
            target_host=effective_host,
            params={},
            mutating=True,
        )

    def verify_teams_client_health(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        guard = self._teams_mini_agent_guard("teams.verify_client_health", effective_host, mutating=False)
        if guard:
            return guard
        return self._run_via_mini_agent(
            adapter_action="teams.verify_client_health",
            mini_action="verify_teams_local_health",
            target_host=effective_host,
            params={},
            mutating=False,
        )

    def reinstall_teams_client(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        action = "teams.reinstall_client"
        guard = self._teams_admin_winrm_guard(action, effective_host)
        if guard:
            return guard

        source_b64 = base64.b64encode(self.teams_bootstrapper_url.encode("utf-8")).decode("ascii")
        script = f"""
$ErrorActionPreference = 'Stop'
$sourceUrl = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{source_b64}'))
$bootstrapperPath = Join-Path $env:TEMP ('teamsbootstrapper-' + [Guid]::NewGuid().ToString('N') + '.exe')
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$stage = 'admin_check'
$actionSuccess = $false
$errorCode = $null
$errorMessage = $null
$signatureStatus = $null
$signatureSubject = $null
$uninstallAttempted = $false
$uninstallExitCode = $null
$installAttempted = $false
$installExitCode = $null
$packageBefore = Get-AppxPackage -Name MSTeams -AllUsers -ErrorAction SilentlyContinue | Select-Object -First 1
$packageAfter = $null
try {{
  if (-not $isAdmin) {{
    $errorCode = 'admin_permission_required'
    $errorMessage = 'The WinRM execution identity is not an administrator.'
  }} else {{
    $stage = 'download'
    Invoke-WebRequest -Uri $sourceUrl -OutFile $bootstrapperPath -UseBasicParsing -ErrorAction Stop
    $stage = 'signature_validation'
    $signature = Get-AuthenticodeSignature -FilePath $bootstrapperPath -ErrorAction Stop
    $signatureStatus = [string]$signature.Status
    $signatureSubject = if ($signature.SignerCertificate) {{ [string]$signature.SignerCertificate.Subject }} else {{ $null }}
    if ($signature.Status -ne 'Valid' -or $signatureSubject -notmatch 'Microsoft') {{
      $errorCode = 'bootstrapper_signature_invalid'
      $errorMessage = 'Downloaded TeamsBootstrapper did not have a valid Microsoft signature.'
    }} else {{
      if ($packageBefore) {{
        $stage = 'uninstall'
        $uninstallAttempted = $true
        $null = & $bootstrapperPath '-x' '-m' 2>&1
        $uninstallExitCode = $LASTEXITCODE
        if ($uninstallExitCode -ne 0) {{
          $errorCode = 'teams_uninstall_failed'
          $errorMessage = 'TeamsBootstrapper uninstall returned a non-zero exit code.'
        }}
      }}
      if (-not $errorCode) {{
        $stage = 'install'
        $installAttempted = $true
        $null = & $bootstrapperPath '-p' 2>&1
        $installExitCode = $LASTEXITCODE
        if ($installExitCode -ne 0) {{
          $errorCode = 'teams_install_failed'
          $errorMessage = 'TeamsBootstrapper provisioning returned a non-zero exit code.'
        }} else {{
          Start-Sleep -Seconds 3
          $stage = 'package_verification'
          $packageAfter = Get-AppxPackage -Name MSTeams -AllUsers -ErrorAction SilentlyContinue | Select-Object -First 1
          if (-not $packageAfter) {{
            $errorCode = 'msteams_package_missing_after_install'
            $errorMessage = 'The MSTeams package was not present after provisioning.'
          }} else {{
            $actionSuccess = $true
          }}
        }}
      }}
    }}
  }}
}} catch {{
  if (-not $errorCode) {{
    if ($stage -eq 'download') {{ $errorCode = 'bootstrapper_download_failed' }}
    elseif ($stage -eq 'signature_validation') {{ $errorCode = 'bootstrapper_signature_validation_failed' }}
    elseif ($stage -eq 'uninstall') {{ $errorCode = 'teams_uninstall_failed' }}
    elseif ($stage -eq 'install') {{ $errorCode = 'teams_install_failed' }}
    else {{ $errorCode = 'teams_reinstall_failed' }}
  }}
  $errorMessage = $_.Exception.Message
}} finally {{
  if (Test-Path -LiteralPath $bootstrapperPath) {{ Remove-Item -LiteralPath $bootstrapperPath -Force -ErrorAction SilentlyContinue }}
}}
[PSCustomObject]@{{
  action_success = [bool]$actionSuccess
  admin_context = [bool]$isAdmin
  source_host = ([Uri]$sourceUrl).Host
  signature_status = $signatureStatus
  signature_subject_is_microsoft = [bool]($signatureSubject -match 'Microsoft')
  package_present_before = [bool]$packageBefore
  package_version_before = if ($packageBefore) {{ [string]$packageBefore.Version }} else {{ $null }}
  uninstall_attempted = [bool]$uninstallAttempted
  uninstall_exit_code = $uninstallExitCode
  install_attempted = [bool]$installAttempted
  install_exit_code = $installExitCode
  new_teams_package_present = [bool]$packageAfter
  new_teams_package_version = if ($packageAfter) {{ [string]$packageAfter.Version }} else {{ $null }}
  error_code = $errorCode
  error_message = $errorMessage
}} | ConvertTo-Json -Compress -Depth 6
"""
        ps = self._run_json_ps(action, effective_host, script)
        if not ps.get("ok"):
            return self._result(
                ok=False,
                action=action,
                summary="Microsoft Teams reinstall failed during admin WinRM execution.",
                target_host=effective_host,
                details={"error_code": "winrm_execution_failed", "error_message": ps.get("error")},
                recommendations=["Verify administrative WinRM access and Microsoft download connectivity."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps.get("payload") or {}
        action_success = bool(payload.get("action_success"))
        summary = (
            "New Microsoft Teams was reinstalled and its package was verified."
            if action_success
            else "New Microsoft Teams reinstall did not complete successfully."
        )
        recommendations = (
            ["Run user-session Teams health verification and ask the user to confirm performance."]
            if action_success
            else ["Use the error code and existing ServiceNow escalation path for support follow-up."]
        )
        return self._result(
            ok=action_success,
            action=action,
            summary=summary,
            target_host=effective_host,
            details=payload,
            evidence=[
                f"admin_context={payload.get('admin_context')}",
                f"signature_status={payload.get('signature_status')}",
                f"install_exit_code={payload.get('install_exit_code')}",
                f"new_teams_package_present={payload.get('new_teams_package_present')}",
            ],
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def collect_onedrive_diagnostics(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.collect_local_sync_diagnostics",
                mini_action="collect_onedrive_diagnostics",
                target_host=effective_host,
                params={},
                mutating=False,
            )
        guard = self._guard("onedrive.collect_local_sync_diagnostics", effective_host, mutating=False)
        if guard:
            return guard

        script = r"""
$ErrorActionPreference = "SilentlyContinue"
$candidatePaths = @(
  "$env:LOCALAPPDATA\Microsoft\OneDrive\OneDrive.exe",
  "$env:ProgramFiles\Microsoft OneDrive\OneDrive.exe",
  "$env:ProgramFiles(x86)\Microsoft OneDrive\OneDrive.exe"
)
$existingExe = $null
foreach ($p in $candidatePaths) { if (Test-Path -LiteralPath $p) { $existingExe = $p; break } }
$proc = Get-Process OneDrive -ErrorAction SilentlyContinue | Select-Object -First 1
$oneDriveFolder = Join-Path $env:USERPROFILE "OneDrive"
$cachePath = Join-Path $env:LOCALAPPDATA "Microsoft\Office\16.0\OfficeFileCache"
$cacheExists = Test-Path -LiteralPath $cachePath
$cacheCount = 0
if ($cacheExists) {
  $cacheCount = @(Get-ChildItem -LiteralPath $cachePath -Force -ErrorAction SilentlyContinue).Count
}
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction SilentlyContinue
$logDir = Join-Path $env:LOCALAPPDATA "Microsoft\OneDrive\logs\Business1"
$latestLog = Get-ChildItem -Path $logDir -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
[PSCustomObject]@{
  onedrive_running = [bool]$proc
  onedrive_pid = if ($proc) { $proc.Id } else { $null }
  onedrive_executable = $existingExe
  onedrive_executable_exists = [bool]$existingExe
  onedrive_folder_path = $oneDriveFolder
  onedrive_folder_exists = [bool](Test-Path -LiteralPath $oneDriveFolder)
  office_cache_path = $cachePath
  office_cache_exists = [bool]$cacheExists
  office_cache_item_count = [int]$cacheCount
  c_drive_free_gb = if ($disk) { [Math]::Round($disk.FreeSpace / 1GB, 2) } else { $null }
  c_drive_total_gb = if ($disk) { [Math]::Round($disk.Size / 1GB, 2) } else { $null }
  latest_onedrive_log_name = if ($latestLog) { $latestLog.Name } else { $null }
  latest_onedrive_log_time = if ($latestLog) { $latestLog.LastWriteTime.ToString("o") } else { $null }
} | ConvertTo-Json -Compress -Depth 6
"""
        ps = self._run_json_ps("onedrive.collect_local_sync_diagnostics", effective_host, script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="onedrive.collect_local_sync_diagnostics",
                summary="Failed to collect OneDrive diagnostics over WinRM.",
                target_host=effective_host,
                details={"error": ps["error"]},
                evidence=[(ps.get("raw_response") or {}).get("stderr", ""), (ps.get("raw_response") or {}).get("stdout", "")],
                recommendations=["Verify WinRM connectivity and permissions on the endpoint."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps["payload"]
        recommendations: List[str] = []
        if not payload.get("onedrive_running"):
            recommendations.append("OneDrive process is not running. Consider restart_sync.")
        if payload.get("c_drive_free_gb") is not None and float(payload.get("c_drive_free_gb", 0)) < 2:
            recommendations.append("Low free disk space detected on C:. Clear space and retry sync.")
        if not payload.get("onedrive_folder_exists"):
            recommendations.append("OneDrive folder not found in user profile; validate local OneDrive setup.")

        evidence = [
            f"onedrive_running={payload.get('onedrive_running')}",
            f"office_cache_exists={payload.get('office_cache_exists')}",
            f"c_drive_free_gb={payload.get('c_drive_free_gb')}",
        ]
        return self._result(
            ok=True,
            action="onedrive.collect_local_sync_diagnostics",
            summary="Collected local OneDrive diagnostics successfully.",
            target_host=effective_host,
            details=payload,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def restart_onedrive(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.restart_sync",
                mini_action="restart_onedrive",
                target_host=effective_host,
                params={},
                mutating=True,
            )
        guard = self._guard("onedrive.restart_sync", effective_host, mutating=True)
        if guard:
            return guard

        script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$paths = @("$env:LOCALAPPDATA\Microsoft\OneDrive\OneDrive.exe","$env:ProgramFiles\Microsoft OneDrive\OneDrive.exe","$env:ProgramFiles(x86)\Microsoft OneDrive\OneDrive.exe")
$exe = ($paths | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1)

$bc = @(Get-Process OneDrive -ErrorAction SilentlyContinue).Count
if ($bc -gt 0) { Get-Process OneDrive -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }

$ok = $false
$ec = $null
$em = $null
if (-not $exe) {
  $ec = 'onedrive_executable_not_found'
  $em = 'OneDrive executable not found.'
} else {
  try {
    Start-Process -FilePath $exe -ArgumentList '/reset' -WindowStyle Hidden -ErrorAction Stop | Out-Null
    Start-Sleep -Seconds 8
    Start-Process -FilePath $exe -WindowStyle Hidden -ErrorAction SilentlyContinue | Out-Null
    Start-Sleep -Seconds 4
    $ok = $true
  } catch {
    $ec = 'restart_failed'
    $em = $_.Exception.Message
  }
}

$p = Get-Process OneDrive -ErrorAction SilentlyContinue | Select-Object -First 1
if ($ok -and -not $p -and -not $ec) { $ec = 'onedrive_not_running_after_restart'; $em = 'OneDrive not running after restart.' }
[PSCustomObject]@{
  action_success = [bool]$ok
  error_code = $ec
  error_message = $em
  executable_path = $exe
  before_process_count = [int]$bc
  onedrive_running_after = [bool]$p
  onedrive_pid_after = if ($p) { $p.Id } else { $null }
} | ConvertTo-Json -Compress -Depth 5
"""
        ps = self._run_json_ps("onedrive.restart_sync", effective_host, script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="onedrive.restart_sync",
                summary="Failed to execute OneDrive restart/reset over WinRM.",
                target_host=effective_host,
                details={"error": ps["error"]},
                evidence=[(ps.get("raw_response") or {}).get("stderr", ""), (ps.get("raw_response") or {}).get("stdout", "")],
                recommendations=["Validate WinRM rights and OneDrive installation path on the endpoint."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps["payload"]
        raw_response = ps.get("raw_response") or {}
        payload["winrm_status_code"] = raw_response.get("status_code")
        payload["winrm_stderr"] = raw_response.get("stderr")
        payload["winrm_stdout_excerpt"] = (raw_response.get("stdout") or "")[:500]

        action_success = bool(payload.get("action_success"))
        running_after = bool(payload.get("onedrive_running_after"))

        summary = "OneDrive reset/restart completed."
        recommendations: List[str] = []
        if not action_success:
            summary = "OneDrive restart failed."
            if payload.get("error_code") == "onedrive_executable_not_found":
                recommendations.append("OneDrive executable was not found on the endpoint. Verify OneDrive installation.")
            else:
                recommendations.append("Retry restart and review endpoint event/application logs.")
        elif not running_after:
            summary = "OneDrive restart executed but process is not running after relaunch."
            recommendations.append("Check user session context and start OneDrive interactively on the endpoint.")
        else:
            recommendations.append("Ask the user to confirm if sync moved past 'Processing changes'.")

        if not action_success:
            logger.warning(
                "[endpoint] onedrive.restart_sync failed host=%s error_code=%s error_message=%s winrm_status=%s stderr=%s",
                effective_host,
                payload.get("error_code"),
                payload.get("error_message"),
                payload.get("winrm_status_code"),
                (payload.get("winrm_stderr") or "")[:500],
            )
        elif not running_after:
            logger.warning(
                "[endpoint] onedrive.restart_sync incomplete host=%s error_code=%s error_message=%s",
                effective_host,
                payload.get("error_code"),
                payload.get("error_message"),
            )
        else:
            logger.info("[endpoint] onedrive.restart_sync succeeded host=%s pid_after=%s", effective_host, payload.get("onedrive_pid_after"))

        evidence = [
            f"before_process_count={payload.get('before_process_count')}",
            f"onedrive_running_after={running_after}",
            f"error_code={payload.get('error_code')}",
        ]
        return self._result(
            ok=action_success,
            action="onedrive.restart_sync",
            summary=summary,
            target_host=effective_host,
            details=payload,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def clear_office_cache(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.clear_office_cache",
                mini_action="clear_office_cache",
                target_host=effective_host,
                params={},
                mutating=True,
            )
        guard = self._guard("onedrive.clear_office_cache", effective_host, mutating=True)
        if guard:
            return guard

        script = r"""
$ErrorActionPreference = "SilentlyContinue"
$cachePath = Join-Path $env:LOCALAPPDATA "Microsoft\Office\16.0\OfficeFileCache"
$pathExists = Test-Path -LiteralPath $cachePath
$beforeCount = 0
$afterCount = 0
$removed = 0
$actionSuccess = $false
$errorCode = $null
if ($pathExists) {
  $beforeCount = @(Get-ChildItem -LiteralPath $cachePath -Force -ErrorAction SilentlyContinue).Count
  try {
    Remove-Item -LiteralPath (Join-Path $cachePath "*") -Recurse -Force -ErrorAction SilentlyContinue
    $afterCount = @(Get-ChildItem -LiteralPath $cachePath -Force -ErrorAction SilentlyContinue).Count
    $removed = [Math]::Max(0, $beforeCount - $afterCount)
    $actionSuccess = $true
  } catch {
    $errorCode = "cache_cleanup_failed"
  }
} else {
  $actionSuccess = $true
  $errorCode = "cache_path_not_found"
}
[PSCustomObject]@{
  action_success = [bool]$actionSuccess
  error_code = $errorCode
  cache_path = $cachePath
  cache_path_exists = [bool]$pathExists
  items_before = [int]$beforeCount
  items_after = [int]$afterCount
  removed_items = [int]$removed
} | ConvertTo-Json -Compress -Depth 6
"""
        ps = self._run_json_ps("onedrive.clear_office_cache", effective_host, script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="onedrive.clear_office_cache",
                summary="Failed to clear Office upload cache over WinRM.",
                target_host=effective_host,
                details={"error": ps["error"]},
                evidence=[(ps.get("raw_response") or {}).get("stderr", ""), (ps.get("raw_response") or {}).get("stdout", "")],
                recommendations=["Confirm user profile path and write permissions for OfficeFileCache."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps["payload"]
        action_success = bool(payload.get("action_success"))
        exists = bool(payload.get("cache_path_exists"))
        if not exists:
            summary = "Office upload cache path was not found; no cleanup needed."
        elif action_success:
            summary = "Office upload cache cleanup completed."
        else:
            summary = "Office upload cache cleanup failed."

        recommendations = []
        if action_success and exists:
            recommendations.append("Retry the sync operation and watch for Processing Changes improvement.")
        elif not action_success:
            recommendations.append("Run cache cleanup manually or validate endpoint permissions.")

        evidence = [
            f"cache_path_exists={exists}",
            f"items_before={payload.get('items_before')}",
            f"items_after={payload.get('items_after')}",
        ]
        return self._result(
            ok=action_success,
            action="onedrive.clear_office_cache",
            summary=summary,
            target_host=effective_host,
            details=payload,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def close_safe_locking_apps(
        self,
        target_host: str,
        allowed_processes: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.close_safe_locking_apps",
                mini_action="close_safe_locking_apps",
                target_host=effective_host,
                params={"allowed_processes": self._allowed_processes(allowed_processes)},
                mutating=True,
            )
        guard = self._guard("onedrive.close_safe_locking_apps", effective_host, mutating=True)
        if guard:
            return guard

        allowed = self._allowed_processes(allowed_processes)
        ps_array = ", ".join([f"'{item}'" for item in allowed])
        script = f"""
$ErrorActionPreference = "SilentlyContinue"
$allowed = @({ps_array})
$found = @()
$closed = @()
foreach ($name in $allowed) {{
  $procs = Get-Process -Name $name -ErrorAction SilentlyContinue
  if ($procs) {{
    $found += $name
    foreach ($proc in $procs) {{
      try {{
        Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        $closed += "$($name):$($proc.Id)"
      }} catch {{
      }}
    }}
  }}
}}
$foundUnique = $found | Select-Object -Unique
[PSCustomObject]@{{
  action_success = $true
  allowed_processes = $allowed
  found_processes = $foundUnique
  closed_instances = $closed
  closed_count = @($closed).Count
}} | ConvertTo-Json -Compress -Depth 6
"""
        ps = self._run_json_ps("onedrive.close_safe_locking_apps", effective_host, script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="onedrive.close_safe_locking_apps",
                summary="Failed to close safe locking apps over WinRM.",
                target_host=effective_host,
                details={"error": ps["error"], "allowed_processes": allowed},
                evidence=[(ps.get("raw_response") or {}).get("stderr", ""), (ps.get("raw_response") or {}).get("stdout", "")],
                recommendations=["Validate endpoint session/process permissions and retry."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps["payload"]
        closed_count = int(payload.get("closed_count") or 0)
        if closed_count > 0:
            summary = f"Closed {closed_count} safe locking app instance(s)."
            recommendations = ["Retry sync and verify whether file-lock related errors are cleared."]
        else:
            summary = "No allowed locking apps were running."
            recommendations = ["Continue with cache cleanup/restart if sync is still stuck."]

        evidence = [
            f"allowed_processes={payload.get('allowed_processes')}",
            f"found_processes={payload.get('found_processes')}",
            f"closed_count={closed_count}",
        ]
        return self._result(
            ok=True,
            action="onedrive.close_safe_locking_apps",
            summary=summary,
            target_host=effective_host,
            details=payload,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def verify_onedrive_local_health(self, target_host: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.verify_local_sync_health",
                mini_action="verify_onedrive_local_health",
                target_host=effective_host,
                params={},
                mutating=False,
            )
        guard = self._guard("onedrive.verify_local_sync_health", effective_host, mutating=False)
        if guard:
            return guard

        script = r"""
$ErrorActionPreference = "SilentlyContinue"
$candidatePaths = @(
  "$env:LOCALAPPDATA\Microsoft\OneDrive\OneDrive.exe",
  "$env:ProgramFiles\Microsoft OneDrive\OneDrive.exe",
  "$env:ProgramFiles(x86)\Microsoft OneDrive\OneDrive.exe"
)
$existingExe = $null
foreach ($p in $candidatePaths) { if (Test-Path -LiteralPath $p) { $existingExe = $p; break } }
$proc = Get-Process OneDrive -ErrorAction SilentlyContinue | Select-Object -First 1
$oneDriveFolder = Join-Path $env:USERPROFILE "OneDrive"
$folderExists = Test-Path -LiteralPath $oneDriveFolder
$running = [bool]$proc
$exeExists = [bool]$existingExe
$verdict = "degraded"
$confidence = 0.4
if ($running -and $exeExists -and $folderExists) {
  $verdict = "healthy"
  $confidence = 0.85
} elseif (($running -and $exeExists) -or ($running -and $folderExists)) {
  $verdict = "partial"
  $confidence = 0.6
}
[PSCustomObject]@{
  local_health_verdict = $verdict
  confidence = $confidence
  onedrive_running = $running
  onedrive_pid = if ($proc) { $proc.Id } else { $null }
  onedrive_executable = $existingExe
  onedrive_executable_exists = $exeExists
  onedrive_folder_path = $oneDriveFolder
  onedrive_folder_exists = $folderExists
} | ConvertTo-Json -Compress -Depth 6
"""
        ps = self._run_json_ps("onedrive.verify_local_sync_health", effective_host, script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="onedrive.verify_local_sync_health",
                summary="Failed to verify local OneDrive sync health over WinRM.",
                target_host=effective_host,
                details={"error": ps["error"]},
                evidence=[(ps.get("raw_response") or {}).get("stderr", ""), (ps.get("raw_response") or {}).get("stdout", "")],
                recommendations=["Re-run diagnostics and verify WinRM execution context."],
                raw_response=ps.get("raw_response"),
            )

        payload = ps["payload"]
        verdict = (payload.get("local_health_verdict") or "degraded").lower()
        summary = "Local OneDrive health appears healthy." if verdict == "healthy" else "Local OneDrive health is degraded."
        recommendations: List[str] = []
        if verdict != "healthy":
            recommendations.extend(
                [
                    "Run processing_changes_auto_fix for bounded remediation.",
                    "If still degraded, proceed with guided unlink/relink or escalation.",
                ]
            )
        else:
            recommendations.append("Ask the user to confirm end-user sync behavior.")

        evidence = [
            f"local_health_verdict={verdict}",
            f"onedrive_running={payload.get('onedrive_running')}",
            f"onedrive_folder_exists={payload.get('onedrive_folder_exists')}",
        ]
        return self._result(
            ok=True,
            action="onedrive.verify_local_sync_health",
            summary=summary,
            target_host=effective_host,
            details=payload,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=ps.get("raw_response"),
        )

    def processing_changes_auto_fix(self, target_host: str, close_apps_first: bool = True) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        effective_host = self._effective_target_host(target_host)
        if self.execution_mode == "mini_agent_file_queue":
            return self._run_via_mini_agent(
                adapter_action="onedrive.processing_changes_auto_fix",
                mini_action="processing_changes_auto_fix",
                target_host=effective_host,
                params={"close_apps_first": bool(close_apps_first)},
                mutating=True,
            )
        guard = self._guard("onedrive.processing_changes_auto_fix", effective_host, mutating=True)
        if guard:
            return guard

        steps_run: List[str] = []
        step_results: List[Dict[str, Any]] = []

        diagnostics = self.collect_onedrive_diagnostics(effective_host)
        steps_run.append("collect_local_sync_diagnostics")
        step_results.append({"step": "collect_local_sync_diagnostics", "ok": diagnostics.get("ok"), "summary": diagnostics.get("summary")})
        if not diagnostics.get("ok"):
            return self._result(
                ok=False,
                action="onedrive.processing_changes_auto_fix",
                summary="Auto-fix aborted because diagnostics could not be collected.",
                target_host=effective_host,
                details={
                    "steps_run": steps_run,
                    "steps_succeeded": [s["step"] for s in step_results if s.get("ok")],
                    "steps_failed": [s["step"] for s in step_results if not s.get("ok")],
                    "step_results": step_results,
                    "final_verdict": "not_resolved",
                },
                evidence=diagnostics.get("evidence", []),
                recommendations=diagnostics.get("recommendations", []),
                raw_response={"diagnostics": diagnostics},
            )

        close_result = None
        if close_apps_first:
            close_result = self.close_safe_locking_apps(effective_host)
            steps_run.append("close_safe_locking_apps")
            step_results.append({"step": "close_safe_locking_apps", "ok": close_result.get("ok"), "summary": close_result.get("summary")})

        cache_result = self.clear_office_cache(effective_host)
        steps_run.append("clear_office_cache")
        step_results.append({"step": "clear_office_cache", "ok": cache_result.get("ok"), "summary": cache_result.get("summary")})

        restart_result = self.restart_onedrive(effective_host)
        steps_run.append("restart_sync")
        step_results.append({"step": "restart_sync", "ok": restart_result.get("ok"), "summary": restart_result.get("summary")})

        verify_result = self.verify_onedrive_local_health(effective_host)
        steps_run.append("verify_local_sync_health")
        step_results.append({"step": "verify_local_sync_health", "ok": verify_result.get("ok"), "summary": verify_result.get("summary")})

        succeeded = [s["step"] for s in step_results if s.get("ok")]
        failed = [s["step"] for s in step_results if not s.get("ok")]

        verify_payload = (verify_result.get("details") or {}) if isinstance(verify_result.get("details"), dict) else {}
        verify_verdict = (verify_payload.get("local_health_verdict") or "").lower()
        restart_ok = bool(restart_result.get("ok"))

        final_verdict = "not_resolved"
        if verify_result.get("ok") and verify_verdict == "healthy" and restart_ok:
            final_verdict = "resolved"
        elif restart_ok and verify_result.get("ok"):
            final_verdict = "improved"
        elif restart_ok or cache_result.get("ok"):
            final_verdict = "needs_confirmation"

        recommendations: List[str] = []
        recommendations.extend(diagnostics.get("recommendations", []))
        if close_result:
            recommendations.extend(close_result.get("recommendations", []))
        recommendations.extend(cache_result.get("recommendations", []))
        recommendations.extend(restart_result.get("recommendations", []))
        recommendations.extend(verify_result.get("recommendations", []))
        recommendations = list(dict.fromkeys([r for r in recommendations if r]))

        summary = "Processing changes auto-fix completed."
        if final_verdict == "resolved":
            summary = "Processing changes auto-fix completed with a healthy local OneDrive state."
        elif final_verdict == "improved":
            summary = "Processing changes auto-fix completed and local health improved."
        elif final_verdict == "needs_confirmation":
            summary = "Processing changes auto-fix partially completed; user confirmation is required."
        else:
            summary = "Processing changes auto-fix completed but issue is not fully resolved."

        evidence: List[str] = []
        for item in step_results:
            evidence.append(f"{item['step']}={item.get('ok')}")

        details = {
            "close_apps_first": bool(close_apps_first),
            "steps_run": steps_run,
            "steps_succeeded": succeeded,
            "steps_failed": failed,
            "step_results": step_results,
            "final_verdict": final_verdict,
        }

        raw = {
            "diagnostics": diagnostics,
            "close_safe_locking_apps": close_result,
            "clear_office_cache": cache_result,
            "restart_sync": restart_result,
            "verify_local_sync_health": verify_result,
        }
        # Keep execution successful for nuanced verification unless endpoint execution itself failed.
        return self._result(
            ok=True,
            action="onedrive.processing_changes_auto_fix",
            summary=summary,
            target_host=effective_host,
            details=details,
            evidence=evidence,
            recommendations=recommendations,
            raw_response=raw,
        )


windows_endpoint_adapter = WindowsEndpointAdapter()
