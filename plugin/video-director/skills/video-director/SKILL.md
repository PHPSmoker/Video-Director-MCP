---
name: video-director
description: >-
  AI Video Director & Editor workflow powered by video-director-mcp (EventCut Studio +
  Video Montage Studio) with a dedicated Social Media & Viral Trends Specialist
  (`social-media-specialist`). Use whenever the user wants to turn a long feature/gameplay/event
  video into a short highlight clip, research current TikTok/Shorts/Reels trends, or select, trim,
  and assemble multiple short clips into a viral compilation, TikTok, Reels, Shorts, or YouTube
  montage with smooth transitions, Impact FX & SFX, Kinetic Song Lyrics (Whisper AI / LRC / SRT),
  music, and ready-to-post titles/captions/hashtags.
---

# AI Video Director (`video-director`)

Masz dostęp do serwera MCP `video-director-mcp`, który spina lokalne silniki:
- **EventCut Studio** (`Video-Trimmer`) — szybkie próbkowanie, klatki kluczowe, cięcie `precise` (co do klatki, CRF 15) i `lossless` (`-c copy`).
- **Video Montage Studio** (`Video-Montage`) — montaż kompilacji z 30+ przejściami `xfade`, `acrossfade`, efektami punktowymi **Impact FX** (`super_impact`, `lens_flare`, `punch_shake`, `shockwave`, `rgb_glitch`, `slowmo_hit` + zsynchronizowane dźwięki SFX `whoosh_boom`, `boom`, `hit`, `laser_pop`, `slowmo_drop`), **kinetycznymi napisami piosenki (Kinetic Lyrics)** z automatyczną synchronizacją słów przez AI (`faster-whisper`) lub ręcznym LRC/SRT w 7 stylach (`text_cutout`, `light_drift`, `kinetic_bold`, `neon_glow`, `glass_cinema`, `karaoke_highlight`, `minimal_clean`), ciągłym podkładem muzycznym, formatami `16:9` / `9:16` / `1:1` / `auto`, trybami dopasowania `blur` / `crop` / `pad` i automatycznym batchingiem > 12 klipów.
- **Analizator AI** — detekcja highlightów (skoki audio + zmiany scen), analiza energii muzyki (dropy) oraz generowanie **storyboardów z wypalonymi timestampami**, które **zawsze oglądasz narzędziem `read_file`**, aby wybierać ujęcia świadomie (oczami, a nie na ślepo!).
- **Social Media & Viral Trends Specialist (`social-media-specialist`)** — wyspecjalizowany subagent (`invoke_subagent`), który przez `search_web` sprawdza na żywo, co aktualnie jest viralowe / trenduje na TikToku, YouTube Shorts i Instagram Reels, ogląda storyboardy przez `read_file`, układa viralowy brief montażowy pod parametry `video-director-mcp` (hook 0–2 s, tempo, muzyka, styl napisów/efektów, safe zones) oraz przygotowuje gotowy pakiet publikacyjny (tytuły/captiony, hashtagi, klatka na okładkę, przypięty komentarz). Dla gamingu i wizualnych editów domyślnie działa pod rynek międzynarodowy (`EN`).

---

## Zasady nadrzędne reżysera

1. **Nigdy nie tnij na ślepo.** Przed wycięciem finalnych ujęć zawsze wygeneruj storyboard (`extract_storyboard` lub `extract_clips_overview`) i **obejrzyj go narzędziem `read_file`**, żeby realnie ocenić kompozycję, akcję, brak czarnych ekranów/menu i idealny moment startu/końca.
2. **Bezpieczeństwo plików źródłowych.** Oryginalne filmy nigdy nie są nadpisywane. Przycięte wycinki trafiają do katalogu roboczego sesji, a gotowy montaż domyślnie do folderu `output/` Video Montage Studio (lub folderu wskazanego przez użytkownika).
3. **Dobór trybu cięcia:**
   - Do dalszego montażu z przejściami i muzyką używaj `mode="precise"` (cięcie co do klatki, brak pustych/zamrożonych klatek przed `xfade`).
   - Trybu `mode="lossless"` używaj tylko wtedy, gdy użytkownik prosi wyłącznie o szybkie bezstratne przycięcie plików bez rekompresji.
