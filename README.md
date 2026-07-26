# Collaboration Support AI

Collaboration Support AI is an enterprise support copilot for collaboration tooling incidents. It combines a FastAPI chat service, deterministic action planning, integration adapters, and a Windows endpoint mini-agent to triage and remediate common issues across OneDrive, Slack, Webex, SharePoint-style access requests, ServiceNow, Entra ID, and shared-file-service scenarios.

The project is designed for support automation POCs where the agent should explain its reasoning, check preconditions, route high-risk actions through guidance or approvals, and avoid arbitrary command execution.

## What It Does

- Diagnoses collaboration support requests through a chat API.
- Maps user intent to an action registry with deterministic preconditions and validation steps.
- Integrates with Microsoft Graph, Entra ID, Slack, Webex, ServiceNow, and Windows/WinRM adapters.
- Supports OneDrive remediation through a local Windows mini-agent file queue.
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
|-- endpoint_mini_agent/      # Windows desktop-session mini-agent for OneDrive actions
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
uvicorn collab_chat.server_with_upload:app --reload --host 0.0.0.0 --port 8080
```

Health checks:

```bash
curl http://localhost:8080/health
curl http://localhost:8080/api/sfs/health
```

## Tests

```bash
cd collab_chat
pytest
```

## Endpoint Mini-Agent

The Windows endpoint mini-agent runs under the logged-in desktop user and executes only approved OneDrive remediation commands from a file queue. It does not accept arbitrary shell input.

See [endpoint_mini_agent/README.md](endpoint_mini_agent/README.md) for setup and command/result contracts.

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
