"""Match embedded ID3v2.3 track titles to the seven revised feed entries."""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TrackTitleTest(unittest.TestCase):
    def test_revised_track_titles_match_the_feed(self):
        entries = json.loads((ROOT / "episodes.json").read_text("utf-8"))
        for entry in entries:
            if entry["no"] not in {7, 8, 10, 12, 18, 19, 57}:
                continue
            with (
                self.subTest(episode=entry["no"]),
                (ROOT / entry["file"]).open("rb") as track,
            ):
                # These seven ID3v2.3 tags start with a Latin-1 TIT2.
                header = track.read(20)
                self.assertEqual(header[:4], b"ID3\x03")
                self.assertEqual(header[10:14], b"TIT2")
                length = int.from_bytes(header[14:18], "big")
                self.assertLessEqual(length, 1024)
                title = track.read(length)
                self.assertEqual(title[:1], b"\x00")
                text = title[1:].rstrip(b"\x00").decode("latin-1")
                self.assertEqual(text, entry["title"])


if __name__ == "__main__":
    unittest.main()
