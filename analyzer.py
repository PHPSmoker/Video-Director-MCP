"""Analizator wideo i audio dla AI Reżysera: skanowanie, detekcja highlightów, analiza muzyki i storyboardy."""

from __future__ import annotations

import array
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from config import CACHE_DIR, MONTAGE_APP_DIR, STORYBOARDS_DIR, load_engines

try:
    import numpy as _np
except Exception:
    _np = None

SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _file_content_hash(path: Path) -> str:
    """Błyskawiczny content-hash pliku: sha1(size + pierwsze 64KB + ostatnie 64KB)."""
    chunk_size = 65536
    size = path.stat().st_size
    h = hashlib.sha1()
    h.update(str(size).encode("ascii"))
    with path.open("rb") as f:
        if size <= chunk_size * 2:
            h.update(f.read())
        else:
            h.update(f.read(chunk_size))
            f.seek(max(0, size - chunk_size))
            h.update(f.read(chunk_size))
    return h.hexdigest()[:16]


def _read_json_cache(cache_file: Path) -> dict[str, Any] | None:
    if not cache_file.is_file():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json_cache(cache_file: Path, payload: dict[str, Any]) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cache_file)
    except Exception:
        pass


def format_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_int = int(seconds)
    tenths = int(round((seconds - total_int) * 10))
    if tenths == 10:
        total_int += 1
        tenths = 0
    hrs, rem = divmod(total_int, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{secs:02d}.{tenths}"
    return f"{mins:02d}:{secs:02d}.{tenths}"


def _natural_sort_key(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\consolab.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _orientation(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "unknown"
    ratio = width / height
    if ratio > 1.15:
        return "landscape"
    if ratio < 0.85:
        return "portrait"
    return "square"


def scan_media_folder(folder_path: str, recursive: bool = False) -> dict[str, Any]:
    """Skanuje folder i zwraca metadane wszystkich plików wideo oraz audio."""
    _, ffmpeg_utils, _ = load_engines()
    folder = Path(folder_path.strip().strip('"').strip("'"))
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Folder nie istnieje: {folder}")

    iterator = folder.rglob("*") if recursive else folder.iterdir()
    video_paths: list[Path] = []
    audio_paths: list[Path] = []
    for p in iterator:
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in ffmpeg_utils.VIDEO_EXTENSIONS:
            video_paths.append(p)
        elif ext in ffmpeg_utils.AUDIO_EXTENSIONS:
            audio_paths.append(p)

    video_paths.sort(key=lambda p: _natural_sort_key(str(p.relative_to(folder))))
    audio_paths.sort(key=lambda p: _natural_sort_key(str(p.relative_to(folder))))

    videos: list[dict[str, Any]] = []
    audios: list[dict[str, Any]] = []
    errors: list[str] = []

    def _probe_v(p: Path) -> dict[str, Any]:
        meta = ffmpeg_utils.probe_video(p)
        return {
            "name": p.name,
            "path": str(p.resolve()),
            "duration": meta["duration"],
            "duration_fmt": format_timestamp(meta["duration"]),
            "width": meta["width"],
            "height": meta["height"],
            "orientation": _orientation(meta["width"], meta["height"]),
            "fps": meta["fps"],
            "has_audio": meta["has_audio"],
            "codec": meta["codec"],
            "size_mb": round(meta["size"] / (1024 * 1024), 2),
        }

    def _probe_a(p: Path) -> dict[str, Any]:
        meta = ffmpeg_utils.probe_audio(p)
        return {
            "name": p.name,
            "path": str(p.resolve()),
            "duration": meta["duration"],
            "duration_fmt": format_timestamp(meta["duration"]),
            "codec": meta["codec"],
            "sample_rate": meta["sample_rate"],
            "channels": meta["channels"],
            "size_mb": round(meta["size"] / (1024 * 1024), 2),
        }

    if video_paths:
        with ThreadPoolExecutor(max_workers=min(8, len(video_paths))) as pool:
            futs = [(p, pool.submit(_probe_v, p)) for p in video_paths]
            for p, fut in futs:
                try:
                    videos.append(fut.result())
                except Exception as exc:
                    errors.append(f"{p.name}: {exc}")

    if audio_paths:
        with ThreadPoolExecutor(max_workers=min(4, len(audio_paths))) as pool:
            futs = [(p, pool.submit(_probe_a, p)) for p in audio_paths]
            for p, fut in futs:
                try:
                    audios.append(fut.result())
                except Exception as exc:
                    errors.append(f"{p.name}: {exc}")

    total_video_sec = round(sum(v["duration"] for v in videos), 2)
    return {
        "folder": str(folder.resolve()),
        "video_count": len(videos),
        "audio_count": len(audios),
        "total_video_duration": total_video_sec,
        "total_video_duration_fmt": format_timestamp(total_video_sec),
        "videos": videos,
        "audios": audios,
        "errors": errors,
    }


def _compute_audio_rms_envelope(
    media_path: Path,
    window_sec: float = 0.5,
    sample_rate: int = 8000,
) -> list[float]:
    """Błyskawicznie wylicza profil głośności (RMS 0..1) w oknach co `window_sec` sekund (zwektoryzowane w NumPy)."""
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    cmd = [
        ffmpeg_path,
        "-v", "error",
        "-i", str(media_path),
        "-vn", "-sn", "-dn",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-f", "s16le",
        "-acodec", "pcm_s16le",
        "pipe:1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=SUBPROCESS_FLAGS,
    )

    samples_per_win = max(1, int(sample_rate * window_sec))
    bytes_per_win = samples_per_win * 2
    rms_values: list[float] = []
    buf = bytearray()

    assert proc.stdout is not None
    try:
        while True:
            chunk = proc.stdout.read(bytes_per_win * 32)
            if not chunk:
                break
            buf.extend(chunk)
            n_full = len(buf) // bytes_per_win
            if n_full > 0:
                take = n_full * bytes_per_win
                raw_block = bytes(buf[:take])
                del buf[:take]
                if _np is not None:
                    mat = _np.frombuffer(raw_block, dtype=_np.int16).astype(_np.float32).reshape(n_full, samples_per_win)
                    vals = _np.sqrt(_np.mean(mat * mat, axis=1)) / 32768.0
                    rms_values.extend(vals.tolist())
                else:
                    for wi in range(n_full):
                        w_bytes = raw_block[wi * bytes_per_win : (wi + 1) * bytes_per_win]
                        arr = array.array("h")
                        arr.frombytes(w_bytes)
                        mean_sq = sum(s * s for s in arr) / len(arr)
                        rms_values.append(math.sqrt(mean_sq) / 32768.0)

        if len(buf) >= 2:
            even_len = len(buf) - (len(buf) % 2)
            tail_bytes = bytes(buf[:even_len])
            if _np is not None:
                arr_np = _np.frombuffer(tail_bytes, dtype=_np.int16).astype(_np.float32)
                if arr_np.size > 0:
                    rms_values.append(float(_np.sqrt(_np.mean(arr_np * arr_np)) / 32768.0))
            else:
                arr = array.array("h")
                arr.frombytes(tail_bytes)
                if len(arr) > 0:
                    mean_sq = sum(s * s for s in arr) / len(arr)
                    rms_values.append(math.sqrt(mean_sq) / 32768.0)
    finally:
        proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        proc.wait(timeout=30)

    return rms_values


def _detect_visual_motion_and_scenes(
    video_path: Path,
    duration: float,
    n_bins: int,
    scene_threshold: float = 0.28,
) -> tuple[list[float], list[float]]:
    """
    Szybka analiza ruchu i zmian scen spójna z EventCut Studio:
    używa `-skip_frame noref`, `scale=160:90` i `scdet=t=0` w jednym przebiegu FFmpeg.
    Zwraca (motion_curve[n_bins] w skali 0..1.5, scene_times[]).
    """
    if duration <= 0.2 or n_bins <= 0:
        return [0.0] * max(1, n_bins), []

    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    sample_fps = 1 if duration > 300.0 else 2
    vf = f"fps={sample_fps},scale=160:90:flags=fast_bilinear,scdet=t=0,metadata=print:file=-"

    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel", "error",
        "-skip_frame", "noref",
        "-i", str(video_path),
        "-an", "-sn", "-dn",
        "-vf", vf,
        "-f", "null",
        "-",
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=SUBPROCESS_FLAGS,
        timeout=max(90, int(duration * 0.4) + 45),
    )

    if res.returncode != 0 or not res.stdout:
        return [0.0] * n_bins, []

    mafd_bins = [0.0] * n_bins
    score_bins = [0.0] * n_bins
    scene_times: list[float] = []
    # Próg scdet.score to 0..100 (odpowiednik scene_threshold 0..1)
    scd_thresh = max(8.0, min(90.0, float(scene_threshold) * 100.0))

    cur_time: float | None = None
    cur_mafd = 0.0
    cur_score = 0.0

    def _commit() -> None:
        if cur_time is None or cur_time < 0.0:
            return
        idx = min(n_bins - 1, max(0, int((cur_time / duration) * n_bins)))
        if cur_mafd > mafd_bins[idx]:
            mafd_bins[idx] = cur_mafd
        if cur_score > score_bins[idx]:
            score_bins[idx] = cur_score
        if cur_time > 0.35 and cur_score >= scd_thresh:
            t_r = round(cur_time, 2)
            if not scene_times or (t_r - scene_times[-1]) >= 0.4:
                scene_times.append(t_r)

    for line in res.stdout.splitlines():
        s = line.strip()
        if s.startswith("frame:"):
            _commit()
            cur_time = None
            cur_mafd = 0.0
            cur_score = 0.0
            if "pts_time:" in s:
                try:
                    cur_time = float(s.split("pts_time:", 1)[1].split()[0])
                except ValueError:
                    cur_time = None
        elif s.startswith("lavfi.scd.mafd="):
            try:
                cur_mafd = float(s.split("=", 1)[1])
            except ValueError:
                pass
        elif s.startswith("lavfi.scd.score="):
            try:
                cur_score = float(s.split("=", 1)[1])
            except ValueError:
                pass
    _commit()

    # Stłumienie skoku na klatce 0 (czarny -> pierwsza klatka)
    if n_bins > 2:
        mafd_bins[0] *= 0.15
        score_bins[0] *= 0.15

    # Ciągły ruch (mafd) + ograniczony wpływ pojedynczych twardych cięć (score)
    raw_vis = [0.75 * mafd_bins[i] + 0.25 * min(score_bins[i], 35.0) for i in range(n_bins)]
    max_v = max(raw_vis) if raw_vis else 0.0
    if max_v <= 0.2:
        return [0.0] * n_bins, scene_times

    sv = sorted(raw_vis)
    lo = sv[int(len(sv) * 0.15)]
    hi = max(sv[min(len(sv) - 1, int(len(sv) * 0.96))], max_v * 0.4, lo + 1e-6)
    norm_motion = [min(1.5, max(0.0, (v - lo) / (hi - lo)) * 1.25) for v in raw_vis]
    return norm_motion, scene_times


def detect_highlights(
    video_path: str,
    target_segments: int = 8,
    segment_duration: float = 4.5,
    scene_threshold: float = 0.28,
    analyze_audio: bool = True,
    analyze_scenes: bool = True,
    min_gap_sec: float = 3.0,
) -> dict[str, Any]:
    """
    Analizuje film (szczególnie długometrażowy) i wyznacza najlepsze kandydaty na highlighty
    na podstawie skoków głośności / energii audio oraz szybkiej analizy ruchu i zmian scen (`scdet`).
    Wykorzystuje równoległe przetwarzanie Audio+Wideo i dyskowy content-hash cache.
    """
    _, ffmpeg_utils, _ = load_engines()
    path = Path(video_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik wideo nie istnieje: {path}")

    meta = ffmpeg_utils.probe_video(path)
    duration = float(meta["duration"])
    if duration <= 0.5:
        raise ValueError(f"Film '{path.name}' jest zbyt krótki ({duration}s).")

    target_segments = max(1, min(30, int(target_segments)))
    segment_duration = max(1.0, min(duration, float(segment_duration)))
    win_sec = 0.5
    n_bins = max(1, int(math.ceil(duration / win_sec)))

    run_audio = bool(analyze_audio and meta["has_audio"])
    run_visual = bool(analyze_scenes)

    content_hash = _file_content_hash(path)
    cache_file = CACHE_DIR / (
        f"hl_v2_{content_hash}_a{int(run_audio)}_v{int(run_visual)}_t{int(round(scene_threshold * 100))}.json"
    )
    cached_data = _read_json_cache(cache_file)

    audio_rms: list[float] = []
    motion_scores: list[float] = [0.0] * n_bins
    scene_times: list[float] = []
    from_cache = False

    if cached_data is not None and int(cached_data.get("n_bins", 0)) == n_bins:
        audio_rms = list(cached_data.get("audio_rms") or [])
        motion_scores = list(cached_data.get("motion_scores") or ([0.0] * n_bins))
        scene_times = list(cached_data.get("scene_times") or [])
        from_cache = True
    else:
        def _do_audio() -> list[float]:
            try:
                return _compute_audio_rms_envelope(path, window_sec=win_sec)
            except Exception:
                return []

        def _do_visual() -> tuple[list[float], list[float]]:
            try:
                return _detect_visual_motion_and_scenes(path, duration, n_bins, scene_threshold=scene_threshold)
            except Exception:
                return [0.0] * n_bins, []

        if run_audio and run_visual:
            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_a = pool.submit(_do_audio)
                fut_v = pool.submit(_do_visual)
                audio_rms = fut_a.result()
                motion_scores, scene_times = fut_v.result()
        elif run_audio:
            audio_rms = _do_audio()
        elif run_visual:
            motion_scores, scene_times = _do_visual()

        _write_json_cache(
            cache_file,
            {
                "n_bins": n_bins,
                "duration": duration,
                "audio_rms": [round(x, 5) for x in audio_rms],
                "motion_scores": [round(x, 4) for x in motion_scores],
                "scene_times": scene_times,
            },
        )

    # Zbuduj tablicę wyników co 0.5 s
    audio_scores = [0.0] * n_bins
    spike_scores = [0.0] * n_bins
    scene_scores = [0.0] * n_bins

    if audio_rms:
        # Normalizacja percentylem 95, żeby pojedynczy przester nie zabił skali
        sorted_rms = sorted(audio_rms)
        p95 = sorted_rms[min(len(sorted_rms) - 1, int(len(sorted_rms) * 0.95))] or 1e-5
        med = sorted_rms[len(sorted_rms) // 2]
        for i in range(min(n_bins, len(audio_rms))):
            audio_scores[i] = min(1.5, audio_rms[i] / p95)
            # Nagły skok głośności względem ostatnich ~3 sekund (6 okien)
            prev_slice = audio_rms[max(0, i - 6) : i]
            local_base = (sum(prev_slice) / len(prev_slice)) if prev_slice else med
            delta = max(0.0, audio_rms[i] - local_base)
            spike_scores[i] = min(1.5, delta / max(p95 * 0.45, 1e-5))

    if scene_times:
        for t in scene_times:
            idx = min(n_bins - 1, max(0, int(t / win_sec)))
            scene_scores[idx] += 1.0
        # Lekkie rozmycie sąsiedztwa (+/- 1s)
        smoothed = [0.0] * n_bins
        for i in range(n_bins):
            s = (
                scene_scores[i]
                + 0.5 * (scene_scores[i - 1] if i > 0 else 0.0)
                + 0.5 * (scene_scores[i + 1] if i + 1 < n_bins else 0.0)
            )
            smoothed[i] = min(1.5, s / 2.0)
        scene_scores = smoothed

    has_motion_signal = any(m > 0.05 for m in motion_scores)

    # Łączny score w oknie o długości segment_duration
    seg_bins = max(1, int(round(segment_duration / win_sec)))
    window_candidates: list[tuple[float, int, list[str]]] = []

    for start_bin in range(0, max(1, n_bins - seg_bins + 1)):
        end_bin = min(n_bins, start_bin + seg_bins)
        span = max(1, end_bin - start_bin)

        a_avg = sum(audio_scores[start_bin:end_bin]) / span
        a_peak = max(audio_scores[start_bin:end_bin]) if audio_rms else 0.0
        sp_peak = max(spike_scores[start_bin:end_bin]) if audio_rms else 0.0
        m_avg = sum(motion_scores[start_bin:end_bin]) / span
        m_peak = max(motion_scores[start_bin:end_bin]) if has_motion_signal else 0.0
        sc_avg = sum(scene_scores[start_bin:end_bin]) / span
        sc_peak = max(scene_scores[start_bin:end_bin]) if scene_times else 0.0

        visual_score = 0.65 * (0.55 * m_avg + 0.45 * m_peak) + 0.35 * ((sc_avg + sc_peak) * 0.5)
        score = (0.25 * a_avg) + (0.20 * a_peak) + (0.22 * sp_peak) + (0.33 * visual_score)

        reasons: list[str] = []
        if sp_peak >= 0.75:
            reasons.append("audio_spike")
        if a_peak >= 0.85:
            reasons.append("high_audio_energy")
        if m_peak >= 0.75:
            reasons.append("high_visual_motion")
        if sc_peak >= 0.6:
            reasons.append("dynamic_scene_change")
        if not reasons:
            reasons.append("steady_segment")

        window_candidates.append((score, start_bin, reasons))

    # Wybór non-maximum suppression z zachowaniem min_gap_sec
    window_candidates.sort(key=lambda x: x[0], reverse=True)
    selected: list[dict[str, Any]] = []
    min_center_dist = segment_duration + max(0.0, float(min_gap_sec))

    for score, start_bin, reasons in window_candidates:
        if len(selected) >= target_segments:
            break
        st = round(start_bin * win_sec, 2)
        en = round(min(duration, st + segment_duration), 2)
        center = (st + en) / 2.0
        if any(abs(center - ((s["start"] + s["end"]) / 2.0)) < min_center_dist for s in selected):
            continue
        selected.append({
            "start": st,
            "end": en,
            "start_fmt": format_timestamp(st),
            "end_fmt": format_timestamp(en),
            "duration": round(en - st, 2),
            "score": round(score, 3),
            "reasons": reasons,
        })

    # Jeśli film nie miał wystarczająco wyraźnych peaków, dopełnij równomiernie
    if len(selected) < target_segments and duration > segment_duration * 1.5:
        step = max(segment_duration, (duration - segment_duration) / max(1, target_segments))
        for k in range(target_segments):
            if len(selected) >= target_segments:
                break
            st = round(min(max(0.0, duration - segment_duration), k * step + step * 0.25), 2)
            en = round(min(duration, st + segment_duration), 2)
            center = (st + en) / 2.0
            if any(abs(center - ((s["start"] + s["end"]) / 2.0)) < segment_duration * 0.8 for s in selected):
                continue
            selected.append({
                "start": st,
                "end": en,
                "start_fmt": format_timestamp(st),
                "end_fmt": format_timestamp(en),
                "duration": round(en - st, 2),
                "score": 0.1,
                "reasons": ["even_coverage"],
            })

    # Zwróć posortowane chronologicznie + ranking energii
    selected_by_score = sorted(selected, key=lambda x: x["score"], reverse=True)
    for rank, item in enumerate(selected_by_score, start=1):
        item["rank"] = rank
    selected.sort(key=lambda x: x["start"])

    # Zwięzła mapa energii (podzielona na 12 stref czasowych)
    zones = 12
    zone_len = duration / zones
    energy_timeline: list[dict[str, Any]] = []
    for z in range(zones):
        z_st = z * zone_len
        z_en = (z + 1) * zone_len
        b0 = int(z_st / win_sec)
        b1 = max(b0 + 1, min(n_bins, int(z_en / win_sec)))
        a_val = round(sum(audio_scores[b0:b1]) / max(1, b1 - b0), 2) if audio_rms else 0.0
        m_val = round(sum(motion_scores[b0:b1]) / max(1, b1 - b0), 2) if has_motion_signal else 0.0
        sc_cnt = sum(1 for t in scene_times if z_st <= t < z_en)
        energy_timeline.append({
            "range": f"{format_timestamp(z_st)}-{format_timestamp(z_en)}",
            "audio_energy": a_val,
            "visual_motion": m_val,
            "scene_changes": sc_cnt,
        })

    return {
        "video": str(path.resolve()),
        "name": path.name,
        "duration": duration,
        "duration_fmt": format_timestamp(duration),
        "width": meta["width"],
        "height": meta["height"],
        "orientation": _orientation(meta["width"], meta["height"]),
        "has_audio": meta["has_audio"],
        "cached": from_cache,
        "total_scene_changes_detected": len(scene_times),
        "highlights": selected,
        "energy_timeline": energy_timeline,
    }


def _load_music_dsp_module() -> Any | None:
    """Bezpiecznie ładuje moduł music_dsp (RhythmDNA) z katalogu Video Montage Studio."""
    import importlib.util
    import sys

    if "music_dsp" in sys.modules:
        return sys.modules["music_dsp"]
    dsp_file = MONTAGE_APP_DIR / "music_dsp.py"
    if not dsp_file.is_file():
        return None
    try:
        load_engines()
        spec = importlib.util.spec_from_file_location("music_dsp", str(dsp_file))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules["music_dsp"] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def analyze_music_track(audio_path: str, top_moments: int = 5) -> dict[str, Any]:
    """
    Analizuje plik muzyczny przez RhythmDNA (`music_dsp.analyze_rhythm`) i zwraca kompaktowy,
    oszczędzający tokeny JSON (BPM, liczba bitów, top dropy z `suggested_music_start` oraz strefy wokalu — bez zrzucania listy `beats[]`).
    """
    _, ffmpeg_utils, _ = load_engines()
    path = Path(audio_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik audio nie istnieje: {path}")

    top_moments = max(1, min(12, int(top_moments)))
    music_dsp = _load_music_dsp_module()
    if music_dsp is not None:
        rhythm = music_dsp.analyze_rhythm(path, top_drops=top_moments, use_cache=True)
        dur = round(float(rhythm.get("duration") or 0.0), 2)
        drops_raw = list(rhythm.get("drops") or [])[:top_moments]
        moments_compact = [
            {
                "timestamp": round(float(d.get("time", 0.0)), 2),
                "time_fmt": str(d.get("time_fmt") or format_timestamp(float(d.get("time", 0.0)))),
                "energy": round(float(d.get("energy", 0.0)), 2),
                "kind": str(d.get("kind") or "drop"),
                "suggested_music_start": round(float(d.get("suggested_music_start", 0.0)), 2),
            }
            for d in drops_raw
        ]
        vocal_ranges = list(rhythm.get("vocal_ranges") or [])[:12]
        return {
            "audio_path": str(path.resolve()),
            "path": str(path.resolve()),
            "name": path.name,
            "duration": dur,
            "duration_fmt": format_timestamp(dur),
            "bpm": round(float(rhythm.get("bpm") or 120.0), 1),
            "beats_count": len(rhythm.get("beats") or []),
            "top_moments": moments_compact,
            "vocal_ranges": vocal_ranges,
            "cached": bool(rhythm.get("cached", False)),
        }

    # Bezpieczny fallback gdyby music_dsp.py nie było jeszcze dostępne
    meta = ffmpeg_utils.probe_audio(path)
    duration = float(meta["duration"])
    win_sec = 1.0

    content_hash = _file_content_hash(path)
    cache_file = CACHE_DIR / f"music_v2_{content_hash}.json"
    cached_data = _read_json_cache(cache_file)

    from_cache = False
    if cached_data is not None and isinstance(cached_data.get("rms"), list):
        rms = [float(x) for x in cached_data["rms"]]
        from_cache = True
    else:
        rms = _compute_audio_rms_envelope(path, window_sec=win_sec)
        _write_json_cache(
            cache_file,
            {
                "duration": duration,
                "win_sec": win_sec,
                "rms": [round(x, 5) for x in rms],
            },
        )

    peaks: list[dict[str, Any]] = []
    if rms:
        max_r = max(rms) or 1e-5
        scored: list[tuple[float, int, str]] = []
        for i in range(len(rms)):
            norm_e = rms[i] / max_r
            prev = sum(rms[max(0, i - 4) : i]) / max(1, len(rms[max(0, i - 4) : i])) if i > 0 else rms[0]
            jump = max(0.0, (rms[i] - prev) / max_r)
            tail_penalty = 0.4 if (duration - i * win_sec) < 12.0 else 1.0
            total = (0.55 * jump + 0.45 * norm_e) * tail_penalty
            kind = "drop_or_buildup" if jump >= 0.22 else "high_energy_section"
            scored.append((total, i, kind))

        scored.sort(key=lambda x: x[0], reverse=True)
        for score, idx, kind in scored:
            if len(peaks) >= top_moments:
                break
            ts = round(idx * win_sec, 1)
            if any(abs(ts - p["timestamp"]) < 10.0 for p in peaks):
                continue
            peaks.append({
                "timestamp": ts,
                "time_fmt": format_timestamp(ts),
                "energy": round(rms[idx] / max_r, 2),
                "kind": kind,
                "suggested_music_start": round(max(0.0, ts - 2.0), 1),
            })
        peaks.sort(key=lambda x: x["timestamp"])

    return {
        "audio_path": str(path.resolve()),
        "path": str(path.resolve()),
        "name": path.name,
        "duration": round(duration, 2),
        "duration_fmt": format_timestamp(duration),
        "bpm": None,
        "beats_count": 0,
        "top_moments": peaks,
        "vocal_ranges": [],
        "cached": from_cache,
    }


def _extract_single_frame(
    ffmpeg_path: str,
    video_path: Path,
    timestamp: float,
    out_jpg: Path,
    tile_width: int,
) -> bool:
    cmd = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-an", "-sn", "-dn",
        "-ss", f"{max(0.0, timestamp):.3f}",
        "-i", str(video_path),
        "-frames:v", "1",
        "-vf", f"scale={tile_width}:-2:flags=fast_bilinear",
        "-q:v", "4",
        str(out_jpg),
    ]
    res = subprocess.run(cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS, timeout=20)
    if res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0:
        return True
    if timestamp > 0:
        ss_idx = cmd.index("-ss") + 1
        cmd[ss_idx] = "0.000"
        res = subprocess.run(cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS, timeout=20)
        return res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0
    return False


def _extract_frames_strip_ffmpeg(
    ffmpeg_path: str,
    video_path: Path,
    timestamps: list[float],
    tile_w: int,
    tile_h: int,
    tmp_dir: Path,
    prefix: str = "strip",
    max_batch: int = 16,
) -> list[Image.Image] | None:
    """
    Szybka ekstrakcja wielu klatek jednym procesem FFmpeg (multi-seek `-an -sn -dn -ss ... -i ...` + `hstack`).
    Dla > max_batch klatek automatycznie dzieli na mniejsze partie. Zwraca None w razie błędu (dla fallbacku).
    """
    if not timestamps:
        return []

    tiles: list[Image.Image] = []
    for batch_idx in range(0, len(timestamps), max_batch):
        batch = timestamps[batch_idx : batch_idx + max_batch]
        strip_jpg = tmp_dir / f"{prefix}_{batch_idx}.jpg"
        cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error"]
        for ts in batch:
            cmd.extend(["-an", "-sn", "-dn", "-ss", f"{max(0.0, ts):.3f}", "-i", str(video_path)])

        filter_parts: list[str] = []
        labels: list[str] = []
        for i in range(len(batch)):
            filter_parts.append(
                f"[{i}:v]scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
                f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=0x0a0c10,setsar=1[v{i}]"
            )
            labels.append(f"[v{i}]")

        if len(batch) > 1:
            filter_complex = ";".join(filter_parts) + f";{''.join(labels)}hstack=inputs={len(batch)}[out]"
            map_lbl = "[out]"
        else:
            filter_complex = filter_parts[0]
            map_lbl = "[v0]"

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", map_lbl,
            "-frames:v", "1",
            "-q:v", "3",
            str(strip_jpg),
        ])
        try:
            res = subprocess.run(cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS, timeout=35)
        except Exception:
            return None

        if res.returncode != 0 or not strip_jpg.exists() or strip_jpg.stat().st_size == 0:
            return None

        try:
            with Image.open(strip_jpg) as strip_im:
                strip_rgb = strip_im.convert("RGB")
                if strip_rgb.width < tile_w * len(batch) or strip_rgb.height < tile_h:
                    return None
                for i in range(len(batch)):
                    x0 = i * tile_w
                    tiles.append(strip_rgb.crop((x0, 0, x0 + tile_w, tile_h)))
        except Exception:
            return None

    return tiles


def _draw_badge(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, font: ImageFont.ImageFont) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 7, 4
    draw.rounded_rectangle(
        [x, y, x + tw + pad_x * 2, y + th + pad_y * 2],
        radius=5,
        fill=(15, 18, 24),
        outline=(255, 196, 61),
        width=1,
    )
    draw.text((x + pad_x, y + pad_y - 1), text, fill=(255, 255, 255), font=font)


def extract_storyboard(
    video_path: str,
    start: float = 0.0,
    end: float | None = None,
    num_frames: int = 16,
    columns: int = 4,
    tile_width: int = 360,
    output_path: str | None = None,
) -> dict[str, Any]:
    """
    Generuje siatkę klatek (contact sheet JPG) z wyraźnymi timestampami na każdej klatce
    za pomocą 1-procesowego multi-seek FFmpeg (z bezpiecznym fallbackiem).
    """
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    path = Path(video_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik wideo nie istnieje: {path}")

    meta = ffmpeg_utils.probe_video(path)
    duration = float(meta["duration"])
    st = max(0.0, min(duration, float(start)))
    en = duration if end is None else max(st + 0.1, min(duration, float(end)))
    span = max(0.1, en - st)

    num_frames = max(1, min(36, int(num_frames)))
    columns = max(1, min(6, int(columns)))
    tile_width = max(180, min(640, int(tile_width)))

    if num_frames == 1:
        timestamps = [round(st + span * 0.5, 2)]
    else:
        step = span / num_frames
        timestamps = [round(min(duration - 0.05, st + (i + 0.5) * step), 2) for i in range(num_frames)]
        timestamps = [max(0.0, t) for t in timestamps]

    src_w = max(1, int(meta.get("width") or 16))
    src_h = max(1, int(meta.get("height") or 9))
    tile_w = tile_width
    tile_h = max(120, min(420, int(round(tile_w * (src_h / src_w)))))
    tile_h = tile_h - (tile_h % 2)  # parzysta wysokość dla filtrów FFmpeg

    tmp_dir = Path(tempfile.mkdtemp(prefix="vd_sb_"))
    try:
        loaded: list[tuple[int, float, Image.Image]] = []
        strip_tiles = _extract_frames_strip_ffmpeg(
            ffmpeg_path=ffmpeg_path,
            video_path=path,
            timestamps=timestamps,
            tile_w=tile_w,
            tile_h=tile_h,
            tmp_dir=tmp_dir,
            prefix="sb",
            max_batch=16,
        )
        if strip_tiles is not None and len(strip_tiles) == len(timestamps):
            for idx, (ts, im) in enumerate(zip(timestamps, strip_tiles), start=1):
                loaded.append((idx, ts, im))
        else:
            # Bezpieczny fallback per-klatka dla problematycznych kontenerów
            frame_files = [tmp_dir / f"f_{i:03d}.jpg" for i in range(len(timestamps))]
            with ThreadPoolExecutor(max_workers=min(6, len(timestamps))) as pool:
                futs = [
                    pool.submit(_extract_single_frame, ffmpeg_path, path, ts, fp, tile_width)
                    for ts, fp in zip(timestamps, frame_files)
                ]
                ok_flags = [f.result() for f in futs]

            for idx, (ts, fp, ok) in enumerate(zip(timestamps, frame_files, ok_flags), start=1):
                if ok and fp.exists():
                    with Image.open(fp) as im:
                        loaded.append((idx, ts, im.convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)))

        if not loaded:
            raise RuntimeError(f"Nie udało się wyciągnąć żadnej klatki z pliku: {path.name}")

        rows = math.ceil(len(loaded) / columns)
        margin = 10
        header_h = 46
        canvas_w = columns * tile_w + (columns + 1) * margin
        canvas_h = header_h + rows * tile_h + (rows + 1) * margin

        canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 26))
        draw = ImageDraw.Draw(canvas)
        font_hdr = _load_font(18)
        font_badge = _load_font(15)

        header_text = (
            f"{path.name}  |  {meta['width']}x{meta['height']} @ {meta['fps']}fps  |  "
            f"Zakres: {format_timestamp(st)} - {format_timestamp(en)} (calosc {format_timestamp(duration)})"
        )
        draw.rectangle([0, 0, canvas_w, header_h], fill=(28, 32, 42))
        draw.text((margin, 12), header_text[:130], fill=(240, 244, 255), font=font_hdr)

        frames_info: list[dict[str, Any]] = []
        for pos, (idx, ts, img) in enumerate(loaded):
            r, c = divmod(pos, columns)
            x = margin + c * (tile_w + margin)
            y = header_h + margin + r * (tile_h + margin)
            if img.size != (tile_w, tile_h):
                img = img.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
            canvas.paste(img, (x, y))
            label = f"#{idx}  {format_timestamp(ts)}"
            _draw_badge(draw, x + 6, y + 6, label, font_badge)
            frames_info.append({
                "index": idx,
                "timestamp": ts,
                "formatted_time": format_timestamp(ts),
            })

        if output_path:
            out_file = Path(output_path)
            out_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem)[:36]
            out_file = STORYBOARDS_DIR / f"sb_{safe_stem}_{uuid.uuid4().hex[:6]}.jpg"

        canvas.save(out_file, format="JPEG", quality=88)
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()

    return {
        "image_path": str(out_file.resolve()),
        "video_path": str(path.resolve()),
        "range_start": round(st, 2),
        "range_end": round(en, 2),
        "video_duration": duration,
        "frames": frames_info,
    }


