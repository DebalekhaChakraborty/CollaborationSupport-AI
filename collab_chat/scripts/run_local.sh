#!/bin/bash

# Ensure we're in the right directory
cd "$(dirname "$0")/.."

# Activate the shared environment
source /home/AI_POC/venvs/debalekha/bin/activate

# Set up environment variables for local testing
export APP_ENV=local
export PORT=8080
export LOG_LEVEL=DEBUG
export SESSION_BACKEND=inmemory

# Add the current directory to PYTHONPATH
export PYTHONPATH=$PWD

# Optional: Load from .env if it exists
if [ -f .env ]; then
  export $(grep -v '^#' .env | xargs)
fi

echo "Starting Collaboration Support Copilot on http://localhost:$PORT..."
echo "API Docs available at http://localhost:$PORT/docs"

python collab_chat/server_with_upload.py
