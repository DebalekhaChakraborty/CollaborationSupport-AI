# SFS Demo Setup (Windows Lab)

This guide prepares a Windows VM for `SFS_MODE=winrm` demos.

## 1. Prerequisites

- Windows Server or Windows Pro VM reachable from the app host.
- Local admin rights on the VM.
- Optional domain-joined environment for richer AD checks.

## 2. Create Share Structure

Open PowerShell as Administrator:

```powershell
New-Item -Path C:\Shares\Finance -ItemType Directory -Force
New-Item -Path C:\Shares\Finance\Budget -ItemType Directory -Force
New-Item -Path C:\Shares\HR -ItemType Directory -Force
New-Item -Path C:\Shares\HR\Policies -ItemType Directory -Force
New-Item -Path C:\Shares\Projects -ItemType Directory -Force
New-Item -Path C:\Shares\Projects\Alpha -ItemType Directory -Force
```

Create SMB shares:

```powershell
New-SmbShare -Name Finance -Path C:\Shares\Finance -FullAccess Administrators
New-SmbShare -Name HR -Path C:\Shares\HR -FullAccess Administrators
New-SmbShare -Name Projects -Path C:\Shares\Projects -FullAccess Administrators
```

## 3. Configure NTFS Permissions

Example (adjust for your environment):

```powershell
icacls C:\Shares\Finance /grant "Users:(RX)"
icacls C:\Shares\Finance\Budget /grant "Users:(RX)"
icacls C:\Shares\Projects /grant "Users:(M)"
icacls C:\Shares\Projects\Alpha /grant "Users:(RX)"
```

This can simulate share/NTFS mismatch if share allows more than NTFS.

## 4. Optional Local Groups

```powershell
New-LocalGroup -Name GG_Finance_Read
New-LocalGroup -Name GG_Projects_Modify
```

Add test users/groups as needed for lab scenarios.

## 5. Enable WinRM

```powershell
winrm quickconfig -q
Enable-PSRemoting -Force
Set-Item -Path WSMan:\localhost\Service\Auth\NTLM -Value $true
```

For non-SSL lab mode, ensure port `5985` is open.

For HTTPS mode, configure listener and certificate:

```powershell
winrm create winrm/config/Listener?Address=*+Transport=HTTPS @{Hostname="winvm01";CertificateThumbprint="<thumbprint>"}
```

## 6. Validate Commands on VM

```powershell
Get-SmbShare
Get-SmbShareAccess -Name Finance
Get-Acl C:\Shares\Finance
Resolve-DnsName fs01
Test-Connection fs01 -Count 1
Get-PSDrive -PSProvider FileSystem
cmd /c net use
```

If some cmdlets are unavailable, the adapter will degrade gracefully and return limitations.

## 7. App Environment Configuration

Set on the app side:

```bash
SFS_MODE=winrm
SFS_WINRM_HOST=<windows-hostname-or-ip>
SFS_WINRM_PORT=5985
SFS_WINRM_USE_SSL=false
SFS_WINRM_VALIDATE_CERT=false
SFS_WINRM_TRANSPORT=ntlm
SFS_WINRM_USERNAME=<user>
SFS_WINRM_PASSWORD=<password>
SFS_IDENTITY_SOURCE=ad
SFS_AD_QUERY_MODE=winrm_powershell
SFS_AD_QUERY_HOST=<ad-query-host-or-blank-to-use-winrm-host>
SFS_AD_DOMAIN=<corp.local-or-empty>
SFS_AD_USE_UPN=true
SFS_ALLOW_LOCAL_GROUP_FALLBACK=false
SFS_ENABLE_WRITE_ACTIONS=false
```

## 8. Smoke Test

Use API helper endpoint:

```bash
curl -sS http://localhost:8443/api/sfs/health
```

Then test mapping/access diagnostics through chat or:

```bash
curl -sS -X POST http://localhost:8443/api/sfs/check-access \
  -H "Content-Type: application/json" \
  -d '{"target_user":"<target_user_sam_or_upn>","unc_path":"\\\\dev-windows-instance\\Finance\\Budget","expected_access":"read"}'
```

## 9. Notes

- Keep demos read-only for safety.
- Avoid testing ACL modifications unless explicitly approved in a controlled environment.
- Runtime target user defaults to logged-in chatbot session identity; explicit target user/email/UPN overrides it.
- Effective access is evaluated as: share ACL + NTFS ACL + AD group membership.
- AD membership is queried using PowerShell AD cmdlets (`Get-ADUser`, `Get-ADPrincipalGroupMembership`) via WinRM.
- If AD cmdlets are unavailable, result returns explicit AD-validation gap (`insufficient_evidence`) and does not silently trust local groups.
- StealthAudit/IIQ are guidance-equivalent steps in this demo, not direct system integrations.
