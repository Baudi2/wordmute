# Development notes

Windows desktop app for muting unwanted words/phrases in video and audio.
Transcribes locally (faster-whisper or GigaAM), matches against a
user-editable word list, and mutes the matched moments with ffmpeg —
video stream copied untouched. Runs fully offline once models are
downloaded.

Built around the proven `wordmute` CLI engine, which lives vendored in
`wordmute_app/engine/` — its matching, muting, and caching logic is the
source of truth and must not be re-implemented in app layers.

## Layout

```
wordmute_app/
  engine/       vendored engine (wordmute.py + wordlist tidy logic)
  core/         Qt-free app logic: queue, yt-dlp, config, GPU/HF setup,
                app-managed runtime (runtime_env.py)
  ui/           PySide6 GUI (QThread workers, i18n)
  resources/    word-list templates shipped with the app (RU + EN);
                copied to the user's data dir on first run — users edit
                their copies, never these
packaging/      PyInstaller spec + Inno Setup script
tests/          engine parity + regression tests (python -m pytest tests)
docs/           landing page (GitHub Pages serves this folder),
                install guide, design docs
```

## Engine changes vs. the original CLI

Matching behaves identically and is covered by parity tests
(`tests/test_parity_with_cli.py`).

Shared with the CLI — both copies change together, pinned by
`test_clock_plumbing_parity`:

- Every timestamp is on the FILE clock (ffmpeg's filter `t`, input
  `-ss`). ASR audio always comes from `extract_asr_wav()`
  (`aresample=async=1:first_pts=0` plus a `-map 0` null side output);
  no ASR library ever gets the media path — they count from the first
  decoded sample, which put every mute 0.556 s early on rutube
  downloads whose audio starts after the video.
- Transcript caches are `<media>.whisper.v2.words.json` /
  `<media>.gigaam.v2.words.json`; the legacy names held sample-clock
  times and are never read (only cleaned up).
- Filter scripts are passed as `-/filter:a FILE` /
  `-/filter_complex FILE` (FFmpeg 7.0+; FFmpeg 9.0 removed
  `-filter_script`).

App only: the beep tone is generated from the audio branch
(`asplit` + `aeval`) with a balanced `between()` gate (a flat sum fails
past 99 terms), and beep-mode `mute()` carries the same null side
output. Review sidecars are version 2 (file clock); version 1 is
shifted once in the Review window (`review.migrate_clock`).

Portability changes of the vendored copy:

1. FFmpeg shared-build DLL directory is discovered dynamically
   (winget locations, then PATH) instead of a hardcoded path;
   `configure_ffmpeg_shared_dir()` lets the app/installer override.
2. Console output goes through a swappable reporter
   (`set_reporter(fn)`) emitting structured events, so the GUI can show
   progress; the default reporter reproduces the original CLI output.
3. `HF_HUB_DISABLE_XET=1` is set automatically before GigaAM loads
   (Windows lock-file path bug, WinError 123).

## Word lists

The shipped lists are a curated starting template (extensive
religious/mystical/occult vocabulary). Entry types are deliberate:

```
слово          exact match (case-insensitive, ё=е)
корень*        stem — word starts with this
*корень*       substring — root anywhere in the word
слово слово    phrase — consecutive words
# comment
```

Exact enumerations exist where a stem would collide with innocent words
(крест→крестьянин, культ→культура, *монстр*→демонстрация…). Never
auto-"optimize" or collapse entries. Some common-word collisions are
by design (обожаю, чудом, верю…). The editor runs tidy
(lowercase, ё→е, dedupe, sort) on every save.

To ship new words, edit `wordmute_app/resources/words_*.txt` (tidy form).
On the first start after an update `config.ensure_user_wordlists` adds
the entries the user was never offered to their own list. It only adds:
the user's words stay, entries they deleted do not come back, and an
entry dropped from the template stays with those who have it. What a
user was offered is recorded in `%APPDATA%\WordMute\wordlists\shipped`;
releases up to 0.7.4 kept no record, `resources/wordlists_0.7.4` (never
edit it) stands in for it.

## Packaging (slim build)

`powershell -File packaging\build.ps1` produces `dist\WordMute\` and,
when Inno Setup is installed, the ~160 MB installer in
`packaging\Output\`. The installer ships only the app: engine packages
(whisper stack, yt-dlp, optional GigaAM) and ffmpeg are downloaded on
first run into `%LOCALAPPDATA%\WordMute\runtime` by the built-in setup
dialog (`wordmute_app/core/runtime_env.py`). The PyInstaller spec
bundles the complete stdlib — a partially bundled stdlib package
shadows the runtime fallback. Diagnostics for a frozen install:
`WORDMUTE_RUNTIME_REPORT=<file>` writes status + import probes;
`WORDMUTE_SMOKE=1` is a start-and-exit smoke test. See
[LICENSING.md](LICENSING.md) for the redistribution checklist.

## Milestone history

1. ✅ Engine vendoring + refactor
2. ✅ Minimal GUI: local files, list selection, whisper run with progress
   (`python -m wordmute_app` from the repo root)
3. ✅ Queue + pass-plan builder + settings
4. ✅ yt-dlp URL flow (format picker → download → pipeline)
5. ✅ Review screen (interval sidecar, snippet playback, un-mute, re-render)
6. ✅ GigaAM onboarding wizard (HF token) + GPU detection/warnings
7. ✅ Extras: word tester, transcript/SRT, beep mode, watch folder,
   model manager, history, RU/EN UI (Tools menu)
8. ✅ Packaging (PyInstaller + Inno Setup) + licensing checklist,
   later reworked into the slim installer + landing page
   (`docs/index.html`, GitHub Pages).
