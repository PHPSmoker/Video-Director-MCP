"""Bridge connecting the MCP server directly to EventCut Studio (Video-Trimmer) and Video Montage Studio (Video-Montage)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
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
    load_montage_submodules,
)


def _orientation(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "unknown"
    ratio = width / height
    if ratio > 1.15:
        return "landscape"
    if ratio < 0.85:
        return "portrait"
    return "square"


def _load_optional_montage_module(module_name: str, filename: str) -> Any | None:
    """Bezpiecznie ładuje dodatkowy moduł z katalogu Video Montage Studio (music_dsp, framing_engine, recipe_io)."""
    if module_name in sys.modules:
        return sys.modules[module_name]
    mod_file = MONTAGE_APP_DIR / filename
    if not mod_file.is_file():
        return None
    try:
        load_engines()
        spec = importlib.util.spec_from_file_location(module_name, str(mod_file))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _load_stage3_modules() -> tuple[Any | None, Any | None, Any | None]:
    """Zwraca (music_dsp, framing_engine, recipe_io) z katalogu Video Montage Studio."""
    return (
        _load_optional_montage_module("music_dsp", "music_dsp.py"),
        _load_optional_montage_module("framing_engine", "framing_engine.py"),
        _load_optional_montage_module("recipe_io", "recipe_io.py"),
    )


def _load_handoff_action_map(clip_paths: list[Path]) -> dict[str, dict[str, Any]]:
    """Odczytuje ewentualne metadane Action DNA z `.studio_handoff.json` w folderach przekazanych klipów."""
    seen_dirs: set[Path] = set()
    action_map: dict[str, dict[str, Any]] = {}
    for cp in clip_paths:
        parent = cp.parent.resolve()
        if parent in seen_dirs:
            continue
        seen_dirs.add(parent)
        hf = parent / ".studio_handoff.json"
        if not hf.is_file():
            continue
        try:
            data = json.loads(hf.read_text(encoding="utf-8"))
            for item in data.get("clips") or []:
                raw_p = item.get("path")
                if not raw_p:
                    continue
                key = str(Path(raw_p).resolve()).lower()
                action_map[key] = item
        except Exception:
            continue
    return action_map


def _natural_sort_key(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _safe_filename(name: str, fallback: str = "klip") -> str:
    base = Path(name).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return cleaned or fallback


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


def _write_mcp_studio_handoff(dest_dir: Path, trimmed_clips: list[dict[str, Any]]) -> Path | None:
    """
    Zapisuje `.studio_handoff.json` w folderze wyjściowym oraz wskaźniki najnowszego handoffu
    (`%LOCALAPPDATA%\\StudioEcosystem\\last_handoff.json` i `~/.studio_handoff_latest.json`),
    dzięki czemu wycinki z MCP można 1 kliknięciem otworzyć w GUI Video Montage Studio.
    """
    clips_entries: list[dict[str, Any]] = []
    for item in trimmed_clips:
        raw_out = item.get("output_path")
        if not raw_out:
            continue
        out_p = Path(str(raw_out))
        if not out_p.is_file():
            continue
        dur = round(
            float(
                item.get("actual_duration")
                or max(0.0, float(item.get("requested_end", 0.0)) - float(item.get("requested_start", 0.0)))
            ),
            3,
        )
        peak_raw = item.get("action_peak_sec")
        peak_sec: float | None = None
        if peak_raw is not None:
            try:
                p_val = float(peak_raw)
                peak_sec = round(max(0.0, min(dur, p_val)) if dur > 0 else max(0.0, p_val), 3)
            except (TypeError, ValueError):
                peak_sec = None

        score_raw = item.get("action_score")
        score_val: float | None = None
        if score_raw is not None:
            try:
                score_val = round(max(0.0, min(1.0, float(score_raw))), 3)
            except (TypeError, ValueError):
                score_val = None

        reason_raw = item.get("action_reason")
        reason_val = str(reason_raw).strip() if reason_raw is not None and str(reason_raw).strip() else None

        clips_entries.append({
            "path": str(out_p.resolve()),
            "filename": out_p.name,
            "duration": dur,
            "action_peak_sec": peak_sec,
            "action_reason": reason_val,
            "action_score": score_val,
        })

    if not clips_entries:
        return None

    created_at = round(time.time(), 3)
    resolved_dir = dest_dir.resolve()
    handoff_file = resolved_dir / ".studio_handoff.json"
    payload = {
        "version": 1,
        "source_app": "video-director-mcp",
        "created_at": created_at,
        "output_dir": str(resolved_dir),
        "clips": clips_entries,
    }
    if not _write_json_atomic(handoff_file, payload):
        return None

    pointer_payload = {
        "version": 1,
        "source_app": "video-director-mcp",
        "created_at": created_at,
        "output_dir": str(resolved_dir),
        "handoff_path": str(handoff_file.resolve()),
        "clip_count": len(clips_entries),
    }
    targets: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        targets.append(Path(local_app_data) / "StudioEcosystem" / "last_handoff.json")
    targets.append(Path.home() / ".studio_handoff_latest.json")
    for pointer_path in targets:
        _write_json_atomic(pointer_path, pointer_payload)

    return handoff_file


def get_studio_health() -> dict[str, Any]:
    """Sprawdza dostępność obu silników, modułów FX/Lyrics oraz FFmpeg/FFprobe."""
    video_engine, ffmpeg_utils, montage_engine = load_engines()
    effects_engine, lyrics_engine = load_montage_submodules()
    ffmpeg_path, ffprobe_path = ffmpeg_utils.find_ffmpeg_binaries()
    ffmpeg_version = ffmpeg_utils.get_ffmpeg_version()
    whisper_ok = bool(lyrics_engine.is_whisper_available()) if lyrics_engine is not None else False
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
        "supported_effects_count": len(effects_engine.EFFECT_PRESETS) if effects_engine is not None else 0,
        "supported_lyrics_styles_count": len(lyrics_engine.LYRICS_STYLES) if lyrics_engine is not None else 0,
        "resolution_presets": list(montage_engine.RESOLUTION_PRESETS.keys()),
        "video_engine_loaded": hasattr(video_engine, "trim_video"),
        "montage_engine_loaded": hasattr(montage_engine, "render_montage"),
        "effects_engine_loaded": effects_engine is not None,
        "lyrics_engine_loaded": lyrics_engine is not None,
        "whisper_available": whisper_ok,
    }


def probe_single_media(file_path: str, include_keyframes: bool = False) -> dict[str, Any]:
    """Zwraca spójne metadane pojedynczego pliku wideo (z uwzględnieniem rotacji) lub audio."""
    video_engine, ffmpeg_utils, _ = load_engines()
    path = Path(file_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik nie istnieje: {path}")

    ext = path.suffix.lower()
    if ext in ffmpeg_utils.AUDIO_EXTENSIONS:
        meta = ffmpeg_utils.probe_audio(path)
        return {"type": "audio", "name": path.name, "path": str(path.resolve()), **meta}

    # Podstawowe metadane z ffmpeg_utils (obsługuje rotację 90°/270° — spójne z analyzer i montażem)
    base_meta = ffmpeg_utils.probe_video(path)
    result: dict[str, Any] = {
        "type": "video",
        "name": path.name,
        "path": str(path.resolve()),
        **base_meta,
        "orientation": _orientation(int(base_meta["width"]), int(base_meta["height"])),
        "size_bytes": int(base_meta["size"]),
    }

    # Uzupełnij o dodatkowe szczegóły techniczne z EventCut (bez nadpisywania width/height/fps/duration)
    try:
        ec_meta = video_engine.probe_video(path).to_dict()
        for extra_key in ("video_codec", "audio_codec", "audio_tracks", "bitrate", "format_name", "pix_fmt"):
            if extra_key in ec_meta:
                result[extra_key] = ec_meta[extra_key]
    except Exception:
        pass

    if include_keyframes:
        kfs = video_engine.get_keyframes(path)
        result["keyframes_count"] = len(kfs)
        result["keyframes_sample"] = kfs[:60]
    return result


def batch_trim_segments(
    segments: list[dict[str, Any]],
    output_dir: str | None = None,
    mode: str = "smart",
    snap_keyframe: bool = False,
) -> dict[str, Any]:
    """
    Przycina listę segmentów (z jednego długiego filmu LUB wielu krótkich klipów)
    wykorzystując bezpośrednio silnik EventCut Studio (Video-Trimmer / app/video_engine.py).

    Tryby cięcia:
      - 'smart' (domyślny): hybrydowe Smart Cut co do klatki (re-encode tylko początkowego GOP, reszta stream-copy).
      - 'precise': pełny re-encode CRF 15 co do klatki.
      - 'lossless': 100% bezstratny Stream Copy (-c copy).
    """
    video_engine, _, _ = load_engines()
    if not segments:
        raise ValueError("Lista segmentów do przycięcia jest pusta.")

    mode = mode if mode in ("lossless", "smart", "precise") else "smart"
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

        # W trybach smart i precise najlepiej eksportować do .mp4 dla 100% zgodności z montażem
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
        entry: dict[str, Any] = {
            "index": idx + 1,
            "source_path": str(src.resolve()),
            "requested_start": round(start, 3),
            "requested_end": round(end, 3),
            **res,
        }
        if seg.get("action_peak_sec") is not None:
            entry["action_peak_sec"] = seg.get("action_peak_sec")
        if seg.get("action_reason") is not None:
            entry["action_reason"] = seg.get("action_reason")
        if seg.get("action_score") is not None:
            entry["action_score"] = seg.get("action_score")
        return entry

    results: list[dict[str, Any] | None] = [None] * len(segments)
    errors: list[dict[str, Any]] = []
    max_workers = 3 if mode in ("lossless", "smart") else 2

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
    handoff_file: Path | None = None
    if ordered_ok:
        try:
            handoff_file = _write_mcp_studio_handoff(dest_dir, ordered_ok)
        except Exception:
            handoff_file = None

    return {
        "output_dir": str(dest_dir.resolve()),
        "handoff_path": str(handoff_file.resolve()) if handoff_file else None,
        "mode": mode,
        "requested_count": len(segments),
        "succeeded_count": len(ordered_ok),
        "failed_count": len(errors),
        "trimmed_clips": ordered_ok,
        "errors": errors,
    }


def list_montage_options() -> dict[str, Any]:
    """Zwraca wszystkie opcje wspierane przez Video Montage Studio bezpośrednio z jego modułów."""
    _, _, montage_engine = load_engines()
    effects_engine, lyrics_engine = load_montage_submodules()
    return {
        "transitions": montage_engine.TRANSITIONS,
        "effect_presets": effects_engine.EFFECT_PRESETS if effects_engine is not None else [],
        "effect_colors": [
            {"id": c["id"], "label": c["label"], "hex": c["hex"]}
            for c in (effects_engine.EFFECT_COLORS if effects_engine is not None else [])
        ],
        "sfx_presets": effects_engine.SFX_PRESETS if effects_engine is not None else [],
        "lyrics_styles": lyrics_engine.LYRICS_STYLES if lyrics_engine is not None else [],
        "lyrics_positions": lyrics_engine.LYRICS_POSITIONS if lyrics_engine is not None else [],
        "lyrics_colors": lyrics_engine.LYRICS_COLORS if lyrics_engine is not None else [],
        "lyrics_whisper_available": bool(lyrics_engine.is_whisper_available()) if lyrics_engine is not None else False,
        "resolution_presets": {
            k: (f"{v[0]}x{v[1]}" if v else "match_first_clip")
            for k, v in montage_engine.RESOLUTION_PRESETS.items()
        },
        "fit_modes": {
            "smart_follow": "Smart Follow (ActionLock — automatyczne płynne śledzenie akcji w 9:16 / 1:1 bez ucinania)",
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


def transcribe_music_lyrics(
    music_path: str,
    music_start: float = 0.0,
    duration: float = 30.0,
    loop_music: bool = True,
    language: str | None = None,
    model_size: str = "auto",
    prompt: str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Rozpoznaje tekst piosenki z dokładnymi timestampami słów za pomocą lyrics_engine (faster-whisper + content-hash cache)."""
    _, lyrics_engine = load_montage_submodules()
    if lyrics_engine is None:
        raise RuntimeError("Moduł lyrics_engine.py nie został znaleziony w Video Montage Studio.")

    mp = Path(music_path.strip().strip('"').strip("'"))
    if not mp.is_file():
        raise FileNotFoundError(f"Plik muzyczny nie istnieje: {mp}")

    valid_models = ("auto", "tiny", "base", "small", "medium", "large-v3", "large-v3-turbo")
    if model_size not in valid_models:
        raise ValueError(f"Nieprawidłowy model Whisper '{model_size}'. Dozwolone: {', '.join(valid_models)}")

    result = lyrics_engine.transcribe_music_lyrics(
        music_path=mp.resolve(),
        music_start=max(0.0, float(music_start)),
        duration=max(0.5, min(600.0, float(duration))),
        loop_music=bool(loop_music),
        language=(language.strip() if language else None),
        model_size=model_size,
        prompt=(prompt.strip() if prompt else None),
        use_cache=bool(use_cache),
    )
    return {
        "music_path": str(mp.resolve()),
        "music_start": round(max(0.0, float(music_start)), 2),
        "duration": round(max(0.5, min(600.0, float(duration))), 2),
        "model_size": model_size,
        "words_count": len(result.get("words") or []),
        **result,
    }


