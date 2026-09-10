import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "plugins" / "codex-agy-worker" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.models import (  # noqa: E402
    ModelSelectionError,
    discover_models,
    fallback_candidates,
    probe_capabilities,
    select_model,
)


MODELS = [
    "Gemini 3.5 Flash (High)",
    "Gemini 3.1 Pro (High)",
    "Claude Sonnet 4.6 (Thinking)",
    "Claude Opus 4.6 (Thinking)",
]

NEW_AGY_MODELS_OUTPUT = "\n".join(
    [
        "Fetching available models...",
        "gemini-3.8-flash-high\tGemini 3.8 Flash (High)",
        "gemini-3.8-flash-medium\tGemini 3.8 Flash (Medium)",
        "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)",
        "gemini-3.7-flash-high\tGemini 3.7 Flash (High)",
        "gemini-3.7-flash-medium\tGemini 3.7 Flash (Medium)",
        "gemini-3.7-flash-low\tGemini 3.7 Flash (Low)",
        "gemini-3.6-flash-high\tGemini 3.6 Flash (High)",
        "gemini-3.6-flash-medium\tGemini 3.6 Flash (Medium)",
        "gemini-3.6-flash-low\tGemini 3.6 Flash (Low)",
        "gemini-3.5-flash-high\tGemini 3.5 Flash (High)",
        "gemini-3.5-flash-medium\tGemini 3.5 Flash (Medium)",
        "gemini-3.5-flash-low\tGemini 3.5 Flash (Low)",
        "gemini-3.1-pro-low\tGemini 3.1 Pro (Low)",
        "gemini-3.1-pro-high\tGemini 3.1 Pro (High)",
    ]
)

