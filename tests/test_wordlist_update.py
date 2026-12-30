"""An update brings new shipped words into the user's own lists and
never costs them a word of theirs (config.ensure_user_wordlists)."""

import pytest

from wordmute_app.core import config

RU = "words_russian.txt"
EN = "words_english.txt"


def _write(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(entries) + "\n", encoding="utf-8")


def _read(path):
    return path.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A tiny program: 0.7.4 shipped «бог, ведьм*, лады», this version
    ships «бог, ведьм*, время, тайна»."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    res = tmp_path / "resources"
    monkeypatch.setattr(config, "resources_dir", lambda: res)

    class App:
        user = tmp_path / "appdata" / "WordMute" / "wordlists" / RU

        @staticmethod
        def ship(*entries):
            _write(res / RU, sorted(entries))

    for name in (RU, EN):
        _write(res / config.FIRST_TEMPLATES_DIR / name,
               ["бог", "ведьм*", "лады"])
        _write(res / name, ["бог", "ведьм*", "время", "тайна"])
    return App


def test_update_adds_our_words_and_keeps_the_users(app):
    _write(app.user, sorted(["бог", "ведьм*", "лады", "пицца",
                             "вечеринка"]))
    config.ensure_user_wordlists()
    assert _read(app.user) == sorted(
        ["бог", "ведьм*", "лады", "пицца", "вечеринка", "время", "тайна"])


def test_words_the_user_deleted_do_not_come_back(app):
    _write(app.user, ["бог", "пицца"])       # «ведьм*», «лады» deleted
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "время", "пицца", "тайна"]
    _write(app.user, ["бог", "пицца", "тайна"])      # now «время» too
    config.ensure_user_wordlists()
    app.ship("бог", "ведьм*", "время", "тайна", "чудо")
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "пицца", "тайна", "чудо"]


def test_a_fresh_install_gets_the_new_list_and_later_words(app):
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "ведьм*", "время", "тайна"]
    _write(app.user, ["бог", "время", "пицца", "тайна"])
    config.ensure_user_wordlists()           # plain restart
    assert _read(app.user) == ["бог", "время", "пицца", "тайна"]
    app.ship("бог", "ведьм*", "время", "тайна", "чудо")
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "время", "пицца", "тайна", "чудо"]


def test_a_word_dropped_from_our_list_stays_with_the_user(app):
    config.ensure_user_wordlists()
    app.ship("бог", "время")
    config.ensure_user_wordlists()
    assert "тайна" in _read(app.user)


def test_a_word_the_user_already_had_is_not_doubled(app):
    _write(app.user, ["бог", "Тайна", "пицца"])
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "Тайна", "пицца", "время"]


def test_a_hand_edited_file_keeps_its_order_and_comments(app):
    mine = ["# мои слова", "пицца", "", "вечеринка", "# из программы",
            "ведьм*", "бог"]
    _write(app.user, mine)
    config.ensure_user_wordlists()
    assert _read(app.user) == mine + ["время", "тайна"]


@pytest.mark.parametrize("mine", [["вечеринка", "пицца"], []])
def test_a_list_with_nothing_of_ours_is_left_alone(app, mine):
    _write(app.user, mine)
    before = app.user.read_bytes()
    for _ in range(2):
        config.ensure_user_wordlists()
        assert app.user.read_bytes() == before


def test_a_file_in_another_encoding_is_left_alone(app):
    app.user.parent.mkdir(parents=True)
    raw = "бог\nпицца\n".encode("cp1251")
    app.user.write_bytes(raw)
    paths = config.ensure_user_wordlists()   # must not stop the app
    assert app.user.read_bytes() == raw and paths["russian"] == app.user
    _write(app.user, ["бог", "пицца"])       # saved properly later on
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "время", "пицца", "тайна"]


def test_a_failed_write_loses_nothing_and_is_retried(app, monkeypatch):
    _write(app.user, ["бог", "пицца"])
    real = config.write_text_atomic

    def full_disk(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(config, "write_text_atomic", full_disk)
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "пицца"]
    monkeypatch.setattr(config, "write_text_atomic", real)
    config.ensure_user_wordlists()
    assert _read(app.user) == ["бог", "время", "пицца", "тайна"]


def test_the_real_lists_reach_a_0_7_4_user(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    res = config.resources_dir()
    for name, count in ((RU, 4559), (EN, 555)):
        first = _read(res / config.FIRST_TEMPLATES_DIR / name)
        assert len(first) == count, "the 0.7.4 lists are frozen"
        _write(config.wordlists_dir() / name,
               sorted(first + ["пицца", "вечеринка"]))
    paths = config.ensure_user_wordlists()
    for path in paths.values():
        mine = _read(path)
        assert {"пицца", "вечеринка"} <= set(mine)
        assert set(_read(res / path.name)) <= set(mine)
        assert mine == sorted(set(mine))
