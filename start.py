#!/usr/bin/env python3
"""
HomeOrch Launcher Script
Launches the FastAPI backend and serves the bundled React UI at http://localhost:8000
"""

import sys
import subprocess
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
VENV_PYTHON = ROOT_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.exists():
    VENV_PYTHON = ROOT_DIR / ".venv" / "bin" / "python"
if not VENV_PYTHON.exists():
    VENV_PYTHON = Path(sys.executable)

BACKEND_DIR = ROOT_DIR / "backend"

def main():
    print("=" * 65)
    print("  HomeOrch - Multi-Node Homelab Planner & Orchestrator")
    print("  Target Fleet: Ubuntu Server 01, Ubuntu Server 02, Pop!_OS, Windows WSL")
    print("=" * 65)
    print("🚀 Starting Web Dashboard at: http://localhost:8000")
    print("   Press Ctrl+C to stop.\n")

    cmd = [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
    try:
        subprocess.run(cmd, cwd=str(BACKEND_DIR))
    except KeyboardInterrupt:
        print("\n[INFO] HomeOrch stopped.")

if __name__ == "__main__":
    main()
