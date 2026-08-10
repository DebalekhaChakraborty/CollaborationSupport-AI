from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Optional

from endpoint_mini_agent.models import MiniAgentCommand, MiniAgentResult


TEAMS_CACHE_RELATIVE_PATH = r"AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams"
TEAMS_PROCESS_ALLOWLIST = ("ms-teams", "msteams", "teams")


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
    return None


def _run_powershell_json(script: str, timeout_sec: int = 60) -> Dict[str, Any]:
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        script,
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception as exc:
        return {
            "ok": False,
            "payload": None,
            "error": f"PowerShell execution error: {exc}",
            "stderr": "",
            "stdout": "",
            "returncode": None,
        }

    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    payload = _extract_json(stdout)
    if completed.returncode != 0:
        return {
            "ok": False,
            "payload": payload,
            "error": stderr.strip() or stdout.strip() or f"PowerShell failed with exit code {completed.returncode}.",
            "stderr": stderr,
            "stdout": stdout,
            "returncode": completed.returncode,
        }
    if payload is None:
        return {
            "ok": False,
            "payload": None,
            "error": "PowerShell did not return valid JSON output.",
            "stderr": stderr,
            "stdout": stdout,
            "returncode": completed.returncode,
        }
    return {
        "ok": True,
        "payload": payload,
        "error": None,
        "stderr": stderr,
        "stdout": stdout,
        "returncode": completed.returncode,
    }


def _error_result(command: MiniAgentCommand, summary: str, error: str, recommendations: Optional[List[str]] = None) -> Dict[str, Any]:
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=False,
        action=command.action,
        summary=summary,
        final_verdict="not_resolved",
        details={"error": error},
        recommendations=recommendations or [],
    )
    return result.to_dict()


def _sanitize_allowed_processes(raw_values: Any) -> List[str]:
    if not isinstance(raw_values, list):
        raw_values = []
    sanitized: List[str] = []
    for value in raw_values:
        candidate = str(value or "").strip().upper()
        if not candidate:
            continue
        if re.fullmatch(r"[A-Z0-9_.-]+", candidate):
            sanitized.append(candidate)
    deduped = list(dict.fromkeys(sanitized))
    if deduped:
        return deduped
    env_raw = os.environ.get("ENDPOINT_ALLOWED_APP_CLOSE_LIST", "WINWORD,EXCEL,POWERPNT,Acrobat")
    fallback = [item.strip().upper() for item in env_raw.split(",") if item.strip()]
    return list(dict.fromkeys(fallback)) or ["WINWORD", "EXCEL", "POWERPNT", "ACROBAT"]


def handle_collect_onedrive_diagnostics(command: MiniAgentCommand) -> Dict[str, Any]:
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
    ps = _run_powershell_json(script, timeout_sec=45)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to collect OneDrive diagnostics in user session.",
            error=str(ps.get("error")),
            recommendations=["Verify that the mini agent is running under the logged-in user session."],
        )
    payload = ps.get("payload") or {}
    recommendations: List[str] = []
    if not payload.get("onedrive_running"):
        recommendations.append("OneDrive process is not running. Consider restart_onedrive.")
    if payload.get("c_drive_free_gb") is not None and float(payload.get("c_drive_free_gb", 0)) < 2:
        recommendations.append("Low free disk space detected on C:. Clear space and retry sync.")
    if not payload.get("onedrive_folder_exists"):
        recommendations.append("OneDrive folder not found in user profile; verify OneDrive client setup.")
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary="Collected local OneDrive diagnostics successfully.",
        final_verdict="diagnosed",
        details=payload,
        evidence={
            "onedrive_running": payload.get("onedrive_running"),
            "office_cache_exists": payload.get("office_cache_exists"),
            "c_drive_free_gb": payload.get("c_drive_free_gb"),
        },
        recommendations=recommendations,
    )
    return result.to_dict()


