"""Configuration and safe dynamic loading of EventCut Studio (Video-Trimmer) and Video Montage Studio (Video-Montage) engines."""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path
from types import ModuleType

_LOAD_LOCK = threading.Lock()

PROJECT_DIR = Path(__file__).resolve().parent
WORK_DIR = PROJECT_DIR / "work"
STORYBOARDS_DIR = WORK_DIR / "storyboards"
TRIMS_DIR = WORK_DIR / "trimmed"

TRIMMER_REPO_URL = "https://github.com/PHPSmoker/Video-Trimmer"
MONTAGE_REPO_URL = "https://github.com/PHPSmoker/Video-Montage"


def _resolve_app_dir(env_var: str, marker_rel_path: str, candidate_names: tuple[str, ...]) -> Path:
    """Resolve companion app directory from env var or sibling/child auto-discovery."""
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()

    search_roots = (PROJECT_DIR, PROJECT_DIR.parent)
    for root in search_roots:
        for name in candidate_names:
            candidate = root / name
            if (candidate / marker_rel_path).is_file():
                return candidate.resolve()

    return (PROJECT_DIR.parent / candidate_names[0]).resolve()


TRIMMER_APP_DIR = _resolve_app_dir(
    "VIDEO_TRIMMER_DIR",
    "app/video_engine.py",
    ("Video-Trimmer", "video-trimmer", "eventcut-studio"),
)
MONTAGE_APP_DIR = _resolve_app_dir(
    "VIDEO_MONTAGE_DIR",
    "montage_engine.py",
    ("Video-Montage", "video-montage", "video-montage-studio"),
)

DEFAULT_MONTAGE_OUTPUT_DIR = Path(
    os.environ.get("VIDEO_MONTAGE_OUTPUT_DIR", str(MONTAGE_APP_DIR / "output"))
).expanduser().resolve()

for _d in (WORK_DIR, STORYBOARDS_DIR, TRIMS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _load_module_from_path(
    module_name: str,
    file_path: Path,
    *,
    app_label: str,
    repo_url: str,
    env_var: str,
) -> ModuleType:
    if module_name in sys.modules:
        return sys.modules[module_name]
    if not file_path.is_file():
        raise FileNotFoundError(
            f"Missing required {app_label} engine file: {file_path}\n"
            f"Clone {repo_url} next to this repo or set the {env_var} environment variable."
        )
    spec = importlib.util.spec_from_file_location(module_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Failed to create module spec for: {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def load_engines() -> tuple[ModuleType, ModuleType, ModuleType]:
    """
    Returns (video_engine, ffmpeg_utils, montage_engine) loaded cleanly without 'app' package collisions.
    """
    with _LOAD_LOCK:
        video_engine = _load_module_from_path(
            "eventcut_video_engine",
            TRIMMER_APP_DIR / "app" / "video_engine.py",
            app_label="EventCut Studio (Video-Trimmer)",
            repo_url=TRIMMER_REPO_URL,
            env_var="VIDEO_TRIMMER_DIR",
        )

        # Share FFmpeg/FFprobe binaries from EventCut Studio with Video Montage Studio
        try:
            ff = video_engine.get_ffmpeg_path()
            fp = video_engine.get_ffprobe_path()
            os.environ.setdefault("FFMPEG_PATH", ff)
            os.environ.setdefault("FFPROBE_PATH", fp)
        except Exception:
            pass

        montage_dir_str = str(MONTAGE_APP_DIR)
        if montage_dir_str not in sys.path:
            sys.path.insert(0, montage_dir_str)

        ffmpeg_utils = _load_module_from_path(
            "ffmpeg_utils",
            MONTAGE_APP_DIR / "ffmpeg_utils.py",
            app_label="Video Montage Studio (Video-Montage)",
            repo_url=MONTAGE_REPO_URL,
            env_var="VIDEO_MONTAGE_DIR",
        )
        montage_engine = _load_module_from_path(
            "montage_engine",
            MONTAGE_APP_DIR / "montage_engine.py",
            app_label="Video Montage Studio (Video-Montage)",
            repo_url=MONTAGE_REPO_URL,
            env_var="VIDEO_MONTAGE_DIR",
        )
        return video_engine, ffmpeg_utils, montage_engine