def _validate_montage_params(
    *,
    montage_engine: Any,
    effects_engine: Any | None,
    lyrics_engine: Any | None,
    resolution_preset: str,
    fit_mode: str,
    clips: list[dict[str, Any]],
    lyrics_enabled: bool,
    lyrics_style: str,
    lyrics_position: str,
    lyrics_accent_color: str,
    lyrics_model_size: str,
) -> None:
    """Waliduje opcje montażu na podstawie żywych słowników silników (bez sztywnych Literal w server.py)."""
    valid_res = list(montage_engine.RESOLUTION_PRESETS.keys())
    if resolution_preset not in valid_res:
        raise ValueError(
            f"Nieznany resolution_preset='{resolution_preset}'. Dozwolone: {', '.join(valid_res)}"
        )

    valid_fit_modes = ("blur", "crop", "pad", "smart_follow")
    if fit_mode not in valid_fit_modes:
        raise ValueError(
            f"Nieznany fit_mode='{fit_mode}'. Dozwolone: {', '.join(valid_fit_modes)}"
        )

    if effects_engine is not None:
        valid_fx_types = {p["id"] for p in effects_engine.EFFECT_PRESETS}
        valid_fx_colors = {c["id"] for c in effects_engine.EFFECT_COLORS}
        valid_sfx = {s["id"] for s in effects_engine.SFX_PRESETS} | {"none"}
        for idx, item in enumerate(clips, start=1):
            raw_effects = item.get("effects") if isinstance(item, dict) else None
            for fx in (raw_effects or []):
                if not isinstance(fx, dict):
                    continue
                fx_type = fx.get("type")
                if fx_type is not None and fx_type not in valid_fx_types:
                    raise ValueError(
                        f"Klip #{idx}: nieznany typ efektu '{fx_type}'. Dozwolone: {', '.join(sorted(valid_fx_types))}"
                    )
                fx_col = fx.get("color")
                if fx_col is not None and fx_col not in valid_fx_colors:
                    raise ValueError(
                        f"Klip #{idx}: nieznany kolor efektu '{fx_col}'. Dozwolone: {', '.join(sorted(valid_fx_colors))}"
                    )
                fx_sfx = fx.get("sfx")
                if fx_sfx is not None and fx_sfx not in valid_sfx:
                    raise ValueError(
                        f"Klip #{idx}: nieznany dźwięk SFX '{fx_sfx}'. Dozwolone: {', '.join(sorted(valid_sfx))}"
                    )

    if lyrics_enabled and lyrics_engine is not None:
        valid_styles = {s["id"] for s in lyrics_engine.LYRICS_STYLES}
        valid_positions = {p["id"] for p in lyrics_engine.LYRICS_POSITIONS}
        valid_colors = {c["id"] for c in lyrics_engine.LYRICS_COLORS}
        valid_models = {"auto", "tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"}
        if lyrics_style not in valid_styles:
            raise ValueError(
                f"Nieznany lyrics_style='{lyrics_style}'. Dozwolone: {', '.join(sorted(valid_styles))}"
            )
        if lyrics_position not in valid_positions:
            raise ValueError(
                f"Nieznana lyrics_position='{lyrics_position}'. Dozwolone: {', '.join(sorted(valid_positions))}"
            )
        if lyrics_accent_color not in valid_colors:
            raise ValueError(
                f"Nieznany lyrics_accent_color='{lyrics_accent_color}'. Dozwolone: {', '.join(sorted(valid_colors))}"
            )
        if lyrics_model_size not in valid_models:
            raise ValueError(
                f"Nieznany lyrics_model_size='{lyrics_model_size}'. Dozwolone: {', '.join(sorted(valid_models))}"
            )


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
    lyrics_model_size: str = "auto",
    lyrics_prompt: str | None = None,
    lyrics_text: str | None = None,
    lyrics_cues: list[dict[str, Any]] | None = None,
    transition_whoosh: bool = False,
    smart_audio_ducking: bool = True,
    normalize_clip_audio: bool = True,
    auto_music_start: bool = False,
    beat_sync: bool = False,
    auto_impact_fx: bool = False,
) -> dict[str, Any]:
    """
    Renderuje gotowy klip / kompilację z przejściami, efektami Impact FX + SFX,
    kinetycznymi napisami piosenki (Kinetic Lyrics), inteligentnym kadrowaniem (`smart_follow`),
    synchronizacją do bitu (`beat_sync`) i automatycznym zapisem projektu `.ecmix`.
    """
    _, ffmpeg_utils, montage_engine = load_engines()
    effects_engine, lyrics_engine = load_montage_submodules()
    music_dsp, framing_engine, recipe_io = _load_stage3_modules()
    if not clips:
        raise ValueError("Podaj przynajmniej jeden klip do zmontowania.")

    _validate_montage_params(
        montage_engine=montage_engine,
        effects_engine=effects_engine,
        lyrics_engine=lyrics_engine,
        resolution_preset=resolution_preset,
        fit_mode=fit_mode,
        clips=clips,
        lyrics_enabled=lyrics_enabled,
        lyrics_style=lyrics_style,
        lyrics_position=lyrics_position,
        lyrics_accent_color=lyrics_accent_color,
        lyrics_model_size=lyrics_model_size or "auto",
    )

    parse_fx = effects_engine.parse_effects_list if effects_engine is not None else None

    # Wstępnie rozwiąż ścieżki klipów i wczytaj ewentualne Action DNA z .studio_handoff.json
    resolved_paths: list[Path] = []
    for item in clips:
        raw_path = item["path"] if isinstance(item, dict) else str(item)
        p = Path(str(raw_path).strip().strip('"').strip("'"))
        if not p.is_file():
            raise FileNotFoundError(f"Plik klipu nie istnieje: {p}")
        resolved_paths.append(p.resolve())

    handoff_map = _load_handoff_action_map(resolved_paths)
    res_tuple = montage_engine.RESOLUTION_PRESETS.get(resolution_preset)
    dst_w_hint, dst_h_hint = (res_tuple[0], res_tuple[1]) if res_tuple else (1920, 1080)

    clip_inputs: list[Any] = []
    recipe_clips_payload: list[dict[str, Any]] = []
    for idx, (item, p) in enumerate(zip(clips, resolved_paths)):
        per_trans = item.get("transition") if isinstance(item, dict) else None
        raw_effects = list(item.get("effects") or []) if isinstance(item, dict) else []
        meta = ffmpeg_utils.probe_video(p)
        clip_dur = float(meta["duration"])
        src_w, src_h = int(meta["width"]), int(meta["height"])

        h_info = handoff_map.get(str(p).lower(), {})
        peak_sec = item.get("action_peak_sec") if isinstance(item, dict) and item.get("action_peak_sec") is not None else h_info.get("action_peak_sec")
        act_reason = item.get("action_reason") if isinstance(item, dict) and item.get("action_reason") is not None else h_info.get("action_reason")
        act_score = item.get("action_score") if isinstance(item, dict) and item.get("action_score") is not None else h_info.get("action_score")

        # Autopilot Impact FX (0 tokenów LLM): dla klipów bez ręcznych efektów
        if auto_impact_fx and not raw_effects and parse_fx is not None and clip_dur >= 0.9:
            try:
                t_hit = float(peak_sec) if peak_sec is not None else round(clip_dur * 0.45, 2)
            except (TypeError, ValueError):
                t_hit = round(clip_dur * 0.45, 2)
            t_hit = round(max(0.25, min(clip_dur - 0.35, t_hit)), 2)

            fx_x, fx_y = 0.5, 0.5
            if framing_engine is not None and (fit_mode == "smart_follow" or (src_w > src_h and dst_w_hint <= dst_h_hint)):
                try:
                    fr = framing_engine.analyze_smart_framing(p, src_w, src_h, dst_w_hint, dst_h_hint, use_cache=True)
                    dom = fr.get("dominant_point")
                    if dom and len(dom) == 2:
                        fx_x = round(max(0.15, min(0.85, float(dom[0]))), 3)
                        fx_y = round(max(0.15, min(0.85, float(dom[1]))), 3)
                except Exception:
                    pass

            is_hero = (idx == 0) or (act_score is not None and float(act_score) >= 0.85) or (idx % 3 == 0)
            raw_effects = [{
                "type": "super_impact" if is_hero else "punch_shake",
                "time": t_hit,
                "intensity": 0.85 if is_hero else 0.78,
                "x": fx_x,
                "y": fx_y,
            }]

        parsed_fx = parse_fx(raw_effects, clip_duration=clip_dur) if (parse_fx and raw_effects) else []
        clip_inputs.append(
            montage_engine.ClipInput(
                path=p,
                duration=clip_dur,
                width=src_w,
                height=src_h,
                has_audio=bool(meta["has_audio"]),
                transition=per_trans or None,
                effects=parsed_fx,
            )
        )
        recipe_clips_payload.append({
            "path": str(p),
            "transition": per_trans or None,
            "effects": [e.to_dict() if hasattr(e, "to_dict") else e for e in parsed_fx],
            "action_peak_sec": peak_sec,
            "action_reason": act_reason,
            "action_score": act_score,
        })

    music_file: Path | None = None
    music_dur = 0.0
    effective_music_start = max(0.0, float(music_start))
    detected_bpm: float | None = None

    if music_path:
        mp = Path(music_path.strip().strip('"').strip("'"))
        if not mp.is_file():
            raise FileNotFoundError(f"Plik muzyczny nie istnieje: {mp}")
        a_meta = ffmpeg_utils.probe_audio(mp)
        music_file = mp.resolve()
        music_dur = float(a_meta["duration"])

        if music_dsp is not None and (auto_music_start or beat_sync):
            try:
                rhythm = music_dsp.analyze_rhythm(music_file, top_drops=5, use_cache=True)
                detected_bpm = round(float(rhythm.get("bpm") or 0.0), 1) or None
                if auto_music_start and effective_music_start <= 0.001:
                    drops = list(rhythm.get("drops") or [])
                    if drops:
                        # Preferuj najmocniejszy drop z dobrym zapasem utworu
                        best_drop = max(
                            drops,
                            key=lambda d: float(d.get("energy", 0.0)) + (0.15 if d.get("kind") == "drop" else 0.0),
                        )
                        effective_music_start = max(0.0, float(best_drop.get("suggested_music_start", 0.0)))
            except Exception:
                pass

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
        if lyrics_engine is None:
            raise RuntimeError(
                "Zainstalowana wersja Video Montage Studio (Video-Montage) nie obsługuje Kinetic Lyrics. "
                "Zaktualizuj repozytorium PHPSmoker/Video-Montage do wersji >= 1.2.0."
            )
        lyrics_cfg = lyrics_engine.LyricsConfig(
            enabled=True,
            mode="manual" if lyrics_mode == "manual" else "auto",
            style=lyrics_style,
            position=lyrics_position,
            accent_color=lyrics_accent_color,
            scale=max(0.6, min(1.6, float(lyrics_scale))),
            offset=max(-3.0, min(3.0, float(lyrics_offset))),
            language=(lyrics_language.strip() if lyrics_language else None),
            model_size=(lyrics_model_size or "auto"),
            prompt=(lyrics_prompt.strip() if lyrics_prompt else None),
            raw_text=lyrics_text,
            cues=list(lyrics_cues or []),
        )

    config_kwargs: dict[str, Any] = {
        "clips": clip_inputs,
        "output_path": out_path,
        "resolution_preset": resolution_preset,
        "fit_mode": fit_mode,
        "fps": max(15, min(60, int(fps))),
        "quality": quality,
        "transition": transition,
        "transition_duration": max(0.0, min(3.0, float(transition_duration))),
        "video_fade_in": max(0.0, min(5.0, float(video_fade_in))),
        "video_fade_out": max(0.0, min(5.0, float(video_fade_out))),
        "orig_audio_volume": max(0.0, min(2.0, float(orig_audio_volume))),
        "sfx_volume": max(0.0, min(2.0, float(sfx_volume))),
        "music_path": music_file,
        "music_duration": music_dur,
        "music_volume": max(0.0, min(2.0, float(music_volume))),
        "music_start": effective_music_start,
        "loop_music": bool(loop_music),
        "music_fade_in": max(0.0, min(10.0, float(music_fade_in))),
        "music_fade_out": max(0.0, min(10.0, float(music_fade_out))),
        "random_seed": random_seed,
        "lyrics": lyrics_cfg,
    }
    mc_fields = getattr(montage_engine.MontageConfig, "__dataclass_fields__", {})
    if "transition_whoosh" in mc_fields:
        config_kwargs["transition_whoosh"] = bool(transition_whoosh)
    if "smart_audio_ducking" in mc_fields:
        config_kwargs["smart_audio_ducking"] = bool(smart_audio_ducking)
    if "normalize_clip_audio" in mc_fields:
        config_kwargs["normalize_clip_audio"] = bool(normalize_clip_audio)
    if "beat_sync" in mc_fields:
        config_kwargs["beat_sync"] = bool(beat_sync)

    config = montage_engine.MontageConfig(**config_kwargs)

    last_stage = {"stage": "Start", "percent": 0.0}

    def _on_progress(prog: Any) -> None:
        last_stage["stage"] = prog.stage
        last_stage["percent"] = prog.percent

    cancel_event = threading.Event()
    result = montage_engine.render_montage(config, _on_progress, cancel_event)

    # Automatyczny zapis Living Edit Recipe (.ecmix) obok wynikowego MP4
    saved_recipe_path: str | None = None
    if recipe_io is not None:
        try:
            recipe_dict = recipe_io.build_recipe_dict(
                clips=recipe_clips_payload,
                music={
                    "path": str(music_file) if music_file else None,
                    "volume": float(music_volume),
                    "start": round(effective_music_start, 3),
                    "loop": bool(loop_music),
                    "fade_in": float(music_fade_in),
                    "fade_out": float(music_fade_out),
                },
                settings={
                    "transition": transition,
                    "transition_duration": float(transition_duration),
                    "transition_whoosh": bool(transition_whoosh),
                    "beat_sync": bool(beat_sync),
                    "orig_audio_volume": float(orig_audio_volume),
                    "smart_audio_ducking": bool(smart_audio_ducking),
                    "normalize_clip_audio": bool(normalize_clip_audio),
                    "sfx_volume": float(sfx_volume),
                    "resolution_preset": resolution_preset,
                    "fit_mode": fit_mode,
                    "fps": config.fps,
                    "quality": quality,
                    "video_fade_in": float(video_fade_in),
                    "video_fade_out": float(video_fade_out),
                    "output_name": out_path.name,
                },
                lyrics={
                    "enabled": bool(lyrics_cfg and lyrics_cfg.enabled),
                    "style": lyrics_style,
                    "position": lyrics_position,
                    "accent_color": lyrics_accent_color,
                    "scale": float(lyrics_scale),
                    "offset": float(lyrics_offset),
                    "language": lyrics_language,
                    "model_size": lyrics_model_size or "auto",
                    "text": lyrics_text or "",
                    "cues": list(lyrics_cues or []),
                },
                source="mcp",
            )
            saved_p = recipe_io.save_recipe(out_path.with_suffix(".ecmix"), recipe_dict)
            saved_recipe_path = str(saved_p)
        except Exception:
            saved_recipe_path = None

    result["resolution_preset"] = resolution_preset
    result["fit_mode"] = fit_mode
    result["fps"] = config.fps
    result["quality"] = quality
    result["music_used"] = str(music_file) if music_file else None
    result["music_start_used"] = round(effective_music_start, 2)
    result["bpm"] = detected_bpm
    result["lyrics_enabled"] = bool(lyrics_cfg and lyrics_cfg.enabled)
    result["lyrics_style"] = lyrics_style if (lyrics_cfg and lyrics_cfg.enabled) else None
    result["transition_whoosh"] = bool(transition_whoosh)
    result["smart_audio_ducking"] = bool(smart_audio_ducking)
    result["normalize_clip_audio"] = bool(normalize_clip_audio)
    result["beat_sync"] = bool(beat_sync)
    result["auto_music_start"] = bool(auto_music_start)
    result["auto_impact_fx"] = bool(auto_impact_fx)
    result["recipe_path"] = saved_recipe_path
    result["size_mb"] = round(int(result["size"]) / (1024 * 1024), 2)
    return result