def handle_restart_onedrive(command: MiniAgentCommand) -> Dict[str, Any]:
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
    ps = _run_powershell_json(script, timeout_sec=60)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to execute OneDrive restart/reset in user session.",
            error=str(ps.get("error")),
            recommendations=["Check user-session access and local OneDrive installation."],
        )
    payload = ps.get("payload") or {}
    action_success = bool(payload.get("action_success"))
    running_after = bool(payload.get("onedrive_running_after"))
    summary = "OneDrive reset/restart completed."
    verdict = "needs_confirmation"
    recommendations: List[str] = []
    if not action_success:
        summary = "OneDrive restart failed."
        verdict = "not_resolved"
        recommendations.append("Validate OneDrive installation path and retry.")
    elif not running_after:
        summary = "OneDrive restart executed but process is not running after relaunch."
        verdict = "improved"
        recommendations.append("Launch OneDrive interactively and verify account sign-in state.")
    else:
        recommendations.append("Confirm whether sync moved past Processing Changes.")
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=action_success,
        action=command.action,
        summary=summary,
        final_verdict=verdict,
        details=payload,
        evidence={
            "before_process_count": payload.get("before_process_count"),
            "onedrive_running_after": payload.get("onedrive_running_after"),
            "error_code": payload.get("error_code"),
        },
        recommendations=recommendations,
    )
    return result.to_dict()


def handle_clear_office_cache(command: MiniAgentCommand) -> Dict[str, Any]:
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
    ps = _run_powershell_json(script, timeout_sec=60)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to clear Office cache in user session.",
            error=str(ps.get("error")),
            recommendations=["Validate user profile cache path permissions and retry."],
        )
    payload = ps.get("payload") or {}
    action_success = bool(payload.get("action_success"))
    cache_exists = bool(payload.get("cache_path_exists"))
    summary = "Office upload cache cleanup completed."
    verdict = "improved"
    if not cache_exists:
        summary = "Office upload cache path was not found; no cleanup needed."
        verdict = "diagnosed"
    elif not action_success:
        summary = "Office upload cache cleanup failed."
        verdict = "not_resolved"
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=action_success,
        action=command.action,
        summary=summary,
        final_verdict=verdict,
        details=payload,
        evidence={
            "cache_path_exists": payload.get("cache_path_exists"),
            "items_before": payload.get("items_before"),
            "items_after": payload.get("items_after"),
        },
        recommendations=["Retry sync and confirm whether Processing Changes improves."],
    )
    return result.to_dict()


def handle_close_safe_locking_apps(command: MiniAgentCommand) -> Dict[str, Any]:
    allowed = _sanitize_allowed_processes(command.params.get("allowed_processes"))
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
    ps = _run_powershell_json(script, timeout_sec=45)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to close safe locking apps in user session.",
            error=str(ps.get("error")),
            recommendations=["Retry with default allowlist and verify endpoint process permissions."],
        )
    payload = ps.get("payload") or {}
    closed_count = int(payload.get("closed_count") or 0)
    summary = "No allowlisted locking apps were running."
    if closed_count > 0:
        summary = f"Closed {closed_count} allowlisted locking app instance(s)."
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary=summary,
        final_verdict="improved" if closed_count > 0 else "diagnosed",
        details=payload,
        evidence={
            "allowed_processes": payload.get("allowed_processes"),
            "found_processes": payload.get("found_processes"),
            "closed_count": closed_count,
        },
        recommendations=["Retry sync and validate whether file-lock errors are cleared."],
    )
    return result.to_dict()


def handle_verify_onedrive_local_health(command: MiniAgentCommand) -> Dict[str, Any]:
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
    ps = _run_powershell_json(script, timeout_sec=45)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to verify local OneDrive health in user session.",
            error=str(ps.get("error")),
            recommendations=["Collect diagnostics and verify OneDrive user session state."],
        )
    payload = ps.get("payload") or {}
    verdict = (payload.get("local_health_verdict") or "degraded").lower()
    summary = "Local OneDrive health appears healthy." if verdict == "healthy" else "Local OneDrive health is degraded."
    recommendations = ["Confirm end-user sync behavior after this health check."]
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary=summary,
        final_verdict="resolved" if verdict == "healthy" else ("improved" if verdict == "partial" else "not_resolved"),
        details=payload,
        evidence={
            "local_health_verdict": verdict,
            "onedrive_running": payload.get("onedrive_running"),
            "onedrive_folder_exists": payload.get("onedrive_folder_exists"),
        },
        recommendations=recommendations,
    )
    return result.to_dict()