def extract_clips_overview(
    video_paths: list[str],
    frames_per_clip: int = 5,
    tile_width: int = 240,
    output_path: str | None = None,
) -> dict[str, Any]:
    """
    Tworzy jeden zbiorczy arkusz przeglądowy dla wielu krótkich klipów (1 wiersz = 1 klip)
    z nazwą pliku i timestampami na każdej klatce. Używa 1 procesu FFmpeg na klip (multi-seek + hstack).
    """
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    paths = [Path(p.strip().strip('"').strip("'")) for p in video_paths]
    valid_paths = [p for p in paths if p.is_file()]
    if not valid_paths:
        raise FileNotFoundError("Nie znaleziono żadnych istniejących plików wideo do przeglądu.")

    # Ogranicz do maks 16 klipów na jeden arkusz, żeby obraz pozostał czytelny
    valid_paths = valid_paths[:16]
    frames_per_clip = max(2, min(8, int(frames_per_clip)))
    tile_width = max(160, min(360, int(tile_width)))
    tile_h = int(round(tile_width * 9 / 16))
    tile_h = tile_h - (tile_h % 2)

    tmp_dir = Path(tempfile.mkdtemp(prefix="vd_ov_"))
    try:
        rows_data: list[dict[str, Any]] = []

        for r_idx, vp in enumerate(valid_paths):
            meta = ffmpeg_utils.probe_video(vp)
            dur = float(meta["duration"])
            step = max(0.05, dur / frames_per_clip)
            ts_list = [round(min(max(0.0, dur - 0.05), (i + 0.5) * step), 2) for i in range(frames_per_clip)]
            rows_data.append({
                "clip_index": r_idx + 1,
                "name": vp.name,
                "path": str(vp.resolve()),
                "video_path": vp,
                "duration": dur,
                "duration_fmt": format_timestamp(dur),
                "width": meta["width"],
                "height": meta["height"],
                "orientation": _orientation(meta["width"], meta["height"]),
                "timestamps": ts_list,
                "tiles": [],
            })

        def _extract_row_tiles(r_idx: int, row: dict[str, Any]) -> list[Image.Image | None]:
            vp: Path = row["video_path"]
            ts_list: list[float] = row["timestamps"]
            tiles = _extract_frames_strip_ffmpeg(
                ffmpeg_path=ffmpeg_path,
                video_path=vp,
                timestamps=ts_list,
                tile_w=tile_width,
                tile_h=tile_h,
                tmp_dir=tmp_dir,
                prefix=f"r{r_idx:02d}",
                max_batch=frames_per_clip,
            )
            if tiles is not None and len(tiles) == len(ts_list):
                return list(tiles)

            # Fallback per-klatka dla problematycznego klipu
            out_tiles: list[Image.Image | None] = []
            for c_idx, ts in enumerate(ts_list):
                f_out = tmp_dir / f"r{r_idx:02d}_c{c_idx:02d}.jpg"
                ok = _extract_single_frame(ffmpeg_path, vp, ts, f_out, tile_width)
                if ok and f_out.exists():
                    with Image.open(f_out) as im:
                        im_rgb = im.convert("RGB")
                        im_rgb.thumbnail((tile_width, tile_h), Image.Resampling.LANCZOS)
                        box = Image.new("RGB", (tile_width, tile_h), (10, 12, 16))
                        ox = (tile_width - im_rgb.width) // 2
                        oy = (tile_h - im_rgb.height) // 2
                        box.paste(im_rgb, (ox, oy))
                        out_tiles.append(box)
                else:
                    out_tiles.append(None)
            return out_tiles

        with ThreadPoolExecutor(max_workers=min(4, len(rows_data))) as pool:
            futs = [pool.submit(_extract_row_tiles, r_idx, row) for r_idx, row in enumerate(rows_data)]
            for row, fut in zip(rows_data, futs):
                row["tiles"] = fut.result()

        margin = 8
        row_label_h = 28
        header_h = 40
        row_total_h = row_label_h + tile_h + margin
        canvas_w = frames_per_clip * tile_width + (frames_per_clip + 1) * margin
        canvas_h = header_h + len(rows_data) * row_total_h + margin

        canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 26))
        draw = ImageDraw.Draw(canvas)
        font_hdr = _load_font(17)
        font_row = _load_font(15)
        font_badge = _load_font(13)

        draw.rectangle([0, 0, canvas_w, header_h], fill=(28, 32, 42))
        draw.text(
            (margin, 10),
            f"Przeglad {len(rows_data)} klipow ({frames_per_clip} klatek na klip)",
            fill=(240, 244, 255),
            font=font_hdr,
        )

        clips_summary: list[dict[str, Any]] = []
        for r_idx, row in enumerate(rows_data):
            y_top = header_h + r_idx * row_total_h
            draw.rectangle([0, y_top, canvas_w, y_top + row_label_h], fill=(25, 29, 38))
            label = (
                f"[{row['clip_index']}] {row['name']}  |  {row['duration_fmt']}  |  "
                f"{row['width']}x{row['height']} ({row['orientation']})"
            )
            draw.text((margin, y_top + 5), label[:120], fill=(165, 214, 255), font=font_row)

            y_img = y_top + row_label_h + 2
            for c_idx, (ts, tile_im) in enumerate(zip(row["timestamps"], row["tiles"])):
                x = margin + c_idx * (tile_width + margin)
                if tile_im is not None:
                    canvas.paste(tile_im, (x, y_img))
                _draw_badge(draw, x + 5, y_img + 5, format_timestamp(ts), font_badge)

            clips_summary.append({
                "clip_index": row["clip_index"],
                "name": row["name"],
                "path": row["path"],
                "duration": row["duration"],
                "duration_fmt": row["duration_fmt"],
                "orientation": row["orientation"],
                "sampled_timestamps": row["timestamps"],
            })

        if output_path:
            out_file = Path(output_path)
            out_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            out_file = STORYBOARDS_DIR / f"overview_{uuid.uuid4().hex[:8]}.jpg"

        canvas.save(out_file, format="JPEG", quality=86)
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()

    return {
        "image_path": str(out_file.resolve()),
        "clips_shown": len(clips_summary),
        "clips": clips_summary,
    }