def load_edit_recipe_file(recipe_path: str) -> dict[str, Any]:
    """Wczytuje plik projektu `.ecmix` przez `recipe_io.load_recipe()` i zwraca zwięzłe podsumowanie dla agenta MCP."""
    _, _, recipe_io = _load_stage3_modules()
    if recipe_io is None:
        raise RuntimeError("Moduł recipe_io.py nie został znaleziony w Video Montage Studio.")

    rp = Path(recipe_path.strip().strip('"').strip("'"))
    recipe = recipe_io.load_recipe(rp)
    lyrics_blk = recipe.get("lyrics") or {}
    cues_list = lyrics_blk.get("cues") or []
    return {
        "recipe_path": str(rp.resolve()),
        "version": recipe.get("version", 1),
        "source": recipe.get("source", "gui"),
        "clips_count": len(recipe.get("clips") or []),
        "clips": recipe.get("clips") or [],
        "music": recipe.get("music") or {},
        "settings": recipe.get("settings") or {},
        "lyrics": {
            "enabled": bool(lyrics_blk.get("enabled", False)),
            "style": lyrics_blk.get("style"),
            "position": lyrics_blk.get("position"),
            "accent_color": lyrics_blk.get("accent_color"),
            "language": lyrics_blk.get("language"),
            "model_size": lyrics_blk.get("model_size"),
            "cues_count": len(cues_list),
            "has_text": bool((lyrics_blk.get("text") or "").strip()),
        },
        "missing_files": recipe.get("missing_files") or [],
    }


