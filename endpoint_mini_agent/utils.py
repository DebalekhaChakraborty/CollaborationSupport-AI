from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


def ensure_dirs(paths: Iterable[Path]) -> None:
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)


def read_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"JSON file must contain an object: {path}")
    return data


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=True, indent=2)


def archive_command(source: Path, archive_dir: Path, suffix: Optional[str] = None) -> Path:
    suffix_part = f".{suffix}" if suffix else ""
    destination = archive_dir / f"{source.stem}{suffix_part}{source.suffix}"
    counter = 1
    while destination.exists():
        destination = archive_dir / f"{source.stem}{suffix_part}.{counter}{source.suffix}"
        counter += 1
    shutil.move(str(source), str(destination))
    return destination


def configure_logger(log_dir: Path) -> logging.Logger:
    ensure_dirs([log_dir])
    logger = logging.getLogger("endpoint_mini_agent")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    file_handler = logging.FileHandler(log_dir / "mini_agent.log", encoding="utf-8")
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger

