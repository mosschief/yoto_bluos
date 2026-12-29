#!/usr/bin/env python3
"""Check that Yoto cards can be looked up and played on a BluOS player.

    python3 tools/card_test.py --player 192.168.1.50

Reads card links from cards.txt, plays a few seconds of the first track of
each with its picture, and writes card-test-report.md. The report never contains card links or
audio links, so it is safe to share. Needs Python 3.9+ and nothing else.
"""
import argparse
import json
import sys
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urldefrag, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

CARD_HOSTS = {"yoto.io", "www.yoto.io", "share.yoto.co"}
MAX_VOLUME = 40


class TestError(Exception):
    """A problem worth showing to the user. Must never contain a card link."""


# --- Yoto ---------------------------------------------------------------

class _NextData(HTMLParser):
    """Collects the JSON that the card's web page embeds."""

    def __init__(self):
        super().__init__()
        self.inside = False
        self.text = ""

    def handle_starttag(self, tag, attrs):
        self.inside = tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__"

    def handle_endtag(self, tag):
        self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.text += data


def check_link(link):
    try:
        parts = urlsplit(link)
        ok = parts.scheme in ("http", "https") and parts.hostname in CARD_HOSTS
    except ValueError:
        ok = False
    if not ok:
        raise TestError("not a Yoto card link (expected https://yoto.io/...)")
    return parts._replace(scheme="https").geturl()


