"""A link to a site behind Cloudflare's anti-bot check answered with
yt-dlp's command-line advice («install the required impersonation
dependency … --extractor-args "generic:impersonate"»), which nobody can
follow from the app. The real YoutubeDL produces the error here, so a
change of yt-dlp's wording fails this test instead of the user."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from wordmute_app.core import downloader
from wordmute_app.ui.worker import humanize_download_error


@pytest.fixture
def ru():
    from wordmute_app.ui import i18n
    i18n.set_language("ru")
    yield
    i18n.set_language("en")


@pytest.fixture
def challenge_url():
    class Challenge(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403)
            self.send_header("cf-mitigated", "challenge")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Challenge)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/film.html"
    server.shutdown()
    server.server_close()


def test_challenge_is_explained_without_command_line_advice(
        ru, challenge_url):
    with pytest.raises(Exception) as caught:
        downloader.list_formats(challenge_url)
    text = humanize_download_error(str(caught.value), url=challenge_url)
    assert text.startswith("127.0.0.1 защищён от автоматических загрузок")
    assert "«Добавить файлы»" in text
    assert "extractor-args" not in text and "github" not in text


def test_site_name_comes_from_the_link(ru):
    error = ("ERROR: [generic] Got HTTP Error 403 caused by Cloudflare "
             "anti-bot challenge; see  https://github.com/yt-dlp/yt-dlp"
             "#impersonation  for how to install the required impersonation "
             "dependency")
    assert humanize_download_error(
        error, url="https://www.example.com/x#p").startswith("example.com ")
    assert humanize_download_error(error).startswith("этот сайт ")


def test_other_cloudflare_errors_are_left_alone():
    """CloudflareStream is a video host with an extractor of its own."""
    error = "[CloudflareStream] abc: Unable to download: HTTP Error 404"
    assert humanize_download_error(error) == error