def handle_processing_changes_auto_fix(command: MiniAgentCommand) -> Dict[str, Any]:
    close_apps_first = bool(command.params.get("close_apps_first", True))

    steps_run: List[str] = []
    step_results: List[Dict[str, Any]] = []
    recommendations: List[str] = []

    diag_cmd = MiniAgentCommand(
        command_id=command.command_id,
        action="collect_onedrive_diagnostics",
        requested_by=command.requested_by,
        timestamp=command.timestamp,
        params={},
    )
    diagnostics = handle_collect_onedrive_diagnostics(diag_cmd)
    steps_run.append("collect_local_sync_diagnostics")
    step_results.append({"step": "collect_local_sync_diagnostics", "ok": bool(diagnostics.get("ok")), "summary": diagnostics.get("summary")})
    recommendations.extend(diagnostics.get("recommendations") or [])

    if not diagnostics.get("ok"):
        failed = [s["step"] for s in step_results if not s.get("ok")]
        result = MiniAgentResult(
            command_id=command.command_id,
            ok=False,
            action=command.action,
            summary="Auto-fix aborted because diagnostics could not be collected.",
            final_verdict="not_resolved",
            steps_run=steps_run,
            steps_succeeded=[],
            steps_failed=failed,
            evidence={"diagnostics_error": (diagnostics.get("details") or {}).get("error")},
            details={
                "close_apps_first": close_apps_first,
                "steps_run": steps_run,
                "steps_succeeded": [],
                "steps_failed": failed,
                "step_results": step_results,
                "final_verdict": "not_resolved",
            },
            recommendations=recommendations or ["Collect diagnostics manually and escalate with logs."],
        )
        return result.to_dict()

    close_result: Optional[Dict[str, Any]] = None

    if close_apps_first:
        close_cmd = MiniAgentCommand(
            command_id=command.command_id,
            action="close_safe_locking_apps",
            requested_by=command.requested_by,
            timestamp=command.timestamp,
            params={"allowed_processes": command.params.get("allowed_processes", [])},
        )
        close_result = handle_close_safe_locking_apps(close_cmd)
        steps_run.append("close_safe_locking_apps")
        step_results.append({"step": "close_safe_locking_apps", "ok": bool(close_result.get("ok")), "summary": close_result.get("summary")})
        recommendations.extend(close_result.get("recommendations") or [])

    cache_cmd = MiniAgentCommand(
        command_id=command.command_id,
        action="clear_office_cache",
        requested_by=command.requested_by,
        timestamp=command.timestamp,
        params={},
    )
    cache_result = handle_clear_office_cache(cache_cmd)
    steps_run.append("clear_office_cache")
    step_results.append({"step": "clear_office_cache", "ok": bool(cache_result.get("ok")), "summary": cache_result.get("summary")})
    recommendations.extend(cache_result.get("recommendations") or [])

    restart_cmd = MiniAgentCommand(
        command_id=command.command_id,
        action="restart_onedrive",
        requested_by=command.requested_by,
        timestamp=command.timestamp,
        params={},
    )
    restart_result = handle_restart_onedrive(restart_cmd)
    steps_run.append("restart_sync")
    step_results.append({"step": "restart_sync", "ok": bool(restart_result.get("ok")), "summary": restart_result.get("summary")})
    recommendations.extend(restart_result.get("recommendations") or [])

    verify_cmd = MiniAgentCommand(
        command_id=command.command_id,
        action="verify_onedrive_local_health",
        requested_by=command.requested_by,
        timestamp=command.timestamp,
        params={},
    )
    verify_result = handle_verify_onedrive_local_health(verify_cmd)
    steps_run.append("verify_local_sync_health")
    step_results.append({"step": "verify_local_sync_health", "ok": bool(verify_result.get("ok")), "summary": verify_result.get("summary")})
    recommendations.extend(verify_result.get("recommendations") or [])

    succeeded = [s["step"] for s in step_results if s.get("ok")]
    failed = [s["step"] for s in step_results if not s.get("ok")]

    verify_details = verify_result.get("details") or {}
    verify_verdict = str(verify_details.get("local_health_verdict") or "").lower()
    restart_ok = bool(restart_result.get("ok"))

    final_verdict = "not_resolved"
    if bool(verify_result.get("ok")) and verify_verdict == "healthy" and restart_ok:
        final_verdict = "resolved"
    elif restart_ok and bool(verify_result.get("ok")):
        final_verdict = "improved"
    elif restart_ok or bool(cache_result.get("ok")):
        final_verdict = "needs_confirmation"

    summary = "Processing changes auto-fix completed."
    if final_verdict == "resolved":
        summary = "OneDrive auto-fix completed with healthy local sync state."
    elif final_verdict == "improved":
        summary = "OneDrive auto-fix completed and local health improved."
    elif final_verdict == "needs_confirmation":
        summary = "OneDrive auto-fix partially completed; user confirmation required."
    else:
        summary = "OneDrive auto-fix completed but issue is not fully resolved."

    evidence = {
        "closed_processes": ((close_result or {}).get("details") or {}).get("closed_instances", []),
        "cache_items_before": (cache_result.get("details") or {}).get("items_before"),
        "cache_items_after": (cache_result.get("details") or {}).get("items_after"),
        "onedrive_running_after": (restart_result.get("details") or {}).get("onedrive_running_after"),
    }
    result = MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary=summary,
        final_verdict=final_verdict,
        steps_run=steps_run,
        steps_succeeded=succeeded,
        steps_failed=failed,
        evidence=evidence,
        details={
            "close_apps_first": close_apps_first,
            "steps_run": steps_run,
            "steps_succeeded": succeeded,
            "steps_failed": failed,
            "step_results": step_results,
            "final_verdict": final_verdict,
        },
        recommendations=list(dict.fromkeys([str(item) for item in recommendations if str(item).strip()])),
    )
    return result.to_dict()


