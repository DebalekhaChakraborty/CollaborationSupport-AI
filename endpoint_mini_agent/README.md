# Endpoint Mini Agent (Windows)

This mini agent runs on the Windows endpoint under the logged-in demo user session.
It executes only approved OneDrive and Microsoft Teams user-session remediation actions by reading command JSON files and writing result JSON files.

## Purpose

- Preserve backend orchestration in `collab_chat`
- Execute user-session-sensitive OneDrive and Microsoft Teams actions locally as the desktop user
- Avoid direct WinRM execution of desktop-client actions under service accounts

## Folder Layout

Create these folders on the endpoint:

- `C:\CollabDemo\commands`
- `C:\CollabDemo\results`
- `C:\CollabDemo\archive`
- `C:\CollabDemo\logs`
- `C:\CollabDemo\agent`

Copy this folder (`endpoint_mini_agent`) into `C:\CollabDemo\agent`.

## Supported Actions

- `collect_onedrive_diagnostics`
- `restart_onedrive`
- `clear_office_cache`
- `close_safe_locking_apps`
- `verify_onedrive_local_health`
- `processing_changes_auto_fix`
- `collect_teams_diagnostics`
- `clear_teams_cache`
- `verify_teams_local_health`

No arbitrary shell or PowerShell input is accepted.

Microsoft Teams reinstall is intentionally not a mini-agent handler because the
logged-in agent is not assumed to be elevated. The backend routes the separately
approved `teams.reinstall_client` action through the existing governed admin
WinRM adapter.

## Start Manually

From the Windows endpoint:

```bat
cd C:\CollabDemo\agent
python mini_agent.py
```

Or:

```bat
run_agent.bat
```

## Task Scheduler Setup

Create a task:

1. Trigger: **At log on** (demo user)
2. Security option: **Run only when user is logged on**
3. Action:
   - Program/script: `python`
   - Add arguments: `C:\CollabDemo\agent\mini_agent.py`
4. Start in: `C:\CollabDemo\agent`

This is required so OneDrive actions run in the user desktop session.

## Command / Result Contract

Command file (example):

```json
{
  "command_id": "cmd-20260318-001",
  "action": "processing_changes_auto_fix",
  "requested_by": "collab_chat",
  "timestamp": "2026-03-18T20:00:00Z",
  "params": {
    "close_apps_first": true
  }
}
```

Result file (example):

```json
{
  "command_id": "cmd-20260318-001",
  "ok": true,
  "action": "processing_changes_auto_fix",
  "summary": "OneDrive auto-fix completed with healthy local sync state.",
  "final_verdict": "resolved",
  "steps_run": [],
  "steps_succeeded": [],
  "steps_failed": [],
  "evidence": {},
  "details": {},
  "recommendations": [],
  "timestamp": "2026-03-18T20:01:12Z"
}
```

## Troubleshooting

- If no result file appears:
  - Confirm task is running under the logged-in user
  - Check `C:\CollabDemo\logs\mini_agent.log`
  - Confirm folder ACLs for command/result/archive/log paths
- If action fails:
  - Read `details.error` from result JSON
  - Confirm the affected OneDrive or New Teams client is installed for the signed-in user
