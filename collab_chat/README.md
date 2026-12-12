# To Start OneDrive usecase Polling use below before test:

cd C:\CollabDemo\agent
python -m endpoint_mini_agent.mini_agent

# Stop the Onedrive Process in the server

Get-Process OneDrive | Stop-Process -Force
if (Get-Process OneDrive) { "Running" } else { "Stopped" }

# There will be auth flow initiated once the backend is triggered

in the log keep an eye there will be auth validation popped up

---

# 2 Slack usecases are implemented

1. Create New Slack Channel, Add Member
2. Add Member to existing Slack Channel

There is a auth check implemented that only "Slac Admin" AD members can request slack activities.. And "Slack Users" AD group membership is required to get added in any slack group.

Workspace creation etc. out of scope as there requires Admin API that comes with paid enterprise version in Slack.

---





# SFS Demo usecase could not be implemented
Because we do not have AAD DS (On Prem Active Directory). To create a mapping between Entra connected Bot and Local windows group, would require severe effort and complexity.

Prompt:

`I cannot access \\dev-windows-instance\Finance\Budget`

Expected:

- path is valid
- folder/share exists
- required groups: `Finance_Read` / `Finance_Modify`
- runtime check defaults to the current logged-in chatbot user from identity/session context (explicit target user/email/UPN can override)
- effective access is evaluated programmatically using share ACL + NTFS ACL + AD group membership
- AD validation is primary entitlement source in winrm mode (local-group fallback is disabled by default)
- if no user can be resolved, flow returns a precise missing-identity response
- failing case: resolved user is missing required AD entitlement group
- root cause: `missing_entitlement`
- next steps: raise IIQ access request for required group + remap share after approval (`net use Z: \\dev-windows-instance\Finance /persistent:yes`)


# SharePoint Demo usecase could not be implemented
Because we do not have Sharepoint License. No Free option available.

---

## Endpoint Mini Agent (Windows)

This mini agent runs on the Windows endpoint under the logged-in demo user session.
It executes only approved OneDrive and Microsoft Teams user-session remediation actions by reading command JSON files and writing result JSON files.

### Purpose

- Preserve backend orchestration in `collab_chat`
- Execute user-session-sensitive OneDrive and Microsoft Teams actions locally as the desktop user
- Avoid direct WinRM execution of desktop-client actions under service accounts

### Folder Layout

Create these folders on the endpoint:

- `C:\CollabDemo\commands`
- `C:\CollabDemo\results`
- `C:\CollabDemo\archive`
- `C:\CollabDemo\logs`
- `C:\CollabDemo\agent`

Copy the `endpoint_mini_agent` folder into `C:\CollabDemo\agent` so the
package entry point is `C:\CollabDemo\agent\endpoint_mini_agent\mini_agent.py`.

### Supported Actions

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

### Start Manually

From the Windows endpoint:

```bat
cd /d C:\CollabDemo\agent
py -3 -m endpoint_mini_agent.mini_agent
```

Or:

```bat
C:\CollabDemo\agent\endpoint_mini_agent\run_agent.bat
```

### Task Scheduler Setup

Create a task:

1. Trigger: **At log on** (demo user)
2. Security option: **Run only when user is logged on**
3. Action:
   - Program/script: `py`
   - Add arguments: `-3 -m endpoint_mini_agent.mini_agent`
4. Start in: `C:\CollabDemo\agent`

This is required so OneDrive and Microsoft Teams user-session actions run in
the logged-in user's desktop session.

### Command / Result Contract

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

### Troubleshooting

- If no result file appears:
  - Confirm task is running under the logged-in user
  - Check `C:\CollabDemo\logs\mini_agent.log`
  - Confirm folder ACLs for command/result/archive/log paths
- If action fails:
  - Read `details.error` from result JSON
  - Confirm the affected OneDrive or New Teams client is installed for the signed-in user

---

## Collaboration Support AI

Collaboration Support AI is an enterprise support copilot for collaboration tooling incidents. It combines a FastAPI chat service, deterministic action planning, integration adapters, and a Windows endpoint mini-agent to triage and remediate common issues across OneDrive, Microsoft Teams, Slack, Webex, SharePoint-style access requests, ServiceNow, Entra ID, and shared-file-service scenarios.

The project is designed for support automation POCs where the agent should explain its reasoning, check preconditions, route high-risk actions through guidance or approvals, and avoid arbitrary command execution.

### What It Does

- Diagnoses collaboration support requests through a chat API.
- Maps user intent to an action registry with deterministic preconditions and validation steps.
- Integrates with Microsoft Graph, Entra ID, Slack, Webex, ServiceNow, and Windows/WinRM adapters.
- Supports OneDrive and Microsoft Teams user-session remediation through a local Windows mini-agent file queue.
- Provides mock-first SFS/shared-folder diagnostics with optional WinRM-backed checks.
- Keeps sensitive environment values in local `.env*` overlays that are excluded from Git.

### Repository Layout

```text
.
|-- collab_chat/              # FastAPI app, planner, tools, integrations, tests
|   |-- action_registry/      # JSON action definitions and registry loader
|   |-- auth/                 # OneDrive device-code auth helper
|   |-- deployment/           # Dockerfile and Cloud Build/Run config
|   |-- integrations/         # Graph, Entra, Slack, Webex, ServiceNow, SFS, WinRM
|   |-- knowledge/            # Product and SFS knowledge fixtures
|   |-- planner/              # Action selection and reasoning composition
|   |-- tools/                # Copilot tool implementations
|   `-- tests/                # Pytest suite
|-- endpoint_mini_agent/      # Windows desktop-session mini-agent for OneDrive/Teams actions
|-- docs/                     # Public setup notes
`-- collab_chat/README.md     # Canonical backend and endpoint documentation
```