def handle_collect_teams_diagnostics(command: MiniAgentCommand) -> Dict[str, Any]:
    script = r"""
$ErrorActionPreference = "SilentlyContinue"
$package = Get-AppxPackage -Name MSTeams -ErrorAction SilentlyContinue | Select-Object -First 1
$teamsProcesses = @(Get-Process -Name 'ms-teams','msteams','teams' -ErrorAction SilentlyContinue)
$processNames = @($teamsProcesses | Select-Object -ExpandProperty ProcessName -Unique)
$cachePath = Join-Path $env:USERPROFILE 'AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams'
$cacheExists = Test-Path -LiteralPath $cachePath
$cacheItemCount = 0
if ($cacheExists) {
  $cacheItemCount = @(Get-ChildItem -LiteralPath $cachePath -Force -Recurse -ErrorAction SilentlyContinue).Count
}
$classicPath = Join-Path $env:LOCALAPPDATA 'Microsoft\Teams\current\Teams.exe'
$classicExists = Test-Path -LiteralPath $classicPath
$classicVersion = $null
if ($classicExists) {
  $classicVersion = (Get-Item -LiteralPath $classicPath -ErrorAction SilentlyContinue).VersionInfo.FileVersion
}
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction SilentlyContinue
[PSCustomObject]@{
  action_success = $true
  error_code = $null
  error_message = $null
  new_teams_package_present = [bool]$package
  new_teams_package_name = if ($package) { $package.Name } else { $null }
  new_teams_package_version = if ($package) { [string]$package.Version } else { $null }
  classic_teams_present = [bool]$classicExists
  classic_teams_version = $classicVersion
  teams_running = [bool]($teamsProcesses.Count -gt 0)
  teams_process_count = [int]$teamsProcesses.Count
  teams_process_names = $processNames
  cache_path = $cachePath
  cache_path_exists = [bool]$cacheExists
  cache_item_count = [int]$cacheItemCount
  c_drive_free_gb = if ($disk) { [Math]::Round($disk.FreeSpace / 1GB, 2) } else { $null }
  c_drive_total_gb = if ($disk) { [Math]::Round($disk.Size / 1GB, 2) } else { $null }
} | ConvertTo-Json -Compress -Depth 6
"""
    ps = _run_powershell_json(script, timeout_sec=45)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to collect Microsoft Teams diagnostics in the user session.",
            error=str(ps.get("error")),
            recommendations=["Verify that the mini-agent is running under the logged-in user session."],
        )

    payload = ps.get("payload") or {}
    recommendations: List[str] = []
    if not payload.get("new_teams_package_present"):
        recommendations.append("The New Teams MSTeams package was not found; reinstall may be required after approval.")
    elif not payload.get("teams_running"):
        recommendations.append("New Teams is installed but not running; verify launch behavior.")
    if payload.get("c_drive_free_gb") is not None and float(payload.get("c_drive_free_gb", 0)) < 2:
        recommendations.append("Low free disk space was detected on C:; free space before remediation.")
    if payload.get("cache_path_exists") and int(payload.get("cache_item_count") or 0) > 0:
        recommendations.append("The New Teams cache contains local items and is a candidate for approved cleanup.")

    return MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary="Collected Microsoft Teams client diagnostics successfully.",
        final_verdict="diagnosed",
        details=payload,
        evidence={
            "new_teams_package_present": payload.get("new_teams_package_present"),
            "new_teams_package_version": payload.get("new_teams_package_version"),
            "teams_running": payload.get("teams_running"),
            "cache_path_exists": payload.get("cache_path_exists"),
            "cache_item_count": payload.get("cache_item_count"),
            "c_drive_free_gb": payload.get("c_drive_free_gb"),
        },
        recommendations=recommendations,
    ).to_dict()


