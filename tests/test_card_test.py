import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import card_test  # noqa: E402

AUDIO = "https://audio.example/a b.mp3?Signature=SECRET%2B1&Expires=9"
ICON = "https://media.example/icon?id=1&x=2"
LINK = "https://yoto.io/abcde?key=TOKEN"


def page(card):
    data = json.dumps({"props": {"pageProps": {"card": card}}})
    return f'<html><script>var x=1</script><script id="__NEXT_DATA__">{data}</script></html>'


CARD = {"title": "Bear | Story", "content": {"chapters": [
    {"title": "One", "tracks": [{"title": "T1", "type": "audio", "format": "mp3",
                                 "trackUrl": AUDIO + "#sha256=x",
                                 "display": {"icon16x16": ICON}}]},
    {"title": "Two", "tracks": [{"type": "stream", "format": "mp3"}]}]}}


TRACK = {"url": AUDIO, "title": "T & 1", "picture": ICON}


class FakeBluOS(BaseHTTPRequestHandler):
    def do_GET(self):
        s = self.server
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        s.calls.append((parts.path, query))
        if parts.path == "/Play":
            s.state = "stream"
        if parts.path == "/Pause":
            s.state = "pause"
        if parts.path == "/Volume":
            s.volume = int(query["level"][0])
        if s.state == "stream" and not s.stuck:
            s.secs += 1
        body = (f'<SyncStatus name="Den" modelName="M10"/>' if parts.path == "/SyncStatus" else
                f"<status><state>{s.state}</state><secs>{s.secs}</secs>"
                f"<volume>{s.volume}</volume><streamFormat>MP3</streamFormat></status>")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


class CardTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), FakeBluOS)
        self.server.calls, self.server.state = [], "pause"
        self.server.secs, self.server.volume, self.server.stuck = 0, 33, False
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.player = card_test.Player("127.0.0.1", self.server.server_port)

    def test_parse(self):
        card = card_test.parse_card(page(CARD))
        self.assertEqual([t["url"] for t in card["tracks"]], [AUDIO, ""])
        self.assertEqual([t["picture"] for t in card["tracks"]], [ICON, None])

    def test_picture_falls_back_to_cover(self):
        self.assertEqual(card_test.pick_picture(None, "yoto:#abc", ICON), ICON)

    def test_hidden_card_and_bad_pages(self):
        for html in (page(None), page({"title": "x"}), "<html></html>"):
            with self.assertRaises(card_test.TestError):
                card_test.parse_card(html)

    def test_only_yoto_links(self):
        self.assertTrue(card_test.check_link("http://yoto.io/a?b=c").startswith("https://"))
        for bad in ("https://yoto.io.evil.example/a", "file:///etc/passwd", "nonsense"):
            with self.assertRaises(card_test.TestError):
                card_test.check_link(bad)

    def test_signed_link_reaches_player_intact(self):
        moved, _ = card_test.play_sample(self.player, TRACK, 2, sleep=lambda s: None)
        self.assertTrue(moved)
        plays = [q for path, q in self.server.calls if path == "/Play"]
        self.assertEqual(plays, [{"url": [AUDIO], "title1": ["T & 1"], "image": [ICON]}])
        self.assertEqual(self.server.state, "pause")

    def test_stuck_player_is_not_success(self):
        self.server.stuck = True
        moved, _ = card_test.play_sample(self.player, TRACK, 2, sleep=lambda s: None)
        self.assertFalse(moved)

    def test_whole_run(self):
        with tempfile.TemporaryDirectory() as folder:
            cards, report = Path(folder, "cards.txt"), Path(folder, "report.md")
            cards.write_text(f"# note\nBear | {LINK}\n{LINK}\n")
            with mock.patch.object(card_test, "fetch_page", side_effect=[page(CARD), page(None)]), \
                    mock.patch.object(card_test, "Player", return_value=self.player), \
                    mock.patch.object(card_test.time, "sleep"), \
                    mock.patch.object(card_test.play_sample, "__defaults__", (lambda s: None,)), \
                    mock.patch("builtins.input", return_value="y"), mock.patch("builtins.print"):
                code = card_test.main(["--player", "x", "--cards", str(cards), "--report", str(report)])
            text = report.read_text()
        self.assertEqual(code, 0)
        self.assertIn("1 of 2 tracks", text)
        self.assertIn("| yes | yes |", text)
        self.assertIn("needs a Yoto login", text)
        for secret in ("TOKEN", "SECRET", "yoto.io"):
            self.assertNotIn(secret, text)
        volumes = [q["level"] for path, q in self.server.calls if path == "/Volume"]
        self.assertEqual(volumes, [["15"], ["33"]])


if __name__ == "__main__":
    unittest.main()
