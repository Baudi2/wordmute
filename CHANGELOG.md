# Changelog

The installer for each release is on the
[GitHub releases page](https://github.com/Baudi2/wordmute/releases);
the in-app check («Модели → Проверить обновления») compares against it.
The first heading below must match `wordmute_app.__version__`
(tests/test_version.py enforces it).

## 0.7.5 — 2026-12-30

- the shipped word lists have grown: 5598 Russian entries (was 4559) and
  1930 English ones (was 555);
- an update now brings new shipped entries into your own lists. Until
  now the lists were copied once, on the first start, and updates never
  reached them. It only adds: your own words stay, entries you deleted
  do not come back, and a list that holds only your words is left alone;
- «лады» is no longer in the shipped Russian list. Existing lists keep
  it, delete it in «Списки слов» if you do not need it.

## 0.7.4 — 2026-12-29

- Whisper works again on installs made since the end of September: every
  file failed with «open() got an unexpected keyword argument
  'metadata_errors'», because setup fetched a newer PyAV than
  faster-whisper supports. Updating the app is enough, the components
  need no reinstall;
- any video can be removed from the queue at any moment of a run
  («Убрать» in the card menu, «Убрать выбранное»): waiting, being
  downloaded, being processed or finished. The others carry on, and
  files on disk are never touched;
- the installed version is shown at the bottom of the sidebar;
- a link to a site behind Cloudflare's anti-bot check now says so in
  plain words and suggests adding the video as a file, instead of
  quoting yt-dlp's command-line advice;
- «Video unavailable» is explained as a likely country block;
- English videos get a pass count of their own («Английские видео» next
  to the pass plan), and «проход N/M» on a card follows the video's
  language;
- the History tab no longer freezes for 3.5 seconds on every visit.

## 0.7.3 — 2026-10-27

Three things a week of real use turned up:

- on a laptop, processing and downloads crawled while WordMute sat
  behind another window and leapt ahead by minutes when it was
  clicked — Windows power throttling parks background processes on the
  slow cores. A run now opts the app and the ffmpeg it starts out of
  throttling, and hands them back when it ends;
- a download that hit a network hiccup (a rutube API timeout, a reset
  connection, a 5xx) failed on the spot and its card kept saying
  «загрузка…» with no progress until its turn came — it looked like a
  skipped download. Such errors are now retried three more times
  (5 / 15 / 30 s apart, the card says so), and a download the queue
  gives up on turns the card red at once;
- «Удалить исходник и JSON» also deletes the review file, after which
  the result can no longer be reviewed or rebuilt. The confirmation
  now says so; a card whose review file is gone hides «Проверка»
  instead of showing a button that does nothing, and explains how to
  restore the files from the Recycle Bin. Long confirmation texts no
  longer get clipped.

## 0.7.2 — 2026-10-21

Mutes land on the word again, and Boosty downloads work and are fast:

- on files whose audio track starts after the video (rutube downloads:
  0.556 s) every mute came just BEFORE the word — speech recognition
  counted time from the first sound, muting from the start of the
  file. Both now use the file's clock, also across gaps in the audio
  and in .ts files. Transcripts made by older versions are not reused
  (the file is transcribed once more). While the original file is
  still there, the Review window corrects the timings of older
  results and says so; «Пересобрать результат» then rebuilds the
  muted file from it;
- on a fresh install muting failed outright: the setup downloads
  FFmpeg 9, which removed an option the app relied on
  («Unrecognized option 'filter_script:a'»);
- beep mode: the beep came late by the same offset, and an episode
  with more than 99 muted spots could not be rendered with beeps;
- the cookies file reaches the downloader again: since 0.7.0 it was
  handed over in a way yt-dlp silently ignores, so no site ever got
  the user's sign-in — Boosty answered «This post requires a
  subscription» to a paying user with a fresh export. Your cookies
  file is still never rewritten;
- Boosty (and VK / OK, same CDN) downloads are no longer stuck at
  ~1 MB/s: the CDN caps every connection, so a single file now comes
  in 4 MB parts over 4 connections — up to ~30 MB/s instead of 1.1,
  with the same format and the same bytes;
- an expired sign-in in the cookies file is named as such: the token
  inside an exported Boosty file lasts about 30 days (the browser
  renews it, the file does not). The error now says when the sign-in
  expired and what to do, without yt-dlp's command-line advice, and
  Settings shows under «Файл cookies» until when the sign-in in the
  chosen file works;
- the Review window lists each muted spot once — several passes that
  caught the same word no longer add 2–3 rows, and unchecking a word
  really un-mutes it (a copy from another pass used to keep it muted).

## 0.7.1 — 2026-08-23

Follow-ups from the first day of 0.7.0:

- downloads retry dropped connections — embedded yt-dlp retried
  NOTHING (its «10 retries» default lives in the CLI option parser),
  so one network blip («9977792 bytes read, 191073 more expected»)
  failed the item on the spot; the card's error now also explains
  that «Повторить» resumes from where the download stopped;
- the format table labels quality by the frame's long side — a 2.39:1
  film at 1920×800 is «1080p», not «800p» — and shows one row per
  rendition instead of four identical CDN mirrors;
- adding files is never silent: a dropped «.clean» result, a
  non-media file or a duplicate says so (status line, log, toast),
  and the queue's setup line shows where results land («Результат:
  рядом с исходником» or the chosen folder).