def handle_clear_teams_cache(command: MiniAgentCommand) -> Dict[str, Any]:
    script = r"""
$ErrorActionPreference = "SilentlyContinue"
$cachePath = Join-Path $env:USERPROFILE 'AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams'
$packageRoot = Join-Path $env:USERPROFILE 'AppData\Local\Packages\MSTeams_8wekyb3d8bbwe'
$pathApproved = $cachePath.StartsWith(($packageRoot + '\'), [System.StringComparison]::OrdinalIgnoreCase)
$cacheExists = Test-Path -LiteralPath $cachePath
$beforeProcesses = @(Get-Process -Name 'ms-teams','msteams','teams' -ErrorAction SilentlyContinue)
$teamsRunningBefore = [bool]($beforeProcesses.Count -gt 0)
$stoppedCount = 0
foreach ($proc in $beforeProcesses) {
  try {
    Stop-Process -Id $proc.Id -Force -ErrorAction Stop
    $stoppedCount++
  } catch {
  }
}
if ($beforeProcesses.Count -gt 0) { Start-Sleep -Seconds 2 }

$itemsBefore = 0
$itemsAfter = 0
$removedItems = 0
$actionSuccess = $false
$errorCode = $null
$errorMessage = $null
if (-not $pathApproved) {
  $errorCode = 'teams_cache_path_not_approved'
  $errorMessage = 'Resolved cache path is outside the approved New Teams cache subtree.'
} elseif (-not $cacheExists) {
  $actionSuccess = $true
  $errorCode = 'teams_cache_path_not_found'
} else {
  $itemsBefore = @(Get-ChildItem -LiteralPath $cachePath -Force -Recurse -ErrorAction SilentlyContinue).Count
  try {
    Get-ChildItem -LiteralPath $cachePath -Force -ErrorAction Stop | Remove-Item -Recurse -Force -ErrorAction Stop
    $itemsAfter = @(Get-ChildItem -LiteralPath $cachePath -Force -Recurse -ErrorAction SilentlyContinue).Count
    $removedItems = [Math]::Max(0, $itemsBefore - $itemsAfter)
    $actionSuccess = [bool]($itemsAfter -eq 0)
    if (-not $actionSuccess) {
      $errorCode = 'teams_cache_cleanup_incomplete'
      $errorMessage = 'One or more cache items remained after cleanup.'
    }
  } catch {
    $errorCode = 'teams_cache_cleanup_failed'
    $errorMessage = $_.Exception.Message
  }
}

$package = Get-AppxPackage -Name MSTeams -ErrorAction SilentlyContinue | Select-Object -First 1
$relaunchAttempted = $false
$relaunchError = $null
if ($package) {
  try {
    Start-Process 'ms-teams:' -ErrorAction Stop | Out-Null
    $relaunchAttempted = $true
    Start-Sleep -Seconds 5
  } catch {
    $relaunchAttempted = $true
    $relaunchError = $_.Exception.Message
  }
}
$afterProcesses = @(Get-Process -Name 'ms-teams','msteams','teams' -ErrorAction SilentlyContinue)
[PSCustomObject]@{
  action_success = [bool]$actionSuccess
  teams_running_before = [bool]$teamsRunningBefore
  teams_running_after = [bool]($afterProcesses.Count -gt 0)
  stopped_process_count = [int]$stoppedCount
  allowed_processes = @('ms-teams','msteams','teams')
  cache_path = $cachePath
  cache_path_exists = [bool]$cacheExists
  cache_path_approved = [bool]$pathApproved
  items_before = [int]$itemsBefore
  items_after = [int]$itemsAfter
  removed_items = [int]$removedItems
  relaunch_attempted = [bool]$relaunchAttempted
  relaunch_error = $relaunchError
  error_code = $errorCode
  error_message = $errorMessage
} | ConvertTo-Json -Compress -Depth 6
"""
    ps = _run_powershell_json(script, timeout_sec=75)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to clear the Microsoft Teams cache in the user session.",
            error=str(ps.get("error")),
            recommendations=["Verify mini-agent user-session access and retry after explicit approval."],
        )

    payload = ps.get("payload") or {}
    action_success = bool(payload.get("action_success"))
    cache_exists = bool(payload.get("cache_path_exists"))
    if not action_success:
        summary = "Microsoft Teams cache cleanup failed."
        verdict = "not_resolved"
    elif not cache_exists:
        summary = "The approved New Teams cache path was not present; no files were removed."
        verdict = "diagnosed"
    else:
        summary = "The approved Microsoft Teams cache subtree was cleared and Teams relaunch was attempted."
        verdict = "needs_confirmation"

    return MiniAgentResult(
        command_id=command.command_id,
        ok=action_success,
        action=command.action,
        summary=summary,
        final_verdict=verdict,
        details=payload,
        evidence={
            "teams_running_before": payload.get("teams_running_before"),
            "teams_running_after": payload.get("teams_running_after"),
            "cache_path_exists": payload.get("cache_path_exists"),
            "items_before": payload.get("items_before"),
            "items_after": payload.get("items_after"),
            "removed_items": payload.get("removed_items"),
        },
        recommendations=["Ask the user whether Microsoft Teams now performs normally before considering reinstall."],
    ).to_dict()


