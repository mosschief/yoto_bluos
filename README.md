# yoto_bluos

Put a Yoto card in a 3D printed reader and hear it on a BluOS amp (NAD M10).

## Plan

1. **Prove the cards work.** Look up real cards and play them on the M10. *(in progress)*
2. **Player service on Unraid.** Capped volume, all tracks in order; Home Assistant passes the taps.
3. **Reader.** ESP32 and PN532 running ESPHome.
4. **3D printed box.** A Yoto-style slot that holds the card over the reader.

Putting a card in starts it from the beginning. Taking it out stops it.
The M10's screen shows the picture that the Yoto would show.

## Step 1: test your cards

You need a phone that reads NFC, and a computer with Python 3.9 or newer on the
same network as the M10.

1. Clone this repo, then copy `cards.example.txt` to `cards.txt`.
2. Read each card with an NFC app that shows the tag's contents, such as NFC Tools.
   Copy the **whole** `https://yoto.io/...` link, including everything after the `?`.
3. Add one line per card to `cards.txt`: `a name | the link`. Try to include one of
   each type you own: store-bought, Make Your Own, Yoto Original, and radio or podcast.
4. Find the M10's IP address in the BluOS app or on your router.
5. From the repo folder, run this with your M10's address:

   ```
   python3 tools/card_test.py --player 192.168.1.50
   ```

Watch the M10's screen while it runs: the script sends each card's picture and asks
whether you saw it. Yoto pictures are only 16x16 pixels, so they may look blurry for
now. The player service in step 2 can enlarge them.

This interrupts whatever the M10 is playing. Each card plays for about 10 seconds
at volume 15 of 100 (change it with `--volume`), and the old volume is restored at the end.

The results go in `card-test-report.md`, which has no card links or audio links in it.

**Keep `cards.txt` private.** Each link contains that card's access key. Git ignores the file.

The lookup reads the public web page behind each card. Yoto doesn't document that
page, so it could change without notice.

## Tests

```
python3 -m unittest discover tests
```
