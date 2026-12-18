"""Checks on episodes.json and the files it names, with the stdlib only.

Run: python3 -I tests/check_metadata.py
"""

import hashlib
import json
import pathlib
import re
import sys
import unittest
from unittest import mock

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
# "DeepSeek V four", and the n0n group read out as "N zero N". A
# model name before "zero-day" or "zero-click" is not one of them.
SPOKEN = re.compile(
    rf"\b{NUMBER}\s+point\s+{NUMBER}\b"
    rf"|\b{MODEL}(?:\s+[A-Z])?[\s-]+{NUMBER}\b"
    r"(?!-(?:day|click)s?\b)"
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
    """Returns entry no, or None once the kit has pruned it.

    The kit drops the oldest episodes first, so an episode older than
    every retained one is pruned, not lost.

    Raises:
        AssertionError: no is in the retained range but is missing or
            appears more than once.
    """
    eps = episodes()
    if not eps or min(e["no"] for e in eps) > no:
        return None
    found = [e for e in eps if e["no"] == no]
    if len(found) != 1:
        raise AssertionError(f"episode {no} appears {len(found)} times")
    return found[0]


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
        if self.e is None:
            self.skipTest("episode 59 has been pruned from the feed")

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


def run_episode59(eps):
    """Runs Episode59CountTest against eps instead of episodes.json."""
    result = unittest.TestResult()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Episode59CountTest)
    with mock.patch.object(sys.modules[__name__], "episodes", return_value=eps):
        suite.run(result)
    return result


class PrunedFeedTest(unittest.TestCase):
    """The episode 59 checks after the kit prunes old episodes."""

    def test_skipped_once_59_is_pruned(self):
        result = run_episode59([{"no": n} for n in range(60, 82)])
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.skipped), 3)

    def test_fails_when_59_is_missing_in_range(self):
        result = run_episode59([{"no": 58}, {"no": 60}])
        self.assertEqual(result.errors, [])
        self.assertEqual(result.skipped, [])
        self.assertEqual(len(result.failures), 3)

    def test_fails_when_59_is_duplicated(self):
        e = {"no": 59, "summary": ""}
        result = run_episode59([{"no": 58}, e, dict(e)])
        self.assertEqual(result.errors, [])
        self.assertEqual(result.skipped, [])
        self.assertEqual(len(result.failures), 3)


class SpokenCompoundTest(unittest.TestCase):
    """SPOKEN leaves ordinary zero-day and zero-click compounds alone."""

    def test_zero_day_and_zero_click_are_not_spoken_versions(self):
        for text in (
            "A Gemini zero-day",
            "a Gemini zero-click flaw",
            "two Grok zero-days",
        ):
            self.assertNotRegex(text, SPOKEN)
        for text in ("Gemini zero", "Gemini three", "GPT six point one"):
            self.assertRegex(text, SPOKEN)


if __name__ == "__main__":
    unittest.main()
