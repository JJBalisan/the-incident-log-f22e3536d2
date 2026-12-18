"""Further metadata checks from the #15/#19 review, with the stdlib only.

Run: python3 -I tests/check_written_names.py
"""

import json
import pathlib
import re
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent

WORDS = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "eleven", "twelve",
)  # fmt: skip

# A name written with a digit inside it, such as "Plugin4Shell".
DIGIT_NAME = re.compile(r"\b([A-Za-z]+)(\d{1,2})([A-Za-z]+)\b")
# A re-rendered episode's GUID ends in r1, r2, ... (kit README).
RERENDER_GUID = re.compile(r"-ep\d{3}r\d+$")
CORRECTED = re.compile(r"\bCorrected \d{1,2} [A-Z][a-z]+ \d{4}: \S")


def episodes():
    return json.loads((ROOT / "episodes.json").read_text(encoding="utf-8"))


def spoken_variants(texts):
    """Returns a regex for the spoken forms of digit names in texts."""
    forms = set()
    for text in texts:
        for head, num, tail in DIGIT_NAME.findall(text):
            if int(num) < len(WORDS):
                word = WORDS[int(num)]
                forms.add(rf"{head}[\s-]+{word}[\s-]*{tail}")
    if not forms:
        return re.compile(r"(?!)")  # matches nothing
    return re.compile(r"\b(?:" + "|".join(sorted(forms)) + r")\b", re.I)


class WrittenNameTest(unittest.TestCase):
    """#15: a name the feed writes with a digit is never spelled out."""

    def test_no_spoken_form_of_a_written_name(self):
        eps = episodes()
        texts = [e[k] for e in eps for k in ("title", "summary")]
        spoken = spoken_variants(texts)
        hits = [
            (e["no"], k, m.group(0))
            for e in eps
            for k in ("title", "summary")
            for m in spoken.finditer(e[k])
        ]
        self.assertEqual(hits, [])

    def test_variants_catch_the_spoken_form(self):
        spoken = spoken_variants(["a Plugin4Shell update"])
        self.assertRegex("Plugin Four Shell", spoken)
        self.assertNotRegex("Plugin4Shell", spoken)


class CorrectionNoteTest(unittest.TestCase):
    """#19: a re-rendered episode says in its summary what changed."""

    def test_every_rerender_has_a_correction_note(self):
        missing = [
            e["no"]
            for e in episodes()
            if RERENDER_GUID.search(e.get("guid", ""))
            and not CORRECTED.search(e["summary"])
        ]
        self.assertEqual(missing, [])


class PrunedVocabularyTest(unittest.TestCase):
    """spoken_variants() when no digit names are left in the feed."""

    def test_no_digit_names_matches_nothing(self):
        spoken = spoken_variants(["no names with digits here"])
        self.assertEqual(spoken.findall("Plugin Four Shell and more"), [])

    def test_feed_pruned_to_episodes_49_on_passes(self):
        kept = [e for e in episodes() if e["no"] >= 49]
        result = unittest.TestResult()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(
            WrittenNameTest
        )
        with mock.patch.object(
            sys.modules[__name__], "episodes", return_value=kept
        ):
            suite.run(result)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])


if __name__ == "__main__":
    unittest.main()
