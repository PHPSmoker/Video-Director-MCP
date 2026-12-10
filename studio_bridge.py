"""Bridge connecting the MCP server directly to EventCut Studio (Video-Trimmer) and Video Montage Studio (Video-Montage)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from config import (
    DEFAULT_MONTAGE_OUTPUT_DIR,
    MONTAGE_APP_DIR,
    TRIMMER_APP_DIR,
    TRIMS_DIR,
    load_engines,
)


def _safe_filename(name: str, fallback: str = "klip") -> str:
    base = Path(name).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return cleaned or fallback


def get_studio_health() -> dict[str, Any]:
    """Sprawdza dostępność obu silników oraz FFmpeg/FFprobe."""
    video_engine, ffmpeg_utils, montage_engine = load_engines()
    ffmpeg_path, ffprobe_path = ffmpeg_utils.find_ffmpeg_binaries()
    ffmpeg_version = ffmpeg_utils.get_ffmpeg_version()
    whisper_check = getattr(montage_engine, "is_whisper_available", None)
    return {
        "status": "ok",
        "trimmer_app_dir": str(TRIMMER_APP_DIR),
        "montage_app_dir": str(MONTAGE_APP_DIR),
        "default_montage_output_dir": str(DEFAULT_MONTAGE_OUTPUT_DIR),
        "default_trims_dir": str(TRIMS_DIR),
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_path": ffprobe_path,
        "ffmpeg_version": ffmpeg_version,
        "supported_transitions_count": len(montage_engine.TRANSITIONS),
        "supported_lyrics_styles_count": len(getattr(montage_engine, "LYRICS_STYLES", [])),
        "resolution_presets": list(montage_engine.RESOLUTION_PRESETS.keys()),
        "video_engine_loaded": hasattr(video_engine, "trim_video"),
        "montage_engine_loaded": hasattr(montage_engine, "render_montage"),
        "lyrics_engine_loaded": hasattr(montage_engine, "LyricsConfig"),
        "whisper_available": bool(whisper_check()) if callable(whisper_check) else False,
    }


def probe_single_media(file_path: str, include_keyframes: bool = False) -> dict[str, Any]:
    """Zwraca szczegółowe metadane pojedynczego pliku wideo lub audio (opcjonalnie z klatkami kluczowymi)."""
    video_engine, ffmpeg_utils, _ = load_engines()
    path = Path(file_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik nie istnieje: {path}")

    ext = path.suffix.lower()
    if ext in ffmpeg_utils.AUDIO_EXTENSIONS:
        meta = ffmpeg_utils.probe_audio(path)
        return {"type": "audio", "name": path.name, "path": str(path.resolve()), **meta}

    meta = video_engine.probe_video(path).to_dict()
    result: dict[str, Any] = {"type": "video", "name": path.name, "path": str(path.resolve()), **meta}
    if include_keyframes:
        kfs = video_engine.get_keyframes(path)
        result["keyframes_count"] = len(kfs)
        result["keyframes_sample"] = kfs[:60]
    return result


def batch_trim_segments(
    segments: list[dict[str, Any]],
    output_dir: str | None = None,
    mode: str = "precise",
    snap_keyframe: bool = False,
) -> dict[str, Any]:
    """
    Przycina listę segmentów (z jednego długiego filmu LUB wielu krótkich klipów)
    wykorzystując bezpośrednio silnik EventCut Studio (Video-Trimmer / app/video_engine.py).

    Każdy element `segments` to słownik:
      - input_path: str (wymagane)
      - start: float (sekundy, wymagane)
      - end: float (sekundy, wymagane)
      - label: str | None (opcjonalna nazwa wyjściowa np. '01_hook')
    """
    video_engine, _, _ = load_engines()
    if not segments:
        raise ValueError("Lista segmentów do przycięcia jest pusta.")

    mode = "lossless" if mode == "lossless" else "precise"
    if output_dir:
        dest_dir = Path(output_dir.strip().strip('"').strip("'"))
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest_dir = TRIMS_DIR / f"session_{stamp}_{uuid.uuid4().hex[:4]}"
    dest_dir.mkdir(parents=True, exist_ok=True)

    def _trim_one(idx: int, seg: dict[str, Any]) -> dict[str, Any]:
        src = Path(str(seg["input_path"]).strip().strip('"').strip("'"))
        if not src.is_file():
            raise FileNotFoundError(f"Plik źródłowy nie istnieje: {src}")
        start = float(seg["start"])
        end = float(seg["end"])
        if end <= start + 0.05:
            raise ValueError(f"Nieprawidłowy zakres cięcia ({start}s -> {end}s) dla {src.name}")

        raw_label = seg.get("label") or f"{idx + 1:02d}_{src.stem}"
        safe_stem = _safe_filename(str(raw_label), f"clip_{idx + 1:02d}")
        if Path(safe_stem).suffix.lower() in video_engine.SUPPORTED_VIDEO_EXTS:
            safe_stem = Path(safe_stem).stem

        # W trybie precise najlepiej eksportować do .mp4 dla 100% zgodności z montażem
        ext = src.suffix.lower() if mode == "lossless" else ".mp4"
        if ext not in video_engine.SUPPORTED_VIDEO_EXTS:
            ext = ".mp4"

        candidate = dest_dir / f"{idx + 1:02d}_{safe_stem}{ext}"
        counter = 1
        while candidate.exists():
            candidate = dest_dir / f"{idx + 1:02d}_{safe_stem}_{counter}{ext}"
            counter += 1

        res = video_engine.trim_video(
            input_path=src,
            output_path=candidate,
            start=start,
            end=end,
            mode=mode,
            snap_kf=snap_keyframe if mode == "lossless" else False,
        )
        return {
            "index": idx + 1,
            "source_path": str(src.resolve()),
            "requested_start": round(start, 3),
            "requested_end": round(end, 3),
            **res,
        }

    results: list[dict[str, Any] | None] = [None] * len(segments)
    errors: list[dict[str, Any]] = []
    max_workers = 3 if mode == "lossless" else 2

    with ThreadPoolExecutor(max_workers=min(max_workers, len(segments))) as pool:
        future_map = {
            pool.submit(_trim_one, idx, seg): idx
            for idx, seg in enumerate(segments)
        }
        for fut in as_completed(future_map):
            idx = future_map[fut]
            try:
                results[idx] = fut.result()
            except Exception as exc:
                errors.append({"index": idx + 1, "segment": segments[idx], "error": str(exc)})

    ordered_ok = [r for r in results if r is not None]
    return {
        "output_dir": str(dest_dir.resolve()),
        "mode": mode,
        "requested_count": len(segments),
        "succeeded_count": len(ordered_ok),
        "failed_count": len(errors),
        "trimmed_clips": ordered_ok,
        "errors": errors,
    }


def list_montage_options() -> dict[str, Any]:
    """Zwraca wszystkie opcje wspierane przez Video Montage Studio (przejścia, formaty, Impact FX/SFX oraz Kinetic Lyrics)."""
    _, _, montage_engine = load_engines()
    whisper_check = getattr(montage_engine, "is_whisper_available", None)
    return {
        "transitions": montage_engine.TRANSITIONS,
        "effect_presets": getattr(montage_engine, "EFFECT_PRESETS", []),
        "effect_colors": [
            {"id": c["id"], "label": c["label"], "hex": c["hex"]}
            for c in getattr(montage_engine, "EFFECT_COLORS", [])
        ],
        "sfx_presets": getattr(montage_engine, "SFX_PRESETS", []),
        "lyrics_styles": getattr(montage_engine, "LYRICS_STYLES", []),
        "lyrics_positions": getattr(montage_engine, "LYRICS_POSITIONS", []),
        "lyrics_colors": getattr(montage_engine, "LYRICS_COLORS", []),
        "lyrics_whisper_available": bool(whisper_check()) if callable(whisper_check) else False,
        "resolution_presets": {
            k: (f"{v[0]}x{v[1]}" if v else "match_first_clip")
            for k, v in montage_engine.RESOLUTION_PRESETS.items()
        },
        "fit_modes": {
            "blur": "Rozmyte tło (najlepsze przy łączeniu 16:9 i 9:16 bez ucinania kadru)",
            "crop": "Wypełnij ekran (bez pasów, kadruje brzegi)",
            "pad": "Czarne pasy (zachowuje cały kadr bez rozmycia)",
        },
        "quality_presets": {
            k: {"ffmpeg_preset": v[0], "crf": v[1]}
            for k, v in montage_engine.QUALITY_PRESETS.items()
        },
        "default_output_dir": str(DEFAULT_MONTAGE_OUTPUT_DIR),
    }


def render_montage_video(
    clips: list[dict[str, Any]],
    output_name: str | None = None,
    output_dir: str | None = None,
    resolution_preset: str = "16:9_1080",
    fit_mode: str = "blur",
    fps: int = 30,
    quality: str = "balanced",
    transition: str = "random",
    transition_duration: float = 0.6,
    video_fade_in: float = 0.3,
    video_fade_out: float = 0.7,
    orig_audio_volume: float = 0.25,
    sfx_volume: float = 1.0,
    music_path: str | None = None,
    music_volume: float = 0.85,
    music_start: float = 0.0,
    loop_music: bool = True,
    music_fade_in: float = 1.2,
    music_fade_out: float = 2.0,
    random_seed: int | None = None,
    lyrics_enabled: bool = False,
    lyrics_mode: str = "auto",
    lyrics_style: str = "text_cutout",
    lyrics_position: str = "upper",
    lyrics_accent_color: str = "cyan",
    lyrics_scale: float = 1.0,
    lyrics_offset: float = 0.0,
    lyrics_language: str | None = None,
    lyrics_prompt: str | None = None,
    lyrics_text: str | None = None,
    lyrics_cues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Renderuje gotowy klip / kompilację z przejściami xfade, efektami Impact FX + SFX,
    kinetycznymi napisami piosenki (Kinetic Lyrics) i ciągłym podkładem muzycznym,
    wykorzystując bezpośrednio silnik Video Montage Studio (Video-Montage / montage_engine.py).
    """
    _, ffmpeg_utils, montage_engine = load_engines()
    if not clips:
        raise ValueError("Podaj przynajmniej jeden klip do zmontowania.")

    parse_fx = getattr(montage_engine, "parse_effects_list", None)

    clip_inputs: list[Any] = []
    for item in clips:
        raw_path = item["path"] if isinstance(item, dict) else str(item)
        per_trans = item.get("transition") if isinstance(item, dict) else None
        raw_effects = item.get("effects") if isinstance(item, dict) else None
        p = Path(str(raw_path).strip().strip('"').strip("'"))
        if not p.is_file():
            raise FileNotFoundError(f"Plik klipu nie istnieje: {p}")
        meta = ffmpeg_utils.probe_video(p)
        clip_dur = float(meta["duration"])
        parsed_fx = parse_fx(raw_effects, clip_duration=clip_dur) if (parse_fx and raw_effects) else []
        clip_inputs.append(
            montage_engine.ClipInput(
                path=p.resolve(),
                duration=clip_dur,
                width=int(meta["width"]),
                height=int(meta["height"]),
                has_audio=bool(meta["has_audio"]),
                transition=per_trans or None,
                effects=parsed_fx,
            )
        )

    music_file: Path | None = None
    music_dur = 0.0
    if music_path:
        mp = Path(music_path.strip().strip('"').strip("'"))
        if not mp.is_file():
            raise FileNotFoundError(f"Plik muzyczny nie istnieje: {mp}")
        a_meta = ffmpeg_utils.probe_audio(mp)
        music_file = mp.resolve()
        music_dur = float(a_meta["duration"])

    out_dir = Path(output_dir.strip().strip('"').strip("'")) if output_dir else DEFAULT_MONTAGE_OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    if output_name and output_name.strip():
        clean_name = _safe_filename(output_name.strip(), "ai_montaz")
        if not clean_name.lower().endswith(".mp4"):
            clean_name += ".mp4"
    else:
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        clean_name = f"ai_klip_{stamp}.mp4"

    out_path = out_dir / clean_name
    if out_path.exists():
        stem = out_path.stem
        counter = 2
        while (out_dir / f"{stem}_{counter}.mp4").exists():
            counter += 1
        out_path = out_dir / f"{stem}_{counter}.mp4"

    lyrics_cfg = None
    if lyrics_enabled:
        if not hasattr(montage_engine, "LyricsConfig"):
            raise RuntimeError(
                "Zainstalowana wersja Video Montage Studio (Video-Montage) nie obsługuje Kinetic Lyrics. "
                "Zaktualizuj repozytorium PHPSmoker/Video-Montage do wersji >= 1.2.0."
            )
        lyrics_cfg = montage_engine.LyricsConfig(
            enabled=True,
            mode="manual" if lyrics_mode == "manual" else "auto",
            style=lyrics_style,
            position=lyrics_position,
            accent_color=lyrics_accent_color,
            scale=max(0.6, min(1.6, float(lyrics_scale))),
            offset=max(-3.0, min(3.0, float(lyrics_offset))),
            language=(lyrics_language.strip() if lyrics_language else None),
            prompt=(lyrics_prompt.strip() if lyrics_prompt else None),
            raw_text=lyrics_text,
            cues=list(lyrics_cues or []),
        )

    config = montage_engine.MontageConfig(
        clips=clip_inputs,
        output_path=out_path,
        resolution_preset=resolution_preset,
        fit_mode=fit_mode,
        fps=max(15, min(60, int(fps))),
        quality=quality,
        transition=transition,
        transition_duration=max(0.0, min(3.0, float(transition_duration))),
        video_fade_in=max(0.0, min(5.0, float(video_fade_in))),
        video_fade_out=max(0.0, min(5.0, float(video_fade_out))),
        orig_audio_volume=max(0.0, min(2.0, float(orig_audio_volume))),
        sfx_volume=max(0.0, min(2.0, float(sfx_volume))),
        music_path=music_file,
        music_duration=music_dur,
        music_volume=max(0.0, min(2.0, float(music_volume))),
        music_start=max(0.0, float(music_start)),
        loop_music=bool(loop_music),
        music_fade_in=max(0.0, min(10.0, float(music_fade_in))),
        music_fade_out=max(0.0, min(10.0, float(music_fade_out))),
        random_seed=random_seed,
        lyrics=lyrics_cfg,
    )

    last_stage = {"stage": "Start", "percent": 0.0}

    def _on_progress(prog: Any) -> None:
        last_stage["stage"] = prog.stage
        last_stage["percent"] = prog.percent

    cancel_event = threading.Event()
    result = montage_engine.render_montage(config, _on_progress, cancel_event)
    result["resolution_preset"] = resolution_preset
    result["fit_mode"] = fit_mode
    result["fps"] = config.fps
    result["quality"] = quality
    result["music_used"] = str(music_file) if music_file else None
    result["lyrics_enabled"] = bool(lyrics_cfg and lyrics_cfg.enabled)
    result["lyrics_style"] = lyrics_style if (lyrics_cfg and lyrics_cfg.enabled) else None
    result["size_mb"] = round(int(result["size"]) / (1024 * 1024), 2)
    return result


def open_in_explorer(target_path: str) -> dict[str, Any]:
    """Otwiera folder lub wskazuje plik w systemowym menedżerze plików (Windows/macOS/Linux)."""
    p = Path(target_path.strip().strip('"').strip("'"))
    if not p.exists():
        raise FileNotFoundError(f"Ścieżka nie istnieje: {p}")
    resolved = str(p.resolve())
    if os.name == "nt":
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", resolved])
        else:
            os.startfile(resolved)  # type: ignore[attr-defined]
        return {"opened": True, "path": resolved}
    if sys.platform == "darwin":
        args = ["open", "-R", resolved] if p.is_file() else ["open", resolved]
        subprocess.Popen(args)
        return {"opened": True, "path": resolved}
    folder = str(p.parent.resolve()) if p.is_file() else resolved
    try:
        subprocess.Popen(["xdg-open", folder])
        return {"opened": True, "path": resolved}
    except Exception:
        return {"opened": False, "path": resolved}
