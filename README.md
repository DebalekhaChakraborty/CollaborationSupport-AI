# Collaboration Support AI

Collaboration Support AI is an enterprise support copilot for collaboration tooling incidents. It combines a FastAPI chat service, deterministic action planning, integration adapters, and a Windows endpoint mini-agent to triage and remediate common issues across OneDrive, Microsoft Teams, Slack, Webex, SharePoint-style access requests, ServiceNow, Entra ID, and shared-file-service scenarios.

The project is designed for support automation POCs where the agent should explain its reasoning, check preconditions, route high-risk actions through guidance or approvals, and avoid arbitrary command execution.

## What It Does

- Diagnoses collaboration support requests through a chat API.
- Maps user intent to an action registry with deterministic preconditions and validation steps.
- Integrates with Microsoft Graph, Entra ID, Slack, Webex, ServiceNow, and Windows/WinRM adapters.
- Supports OneDrive and Microsoft Teams user-session remediation through a local Windows mini-agent file queue.
- Provides mock-first SFS/shared-folder diagnostics with optional WinRM-backed checks.
- Keeps sensitive environment values in local `.env*` overlays that are excluded from Git.

## Repository Layout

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
`-- README.md
```

## Prerequisites

- Python 3.11 recommended
- Google Cloud credentials for Vertex AI / Cloud Run paths
- Optional integration credentials for Microsoft Graph, Slack, Webex, ServiceNow, and WinRM demos

## Local Setup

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

The local launcher starts on port 8080 with in-memory sessions and skips the
interactive OneDrive device login. For a live OneDrive demo, opt in explicitly:

```bash
ONEDRIVE_AUTO_LOGIN_ON_START=true bash collab_chat/scripts/run_local.sh
```

Health checks:

```bash
curl http://localhost:8080/health
curl http://localhost:8080/api/sfs/health
```

## Tests

```bash
cd collab_chat
ONEDRIVE_AUTO_LOGIN_ON_START=false pytest
```

## Endpoint Mini-Agent

The Windows endpoint mini-agent runs under the logged-in desktop user and executes only approved OneDrive and Microsoft Teams remediation commands from a file queue. It does not accept arbitrary shell input.

See [endpoint_mini_agent/README.md](endpoint_mini_agent/README.md) for setup and command/result contracts.

## Microsoft Teams Performance Demo

The existing chat interface supports KB0018787-style Microsoft Teams performance
requests, including:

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

Copy the non-secret settings from `collab_chat/.env.example` into an untracked
local environment file and provide the existing endpoint credentials through
your normal secret mechanism. The default bootstrapper source is Microsoft's
official download redirect; the adapter accepts only approved Microsoft-owned
HTTPS hosts and verifies the downloaded Authenticode signature before execution.

To test cache remediation safely, keep reinstall disabled, start the mini-agent
in the affected desktop session, send a Teams performance prompt in chat, review
the diagnostics, and approve only the cache action. Unit tests mock all process,
PowerShell, WinRM, download, uninstall, and install activity; they do not modify
a real Teams installation.

## Deployment

Container and Cloud Run configuration lives in [collab_chat/deployment/](collab_chat/deployment/).

```bash
cd collab_chat
gcloud builds submit --config deployment/cloudrun.yaml
```

## Safety Notes

- Do not commit `.env*` files, access tokens, client secrets, WinRM passwords, or lab transcripts.
- High-risk or user-session-sensitive actions should remain approval-gated or delegated to the mini-agent.
- The action registry is intentionally explicit so integrations cannot execute arbitrary commands from chat input.
