"""Checks on episodes.json and the files it names, with the stdlib only.

Run: python3 -I tests/check_metadata.py
"""

import hashlib
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The shared kit music used by episodes 1-49 (podcast-kit's
# build_feed.MUSIC_CREDIT, stripped), which carries the CC BY 4.0
# attribution the outro's licence requires (#10).
KIT_CREDIT = (
    "Music: intro and interludes from “Dans la tentative d’accomplir"
    " quelque chose” by Frederic Lardon feat. Laura Palmée (CC0)."
    " Outro: “Crap Transition” by Jesse Spillane, "
    "https://freemusicarchive.org/music/Jesse_Spillane/Art_of_Presentation/"
    "Jesse_Spillane_-_Art_of_Presentation_-_04_Crap_Transition/"
    " licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/);"
    " trimmed, faded and mixed with narration."
)

NUMBER = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven"
    r"|twelve)"
)
MODEL = (
    r"(?:Opus|Sonnet|Haiku|Fable|GPT|GLM|Qwen|Gemini|Llama|Grok|Kimi"
    r"|DeepSeek|MiniMax|Mistral)"
)
# Spoken spellings the TTS scripts use, which titles and summaries
# should give in written form (#15): "five point five", "GPT six",
# "DeepSeek V four", and the n0n group read out as "N zero N".
SPOKEN = re.compile(
    rf"\b{NUMBER}\s+point\s+{NUMBER}\b"
    rf"|\b{MODEL}(?:\s+[A-Z])?[\s-]+{NUMBER}\b"
    r"|\bN zero N\b",
    re.IGNORECASE,
)

# The published ep059.mp3 (12 Nov 2026), which said "ten" (#19).
EP59_FIRST_RENDER_SHA256 = (
    "bbd24187af77b10478b5443e30ed9e9766296f2827f3f9f26035d68cd1af6d05"
)


def episodes():
    return json.loads((ROOT / "episodes.json").read_text(encoding="utf-8"))


def episode(no):
    (e,) = [e for e in episodes() if e["no"] == no]
    return e


class MusicCreditTest(unittest.TestCase):
    """#10: every music credit is stored in this repo."""

    def test_every_music_episode_stores_its_credit(self):
        missing = [
            e["no"]
            for e in episodes()
            if e.get("music") and not e.get("music_credit")
        ]
        self.assertEqual(missing, [])

    def test_episodes_1_to_49_keep_the_kit_credit(self):
        wrong = [
            e["no"]
            for e in episodes()
            if e["no"] <= 49 and e.get("music_credit") != KIT_CREDIT
        ]
        self.assertEqual(wrong, [])


class WrittenSpellingTest(unittest.TestCase):
    """#15: titles and summaries use written, not spoken, spellings."""

    def test_no_spoken_spellings(self):
        hits = [
            (e["no"], key, m.group(0))
            for e in episodes()
            for key in ("title", "summary")
            for m in SPOKEN.finditer(e[key])
        ]
        self.assertEqual(hits, [])

    def test_pattern_catches_known_spoken_forms(self):
        for text in (
            "Sonnet five point five",
            "GLM five point three",
            "GPT six point one Astra",
            "Claude Opus five",
            "DeepSeek V four Flash",
            "the N zero N group",
        ):
            self.assertRegex(text, SPOKEN)
        for text in ("Sonnet 5.5", "GLM-5.3", "two Zammad zero-days"):
            self.assertNotRegex(text, SPOKEN)


class Episode59CountTest(unittest.TestCase):
    """#19: episode 59 gives the nine confirmed cases it lists."""

    def setUp(self):
        self.e = episode(59)

    def test_summary_says_nine(self):
        summary = self.e["summary"]
        self.assertNotRegex(summary, r"\b(10|ten) organisations\b")
        self.assertIn("access confirmed at nine organisations", summary)

    def test_transcripts_say_nine(self):
        for key in ("transcript", "vtt"):
            text = (ROOT / self.e[key]).read_text(encoding="utf-8")
            text = " ".join(text.split())
            self.assertFalse("got in at ten of them" in text, key)
            self.assertTrue("got in at nine of them" in text, key)

    def test_audio_is_a_new_render_under_a_new_name_and_guid(self):
        # A re-render never replaces the audio behind an existing file
        # name and GUID (podcast-kit README), so apps fetch it afresh.
        self.assertNotEqual(self.e["file"], "audio/ep059.mp3")
        self.assertNotIn(
            self.e.get("guid", "the-incident-log-ep059"),
            ("the-incident-log-ep059",),
        )
        mp3 = (ROOT / self.e["file"]).read_bytes()
        self.assertEqual(len(mp3), self.e["bytes"])
        self.assertNotEqual(
            hashlib.sha256(mp3).hexdigest(), EP59_FIRST_RENDER_SHA256
        )


if __name__ == "__main__":
    unittest.main()
