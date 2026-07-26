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