def auto_create_montage_pipeline(
    source_path: str,
    music_path: str | None = None,
    format_preset: str = "9:16",
    style: str = "hype",
    max_clips: int = 8,
    clip_duration: float = 4.0,
    enable_lyrics: bool = False,
    lyrics_style: str = "text_cutout",
    lyrics_language: str | None = None,
    output_name: str | None = None,
) -> dict[str, Any]:
    """
    1-wywołaniowy Autopilot Rolek (0 obrazków Vision, minimalny koszt tokenów LLM):
    przyjmuje folder klipów LUB pojedynczy długi plik wideo, automatycznie wycina highlighty (Smart Cut),
    dobiera muzykę/drop/bity (RhythmDNA), kadrowanie (ActionLock `smart_follow`) oraz styl montażu,
    renderuje gotowy MP4 i zapisuje edytowalny projekt `.ecmix`.
    """
    from analyzer import detect_highlights

    _, ffmpeg_utils, _ = load_engines()
    src = Path(source_path.strip().strip('"').strip("'"))
    if not src.exists():
        raise FileNotFoundError(f"Ścieżka źródłowa nie istnieje: {src}")

    max_clips = max(1, min(20, int(max_clips)))
    clip_duration = max(1.2, min(20.0, float(clip_duration)))
    style_norm = style.strip().lower() if style else "hype"
    if style_norm not in ("hype", "cinematic", "clean"):
        raise ValueError(f"Nieznany style='{style}'. Dozwolone: hype, cinematic, clean")

    fmt_norm = format_preset.strip() if format_preset else "9:16"
    fmt_map = {
        "9:16": ("9:16_1080", "smart_follow"),
        "1:1": ("1:1_1080", "smart_follow"),
        "16:9": ("16:9_1080", "blur"),
    }
    if fmt_norm not in fmt_map:
        raise ValueError(f"Nieznany format_preset='{format_preset}'. Dozwolone: 9:16, 16:9, 1:1")
    resolution_preset, fit_mode = fmt_map[fmt_norm]

    style_presets = {
        "hype": {
            "transition": "inertia_whip",
            "transition_duration": 0.35,
            "transition_whoosh": True,
            "auto_impact_fx": True,
        },
        "cinematic": {
            "transition": "luma_dissolve",
            "transition_duration": 0.60,
            "transition_whoosh": False,
            "auto_impact_fx": False,
        },
        "clean": {
            "transition": "shutter_breath",
            "transition_duration": 0.40,
            "transition_whoosh": False,
            "auto_impact_fx": False,
        },
    }
    sp = style_presets[style_norm]

    resolved_music: str | None = music_path
    clips_payload: list[dict[str, Any]] = []

    if src.is_file():
        # Pojedynczy (długi) plik wideo -> wykryj highlighty -> wytnij Smart Cutem z Action DNA
        hl = detect_highlights(
            str(src),
            target_segments=max_clips,
            segment_duration=clip_duration,
            min_gap_sec=max(1.5, clip_duration * 0.5),
        )
        highlights = hl.get("highlights") or []
        if not highlights:
            raise RuntimeError(f"Nie udało się wyznaczyć segmentów z pliku: {src.name}")

        segments: list[dict[str, Any]] = []
        for idx, h in enumerate(highlights[:max_clips], start=1):
            st = float(h["start"])
            en = float(h["end"])
            dur = max(0.5, en - st)
            reasons = h.get("reasons") or []
            segments.append({
                "input_path": str(src.resolve()),
                "start": st,
                "end": en,
                "label": f"hl_{idx:02d}",
                "action_peak_sec": round(dur * 0.45, 2),
                "action_reason": str(reasons[0]) if reasons else "highlight",
                "action_score": min(1.0, max(0.0, float(h.get("score", 0.7)))),
            })

        trimmed = batch_trim_segments(segments=segments, mode="smart")
        if trimmed["succeeded_count"] == 0:
            raise RuntimeError(f"Wycinanie segmentów nie powiodło się: {trimmed.get('errors')}")
        for tc in trimmed["trimmed_clips"]:
            clips_payload.append({
                "path": tc["output_path"],
                "action_peak_sec": tc.get("action_peak_sec"),
                "action_reason": tc.get("action_reason"),
                "action_score": tc.get("action_score"),
            })
    else:
        # Folder klipów: najpierw sprawdź .studio_handoff.json, inaczej natural sort plików wideo
        handoff_file = src / ".studio_handoff.json"
        if handoff_file.is_file():
            try:
                h_data = json.loads(handoff_file.read_text(encoding="utf-8"))
                for item in (h_data.get("clips") or [])[:max_clips]:
                    cp = Path(str(item.get("path") or ""))
                    if cp.is_file():
                        clips_payload.append({
                            "path": str(cp.resolve()),
                            "action_peak_sec": item.get("action_peak_sec"),
                            "action_reason": item.get("action_reason"),
                            "action_score": item.get("action_score"),
                        })
            except Exception:
                clips_payload = []

        if not clips_payload:
            video_files = [
                p for p in src.iterdir()
                if p.is_file() and p.suffix.lower() in ffmpeg_utils.VIDEO_EXTENSIONS
            ]
            video_files.sort(key=lambda p: _natural_sort_key(p.name))
            video_files = video_files[:max_clips]
            if not video_files:
                raise FileNotFoundError(f"Nie znaleziono żadnych plików wideo w folderze: {src}")

            to_trim: list[tuple[int, dict[str, Any]]] = []
            direct_entries: list[dict[str, Any] | None] = [None] * len(video_files)

            for idx, vp in enumerate(video_files):
                meta = ffmpeg_utils.probe_video(vp)
                dur = float(meta["duration"])
                if dur > clip_duration * 1.8:
                    hl = detect_highlights(str(vp), target_segments=1, segment_duration=clip_duration, min_gap_sec=1.0)
                    h0 = (hl.get("highlights") or [None])[0]
                    st = float(h0["start"]) if h0 else max(0.0, (dur - clip_duration) * 0.5)
                    en = float(h0["end"]) if h0 else min(dur, st + clip_duration)
                    seg = {
                        "input_path": str(vp.resolve()),
                        "start": st,
                        "end": en,
                        "label": vp.stem,
                        "action_peak_sec": round((en - st) * 0.45, 2),
                        "action_reason": str((h0.get("reasons") or ["highlight"])[0]) if h0 else "highlight",
                        "action_score": min(1.0, max(0.0, float(h0.get("score", 0.7)))) if h0 else 0.7,
                    }
                    to_trim.append((idx, seg))
                else:
                    direct_entries[idx] = {
                        "path": str(vp.resolve()),
                        "action_peak_sec": round(dur * 0.45, 2),
                    }

            if to_trim:
                tr_res = batch_trim_segments(segments=[s for _, s in to_trim], mode="smart")
                tr_by_idx = {tc["index"] - 1: tc for tc in tr_res.get("trimmed_clips") or []}
                for pos_in_batch, (orig_idx, _seg) in enumerate(to_trim):
                    tc = tr_by_idx.get(pos_in_batch)
                    if tc:
                        direct_entries[orig_idx] = {
                            "path": tc["output_path"],
                            "action_peak_sec": tc.get("action_peak_sec"),
                            "action_reason": tc.get("action_reason"),
                            "action_score": tc.get("action_score"),
                        }

            clips_payload = [c for c in direct_entries if c is not None]

        # Jeśli nie podano music_path, a w folderze jest dokładnie 1 plik audio — użyj go automatycznie
        if resolved_music is None:
            audio_files = [
                p for p in src.iterdir()
                if p.is_file() and p.suffix.lower() in ffmpeg_utils.AUDIO_EXTENSIONS
            ]
            if len(audio_files) == 1:
                resolved_music = str(audio_files[0].resolve())

    if not clips_payload:
        raise RuntimeError("Brak poprawnych klipów do zmontowania.")

    has_music = bool(resolved_music)
    res = render_montage_video(
        clips=clips_payload,
        output_name=output_name,
        resolution_preset=resolution_preset,
        fit_mode=fit_mode,
        fps=30,
        quality="balanced",
        transition=sp["transition"],
        transition_duration=sp["transition_duration"],
        transition_whoosh=sp["transition_whoosh"],
        smart_audio_ducking=True,
        normalize_clip_audio=True,
        music_path=resolved_music,
        auto_music_start=has_music,
        beat_sync=has_music,
        auto_impact_fx=sp["auto_impact_fx"],
        lyrics_enabled=bool(enable_lyrics and has_music),
        lyrics_mode="auto",
        lyrics_style=lyrics_style,
        lyrics_language=lyrics_language,
    )

    return {
        "output_path": res["path"],
        "recipe_path": res.get("recipe_path"),
        "duration": res["duration"],
        "resolution": f"{res['width']}x{res['height']}",
        "fit_mode": fit_mode,
        "clips_used": len(clips_payload),
        "bpm": res.get("bpm"),
        "music_start": res.get("music_start_used", 0.0),
        "style": style_norm,
        "lyrics_words": int(res.get("lyrics_words_count", 0)),
        "size_mb": res.get("size_mb"),
    }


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
