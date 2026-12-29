"""Any video can leave the queue at any moment of a run — waiting, being
downloaded, being processed or finished — and the others neither stop
nor swap statuses. Removal used to be blocked while running because the
window remembered row numbers: taking one card out would have painted
the progress of the next video on its neighbour."""

import threading
import time
from pathlib import Path

import pytest

from wordmute_app.core import downloader, history
from wordmute_app.core.jobs import JobOptions, QueueItem
from wordmute_app.engine import wordmute as engine

WORDS = [{"w": "бог", "s": 1.0, "e": 1.5}]


@pytest.fixture
def stub_engine(monkeypatch):
    """ASR/ffmpeg stubs; hooks[name](media) runs inside transcribe()."""
    hooks, heard = {}, []

    def transcribe(media, *a, **k):
        heard.append(media.name)
        engine._emit("asr_start", engine="whisper", file=media.name)
        if media.name in hooks:
            hooks[media.name](media)
        engine._emit("asr_progress", minutes=0.01)
        return WORDS

    def mute(media, intervals, out, beep_hz=None):
        Path(out).write_bytes(b"muted")
        engine._emit("mute_done", out=str(out))

    monkeypatch.setattr(engine, "transcribe", transcribe)
    monkeypatch.setattr(engine, "mute", mute)
    return hooks, heard


def _files(tmp_path, *names):
    paths = [tmp_path / n for n in names]
    for p in paths:
        p.write_bytes(b"x")
    return paths


def _worker(items, **kwargs):
    from wordmute_app.ui.worker import ProcessWorker
    worker = ProcessWorker(
        [i if isinstance(i, QueueItem) else QueueItem(kind="file", path=i)
         for i in items],
        ({"бог"}, [], [], []), [("whisper", "small")],
        JobOptions(device="cpu"), **kwargs)
    log = {"files": [], "finished": [], "events": []}
    worker.engine_event.connect(lambda e, d: log["events"].append((e, d)))
    worker.file_finished.connect(
        lambda i, ok, err: log["files"].append((i, ok, err)))
    worker.all_finished.connect(lambda d, t: log["finished"].append((d, t)))
    return worker, log


# ------------------------------------------------------------- worker
def test_waiting_item_is_skipped(qapp, tmp_path, stub_engine):
    hooks, heard = stub_engine
    worker, log = _worker(_files(tmp_path, "a.mp4", "b.mp4", "c.mp4"))
    hooks["a.mp4"] = lambda _: worker.remove(1)
    worker.run()

    assert heard == ["a.mp4", "c.mp4"]
    assert log["files"] == [(0, True, ""), (1, False, "removed"),
                            (2, True, "")]
    assert log["finished"] == [(2, 2)]      # the removed one doesn't count


def test_item_in_work_stops_and_the_next_one_runs(qapp, tmp_path,
                                                  stub_engine):
    hooks, heard = stub_engine
    worker, log = _worker(_files(tmp_path, "a.mp4", "b.mp4", "c.mp4"))
    hooks["b.mp4"] = lambda _: worker.remove(1)
    worker.run()

    assert log["files"] == [(0, True, ""), (1, False, "removed"),
                            (2, True, "")]
    assert log["finished"] == [(2, 2)]
    assert (tmp_path / "c.clean.mp4").exists()
    assert not (tmp_path / "b.clean.mp4").exists()
    assert (tmp_path / "b.mp4").exists()    # the source is never touched
    assert [r["status"] for r in history.load_history()].count("error") == 0


def test_failure_of_a_removed_item_is_not_an_error(qapp, tmp_path,
                                                   stub_engine):
    hooks, _ = stub_engine
    worker, log = _worker(_files(tmp_path, "a.mp4", "b.mp4"))

    def remove_then_break(_):
        worker.remove(0)
        raise RuntimeError("boom")

    hooks["a.mp4"] = remove_then_break
    worker.run()
    assert log["files"] == [(0, False, "removed"), (1, True, "")]


def test_result_written_in_the_last_moment_stands(qapp, tmp_path,
                                                  stub_engine, monkeypatch):
    worker, log = _worker(_files(tmp_path, "a.mp4", "b.mp4"))
    real = engine.process_file

    def finish_then_remove(path, *args):
        real(path, *args)
        if path.name == "a.mp4":
            assert worker.remove(0)

    monkeypatch.setattr(engine, "process_file", finish_then_remove)
    worker.run()
    assert log["files"] == [(0, True, ""), (1, True, "")]
    assert log["finished"] == [(2, 2)]
    assert worker.remove(0) is False        # finished: nothing to stop


