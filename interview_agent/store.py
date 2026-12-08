"""The only place that touches the person's disk. One folder per person, shared by every AI app:

    profile.json  the truth, written only by the engine
    report.md     readable view generated from profile.json
    skills.json   every graded parameter, habit and topic with its status, also generated
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol

from .core.types import Profile

PROFILE_FILE = "profile.json"
REPORT_FILE = "report.md"
SKILLS_FILE = "skills.json"
SCENE_MAX_BYTES = 5 * 1024 * 1024


def default_dir() -> Path:
    home = os.environ.get("INTERVIEW_AGENT_HOME")
    return Path(home) if home else Path.home() / ".interview-agent"


def read_scene_file(path: str) -> object:
    """Reads a drawing the person saved from Excalidraw. Only .excalidraw or .json files are opened."""
    file = Path(path).expanduser()
    if file.suffix.lower() not in (".excalidraw", ".json"):
        raise ValueError("The whiteboard file must end in .excalidraw or .json.")
    if not file.is_file():
        raise ValueError(f"No file found at {path}. Ask for the full path of the saved .excalidraw file.")
    if file.stat().st_size > SCENE_MAX_BYTES:
        raise ValueError("The whiteboard file is larger than 5 MB.")
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise ValueError("The whiteboard file is not valid JSON. Save it again from Excalidraw.") from None


class Store(Protocol):
    dir: Path

    def load(self) -> Profile | None: ...

    def save(self, profile: Profile, report: str, skills: str) -> None: ...


class FileStore:
    def __init__(self, dir: Path | str | None = None) -> None:
        self.dir = Path(dir) if dir else default_dir()

    def load(self) -> Profile | None:
        path = self.dir / PROFILE_FILE
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            # Refuse to continue: starting fresh here would overwrite the person's history.
            raise RuntimeError(f"{path} is not valid JSON. Fix or move it aside before continuing.") from None
        if not isinstance(parsed, dict) or parsed.get("version") != 1:
            raise RuntimeError(f"{path} has an unsupported version. Expected version 1.")
        return parsed  # type: ignore[return-value]

    def save(self, profile: Profile, report: str, skills: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._write_atomic(PROFILE_FILE, json.dumps(profile, indent=2, ensure_ascii=False) + "\n")
        self._write_atomic(REPORT_FILE, report)
        self._write_atomic(SKILLS_FILE, skills)

    def _write_atomic(self, name: str, content: str) -> None:
        """Write to a temp file then rename, so a crash never leaves a half-written file."""
        target = self.dir / name
        temp = target.with_name(f"{name}.{os.getpid()}.tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temp, target)
