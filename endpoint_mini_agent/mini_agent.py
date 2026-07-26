from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from endpoint_mini_agent.handlers import dispatch_command
from endpoint_mini_agent.models import MiniAgentCommand, MiniAgentResult, utc_now_iso
from endpoint_mini_agent.utils import archive_command, configure_logger, ensure_dirs, read_json, write_json


@dataclass
class AgentConfig:
    command_dir: Path
    result_dir: Path
    archive_dir: Path
    log_dir: Path
    poll_interval_sec: int = 3


def load_config_from_env() -> AgentConfig:
    return AgentConfig(
        command_dir=Path(os.environ.get("ENDPOINT_COMMAND_DIR", r"C:\CollabDemo\commands")),
        result_dir=Path(os.environ.get("ENDPOINT_RESULT_DIR", r"C:\CollabDemo\results")),
        archive_dir=Path(os.environ.get("ENDPOINT_ARCHIVE_DIR", r"C:\CollabDemo\archive")),
        log_dir=Path(os.environ.get("ENDPOINT_LOG_DIR", r"C:\CollabDemo\logs")),
        poll_interval_sec=max(1, int(os.environ.get("ENDPOINT_AGENT_POLL_INTERVAL_SEC", "3"))),
    )


def _command_files(config: AgentConfig) -> List[Path]:
    if not config.command_dir.exists():
        return []
    return sorted([p for p in config.command_dir.glob("*.json") if p.is_file()])


def _error_result_from_file(command_file: Path, action: str, message: str) -> Dict[str, object]:
    command_id = command_file.stem
    result = MiniAgentResult(
        command_id=command_id,
        ok=False,
        action=action,
        summary=message,
        final_verdict="not_resolved",
        details={"error": message},
        recommendations=["Fix command payload format and retry."],
        timestamp=utc_now_iso(),
    )
    return result.to_dict()


def process_one_command(config: AgentConfig, command_file: Path, logger) -> Optional[Dict[str, object]]:
    command_id = command_file.stem
    result_file = config.result_dir / f"{command_id}.json"
    if result_file.exists():
        archive_command(command_file, config.archive_dir, suffix="already_processed")
        return None

    logger.info("Processing command file: %s", command_file)
    try:
        payload = read_json(command_file)
        command = MiniAgentCommand.from_dict(payload)
    except Exception as exc:
        logger.exception("Invalid command payload: %s", command_file)
        result_payload = _error_result_from_file(
            command_file,
            action="unknown",
            message=f"Invalid command payload: {exc}",
        )
        write_json(result_file, result_payload)
        archive_command(command_file, config.archive_dir, suffix="invalid")
        return result_payload

    result_payload = dispatch_command(command)
    if not isinstance(result_payload, dict):
        result_payload = _error_result_from_file(
            command_file,
            action=command.action,
            message="Handler returned invalid result payload type.",
        )

    result_payload.setdefault("command_id", command.command_id)
    result_payload.setdefault("action", command.action)
    result_payload.setdefault("timestamp", utc_now_iso())
    write_json(result_file, result_payload)
    archive_command(command_file, config.archive_dir, suffix="processed")
    logger.info(
        "Completed command_id=%s action=%s ok=%s",
        result_payload.get("command_id"),
        result_payload.get("action"),
        result_payload.get("ok"),
    )
    return result_payload


def process_once(config: AgentConfig, logger=None) -> int:
    logger = logger or configure_logger(config.log_dir)
    ensure_dirs([config.command_dir, config.result_dir, config.archive_dir, config.log_dir])
    processed = 0
    for command_file in _command_files(config):
        process_one_command(config, command_file, logger)
        processed += 1
    return processed


def run_forever(config: AgentConfig) -> None:
    logger = configure_logger(config.log_dir)
    ensure_dirs([config.command_dir, config.result_dir, config.archive_dir, config.log_dir])
    logger.info("Starting endpoint mini agent loop.")
    logger.info(
        "Configured dirs command=%s result=%s archive=%s log=%s poll=%ss",
        config.command_dir,
        config.result_dir,
        config.archive_dir,
        config.log_dir,
        config.poll_interval_sec,
    )
    while True:
        try:
            process_once(config, logger=logger)
        except Exception:
            logger.exception("Unhandled error in mini-agent loop.")
        time.sleep(config.poll_interval_sec)


def main() -> int:
    config = load_config_from_env()
    run_forever(config)
    return 0


if __name__ == "__main__":
    sys.exit(main())

