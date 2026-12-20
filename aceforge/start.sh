#!/usr/bin/env bash
set -e
echo "[AceForge] Installing packages..."
python3 -m pip install -r requirements.txt
echo "[AceForge] Starting LAN server on port 8000..."
python3 -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
