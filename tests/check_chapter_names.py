"""Check the written chapter names in the seven revised episodes (#36)."""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXPECTED = {
    7: {"Plugin4Shell and the pin that was never checked"},
    8: {"Plugin4Shell, still no identifier"},
    10: {"Hacktron turns Opus 5 on OpenAI"},
    12: {"What the Opus 5.5 card says"},
    18: {
        "Sonnet 5.5 reaches a real company's database",
        "The AI Security Institute measures GPT-6 Astra "
        "attacking supply chains",
    },
    19: {"OpenAI shelves GPT-6.1 Astra", "Anthropic on GLM-5.3"},
    57: {"Mythos 5.2 and the sandbox"},
}


class ChapterNamesTest(unittest.TestCase):
    def test_written_titles_in_published_chapters(self):
        entries = json.loads((ROOT / "episodes.json").read_text("utf-8"))
        for entry in entries:
            number = entry["no"]
            if number not in EXPECTED:
                continue
            with self.subTest(episode=number):
                path = ROOT / entry["chapters"]
                data = json.loads(path.read_text("utf-8"))
                titles = {chapter["title"] for chapter in data["chapters"]}
                self.assertFalse(EXPECTED[number] - titles)


if __name__ == "__main__":
    unittest.main()