## 0.7.0 — 2026-08-23

Design rounds 1–4 applied: themed menus and confirmations, the
install page that fits its log, compact batch Add-URL with host chips,
locale dates and unit suffixes, the lighter Word Lists header with a
Ctrl+F find bar and filter mode, the Models tab regroup (one model
list, cancellable downloads, a stacked disk bar, update rows with
«Обновить все (N)»), the native title bar as the header, empty states
as drop targets.

Stability, from a full code audit before this release:

- the silent crash («the window just disappeared», exit 0xC0000409)
  when a worker thread outlived its owner — on «Проверить обновления»,
  on Esc in the Review and Setup dialogs, on closing during a model
  load or a stalled download, on Cancel in the Add-URL dialog — is
  fixed at the root (ui/threads.py) and guarded by tests;
- Cancel during muting no longer leaves ffmpeg running in the
  background with a half-written `.tmp` next to the video;
- an unreachable output folder, same-named inputs in folder mode,
  `.mp3` inputs, the Recycle Bin on network/exFAT drives, the wizard's
  model/device choice being reverted, «Починить компоненты» after a
  transcription — all fixed;
- playlists are refused before a byte is downloaded; a cancelled
  install or model download no longer reads as «installed»; a stale or
  unreadable transcript cache is re-transcribed; settings, word lists
  and review sidecars are written atomically; the cookies file is
  never rewritten; one instance of the app at a time;
- a crash log: `%APPDATA%\WordMute\wordmute.log` (Настройки →
  «Открыть папку журнала»), with Qt messages, Python tracebacks from
  every thread and faulthandler dumps;
- the uninstaller asks whether to delete the downloaded components,
  settings and history (kept by default).

## 0.6.0 — 2026-08-18

Continuous download pump, per-item language profiles («Язык
обработки»), delete-source protection, real names for batch links,
first run follows the OS language, batch quality cap, one link per
line, ffmpeg download retries + GitHub mirror, GigaAM back on the GPU
with torch+CUDA, GigaAM onnx sentence splitting fixed, the 8-step
setup wizard.

## 0.5.0 — 2026-08-12

GigaAM via onnx-asr (no Hugging Face token), toasts, the review
waveform strip, skeleton shimmer on bulk adds, fade-edged mutes, «Save
SRT» in the review dialog, large-v3-turbo, the opt-in fast Whisper
mode.

## 0.4.0 — 2026-08-11

Keep-awake during runs, finish notification, window clamp, «Починить
компоненты», disk usage in Models, monthly traffic stat in History, the
self-update check, model-size choice in setup, background thumbnails
for bulk adds, multi-URL paste.

## 0.3.0 — 2026-08-09

First public release: the slim installer with the app-managed runtime
and the first-run component setup.