### Prerequisites

- Python 3.11 recommended
- Google Cloud credentials for Vertex AI / Cloud Run paths
- Optional integration credentials for Microsoft Graph, Slack, Webex, ServiceNow, and WinRM demos

### Local Setup

```bash
cd collab_chat
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create local environment overlays as needed. These files are intentionally ignored by Git:

```text
collab_chat/.env
collab_chat/.env.onedrive
collab_chat/.env.entra
collab_chat/.env.slack
collab_chat/.env.webex
collab_chat/.env.servicenow
collab_chat/.env.sfs
```

Run the API:

```bash
cd ..
bash collab_chat/scripts/run_local.sh
```

The local launcher starts on port 8443 with in-memory sessions and skips the
interactive OneDrive device login. For a live OneDrive demo, opt in explicitly:

```bash
ONEDRIVE_AUTO_LOGIN_ON_START=true bash collab_chat/scripts/run_local.sh
```

Health checks:

```bash
curl http://localhost:8443/health
curl http://localhost:8443/api/sfs/health
```

### Tests

```bash
cd collab_chat
ONEDRIVE_AUTO_LOGIN_ON_START=false pytest
```

### Endpoint Mini-Agent

The Windows endpoint mini-agent runs under the logged-in desktop user and executes only approved OneDrive and Microsoft Teams remediation commands from a file queue. It does not accept arbitrary shell input.

See the **Endpoint Mini Agent (Windows)** section above for setup and command/result contracts.

### Microsoft Teams Performance Demo

The existing chat interface supports Microsoft Teams performance requests,
including:

- "My Teams is very slow."
- "Microsoft Teams keeps freezing."
- "Teams is hanging."
- "Teams keeps crashing."
- "Can you fix Microsoft Teams on my laptop?"

The governed flow is:

```text
identity/session bootstrap -> Entra registered device discovery -> Teams SOP
-> dynamic plan -> registry selection -> preconditions -> execution -> verification
```

Diagnostics run first. Cache cleanup is offered only with explicit approval and
removes contents only from Microsoft's documented New Teams cache subtree:

```text
%USERPROFILE%\AppData\Local\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams
```

After cleanup, the agent asks whether Teams now performs normally. Reinstall is
not automatic. To reach that second stage, reply that Teams is still slow or
freezing; the agent then performs a fresh precondition check and asks for a
separate approval before using TeamsBootstrapper.

Endpoint prerequisites:

- Windows endpoint appears in the caller's Entra registered-device/`allowed_hosts` context.
- WinRM can reach the configured mini-agent command/result folders.
- The endpoint mini-agent is running as the logged-in user for diagnostics,
  cache cleanup, and health verification.
- `ENDPOINT_ENABLE_WRITE_ACTIONS=true` is required for cache cleanup and reinstall.
- Reinstall additionally requires administrative WinRM, outbound access to the
  configured Microsoft bootstrapper source, and `TEAMS_REINSTALL_ENABLED=true`.

Use this staged configuration for the first live test:

1. Diagnostics only:

   ```text
   ENDPOINT_MODE=winrm
   ENDPOINT_EXECUTION_MODE=mini_agent_file_queue
   ENDPOINT_ENABLE_WRITE_ACTIONS=false
   TEAMS_REINSTALL_ENABLED=false
   ```

2. After diagnostics are proven, set `ENDPOINT_ENABLE_WRITE_ACTIONS=true` while
   keeping `TEAMS_REINSTALL_ENABLED=false` to test the separately approved cache
   cleanup.
3. Only after cache remediation is proven should you manually set
   `TEAMS_REINSTALL_ENABLED=true` for the separately approved admin-WinRM
   reinstall stage.

Teams actions never use `ENDPOINT_WINRM_HOST` as authorization by itself. The
selected host must match the caller's registered Entra device/`allowed_hosts`
context. The configured-host fallback remains available only to the pre-existing
OneDrive demo flow.

Copy the non-secret settings from `collab_chat/.env.example` into an untracked
local environment file and provide the existing endpoint credentials through
your normal secret mechanism. The default bootstrapper source is Microsoft's
official download redirect; the adapter accepts only approved Microsoft-owned
HTTPS hosts and verifies the downloaded Authenticode signature before execution.

To test cache remediation safely, keep reinstall disabled, start the mini-agent
in the affected desktop session, send a Teams performance prompt in chat, review
the diagnostics, enable endpoint write actions, and approve only the cache
action. Unit tests mock all process, PowerShell, WinRM, download, uninstall, and
install activity; they do not modify a real Teams installation.

### Deployment

Container and Cloud Run configuration lives in [collab_chat/deployment/](deployment/).

```bash
gcloud builds submit --config deployment/cloudrun.yaml
```

### Safety Notes

- Do not commit `.env*` files, access tokens, client secrets, WinRM passwords, or lab transcripts.
- High-risk or user-session-sensitive actions should remain approval-gated or delegated to the mini-agent.
- The action registry is intentionally explicit so integrations cannot execute arbitrary commands from chat input.
