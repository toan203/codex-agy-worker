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
