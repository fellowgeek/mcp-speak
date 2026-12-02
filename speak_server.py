# /// script
# dependencies = [
#   "mcp",
#   "torch",
#   "torchaudio",
#   "omnivoice",
#   "soundfile",
# ]
# ///

import os
import sys
import re
import json
import queue
import tempfile
import threading
import subprocess
from concurrent.futures import Future
from pathlib import Path
from typing import Optional, Dict, Any, List

from mcp.server.fastmcp import FastMCP

from speech_preferences import LANGUAGES, VERBOSITY, installed_say_voices, speech_guidance

SCRIPT_DIR = Path(__file__).parent.resolve()
CONFIG_FILE = SCRIPT_DIR / "config.json"
MEETING_FILE = Path.home() / ".in-meeting"


def is_in_meeting(meeting_file: Optional[Path] = None) -> bool:
    """
    Check if the user is currently in a meeting by inspecting ~/.in-meeting.
    Returns True if the file exists and contains 'active' (case-insensitive, trimmed).
    Returns False if the file does not exist, contains 'inactive', or any other state.
    """
    target = meeting_file if meeting_file is not None else Path(
        os.environ.get("MCP_SPEAK_MEETING_FILE", str(MEETING_FILE))
    )
    if not target.exists():
        return False
    try:
        content = target.read_text(encoding="utf-8").strip().lower()
        return content == "active"
    except Exception as e:
        print(f"[mcp-speak] Warning: Failed to read {target}: {e}", file=sys.stderr)
        return False


