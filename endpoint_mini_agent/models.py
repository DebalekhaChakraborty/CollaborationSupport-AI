from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class MiniAgentCommand:
    command_id: str
    action: str
    requested_by: str
    timestamp: str
    params: Dict[str, Any] = field(default_factory=dict)
    target_user: Optional[str] = None
    correlation_id: Optional[str] = None
    approval_token: Optional[str] = None
    dry_run: bool = False

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "MiniAgentCommand":
        if not isinstance(payload, dict):
            raise ValueError("Command payload must be a JSON object.")
        command_id = str(payload.get("command_id") or "").strip()
        action = str(payload.get("action") or "").strip()
        requested_by = str(payload.get("requested_by") or "").strip() or "unknown"
        timestamp = str(payload.get("timestamp") or "").strip() or utc_now_iso()
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        if not command_id:
            raise ValueError("command_id is required.")
        if not action:
            raise ValueError("action is required.")
        return cls(
            command_id=command_id,
            action=action,
            requested_by=requested_by,
            timestamp=timestamp,
            params=params,
            target_user=payload.get("target_user"),
            correlation_id=payload.get("correlation_id"),
            approval_token=payload.get("approval_token"),
            dry_run=bool(payload.get("dry_run", False)),
        )


@dataclass
class MiniAgentResult:
    command_id: str
    ok: bool
    action: str
    summary: str
    final_verdict: str = "needs_confirmation"
    steps_run: List[str] = field(default_factory=list)
    steps_succeeded: List[str] = field(default_factory=list)
    steps_failed: List[str] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)
    details: Dict[str, Any] = field(default_factory=dict)
    recommendations: List[str] = field(default_factory=list)
    timestamp: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "ok": self.ok,
            "action": self.action,
            "summary": self.summary,
            "final_verdict": self.final_verdict,
            "steps_run": self.steps_run,
            "steps_succeeded": self.steps_succeeded,
            "steps_failed": self.steps_failed,
            "evidence": self.evidence,
            "details": self.details,
            "recommendations": self.recommendations,
            "timestamp": self.timestamp,
        }

