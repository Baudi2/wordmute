"""App data directory, settings persistence, first-run word list setup.

Word list templates ship read-only inside the app; on first run they are
copied into the user's data dir and only those copies are ever edited.
An update brings the entries that are new in the templates into those
copies; it never removes or rewrites an entry (see _add_new_entries).
"""

import json
import os
import sys
import time
from pathlib import Path
from shutil import copyfile

APP_NAME = "WordMute"

WORDLIST_TEMPLATES = {
    "russian": "words_russian.txt",
    "english": "words_english.txt",
}

# Every release up to 0.7.4 shipped these same two lists and kept no
# record of it, so for those installs they stand in for the record.
# Frozen: never edit the files in that folder.
FIRST_TEMPLATES_DIR = "wordlists_0.7.4"

DEFAULT_SETTINGS = {
    "device": "cuda",
    "model": "large-v3",
    # v3_rnnt beats v3_e2e_rnnt on Sber's own eval (8.3% vs 11.2% avg
    # WER over 11 RU test sets); e2e's punctuation is stripped by our
    # matching anyway. Existing settings.json values are respected.
    "gigaam_model": "v3_rnnt",
    # auto = torch on a CUDA GPU (fastest), onnx-asr otherwise;
    # "torch"/"onnx" force one backend
    "gigaam_backend": "auto",
    "pad_ms": 100,
    "language": "ru",
    "vad": True,
    "fast_mode": False,  # batched whisper decoding (opt-in, see engine)
    "use_russian": True,
    "use_english": False,
    "plan": ["whisper", "whisper"],
    # Whisper passes for items forced to English; 0 = as many as the
    # main plan has (see jobs.english_plan)
    "english_passes": 0,
    "force_passes": False,
    "output_mode": "beside",   # "beside" = next to input, or "folder"
    "output_dir": "",
    "download_dir": "",        # empty = default (Downloads\WordMute)
    # quality cap for multi-link (batch) adds — see downloader
    # QUALITY_PRESETS; single links still use the format table
    "batch_quality": "1080",
    "beep_hz": 0,              # 0 = mute with silence
    # interface language: en | ru. On a FIRST run with no settings
    # file the OS language decides (see detect_ui_language) — the
    # installer is localized by Windows, so an English first-run
    # window on a Russian system was a jarring mismatch.
    "ui_language": "en",
    "watch_dir": "",           # last used watch folder
    "cookies_file": "",        # Netscape cookie file for logged-in sites
    "theme": "dark",           # dark | light
    "wordlists_note_dismissed": False,
}


def download_dir(settings: dict) -> Path:
    configured = settings.get("download_dir", "")
    if configured:
        return Path(configured)
    return Path.home() / "Downloads" / "WordMute"


def resources_dir() -> Path:
    if getattr(sys, "frozen", False):  # PyInstaller bundle
        return Path(sys._MEIPASS) / "wordmute_app" / "resources"
    return Path(__file__).resolve().parents[1] / "resources"


def data_dir() -> Path:
    root = os.environ.get("APPDATA") or str(Path.home())
    d = Path(root) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def wordlists_dir() -> Path:
    d = data_dir() / "wordlists"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_user_wordlists() -> dict:
    """Copy shipped templates into the user's data dir if not already
    there; bring the entries an update added into lists that are.
    Returns {list_key: Path}."""
    out = {}
    for key, name in WORDLIST_TEMPLATES.items():
        dst = wordlists_dir() / name
        try:
            if dst.exists():
                _add_new_entries(name, dst)
            else:
                copyfile(resources_dir() / name, dst)
                _remember_offered(name, _entries(resources_dir() / name))
        except (OSError, ValueError):
            # a locked file or one saved in another encoding: leave the
            # user's list exactly as it is, the next start tries again
            if not dst.exists():
                raise
        out[key] = dst
    return out


def _entries(path: Path) -> set:
    from ..engine.wordlist_tidy import tidy_lines
    return set(tidy_lines(path.read_text(encoding="utf-8").splitlines()))


def _offered_path(name: str) -> Path:
    return wordlists_dir() / "shipped" / name


def _remember_offered(name: str, entries: set) -> None:
    path = _offered_path(name)
    path.parent.mkdir(exist_ok=True)
    write_text_atomic(path, "\n".join(sorted(entries)) + "\n")


def _add_new_entries(name: str, dst: Path) -> None:
    """Add to the user's list what the shipped template has gained since
    this user last got it. Only ever adds: the user's own entries stay,
    and an entry they deleted was already offered, so it does not come
    back. A list with nothing of ours left in it is the user's own and
    is not touched."""
    from ..engine.wordlist_tidy import tidy_lines
    template = _entries(resources_dir() / name)
    record = _offered_path(name)
    offered = _entries(record if record.exists()
                       else resources_dir() / FIRST_TEMPLATES_DIR / name)
    if record.exists() and template <= offered:
        return
    lines = dst.read_text(encoding="utf-8").splitlines()
    mine = set(tidy_lines(lines))
    new = sorted(template - offered - mine)
    if new and mine & offered:
        # a list saved by the editor is sorted and stays sorted; one
        # edited by hand keeps its order, new entries go to the end
        merged = lines + new
        if lines == tidy_lines(lines):
            merged = tidy_lines(merged)
        write_text_atomic(dst, "\n".join(merged) + "\n")
    # after the list: a crash in between only repeats the step above
    _remember_offered(name, offered | template)


def hf_token_path() -> Path:
    # kept out of settings.json so sharing settings for debugging can
    # never leak the token
    return data_dir() / "hf_token.txt"


def load_hf_token() -> str:
    try:
        return hf_token_path().read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_hf_token(token: str) -> None:
    hf_token_path().write_text(token.strip() + "\n", encoding="utf-8")


def _settings_path() -> Path:
    return data_dir() / "settings.json"


def detect_ui_language() -> str:
    """OS interface language -> our ui_language code. Windows first
    (GetUserDefaultUILanguage is what the installer follows too), then
    the standard locale, so the app and the installer agree."""
    try:
        if sys.platform == "win32":
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if (lang_id & 0x3FF) == 0x19:      # LANG_RUSSIAN
                return "ru"
            return "en"
        import locale
        code = (locale.getlocale()[0] or "")
        return "ru" if code.lower().startswith(("ru", "russian")) else "en"
    except Exception:
        return "en"


def write_text_atomic(path, text: str) -> None:
    """Write via a temp file + os.replace: a crash, a kill or a full
    disk mid-write never leaves a truncated file behind (settings.json
    or a word list cut to 0 bytes silently reset everything)."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    path = _settings_path()
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            settings.update(stored)
    except FileNotFoundError:
        # first run: follow the OS language instead of defaulting to
        # English (the component-setup window is the very first thing
        # a new user sees)
        settings["ui_language"] = detect_ui_language()
    except (ValueError, OSError) as exc:
        # unreadable: keep the evidence instead of silently adopting
        # defaults forever (the next save would have overwritten it)
        settings["ui_language"] = detect_ui_language()
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            path.replace(path.with_name(f"settings.broken-{stamp}.json"))
        except OSError:
            pass
        print(f"settings.json unreadable ({exc}); defaults in use",
              file=sys.stderr)
    return settings


def save_settings(settings: dict) -> None:
    write_text_atomic(_settings_path(),
                      json.dumps(settings, ensure_ascii=False, indent=2))
