import json
import logging

from endpoint_mini_agent.mini_agent import AgentConfig, process_once


def test_process_once_reads_command_writes_result_and_archives(tmp_path, monkeypatch):
    import endpoint_mini_agent.mini_agent as mod

    command_dir = tmp_path / "commands"
    result_dir = tmp_path / "results"
    archive_dir = tmp_path / "archive"
    log_dir = tmp_path / "logs"
    for d in (command_dir, result_dir, archive_dir, log_dir):
        d.mkdir(parents=True, exist_ok=True)

    command_payload = {
        "command_id": "cmd-123",
        "action": "collect_onedrive_diagnostics",
        "requested_by": "test",
        "timestamp": "2026-03-18T00:00:00Z",
        "params": {},
    }
    (command_dir / "cmd-123.json").write_text(json.dumps(command_payload), encoding="utf-8")

    monkeypatch.setattr(
        mod,
        "dispatch_command",
        lambda command: {
            "command_id": command.command_id,
            "ok": True,
            "action": command.action,
            "summary": "ok",
            "final_verdict": "diagnosed",
            "steps_run": [],
            "steps_succeeded": [],
            "steps_failed": [],
            "evidence": {},
            "details": {},
            "recommendations": [],
            "timestamp": "2026-03-18T00:00:01Z",
        },
    )

    cfg = AgentConfig(
        command_dir=command_dir,
        result_dir=result_dir,
        archive_dir=archive_dir,
        log_dir=log_dir,
        poll_interval_sec=1,
    )
    logger = logging.getLogger("mini-agent-test")

    processed = process_once(cfg, logger=logger)
    assert processed == 1
    assert (result_dir / "cmd-123.json").exists()
    assert any(p.name.startswith("cmd-123.") for p in archive_dir.glob("*.json"))