4. **Długość przejść vs długość ujęć:** Dla krótkich dynamicznych ujęć (2–4 s) ustawiaj `transition_duration` na `0.35–0.6s`, a dla spokojniejszych/kinowych (5–8 s) `0.7–1.0s`. Zbyt długie przejście „zjada” treść ujęcia.

---

## Workflow A: Długi film -> Krótki, mocny klip / Highlight Reel

Stosuj, gdy użytkownik daje 1 (lub kilka) długich nagrań (np. mecz, stream z OBS, film z wakacji/wydarzenia) i chce z tego zmontować np. 30–90 sekundowy klip.

1. **Szybki przegląd (`probe_media` + `detect_highlights`)**:
   - Sprawdź długość, rozdzielczość, FPS i audio.
   - Wywołaj `detect_highlights` z liczbą kandydatów większą niż docelowa liczba ujęć (np. szukasz 8 ujęć → poproś o `target_segments=12`, `segment_duration=4.5`).
2. **Wizualna inspekcja (Macro -> Micro)**:
   - Wygeneruj ogólny `extract_storyboard` całego filmu (`num_frames=16`, `columns=4`) i obejrzyj przez `read_file`.
   - Dla najciekawszych kandydatów z `detect_highlights` (lub stref ze storyboardu) wygeneruj **zbliżone storyboardy** (`extract_storyboard` na wąskim zakresie np. `[start-2, end+2]`, `num_frames=8` lub `12`) i obejrzyj je przez `read_file`, żeby trafić idealny moment akcji (np. 1.5 s budowania napięcia → kulminacja → 1 s reakcji).
3. **Scenariusz (struktura dobrego klipu)**:
   - **Hook (0–2.5 s):** Najmocniejszy wizualnie moment lub szybka zajawka otwierająca.
   - **Rozwinięcie / rytm:** Ujęcia po 2.5–5 s ułożone w narastającej dynamice (nie wrzucaj dwóch identycznych statycznych kadrów obok siebie).
   - **Kulminacja i finał:** Najlepsza akcja na koniec + krótkie domknięcie (`video_fade_out=0.7`).
   - Jeśli użytkownik prosi o podgląd planu przed renderem (albo materiał jest bardzo długi), przedstaw zwięzłą listę ujęć (timestamp + opis + przejście) i zapytaj, czy renderować. Jeśli użytkownik powiedział wprost „zmontuj od razu”, przejdź do wykonania!
4. **Przycięcie ujęć (`batch_trim_clips`)**:
   - Wytnij wszystkie wybrane fragmenty jednym wywołaniem `batch_trim_clips` z `mode="precise"` i sensownymi etykietami (`01_hook`, `02_akcja`, ...).
5. **Dobór muzyki (jeśli jest podkład)**:
   - Wywołaj `analyze_music`, żeby poznać długość i najmocniejsze wejścia / dropy. Ustaw `music_start` tak, aby wejście lub drop zgrywał się z tempem klipu.
   - Balans audio: dla klipów z muzyką i dźwiękami gry/wydarzenia świetnie działa `music_volume=0.80–0.90`, `orig_audio_volume=0.25–0.45`; dla czysto muzycznego edit'u `orig_audio_volume=0.0`.
