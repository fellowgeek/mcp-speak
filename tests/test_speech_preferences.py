import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speech_preferences import installed_say_voices, speech_guidance


class TestSpeechPreferences(unittest.TestCase):
    def test_say_inventory(self):
        listing = """Sinji    zh_HK # Cantonese
Tingting    zh_CN # Mandarin
Samantha (English (US))    en_US # English
Majed    ar_001 # Arabic"""
        with patch("subprocess.run") as run:
            run.return_value.stdout = listing
            self.assertEqual(installed_say_voices(), {
                "zh": "Tingting", "en": "Samantha (English (US))", "arb": "Majed",
            })

    def test_setup_config_prompt_and_tool_descriptions_agree(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for filename in ("setup.py", "speech_preferences.py", "speak_server.py"):
                shutil.copy(root / filename, work)
            shutil.copytree(root / "personas", work / "personas")
            config_path = work / "config.json"
            config_path.write_text('{"fallback_to_say": false}')
            for language, mode, flags in (
                ("en", "balanced", []),
                ("fa", "talkative", ["--language", "fa", "--verbosity", "talkative"]),
                ("zh", "concise", ["--language", "zh", "--verbosity", "concise"]),
            ):
                with self.subTest(language=language, mode=mode):
                    subprocess.run([sys.executable, "setup.py", "--non-interactive", "--no-config-edit",
                                    "--target", "agent.md", *flags], cwd=work, capture_output=True, check=True)
                    config = json.loads(config_path.read_text())
                    self.assertEqual((config["language"], config["verbosity"]), (language, mode))
                    self.assertFalse(config["fallback_to_say"])
                    guidance = speech_guidance(language, mode)
                    self.assertIn(guidance, (work / "agent.md").read_text())
                    descriptions = subprocess.check_output([sys.executable, "-c",
                        "import asyncio, speak_server as s; "
                        "print(*[t.description for t in asyncio.run(s.mcp.list_tools())], sep='\\n')"],
                        cwd=work, text=True)
                    self.assertEqual(descriptions.count(guidance), 2)
