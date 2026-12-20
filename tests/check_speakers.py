"""Check the show's speaker map and the opening exchange reported in #13."""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SpeakerTests(unittest.TestCase):
    def test_host_map(self):
        show = json.loads((ROOT / "show.json").read_text(encoding="utf-8"))
        self.assertEqual(
            show.get("hosts"), {"bm_daniel": "Daniel", "af_heart": "Harper"}
        )

    def test_backdoored_agents_opening(self):
        pages = list((ROOT / "audio").glob("ep062*.transcript.html"))
        if not pages:
            self.skipTest("Episode 62 has left the feed")
        for page in pages:
            transcript = page.read_text(encoding="utf-8")
            captions = page.with_suffix("").with_suffix(".vtt")
            vtt = captions.read_text(encoding="utf-8")
            for host, words in (
                ("Daniel", "This is the fifteenth of November"),
                ("Harper", "And alongside that"),
            ):
                self.assertIn(f"<cite>{host}:</cite>\n<p>{words}", transcript)
                self.assertIn(f"<v {host}>{words}", vtt)


if __name__ == "__main__":
    unittest.main()
