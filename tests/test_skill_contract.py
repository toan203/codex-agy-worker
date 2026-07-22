import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugins" / "codex-agy-worker" / "skills" / "agy-worker" / "SKILL.md"


class SkillContractTests(unittest.TestCase):
    def test_skill_covers_supervised_worker_contract(self):
        text = SKILL.read_text(encoding="utf-8")
        frontmatter = text.split("---", 2)[1]
        for trigger in ("agy", "review", "implementation", "direct", "isolated"):
            self.assertIn(trigger, frontmatter.lower())
        required_phrases = (
            "agy models",
            "High or Thinking",
            "case-insensitively",
            "pre-existing changes",
            "review the complete diff",
            "independent verification",
            "fast-forward",
            "cleanup",
            "--dangerously-skip-permissions",
            "Gemini Flash High",
            "Opus Thinking",
            "Sonnet is explicit-only",
            "Medium and Low",
            "recorded target branch",
            "canonical fingerprint",
            "nested Git repository",
            "at most three",
            "main AGY",
            "user opt-in",
            "trusted local AGY execution",
            "--require-agy-permissions",
            "--agy-sandbox",
            "nonempty Codex reason",
            "/teamwork",
            "Gemini High",
            "headless permission",
            "Read repository source code",
            "Internet",
            "MCP tools",
            "external source code",
            "agy_permissions_mode",
            "trusted_local",
            "strict_prompts",
            "does not fall back",
            "proxy environment variables",
        )
        for phrase in required_phrases:
            self.assertIn(phrase, text)
        self.assertLess(len(text.splitlines()), 500)

    def test_skill_has_no_static_model_names(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"Claude (Sonnet|Opus) [0-9]", text))
        self.assertIsNone(re.search(r"Gemini [0-9]", text))


if __name__ == "__main__":
    unittest.main()