NEW_AGY_MODELS = [
    "gemini-3.8-flash-high",
    "gemini-3.8-flash-medium",
    "gemini-3.8-flash-low",
    "gemini-3.7-flash-high",
    "gemini-3.7-flash-medium",
    "gemini-3.7-flash-low",
    "gemini-3.6-flash-high",
    "gemini-3.6-flash-medium",
    "gemini-3.6-flash-low",
    "gemini-3.5-flash-high",
    "gemini-3.5-flash-medium",
    "gemini-3.5-flash-low",
    "gemini-3.1-pro-low",
    "gemini-3.1-pro-high",
]


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.fake = Path(__file__).with_name("fake_agy.py")
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)

    def test_discovers_models_from_current_cli_output(self):
        old = os.environ.get("FAKE_AGY_MODELS")
        os.environ["FAKE_AGY_MODELS"] = "\n".join(MODELS)
        try:
            self.assertEqual(discover_models(str(self.fake)), MODELS)
        finally:
            if old is None:
                os.environ.pop("FAKE_AGY_MODELS", None)
            else:
                os.environ["FAKE_AGY_MODELS"] = old

    def test_discovers_model_ids_from_new_cli_table_output(self):
        old = os.environ.get("FAKE_AGY_MODELS")
        os.environ["FAKE_AGY_MODELS"] = NEW_AGY_MODELS_OUTPUT
        try:
            self.assertEqual(discover_models(str(self.fake)), NEW_AGY_MODELS)
        finally:
            if old is None:
                os.environ.pop("FAKE_AGY_MODELS", None)
            else:
                os.environ["FAKE_AGY_MODELS"] = old

    def test_normal_task_prefers_newest_flash_high_model_id(self):
        self.assertEqual(
            select_model(NEW_AGY_MODELS, "normal", None),
            "gemini-3.8-flash-high",
        )

    def test_small_task_prefers_flash_high(self):
        self.assertEqual(select_model(MODELS, "small", None), MODELS[0])

    def test_normal_task_prefers_flash_high(self):
        self.assertEqual(select_model(MODELS, "normal", None), MODELS[0])

    def test_normal_task_accepts_lowercase_high_suffix_on_new_gemini_flash(self):
        for model in ("Gemini 3.6 Flash (high)", "gemini-3.6-flash-high"):
            with self.subTest(model=model):
                self.assertEqual(select_model([model], "normal", None), model)

    def test_complex_task_prefers_opus_thinking(self):
        self.assertEqual(select_model(MODELS, "complex", None), MODELS[3])

    def test_complex_task_accepts_lowercase_high_suffix_on_new_gemini_pro(self):
        models = ["gemini-3.6-pro-high", "gemini-3.6-flash-high"]
        self.assertEqual(select_model(models, "complex", None), models[0])

    def test_complex_task_prefers_new_opus_thinking_id_before_gemini(self):
        models = [
            "gemini-3.8-flash-high",
            "gemini-3.1-pro-high",
            "claude-opus-4-6-thinking",
        ]
        self.assertEqual(
            select_model(models, "complex", None),
            "claude-opus-4-6-thinking",
        )

    def test_complex_task_uses_gemini_pro_high_when_opus_is_not_live(self):
        self.assertEqual(
            select_model(NEW_AGY_MODELS, "complex", None),
            "gemini-3.1-pro-high",
        )

    def test_lowercase_high_suffix_keeps_gemini_fallback_chain(self):
        models = ["Gemini 3.6 Pro (high)", "Gemini 3.6 Flash (high)"]
        self.assertEqual(fallback_candidates(models, models[0]), [models[1]])

    def test_normal_task_does_not_fall_through_to_sonnet_or_pro(self):
        with self.assertRaisesRegex(ModelSelectionError, "No approved"):
            select_model([MODELS[1], MODELS[2]], "normal", None)

    def test_complex_task_never_falls_through_to_sonnet(self):
        with self.assertRaisesRegex(ModelSelectionError, "No approved"):
            select_model([MODELS[2]], "complex", None)

    def test_never_automatically_selects_medium(self):
        with self.assertRaisesRegex(ModelSelectionError, "High or Thinking"):
            select_model(["Gemini 3.5 Flash (Medium)"], "small", None)

    def test_requested_current_model_wins(self):
        self.assertEqual(select_model(MODELS, "normal", MODELS[1]), MODELS[1])

    def test_requested_lowercase_high_model_wins(self):
        model = "gemini-3.1-pro-high"
        self.assertEqual(select_model([model], "normal", model), model)

    def test_sonnet_is_available_only_when_requested(self):
        self.assertNotEqual(select_model(MODELS, "normal", None), MODELS[2])
        self.assertEqual(select_model(MODELS, "normal", MODELS[2]), MODELS[2])
        self.assertEqual(
            select_model(
                [*NEW_AGY_MODELS, "claude-sonnet-4-6"],
                "normal",
                "claude-sonnet-4-6",
            ),
            "claude-sonnet-4-6",
        )

    def test_requested_medium_and_low_models_fail(self):
        for model in (
            "Gemini 3.5 Flash (Medium)",
            "Gemini 3.5 Flash (Low)",
            "Gemini 3.6 Flash (medium)",
            "Gemini 3.6 Flash (low)",
        ):
            with self.subTest(model=model):
                with self.assertRaisesRegex(ModelSelectionError, "Thinking or High"):
                    select_model([model], "normal", model)

    def test_requested_missing_model_fails(self):
        with self.assertRaisesRegex(ModelSelectionError, "unavailable"):
            select_model(MODELS, "normal", "Future Model (High)")

    def test_probe_requires_current_print_contract(self):
        capabilities = probe_capabilities(str(self.fake))
        self.assertEqual(capabilities.version, "1.1.1")
        self.assertTrue(capabilities.has_print)
        self.assertTrue(capabilities.has_print_timeout)
        self.assertTrue(capabilities.has_model)
        self.assertTrue(capabilities.has_mode)
        self.assertTrue(capabilities.has_sandbox)
        self.assertTrue(capabilities.has_effort)

    def test_probe_tolerates_older_cli_without_effort(self):
        old = os.environ.get("FAKE_AGY_NO_EFFORT")
        os.environ["FAKE_AGY_NO_EFFORT"] = "1"
        try:
            capabilities = probe_capabilities(str(self.fake))
        finally:
            if old is None:
                os.environ.pop("FAKE_AGY_NO_EFFORT", None)
            else:
                os.environ["FAKE_AGY_NO_EFFORT"] = old
        self.assertFalse(capabilities.has_effort)

    def test_probe_reads_go_flag_help_from_stderr(self):
        old = os.environ.get("FAKE_AGY_HELP_STREAM")
        os.environ["FAKE_AGY_HELP_STREAM"] = "stderr"
        try:
            capabilities = probe_capabilities(str(self.fake))
        finally:
            if old is None:
                os.environ.pop("FAKE_AGY_HELP_STREAM", None)
            else:
                os.environ["FAKE_AGY_HELP_STREAM"] = old
        self.assertTrue(capabilities.has_print)
        self.assertTrue(capabilities.has_mode)


if __name__ == "__main__":
    unittest.main()
