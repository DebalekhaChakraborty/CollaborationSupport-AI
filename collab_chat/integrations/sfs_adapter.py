import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from collab_chat.config import (
    SFS_AD_DOMAIN,
    SFS_AD_QUERY_HOST,
    SFS_AD_QUERY_MODE,
    SFS_AD_USE_UPN,
    SFS_ALLOW_LOCAL_GROUP_FALLBACK,
    SFS_DEFAULT_SERVER,
    SFS_ENABLE_WRITE_ACTIONS,
    SFS_IDENTITY_SOURCE,
    SFS_MOCK_DATA_DIR,
    SFS_MODE,
    SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX,
    SFS_WINDOWS_ACCOUNT_MAP_MODE,
    SFS_WINRM_HOST,
    SFS_WINRM_PASSWORD,
    SFS_WINRM_PORT,
    SFS_WINRM_TRANSPORT,
    SFS_WINRM_USERNAME,
    SFS_WINRM_USE_SSL,
    SFS_WINRM_VALIDATE_CERT,
)
from collab_chat.integrations.winrm_client import WinRMClient, WinRMConfig


logger = logging.getLogger(__name__)


UNC_PATTERN = re.compile(r"^\\\\[^\\\/]+\\[^\\\/]+(?:\\.*)?$")


class SFSAdapter:
    """SFS/NAS diagnostics adapter supporting mock and WinRM execution modes."""

    def __init__(self):
        self.mode = os.environ.get("SFS_MODE", SFS_MODE).lower()
        self.default_server = os.environ.get("SFS_DEFAULT_SERVER", SFS_DEFAULT_SERVER)
        self.mock_data_dir = os.environ.get("SFS_MOCK_DATA_DIR", SFS_MOCK_DATA_DIR)
        self.windows_account_map_mode = os.environ.get(
            "SFS_WINDOWS_ACCOUNT_MAP_MODE",
            SFS_WINDOWS_ACCOUNT_MAP_MODE,
        )
        self.windows_account_domain_prefix = os.environ.get(
            "SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX",
            SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX,
        )
        self.identity_source = os.environ.get("SFS_IDENTITY_SOURCE", SFS_IDENTITY_SOURCE).lower()
        self.ad_query_mode = os.environ.get("SFS_AD_QUERY_MODE", SFS_AD_QUERY_MODE).lower()
        self.ad_query_host = os.environ.get("SFS_AD_QUERY_HOST", SFS_AD_QUERY_HOST)
        self.ad_domain = os.environ.get("SFS_AD_DOMAIN", SFS_AD_DOMAIN)
        self.ad_use_upn = os.environ.get(
            "SFS_AD_USE_UPN",
            "true" if SFS_AD_USE_UPN else "false",
        ).lower() == "true"
        self.allow_local_group_fallback = os.environ.get(
            "SFS_ALLOW_LOCAL_GROUP_FALLBACK",
            "true" if SFS_ALLOW_LOCAL_GROUP_FALLBACK else "false",
        ).lower() == "true"
        self.enable_write_actions = os.environ.get(
            "SFS_ENABLE_WRITE_ACTIONS",
            "true" if SFS_ENABLE_WRITE_ACTIONS else "false",
        ).lower() == "true"
        self.winrm_host = os.environ.get("SFS_WINRM_HOST", SFS_WINRM_HOST)
        self.winrm_port = int(os.environ.get("SFS_WINRM_PORT", str(SFS_WINRM_PORT)))
        self.winrm_use_ssl = os.environ.get(
            "SFS_WINRM_USE_SSL",
            "true" if SFS_WINRM_USE_SSL else "false",
        ).lower() == "true"
        self.winrm_validate_cert = os.environ.get(
            "SFS_WINRM_VALIDATE_CERT",
            "true" if SFS_WINRM_VALIDATE_CERT else "false",
        ).lower() == "true"
        self.winrm_transport = os.environ.get("SFS_WINRM_TRANSPORT", SFS_WINRM_TRANSPORT)
        self.winrm_username = os.environ.get("SFS_WINRM_USERNAME", SFS_WINRM_USERNAME)
        self.winrm_password = os.environ.get("SFS_WINRM_PASSWORD", SFS_WINRM_PASSWORD)
        self._mock_cache: Dict[str, Any] = {}

    def _refresh_runtime_settings(self):
        self.mode = os.environ.get("SFS_MODE", self.mode).lower()
        self.default_server = os.environ.get("SFS_DEFAULT_SERVER", self.default_server)
        self.mock_data_dir = os.environ.get("SFS_MOCK_DATA_DIR", self.mock_data_dir)
        self.windows_account_map_mode = os.environ.get(
            "SFS_WINDOWS_ACCOUNT_MAP_MODE",
            self.windows_account_map_mode,
        )
        self.windows_account_domain_prefix = os.environ.get(
            "SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX",
            self.windows_account_domain_prefix,
        )
        self.identity_source = os.environ.get("SFS_IDENTITY_SOURCE", self.identity_source).lower()
        self.ad_query_mode = os.environ.get("SFS_AD_QUERY_MODE", self.ad_query_mode).lower()
        self.ad_query_host = os.environ.get("SFS_AD_QUERY_HOST", self.ad_query_host)
        self.ad_domain = os.environ.get("SFS_AD_DOMAIN", self.ad_domain)
        self.ad_use_upn = os.environ.get(
            "SFS_AD_USE_UPN",
            "true" if self.ad_use_upn else "false",
        ).lower() == "true"
        self.allow_local_group_fallback = os.environ.get(
            "SFS_ALLOW_LOCAL_GROUP_FALLBACK",
            "true" if self.allow_local_group_fallback else "false",
        ).lower() == "true"
        self.enable_write_actions = os.environ.get(
            "SFS_ENABLE_WRITE_ACTIONS",
            "true" if self.enable_write_actions else "false",
        ).lower() == "true"
        self.winrm_host = os.environ.get("SFS_WINRM_HOST", self.winrm_host)
        self.winrm_port = int(os.environ.get("SFS_WINRM_PORT", str(self.winrm_port)))
        self.winrm_use_ssl = os.environ.get(
            "SFS_WINRM_USE_SSL",
            "true" if self.winrm_use_ssl else "false",
        ).lower() == "true"
        self.winrm_validate_cert = os.environ.get(
            "SFS_WINRM_VALIDATE_CERT",
            "true" if self.winrm_validate_cert else "false",
        ).lower() == "true"
        self.winrm_transport = os.environ.get("SFS_WINRM_TRANSPORT", self.winrm_transport)
        self.winrm_username = os.environ.get("SFS_WINRM_USERNAME", self.winrm_username)
        self.winrm_password = os.environ.get("SFS_WINRM_PASSWORD", self.winrm_password)

    def _result(
        self,
        ok: bool,
        action: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        evidence: Optional[List[str]] = None,
        recommendations: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        return {
            "ok": ok,
            "mode": self.mode,
            "action": action,
            "summary": summary,
            "steps": steps or [],
            "details": details or {},
            "evidence": evidence or [],
            "recommendations": recommendations or [],
        }

    def _collab_root_dir(self) -> str:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _resolve_mock_data_dir(self) -> str:
        if os.path.isabs(self.mock_data_dir):
            return self.mock_data_dir
        return os.path.normpath(os.path.join(self._collab_root_dir(), self.mock_data_dir))

    def _load_mock_json(self, filename: str) -> Any:
        if filename in self._mock_cache:
            return self._mock_cache[filename]

        path = os.path.join(self._resolve_mock_data_dir(), filename)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self._mock_cache[filename] = data
        return data

    def _normalize_unc(self, path: str) -> str:
        if not isinstance(path, str):
            return ""
        normalized = path.strip().replace("/", "\\")
        while "\\\\" in normalized and not normalized.startswith("\\\\"):
            normalized = normalized.replace("\\\\", "\\")
        if normalized and not normalized.startswith("\\\\"):
            normalized = "\\\\" + normalized.lstrip("\\")
        if len(normalized) > 2 and normalized.endswith("\\"):
            normalized = normalized.rstrip("\\")
        return normalized

    def validate_unc_path(self, path: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        raw = (path or "").strip().replace("/", "\\")
        normalized = self._normalize_unc(path)
        is_valid = bool(UNC_PATTERN.match(raw))
        summary = "UNC path is valid." if is_valid else "UNC path is invalid."
        recommendations = []
        if not is_valid:
            recommendations = [
                "Use UNC format like \\\\server\\share\\optional\\subfolder.",
                "Check for missing leading backslashes or invalid separators.",
            ]
        return self._result(
            ok=is_valid,
            action="sfs.validate_unc_path",
            summary=summary,
            details={"input_path": path, "normalized_path": normalized, "is_valid": is_valid},
            evidence=[f"normalized_path={normalized}"],
            recommendations=recommendations,
        )

    def parse_unc_path(self, path: str) -> Dict[str, Any]:
        self._refresh_runtime_settings()
        normalized = self._normalize_unc(path)
        if not UNC_PATTERN.match(normalized):
            return self._result(
                ok=False,
                action="sfs.parse_unc_path",
                summary="Failed to parse UNC path because format is invalid.",
                details={"input_path": path, "normalized_path": normalized},
                recommendations=["Provide a valid UNC path such as \\\\dev-windows-instance\\Finance\\Budget."],
            )

        parts = normalized.lstrip("\\").split("\\")
        server = parts[0]
        share = parts[1]
        subpath = "\\".join(parts[2:]) if len(parts) > 2 else ""
        share_root = f"\\\\{server}\\{share}"
        return self._result(
            ok=True,
            action="sfs.parse_unc_path",
            summary="UNC path parsed successfully.",
            details={
                "input_path": path,
                "normalized_path": normalized,
                "server": server,
                "share": share,
                "subpath": subpath,
                "share_root": share_root,
            },
            evidence=[f"server={server}", f"share={share}"],
        )

    def _get_mock_user(self, user: str) -> Optional[Dict[str, Any]]:
        users = self._load_mock_json("users.json")
        key = (user or "").strip().lower()
        for item in users:
            if (item.get("user", "").strip().lower() == key) or (item.get("email", "").strip().lower() == key):
                return item
        return None

    def _get_mock_share(self, server: str, share: str) -> Optional[Dict[str, Any]]:
        shares = self._load_mock_json("shares.json")
        s_key = (server or "").lower()
        sh_key = (share or "").lower()
        for item in shares:
            if item.get("server", "").lower() == s_key and item.get("share", "").lower() == sh_key:
                return item
        return None

    def _get_mock_folder(self, path: str) -> Optional[Dict[str, Any]]:
        folders = self._load_mock_json("folders.json")
        key = self._normalize_unc(path).lower()
        for item in folders:
            if self._normalize_unc(item.get("path", "")).lower() == key:
                return item
        return None

    def _best_permission_record(self, path: str) -> Optional[Dict[str, Any]]:
        permissions = self._load_mock_json("permissions.json")
        key = self._normalize_unc(path).lower()
        exact = [p for p in permissions if self._normalize_unc(p.get("path", "")).lower() == key]
        if exact:
            return exact[0]

        # Use nearest ancestor ACL record if exact match is missing.
        candidates: List[Tuple[int, Dict[str, Any]]] = []
        for p in permissions:
            rec_path = self._normalize_unc(p.get("path", "")).lower()
            if key.startswith(rec_path):
                candidates.append((len(rec_path), p))
        if not candidates:
            return None
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    def _is_winrm_configured(self) -> bool:
        return bool(self.winrm_host and self.winrm_username and self.winrm_password)

    def _winrm_client(self) -> WinRMClient:
        return WinRMClient(
            WinRMConfig(
                hostname=self.winrm_host,
                username=self.winrm_username,
                password=self.winrm_password,
                port=self.winrm_port,
                use_ssl=self.winrm_use_ssl,
                transport=self.winrm_transport,
                validate_cert=self.winrm_validate_cert,
            )
        )

    def _ad_query_client(self) -> WinRMClient:
        ad_host = (self.ad_query_host or self.winrm_host or "").strip()
        return WinRMClient(
            WinRMConfig(
                hostname=ad_host,
                username=self.winrm_username,
                password=self.winrm_password,
                port=self.winrm_port,
                use_ssl=self.winrm_use_ssl,
                transport=self.winrm_transport,
                validate_cert=self.winrm_validate_cert,
            )
        )

    def _json_or_text(self, raw: str) -> Any:
        text = (raw or "").strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except Exception:
            return text

    def _ps_single_quote(self, value: str) -> str:
        return str(value or "").replace("'", "''")

    def _ad_guard(self, action: str) -> Optional[Dict[str, Any]]:
        if self.identity_source != "ad":
            return self._result(
                ok=False,
                action=action,
                summary="SFS identity source is not AD; AD-backed entitlement validation is required.",
                details={
                    "identity_source": self.identity_source,
                    "diagnosis_code": "ad_identity_source_required",
                },
                recommendations=[
                    "Set SFS_IDENTITY_SOURCE=ad for enterprise SFS entitlement validation.",
                ],
            )
        if self.ad_query_mode != "winrm_powershell":
            return self._result(
                ok=False,
                action=action,
                summary="Unsupported SFS_AD_QUERY_MODE. Only winrm_powershell is supported in this demo.",
                details={
                    "ad_query_mode": self.ad_query_mode,
                    "diagnosis_code": "unsupported_ad_query_mode",
                },
                recommendations=[
                    "Set SFS_AD_QUERY_MODE=winrm_powershell.",
                ],
            )
        if not (self.ad_query_host or self.winrm_host):
            return self._result(
                ok=False,
                action=action,
                summary="AD query host is not configured for AD-backed entitlement checks.",
                details={
                    "ad_query_host": self.ad_query_host,
                    "winrm_host": self.winrm_host,
                    "diagnosis_code": "missing_ad_query_host",
                },
                recommendations=[
                    "Set SFS_AD_QUERY_HOST (or SFS_WINRM_HOST) to a host with AD cmdlet access.",
                ],
            )
        return None

    def _principal_leaf(self, principal: str) -> str:
        value = str(principal or "").strip()
        if "\\" in value:
            value = value.split("\\")[-1]
        return value.strip()

    def _identity_aliases(self, identity: str) -> List[str]:
        raw = str(identity or "").strip().lower()
        if not raw:
            return []
        aliases = {raw}
        leaf = self._principal_leaf(raw).lower()
        if leaf:
            aliases.add(leaf)
        if "@" in raw:
            aliases.add(raw.split("@")[0])
        if "@" in leaf:
            aliases.add(leaf.split("@")[0])
        return sorted(a for a in aliases if a)

    def _extract_user_identity_from_text(self, text: str) -> str:
        raw = str(text or "").strip()
        if not raw:
            return ""
        email = re.search(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b", raw)
        if email:
            return email.group(0)
        for token in raw.split():
            candidate = token.strip(".,;:!?\"'()[]{}")
            if not candidate:
                continue
            if "." in candidate and "\\" not in candidate and "/" not in candidate:
                return candidate
        return ""

    def _derive_windows_account_name(self, identity_value: str) -> str:
        raw = str(identity_value or "").strip()
        if not raw:
            return ""

        strategy = str(self.windows_account_map_mode or "sam_or_localpart").strip().lower()
        domain_prefix = str(self.windows_account_domain_prefix or "").strip()

        if strategy == "preserve":
            return raw

        if "\\" in raw:
            base = raw.split("\\")[-1].strip()
        elif "@" in raw:
            base = raw.split("@")[0].strip()
        else:
            base = raw

        if strategy == "localpart" and "@" in raw:
            base = raw.split("@")[0].strip()

        if not base:
            return ""
        if domain_prefix and "\\" not in base:
            return f"{domain_prefix}\\{base}"
        return base

    def _resolve_target_user(self, params: Dict[str, Any]) -> Dict[str, Any]:
        identity_ctx = params.get("identity_context") if isinstance(params.get("identity_context"), dict) else {}

        session_candidates = [
            identity_ctx.get("sam_account_name"),
            identity_ctx.get("windows_account_name"),
            identity_ctx.get("user_name"),
            identity_ctx.get("username"),
            identity_ctx.get("primary_email"),
            identity_ctx.get("upn"),
            identity_ctx.get("aad_object_id"),
        ]
        explicit_candidates = [
            params.get("target_user"),
            params.get("target_email"),
            params.get("target_upn"),
            params.get("primary_email"),
            params.get("upn"),
            params.get("user"),
        ]
        prompt_candidates = [
            params.get("user_text"),
            params.get("query"),
            params.get("question"),
            params.get("user_question"),
        ]

        session_resolved = ""
        for value in session_candidates:
            session_resolved = self._derive_windows_account_name(str(value or ""))
            if session_resolved:
                break

        for value in explicit_candidates:
            raw_value = str(value or "").strip()
            resolved = self._derive_windows_account_name(raw_value)
            if resolved:
                return {
                    "user": resolved,
                    "source": "explicit_action_param_override",
                    "ad_query_identity": raw_value or resolved,
                }

        for value in prompt_candidates:
            extracted = self._extract_user_identity_from_text(str(value or ""))
            resolved = self._derive_windows_account_name(extracted)
            if resolved:
                return {
                    "user": resolved,
                    "source": "prompt_user_override",
                    "ad_query_identity": extracted or resolved,
                }

        if session_resolved:
            session_identity = ""
            for value in session_candidates:
                session_identity = str(value or "").strip()
                if session_identity:
                    break
            return {
                "user": session_resolved,
                "source": "session_identity_context_default",
                "ad_query_identity": session_identity or session_resolved,
            }

        return {"user": "", "source": "missing", "ad_query_identity": ""}

    def _is_group_like_principal(self, principal: str) -> bool:
        leaf = self._principal_leaf(principal).strip()
        if not leaf:
            return False
        lowered = leaf.lower()
        builtin_skip = {
            "everyone",
            "users",
            "administrators",
            "administrator",
            "system",
            "authenticated users",
            "creator owner",
            "local service",
            "network service",
            "guests",
            "none",
        }
        if lowered in builtin_skip:
            return False
        if lowered.startswith(("nt authority", "builtin", "s-1-")):
            return False
        return True

    def _extract_required_groups_from_acl(
        self,
        principals: List[str],
        share_hint: str = "",
    ) -> List[str]:
        if not principals:
            return []
        share_key = str(share_hint or "").strip().lower()
        group_names: List[str] = []
        for principal in principals:
            if not self._is_group_like_principal(principal):
                continue
            leaf = self._principal_leaf(principal)
            if not leaf:
                continue
            if share_key and share_key in leaf.lower():
                group_names.append(leaf)
                continue
            if "_" in leaf:
                group_names.append(leaf)
        if not group_names:
            for principal in principals:
                if self._is_group_like_principal(principal):
                    group_names.append(self._principal_leaf(principal))
        deduped = sorted({name for name in group_names if name})
        return deduped

    def _target_present_in_member(self, target_identity: str, member_name: str) -> bool:
        target_aliases = set(self._identity_aliases(target_identity))
        member_aliases = set(self._identity_aliases(member_name))
        if not target_aliases or not member_aliases:
            return False
        return len(target_aliases.intersection(member_aliases)) > 0

    def _as_list_of_dicts(self, payload: Any) -> List[Dict[str, Any]]:
        if isinstance(payload, dict):
            return [payload]
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []

    def _collect_access_snapshot_winrm(
        self,
        *,
        server: str,
        share: str,
        subpath: str,
        normalized_unc_path: str,
    ) -> Dict[str, Any]:
        script = (
            "$ErrorActionPreference = 'Stop'; "
            f"$server = '{self._ps_single_quote(server)}'; "
            f"$share = '{self._ps_single_quote(share)}'; "
            f"$subPath = '{self._ps_single_quote(subpath)}'; "
            f"$uncPath = '{self._ps_single_quote(normalized_unc_path)}'; "
            "$hasGetSmbShare = [bool](Get-Command Get-SmbShare -ErrorAction SilentlyContinue); "
            "$hasGetSmbShareAccess = [bool](Get-Command Get-SmbShareAccess -ErrorAction SilentlyContinue); "
            "$shareObj = $null; "
            "if ($hasGetSmbShare) { "
            "  $shareObj = Get-SmbShare -Name $share -ErrorAction SilentlyContinue | "
            "    Select-Object -First 1 Name,Path,Description; "
            "} "
            "$shareExists = $null -ne $shareObj; "
            "$sharePath = $null; "
            "if ($shareExists) { $sharePath = $shareObj.Path }; "
            "$folderPath = $sharePath; "
            "if ($sharePath -and -not [string]::IsNullOrWhiteSpace($subPath)) { "
            "  $folderPath = Join-Path -Path $sharePath -ChildPath $subPath "
            "}; "
            "$folderExists = $false; "
            "if ($folderPath) { $folderExists = Test-Path -LiteralPath $folderPath }; "
            "$shareAccess = @(); "
            "if ($shareExists -and $hasGetSmbShareAccess) { "
            "  try { "
            "    $shareAccess = Get-SmbShareAccess -Name $share -ErrorAction Stop | "
            "      Select-Object AccountName,AccessControlType,AccessRight,Name "
            "  } catch { $shareAccess = @() } "
            "}; "
            "$aclPath = $null; "
            "if ($folderPath -and (Test-Path -LiteralPath $folderPath)) { $aclPath = $folderPath } "
            "elseif ($sharePath -and (Test-Path -LiteralPath $sharePath)) { $aclPath = $sharePath }; "
            "$ntfsPermissions = @(); "
            "if ($aclPath) { "
            "  try { "
            "    $ntfsPermissions = (Get-Acl -LiteralPath $aclPath -ErrorAction Stop).Access | "
            "      Select-Object IdentityReference,FileSystemRights,AccessControlType,IsInherited "
            "  } catch { $ntfsPermissions = @() } "
            "}; "
            "$candidateGroups = @(); "
            "foreach ($entry in $shareAccess) { "
            "  if ($entry.AccessControlType -eq 'Allow' -and $entry.AccountName) { "
            "    $candidateGroups += (($entry.AccountName -split '\\\\')[-1]) "
            "  } "
            "}; "
            "foreach ($entry in $ntfsPermissions) { "
            "  if ($entry.AccessControlType -eq 'Allow' -and $entry.IdentityReference) { "
            "    $candidateGroups += (($entry.IdentityReference -split '\\\\')[-1]) "
            "  } "
            "}; "
            "$candidateGroups = $candidateGroups | Where-Object { $_ -and $_.Trim() -ne '' } | Sort-Object -Unique; "
            "$result = [PSCustomObject]@{ "
            "  server=$server; "
            "  share=$share; "
            "  subpath=$subPath; "
            "  unc_path=$uncPath; "
            "  share_exists=$shareExists; "
            "  share_path=$sharePath; "
            "  folder_path=$folderPath; "
            "  folder_exists=$folderExists; "
            "  share_access=$shareAccess; "
            "  ntfs_permissions=$ntfsPermissions; "
            "  candidate_groups=$candidateGroups; "
            "  has_get_smb_share=$hasGetSmbShare; "
            "  has_get_smb_share_access=$hasGetSmbShareAccess "
            "}; "
            "$result | ConvertTo-Json -Depth 10 -Compress"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps.get("ok"):
            return {
                "ok": False,
                "error": ps.get("error") or "WinRM access snapshot collection failed.",
                "raw": ps,
                "payload": {},
            }

        payload = self._json_or_text(ps.get("stdout", ""))
        if not isinstance(payload, dict):
            return {
                "ok": False,
                "error": "WinRM access snapshot payload is not valid JSON.",
                "raw": ps,
                "payload": {},
            }
        return {"ok": True, "error": None, "raw": ps, "payload": payload}

    def _build_ad_identity_candidates(self, user: str, ad_query_identity: str) -> List[str]:
        candidates: List[str] = []

        def _push(value: str):
            normalized = str(value or "").strip()
            if normalized and normalized not in candidates:
                candidates.append(normalized)

        _push(ad_query_identity)
        _push(user)
        if self.ad_use_upn and user and self.ad_domain and "@" not in user:
            _push(f"{user}@{self.ad_domain}")
        if ad_query_identity and "\\" in ad_query_identity:
            _push(ad_query_identity.split("\\")[-1])
        if ad_query_identity and "@" in ad_query_identity:
            _push(ad_query_identity.split("@")[0])
        if user and "\\" in user:
            _push(user.split("\\")[-1])
        if user and "@" in user:
            _push(user.split("@")[0])
        return candidates

    def _collect_ad_membership_winrm(
        self,
        *,
        user: str,
        ad_query_identity: str,
        required_groups: List[str],
    ) -> Dict[str, Any]:
        identity_candidates = self._build_ad_identity_candidates(user=user, ad_query_identity=ad_query_identity)
        if not identity_candidates:
            return {
                "ok": False,
                "status": "target_identity_missing",
                "has_ad_cmdlets": False,
                "query_host": self.ad_query_host or self.winrm_host,
                "resolved_user": user,
                "resolved_identity": ad_query_identity,
                "ad_user": None,
                "user_ad_groups": [],
                "matched_groups": [],
                "missing_required_groups": required_groups,
                "required_groups": required_groups,
                "evidence": [],
                "error": "Unable to resolve target identity for AD membership query.",
                "raw": None,
            }

        ps_candidates = ",".join(
            f"'{self._ps_single_quote(candidate)}'" for candidate in identity_candidates
        )
        script = (
            "$ErrorActionPreference = 'Stop'; "
            f"$identityCandidates = @({ps_candidates}); "
            "$requiredGroups = @(); "
            "$hasGetAdUser = [bool](Get-Command Get-ADUser -ErrorAction SilentlyContinue); "
            "$hasGetAdMembership = [bool](Get-Command Get-ADPrincipalGroupMembership -ErrorAction SilentlyContinue); "
            "$hasAdCmdlets = $hasGetAdUser -and $hasGetAdMembership; "
            "if (-not $hasAdCmdlets) { "
            "  [PSCustomObject]@{ "
            "    status='ad_cmdlets_missing'; "
            "    has_ad_cmdlets=$false; "
            "    attempted_identities=$identityCandidates; "
            "    ad_user=$null; "
            "    ad_groups=@(); "
            "    matched_groups=@(); "
            "    missing_required_groups=@(); "
            "    error='ActiveDirectory module is unavailable on AD query host.' "
            "  } | ConvertTo-Json -Depth 8 -Compress; "
            "  exit 0 "
            "}; "
            "$adUser = $null; "
            "$lookupMethod = ''; "
            "$resolvedIdentity = ''; "
            "foreach ($candidate in $identityCandidates) { "
            "  if (-not $candidate) { continue }; "
            "  try { "
            "    $adUser = Get-ADUser -Identity $candidate -Properties SamAccountName,UserPrincipalName,mail,DistinguishedName -ErrorAction Stop; "
            "    $lookupMethod = 'identity'; "
            "    $resolvedIdentity = $candidate; "
            "    break; "
            "  } catch {}; "
            "  if ($candidate -match '@') { "
            "    $escaped = $candidate.Replace(\"'\", \"''\"); "
            "    try { "
            "      $adUser = Get-ADUser -Filter \"UserPrincipalName -eq '$escaped'\" -Properties SamAccountName,UserPrincipalName,mail,DistinguishedName -ErrorAction Stop | Select-Object -First 1; "
            "      if ($adUser) { $lookupMethod = 'upn_filter'; $resolvedIdentity = $candidate; break } "
            "    } catch {}; "
            "    try { "
            "      $adUser = Get-ADUser -Filter \"mail -eq '$escaped'\" -Properties SamAccountName,UserPrincipalName,mail,DistinguishedName -ErrorAction Stop | Select-Object -First 1; "
            "      if ($adUser) { $lookupMethod = 'mail_filter'; $resolvedIdentity = $candidate; break } "
            "    } catch {}; "
            "  } else { "
            "    $escaped = $candidate.Replace(\"'\", \"''\"); "
            "    try { "
            "      $adUser = Get-ADUser -Filter \"SamAccountName -eq '$escaped'\" -Properties SamAccountName,UserPrincipalName,mail,DistinguishedName -ErrorAction Stop | Select-Object -First 1; "
            "      if ($adUser) { $lookupMethod = 'sam_filter'; $resolvedIdentity = $candidate; break } "
            "    } catch {}; "
            "  } "
            "}; "
            "if (-not $adUser) { "
            "  [PSCustomObject]@{ "
            "    status='ad_user_not_found'; "
            "    has_ad_cmdlets=$true; "
            "    attempted_identities=$identityCandidates; "
            "    ad_user=$null; "
            "    ad_groups=@(); "
            "    matched_groups=@(); "
            "    missing_required_groups=@(); "
            "    error='Target user was not found in AD.' "
            "  } | ConvertTo-Json -Depth 8 -Compress; "
            "  exit 0 "
            "}; "
            "$adGroups = @(); "
            "try { "
            "  $adGroups = Get-ADPrincipalGroupMembership -Identity $adUser.DistinguishedName -ErrorAction Stop | "
            "    Select-Object Name,SamAccountName,DistinguishedName "
            "} catch { "
            "  [PSCustomObject]@{ "
            "    status='ad_membership_query_failed'; "
            "    has_ad_cmdlets=$true; "
            "    attempted_identities=$identityCandidates; "
            "    ad_user=([PSCustomObject]@{ "
            "      sam_account_name=$adUser.SamAccountName; "
            "      user_principal_name=$adUser.UserPrincipalName; "
            "      mail=$adUser.mail; "
            "      distinguished_name=$adUser.DistinguishedName "
            "    }); "
            "    ad_groups=@(); "
            "    matched_groups=@(); "
            "    missing_required_groups=@(); "
            "    error=$_.Exception.Message "
            "  } | ConvertTo-Json -Depth 8 -Compress; "
            "  exit 0 "
            "}; "
            "$adGroupNames = @(); "
            "foreach ($g in $adGroups) { "
            "  if ($g.Name) { $adGroupNames += [string]$g.Name }; "
            "  if ($g.SamAccountName) { $adGroupNames += [string]$g.SamAccountName } "
            "}; "
            "$adGroupNames = $adGroupNames | Where-Object { $_ -and $_.Trim() -ne '' } | Sort-Object -Unique; "
            "$requiredGroups = @(" + ",".join(f"'{self._ps_single_quote(g)}'" for g in required_groups) + "); "
            "$matchedGroups = @(); "
            "foreach ($required in $requiredGroups) { "
            "  foreach ($existing in $adGroupNames) { "
            "    if ($existing -ieq $required) { $matchedGroups += $required; break } "
            "  } "
            "}; "
            "$matchedGroups = $matchedGroups | Sort-Object -Unique; "
            "$missingRequired = @(); "
            "foreach ($required in $requiredGroups) { if (-not ($matchedGroups -contains $required)) { $missingRequired += $required } }; "
            "$result = [PSCustomObject]@{ "
            "  status='ok'; "
            "  has_ad_cmdlets=$true; "
            "  attempted_identities=$identityCandidates; "
            "  resolved_identity=$resolvedIdentity; "
            "  lookup_method=$lookupMethod; "
            "  ad_user=([PSCustomObject]@{ "
            "    sam_account_name=$adUser.SamAccountName; "
            "    user_principal_name=$adUser.UserPrincipalName; "
            "    mail=$adUser.mail; "
            "    distinguished_name=$adUser.DistinguishedName "
            "  }); "
            "  ad_groups=$adGroups; "
            "  ad_group_names=$adGroupNames; "
            "  matched_groups=$matchedGroups; "
            "  missing_required_groups=$missingRequired "
            "}; "
            "$result | ConvertTo-Json -Depth 10 -Compress"
        )

        ps = self._ad_query_client().run_ps(script)
        if not ps.get("ok"):
            return {
                "ok": False,
                "status": "ad_query_transport_error",
                "has_ad_cmdlets": False,
                "query_host": self.ad_query_host or self.winrm_host,
                "resolved_user": user,
                "resolved_identity": ad_query_identity,
                "ad_user": None,
                "user_ad_groups": [],
                "matched_groups": [],
                "missing_required_groups": required_groups,
                "required_groups": required_groups,
                "evidence": [],
                "error": ps.get("error") or "AD membership query failed over WinRM.",
                "raw": ps,
            }

        payload = self._json_or_text(ps.get("stdout", ""))
        if not isinstance(payload, dict):
            return {
                "ok": False,
                "status": "ad_query_invalid_payload",
                "has_ad_cmdlets": False,
                "query_host": self.ad_query_host or self.winrm_host,
                "resolved_user": user,
                "resolved_identity": ad_query_identity,
                "ad_user": None,
                "user_ad_groups": [],
                "matched_groups": [],
                "missing_required_groups": required_groups,
                "required_groups": required_groups,
                "evidence": [],
                "error": "AD membership response was not valid JSON.",
                "raw": ps,
            }

        status = str(payload.get("status") or "unknown")
        ad_group_names = payload.get("ad_group_names")
        if not isinstance(ad_group_names, list):
            ad_group_names = []
        ad_group_names = [str(item).strip() for item in ad_group_names if str(item).strip()]

        matched_groups = payload.get("matched_groups")
        if not isinstance(matched_groups, list):
            matched_groups = []
        matched_groups = [str(item).strip() for item in matched_groups if str(item).strip()]

        missing_required = payload.get("missing_required_groups")
        if not isinstance(missing_required, list):
            missing_required = [group for group in required_groups if group not in matched_groups]
        missing_required = [str(item).strip() for item in missing_required if str(item).strip()]

        ok = status == "ok"
        return {
            "ok": ok,
            "status": status,
            "has_ad_cmdlets": bool(payload.get("has_ad_cmdlets")),
            "query_host": self.ad_query_host or self.winrm_host,
            "resolved_user": user,
            "resolved_identity": payload.get("resolved_identity") or ad_query_identity,
            "lookup_method": payload.get("lookup_method"),
            "ad_user": payload.get("ad_user"),
            "user_ad_groups": ad_group_names,
            "matched_groups": sorted(set(matched_groups)),
            "missing_required_groups": sorted(set(missing_required)),
            "required_groups": required_groups,
            "evidence": [
                f"ad_status={status}",
                f"ad_query_host={self.ad_query_host or self.winrm_host}",
                f"ad_group_count={len(ad_group_names)}",
            ],
            "error": payload.get("error"),
            "raw": ps,
            "raw_payload": payload,
        }

    def _check_access_winrm(
        self,
        user: str,
        path: str,
        expected_access: str = "read",
        ad_query_identity: str = "",
    ) -> Dict[str, Any]:
        validation = self.validate_unc_path(path)
        normalized_path = ((validation.get("details") or {}).get("normalized_path") or path or "").strip()
        parsed = self.parse_unc_path(normalized_path)
        server = (parsed.get("details") or {}).get("server")
        share_name = (parsed.get("details") or {}).get("share")
        subpath = (parsed.get("details") or {}).get("subpath") or ""
        expected_server = (self.default_server or self.winrm_host or "").strip()
        server_matches_expected = (
            bool(server and expected_server) and server.lower() == expected_server.lower()
        ) if expected_server else True

        if not validation["ok"] or not parsed["ok"]:
            return self._result(
                ok=True,
                action="sfs.check_access",
                summary="Access diagnosis completed: UNC path format is invalid.",
                details={
                    "user": user,
                    "path": path,
                    "server": server,
                    "share": share_name,
                    "subpath": subpath,
                    "expected_access": expected_access,
                    "path_valid": False,
                    "share_exists": False,
                    "folder_exists": False,
                    "path_exists": False,
                    "required_groups": [],
                    "user_groups": [],
                    "share_permissions": None,
                    "ntfs_permissions": None,
                    "root_cause": "invalid_unc_path",
                    "diagnosis_code": "invalid_unc_path",
                    "expected_server": expected_server or None,
                    "server_matches_expected": server_matches_expected,
                },
                evidence=validation.get("evidence", []),
                recommendations=validation.get("recommendations", []),
            )

        guard = self._winrm_guard("sfs.check_access")
        if guard:
            return guard

        if expected_server and not server_matches_expected:
            return self._result(
                ok=True,
                action="sfs.check_access",
                summary=(
                    "Access diagnosis completed with server mismatch: UNC server does not match "
                    "configured WinRM target."
                ),
                details={
                    "user": user,
                    "path": normalized_path,
                    "server": server,
                    "share": share_name,
                    "subpath": subpath,
                    "expected_access": expected_access,
                    "path_valid": True,
                    "share_exists": False,
                    "folder_exists": False,
                    "path_exists": False,
                    "required_groups": [],
                    "user_groups": [],
                    "share_permissions": None,
                    "ntfs_permissions": None,
                    "root_cause": "insufficient_evidence",
                    "diagnosis_code": "server_mismatch",
                    "expected_server": expected_server,
                    "server_matches_expected": False,
                },
                evidence=[f"requested_server={server}", f"expected_server={expected_server}"],
                recommendations=[
                    "Use UNC path for the configured host or update SFS_DEFAULT_SERVER/SFS_WINRM_HOST.",
                ],
            )

        snapshot = self._collect_access_snapshot_winrm(
            server=server or "",
            share=share_name or "",
            subpath=subpath,
            normalized_unc_path=normalized_path,
        )
        if not snapshot.get("ok"):
            raw = snapshot.get("raw") or {}
            return self._result(
                ok=False,
                action="sfs.check_access",
                summary="Access diagnosis failed while collecting SMB/ACL evidence over WinRM.",
                details={
                    "user": user,
                    "path": normalized_path,
                    "server": server,
                    "share": share_name,
                    "subpath": subpath,
                    "expected_access": expected_access,
                    "path_valid": True,
                    "root_cause": "insufficient_evidence",
                    "diagnosis_code": "integration_failure",
                    "error": snapshot.get("error"),
                    "path_exists": False,
                },
                evidence=[(raw.get("stderr") or ""), (raw.get("stdout") or "")],
                recommendations=[
                    "Verify WinRM rights and SMB/ACL cmdlet availability on target host.",
                ],
            )

        payload = snapshot.get("payload") or {}
        share_access = self._as_list_of_dicts(payload.get("share_access"))
        ntfs_permissions = self._as_list_of_dicts(payload.get("ntfs_permissions"))
        share_exists = bool(payload.get("share_exists"))
        folder_exists = bool(payload.get("folder_exists"))

        share_principals = [
            str(entry.get("AccountName") or "")
            for entry in share_access
            if str(entry.get("AccessControlType") or "").lower() == "allow"
        ]
        ntfs_principals = [
            str(entry.get("IdentityReference") or "")
            for entry in ntfs_permissions
            if str(entry.get("AccessControlType") or "").lower() == "allow"
        ]
        share_required_groups = self._extract_required_groups_from_acl(
            share_principals,
            share_hint=share_name or "",
        )
        ntfs_required_groups = self._extract_required_groups_from_acl(
            ntfs_principals,
            share_hint=share_name or "",
        )
        required_groups = sorted({*share_required_groups, *ntfs_required_groups})

        ad_guard = self._ad_guard("sfs.check_access")
        if ad_guard:
            return ad_guard

        ad_membership = self._collect_ad_membership_winrm(
            user=user,
            ad_query_identity=ad_query_identity or user,
            required_groups=required_groups,
        )
        matched_user_groups = sorted(set(ad_membership.get("matched_groups") or []))
        missing_required_groups = sorted(set(ad_membership.get("missing_required_groups") or []))

        diagnosis_code = "access_expected"
        root_cause = "none"
        summary = "SFS access/security diagnosis completed with effective-access evaluation."
        recommendations: List[str] = []
        ad_status = str(ad_membership.get("status") or "unknown")
        ad_validation_blocked = ad_status in {
            "target_identity_missing",
            "ad_cmdlets_missing",
            "ad_user_not_found",
            "ad_membership_query_failed",
            "ad_query_transport_error",
            "ad_query_invalid_payload",
        }

        if not share_exists:
            diagnosis_code = "path_not_found"
            root_cause = "path_not_found"
            summary = "Access diagnosis completed: the Finance share was not found on target server."
            recommendations = [
                "Verify that the SMB share exists and the UNC share name is correct.",
            ]
        elif not folder_exists:
            diagnosis_code = "path_not_found"
            root_cause = "path_not_found"
            summary = "Access diagnosis completed: target folder path was not found under the share."
            recommendations = [
                "Verify folder path spelling and share subfolder provisioning.",
            ]
        elif ad_validation_blocked:
            diagnosis_code = "insufficient_evidence"
            root_cause = "insufficient_evidence"
            summary = (
                "Share and NTFS evidence were collected, but AD membership validation could not be completed."
            )
            recommendations = [
                "Ensure ActiveDirectory PowerShell module is available on the AD query host.",
                "Validate SFS_AD_QUERY_HOST and WinRM credentials for AD membership lookup.",
                "Do not proceed with entitlement decision until AD membership is validated.",
            ]
        elif required_groups and missing_required_groups:
            diagnosis_code = "missing_entitlement"
            root_cause = "missing_entitlement"
            summary = (
                "Folder exists and effective-access checks show missing AD entitlement for required group(s)."
            )
            recommendations = [
                "Raise IIQ / access request for the required AD entitlement group(s).",
                "Required group(s): " + ", ".join(required_groups),
                "After access is granted, remap the share (example: net use Z: \\\\dev-windows-instance\\Finance /persistent:yes).",
            ]
        elif not required_groups:
            diagnosis_code = "insufficient_evidence"
            root_cause = "insufficient_evidence"
            summary = (
                "Share and folder exist, but required access groups could not be inferred from "
                "available ACL evidence."
            )
            recommendations = [
                "Confirm share/NTFS ACL group assignments on the target folder.",
                "Ensure Get-SmbShareAccess/Get-Acl outputs include explicit entitlement groups.",
            ]
        else:
            diagnosis_code = "access_expected"
            root_cause = "none"
            summary = "Folder exists and current ACL/group evidence indicates access should be available."
            recommendations = [
                "If access is still denied, capture exact client error text and timestamp for escalation.",
            ]

        effective_access_status = (
            "blocked_by_missing_entitlement"
            if diagnosis_code == "missing_entitlement"
            else ("unknown_due_to_ad_validation_gap" if ad_validation_blocked else "access_expected")
        )
        steps = [
            {
                "name": "UNC path validation",
                "status": "passed" if validation.get("ok") else "failed",
                "details": f"path_valid={validation.get('ok')}",
            },
            {
                "name": "Effective access evaluation",
                "status": "passed" if share_exists and folder_exists else "failed",
                "details": f"share_exists={share_exists}, folder_exists={folder_exists}, effective_access_status={effective_access_status}",
            },
            {
                "name": "Share entitlement verification",
                "status": "passed" if share_access else "warning",
                "details": f"share_acl_entries={len(share_access)}",
            },
            {
                "name": "NTFS entitlement verification",
                "status": "passed" if ntfs_permissions else "warning",
                "details": f"ntfs_acl_entries={len(ntfs_permissions)}",
            },
            {
                "name": "AD membership validation",
                "status": "passed" if ad_membership.get("ok") else "failed",
                "details": f"ad_status={ad_status}, query_host={ad_membership.get('query_host')}, matched_groups={','.join(matched_user_groups) if matched_user_groups else 'none'}",
            },
            {
                "name": "StealthAudit equivalent",
                "status": "not_configured",
                "details": "External entitlement audit system is not integrated in this environment; local AD evidence is used.",
            },
            {
                "name": "IIQ guidance",
                "status": "provided" if diagnosis_code == "missing_entitlement" else "not_applicable",
                "details": "Submit access request for required AD entitlement group(s)." if diagnosis_code == "missing_entitlement" else "IIQ guidance is not required for current diagnosis.",
            },
            {
                "name": "Mapping guidance",
                "status": "provided",
                "details": "Use net use Z: \\\\dev-windows-instance\\Finance /persistent:yes after entitlement is confirmed.",
            },
        ]

        return self._result(
            ok=True,
            action="sfs.check_access",
            summary=summary,
            steps=steps,
            details={
                "user": user,
                "ad_query_identity": ad_query_identity or user,
                "path": normalized_path,
                "server": server,
                "share": share_name,
                "subpath": subpath,
                "expected_access": expected_access,
                "path_valid": True,
                "share_exists": share_exists,
                "folder_exists": folder_exists,
                "path_exists": folder_exists,
                "required_groups": required_groups,
                "missing_required_groups": missing_required_groups,
                "user_ad_groups": ad_membership.get("user_ad_groups") or [],
                "user_groups": matched_user_groups,
                "share_permissions": {
                    "share_exists": share_exists,
                    "share_path": payload.get("share_path"),
                    "allowed_groups": share_required_groups,
                    "entries": share_access,
                },
                "ntfs_permissions": {
                    "folder_path": payload.get("folder_path"),
                    "required_groups": ntfs_required_groups,
                    "entries": ntfs_permissions,
                },
                "ad_membership_validation": {
                    "target_user": user,
                    "status": ad_status,
                    "query_host": ad_membership.get("query_host"),
                    "lookup_method": ad_membership.get("lookup_method"),
                    "ad_user": ad_membership.get("ad_user"),
                    "matched_groups": matched_user_groups,
                    "missing_required_groups": missing_required_groups,
                    "attempted_identities": ((ad_membership.get("raw_payload") or {}).get("attempted_identities") or []),
                    "error": ad_membership.get("error"),
                },
                "effective_access_evaluation": {
                    "method": "share_acl + ntfs_acl + ad_group_membership",
                    "status": effective_access_status,
                },
                "external_audit_step": {
                    "configured": False,
                    "note": "StealthAudit equivalent is not integrated; AD evidence used for entitlement validation.",
                },
                "root_cause": root_cause,
                "diagnosis_code": diagnosis_code,
                "expected_server": expected_server or None,
                "server_matches_expected": server_matches_expected,
            },
            evidence=[
                f"share_exists={share_exists}",
                f"folder_exists={folder_exists}",
                f"required_groups={','.join(required_groups) if required_groups else 'none'}",
                f"user_groups={','.join(matched_user_groups) if matched_user_groups else 'none'}",
                f"ad_status={ad_status}",
                f"diagnosis_code={diagnosis_code}",
            ],
            recommendations=recommendations,
        )

    def _winrm_guard(self, action: str) -> Optional[Dict[str, Any]]:
        if self.mode != "winrm":
            return None
        if self._is_winrm_configured():
            return None
        return self._result(
            ok=False,
            action=action,
            summary="WinRM mode is enabled but required WinRM configuration is incomplete.",
            details={
                "required_env": ["SFS_WINRM_HOST", "SFS_WINRM_USERNAME", "SFS_WINRM_PASSWORD"],
                "configured": {
                    "SFS_WINRM_HOST": bool(self.winrm_host),
                    "SFS_WINRM_USERNAME": bool(self.winrm_username),
                    "SFS_WINRM_PASSWORD": bool(self.winrm_password),
                },
            },
            recommendations=[
                "Set WinRM env vars or switch to SFS_MODE=mock for demo mode.",
                "Verify WinRM endpoint, credentials, and transport settings.",
            ],
        )

    def path_exists(self, path: str) -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        if not parsed["ok"]:
            return self._result(
                ok=False,
                action="sfs.path_exists",
                summary="Cannot verify path because UNC parsing failed.",
                details=parsed["details"],
                recommendations=parsed["recommendations"],
            )

        normalized = parsed["details"]["normalized_path"]
        if self.mode == "mock":
            folder = self._get_mock_folder(normalized)
            exists = folder is not None
            if not exists:
                # Share roots are valid even when folder metadata does not include them.
                share_root = parsed["details"]["share_root"]
                share = self._get_mock_share(parsed["details"]["server"], parsed["details"]["share"])
                exists = bool(share and share_root.lower() == self._normalize_unc(share["unc_root"]).lower())
            return self._result(
                ok=True,
                action="sfs.path_exists",
                summary="Path existence check completed (mock mode).",
                details={"path": normalized, "exists": exists},
                evidence=[f"path_exists={exists}"],
                recommendations=[] if exists else ["Verify folder path spelling and share hierarchy."],
            )

        guard = self._winrm_guard("sfs.path_exists")
        if guard:
            return guard

        script = f"$exists = Test-Path -LiteralPath '{normalized}'; $exists | ConvertTo-Json -Compress"
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.path_exists",
                summary="Path existence check failed over WinRM.",
                details={"path": normalized, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Validate WinRM rights to access target path and retry."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        exists = bool(payload) if isinstance(payload, bool) else str(payload).lower() == "true"
        return self._result(
            ok=True,
            action="sfs.path_exists",
            summary="Path existence check completed (winrm mode).",
            details={"path": normalized, "exists": exists},
            evidence=[f"path_exists={exists}"],
            recommendations=[] if exists else ["Check path correctness and backend share availability."],
        )

    def check_user_group_membership(self, user: str, groups: List[str]) -> Dict[str, Any]:
        normalized_groups = [g.strip() for g in (groups or []) if g and g.strip()]
        if self.mode == "mock":
            user_entry = self._get_mock_user(user)
            if not user_entry:
                return self._result(
                    ok=False,
                    action="sfs.check_group_membership",
                    summary="User was not found in mock identity dataset.",
                    details={"user": user, "requested_groups": normalized_groups},
                    recommendations=["Provide a known demo user from knowledge/sfs/users.json."],
                )
            user_groups = user_entry.get("groups", [])
            matched = sorted(set(user_groups).intersection(normalized_groups))
            missing = sorted(set(normalized_groups) - set(user_groups))
            return self._result(
                ok=True,
                action="sfs.check_group_membership",
                summary="Group membership check completed (mock mode).",
                details={
                    "user": user_entry.get("user"),
                    "user_groups": user_groups,
                    "requested_groups": normalized_groups,
                    "matched_groups": matched,
                    "missing_groups": missing,
                    "is_member": len(matched) > 0,
                },
                evidence=[f"matched_groups={','.join(matched) if matched else 'none'}"],
                recommendations=[] if matched else ["Request entitlement group assignment through IAM/AD workflow."],
            )

        guard = self._winrm_guard("sfs.check_group_membership")
        if guard:
            return guard

        ad_guard = self._ad_guard("sfs.check_group_membership")
        if ad_guard:
            if not self.allow_local_group_fallback:
                return ad_guard
            return self._result(
                ok=True,
                action="sfs.check_group_membership",
                summary="AD validation is unavailable and local-group fallback is enabled, but fallback evidence is not authoritative.",
                details={
                    "user": user,
                    "requested_groups": normalized_groups,
                    "membership_verdict": "fallback_not_authoritative",
                    "identity_source": self.identity_source,
                    "ad_query_mode": self.ad_query_mode,
                },
                recommendations=[
                    "Disable fallback for strict enterprise validation or enable AD cmdlets on AD query host.",
                ],
            )

        ad_membership = self._collect_ad_membership_winrm(
            user=user,
            ad_query_identity=user,
            required_groups=normalized_groups,
        )
        matched = ad_membership.get("matched_groups") or []
        missing = ad_membership.get("missing_required_groups") or []
        if not ad_membership.get("ok"):
            return self._result(
                ok=False,
                action="sfs.check_group_membership",
                summary="AD-backed group membership check could not be completed.",
                details={
                    "user": user,
                    "requested_groups": normalized_groups,
                    "ad_status": ad_membership.get("status"),
                    "query_host": ad_membership.get("query_host"),
                    "error": ad_membership.get("error"),
                },
                evidence=ad_membership.get("evidence") or [],
                recommendations=[
                    "Validate AD cmdlet availability and AD user lookup identity.",
                ],
            )

        return self._result(
            ok=True,
            action="sfs.check_group_membership",
            summary="AD-backed group membership check completed (winrm mode).",
            details={
                "user": user or self.winrm_username,
                "requested_groups": normalized_groups,
                "matched_groups": matched,
                "missing_groups": missing,
                "is_member": len(matched) > 0,
                "ad_status": ad_membership.get("status"),
                "query_host": ad_membership.get("query_host"),
                "user_ad_groups": ad_membership.get("user_ad_groups") or [],
            },
            evidence=ad_membership.get("evidence") or [f"matched_groups={','.join(matched) if matched else 'none'}"],
            recommendations=[] if matched else ["User is not in required AD group(s); route IIQ/access request guidance."],
        )

    def check_share_permissions(self, user: str, path: str, expected_access: str = "read") -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        if not parsed["ok"]:
            return self._result(
                ok=False,
                action="sfs.check_share_permissions",
                summary="Cannot check share permissions because UNC parsing failed.",
                details=parsed["details"],
                recommendations=parsed["recommendations"],
            )

        normalized = parsed["details"]["normalized_path"]
        expected_access = (expected_access or "read").lower()
        if self.mode == "mock":
            permission = self._best_permission_record(normalized)
            user_entry = self._get_mock_user(user)
            if not permission or not user_entry:
                return self._result(
                    ok=False,
                    action="sfs.check_share_permissions",
                    summary="Insufficient mock data for share permission check.",
                    details={"path": normalized, "user": user},
                    recommendations=["Ensure user and path exist in mock datasets."],
                )
            share_access = permission.get("share_access", {})
            allowed_groups = share_access.get("modify_groups" if expected_access == "modify" else "read_groups", [])
            user_groups = user_entry.get("groups", [])
            matched = sorted(set(user_groups).intersection(allowed_groups))
            allowed = len(matched) > 0
            return self._result(
                ok=True,
                action="sfs.check_share_permissions",
                summary="Share permission check completed (mock mode).",
                details={
                    "path": normalized,
                    "user": user_entry.get("user"),
                    "expected_access": expected_access,
                    "allowed": allowed,
                    "allowed_groups": allowed_groups,
                    "user_groups": user_groups,
                    "matched_groups": matched,
                },
                evidence=[f"share_allowed={allowed}"],
                recommendations=[] if allowed else ["User is missing required share-level entitlement group."],
            )

        guard = self._winrm_guard("sfs.check_share_permissions")
        if guard:
            return guard

        share_name = parsed["details"]["share"]
        script = (
            f"if (Get-Command Get-SmbShareAccess -ErrorAction SilentlyContinue) {{ "
            f"Get-SmbShareAccess -Name '{share_name}' | "
            "Select-Object Name,AccountName,AccessControlType,AccessRight | "
            "ConvertTo-Json -Depth 4 -Compress "
            "} else { "
            "\"{\\\"cmdlet_missing\\\":true}\" "
            "}"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.check_share_permissions",
                summary="Share permission query failed over WinRM.",
                details={"share": share_name, "path": normalized, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Check SMB cmdlet availability and WinRM rights on target host."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        if isinstance(payload, dict) and payload.get("cmdlet_missing"):
            return self._result(
                ok=True,
                action="sfs.check_share_permissions",
                summary="Share permission cmdlet is unavailable on remote host.",
                details={
                    "share": share_name,
                    "path": normalized,
                    "allowed": None,
                    "limitation": "Get-SmbShareAccess is unavailable.",
                },
                recommendations=[
                    "Use Server Manager/SMB feature set or fallback to manual share ACL validation.",
                ],
            )

        entries = payload if isinstance(payload, list) else ([payload] if payload else [])
        allow_entries = [e for e in entries if str(e.get("AccessControlType", "")).lower() == "allow"]
        user_key = (user or "").lower()
        allowed = any(user_key and user_key in str(e.get("AccountName", "")).lower() for e in allow_entries)
        return self._result(
            ok=True,
            action="sfs.check_share_permissions",
            summary="Share permission check completed (winrm mode).",
            details={
                "share": share_name,
                "path": normalized,
                "user": user,
                "allowed": allowed,
                "share_access_entries": allow_entries,
            },
            evidence=[f"share_allow_entries={len(allow_entries)}"],
            recommendations=[] if allowed else ["Target user/group was not matched in share ACL output; validate account naming and AD group mapping."],
        )

    def check_ntfs_permissions(self, user: str, path: str, expected_access: str = "read") -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        if not parsed["ok"]:
            return self._result(
                ok=False,
                action="sfs.check_ntfs_permissions",
                summary="Cannot check NTFS permissions because UNC parsing failed.",
                details=parsed["details"],
                recommendations=parsed["recommendations"],
            )

        normalized = parsed["details"]["normalized_path"]
        expected_access = (expected_access or "read").lower()
        if self.mode == "mock":
            permission = self._best_permission_record(normalized)
            user_entry = self._get_mock_user(user)
            if not permission or not user_entry:
                return self._result(
                    ok=False,
                    action="sfs.check_ntfs_permissions",
                    summary="Insufficient mock data for NTFS permission check.",
                    details={"path": normalized, "user": user},
                    recommendations=["Ensure user and path exist in mock datasets."],
                )

            ntfs_access = permission.get("ntfs_access", {})
            required_groups = ntfs_access.get("modify_groups" if expected_access == "modify" else "read_groups", [])
            user_groups = user_entry.get("groups", [])
            matched = sorted(set(user_groups).intersection(required_groups))
            allowed = len(matched) > 0
            return self._result(
                ok=True,
                action="sfs.check_ntfs_permissions",
                summary="NTFS permission check completed (mock mode).",
                details={
                    "path": normalized,
                    "user": user_entry.get("user"),
                    "expected_access": expected_access,
                    "allowed": allowed,
                    "required_groups": required_groups,
                    "user_groups": user_groups,
                    "matched_groups": matched,
                },
                evidence=[f"ntfs_allowed={allowed}"],
                recommendations=[] if allowed else ["NTFS permission mismatch detected; request folder ACL review."],
            )

        guard = self._winrm_guard("sfs.check_ntfs_permissions")
        if guard:
            return guard

        script = (
            f"try {{ "
            f"$acl = Get-Acl -LiteralPath '{normalized}'; "
            "$acl.Access | Select-Object IdentityReference,FileSystemRights,AccessControlType,IsInherited | "
            "ConvertTo-Json -Depth 5 -Compress "
            "} catch { "
            "Write-Output ($_ | Out-String) ; exit 1 "
            "}"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.check_ntfs_permissions",
                summary="NTFS ACL retrieval failed over WinRM.",
                details={"path": normalized, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Validate ACL read permissions and confirm path is reachable from WinRM host."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        entries = payload if isinstance(payload, list) else ([payload] if payload else [])
        user_key = (user or "").lower()
        allowed_entries = [e for e in entries if str(e.get("AccessControlType", "")).lower() == "allow"]
        user_matches = [e for e in allowed_entries if user_key and user_key in str(e.get("IdentityReference", "")).lower()]
        allowed = len(user_matches) > 0
        return self._result(
            ok=True,
            action="sfs.check_ntfs_permissions",
            summary="NTFS permission check completed (winrm mode).",
            details={
                "path": normalized,
                "user": user,
                "allowed": allowed,
                "ntfs_allow_entries": allowed_entries[:50],
                "user_matches": user_matches,
            },
            evidence=[f"ntfs_allow_entries={len(allowed_entries)}"],
            recommendations=[] if allowed else ["No direct NTFS allow entry matched target user; validate group-based ACLs."],
        )

    def get_folder_metadata(self, path: str) -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        if not parsed["ok"]:
            return self._result(
                ok=False,
                action="sfs.get_folder_metadata",
                summary="Cannot retrieve metadata because UNC parsing failed.",
                details=parsed["details"],
                recommendations=parsed["recommendations"],
            )
        normalized = parsed["details"]["normalized_path"]

        if self.mode == "mock":
            folder = self._get_mock_folder(normalized)
            share = self._get_mock_share(parsed["details"]["server"], parsed["details"]["share"])
            if not folder and not share:
                return self._result(
                    ok=False,
                    action="sfs.get_folder_metadata",
                    summary="Folder metadata was not found in mock data.",
                    details={"path": normalized},
                    recommendations=["Check if the path exists in knowledge/sfs/folders.json."],
                )
            details = {
                "path": normalized,
                "folder_metadata": folder,
                "share_metadata": share,
            }
            return self._result(
                ok=True,
                action="sfs.get_folder_metadata",
                summary="Folder metadata lookup completed (mock mode).",
                details=details,
                evidence=[f"owner={((folder or {}).get('owner') or (share or {}).get('owner') or 'unknown')}"],
            )

        guard = self._winrm_guard("sfs.get_folder_metadata")
        if guard:
            return guard

        script = (
            f"try {{ "
            f"$item = Get-Item -LiteralPath '{normalized}' -ErrorAction Stop; "
            f"$acl = Get-Acl -LiteralPath '{normalized}' -ErrorAction Stop; "
            "[PSCustomObject]@{ FullName=$item.FullName; Name=$item.Name; Owner=$acl.Owner; LastWriteTime=$item.LastWriteTime } | "
            "ConvertTo-Json -Depth 4 -Compress "
            "} catch { "
            "Write-Output ($_ | Out-String); exit 1 "
            "}"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.get_folder_metadata",
                summary="Folder metadata retrieval failed over WinRM.",
                details={"path": normalized, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Confirm path existence and ACL read permissions on target host."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        return self._result(
            ok=True,
            action="sfs.get_folder_metadata",
            summary="Folder metadata lookup completed (winrm mode).",
            details={"path": normalized, "folder_metadata": payload},
            evidence=[f"owner={((payload or {}).get('Owner') if isinstance(payload, dict) else 'unknown')}"],
        )

    def test_dns(self, server: str) -> Dict[str, Any]:
        target = (server or self.default_server or "").strip()
        if not target:
            return self._result(
                ok=False,
                action="sfs.test_dns",
                summary="DNS test requires a server name.",
                recommendations=["Provide server (for example fs01 or fs01.corp.local)."],
            )

        if self.mode == "mock":
            shares = self._load_mock_json("shares.json")
            match = next(
                (s for s in shares if target.lower() in {s.get("server", "").lower(), s.get("fqdn", "").lower(), s.get("ip", "").lower()}),
                None,
            )
            if not match:
                return self._result(
                    ok=True,
                    action="sfs.test_dns",
                    summary="DNS test completed (mock mode): server not found in known records.",
                    details={"server": target, "resolved": False},
                    recommendations=["Use known server names from demo dataset."],
                )

            short_name_flaky = target.lower() == match.get("server", "").lower()
            return self._result(
                ok=True,
                action="sfs.test_dns",
                summary="DNS test completed (mock mode).",
                details={
                    "server": target,
                    "resolved": True,
                    "fqdn": match.get("fqdn"),
                    "ip": match.get("ip"),
                    "short_name_flaky": short_name_flaky,
                },
                evidence=[f"dns_resolved_ip={match.get('ip')}"],
                recommendations=(
                    ["Use FQDN or IP fallback for remote users to reduce short-name DNS instability."]
                    if short_name_flaky
                    else []
                ),
            )

        guard = self._winrm_guard("sfs.test_dns")
        if guard:
            return guard

        script = (
            f"if (Get-Command Resolve-DnsName -ErrorAction SilentlyContinue) {{ "
            f"Resolve-DnsName '{target}' -ErrorAction SilentlyContinue | "
            "Select-Object Name,Type,IPAddress | ConvertTo-Json -Depth 4 -Compress "
            "} else { "
            f"nslookup '{target}' "
            "}"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.test_dns",
                summary="DNS test failed over WinRM.",
                details={"server": target, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Validate DNS tooling availability and network reachability from the WinRM host."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        resolved = bool(payload)
        return self._result(
            ok=True,
            action="sfs.test_dns",
            summary="DNS test completed (winrm mode).",
            details={"server": target, "resolved": resolved, "raw_dns": payload},
            evidence=[f"dns_resolved={resolved}"],
            recommendations=[] if resolved else ["Try FQDN or IP fallback and confirm DNS server configuration."],
        )

    def test_connectivity(self, server: str) -> Dict[str, Any]:
        target = (server or self.default_server or "").strip()
        if not target:
            return self._result(
                ok=False,
                action="sfs.test_connectivity",
                summary="Connectivity test requires a server name.",
                recommendations=["Provide server (for example fs01)."],
            )

        if self.mode == "mock":
            reachable = target.lower().startswith("fs01")
            return self._result(
                ok=True,
                action="sfs.test_connectivity",
                summary="Connectivity test completed (mock mode).",
                details={"server": target, "reachable": reachable},
                evidence=[f"ping_reachable={reachable}"],
                recommendations=[] if reachable else ["Verify VPN/corporate network connectivity and server routing."],
            )

        guard = self._winrm_guard("sfs.test_connectivity")
        if guard:
            return guard

        script = f"$ok = Test-Connection -ComputerName '{target}' -Count 1 -Quiet; $ok | ConvertTo-Json -Compress"
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.test_connectivity",
                summary="Connectivity test failed over WinRM.",
                details={"server": target, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Validate ICMP policy/firewall and host availability."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        reachable = bool(payload) if isinstance(payload, bool) else str(payload).lower() == "true"
        return self._result(
            ok=True,
            action="sfs.test_connectivity",
            summary="Connectivity test completed (winrm mode).",
            details={"server": target, "reachable": reachable},
            evidence=[f"ping_reachable={reachable}"],
            recommendations=[] if reachable else ["Server is not ping-reachable from WinRM host; validate routing, firewall, or VPN path."],
        )

    def check_drive_mapping(
        self,
        user: str,
        drive_letter: Optional[str] = None,
        path: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.mode == "mock":
            records = self._load_mock_json("mappings.json")
            user_key = (user or "").lower()
            path_key = self._normalize_unc(path or "").lower()
            letter_key = (drive_letter or "").replace(":", "").upper()
            match = None
            for item in records:
                if item.get("user", "").lower() != user_key:
                    continue
                item_path = self._normalize_unc(item.get("path", "")).lower()
                item_letter = str(item.get("drive_letter", "")).upper()
                if path_key and item_path != path_key:
                    continue
                if letter_key and item_letter != letter_key:
                    continue
                match = item
                break

            if not match:
                return self._result(
                    ok=True,
                    action="sfs.check_mapping_issue",
                    summary="No mapping record matched this user/path in mock dataset.",
                    details={
                        "user": user,
                        "drive_letter": letter_key or None,
                        "path": path,
                        "mapped": None,
                        "diagnosis_code": "mapping_record_not_found",
                    },
                    recommendations=[
                        "Collect drive letter and UNC path from user.",
                        "Run DNS and connectivity checks if issue persists.",
                    ],
                )

            mapped = bool(match.get("mapped"))
            issue = match.get("issue")
            diagnosis_code = "mapping_ok" if mapped else (issue or "mapping_issue_detected")
            recs = []
            if issue == "dns_resolution_flaky":
                recs = [
                    "Use FQDN instead of short hostname.",
                    "Retry mapping with explicit command and non-persistent mode first.",
                ]
            elif issue == "missing_entitlement":
                recs = ["User is missing required entitlement group; request access before remapping."]
            elif issue == "ntfs_mismatch":
                recs = ["Share mapping works but effective NTFS permission blocks requested operation; escalate ACL review."]

            return self._result(
                ok=True,
                action="sfs.check_mapping_issue",
                summary="Drive mapping diagnosis completed (mock mode).",
                details={
                    "user": user,
                    "drive_letter": match.get("drive_letter"),
                    "path": match.get("path"),
                    "mapped": mapped,
                    "issue": issue,
                    "diagnosis_code": diagnosis_code,
                    "recommended_server": match.get("recommended_server"),
                    "recommended_ip": match.get("recommended_ip"),
                },
                evidence=[f"mapping_issue={issue or 'none'}"],
                recommendations=recs,
            )

        guard = self._winrm_guard("sfs.check_mapping_issue")
        if guard:
            return guard

        script = (
            "$psdrives = Get-PSDrive -PSProvider FileSystem | "
            "Select-Object Name,Root,DisplayRoot,Description; "
            "$netuse = cmd /c net use; "
            "[PSCustomObject]@{ drives=$psdrives; net_use=$netuse } | ConvertTo-Json -Depth 6 -Compress"
        )
        ps = self._winrm_client().run_ps(script)
        if not ps["ok"]:
            return self._result(
                ok=False,
                action="sfs.check_mapping_issue",
                summary="Drive mapping check failed over WinRM.",
                details={"user": user, "path": path, "drive_letter": drive_letter, "winrm_error": ps.get("error")},
                evidence=[ps.get("stderr", ""), ps.get("stdout", "")],
                recommendations=["Validate session rights and collect 'net use' output manually if needed."],
            )

        payload = self._json_or_text(ps.get("stdout", ""))
        return self._result(
            ok=True,
            action="sfs.check_mapping_issue",
            summary="Drive mapping diagnosis completed (winrm mode).",
            details={
                "user": user,
                "path": path,
                "drive_letter": drive_letter,
                "mapping_snapshot": payload,
            },
            evidence=["Collected Get-PSDrive and net use output from remote host."],
            recommendations=[
                "Compare expected path and drive letter against mapping snapshot.",
                "If mapping is unstable, test DNS resolution and connectivity next.",
            ],
        )

    def suggest_mapping_command(self, path: str, drive_letter: Optional[str] = None) -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        if not parsed["ok"]:
            return self._result(
                ok=False,
                action="sfs.suggest_net_use",
                summary="Cannot build mapping command because UNC parsing failed.",
                details=parsed["details"],
                recommendations=parsed["recommendations"],
            )

        normalized = parsed["details"]["normalized_path"]
        drive = (drive_letter or "").replace(":", "").upper()
        if not drive:
            share = self._get_mock_share(parsed["details"]["server"], parsed["details"]["share"]) if self.mode == "mock" else None
            drive = str((share or {}).get("default_drive_letter") or "Z").upper()

        command = f'net use {drive}: "{normalized}" /persistent:no'
        recommendations = [
            "Run the command in an elevated command prompt if policy requires it.",
            "If short hostname fails, retry with FQDN or IP form of the UNC path.",
        ]
        return self._result(
            ok=True,
            action="sfs.suggest_net_use",
            summary="Generated drive mapping command guidance.",
            details={
                "path": normalized,
                "drive_letter": drive,
                "command": command,
                "read_only_mode": not self.enable_write_actions,
            },
            evidence=[command],
            recommendations=recommendations,
        )

    def get_entitlement_details(self, user: str, path: str) -> Dict[str, Any]:
        metadata = self.get_folder_metadata(path)
        share = self.check_share_permissions(user=user, path=path, expected_access="read")
        ntfs = self.check_ntfs_permissions(user=user, path=path, expected_access="read")
        group_candidates: List[str] = []

        if metadata.get("details", {}).get("folder_metadata", {}).get("access_group"):
            group_candidates.append(metadata["details"]["folder_metadata"]["access_group"])
        if share.get("details", {}).get("allowed_groups"):
            group_candidates.extend(share["details"]["allowed_groups"])

        group_candidates = sorted({g for g in group_candidates if g})
        membership = self.check_user_group_membership(user=user, groups=group_candidates)
        return self._result(
            ok=metadata.get("ok", False) and share.get("ok", False) and ntfs.get("ok", False),
            action="sfs.get_entitlement_details",
            summary="Entitlement detail lookup completed.",
            details={
                "user": user,
                "path": path,
                "folder_metadata": metadata.get("details"),
                "share_check": share.get("details"),
                "ntfs_check": ntfs.get("details"),
                "membership_check": membership.get("details"),
            },
            evidence=[
                f"metadata_ok={metadata.get('ok')}",
                f"share_ok={share.get('ok')}",
                f"ntfs_ok={ntfs.get('ok')}",
            ],
            recommendations=[
                "If membership is missing, route AD group request.",
                "If share/NTFS mismatch exists, escalate to file-share admin with ACL evidence.",
            ],
        )

    def answer_faq(self, question: str, path: Optional[str] = None) -> Dict[str, Any]:
        faq_entries = self._load_mock_json("faq.json") if self.mode == "mock" else []
        q = (question or "").strip().lower()
        if not q:
            return self._result(
                ok=False,
                action="sfs.answer_faq",
                summary="FAQ question text is required.",
                recommendations=["Provide a shared-drive enquiry question."],
            )

        matched = None
        for entry in faq_entries:
            if any(pattern in q for pattern in entry.get("question_patterns", [])):
                matched = entry
                break

        answer = (matched or {}).get("answer_template") or "Use SFS diagnostics to validate access, entitlement, and mapping conditions."
        contextual = {}
        if path and ("owner" in q or "owns" in q or "custodian" in q):
            metadata = self.get_folder_metadata(path)
            contextual["metadata"] = metadata.get("details")
            if metadata.get("ok"):
                folder_meta = metadata.get("details", {}).get("folder_metadata") or {}
                owner = folder_meta.get("owner")
                custodian = folder_meta.get("custodian")
                if owner or custodian:
                    answer = f"Owner: {owner or 'unknown'}, Custodian: {custodian or 'unknown'}."

        return self._result(
            ok=True,
            action="sfs.answer_faq",
            summary="SFS enquiry/help response generated.",
            details={"question": question, "answer": answer, "path": path, "context": contextual},
            evidence=[f"faq_matched={bool(matched)}"],
            recommendations=[
                "Use entitlement lookup for exact group and owner routing details when needed.",
            ],
        )

    def check_access(
        self,
        user: str,
        path: str,
        expected_access: str = "read",
        ad_query_identity: str = "",
    ) -> Dict[str, Any]:
        if self.mode == "winrm":
            return self._check_access_winrm(
                user=user,
                path=path,
                expected_access=expected_access,
                ad_query_identity=ad_query_identity,
            )

        expected_access = (expected_access or "read").lower()
        validation = self.validate_unc_path(path)
        normalized_path = ((validation.get("details") or {}).get("normalized_path") or path or "").strip()
        parsed = self.parse_unc_path(normalized_path)
        server = (parsed.get("details") or {}).get("server")
        share_name = (parsed.get("details") or {}).get("share")

        if not validation["ok"]:
            return self._result(
                ok=True,
                action="sfs.check_access",
                summary="Access diagnosis completed: UNC path format is invalid.",
                details={
                    "user": user,
                    "path": path,
                    "server": server,
                    "share": share_name,
                    "expected_access": expected_access,
                    "path_valid": False,
                    "path_exists": False,
                    "folder_exists": False,
                    "share_exists": False,
                    "required_groups": [],
                    "user_groups": [],
                    "share_permissions": None,
                    "ntfs_permissions": None,
                    "root_cause": "invalid_unc_path",
                    "diagnosis_code": "invalid_unc_path",
                    "validation": validation.get("details"),
                },
                evidence=validation.get("evidence", []),
                recommendations=validation.get("recommendations", []),
            )

        exists = self.path_exists(normalized_path)
        if not exists.get("ok"):
            return self._result(
                ok=False,
                action="sfs.check_access",
                summary="Access diagnosis failed because path existence check could not complete.",
                details={
                    "user": user,
                    "path": normalized_path,
                    "server": server,
                    "share": share_name,
                    "expected_access": expected_access,
                    "path_valid": True,
                    "path_exists": False,
                    "root_cause": "insufficient_evidence",
                    "diagnosis_code": "insufficient_evidence",
                    "path_exists_check": exists,
                },
                evidence=exists.get("evidence", []),
                recommendations=exists.get("recommendations", []),
            )

        path_exists = bool((exists.get("details") or {}).get("exists"))
        share_exists = None
        if self.mode == "mock" and server and share_name:
            share_exists = bool(self._get_mock_share(server, share_name))
        if not path_exists:
            return self._result(
                ok=True,
                action="sfs.check_access",
                summary="Access diagnosis completed: target folder path does not exist.",
                details={
                    "user": user,
                    "path": normalized_path,
                    "server": server,
                    "share": share_name,
                    "expected_access": expected_access,
                    "path_valid": True,
                    "path_exists": False,
                    "folder_exists": False,
                    "share_exists": share_exists,
                    "required_groups": [],
                    "user_groups": [],
                    "share_permissions": None,
                    "ntfs_permissions": None,
                    "root_cause": "path_not_found",
                    "diagnosis_code": "path_not_found",
                    "path_exists_check": exists.get("details"),
                },
                evidence=exists.get("evidence", []),
                recommendations=["Validate share/path spelling and confirm folder provisioning."],
            )

        share = self.check_share_permissions(user=user, path=normalized_path, expected_access=expected_access)
        ntfs = self.check_ntfs_permissions(user=user, path=normalized_path, expected_access=expected_access)

        share_required = (share.get("details") or {}).get("allowed_groups") or []
        ntfs_required = (ntfs.get("details") or {}).get("required_groups") or []
        required_groups = sorted({g for g in [*share_required, *ntfs_required] if isinstance(g, str) and g.strip()})

        membership = self.check_user_group_membership(user=user, groups=required_groups)
        membership_details = membership.get("details") or {}

        user_groups = membership_details.get("user_groups") or []
        share_allowed = (share.get("details") or {}).get("allowed")
        ntfs_allowed = (ntfs.get("details") or {}).get("allowed")
        membership_known = "is_member" in membership_details
        membership_allowed = membership_details.get("is_member")
        membership_limited = membership_details.get("membership_verdict") == "unknown_for_target_user"

        diagnosis_code = "access_expected"
        root_cause = "none"
        summary = "Access/security diagnosis completed."
        recommendations: List[str] = []

        if not share.get("ok") or not ntfs.get("ok") or not membership.get("ok"):
            diagnosis_code = "insufficient_evidence"
            root_cause = "insufficient_evidence"
            summary = "Access diagnosis completed with limited evidence from one or more checks."
            recommendations = [
                "Re-run diagnostics with complete share/NTFS/membership visibility.",
                "If in winrm mode, verify remote permissions and AD query capability.",
            ]
        elif share_allowed is False:
            diagnosis_code = "missing_entitlement"
            root_cause = "missing_entitlement"
            summary = (
                "Folder exists and permissions are configured, but the user is missing required entitlement group membership."
            )
            recommendations = [
                "Raise access request / grant approved entitlement group membership.",
                "Required group(s): " + (", ".join(required_groups) if required_groups else "as per share policy"),
            ]
        elif ntfs_allowed is False:
            diagnosis_code = "ntfs_mismatch"
            root_cause = "permission_mismatch"
            summary = "Share access looks configured, but NTFS permissions block requested access."
            recommendations = [
                "Request ACL review for NTFS permission alignment on the target folder.",
            ]
        elif membership_limited:
            diagnosis_code = "insufficient_evidence"
            root_cause = "insufficient_evidence"
            summary = "Membership evidence is limited in current execution context."
            recommendations = [
                "Validate entitlement group membership in AD/Entra with directory query tooling.",
            ]
        elif membership_known and membership_allowed is False:
            diagnosis_code = "group_membership_missing"
            root_cause = "missing_entitlement"
            summary = (
                "Folder exists and permissions are configured, but the user is not a member of required access groups."
            )
            recommendations = [
                "Raise access request / grant approved entitlement group membership.",
                "Required group(s): " + (", ".join(required_groups) if required_groups else "as per folder policy"),
            ]
        else:
            diagnosis_code = "access_expected"
            root_cause = "none"
            summary = "Folder exists and current permission evidence indicates access should be available."
            recommendations = [
                "If access is still denied, capture exact error text and client context for deeper investigation.",
            ]

        return self._result(
            ok=True,
            action="sfs.check_access",
            summary=summary,
            details={
                "user": user,
                "path": normalized_path,
                "server": server,
                "share": share_name,
                "expected_access": expected_access,
                "path_valid": True,
                "path_exists": path_exists,
                "folder_exists": path_exists,
                "share_exists": share_exists,
                "required_groups": required_groups,
                "user_groups": user_groups,
                "share_permissions": share.get("details"),
                "ntfs_permissions": ntfs.get("details"),
                "membership_check": membership_details,
                "root_cause": root_cause,
                "diagnosis_code": diagnosis_code,
                # backward-compatible keys used by existing verifier/tests
                "path_exists_check": exists.get("details"),
                "share_check": share.get("details"),
                "ntfs_check": ntfs.get("details"),
            },
            evidence=[
                f"path_exists={path_exists}",
                f"share_allowed={share_allowed}",
                f"ntfs_allowed={ntfs_allowed}",
                f"diagnosis_code={diagnosis_code}",
            ],
            recommendations=recommendations,
        )

    def collect_escalation_artifacts(self, user: str, path: str) -> Dict[str, Any]:
        parsed = self.parse_unc_path(path)
        server = parsed.get("details", {}).get("server") if parsed.get("ok") else self.default_server
        dns = self.test_dns(server or "")
        connectivity = self.test_connectivity(server or "")
        access = self.check_access(
            user=user,
            path=path,
            expected_access="read",
            ad_query_identity=user,
        )
        mapping = self.check_drive_mapping(user=user, path=path)
        return self._result(
            ok=True,
            action="sfs.collect_escalation_artifacts",
            summary="Collected escalation artifact package for SFS issue.",
            details={
                "user": user,
                "path": path,
                "parsed_path": parsed.get("details"),
                "dns_check": dns.get("details"),
                "connectivity_check": connectivity.get("details"),
                "access_diagnosis": access.get("details"),
                "mapping_diagnosis": mapping.get("details"),
            },
            evidence=[
                "Included UNC parsing, DNS, connectivity, access, and mapping diagnostics.",
            ],
            recommendations=[
                "Attach this artifact package to infrastructure escalation ticket.",
                "Include exact user timestamp and client hostname when escalating.",
            ],
        )

    def execute(self, action_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches SFS actions to the proper read-only diagnostic routine."""
        self._refresh_runtime_settings()
        action_key = (action_name or "").strip()
        if action_key.startswith("sfs_"):
            action_key = action_key.replace("sfs_", "sfs.", 1)

        params = params or {}
        user_resolution = self._resolve_target_user(params)
        user = user_resolution.get("user") or ""
        ad_query_identity = user_resolution.get("ad_query_identity") or user
        path = params.get("unc_path") or params.get("path")
        expected_access = params.get("expected_access", "read")
        drive_letter = params.get("drive_letter")
        groups = params.get("groups") or params.get("required_groups") or []
        server = params.get("server")
        question = params.get("question") or params.get("user_question") or params.get("query")

        dispatch = {
            "sfs.validate_unc_path": lambda: self.validate_unc_path(path or ""),
            "sfs.check_access": lambda: self.check_access(
                user=user or "",
                path=path or "",
                expected_access=expected_access,
                ad_query_identity=ad_query_identity,
            ),
            "sfs.check_share_permissions": lambda: self.check_share_permissions(user=user or "", path=path or "", expected_access=expected_access),
            "sfs.check_ntfs_permissions": lambda: self.check_ntfs_permissions(user=user or "", path=path or "", expected_access=expected_access),
            "sfs.check_group_membership": lambda: self.check_user_group_membership(user=user or "", groups=groups),
            "sfs.get_entitlement_details": lambda: self.get_entitlement_details(user=user or "", path=path or ""),
            "sfs.answer_faq": lambda: self.answer_faq(question=question or "", path=path),
            "sfs.test_dns": lambda: self.test_dns(server=server or (self.parse_unc_path(path or "").get("details", {}).get("server")) or ""),
            "sfs.test_connectivity": lambda: self.test_connectivity(server=server or (self.parse_unc_path(path or "").get("details", {}).get("server")) or ""),
            "sfs.check_mapping_issue": lambda: self.check_drive_mapping(user=user or "", drive_letter=drive_letter, path=path),
            "sfs.suggest_net_use": lambda: self.suggest_mapping_command(path=path or "", drive_letter=drive_letter),
            "sfs.collect_escalation_artifacts": lambda: self.collect_escalation_artifacts(user=user or "", path=path or ""),
            # Backward compatibility
            "sfs.validate_drive_mapping": lambda: self.check_drive_mapping(user=user or "", drive_letter=drive_letter, path=path),
            "sfs.parse_unc_path": lambda: self.parse_unc_path(path or ""),
            "sfs.get_folder_metadata": lambda: self.get_folder_metadata(path or ""),
        }

        user_required_actions = {
            "sfs.check_access",
            "sfs.check_share_permissions",
            "sfs.check_ntfs_permissions",
            "sfs.check_group_membership",
            "sfs.get_entitlement_details",
            "sfs.check_mapping_issue",
            "sfs.collect_escalation_artifacts",
            "sfs.validate_drive_mapping",
        }
        if action_key in user_required_actions and not user:
            return self._result(
                ok=False,
                action=action_key,
                summary="Target user identity is missing for SFS entitlement/access diagnosis.",
                details={
                    "diagnosis_code": "missing_target_user_identity",
                    "resolution_order": [
                        "session_identity_context_default",
                        "explicit_action_param_override",
                        "prompt_user_override",
                    ],
                    "identity_resolution_source": user_resolution.get("source"),
                    "required_fields": [
                        "identity_context.sam_account_name",
                        "identity_context.windows_account_name",
                        "identity_context.primary_email/upn",
                        "target_user/target_email/target_upn",
                    ],
                },
                recommendations=[
                    "Provide target_user (SAM/account name) or include identity_context with sam_account_name.",
                    "If only UPN/email is available, set SFS_WINDOWS_ACCOUNT_MAP_MODE and optional SFS_WINDOWS_ACCOUNT_DOMAIN_PREFIX for account mapping.",
                ],
            )

        handler = dispatch.get(action_key)
        if not handler:
            return self._result(
                ok=False,
                action=action_key or "unknown",
                summary="Unsupported SFS action.",
                details={"available_actions": sorted(dispatch.keys())},
                recommendations=["Select one of the registered SFS actions or update action registry mapping."],
            )

        try:
            result = handler()
            if action_key in user_required_actions and isinstance(result, dict):
                details = result.get("details")
                if isinstance(details, dict):
                    details.setdefault("resolved_target_user", user)
                    details.setdefault("identity_resolution_source", user_resolution.get("source"))
                    details.setdefault(
                        "checked_logged_in_user_by_default",
                        user_resolution.get("source") == "session_identity_context_default",
                    )
            return result
        except FileNotFoundError as exc:
            return self._result(
                ok=False,
                action=action_key,
                summary="SFS mock dataset is missing required files.",
                details={"error": str(exc), "mock_data_dir": self._resolve_mock_data_dir()},
                recommendations=[
                    "Set SFS_MOCK_DATA_DIR to a valid dataset directory.",
                    "Use provided collab_chat/knowledge/sfs dataset for baseline demos.",
                ],
            )
        except Exception as exc:
            logger.exception("SFS adapter execution error for action %s", action_key)
            return self._result(
                ok=False,
                action=action_key,
                summary=f"SFS action execution failed: {exc}",
                details={"error": str(exc)},
                recommendations=[
                    "Review adapter logs and input payload.",
                    "If in winrm mode, validate WinRM connectivity and permissions.",
                ],
            )


sfs_adapter = SFSAdapter()
