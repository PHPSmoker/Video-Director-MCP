"""Configuration and safe dynamic loading of EventCut Studio (Video-Trimmer) and Video Montage Studio (Video-Montage) engines."""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
import time
from pathlib import Path
from types import ModuleType

_LOAD_LOCK = threading.Lock()
_CLEANUP_STARTED = False

PROJECT_DIR = Path(__file__).resolve().parent
WORK_DIR = PROJECT_DIR / "work"
STORYBOARDS_DIR = WORK_DIR / "storyboards"
TRIMS_DIR = WORK_DIR / "trimmed"
CACHE_DIR = WORK_DIR / ".cache"

TRIMMER_REPO_URL = "https://github.com/PHPSmoker/Video-Trimmer"
MONTAGE_REPO_URL = "https://github.com/PHPSmoker/Video-Montage"


def _resolve_app_dir(
    env_var: str,
    marker_rel_path: str,
    candidate_names: tuple[str, ...],
    fallback_paths: tuple[Path, ...] = (),
) -> Path:
    """Resolve companion app directory from env var, sibling/ancestor auto-discovery, or known local paths."""
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()

    search_roots: list[Path] = []
    for r in (PROJECT_DIR, PROJECT_DIR.parent, PROJECT_DIR.parent.parent):
        if r not in search_roots:
            search_roots.append(r)

    for root in search_roots:
        for name in candidate_names:
            candidate = root / name
            if (candidate / marker_rel_path).is_file():
                return candidate.resolve()

    for fb in fallback_paths:
        if (fb / marker_rel_path).is_file():
            return fb.resolve()

    return (PROJECT_DIR.parent / candidate_names[0]).resolve()


TRIMMER_APP_DIR = _resolve_app_dir(
    "VIDEO_TRIMMER_DIR",
    "app/video_engine.py",
    ("Video-Trimmer", "video-trimmer", "eventcut-studio", "apka do skracania"),
    fallback_paths=(Path(r"D:\apka do skracania"),),
)
MONTAGE_APP_DIR = _resolve_app_dir(
    "VIDEO_MONTAGE_DIR",
    "montage_engine.py",
    ("Video-Montage", "video-montage", "video-montage-studio", "apka do montazu"),
    fallback_paths=(Path(r"D:\apka do montazu"),),
)

DEFAULT_MONTAGE_OUTPUT_DIR = Path(
    os.environ.get("VIDEO_MONTAGE_OUTPUT_DIR", str(MONTAGE_APP_DIR / "output"))
).expanduser().resolve()

for _d in (WORK_DIR, STORYBOARDS_DIR, TRIMS_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def cleanup_old_work_files(max_age_days: float = 7.0, max_mb: float = 500.0) -> dict[str, int]:
    """Usuwa przestarzałe lub przekraczające limit rozmiaru pliki z work/storyboards, work/trimmed i work/.cache."""
    removed_files = 0
    freed_bytes = 0
    now = time.time()
    cutoff = now - max(0.0, float(max_age_days)) * 86400.0
    max_bytes = int(max(10.0, float(max_mb)) * 1024 * 1024)

    target_dirs = (STORYBOARDS_DIR, TRIMS_DIR, CACHE_DIR)
    remaining: list[tuple[float, int, Path]] = []

    for root in target_dirs:
        if not root.is_dir():
            continue
        try:
            for item in root.rglob("*"):
                if not item.is_file():
                    continue
                try:
                    st = item.stat()
                except OSError:
                    continue
                if st.st_mtime < cutoff:
                    try:
                        item.unlink(missing_ok=True)
                        removed_files += 1
                        freed_bytes += st.st_size
                    except OSError:
                        pass
                else:
                    remaining.append((st.st_mtime, st.st_size, item))
        except OSError:
            continue

    total_bytes = sum(sz for _, sz, _ in remaining)
    if total_bytes > max_bytes:
        # Usuń najstarsze pliki aż łączny rozmiar spadnie poniżej limitu
        remaining.sort(key=lambda x: x[0])
        for _, sz, fp in remaining:
            if total_bytes <= max_bytes:
                break
            try:
                fp.unlink(missing_ok=True)
                total_bytes -= sz
                removed_files += 1
                freed_bytes += sz
            except OSError:
                continue

    # Posprzątaj puste podfoldery sesji (np. w work/trimmed)
    for root in target_dirs:
        if not root.is_dir():
            continue
        try:
            subdirs = sorted([p for p in root.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True)
            for sd in subdirs:
                try:
                    if not any(sd.iterdir()):
                        sd.rmdir()
                except OSError:
                    pass
        except OSError:
            pass

    return {"removed_files": removed_files, "freed_bytes": freed_bytes}


def _schedule_startup_cleanup() -> None:
    global _CLEANUP_STARTED
    if _CLEANUP_STARTED:
        return
    _CLEANUP_STARTED = True

    def _run() -> None:
        try:
            cleanup_old_work_files(max_age_days=7.0, max_mb=500.0)
        except Exception:
            pass

    threading.Thread(target=_run, name="vd-work-cleanup", daemon=True).start()


_schedule_startup_cleanup()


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


def load_montage_submodules() -> tuple[ModuleType | None, ModuleType | None]:
    """
    Loads and returns (effects_engine, lyrics_engine) directly from Video Montage Studio
    without relying on fragile getattr chains on montage_engine.
    """
    load_engines()
    with _LOAD_LOCK:
        effects_engine: ModuleType | None = None
        lyrics_engine: ModuleType | None = None

        fx_file = MONTAGE_APP_DIR / "effects_engine.py"
        if fx_file.is_file():
            effects_engine = _load_module_from_path(
                "effects_engine",
                fx_file,
                app_label="Video Montage Studio (effects_engine)",
                repo_url=MONTAGE_REPO_URL,
                env_var="VIDEO_MONTAGE_DIR",
            )

        lyr_file = MONTAGE_APP_DIR / "lyrics_engine.py"
        if lyr_file.is_file():
            lyrics_engine = _load_module_from_path(
                "lyrics_engine",
                lyr_file,
                app_label="Video Montage Studio (lyrics_engine)",
                repo_url=MONTAGE_REPO_URL,
                env_var="VIDEO_MONTAGE_DIR",
            )

        return effects_engine, lyrics_engine