def handle_verify_teams_local_health(command: MiniAgentCommand) -> Dict[str, Any]:
    script = r"""
$ErrorActionPreference = "SilentlyContinue"
$package = Get-AppxPackage -Name MSTeams -ErrorAction SilentlyContinue | Select-Object -First 1
$teamsProcesses = @(Get-Process -Name 'ms-teams','msteams','teams' -ErrorAction SilentlyContinue)
$cachePath = Join-Path $env:USERPROFILE 'AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams'
$cacheExists = Test-Path -LiteralPath $cachePath
$cacheItemCount = 0
if ($cacheExists) {
  $cacheItemCount = @(Get-ChildItem -LiteralPath $cachePath -Force -Recurse -ErrorAction SilentlyContinue).Count
}
$packagePresent = [bool]$package
$running = [bool]($teamsProcesses.Count -gt 0)
$verdict = 'unhealthy'
$confidence = 0.8
if ($packagePresent -and $running) {
  $verdict = 'healthy'
  $confidence = 0.9
} elseif ($packagePresent) {
  $verdict = 'partial'
  $confidence = 0.7
}
[PSCustomObject]@{
  action_success = $true
  error_code = $null
  error_message = $null
  teams_health_verdict = $verdict
  confidence = $confidence
  new_teams_package_present = $packagePresent
  new_teams_package_name = if ($package) { $package.Name } else { $null }
  new_teams_package_version = if ($package) { [string]$package.Version } else { $null }
  teams_running = $running
  teams_process_count = [int]$teamsProcesses.Count
  teams_launchable = $packagePresent
  cache_path = $cachePath
  cache_path_exists = [bool]$cacheExists
  cache_item_count = [int]$cacheItemCount
} | ConvertTo-Json -Compress -Depth 6
"""
    ps = _run_powershell_json(script, timeout_sec=45)
    if not ps.get("ok"):
        return _error_result(
            command,
            summary="Failed to verify Microsoft Teams health in the user session.",
            error=str(ps.get("error")),
            recommendations=["Verify mini-agent user-session access and collect endpoint diagnostics."],
        )

    payload = ps.get("payload") or {}
    verdict = str(payload.get("teams_health_verdict") or "unhealthy").lower()
    summary = "Microsoft Teams client health appears healthy."
    if verdict == "partial":
        summary = "Microsoft Teams is installed but is not currently running."
    elif verdict != "healthy":
        summary = "Microsoft Teams client health is unhealthy."

    return MiniAgentResult(
        command_id=command.command_id,
        ok=True,
        action=command.action,
        summary=summary,
        final_verdict="needs_confirmation" if verdict == "healthy" else ("improved" if verdict == "partial" else "not_resolved"),
        details=payload,
        evidence={
            "teams_health_verdict": verdict,
            "new_teams_package_present": payload.get("new_teams_package_present"),
            "new_teams_package_version": payload.get("new_teams_package_version"),
            "teams_running": payload.get("teams_running"),
            "teams_launchable": payload.get("teams_launchable"),
            "cache_item_count": payload.get("cache_item_count"),
        },
        recommendations=["Ask the user to launch and use Teams, then confirm whether performance is normal."],
    ).to_dict()


