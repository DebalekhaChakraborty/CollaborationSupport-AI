#!/bin/bash

# Run from the repository root so `collab_chat` remains importable as a package.
cd "$(dirname "$0")/../.."

# Activate the shared environment
source /home/AI_POC/venvs/debalekha/bin/activate

# Set up environment variables for local testing
export APP_ENV=local
export PORT=8443
export LOG_LEVEL=DEBUG
export SESSION_BACKEND=inmemory
# Keep startup non-interactive. Enable this explicitly for a live OneDrive demo.
export ONEDRIVE_AUTO_LOGIN_ON_START="${ONEDRIVE_AUTO_LOGIN_ON_START:-false}"

# Add the current directory to PYTHONPATH
export PYTHONPATH=$PWD

echo "Starting Collaboration Support Copilot on http://localhost:$PORT..."
echo "API Docs available at http://localhost:$PORT/docs"

python collab_chat/server_with_upload.py
