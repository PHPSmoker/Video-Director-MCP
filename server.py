"""Serwer MCP 'AI Video Director' spinający EventCut Studio (Video-Trimmer) i Video Montage Studio (Video-Montage)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

# Upewnij się, że logowanie idzie wyłącznie na stderr (stdout należy do protokołu MCP stdio)
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

# Dodaj katalog projektu na początek sys.path
_PROJECT_DIR = Path(__file__).resolve().parent
if str(_PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(_PROJECT_DIR))

try:
    from mcp.server import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[assignment]

from analyzer import (
    analyze_music_track,
    detect_highlights as _detect_highlights,
    extract_clips_overview as _extract_clips_overview,
    extract_storyboard as _extract_storyboard,
    scan_media_folder as _scan_media_folder,
)
from studio_bridge import (
    auto_create_montage_pipeline as _auto_create_montage,
    batch_trim_segments,
    get_studio_health,
    list_montage_options as _list_montage_options,
    load_edit_recipe_file as _load_edit_recipe,
    open_in_explorer,
    probe_single_media,
    render_montage_video,
    transcribe_music_lyrics as _transcribe_music_lyrics,
)

mcp = MCPServer(
    name="video-director-mcp",
    instructions=(
        "Token-Light AI Video Director MCP server integrating local EventCut Studio (Smart/Lossless/Precise trimming) "
        "and Video Montage Studio (organic & xfade transitions, RhythmDNA beat-sync & drop detection, "
        "ActionLock smart_follow 9:16/1:1 framing, Impact FX + SFX, Kinetic Lyrics, and Living Edit Recipes .ecmix). "
        "MINIMIZE LLM TOKENS & ROUND-TRIPS: for fast reels/montages from a folder or long video, prefer the single-call "
        "`auto_create_montage` tool; for custom edits, use high-level autopilot flags in `render_montage` "
        "(`auto_music_start=True`, `beat_sync=True`, `fit_mode='smart_follow'`, `auto_impact_fx=True`) which run 100% locally. "
        "Every render automatically saves an editable `.ecmix` project file beside the MP4 (inspectable via `load_edit_recipe`). "
        "Storyboard JPG tools (`extract_storyboard`, `extract_clips_overview`, `preview_montage_result`) are STRICTLY OPTIONAL — "
        "only invoke them when explicitly requested by the user or when visual disambiguation is genuinely necessary."
    ),
    log_level="WARNING",
)


class TrimSegmentInput(BaseModel):
    input_path: str = Field(description="Pełna ścieżka do pliku wideo źródłowego.")
    start: float = Field(ge=0.0, description="Początek wycinka w sekundach.")
    end: float = Field(gt=0.0, description="Koniec wycinka w sekundach.")
    label: str | None = Field(
        default=None,
        description="Opcjonalna krótka etykieta wycinka, np. 'hook', 'gol_1', 'final'.",
    )
    action_peak_sec: float | None = Field(
        default=None,
        ge=0.0,
        description="Opcjonalna sekunda punktu kulminacyjnego akcji względem początku wycinka (Action DNA zapisywane w .studio_handoff.json).",
    )
    action_reason: str | None = Field(
        default=None,
        description="Opcjonalny typ/powód momentu akcji (np. 'audio_motion', 'audio_spike', 'goal').",
    )
    action_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Opcjonalna siła/energia momentu akcji (0.0–1.0).",
    )


class ClipEffectInput(BaseModel):
    type: str = Field(
        default="super_impact",
        description=(
            "ID efektu punktowego Impact FX (aktualna lista w list_montage_options -> effect_presets), "
            "np. 'super_impact', 'lens_flare', 'punch_shake', 'shockwave', 'rgb_glitch', 'slowmo_hit'."
        ),
    )
    time: float = Field(ge=0.0, description="Dokładna sekunda uderzenia / pojawienia się efektu względem początku tego klipu.")
    duration: float | None = Field(default=None, ge=0.15, le=2.5, description="Czas trwania efektu w sekundach (puste = domyślny dla presetu).")
    intensity: float = Field(default=1.0, ge=0.25, le=1.5, description="Siła efektu (0.25–1.5, domyślnie 1.0).")
    x: float = Field(default=0.5, ge=0.0, le=1.0, description="Pozioma pozycja punktu uderzenia w kadrze (0.0 = lewo, 0.5 = środek, 1.0 = prawo).")
    y: float = Field(default=0.5, ge=0.0, le=1.0, description="Pionowa pozycja punktu uderzenia w kadrze (0.0 = góra, 0.5 = środek, 1.0 = dół).")
    color: str | None = Field(
        default=None,
        description="ID koloru rozbłysku/fali (lista w list_montage_options -> effect_colors, np. 'gold', 'white', 'cyan', 'orange', 'magenta', 'red', 'lime'). Puste = domyślny.",
    )
    sfx: str | None = Field(
        default=None,
        description="ID dźwięku SFX (lista w list_montage_options -> sfx_presets lub 'none', np. 'whoosh_boom', 'boom', 'hit', 'laser_pop', 'slowmo_drop'). Puste = domyślny.",
    )
    sfx_volume: float = Field(default=0.85, ge=0.0, le=1.5, description="Głośność dźwięku SFX dla tego efektu.")


class LyricCueInput(BaseModel):
    start: float = Field(ge=0.0, description="Początek słowa/frazy w sekundach względem startu montażu.")
    end: float = Field(gt=0.0, description="Koniec słowa/frazy w sekundach względem startu montażu.")
    text: str = Field(min_length=1, description="Tekst słowa lub krótkiej frazy.")


class MontageClipInput(BaseModel):
    path: str = Field(description="Pełna ścieżka do pliku wideo (przyciętego lub oryginalnego).")
    transition: str | None = Field(
        default=None,
        description=(
            "Opcjonalne nadpisanie przejścia PRZED tym klipem — m.in. autorskie kinowe "
            "'luma_dissolve', 'shutter_breath', 'inertia_whip' lub klasyczne xfade "
            "('zoomin', 'fadeblack', 'smoothleft', 'none'). Puste = użyj globalnego przejścia."
        ),
    )
    effects: list[ClipEffectInput] = Field(
        default_factory=list,
        description="Opcjonalna lista efektów punktowych Impact FX (rozbłyski, punch zoom, shockwave, RGB, slow-mo, SFX) na tym klipie.",
    )
    action_peak_sec: float | None = Field(
        default=None,
        ge=0.0,
        description="Opcjonalna sekunda punktu kulminacyjnego akcji w tym klipie (wykorzystywana przez `auto_impact_fx=True` i zapisywana w `.ecmix`).",
    )


@mcp.tool()
def studio_health() -> dict[str, Any]:
    """Sprawdza połączenie z silnikami EventCut Studio (Video-Trimmer), Video Montage Studio (Video-Montage) oraz FFmpeg/FFprobe."""
    return get_studio_health()


@mcp.tool()
def scan_media_folder(
    folder_path: str = Field(description="Ścieżka do folderu z plikami wideo i/lub muzyką."),
    recursive: bool = Field(default=False, description="Czy skanować również podfoldery."),
) -> dict[str, Any]:
    """Skanuje folder i zwraca pełną listę plików wideo oraz audio z metadanymi (czas trwania, rozdzielczość, orientacja, FPS, audio)."""
    return _scan_media_folder(folder_path=folder_path, recursive=recursive)


@mcp.tool()
def probe_media(
    file_path: str = Field(description="Pełna ścieżka do pliku wideo lub audio."),
    include_keyframes: bool = Field(
        default=False,
        description="Czy odczytać listę klatek kluczowych (I-frame) z silnika EventCut Studio.",
    ),
) -> dict[str, Any]:
    """Odczytuje szczegółowe metadane pojedynczego pliku wideo lub audio."""
    return probe_single_media(file_path=file_path, include_keyframes=include_keyframes)


@mcp.tool()
def detect_highlights(
    video_path: str = Field(description="Pełna ścieżka do długiego (lub średniego) pliku wideo."),
    target_segments: int = Field(
        default=10,
        ge=1,
        le=30,
        description="Ile najlepszych okien kandydatów na highlighty zwrócić.",
    ),
    segment_duration: float = Field(
        default=4.5,
        ge=1.0,
        le=30.0,
        description="Docelowa długość pojedynczego kandydata w sekundach (np. 3.5–6.0).",
    ),
    scene_threshold: float = Field(
        default=0.28,
        ge=0.1,
        le=0.9,
        description="Czułość wykrywania zmian scen FFmpeg (niższa = więcej wykrytych cięć).",
    ),
    analyze_audio: bool = Field(default=True, description="Czy analizować skoki głośności i energię audio."),
    analyze_scenes: bool = Field(default=True, description="Czy analizować zmiany scen w wideo."),
    min_gap_sec: float = Field(
        default=3.0,
        ge=0.0,
        le=120.0,
        description="Minimalny odstęp (w sekundach) między kolejnymi kandydatami.",
    ),
) -> dict[str, Any]:
    """
    Analizuje film (równoległa analiza energii audio + szybka detekcja ruchu i zmian scen `scdet`) i zwraca
    najbardziej dynamiczne przedziały czasowe (kandydatów na highlighty) oraz 12-strefową mapę energii (z cache).
    Zwrócone timestampy można bezpośrednio przekazać do batch_trim_clips; extract_storyboard używaj opcjonalnie
    tylko wtedy, gdy potrzebujesz wizualnie rozstrzygnąć niejednoznaczne ujęcia.
    """
    return _detect_highlights(
        video_path=video_path,
        target_segments=target_segments,
        segment_duration=segment_duration,
        scene_threshold=scene_threshold,
        analyze_audio=analyze_audio,
        analyze_scenes=analyze_scenes,
        min_gap_sec=min_gap_sec,
    )


@mcp.tool()
def analyze_music(
    audio_path: str = Field(description="Pełna ścieżka do pliku muzycznego (MP3, WAV, M4A, FLAC, OGG)."),
    top_moments: int = Field(default=5, ge=1, le=12, description="Ile najmocniejszych momentów / dropów zwrócić."),
) -> dict[str, Any]:
    """Analizuje podkład muzyczny: zwraca czas trwania oraz sugerowane sekundy startu (dropy i sekcje wysokiej energii)."""
    return analyze_music_track(audio_path=audio_path, top_moments=top_moments)


@mcp.tool()
def transcribe_lyrics(
    music_path: str = Field(description="Pełna ścieżka do pliku muzycznego (MP3, WAV, M4A, FLAC, OGG)."),
    music_start: float = Field(default=0.0, ge=0.0, description="Sekunda startu podkładu muzycznego w montażu."),
    duration: float = Field(default=30.0, ge=0.5, le=600.0, description="Długość okna montażu w sekundach."),
    loop_music: bool = Field(default=True, description="Czy zapętlić podkład jeśli okno przekracza długość utworu."),
    language: str | None = Field(default=None, description="Opcjonalny kod języka piosenki dla Whisper AI (np. 'en', 'pl'). Puste = auto."),
    model_size: str = Field(default="auto", description="Rozmiar modelu faster-whisper ('auto' = large-v3-turbo na GPU lub small na CPU; albo 'tiny', 'base', 'small', 'medium', 'large-v3', 'large-v3-turbo')."),
    prompt: str | None = Field(default=None, description="Opcjonalna podpowiedź tekstu refrenu poprawiająca dokładność."),
    use_cache: bool = Field(default=True, description="Czy użyć dyskowego content-hash cache (zalecane True)."),
) -> dict[str, Any]:
    """
    Rozpoznaje słowa piosenki z dokładnymi timestampami (faster-whisper + content-hash cache w osi czasu utworu).
    Zwraca listę `words` i `formatted_text`, które można zweryfikować/poprawić i przekazać do `render_montage`
    jako `lyrics_cues` lub `lyrics_text`.
    """
    return _transcribe_music_lyrics(
        music_path=music_path,
        music_start=music_start,
        duration=duration,
        loop_music=loop_music,
        language=language,
        model_size=model_size,
        prompt=prompt,
        use_cache=use_cache,
    )


@mcp.tool()
def extract_storyboard(
    video_path: str = Field(description="Pełna ścieżka do pliku wideo."),
    start: float = Field(default=0.0, ge=0.0, description="Początek analizowanego zakresu (sekundy)."),
    end: float | None = Field(
        default=None,
        description="Koniec analizowanego zakresu (sekundy). Puste = do końca filmu.",
    ),
    num_frames: int = Field(
        default=16,
        ge=1,
        le=36,
        description="Liczba klatek na siatce (np. 16 dla przeglądu całości, 8–12 dla zbliżenia na akcję).",
    ),
    columns: int = Field(default=4, ge=1, le=6, description="Liczba kolumn w siatce klatek."),
    tile_width: int = Field(default=360, ge=180, le=640, description="Szerokość pojedynczego kafelka w pikselach."),
) -> dict[str, Any]:
    """
    OPCJONALNIE generuje siatkę klatek (storyboard JPG) z timestampami.
    Używaj tylko wtedy, gdy potrzebujesz wizualnie zweryfikować konkretne ujęcia (oszczędność tokenów LLM).
    """
    return _extract_storyboard(
        video_path=video_path,
        start=start,
        end=end,
        num_frames=num_frames,
        columns=columns,
        tile_width=tile_width,
    )


@mcp.tool()
def extract_clips_overview(
    video_paths: list[str] = Field(
        description="Lista pełnych ścieżek do krótkich klipów (maks. 16 na jeden arkusz).",
    ),
    frames_per_clip: int = Field(
        default=5,
        ge=2,
        le=8,
        description="Ile klatek pokazać w jednym wierszu dla każdego klipu.",
    ),
    tile_width: int = Field(default=240, ge=160, le=360, description="Szerokość kafelka w pikselach."),
) -> dict[str, Any]:
    """
    OPCJONALNIE generuje zbiorczy arkusz przeglądowy wielu krótkich klipów (1 wiersz = 1 klip).
    Używaj tylko gdy same metadane/nazwy/highlighty nie wystarczają do oceny wizualnej zawartości klipów.
    """
    return _extract_clips_overview(
        video_paths=video_paths,
        frames_per_clip=frames_per_clip,
        tile_width=tile_width,
    )


@mcp.tool()
def batch_trim_clips(
    segments: list[TrimSegmentInput] = Field(
        description="Lista segmentów do wycięcia (z jednego długiego filmu LUB wielu różnych plików).",
    ),
    output_dir: str | None = Field(
        default=None,
        description="Opcjonalny folder docelowy. Puste = automatyczny folder sesji roboczej.",
    ),
    mode: Literal["smart", "precise", "lossless"] = Field(
        default="smart",
        description=(
            "'smart' (domyślny) = hybrydowe Smart Cut co do klatki (re-encode tylko początkowego GOP, reszta stream-copy); "
            "'precise' = pełny re-encode co do klatki (CRF 15); "
            "'lossless' = 100% bezstratny Stream Copy."
        ),
    ),
    snap_keyframe: bool = Field(
        default=False,
        description="Dotyczy tylko trybu 'lossless': wyrównanie początku cięcia do najbliższej klatki kluczowej.",
    ),
) -> dict[str, Any]:
    """
    Masowo wycina wybrane fragmenty wideo używając silnika EventCut Studio (Video-Trimmer).
    Domyślnie używa szybkiego hybrydowego trybu 'smart' (co do klatki). Zwraca listę ścieżek gotowych wycinków (trimmed_clips).
    """
    return batch_trim_segments(
        segments=[s.model_dump() for s in segments],
        output_dir=output_dir,
        mode=mode,
        snap_keyframe=snap_keyframe,
    )


@mcp.tool()
def list_montage_options() -> dict[str, Any]:
    """Zwraca listę wszystkich 30+ przejść xfade, efektów Impact FX & SFX, stylów Kinetic Lyrics, presetów rozdzielczości (16:9, 9:16, 1:1, auto), trybów dopasowania (blur/crop/pad) i jakości z Video Montage Studio."""
    return _list_montage_options()


@mcp.tool()
def render_montage(
    clips: list[MontageClipInput] = Field(
        description="Uporządkowana lista klipów do zmontowania (z opcjonalnym indywidualnym przejściem przed każdym klipem).",
    ),
    output_name: str | None = Field(
        default=None,
        description="Nazwa pliku wyjściowego MP4 (np. 'rocket_league_tiktok.mp4'). Puste = automatyczna nazwa z datą.",
    ),
    output_dir: str | None = Field(
        default=None,
        description="Opcjonalny folder zapisu. Puste = domyślny folder output Video Montage Studio (VIDEO_MONTAGE_OUTPUT_DIR).",
    ),
    resolution_preset: str = Field(
        default="16:9_1080",
        description="ID formatu wyjściowego (lista w list_montage_options -> resolution_presets, np. '9:16_1080', '9:16_720', '16:9_1080', '16:9_720', '1:1_1080', 'auto').",
    ),
    fit_mode: Literal["blur", "crop", "pad", "smart_follow"] = Field(
        default="blur",
        description=(
            "Dopasowanie proporcji: 'smart_follow' (ActionLock — automatyczne płynne śledzenie akcji w 9:16/1:1 bez ucinania), "
            "'blur' (rozmyte tło), 'crop' (sztywny środek), 'pad' (czarne pasy)."
        ),
    ),
    fps: int = Field(default=30, ge=15, le=60, description="Klatkaż docelowy (30 lub 60 fps)."),
    quality: Literal["fast", "balanced", "high"] = Field(
        default="balanced",
        description="Jakość enkodowania H.264: 'fast' (CRF 23), 'balanced' (CRF 20), 'high' (CRF 17).",
    ),
    transition: str = Field(
        default="random",
        description=(
            "Globalne przejście ('random', 'none', autorskie kinowe: 'luma_dissolve', 'shutter_breath', 'inertia_whip', "
            "lub dowolne xfade np. 'fade', 'zoomin', 'smoothleft', 'fadeblack' — pełna lista w list_montage_options)."
        ),
    ),
    transition_duration: float = Field(
        default=0.55,
        ge=0.0,
        le=3.0,
        description="Czas trwania przejścia w sekundach (dla szybkich klipów 0.35–0.6, dla spokojnych 0.7–1.0).",
    ),
    transition_whoosh: bool = Field(
        default=False,
        description="Czy dodać subtelny kinowy dźwięk przejść ('transition_whoosh' ~220ms) w punktach cięć między klipami.",
    ),
    smart_audio_ducking: bool = Field(
        default=True,
        description="Automatyczne, płynne przyciszanie muzyki w tle podczas głośnego głosu / akcji klipów (Smart Audio Breath).",
    ),
    normalize_clip_audio: bool = Field(
        default=True,
        description="Automatyczne wyrównanie głośności między klipami + miękki limiter chroniący przed przesterami.",
    ),
    auto_music_start: bool = Field(
        default=False,
        description="Autopilot RhythmDNA: jeśli True i music_start=0, lokalnie wyznacza najlepszy drop utworu i startuje 1–2 takty przed nim (0 dodatkowych tokenów).",
    ),
    beat_sync: bool = Field(
        default=False,
        description="Autopilot RhythmDNA: delikatnie dopasowuje punkty przejść xfade do najbliższych bitów muzyki (wyłącznie lekkie przycięcie końca klipu, bez zmiany prędkości).",
    ),
    auto_impact_fx: bool = Field(
        default=False,
        description="Autopilot Impact FX: dla klipów bez ręcznych efektów automatycznie dodaje 1 dopasowany efekt (super_impact/punch_shake) w punkcie kulminacji akcji.",
    ),
    video_fade_in: float = Field(default=0.3, ge=0.0, le=5.0, description="Płynne wejście obrazu na starcie (s)."),
    video_fade_out: float = Field(default=0.7, ge=0.0, le=5.0, description="Płynne wygaszenie obrazu na końcu (s)."),
    orig_audio_volume: float = Field(
        default=0.25,
        ge=0.0,
        le=2.0,
        description="Głośność oryginalnego dźwięku klipów (0.0 = wyciszone, 0.25–0.45 = słyszalne w tle muzyki, 1.0 = pełna).",
    ),
    sfx_volume: float = Field(
        default=1.0,
        ge=0.0,
        le=2.0,
        description="Globalny mnożnik głośności dźwięków uderzenia SFX (0.0 = wyciszone SFX, 1.0 = pełne).",
    ),
    music_path: str | None = Field(
        default=None,
        description="Opcjonalna pełna ścieżka do pliku podkładu muzycznego (MP3/WAV/M4A/FLAC/OGG).",
    ),
    music_volume: float = Field(default=0.85, ge=0.0, le=2.0, description="Głośność podkładu muzycznego."),
    music_start: float = Field(default=0.0, ge=0.0, description="Sekunda startu podkładu muzycznego."),
    loop_music: bool = Field(default=True, description="Czy zapętlić muzykę jeśli kompilacja jest dłuższa od utworu."),
    music_fade_in: float = Field(default=1.2, ge=0.0, le=10.0, description="Fade-in muzyki (s)."),
    music_fade_out: float = Field(default=2.0, ge=0.0, le=10.0, description="Fade-out muzyki na końcu (s)."),
    random_seed: int | None = Field(default=None, description="Opcjonalne ziarno losowości dla powtarzalnych przejść."),
    lyrics_enabled: bool = Field(
        default=False,
        description="Czy wypalić na wideo kinetyczny tekst piosenki zsynchronizowany z muzyką (Kinetic Lyrics).",
    ),
    lyrics_mode: Literal["auto", "manual"] = Field(
        default="auto",
        description="'auto' = automatyczne rozpoznawanie słów z muzyki przez Whisper AI; 'manual' = własny tekst/LRC/SRT/cues.",
    ),
    lyrics_style: str = Field(
        default="text_cutout",
        description="ID stylu kinetycznych napisów (lista w list_montage_options -> lyrics_styles, np. 'text_cutout', 'light_drift', 'kinetic_bold', 'neon_glow', 'glass_cinema', 'karaoke_highlight', 'minimal_clean').",
    ),
    lyrics_position: str = Field(
        default="upper",
        description="ID pozycji napisów (lista w list_montage_options -> lyrics_positions: 'upper', 'center', 'lower').",
    ),
    lyrics_accent_color: str = Field(
        default="cyan",
        description="ID koloru akcentu napisów (lista w list_montage_options -> lyrics_colors, np. 'white', 'cyan', 'magenta', 'gold', 'violet', 'lime', 'red').",
    ),
    lyrics_scale: float = Field(default=1.0, ge=0.6, le=1.6, description="Mnożnik wielkości czcionki napisów (0.6–1.6)."),
    lyrics_offset: float = Field(default=0.0, ge=-3.0, le=3.0, description="Przesunięcie synchronizacji napisów w sekundach."),
    lyrics_language: str | None = Field(default=None, description="Opcjonalny język piosenki dla AI (np. 'en', 'pl')."),
    lyrics_model_size: str = Field(
        default="auto",
        description="Rozmiar modelu Whisper AI dla trybu auto ('auto' = large-v3-turbo na GPU lub small na CPU; albo 'tiny', 'base', 'small', 'medium', 'large-v3', 'large-v3-turbo').",
    ),
    lyrics_prompt: str | None = Field(default=None, description="Opcjonalna podpowiedź tekstu refrenu dla lepszej dokładności Whispera."),
    lyrics_text: str | None = Field(default=None, description="Opcjonalny tekst ręczny (format 'start-end | słowo', LRC lub SRT)."),
    lyrics_cues: list[LyricCueInput] | None = Field(
        default=None,
        description="Opcjonalna lista dokładnych słów/fraz [{'start', 'end', 'text'}] (np. zwrócona przez transcribe_lyrics po ewentualnej korekcie).",
    ),
) -> dict[str, Any]:
    """
    Renderuje gotowy klip / kompilację MP4 za pomocą silnika Video Montage Studio (Video-Montage).
    Automatycznie obsługuje batching powyżej 12 klipów, efekty Impact FX + SFX,
    kinetyczne napisy piosenki (Kinetic Lyrics: AI Whisper auto-sync lub ręczne LRC/SRT/cues)
    oraz jeden ciągły podkład muzyczny.
    """
    return render_montage_video(
        clips=[c.model_dump() for c in clips],
        output_name=output_name,
        output_dir=output_dir,
        resolution_preset=resolution_preset,
        fit_mode=fit_mode,
        fps=fps,
        quality=quality,
        transition=transition,
        transition_duration=transition_duration,
        video_fade_in=video_fade_in,
        video_fade_out=video_fade_out,
        orig_audio_volume=orig_audio_volume,
        sfx_volume=sfx_volume,
        music_path=music_path,
        music_volume=music_volume,
        music_start=music_start,
        loop_music=loop_music,
        music_fade_in=music_fade_in,
        music_fade_out=music_fade_out,
        random_seed=random_seed,
        lyrics_enabled=lyrics_enabled,
        lyrics_mode=lyrics_mode,
        lyrics_style=lyrics_style,
        lyrics_position=lyrics_position,
        lyrics_accent_color=lyrics_accent_color,
        lyrics_scale=lyrics_scale,
        lyrics_offset=lyrics_offset,
        lyrics_language=lyrics_language,
        lyrics_model_size=lyrics_model_size,
        lyrics_prompt=lyrics_prompt,
        lyrics_text=lyrics_text,
        lyrics_cues=[c.model_dump() for c in lyrics_cues] if lyrics_cues is not None else None,
        transition_whoosh=transition_whoosh,
        smart_audio_ducking=smart_audio_ducking,
        normalize_clip_audio=normalize_clip_audio,
        auto_music_start=auto_music_start,
        beat_sync=beat_sync,
        auto_impact_fx=auto_impact_fx,
    )


@mcp.tool()
def auto_create_montage(
    source_path: str = Field(description="Pełna ścieżka do folderu z klipami LUB pojedynczego długiego pliku wideo."),
    music_path: str | None = Field(
        default=None,
        description="Opcjonalna ścieżka do pliku muzycznego (puste = automatycznie używa jedynego pliku audio z folderu jeśli istnieje).",
    ),
    format_preset: Literal["9:16", "16:9", "1:1"] = Field(
        default="9:16",
        description="Format wyjściowy: '9:16' (TikTok/Shorts/Reels + Smart Follow), '1:1' (kwadrat + Smart Follow), '16:9' (YouTube).",
    ),
    style: Literal["hype", "cinematic", "clean"] = Field(
        default="hype",
        description="Styl montażu: 'hype' (inertia_whip + whoosh + auto Impact FX), 'cinematic' (luma_dissolve), 'clean' (shutter_breath).",
    ),
    max_clips: int = Field(default=8, ge=1, le=20, description="Maksymalna liczba klipów / highlightów w montażu."),
    clip_duration: float = Field(default=4.0, ge=1.2, le=20.0, description="Docelowa długość pojedynczego wycinka z długiego filmu (s)."),
    enable_lyrics: bool = Field(default=False, description="Czy automatycznie wypalić kinetyczne napisy piosenki (Kinetic Lyrics)."),
    lyrics_style: str = Field(default="text_cutout", description="Styl napisów Kinetic Lyrics (np. 'text_cutout', 'light_drift', 'kinetic_bold')."),
    lyrics_language: str | None = Field(default=None, description="Opcjonalny język piosenki (np. 'pl', 'en'). Puste = auto."),
    output_name: str | None = Field(default=None, description="Opcjonalna nazwa pliku MP4."),
) -> dict[str, Any]:
    """
    1-WYWOŁANIOWY AUTOPILOT ROLEK (minimalny koszt tokenów LLM, zero obrazków Vision):
    przyjmuje folder z klipami lub długi film, lokalnie wycina highlighty Smart Cutem, synchronizuje bity/drop (RhythmDNA),
    kadruje 9:16/1:1 (ActionLock smart_follow), renderuje gotowy MP4 i zapisuje edytowalny projekt `.ecmix`.
    """
    return _auto_create_montage(
        source_path=source_path,
        music_path=music_path,
        format_preset=format_preset,
        style=style,
        max_clips=max_clips,
        clip_duration=clip_duration,
        enable_lyrics=enable_lyrics,
        lyrics_style=lyrics_style,
        lyrics_language=lyrics_language,
        output_name=output_name,
    )


@mcp.tool()
def load_edit_recipe(
    recipe_path: str = Field(description="Pełna ścieżka do pliku projektu Living Edit Recipe (.ecmix)."),
) -> dict[str, Any]:
    """Wczytuje plik projektu `.ecmix` i zwraca zwięzłe podsumowanie (klipy, muzyka, ustawienia, napisy, brakujące pliki)."""
    return _load_edit_recipe(recipe_path=recipe_path)


@mcp.tool()
def preview_montage_result(
    video_path: str = Field(description="Pełna ścieżka do wyrenderowanego pliku MP4."),
    num_frames: int = Field(default=12, ge=4, le=24, description="Liczba klatek kontrolnych na siatce."),
) -> dict[str, Any]:
    """OPCJONALNIE generuje kontrolny storyboard z gotowego zmontowanego filmu (używaj tylko gdy potrzebna wizualna kontrola wyniku)."""
    return _extract_storyboard(
        video_path=video_path,
        start=0.0,
        end=None,
        num_frames=num_frames,
        columns=4,
        tile_width=320,
    )


@mcp.tool()
def open_output_folder(
    path: str = Field(description="Ścieżka do pliku wynikowego MP4 lub folderu do otwarcia w systemowym menedżerze plików."),
) -> dict[str, Any]:
    """Otwiera folder wynikowy (lub zaznacza gotowy plik MP4) w systemowym menedżerze plików (Explorer / Finder / xdg-open)."""
    return open_in_explorer(target_path=path)


if __name__ == "__main__":
    mcp.run(transport="stdio")
