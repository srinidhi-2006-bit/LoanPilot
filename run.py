"""Start the API and the portal together:  python run.py   (Ctrl+C stops both)"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
env = {**os.environ, "LOANPILOT_API_URL": os.getenv("LOANPILOT_API_URL", "http://localhost:8000")}
processes = [
    subprocess.Popen([sys.executable, "-m", "uvicorn", "loanpilot.api.main:app", "--port", "8000"], cwd=ROOT, env=env),
    subprocess.Popen([sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", "8501"],
                     cwd=ROOT / "frontend", env=env),
]
try:
    while all(p.poll() is None for p in processes):
        time.sleep(1)
except KeyboardInterrupt:
    pass
finally:
    for process in processes:
        process.terminate()
