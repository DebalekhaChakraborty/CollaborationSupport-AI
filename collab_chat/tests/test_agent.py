import json
from fastapi.testclient import TestClient
from collab_chat.server_with_upload import app

client = TestClient(app)

def test_health():
    response = client.get("/list-apps")
    assert response.status_code == 200

def test_start_chat_missing_required():
    # Calling the ADK root path without payload should fail validation
    response = client.post("/run", json={})
    # Should fail if schema is missing requirements (like input text)
    assert response.status_code == 422
