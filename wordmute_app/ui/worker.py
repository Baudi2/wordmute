"""Background processing thread.

Runs the engine over a list of queue items (local files and/or URLs),
forwarding reporter and download events as Qt signals. URL items are
downloaded by a continuously rolling pump thread — one download at a
time, but the network leg never idles while the CPU/GPU leg is busy
processing. Only one worker runs at a time (the engine's reporter is
module-global)."""

import dataclasses
import os
import re
import sys
import threading
import time
import traceback
from urllib.parse import urlparse

from PySide6.QtCore import QThread, Signal

from ..core import downloader, history, review, site_login
from .formats import long_date
from .i18n import tr
from ..engine import wordmute as engine


class JobCancelled(Exception):
    pass


# file_finished's message for an item taken out of the queue mid-run
REMOVED = "removed"


# yt-dlp's login advice is for its command line («Use
# --cookies-from-browser or --cookies … See https://… for how to
# manually pass cookies») — the app has its own way to say it
_CLI_LOGIN_ADVICE = re.compile(
    r"\s*Use --cookies.*?for how to manually pass cookies\.?", re.S)


def _sign_in_hint(url, cookies) -> str:
    """What to do when a site wants a sign-in. A paying Boosty user got
    «This post requires a subscription» while the cookies file was set:
    the token inside it had expired weeks ago."""
    if not cookies:
        return tr("this needs a sign-in: export cookies from the browser "
                  "where you are signed in (a «cookies.txt» extension) "
                  "and choose the file in Settings → Cookies file.")
    if not os.path.isfile(cookies):
        return tr("the cookies file was not found: {} — choose it again "
                  "in Settings.").format(cookies)
    login = site_login.login_for(cookies, url)
    if login and not login.found:
        return tr("the cookies file has no sign-in for {0}: sign in to {0} "
                  "in the browser and export the cookies again."
                  ).format(login.site)
    if login and login.expired():
        return tr("the sign-in to {0} in the cookies file expired on {1}. "
                  "The browser renews a sign-in by itself, an exported "
                  "file does not: open {0} in the browser, check that you "
                  "are signed in and export the cookies again — over the "
                  "same file, or choose the new one in Settings.").format(
                      login.site, long_date(login.expires))
    return tr("the site did not accept the sign-in from the cookies file: "
              "export the cookies again from the browser where you are "
              "signed in. If it still fails, check that your account has "
              "access to this video.")


def humanize_download_error(text: str, url=None, cookies=None) -> str:
    """Attach a fix to the errors users can actually act on. A bare
    «HTTP Error 403: Forbidden» made a real user conclude YouTube
    downloads were dead — the actual cure was updating yt-dlp.
    url/cookies: the link and the cookies file in use, to tell an
    expired sign-in from a missing one."""
    # yt-dlp's own prefixes add nothing on a card: «ERROR: \r[download]
    # Got error: …»
    text = re.sub(r"^(ERROR:\s*)+", "", text.strip())
    text = re.sub(r"^\s*\[download\]\s*Got error:\s*", "", text).strip()
    if "--cookies" in text:
        text = _CLI_LOGIN_ADVICE.sub("", text).strip().rstrip(".")
        return text + " — " + _sign_in_hint(url, cookies)
    if "cloudflare anti-bot" in text.lower():
        # yt-dlp's advice here is command-line options and a package to
        # install; none of it can be followed from the app
        host = (urlparse(url or "").hostname or "").removeprefix("www.")
        return tr("{} is protected against automatic downloads "
                  "(Cloudflare), so WordMute cannot get the video from "
                  "this link. If you have the video as a file, add it with "
                  "«Add Files».").format(host or tr("this site"))
    if "403" in text and "forbidden" in text.lower():
        return (text + " — " +
                tr("this usually means yt-dlp needs updating: Models "
                   "tab → Check for updates → Update all, then restart "
                   "the app. Retrying once also sometimes helps."))
    lowered = text.lower()
    if ("more expected" in lowered or "incompleteread" in lowered
            or "connection reset" in lowered or "timed out" in lowered):
        return (text + " — " +
                tr("the connection dropped mid-download. Retry resumes "
                   "from where it stopped; if it keeps happening, pick a "
                   "lower quality."))
    # a TV channel's YouTube upload blocked for Russia: the web client
    # yt-dlp asks first only says «Video unavailable», and the video
    # opens fine in oEmbed, so the user took it for a bug
    if "not made this video available in your country" in lowered:
        return (text + " — " +
                tr("the channel has blocked this video for your country. "
                   "Only a VPN set to another country can download it."))
    if "video unavailable" in lowered:
        return (text + " — " +
                tr("YouTube says this when a video is deleted, private, "
                   "or blocked for your country by the channel (common "
                   "for TV-channel uploads). Open the link in the "
                   "browser to see which; a region block needs a VPN set "
                   "to another country."))
    return text

