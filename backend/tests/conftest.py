import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Point HomeOrch at a throwaway data dir before the app is imported.
os.environ.setdefault("HOMEORCH_DATA_DIR", tempfile.mkdtemp(prefix="homeorch-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import posixpath  # noqa: E402
import re  # noqa: E402
from typing import Callable, Dict, List, Optional, Tuple, Union  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import executor as ex  # noqa: E402


class FakeExecutor(ex.Executor):
    """Records commands and answers them from (regex -> CommandResult) rules."""

    def __init__(self, rules: List[Tuple[str, Union[ex.CommandResult, Callable[[str], ex.CommandResult]]]]):
        self.rules = rules
        self.commands: List[str] = []
        self.files: Dict[str, str] = {}
        self.symlinks: Dict[str, str] = {}

    def _answer(self, command: str) -> ex.CommandResult:
        self.commands.append(command)
        for pattern, result in self.rules:
            if re.search(pattern, command):
                return result(command) if callable(result) else result
        if command.startswith("cat ") and command[4:] in self.files:
            return ex.CommandResult(0, self.files[command[4:]], "")
        return ex.CommandResult(0, "", "")

    def run(self, command, timeout=None):
        return self._answer(command)

    def stream(self, command, stop=None):
        result = self._answer(command)
        for line in result.stdout.splitlines(keepends=True):
            yield line
        yield f"{ex.EXIT_MARKER}{result.exit_code}\n"

    def write_file(self, path, content, mode=0o644):
        self.files[path] = content

    def upload_file(self, local_path, path, mode=0o600):
        with open(local_path, "rb") as f:
            self.files[path] = f.read()

    def realpath(self, path):
        return self.symlinks.get(path, posixpath.normpath(path))


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "homelab.db")
    monkeypatch.setattr(settings, "api_token", None)
    monkeypatch.setattr(settings, "seed_demo", False)
    monkeypatch.setattr(settings, "register_local_node", True)
    monkeypatch.setattr(settings, "gpu_queue", False)  # tests look at the queue themselves, with run_gpu_queue
    monkeypatch.setattr(settings, "connector_checks", False)  # tests run connectors.check_all themselves
    return tmp_path


@pytest.fixture
def client(fresh_db):
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def demo_client(fresh_db, monkeypatch):
    monkeypatch.setattr(settings, "seed_demo", True)
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def demo_client_without_history(fresh_db, monkeypatch):
    """The demo fleet and its placements, but none of the synthetic Insights history."""
    from app.services import datahealth_demo

    async def no_history() -> None:
        pass

    monkeypatch.setattr(datahealth_demo, "seed", no_history)
    monkeypatch.setattr(settings, "seed_demo", True)
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fake_executor(monkeypatch):
    """Returns a factory: fake_executor(rules) installs and returns a FakeExecutor."""
    def install(rules: Optional[list] = None) -> FakeExecutor:
        fake = FakeExecutor(rules or [])
        monkeypatch.setattr(ex, "get_executor", lambda node, timeout=None: fake)
        return fake
    return install


@pytest.fixture
def run_gpu_queue(monkeypatch):
    """Has the GPU queue look at every node once, at a local time such as "23:30"."""
    from datetime import datetime
    from app.services import gaming, gpu_queue
    monkeypatch.setattr(gaming, "SETTLE_SECONDS", 0)
    gpu_queue._no_room.clear()

    def run(at: str = "12:00", endpoints=()) -> None:
        asyncio.run(gpu_queue.tick(list(endpoints), datetime.fromisoformat(f"2026-12-22T{at}:00")))
    return run