HANDLERS: Dict[str, Callable[[MiniAgentCommand], Dict[str, Any]]] = {
    "collect_onedrive_diagnostics": handle_collect_onedrive_diagnostics,
    "restart_onedrive": handle_restart_onedrive,
    "clear_office_cache": handle_clear_office_cache,
    "close_safe_locking_apps": handle_close_safe_locking_apps,
    "verify_onedrive_local_health": handle_verify_onedrive_local_health,
    "processing_changes_auto_fix": handle_processing_changes_auto_fix,
    "collect_teams_diagnostics": handle_collect_teams_diagnostics,
    "clear_teams_cache": handle_clear_teams_cache,
    "verify_teams_local_health": handle_verify_teams_local_health,
}


def dispatch_command(command: MiniAgentCommand) -> Dict[str, Any]:
    handler = HANDLERS.get(command.action)
    if not handler:
        return _error_result(
            command,
            summary=f"Action '{command.action}' is not allowed by mini-agent policy.",
            error="action_not_allowed",
            recommendations=["Use one of the predefined OneDrive or Microsoft Teams mini-agent actions."],
        )
    try:
        return handler(command)
    except Exception as exc:
        return _error_result(
            command,
            summary=f"Unhandled mini-agent execution error for action '{command.action}'.",
            error=str(exc),
            recommendations=["Check mini-agent logs and retry command."],
        )
