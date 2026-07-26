import os
from pathlib import Path

from collab_chat.integrations.microsoft_graph_adapter import MicrosoftGraphAdapter


def test_graph_adapter_hydrates_delegated_token_from_overlay(monkeypatch, tmp_path: Path):
    overlay_file = tmp_path / ".env.onedrive"
    overlay_file.write_text("MS_ACCESS_TOKEN=overlay_token_value\n", encoding="utf-8")

    monkeypatch.setenv("MS_AUTH_MODE", "delegated")
    monkeypatch.setenv("ONEDRIVE_TEST_MODE", "false")
    monkeypatch.setenv("ONEDRIVE_ENV_FILE", str(overlay_file))
    monkeypatch.setenv("MS_ACCESS_TOKEN", "")

    adapter = MicrosoftGraphAdapter()
    token = adapter._get_access_token()

    assert token == "overlay_token_value"
    assert os.environ.get("MS_ACCESS_TOKEN") == "overlay_token_value"

