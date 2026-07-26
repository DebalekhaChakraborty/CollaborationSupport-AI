from typing import Any, Dict

from collab_chat.tools.screenshot_tool import _resolve_uploaded_file_path, analyze_screenshot_impl


class _DummyToolContext:
    def __init__(self, state: Dict[str, Any] | None = None):
        self.state = state or {}


def test_resolve_uploaded_file_path_prefers_last_upload():
    state = {
        "last_upload": {"filePath": "/tmp/one.png"},
        "attachments": [{"filePath": "/tmp/two.png"}],
    }
    assert _resolve_uploaded_file_path(state) == "/tmp/one.png"


def test_resolve_uploaded_file_path_from_attachments():
    state = {
        "attachments": [
            {"filePath": "/tmp/old.png"},
            {"filePath": "/tmp/new.png"},
        ]
    }
    assert _resolve_uploaded_file_path(state) == "/tmp/new.png"


def test_analyze_screenshot_returns_error_when_file_missing():
    ctx = _DummyToolContext({})
    result = analyze_screenshot_impl(ctx, file_path="/tmp/not-found-image.png")
    assert result["status"] == "error"
    assert "File not found" in result["error"]