def fetch_page(link):
    request = Request(check_link(link), headers={"User-Agent": "card-test/1.0"})
    try:
        with urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", "replace")
    except HTTPError as error:
        raise TestError(f"Yoto's card page returned HTTP {error.code}") from None
    except (URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise TestError(f"could not reach Yoto ({type(reason).__name__})") from None


def icon(item):
    """The 16x16 pixel picture that a Yoto shows for a chapter or track."""
    return (item.get("display") or {}).get("icon16x16")


def is_web_link(link):
    return isinstance(link, str) and link.startswith(("http://", "https://"))


def pick_picture(*links):
    """The first usable picture: the pixel icon if there is one, else the cover."""
    return next((link for link in links if is_web_link(link)), None)


def parse_card(html):
    """Return {"title", "tracks": [{"title", "type", "format", "url", "picture"}]}."""
    parser = _NextData()
    parser.feed(html)
    if not parser.text:
        raise TestError("the card page has no card data in it")
    try:
        card = json.loads(parser.text)["props"]["pageProps"]["card"]
    except (ValueError, KeyError, TypeError):
        raise TestError("the card page is not in the expected format") from None
    if not isinstance(card, dict):
        raise TestError("the card page does not reveal this card's content; "
                        "it probably needs a Yoto login")
    cover = (((card.get("metadata") or {}).get("cover") or {}).get("imageL")
             or ((card.get("content") or {}).get("cover") or {}).get("imageL"))
    tracks = []
    for chapter in (card.get("content") or {}).get("chapters") or []:
        for track in chapter.get("tracks") or []:
            tracks.append({
                "title": track.get("title") or chapter.get("title") or "Untitled",
                "type": track.get("type") or "unknown",
                "format": track.get("format") or "unknown",
                "url": urldefrag(track.get("trackUrl") or "")[0],
                "picture": pick_picture(icon(track), icon(chapter), cover),
            })
    if not tracks:
        raise TestError("the card lists no tracks")
    return {"title": card.get("title") or "Untitled", "tracks": tracks}


# --- BluOS --------------------------------------------------------------

class Player:
    def __init__(self, host, port=11000):
        self.base = f"http://{host}:{port}"
        self.opener = build_opener(ProxyHandler({}))  # always direct, on the LAN

    def get(self, path):
        try:
            with self.opener.open(self.base + path, timeout=15) as response:
                return ET.fromstring(response.read())
        except HTTPError as error:
            raise TestError(f"the player refused the request (HTTP {error.code})") from None
        except ET.ParseError:
            raise TestError("the player sent a reply that could not be read") from None
        except (URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise TestError(f"could not reach the player ({type(reason).__name__})") from None

    def name(self):
        info = self.get("/SyncStatus")
        return f"{info.get('name', 'unnamed')} ({info.get('modelName', 'unknown model')})"

    def status(self):
        status = self.get("/Status")

        def number(tag):
            try:
                return int(float(status.findtext(tag) or ""))
            except ValueError:
                return None
        return {"state": status.findtext("state") or "unknown",
                "secs": number("secs"), "volume": number("volume"),
                "format": status.findtext("streamFormat") or "unknown"}

    def set_volume(self, level):
        self.get(f"/Volume?level={int(level)}")

    def pause(self):
        self.get("/Pause")

    def play(self, url, title=None, picture=None):
        # title1 and image are not in the official API document. They were found
        # to work on a NAD C700: github.com/aunefyren/bluesound_alt/issues/26
        path = "/Play?url=" + quote(url, safe="")
        if title:
            path += "&title1=" + quote(title, safe="")
        if picture:
            path += "&image=" + quote(picture, safe="")
        self.get(path)


def play_sample(player, track, seconds, sleep=time.sleep):
    """Play a track, then pause. True only if the playback clock moved."""
    player.pause()
    player.play(track["url"], track["title"], track["picture"])
    first = None
    waited = 0
    moved_for = 0
    try:
        while waited < seconds + 15 and moved_for < seconds:
            sleep(1)
            waited += 1
            status = player.status()
            if status["state"] in ("play", "stream") and status["secs"] is not None:
                if first is None:
                    first = status["secs"]
                moved_for = status["secs"] - first
        return moved_for > 0, player.status()
    finally:
        player.pause()


# --- Test run -----------------------------------------------------------

def read_cards(path):
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        raise TestError(f"{path} not found. Copy cards.example.txt to cards.txt "
                        "and add your card links") from None
    cards = []
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, link = line.rpartition("|")
        cards.append((name.strip() if separator and name.strip() else f"Card on line {number}",
                      link.strip()))
    if not cards:
        raise TestError(f"{path} has no cards in it")
    return cards


def test_card(link, player, seconds, ask):
    result = {"title": "", "tracks": "", "lookup": "", "player": "not tried", "heard": "not tried",
              "picture": "not tried"}
    try:
        card = parse_card(fetch_page(link))
    except TestError as error:
        result["lookup"] = f"FAILED: {error}"
        return result
    tracks = card["tracks"]
    kinds = sorted({f"{t['type']}/{t['format']}" for t in tracks})
    result["title"] = card["title"]
    result["tracks"] = f"{len(tracks)} ({', '.join(kinds)})"
    playable = [t for t in tracks if is_web_link(t["url"])]
    result["lookup"] = f"{len(playable)} of {len(tracks)} tracks have audio links"
    if not playable or player is None:
        return result
    try:
        moved, status = play_sample(player, playable[0], seconds)
        result["player"] = (f"{'playing' if moved else 'NOT PLAYING'} "
                            f"(state {status['state']}, {status['format']})")
        result["heard"] = ask("Did you hear the right card? [y/n]", YES_NO)
        if playable[0]["picture"]:
            result["picture"] = ask(
                "Did its picture show on the amp? [y = yes, b = yes but blurry or tiny, n = no]",
                {**YES_NO, "b": "blurry or tiny"})
        else:
            result["picture"] = "card has none"
    except TestError as error:
        result["player"] = f"FAILED: {error}"
    return result


YES_NO = {"y": "yes", "yes": "yes", "n": "NO", "no": "NO"}


def ask_user(question, answers):
    try:
        return answers.get(input(f"  {question} ").strip().lower(), "not answered")
    except EOFError:
        return "not answered"


def write_report(path, player_name, rows):
    def cell(value):
        return " ".join(str(value).split()).replace("|", "/")
    lines = ["# Card test report", "", f"Player: {player_name}", "",
             "| Card | Title | Tracks | Lookup | Player | Heard | Picture |",
             "|---|---|---|---|---|---|---|"]
    for name, row in rows:
        lines.append("| " + " | ".join(cell(v) for v in (
            name, row["title"], row["tracks"], row["lookup"], row["player"], row["heard"],
            row["picture"])) + " |")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def volume(value):
    level = int(value)
    if not 1 <= level <= MAX_VOLUME:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_VOLUME}")
    return level


def main(argv=None):
    parser = argparse.ArgumentParser(description="Test Yoto cards on a BluOS player.")
    parser.add_argument("--player", help="the player's IP address; leave out to only look cards up")
    parser.add_argument("--cards", default="cards.txt")
    parser.add_argument("--volume", type=volume, default=15, help=f"1 to {MAX_VOLUME}, default 15")
    parser.add_argument("--seconds", type=int, default=10, help="how long to play each card")
    parser.add_argument("--report", default="card-test-report.md")
    args = parser.parse_args(argv)

    player = original_volume = None
    player_name = "not tested"
    rows = []
    try:
        cards = read_cards(args.cards)
        if args.player:
            player = Player(args.player)
            player_name = player.name()
            print(f"Found {player_name}")
            original_volume = player.status()["volume"]
            if original_volume is None or original_volume < 0:
                original_volume = None
                print("This player reports a fixed volume, so --volume may have no effect.")
            player.set_volume(args.volume)
        for name, link in cards:
            print(f"\n{name}")
            row = test_card(link, player, args.seconds, ask_user)
            rows.append((name, row))
            for key in ("title", "tracks", "lookup", "player"):
                if row[key]:
                    print(f"  {key}: {row[key]}")
    except TestError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if player and original_volume is not None:
            try:
                player.set_volume(original_volume)
            except TestError:
                print("Could not restore the original volume.", file=sys.stderr)
        if rows:
            write_report(args.report, player_name, rows)
            print(f"\nWrote {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