class _DownloadPump(threading.Thread):
    """Downloads every URL item in queue order, back to back. Each
    item's result (path or the exception) is picked up by the main
    loop when that item's turn comes, so error/cancel handling stays
    identical to an inline download — a failed download only fails
    ITS item, the pump rolls on to the next one."""

    def __init__(self, worker, jobs):
        super().__init__(daemon=True)
        self._worker = worker
        self._jobs = jobs                 # [(item index, QueueItem)]
        self._results = {}                # index -> (path, error)
        self._done = {index: threading.Event() for index, _ in jobs}

    def wait_for(self, index):
        """Block until item `index` finished downloading; returns
        (path, error) — exactly one of the two is set. An item removed
        from the queue is let go at once: its download may sit in a
        stalled connection, and the next video must not wait for it."""
        while not self._done[index].wait(0.2):
            if index in self._worker._removed:
                raise JobCancelled()
        return self._results[index]

    def run(self):
        for index, item in self._jobs:
            if self._worker._cancelled or index in self._worker._removed:
                self._results[index] = (None, JobCancelled())
            else:
                try:
                    path = self._worker._download(item, index)
                    self._results[index] = (path, None)
                except BaseException as exc:
                    self._results[index] = (None, exc)
                    if (index not in self._worker._removed
                            and not isinstance(exc, (
                                JobCancelled,
                                downloader.DownloadCancelled))):
                        # say so on the card NOW: the main loop reaches
                        # this item only after the ones before it are
                        # processed, and «загрузка…» with no progress
                        # for an hour read as a skipped download
                        self._worker.engine_event.emit("download_failed", {
                            "row": index,
                            "message": humanize_download_error(
                                str(exc), url=item.url,
                                cookies=self._worker._cookies)})
            self._done[index].set()