def test_cancel_still_cancels_everything_else(qapp, tmp_path, stub_engine):
    hooks, _ = stub_engine
    worker, log = _worker(_files(tmp_path, "a.mp4", "b.mp4", "c.mp4"))

    def both(_):
        worker.remove(1)
        worker.cancel()

    hooks["a.mp4"] = both
    worker.run()
    assert log["files"] == [(0, False, "cancelled"), (1, False, "removed"),
                            (2, False, "cancelled")]
    assert log["finished"] == [(0, 2)]


def _url(n):
    return QueueItem(kind="url", url=f"https://r/{n}", format_spec="b",
                     format_label="b")


def test_download_in_progress_stops_and_the_next_starts(
        qapp, tmp_path, stub_engine, monkeypatch):
    started = []

    def download(url, spec, dest, cancelled=None, **kwargs):
        n = url[-1]
        started.append(n)
        if n == "1":
            worker.remove(0)
            assert cancelled()              # the hook sees it at once
            raise downloader.DownloadCancelled()
        assert not cancelled()              # the others are not affected
        path = tmp_path / f"{n}.mp4"
        path.write_bytes(b"x")
        return path

    monkeypatch.setattr(downloader, "download", download)
    worker, log = _worker([_url(1), _url(2), _url(3)], download_dir=tmp_path)
    worker.run()
    assert started == ["1", "2", "3"]
    assert log["files"] == [(0, False, "removed"), (1, True, ""),
                            (2, True, "")]
    assert "download_failed" not in [e for e, _ in log["events"]]


def test_waiting_download_never_starts(qapp, tmp_path, stub_engine,
                                       monkeypatch):
    started = []

    def download(url, spec, dest, **kwargs):
        started.append(url[-1])
        worker.remove(1)
        path = tmp_path / f"{url[-1]}.mp4"
        path.write_bytes(b"x")
        return path

    monkeypatch.setattr(downloader, "download", download)
    worker, log = _worker([_url(1), _url(2), _url(3)], download_dir=tmp_path)
    worker.run()
    assert started == ["1", "3"]
    assert log["finished"] == [(2, 2)]


def test_stalled_download_does_not_hold_the_next_video(
        qapp, tmp_path, stub_engine, monkeypatch):
    """A dead connection notices the removal only when the socket times
    out; the local file behind it must not wait for that."""
    hooks, heard = stub_engine
    processed, stalled = threading.Event(), threading.Event()

    def download(url, spec, dest, **kwargs):
        worker.remove(0)
        stalled.set()
        assert processed.wait(10), "the next video waited for the download"
        raise downloader.DownloadCancelled()

    monkeypatch.setattr(downloader, "download", download)
    hooks["b.mp4"] = lambda _: processed.set()
    worker, log = _worker([_url(1), *_files(tmp_path, "b.mp4")],
                          download_dir=tmp_path)
    worker.run()
    assert stalled.is_set() and heard == ["b.mp4"]
    assert log["files"] == [(0, False, "removed"), (1, True, "")]


# ------------------------------------------------------------- window
@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from wordmute_app.core import gpu
    from wordmute_app.ui import main_window as mw
    monkeypatch.setattr(gpu, "detect_gpus", lambda: [])
    w = mw.MainWindow()
    w._add_files(_files(tmp_path, "a.mp4", "b.mp4", "c.mp4"))
    yield w
    w._worker = None
    w.close()


class FakeWorker:
    def __init__(self, finished=()):
        self.removed, self._finished = [], set(finished)

    def remove(self, index):
        if index in self._finished:
            return False
        self.removed.append(index)
        return True


def _run(window, **kwargs):
    window._active_rows = list(range(window.queue.count()))
    window._reset_run_state(total=window.queue.count())
    window._worker = FakeWorker(**kwargs)
    window._set_running(True)
    return window._worker


def _names(window):
    return [i.display_name for i in window._items()]