6. **Montaż (`render_montage`)**:
   - Dobierz `resolution_preset` i `fit_mode`:
     - TikTok / Reels / Shorts → `9:16_1080` + `fit_mode="blur"` (gdy źródło 16:9 i nie chcesz ucinać boków) lub `fit_mode="crop"` (gdy akcja jest w centrum kadru).
     - YouTube / desktop → `16:9_1080` + `fit_mode="blur"` lub `crop`.
   - Dobierz styl przejść (`list_montage_options`):
     - Dynamiczny edit / gaming / sport: `zoomin`, `smoothleft`, `smoothright`, `slideleft`, `hblur`, `radial` lub `random` z `transition_duration=0.4–0.55`.
     - Kinowy / wspomnienia / event: `fade`, `dissolve`, `fadeblack`, `smoothleft` z `transition_duration=0.7–0.9`.
     - Możesz nadpisać przejście indywidualnie dla kluczowych cięć (pole `transition` w obiekcie klipu!).
   - **Efekty punktowe Impact FX (`effects` w obiekcie klipu)**:
     - W kluczowych momentach akcji (np. moment uderzenia piłki, strzał, gol) obejrzyj zbliżony storyboard klipu (`extract_storyboard`), ustal dokładną sekundę kontaktu (`time` względem początku przyciętego klipu) i pozycję piłki/akcji `(x, y)` w skali `0.0–1.0`.
     - Dodaj efekt w polu `effects`: np. `super_impact` (combo: rozbłysk + fala uderzeniowa + punch zoom + shake + `whoosh_boom`), `lens_flare`, `punch_shake`, `shockwave`, `rgb_glitch` lub `slowmo_hit` (z `slowmo_drop`). Najlepiej stosować 1 mocny efekt na kluczowe ujęcie.
   - **Kinetyczne napisy piosenki (`lyrics_*`)**:
     - Gdy użytkownik chce tekst piosenki na wideo (viral edit / Shorts / TikTok / AMV), ustaw `lyrics_enabled=True`:
       - `lyrics_mode="auto"` automatycznie rozpoznaje słowa z podkładu muzycznego przez lokalny `faster-whisper` (podaj `lyrics_language` np. `"en"` / `"pl"` oraz opcjonalnie `lyrics_prompt` z fragmentem refrenu dla idealnej pisowni).
       - `lyrics_mode="manual"` parsuje gotowy tekst w `lyrics_text` (format `start-end | tekst`, LRC lub SRT).
     - Dobierz `lyrics_style` do klimatu montażu:
       - `text_cutout` (domyślny) — ciemny, nastrojowy kadr poza napisami, wielkie litery płyną przez środek odsłaniając naturalny kolor klipu.
       - `light_drift` — lekko przyciemniony kadr z winietą i świetliste napisy w trybie Screen przesuwające się w bok.
       - `kinetic_bold` — wielkie, dynamiczne ALL-CAPS (1–2 słowa naraz, styl viral Shorts/RL edit).
       - `neon_glow` — dwuwarstwowy blask z kolorową poświatą (`lyrics_accent_color`).
       - `glass_cinema` — duże, półprzezroczyste litery wtapiające się w obraz.
       - `karaoke_highlight` — frazy 3–4 słów z podświetlaniem aktualnie śpiewanego wyrazu.
       - `minimal_clean` — czysta, estetyczna typografia z miękkim fade.
     - Pozycja (`lyrics_position`): `"upper"` dla gier (nie zasłania akcji), `"center"` dla mocnych editów (szczególnie `text_cutout` / `light_drift`), `"lower"` nad opisem TT/YT. W razie potrzeby skoryguj timing przez `lyrics_offset` (`-3.0` do `3.0` s) i rozmiar przez `lyrics_scale` (`0.6–1.6`).
7. **Weryfikacja wizualna (`preview_montage_result`)**:
   - Wygeneruj storyboard z gotowego MP4 i obejrzyj przez `read_file`, upewniając się, że kadrowanie, proporcje i przejścia wyglądają czysto.
   - Podaj użytkownikowi klikalny link do gotowego pliku oraz krótkie podsumowanie (długość, użyte ujęcia, muzyka) i zaproponuj ewentualne poprawki lub otwarcie folderu (`open_output_folder`).

---

## Workflow B: Kilka krótkich klipów -> Kompilacja / TikTok / Montage

Stosuj, gdy użytkownik wskazuje folder lub listę kilku–kilkudziesięciu krótkich plików (np. klipy z gier, nagrania z telefonu).