class ProcessWorker(QThread):
    engine_event = Signal(str, dict)        # reporter + download events
    file_started = Signal(int, str)         # row index, display name
    file_finished = Signal(int, bool, str)  # row index, ok, error text
    all_finished = Signal(int, int)         # done count, total

    def __init__(self, items, wordlist, plan, options, output_dir=None,
                 download_dir=None, cookies=None, profiles=None,
                 parent=None):
        super().__init__(parent)
        self._items = list(items)
        self._wordlist = wordlist
        self._plan = plan
        self._options = options
        # per-item language profiles: profile key -> (wordlist, plan,
        # asr language or None = keep options.language). "auto" is the
        # run's main setup.
        self._profiles = {"auto": (wordlist, plan, None)}
        self._profiles.update(profiles or {})
        self._output_dir = output_dir
        self._download_dir = download_dir
        self._cookies = cookies
        self._cancelled = False
        self._removed = set()   # item indexes taken out of the queue
        self._finished = set()  # item indexes that have their verdict
        self._skipped = 0       # removed items that ended unprocessed
        self._records = []      # muted intervals of the current item
        self._cur_pass = 1
        self._cur_engine = plan[0][0] if plan else "whisper"
        # measure-first: wall-clock per stage, keyed by item index
        # (download can belong to a PREFETCHED item, hence per-index)
        self._timings = {}
        self._asr_t0 = None
        self._cur_index = None

    def cancel(self):
        # Takes effect at the next reporter event (per transcribed
        # segment for whisper), download chunk, or item boundary; a
        # running ffmpeg mux finishes first.
        self._cancelled = True

    def remove(self, index: int) -> bool:
        """Drop ONE item from the run, the rest go on. A waiting item is
        skipped; the one being downloaded or processed stops at the same
        points cancel() does. False: it is finished already."""
        if index in self._finished:
            return False
        self._removed.add(index)
        return True

    def _stopped(self, index) -> bool:
        return self._cancelled or index in self._removed

    def _report(self, event: str, data: dict):
        if self._stopped(self._cur_index):
            raise JobCancelled()
        if event == "pass_start":
            self._cur_pass = data["n"]
            self._cur_engine = data["engine"]
        elif event == "asr_start":
            self._cur_engine = data["engine"]
        elif event == "match_found":
            self._record_intervals(data["intervals"])
        elif event == "mute_done":
            self._wrote_output = True
        self._time_stage(event, data)
        self.engine_event.emit(event, data)

    def _time_stage(self, event: str, data: dict):
        timing = self._timings.get(self._cur_index)
        if timing is None:
            return
        now = time.monotonic()
        if event == "asr_start":
            self._asr_t0 = now
        elif event == "asr_progress_end" and self._asr_t0 is not None:
            timing.setdefault("passes", []).append(
                {"engine": self._cur_engine,
                 "seconds": round(now - self._asr_t0, 1)})
            self._asr_t0 = None
        elif event == "cache_hit":
            timing.setdefault("passes", []).append(
                {"engine": data.get("engine", self._cur_engine),
                 "seconds": 0.0, "cached": True})
        elif event == "mute_start":
            timing["_mute_t0"] = now
        elif event == "mute_done" and "_mute_t0" in timing:
            timing["mute"] = round(now - timing.pop("_mute_t0"), 1)

    def _finish_timing(self, index: int, item_t0: float) -> dict:
        timing = self._timings.get(index, {})
        timing.pop("_mute_t0", None)
        timing["total"] = round(time.monotonic() - item_t0, 1)
        self._asr_t0 = None
        return timing

    def _record_intervals(self, intervals):
        # later passes re-catch words already muted a few ms off; one
        # record per muted spot keeps the review list and the history
        # «muted» count honest (review.merge_intervals)
        for s, e, text in intervals:
            self._records.append({
                "s": s, "e": e, "text": text,
                "pass": self._cur_pass, "engine": self._cur_engine,
                "muted": True,
            })
        self._records = review.merge_intervals(self._records)

    def _download(self, item, index: int):
        # "row" = worker item index; the UI maps it to the queue row, so
        # a prefetch download paints ITS card, not the active one
        self.engine_event.emit("download_start",
                               {"url": item.url, "label": item.format_label,
                                "row": index})
        dl_t0 = time.monotonic()
        path = downloader.download(
            item.url, item.format_spec, self._download_dir,
            cookies=self._cookies,
            progress=lambda d: self.engine_event.emit("download_progress", {
                "status": d.get("status"),
                "downloaded": d.get("downloaded_bytes"),
                "total": (d.get("total_bytes")
                          or d.get("total_bytes_estimate")),
                "speed": d.get("speed"),
                "eta": d.get("eta"),
                "row": index,
            }),
            cancelled=lambda: self._stopped(index),
            retry=lambda attempt, attempts, wait, exc: self.engine_event.emit(
                "download_retry", {"row": index, "attempt": attempt,
                                   "attempts": attempts, "wait": wait}),
        )
        self.engine_event.emit("download_done",
                               {"path": str(path), "row": index})
        self._timings.setdefault(index, {})["download"] = \
            round(time.monotonic() - dl_t0, 1)
        if not item.title:
            # batch-added links skip the format fetch and have no
            # title — the downloaded file's name (yt-dlp's outtmpl)
            # is the real one; history/logs use display_name
            item.title = path.stem
        return path

    def _log_history(self, item, status: str, error: str, output=None,
                     source=None, dl_bytes: int = 0, stages=None):
        try:
            history.append_history({
                "name": item.display_name,
                # prefer the local media path (post-download for URLs) —
                # the history cleanup actions need a real file
                "source": (str(source) if source
                           else item.url if item.kind == "url"
                           else str(item.path)),
                "output": str(output) if output else "",
                "status": status,
                "error": error,
                "muted": len(self._records),
                "plan": " -> ".join(f"{e}({m})" for e, m in self._plan),
                # traffic stat («скачано за месяц» in History)
                "downloaded_bytes": int(dl_bytes),
                # measure-first: wall-clock per stage (History tooltip)
                "stage_seconds": stages or {},
            })
        except OSError:
            pass  # history must never break processing

    def _finish(self, index: int, ok: bool, message: str):
        # removed in its last moment, after the result was written: that
        # result is real, so «ok» stands
        if not ok and index in self._removed:
            message = REMOVED
            self._skipped += 1
        self._finished.add(index)
        self.file_finished.emit(index, ok, message)

    def _output_path(self, path, total: int, used: set):
        out = engine.output_for(path, self._output_dir, multi=total > 1)
        if self._output_dir is not None:
            # folder mode keys the output by file name alone: two
            # «01.mp4» from different folders (Season 1 / Season 2)
            # silently overwrote each other's result and review sidecar
            base, n = out, 2
            while out in used:
                out = base.with_name(f"{path.stem} ({n}).clean{path.suffix}")
                n += 1
        used.add(out)
        return out

    def run(self):
        # the engine reporter is process-global. Route by thread: our
        # own events come here, anything another thread raises (a
        # review re-render that was already running when Start was
        # pressed) keeps flowing to whatever was installed before —
        # replacing it outright sent the re-render's progress onto the
        # active card and Cancel killed the re-render
        prev = engine._reporter
        ident = threading.get_ident()

        def reporter(event, data):
            if threading.get_ident() == ident:
                self._report(event, data)
            elif prev is not None:
                prev(event, data)

        engine.set_reporter(reporter)
        done = 0
        total = len(self._items)
        used_outputs = set()
        pump = None
        try:
            # output_for treats an out path as a file unless it's an
            # existing directory, so a configured output folder must
            # exist up front — and an unreachable one (unplugged drive,
            # a typo) must fail visibly: an exception escaping run()
            # left the window stuck in «running» with no reason shown
            if self._output_dir is not None:
                try:
                    self._output_dir.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise RuntimeError(
                        tr("Output folder is not available: {}")
                        .format(exc)) from exc
            url_jobs = [(i, item) for i, item in enumerate(self._items)
                        if item.kind == "url"]
            pump = _DownloadPump(self, url_jobs) if url_jobs else None
            if pump is not None:
                pump.start()
            for i, item in enumerate(self._items):
                if self._stopped(i):
                    self._finish(i, False, "cancelled")
                    continue
                self.file_started.emit(i, item.display_name)
                self._records = []
                self._wrote_output = False
                self._cur_pass = 1
                dl_bytes = 0
                item_t0 = time.monotonic()
                self._cur_index = i
                self._timings.setdefault(i, {})
                # per-item language profile (word list / plan / ASR
                # language); self._plan feeds the history record too
                wordlist, plan, language = self._profiles.get(
                    getattr(item, "lang_profile", "auto") or "auto",
                    self._profiles["auto"])
                self._plan = plan
                self._cur_engine = plan[0][0] if plan else "whisper"
                options = (dataclasses.replace(self._options,
                                               language=language)
                           if language else self._options)
                try:
                    path = item.path
                    if item.kind == "url":
                        path, error = pump.wait_for(i)
                        if error is not None:
                            raise error
                        try:
                            dl_bytes = path.stat().st_size
                        except OSError:
                            dl_bytes = 0
                    out = self._output_path(path, total, used_outputs)
                    engine.process_file(path, out, wordlist,
                                        options, plan)
                except Exception as exc:
                    if (i in self._removed or isinstance(exc, (
                            JobCancelled, downloader.DownloadCancelled))):
                        self._log_history(
                            item, "cancelled", "", source=path,
                            dl_bytes=dl_bytes,
                            stages=self._finish_timing(i, item_t0))
                        self._finish(i, False, "cancelled")
                        continue
                    message = humanize_download_error(
                        str(exc), url=item.url, cookies=self._cookies)
                    self._log_history(item, "error", message, source=path,
                                      dl_bytes=dl_bytes,
                                      stages=self._finish_timing(i, item_t0))
                    self._finish(i, False, message)
                else:
                    done += 1
                    # only what THIS run wrote counts: a .clean file
                    # left by an earlier run (older word list) used to
                    # be presented as this run's result when nothing
                    # matched now
                    if self._wrote_output:
                        self.engine_event.emit("item_output",
                                               {"path": str(out)})
                    if self._records:  # something was muted -> reviewable
                        try:
                            rp = review.save_review(
                                path, out, self._options.pad, self._records,
                                beep_hz=self._options.beep_hz)
                        except OSError as exc:   # the item itself is fine
                            print(f"review sidecar not written: {exc}",
                                  file=sys.stderr)
                        else:
                            self.engine_event.emit("review_saved",
                                                   {"path": str(rp)})
                    self._log_history(item, "ok", "",
                                      output=out if self._wrote_output
                                      else None,
                                      source=path, dl_bytes=dl_bytes,
                                      stages=self._finish_timing(i, item_t0))
                    self._finish(i, True, "")
        except Exception as exc:
            # a run-level failure ends every item that has no verdict yet
            # instead of escaping run() — that killed the thread before
            # the finally, with all_finished never emitted
            print(traceback.format_exc(), file=sys.stderr)
            message = humanize_download_error(str(exc))
            for i in range(total):
                if i not in self._finished:
                    self._finish(i, False, message)
        finally:
            if pump is not None:  # cancel mid-run: let it wind down
                pump.join()
            if engine._reporter is reporter:   # still ours: hand back
                engine.set_reporter(prev)
            self.all_finished.emit(done, total - self._skipped)