def test_removing_a_finished_card_keeps_progress_on_the_right_one(window):
    from wordmute_app.ui.main_window import OUTPUT_ROLE
    worker = _run(window, finished={0})
    window._on_file_started(0, "a.mp4")
    window._on_file_finished(0, True, "")
    window._on_file_started(1, "b.mp4")

    window.queue.item(0).setSelected(True)
    window._remove_selected()
    assert _names(window) == ["b.mp4", "c.mp4"]
    assert worker.removed == []             # the run was left alone

    window._on_engine_event("asr_start", {"engine": "whisper", "file": "b"})
    window._on_engine_event("item_output", {"path": "b.clean.mp4"})
    assert "transcribing" in window.status_text(0)
    assert window.status_text(1) == "queued"
    assert window.queue.item(0).data(OUTPUT_ROLE) == "b.clean.mp4"
    window._on_file_finished(1, True, "")
    window._on_file_started(2, "c.mp4")
    assert window.status_text(0).startswith("done")
    assert window.status_text(1).startswith("processing")


def test_removing_the_card_in_work(window):
    worker = _run(window)
    window._on_file_started(0, "a.mp4")
    window._remove_items([window._items()[0]])
    assert worker.removed == [0] and _names(window) == ["b.mp4", "c.mp4"]
    assert "a.mp4" in window.status_label.text()

    # what the engine still says about it lands on nobody
    for event, data in (("asr_progress", {"minutes": 1.0}),
                        ("words_count", {"count": 3}),
                        ("item_output", {"path": "a.clean.mp4"}),
                        ("download_progress", {"row": 0, "downloaded": 1})):
        window._on_engine_event(event, data)
    window._on_file_finished(0, False, "removed")
    assert [window.status_text(r) for r in (0, 1)] == ["queued", "queued"]

    window._on_file_started(1, "b.mp4")
    assert window.status_text(0).startswith("processing")
    assert window.status_text(1) == "queued"


def test_overall_progress_counts_what_is_left(window):
    _run(window)
    window._on_file_started(0, "a.mp4")
    window._remove_items([window._items()[2]])
    window._on_file_finished(0, True, "")
    assert window.percent_label.text() == "50%"     # 1 of 2, not 1 of 3
    window._on_file_finished(1, True, "")
    window._on_file_finished(2, False, "removed")
    assert window.percent_label.text() == "100%"


def test_removed_but_finished_first_counts_as_done(window):
    _run(window)
    window._on_file_started(0, "a.mp4")
    window._remove_items([window._items()[0]])
    window._on_file_finished(0, True, "")
    assert (window._done_files, window._total_files) == (1, 3)


def test_removed_before_its_start_signal_arrived(window):
    _run(window)
    window._remove_items([window._items()[0]])
    window._on_file_started(0, "a.mp4")
    window._on_engine_event("asr_start", {"engine": "whisper", "file": "a"})
    assert [window.status_text(r) for r in (0, 1)] == ["queued", "queued"]


def test_emptying_the_queue_mid_run(window):
    _run(window)
    window._on_file_started(0, "a.mp4")
    window.queue.selectAll()
    window._remove_selected()
    assert window.queue.count() == 0
    assert window.percent_label.text() == ""
    window._on_all_finished(0, 0)
    assert window._worker is None
    assert window.start_button.isEnabled()
    assert window.status_label.text() == "Ready."


def test_remove_is_offered_mid_run_deleting_files_is_not(window):
    _run(window)
    assert window.remove_button.isEnabled()
    _menu, acts = window._build_card_menu(0)
    assert acts["remove"].isEnabled()
    assert not acts["del_src"].isEnabled()
    assert not acts["del_all"].isEnabled()


def test_real_run_with_a_removal_in_the_middle(window, qapp, tmp_path,
                                               stub_engine):
    """The real thread and the real signals: remove the video in work and
    a finished one, the last still ends as done on its own card."""
    hooks, heard = stub_engine
    in_work, go_on = threading.Event(), threading.Event()

    def hold(_):
        in_work.set()
        assert go_on.wait(10)

    hooks["b.mp4"] = hold
    window.russian_check.setChecked(True)
    window._wordlist_paths["russian"].write_text("бог\n", encoding="utf-8")

    def pump_until(condition):
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        assert condition()

    window._start()
    pump_until(lambda: in_work.is_set()
               and window.status_text(0).startswith("done")
               and "transcribing" in window.status_text(1))
    window._remove_items(window._items()[:2])
    assert _names(window) == ["c.mp4"]
    go_on.set()
    pump_until(lambda: window._worker is None)

    # the default plan has two passes: the second hears the result
    assert heard == ["a.mp4", "a.clean.mp4", "b.mp4",
                     "c.mp4", "c.clean.mp4"]
    assert window.status_text(0) == "done → c.clean.mp4"
    assert (tmp_path / "a.clean.mp4").exists()
    assert not (tmp_path / "b.clean.mp4").exists()
    assert "2/2" in window.status_label.text()