def split_into_chunks(text: str, min_chars: int = 60, max_chars: int = 240) -> List[str]:
    """
    Split text into natural sentence chunks with abbreviation and boundary awareness.
    Merges fragments below min_chars to maintain prosodic naturalness, and splits
    long clauses exceeding max_chars to minimize synthesis latency.
    """
    if not text or not text.strip():
        return []
    text = text.strip()
    if len(text) <= min_chars:
        return [text]

    # Protect abbreviations and decimal numbers from premature splitting
    placeholder = "\uE000"

    def mask_match(m):
        return m.group(0).replace(".", placeholder)

    abbrev_pattern = re.compile(
        r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|vs|etc|e\.g|i\.e|St|approx|Jan|Feb|Mar|Apr|Aug|Sept|Oct|Nov|Dec|No|al)\.",
        re.IGNORECASE,
    )
    masked = abbrev_pattern.sub(mask_match, text)
    masked = re.sub(r"(\d+)\.(\d+)", rf"\1{placeholder}\2", masked)
    masked = re.sub(r"\b([A-Z])\.", rf"\1{placeholder}", masked)

    # Split into raw sentences on punctuation or newlines
    raw_sentences = re.split(r'(?<=[.!?؟।])\s+|(?<=[.!?؟।]["\'”’\)\]])\s+|(?<=[。！？])\s*|\n+', masked)
    raw_sentences = [s.replace(placeholder, ".").strip() for s in raw_sentences if s.strip()]

    # If any single sentence exceeds max_chars, split on clause boundaries
    expanded = []
    for s in raw_sentences:
        if len(s) <= max_chars:
            expanded.append(s)
        else:
            clauses = re.split(r'(?<=[;,:\u2014])\s+|(?<=--)\s+', s)
            curr = ""
            for c in clauses:
                c = c.strip()
                if not c:
                    continue
                if not curr:
                    curr = c
                elif len(curr) + 1 + len(c) <= max_chars:
                    curr += " " + c
                else:
                    expanded.append(curr)
                    curr = c
            if curr:
                if len(curr) > max_chars:
                    words = curr.split()
                    w_curr = ""
                    for w in words:
                        if not w_curr:
                            w_curr = w
                        elif len(w_curr) + 1 + len(w) <= max_chars:
                            w_curr += " " + w
                        else:
                            expanded.append(w_curr)
                            w_curr = w
                    if w_curr:
                        expanded.append(w_curr)
                else:
                    expanded.append(curr)

    # Group sentences into chunks based on min_chars
    chunks = []
    curr = ""
    for s in expanded:
        if not curr:
            curr = s
        elif len(curr) < min_chars:
            if len(curr) + 1 + len(s) <= max_chars:
                curr += " " + s
            else:
                chunks.append(curr)
                curr = s
        else:
            chunks.append(curr)
            curr = s

    if curr:
        if chunks and len(curr) < (min_chars // 3) and (len(chunks[-1]) + 1 + len(curr) <= max_chars):
            chunks[-1] += " " + curr
        else:
            chunks.append(curr)

    return chunks


DEFAULT_CONFIG: Dict[str, Any] = {
    "engine": "omnivoice",
    "language": "en",
    "verbosity": "balanced",
    "persona": "agent_smith",
    "device": "auto",
    "voices_dir": "voices",
    "fallback_to_say": True,
    "chunk_streaming": True,
    "min_chunk_chars": 60,
    "max_chunk_chars": 240,
    "voice_designs": {
        "agent_smith": {
            "instruct": "male, middle-aged, low pitch, american accent",
            "speed": 1.0,
        },
        "tech_priest": {
            "instruct": "male, elderly, very low pitch, british accent",
            "speed": 0.95,
        },
        "sarcastic_senior": {
            "instruct": "male, middle-aged, low pitch, american accent",
            "speed": 1.0,
        },
        "over_eager_intern": {
            "instruct": "female, young adult, high pitch, american accent",
            "speed": 1.1,
        },
        "existential_emo": {
            "instruct": "male, teenager, low pitch, american accent",
            "speed": 0.8,
        },
        "pun_master": {
            "instruct": "male, middle-aged, moderate pitch, american accent",
            "speed": 1.05,
        },
        "poet": {
            "instruct": "male, middle-aged, low pitch, british accent",
            "speed": 0.95,
        },
        "nature_narrator": {
            "instruct": "male, elderly, very low pitch, british accent",
            "speed": 0.95,
        },
        "head_chef": {
            "instruct": "male, middle-aged, moderate pitch, british accent",
            "speed": 1.1,
        },
        "neutral_mainframe": {
            "instruct": "male, young adult, moderate pitch, russian accent",
            "speed": 1.0,
        },
        "grizzled_cowboy": {
            "instruct": "male, middle-aged, low pitch, american accent",
            "speed": 0.75,
        },
        "not_quite_meeseeks": {
            "instruct": "male, child, very high pitch, american accent",
            "speed": 1.15,
        },
        "terminator": {
            "instruct": "male, middle-aged, low pitch, austrian accent",
            "speed": 0.95,
        },
        "radio_demon": {
            "instruct": "male, middle-aged, moderate pitch, american accent",
            "speed": 1.05,
        },
        "dr_claw": {
            "instruct": "male, middle-aged, high pitch, american accent",
            "speed": 1.05,
        },
        "cynic": {
            "instruct": "male, elderly, very low pitch, american accent",
            "speed": 1.10,
        },
    },
}


def load_config() -> Dict[str, Any]:
    """Load configuration from config.json with fallback to defaults and env vars."""
    config = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                user_config = json.load(f)
                config.update(user_config)
        except Exception as e:
            print(f"[mcp-speak] Warning: Failed to read {CONFIG_FILE}: {e}", file=sys.stderr)

    # Environment variable overrides
    if "MCP_SPEAK_ENGINE" in os.environ:
        config["engine"] = os.environ["MCP_SPEAK_ENGINE"].strip().lower()
    if "MCP_SPEAK_PERSONA" in os.environ:
        config["persona"] = os.environ["MCP_SPEAK_PERSONA"].strip().lower()
    if "MCP_SPEAK_DEVICE" in os.environ:
        config["device"] = os.environ["MCP_SPEAK_DEVICE"].strip().lower()
    if "MCP_SPEAK_VOICES_DIR" in os.environ:
        config["voices_dir"] = os.environ["MCP_SPEAK_VOICES_DIR"].strip()
    if "MCP_SPEAK_CHUNK_STREAMING" in os.environ:
        val = os.environ["MCP_SPEAK_CHUNK_STREAMING"].strip().lower()
        config["chunk_streaming"] = val in ("1", "true", "yes", "on")
    if "MCP_SPEAK_MIN_CHUNK_CHARS" in os.environ:
        try:
            config["min_chunk_chars"] = int(os.environ["MCP_SPEAK_MIN_CHUNK_CHARS"])
        except ValueError:
            pass
    if "MCP_SPEAK_MAX_CHUNK_CHARS" in os.environ:
        try:
            config["max_chunk_chars"] = int(os.environ["MCP_SPEAK_MAX_CHUNK_CHARS"])
        except ValueError:
            pass

    for key, choices in (("language", LANGUAGES), ("verbosity", VERBOSITY)):
        if config[key] not in choices:
            raise ValueError(f"Unsupported {key} in config.json: {config[key]!r}")
    return config


class SayEngine:
    """Fallback TTS engine using native macOS 'say' command."""

    def __init__(self, language="en"):
        self.language = language
        self.voice = None

    def speak(self, message: str) -> None:
        if is_in_meeting():
            print("[mcp-speak] In meeting ('active' in ~/.in-meeting). Skipping speech.", file=sys.stderr)
            return
        if self.voice is None:
            self.voice = installed_say_voices().get(self.language)
        if self.voice is None:
            raise RuntimeError(f"No installed macOS voice for {LANGUAGES[self.language]}. Install one or select OmniVoice.")
        subprocess.run(["say", "-v", self.voice, "--", message], check=True)


class OmniVoiceEngine:
    """Neural TTS engine using OmniVoice with zero-shot Voice Design, Voice Cloning, and pipelined streaming."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.model = None
        self.device = None
        self._lock = threading.Lock()
        self._fallback_say = SayEngine(config.get("language", "en"))
        self._voice_clone_prompts: Dict[str, Any] = {}

    def _resolve_device(self) -> str:
        req_dev = self.config.get("device", "auto").lower()
        if req_dev != "auto":
            return req_dev

        import torch

        if torch.cuda.is_available():
            return "cuda:0"
        if torch.backends.mps.is_available():
            return "mps"
        return "cpu"

    def _get_model(self):
        if self.model is not None:
            return self.model

        with self._lock:
            if self.model is None:
                from omnivoice import OmniVoice

                self.device = self._resolve_device()
                print(f"[mcp-speak] Initializing OmniVoice on device '{self.device}'...", file=sys.stderr)
                self.model = OmniVoice.from_pretrained(
                    "k2-fsa/OmniVoice",
                    device_map=self.device,
                )
                print("[mcp-speak] OmniVoice model loaded successfully.", file=sys.stderr)
        return self.model

    def _get_voices_dir(self) -> Path:
        """Resolve the path to the voices directory."""
        configured_dir = Path(self.config.get("voices_dir", "voices"))
        if configured_dir.is_absolute():
            return configured_dir
        return SCRIPT_DIR / configured_dir

    def _resolve_voice_clone_prompt(self, persona_name: str) -> Optional[Any]:
        """
        Check if a reference voice file exists for the persona and load/generate its VoiceClonePrompt.
        Caches the prompt in memory for subsequent speech calls.
        """
        if persona_name in self._voice_clone_prompts:
            return self._voice_clone_prompts[persona_name]

        voices_dir = self._get_voices_dir()
        if not voices_dir.exists():
            return None

        # Resolve voice files allowing either underscore or hyphen in filename
        pt_file = None
        wav_file = None
        for variant in [persona_name, persona_name.replace("_", "-"), persona_name.replace("-", "_")]:
            cand_pt = voices_dir / f"{variant}.pt"
            if cand_pt.exists() and pt_file is None:
                pt_file = cand_pt
            cand_wav = voices_dir / f"{variant}.wav"
            if cand_wav.exists() and wav_file is None:
                wav_file = cand_wav

        # Check for pre-saved VoiceClonePrompt .pt file
        if pt_file and pt_file.exists():
            try:
                from omnivoice.models.omnivoice import VoiceClonePrompt

                prompt = VoiceClonePrompt.load(str(pt_file))
                self._voice_clone_prompts[persona_name] = prompt
                print(
                    f"[mcp-speak] Loaded pre-cached voice clone prompt for persona '{persona_name}' from {pt_file.name}",
                    file=sys.stderr,
                )
                return prompt
            except Exception as e:
                print(
                    f"[mcp-speak] Warning: Failed to load cached prompt {pt_file.name}: {e}",
                    file=sys.stderr,
                )

        # Check for reference WAV file
        if wav_file and wav_file.exists():
            try:
                txt_file = wav_file.with_suffix(".txt")
                ref_text = None
                if txt_file.exists():
                    try:
                        ref_text = txt_file.read_text(encoding="utf-8").strip()
                    except Exception as e:
                        print(
                            f"[mcp-speak] Warning: Failed to read transcript {txt_file.name}: {e}",
                            file=sys.stderr,
                        )

                model = self._get_model()
                print(
                    f"[mcp-speak] Creating voice clone prompt from '{wav_file.name}' for persona '{persona_name}' "
                    f"(transcript provided: {ref_text is not None})...",
                    file=sys.stderr,
                )
                prompt = model.create_voice_clone_prompt(
                    ref_audio=str(wav_file),
                    ref_text=ref_text,
                )
                self._voice_clone_prompts[persona_name] = prompt
                return prompt
            except Exception as e:
                print(
                    f"[mcp-speak] Warning: Failed to create voice clone prompt from {wav_file.name}: {e}",
                    file=sys.stderr,
                )
                return None

        return None

    def _synthesize_to_file(
        self,
        text: str,
        instruct: Optional[str] = None,
        speed: float = 1.0,
        voice_clone_prompt: Optional[Any] = None,
    ) -> str:
        """Synthesize speech for a complete text message and write to a temporary WAV file."""
        model = self._get_model()
        if voice_clone_prompt is not None:
            audios = model.generate(
                text=text,
                language=self.config.get("language", "en"),
                voice_clone_prompt=voice_clone_prompt,
                speed=speed,
            )
        else:
            audios = model.generate(
                text=text,
                language=self.config.get("language", "en"),
                instruct=instruct,
                speed=speed,
            )

        if not audios or len(audios) == 0:
            raise RuntimeError("OmniVoice produced empty audio output.")

        audio_data = audios[0]
        sampling_rate = getattr(model, "sampling_rate", 24000)

        import soundfile as sf

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_wav:
            temp_wav_path = temp_wav.name

        sf.write(temp_wav_path, audio_data, sampling_rate)
        return temp_wav_path

    def _speak_pipelined(
        self,
        chunks: List[str],
        speed: float = 1.0,
        voice_clone_prompt: Optional[Any] = None,
        instruct: Optional[str] = None,
    ) -> None:
        """
        Pipelined synthesis and playback of audio chunks.
        Actively synthesizes chunk N+1 in a background worker while chunk N is playing aloud.
        """
        if not chunks:
            return

        audio_queue: queue.Queue = queue.Queue(maxsize=2)
        stop_event = threading.Event()
        error_holder: List[Exception] = []

        def producer():
            try:
                for chunk in chunks:
                    if stop_event.is_set() or is_in_meeting():
                        break

                    if voice_clone_prompt is not None:
                        wav_path = self._synthesize_to_file(
                            text=chunk,
                            speed=speed,
                            voice_clone_prompt=voice_clone_prompt,
                        )
                    else:
                        wav_path = self._synthesize_to_file(
                            text=chunk,
                            instruct=instruct,
                            speed=speed,
                        )

                    if stop_event.is_set():
                        if os.path.exists(wav_path):
                            try:
                                os.remove(wav_path)
                            except OSError:
                                pass
                        break

                    audio_queue.put(wav_path)
            except Exception as e:
                error_holder.append(e)
            finally:
                audio_queue.put(None)

        producer_thread = threading.Thread(target=producer, daemon=True)
        producer_thread.start()

        try:
            while True:
                item = audio_queue.get()
                if item is None:
                    break
                wav_path = item
                try:
                    if is_in_meeting():
                        print(
                            "[mcp-speak] In meeting ('active' in ~/.in-meeting). Skipping audio playback.",
                            file=sys.stderr,
                        )
                        stop_event.set()
                        continue

                    subprocess.run(["afplay", wav_path], check=True)
                finally:
                    if os.path.exists(wav_path):
                        try:
                            os.remove(wav_path)
                        except OSError:
                            pass
        finally:
            stop_event.set()
            producer_thread.join()
            while not audio_queue.empty():
                try:
                    rem = audio_queue.get_nowait()
                    if rem and isinstance(rem, str) and os.path.exists(rem):
                        os.remove(rem)
                except Exception:
                    pass

        if error_holder:
            raise error_holder[0]

    def speak(self, message: str) -> None:
        """
        Speak a message using OmniVoice neural voice synthesis.
        Prefers cloned voice if reference audio exists, otherwise falls back to Voice Design.
        When chunk streaming is enabled and the message has multiple sentences, synthesizes
        and plays chunks in an overlapping pipeline to minimize time-to-first-audio.
        """
        if not message or not message.strip():
            return

        if is_in_meeting():
            print("[mcp-speak] In meeting ('active' in ~/.in-meeting). Skipping speech.", file=sys.stderr)
            return

        try:
            persona_name = self.config.get("persona", "agent_smith")
            voice_designs = self.config.get("voice_designs", {})
            persona_cfg = voice_designs.get(
                persona_name,
                {"instruct": "male, middle-aged, low pitch, american accent", "speed": 1.0},
            )
            speed = persona_cfg.get("speed", 1.0)

            # Check if reference audio exists for persona voice cloning
            voice_clone_prompt = self._resolve_voice_clone_prompt(persona_name)
            instruct = persona_cfg.get("instruct", "male, middle-aged, low pitch, american accent") if voice_clone_prompt is None else None

            chunk_streaming = self.config.get("chunk_streaming", True)
            min_chunk_chars = int(self.config.get("min_chunk_chars", 60))
            max_chunk_chars = int(self.config.get("max_chunk_chars", 240))

            chunks = (
                split_into_chunks(message, min_chars=min_chunk_chars, max_chars=max_chunk_chars)
                if chunk_streaming
                else [message]
            )

            if len(chunks) > 1:
                self._speak_pipelined(
                    chunks=chunks,
                    speed=speed,
                    voice_clone_prompt=voice_clone_prompt,
                    instruct=instruct,
                )
            else:
                text_to_speak = chunks[0] if chunks else message
                if voice_clone_prompt is not None:
                    temp_wav_path = self._synthesize_to_file(
                        text=text_to_speak,
                        speed=speed,
                        voice_clone_prompt=voice_clone_prompt,
                    )
                else:
                    temp_wav_path = self._synthesize_to_file(
                        text=text_to_speak,
                        instruct=instruct,
                        speed=speed,
                    )

                try:
                    if is_in_meeting():
                        print("[mcp-speak] In meeting ('active' in ~/.in-meeting). Skipping audio playback.", file=sys.stderr)
                        return
                    subprocess.run(["afplay", temp_wav_path], check=True)
                finally:
                    if os.path.exists(temp_wav_path):
                        try:
                            os.remove(temp_wav_path)
                        except OSError:
                            pass

        except Exception as e:
            print(f"[mcp-speak] Error in OmniVoice synthesis: {e}", file=sys.stderr)
            if self.config.get("fallback_to_say", True):
                print("[mcp-speak] Falling back to macOS 'say' command...", file=sys.stderr)
                self._fallback_say.speak(message)
            else:
                raise


# Initialize configuration and active TTS engine
config = load_config()
if config.get("engine", "omnivoice").lower() == "omnivoice":
    engine = OmniVoiceEngine(config)
else:
    engine = SayEngine(config["language"])

guidance = speech_guidance(config["language"], config["verbosity"])
mcp = FastMCP("MacOS-Voice", instructions=guidance)

# Thread-safe queue for speech requests to guarantee strict sequential playback
speech_queue: queue.Queue = queue.Queue()


def speech_worker():
    """
    Dedicated worker thread that processes speech requests one by one.
    Guarantees no two speech outputs ever overlap.
    """
    while True:
        message, completion = speech_queue.get()
        try:
            if is_in_meeting():
                print("[mcp-speak] In meeting ('active' in ~/.in-meeting). Skipping queued speech.", file=sys.stderr)
            else:
                engine.speak(message)
            if completion is not None:
                completion.set_result(None)
        except Exception as e:
            if completion is not None:
                completion.set_exception(e)
            print(f"[mcp-speak] Speech worker error: {e}", file=sys.stderr)
        finally:
            speech_queue.task_done()


# Start background sequential worker thread
worker_thread = threading.Thread(target=speech_worker, daemon=True)
worker_thread.start()


@mcp.tool(description="Speak aloud and wait for playback. " + guidance)
def speak(message: str) -> str:
    """
    Speaks the provided message aloud using neural Voice Design or macOS say.
    Blocking: waits until playback has completely finished before returning.
    """
    completion = Future()
    speech_queue.put((message, completion))

    # Wait for sequential speech worker to finish speaking this message
    completion.result()
    return f"Finished speaking: {message}"


@mcp.tool(description="Queue speech for sequential playback and return immediately. " + guidance)
def speak_non_blocking(message: str) -> str:
    """
    Speaks the provided message aloud using neural Voice Design or macOS say.
    Non-blocking: queues the message immediately and returns.
    Guarantees subsequent messages will be queued sequentially and not talk over each other.
    """
    # Number of items currently queued ahead (including any currently in progress)
    queue_pos = speech_queue.qsize() + 1
    speech_queue.put((message, None))
    return f"Queued for speaking (position {queue_pos}): {message}"


if __name__ == "__main__":
    mcp.run()