1. **Skanowanie (`scan_media_folder`)**:
   - Poznaj wszystkie filmy (długości, orientacje `landscape`/`portrait`, obecność audio) oraz ewentualne pliki muzyczne w folderze.
2. **Przegląd wizualny (`extract_clips_overview`)**:
   - Wygeneruj zbiorczy arkusz przeglądowy (do 16 klipów na arkusz; jeśli klipów jest więcej, podziel na paczki) i obejrzyj go przez `read_file`.
   - Od razu zobaczysz, które klipy mają akcję na końcu (np. ostatnie 5 s z 30-sekundowego klipu replay!), które mają nudny wstęp, a które warto pominąć.
   - Dla klipów wymagających dokładniejszego cięcia (np. 30–60 s) zrób zbliżony `extract_storyboard`.
3. **Przycięcie (`batch_trim_clips`)**:
   - Przytnij każdy wybrany klip do jego najlepszego 2–6 sekundowego fragmentu (`mode="precise"`). Jeśli klip jest już idealnie krótki (np. 3–5 s), możesz wrzucić go bezpośrednio do montażu bez ponownego cięcia!
4. **Muzyka + Montaż (`analyze_music` -> `render_montage`)**:
   - Ułóż najlepszą kolejność (mocny start, różnorodność ujęć, mocny finał), dobierz przejścia i proporcje, zrenderuj.
5. **Weryfikacja wizualna (`preview_montage_result`)**:
   - Obejrzyj wynikowy storyboard przez `read_file` i oddaj gotowy film użytkownikowi.

---

## Workflow C: Tryb Viral / Trendy (współpraca z `social-media-specialist`)

Stosuj zawsze, gdy użytkownik montuje pod **TikTok / YouTube Shorts / Instagram Reels**, prosi o coś „pod trendy / viral / zasięgi” albo pyta, co aktualnie się klika w jego niszy:

1. **Samodzielny Trend Radar (przed wyborem materiału/muzyki)**:
   - Jeśli użytkownik pyta o pomysły, trendy muzyczne lub formaty w danej niszy (np. Rocket League, gaming, sport, eventy), deleguj zapytanie do subagenta `social-media-specialist` (`invoke_subagent`).
2. **Pre-Montaż — Viral Trend Brief (po pierwszym storyboardzie, przed cięciem/renderem)**:
   - Po wygenerowaniu pierwszego `extract_storyboard` lub `extract_clips_overview` wywołaj `social-media-specialist`, podając mu ścieżkę do storyboardu, docelową platformę, niszę oraz listę dostępnych utworów muzycznych (jeśli są).
   - Przełóż otrzymany brief (hook 0–2 s, tempo, długość, `lyrics_style`, `lyrics_position` w safe zone, `Impact FX`, klimat muzyki) bezpośrednio na wywołania `batch_trim_clips` i `render_montage`.
3. **Post-Montaż — Pakiet Publikacyjny (po `preview_montage_result`)**:
   - Po weryfikacji gotowego filmu wywołaj ponownie `social-media-specialist` ze ścieżką do wynikowego storyboardu (oraz informacją o długości, muzyce i temacie klipu), aby przygotował gotowe tytuły/captiony (dla gamingu domyślnie w globalnym `EN`), hashtagi, klatkę na okładkę i przypięty komentarz.

---

## Wskazówki komunikacji z użytkownikiem

- Jeśli użytkownik nie podał kluczowych preferencji (np. format `9:16` vs `16:9`, docelowa długość klipu, czy ma być muzyka), przy szybkim zadaniu wybierz sensowne domyślne wartości i krótko o nich powiedz, albo dopytaj 1–2 zwięzłymi pytaniami przed ciężkim renderem.
- Zawsze raportuj w odpowiedzi: ścieżkę do gotowego pliku MP4, czas trwania, rozdzielczość, listę wybranych ujęć (z timestampami źródłowymi) oraz użyty podkład muzyczny.
