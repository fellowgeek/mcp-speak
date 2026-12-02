"""Speech preferences shared by setup and the MCP server."""

import re
import subprocess

# Curated OmniVoice IDs from docs/languages.md in k2-fsa/OmniVoice.
LANGUAGES = {
    "en": "English", "arb": "Arabic (Standard)", "bn": "Bengali",
    "zh": "Chinese (Mandarin)", "nl": "Dutch", "fr": "French",
    "de": "German", "el": "Greek", "he": "Hebrew", "hi": "Hindi",
    "id": "Indonesian", "it": "Italian", "ja": "Japanese", "ko": "Korean",
    "ms": "Malay", "fa": "Persian (Farsi)", "pl": "Polish", "pt": "Portuguese",
    "ru": "Russian", "es": "Spanish", "sv": "Swedish", "ta": "Tamil",
    "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu",
    "vi": "Vietnamese",
}

VERBOSITY = {
    "concise": "Give one short sentence per update, question, or answer.",
    "balanced": "Keep spoken updates and answers to two to four sentences.",
    "talkative": "Speak most user-facing output, including explanations, decisions, and final answers. Break longer replies into natural passages.",
}


def speech_guidance(language, verbosity):
    return (f"Write the message for each speech tool call in {LANGUAGES[language]}. "
            f"{VERBOSITY[verbosity]} Keep raw code, file paths, and logs out of speech.")


def installed_say_voices():
    """Map supported language IDs to a matching voice listed by this Mac."""
    listing = subprocess.run(["say", "-v", "?"], check=True, capture_output=True, text=True)
    voices = {}
    for line in listing.stdout.splitlines():
        match = re.match(r"^(.+?)\s+([a-z]{2,3})[_-]([A-Z]{2}|[0-9]{3})\s+#", line)
        if match:
            voice, language, region = match.groups()
            if language == "zh" and region not in ("CN", "TW", "SG"):
                continue
            if language == "ar":
                language = "arb"
            if language in LANGUAGES:
                voices.setdefault(language, voice.strip())
                if language == "en" and voice.startswith("Samantha") and region == "US":
                    voices[language] = voice.strip()
    return voices
