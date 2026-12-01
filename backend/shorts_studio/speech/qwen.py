"""Local voice: Qwen3-TTS CustomVoice speaks the line, Whisper times each word. No API key or account.

The approach follows MaddoxRVS's YouTube-Short-Generator (https://github.com/Maddox-RVS), which pairs Qwen3-TTS
with Whisper word timestamps. No code is copied from that AGPL project; this module calls the qwen-tts (Apache-2.0)
and openai-whisper (MIT) packages directly.

The CustomVoice model is used instead of VoiceDesign because it keeps one named speaker for every line, so a story
voiced line by line still sounds like one person. Models download from Hugging Face on first use and stay loaded.
"""
from __future__ import annotations

import os
import threading
import warnings
from pathlib import Path

from ..timeline.words import Word
from .engines import SpeechError

MODEL_ID = os.environ.get("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice")
WHISPER_MODEL = os.environ.get("QWEN_TTS_WHISPER", "base")
DEFAULT_SPEAKER = "ryan"
# One delivery for every line. It asks for continuous, conversational speech because separate lines read with
# dramatic pauses sound like a list being recited.
STYLE = ("Casual, amused and conversational, like a friend reacting to a sports clip. "
         "Keep an even, quick pace with no long pauses between phrases.")

# Native language of each built-in speaker. Every speaker can speak English; the native English ones sound best.
SPEAKERS = {
    "ryan": ("Ryan", "en", "Male"), "aiden": ("Aiden", "en", "Male"),
    "dylan": ("Dylan", "zh", "Male"), "eric": ("Eric", "zh", "Male"), "uncle_fu": ("Uncle Fu", "zh", "Male"),
    "serena": ("Serena", "zh", "Female"), "vivian": ("Vivian", "zh", "Female"),
    "ono_anna": ("Ono Anna", "ja", "Female"), "sohee": ("Sohee", "ko", "Female"),
}

_lock = threading.Lock()
_models: dict = {}


def available() -> bool:
    try:
        import qwen_tts  # noqa: F401
        import whisper  # noqa: F401
    except ImportError:
        return False
    return True


def voices() -> list[dict]:
    order = sorted(SPEAKERS, key=lambda key: (SPEAKERS[key][1] != "en", SPEAKERS[key][0]))
    return [{"id": key, "name": SPEAKERS[key][0], "locale": SPEAKERS[key][1], "gender": SPEAKERS[key][2]}
            for key in order]


def _device() -> str:
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _load():
    if "tts" in _models:
        return _models["tts"], _models["whisper"]
    if not available():
        raise SpeechError("The local voice isn't installed. Run: .venv/bin/python -m pip install -e '.[local-voice]'")
    import torch
    import whisper
    from qwen_tts import Qwen3TTSModel
    device = _device()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tts = Qwen3TTSModel.from_pretrained(MODEL_ID, device_map=device,
                                                dtype=torch.float32 if device == "cpu" else torch.float16,
                                                attn_implementation="sdpa")
            # Whisper's word timing uses sparse ops that MPS lacks, and the base model is fast enough on the CPU.
            stt = whisper.load_model(WHISPER_MODEL, device="cuda" if device == "cuda" else "cpu")
    except Exception as e:  # noqa: BLE001 - download or out-of-memory failures are reported to the user
        raise SpeechError(f"Could not load the local voice model ({MODEL_ID}): {e}") from e
    _models.update(tts=tts, whisper=stt)
    return tts, stt


def speak(text: str, speaker: str, out_dir: Path) -> tuple[Path, list[Word], str]:
    """Speak ``text`` as ``speaker``. Returns the WAV, Whisper's word timings and the speaker used."""
    import soundfile as sf
    speaker = (speaker or DEFAULT_SPEAKER).lower()
    if speaker not in SPEAKERS:
        raise SpeechError(f"Unknown local speaker “{speaker}”. Choose one from the Speaker list.")
    path = out_dir / "qwen.wav"
    with _lock:
        tts, stt = _load()
        try:
            wavs, rate = tts.generate_custom_voice(text=text, speaker=speaker, language="English", instruct=STYLE)
            sf.write(path, wavs[0], rate)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = stt.transcribe(str(path), word_timestamps=True, language="en", fp16=False)
        except Exception as e:  # noqa: BLE001
            raise SpeechError(f"The local voice failed: {e}") from e
    words = [Word(w["word"].strip(), round(float(w["start"]), 3), round(float(w["end"]), 3))
             for segment in result.get("segments", []) for w in segment.get("words", []) if w["word"].strip()]
    return path, words, speaker
