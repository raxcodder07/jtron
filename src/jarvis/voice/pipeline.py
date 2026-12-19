"""Optional voice pipeline (opt-in mic, adaptive VAD, gain boost, faster-whisper STT, Edge/Piper/Kokoro/spd-say TTS)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import re
import shutil
import struct
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from jarvis.config import Settings
from jarvis.tools.lang import detect_language, voice_for_language

_SAMPLE_RATE = 16000
_CHANNELS = 1
_CHUNK_FRAMES = 1600  # 100 ms
_CHUNK_BYTES = _CHUNK_FRAMES * 2  # S16_LE mono

_EXTERNAL_STT_PYTHONS = (
    Path.home() / ".venvs" / "clip" / "bin" / "python",
)

_KOKORO_PYTHON = Path.home() / "lemo-opuscar" / ".venv" / "bin" / "python"
_KOKORO_MODEL = Path.home() / "lemo-opuscar" / "core" / "tts" / "kokoro-v1.0.onnx"
_KOKORO_VOICES = Path.home() / "lemo-opuscar" / "core" / "tts" / "voices-v1.0.bin"

_PIPER_BIN = Path.home() / ".local" / "bin" / "piper"
_PIPER_MODEL = Path.home() / ".local" / "share" / "jarvis" / "voices" / "en_GB-alan-medium.onnx"
_PIPER_CONFIG = Path.home() / ".local" / "share" / "jarvis" / "voices" / "en_GB-alan-medium.onnx.json"

_INITIAL_PROMPT = (
    "JARVIS, hey JARVIS, open Firefox, open YouTube, open Chrome, browse, click, screenshot, "
    "create a file, create a project, find PDF files, check RAM, disk space, remind me, "
    "weather, morning briefing, volume up, volume down, mute, lock screen, play music, terminal, Python."
)

_HALLUCINATIONS = {
    "", "you", "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "bye", "bye.", "okay.", "subtitles by", "...", "uh", "um", "hm", "hmm",
    "[blank_audio]", "(silence)", "[silence]",
}

_WAKE_VARIANTS = ("hey jarvis", "ok jarvis", "hi jarvis", "jarvis", "jarvice", "jarvas", "jarvish", "harvis", "hey travis")

# Hindi / Hinglish detection adapted from OpenUltron (src/ultron/ultron_voice.py, Apache-2.0)
_HINDI_VOICE = "hi-IN-MadhurNeural"
_HINGLISH = set(
    "hai hain tha thi nahi nahin kya kyun kyon haan aur toh bhi abhi kuch koi baat kar karo "
    "karna karenge karunga raha rahi rahe gaya gayi bolo batao theek thik accha acha aap tum "
    "mujhe aapka aapki aapko kaise kaisa kab kahan yeh woh mein ka ki ke ko se ne lekin "
    "kyunki bahut zyada thoda thodi chahiye sakta sakte hoga hogi baad pehle aaj kal".split()
)


def is_hindi(text: str) -> bool:
    """Detect Devanagari or predominantly Hinglish text so TTS picks the Hindi neural voice."""
    if re.search(r"[\u0900-\u097f]", text):
        return True
    words = re.findall(r"[a-z]+", text.lower())
    hits = sum(w in _HINGLISH for w in words)
    return hits >= 2 and hits >= 0.25 * len(words)

_KOKORO_WORKER_CODE = r"""
import json, os, sys, tempfile
import espeakng_loader, soundfile as sf
from kokoro_onnx import Kokoro

espeak_dir = os.path.realpath(espeakng_loader.get_data_path())
short = os.path.realpath(os.path.join(os.path.expanduser("~"), ".cache", "lemo-opuscar", "espeak-ng-data"))
if len(espeak_dir.encode("utf-8")) >= 160 and os.path.isdir(short):
    espeakng_loader.get_data_path = lambda: short

model_path, voices_path = sys.argv[1], sys.argv[2]
kokoro = Kokoro(model_path, voices_path)
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line or line == "__QUIT__":
        break
    try:
        req = json.loads(line)
        text = req["text"]
        voice = req.get("voice", "bm_george")
        samples, sr = kokoro.create(text, voice=voice, speed=1.0, lang="en-gb")
        fd, wav_path = tempfile.mkstemp(prefix="jarvis_tts_", suffix=".wav")
        os.close(fd)
        sf.write(wav_path, samples, sr)
        print(json.dumps({"ok": True, "wav": wav_path}), flush=True)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
"""

_STT_WORKER_CODE = r"""
import json, sys
from faster_whisper import WhisperModel

requested = sys.argv[1] if len(sys.argv) > 1 else "tiny"
prompt = sys.argv[2] if len(sys.argv) > 2 else ""

model = None
loaded = requested
for cand in dict.fromkeys([requested, "tiny"]):
    try:
        model = WhisperModel(cand, device="cpu", compute_type="int8", cpu_threads=2, local_files_only=True)
        loaded = cand
        break
    except Exception:
        continue
if model is None:
    model = WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=2)
    loaded = "tiny"

print(json.dumps({"ready": True, "model": loaded}), flush=True)
for line in sys.stdin:
    raw_line = line.strip()
    if not raw_line or raw_line == "__QUIT__":
        break
    lang_arg = None
    path = raw_line
    if "|||" in raw_line:
        path, lang_opt = raw_line.split("|||", 1)
        lang_opt = lang_opt.strip().lower()
        lang_arg = None if (not lang_opt or lang_opt == "auto") else lang_opt
    try:
        segs, info = model.transcribe(
            path.strip(),
            beam_size=2,
            language=lang_arg,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            initial_prompt=prompt or None if lang_arg in (None, "en") else None,
        )
        text = " ".join(s.text for s in segs).strip()
        detected = str(getattr(info, "language", None) or lang_arg or "en")
        print(json.dumps({"ok": True, "text": text, "language": detected, "model": loaded}), flush=True)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
"""


def _clean_for_speech(text: str, max_chars: int = 420) -> str:
    """Strip markdown, code blocks, and URLs so spoken replies sound natural."""
    s = re.sub(r"```[\s\S]*?```", " code omitted. ", text)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"[`*_#~>|]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_chars]


def is_hallucination(text: str) -> bool:
    clean = re.sub(r"[\s.!?,]+", " ", text.lower()).strip()
    return clean in _HALLUCINATIONS or len(clean) < 2


def extract_wake_command(text: str) -> tuple[bool, str]:
    """Fuzzy wake-word detector supporting 'Hey JARVIS ...' and common Whisper variants."""
    low = text.lower()
    for variant in _WAKE_VARIANTS:
        pos = low.find(variant)
        if pos != -1:
            after = text[pos + len(variant) :].strip(" ,.:;!?")
            return True, after
    return False, ""


def _normalize_pcm(raw: bytes, target_peak: float = 20000.0, max_gain: float = 12.0) -> bytes:
    """Gently boost quiet laptop microphone audio without clipping or amplifying dead silence."""
    count = len(raw) // 2
    if count == 0:
        return raw
    samples = struct.unpack(f"<{count}h", raw[: count * 2])
    peak = max((abs(s) for s in samples), default=0)
    if peak < 150 or peak >= target_peak:
        return raw
    gain = min(max_gain, target_peak / peak)
    boosted = [max(-32767, min(32767, int(s * gain))) for s in samples]
    return struct.pack(f"<{count}h", *boosted)


def _find_stt_python() -> tuple[str | None, str]:
    """Return (python_executable, backend_label) using zero-cost checks."""
    if importlib.util.find_spec("faster_whisper") is not None:
        return shutil.which("python3") or "python3", "faster-whisper (in-env)"
    for candidate in _EXTERNAL_STT_PYTHONS:
        if candidate.is_file():
            site = candidate.parent.parent / "lib"
            if any(site.glob("python*/site-packages/faster_whisper")):
                return str(candidate), f"faster-whisper ({candidate.parent.parent.name})"
    for mod in ("whisper", "speech_recognition"):
        if importlib.util.find_spec(mod) is not None:
            return None, mod
    return None, "unavailable (install faster-whisper)"


def _pcm_rms(chunk: bytes) -> float:
    count = len(chunk) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", chunk[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count)


@dataclass(slots=True)
class VoiceCapabilities:
    mic_record_bin: str | None
    tts_bin: str | None
    vad_model_exists: bool
    stt_backend: str
    stt_python: str | None
    wake_word_backend: str
    kokoro_ready: bool = False
    edge_ready: bool = False
    piper_ready: bool = False

    @property
    def stt_ready(self) -> bool:
        return self.stt_python is not None and self.mic_record_bin is not None

    def summary(self) -> str:
        engines = []
        if self.edge_ready:
            engines.append("edge(RyanNeural)")
        if self.piper_ready:
            engines.append("piper(alan)")
        if self.kokoro_ready:
            engines.append("kokoro(bm_george)")
        if self.tts_bin:
            engines.append(Path(self.tts_bin).name)
        tts_info = ", ".join(engines) or "missing"
        return (
            f"Mic: {self.mic_record_bin or 'missing'} | "
            f"TTS: {tts_info} | "
            f"VAD: {'ready' if self.vad_model_exists else 'energy'} | "
            f"STT: {self.stt_backend} | "
            f"Wake word: {self.wake_word_backend}"
        )


def detect_voice_capabilities(settings: Settings) -> VoiceCapabilities:
    tts = shutil.which("spd-say") or shutil.which("espeak-ng") or shutil.which("espeak")
    mic = shutil.which("arecord") or shutil.which("pw-record")
    vad_ok = Path(settings.vad_model_path).is_file()
    stt_py, stt_label = _find_stt_python()
    wake = (
        "fuzzy-whisper ('Hey JARVIS')"
        if stt_py is not None and mic is not None
        else ("openwakeword" if importlib.util.find_spec("openwakeword") is not None else "unavailable")
    )
    kokoro_ok = _KOKORO_PYTHON.is_file() and _KOKORO_MODEL.is_file() and _KOKORO_VOICES.is_file()
    edge_ok = importlib.util.find_spec("edge_tts") is not None and shutil.which("ffplay") is not None
    piper_ok = _PIPER_BIN.is_file() and _PIPER_MODEL.is_file()
    return VoiceCapabilities(
        mic_record_bin=mic,
        tts_bin=tts,
        vad_model_exists=vad_ok,
        stt_backend=stt_label,
        stt_python=stt_py,
        wake_word_backend=wake,
        kokoro_ready=kokoro_ok,
        edge_ready=edge_ok,
        piper_ready=piper_ok,
    )


LevelCallback = Callable[[float, float, bool], None]


class VoiceController:
    """Strictly user-controlled voice I/O with gain boost, live VAD meter, and zero idle RAM."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.listening = False
        self.speaking = False
        self.active_stt_model = settings.stt_model
        self.last_detected_lang = "en"
        self.capabilities = detect_voice_capabilities(settings)
        self._tts_proc: asyncio.subprocess.Process | None = None
        self._kokoro_proc: asyncio.subprocess.Process | None = None
        self._kokoro_lock = asyncio.Lock()
        self._stt_proc: asyncio.subprocess.Process | None = None
        self._rec_proc: asyncio.subprocess.Process | None = None
        self._stt_lock = asyncio.Lock()

    def set_listening(self, active: bool, *, auto_tts: bool = True) -> tuple[bool, str]:
        if active and not self.capabilities.mic_record_bin:
            self.listening = False
            return False, "No microphone capture utility (arecord/pw-record) found."
        self.listening = active
        self.settings.voice_enabled = active
        if active and auto_tts and (
            self.capabilities.edge_ready
            or self.capabilities.piper_ready
            or self.capabilities.kokoro_ready
            or self.capabilities.tts_bin
        ):
            self.settings.tts_enabled = True
        if active:
            tts_note = f" + replies ON ({self.settings.tts_engine})" if self.settings.tts_enabled else ""
            if self.capabilities.stt_ready:
                return True, f"Voice ON{tts_note} — STT ready ({self.settings.stt_model}, gain boost + VAD). Speak clearly."
            return True, f"Voice ON{tts_note} (STT unavailable; text input stays primary)."
        self.stop_capture()
        return True, "Listening OFF."

    async def ensure_stt_worker(self) -> tuple[bool, str]:
        async with self._stt_lock:
            if self._stt_proc and self._stt_proc.returncode is None:
                return True, f"STT warm ({self.active_stt_model})"
            if not self.capabilities.stt_python:
                return False, "No faster-whisper Python runtime available."
            try:
                proc = await asyncio.create_subprocess_exec(
                    self.capabilities.stt_python,
                    "-u",
                    "-c",
                    _STT_WORKER_CODE,
                    self.settings.stt_model,
                    _INITIAL_PROMPT,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                assert proc.stdout is not None
                ready_line = await asyncio.wait_for(proc.stdout.readline(), timeout=25.0)
                if not ready_line:
                    await self.stop_stt_worker()
                    return False, "STT worker exited before becoming ready."
                data = json.loads(ready_line.decode("utf-8", errors="replace"))
                if not data.get("ready"):
                    await self.stop_stt_worker()
                    return False, "STT worker failed to initialize."
                self.active_stt_model = str(data.get("model", self.settings.stt_model))
                self._stt_proc = proc
                return True, f"STT model '{self.active_stt_model}' warm (VAD + prompt boost)."
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.stop_stt_worker()
                return False, f"STT init failed: {exc}"

    async def stop_stt_worker(self) -> None:
        proc = self._stt_proc
        self._stt_proc = None
        if proc is None or proc.returncode is not None:
            return
        try:
            if proc.stdin:
                proc.stdin.write(b"__QUIT__\n")
                await proc.stdin.drain()
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass

    def stop_capture(self) -> None:
        proc = self._rec_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._rec_proc = None

    async def record_utterance(
        self,
        *,
        max_wait_s: float = 10.0,
        max_record_s: float = 16.0,
        silence_stop_s: float = 1.3,
        on_level: LevelCallback | None = None,
    ) -> str | None:
        """Record one utterance with sensitive adaptive VAD, pre-roll, and gain normalization."""
        arecord = shutil.which("arecord")
        if not arecord:
            return None
        cmd = [
            arecord, "-q", "-t", "raw",
            "-f", "S16_LE", "-r", str(_SAMPLE_RATE), "-c", str(_CHANNELS),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except Exception:
            return None

        self._rec_proc = proc
        assert proc.stdout is not None
        frames: list[bytes] = []
        calib: list[float] = []
        threshold = 260.0
        speech_started = False
        speech_hits = 0
        silent_chunks = 0
        max_silent = max(5, int(silence_stop_s / 0.1))
        max_wait_chunks = int(max_wait_s / 0.1)
        max_rec_chunks = int(max_record_s / 0.1)
        pre_roll: list[bytes] = []
        idx = 0

        try:
            while self.listening and proc.returncode is None:
                try:
                    chunk = await asyncio.wait_for(proc.stdout.readexactly(_CHUNK_BYTES), timeout=1.5)
                except asyncio.IncompleteReadError:
                    break
                except asyncio.TimeoutError:
                    if not speech_started:
                        break
                    continue

                idx += 1
                rms = _pcm_rms(chunk)
                if idx <= 5:
                    calib.append(rms)
                    pre_roll.append(chunk)
                    if idx == 5:
                        noise = sorted(calib)[len(calib) // 2]  # median resists spikes
                        threshold = max(380.0, min(1800.0, noise * 2.5))
                    continue

                if on_level is not None and (idx % 2 == 0 or speech_started):
                    try:
                        on_level(rms, threshold, speech_started)
                    except Exception:
                        pass

                if not speech_started:
                    pre_roll.append(chunk)
                    if len(pre_roll) > 6:
                        pre_roll.pop(0)
                    if rms >= threshold:
                        speech_hits += 1
                        if speech_hits >= 2:
                            speech_started = True
                            frames.extend(pre_roll)
                            silent_chunks = 0
                    else:
                        speech_hits = 0
                        if idx >= max_wait_chunks:
                            return None
                else:
                    frames.append(chunk)
                    if rms < threshold * 0.72:
                        silent_chunks += 1
                        if silent_chunks >= max_silent:
                            break
                    else:
                        silent_chunks = 0
                    if len(frames) >= max_rec_chunks:
                        break
        except asyncio.CancelledError:
            raise
        finally:
            self.stop_capture()
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass

        if not speech_started or len(frames) < 4:
            return None

        raw_pcm = _normalize_pcm(b"".join(frames))
        fd, wav_path = tempfile.mkstemp(prefix="jarvis_voice_", suffix=".wav")
        os.close(fd)
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(_CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(_SAMPLE_RATE)
            wf.writeframes(raw_pcm)
        return wav_path

    async def transcribe_wav(self, wav_path: str) -> tuple[bool, str]:
        ok, msg = await self.ensure_stt_worker()
        if not ok:
            return False, msg
        async with self._stt_lock:
            proc = self._stt_proc
            if not proc or proc.returncode is not None or not proc.stdin or not proc.stdout:
                return False, "STT worker unavailable."
            try:
                lang_req = self.settings.language if self.settings.language else "auto"
                proc.stdin.write(f"{wav_path}|||{lang_req}\n".encode("utf-8"))
                await proc.stdin.drain()
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=25.0)
                if not raw:
                    return False, "Empty response from STT worker."
                data = json.loads(raw.decode("utf-8", errors="replace"))
                if data.get("ok"):
                    text = str(data.get("text", "")).strip()
                    if is_hallucination(text):
                        return True, ""
                    det = str(data.get("language") or "en").lower()
                    # Refine Latin-script Hinglish / script detection on actual text
                    text_lang = detect_language(text)
                    self.last_detected_lang = text_lang if text_lang != "en" else det
                    return True, text
                return False, str(data.get("error", "Transcription error"))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return False, f"STT error: {exc}"

    async def _speak_kokoro(self, text: str) -> bool:
        if not self.capabilities.kokoro_ready:
            return False
        player = shutil.which("pw-play") or shutil.which("aplay")
        if not player:
            return False
        wav_path: str | None = None
        try:
            async with self._kokoro_lock:
                if self._kokoro_proc is None or self._kokoro_proc.returncode is not None:
                    self._kokoro_proc = await asyncio.create_subprocess_exec(
                        str(_KOKORO_PYTHON), "-u", "-c", _KOKORO_WORKER_CODE,
                        str(_KOKORO_MODEL), str(_KOKORO_VOICES),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    assert self._kokoro_proc.stdout is not None
                    ready = await asyncio.wait_for(self._kokoro_proc.stdout.readline(), timeout=20.0)
                    if not ready or not json.loads(ready.decode("utf-8", errors="replace")).get("ready"):
                        await self.stop_kokoro_worker()
                        return False
                proc = self._kokoro_proc
                assert proc.stdin is not None and proc.stdout is not None
                req = json.dumps({"text": text[:280], "voice": "bm_george"}) + "\n"
                proc.stdin.write(req.encode("utf-8"))
                await proc.stdin.drain()
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=45.0)
                if not raw:
                    return False
                data = json.loads(raw.decode("utf-8", errors="replace"))
                if not data.get("ok"):
                    return False
                wav_path = str(data["wav"])
            play_proc = await asyncio.create_subprocess_exec(
                player, wav_path,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._tts_proc = play_proc
            await asyncio.wait_for(play_proc.wait(), timeout=30.0)
            return play_proc.returncode == 0
        except asyncio.CancelledError:
            self.stop_speaking()
            raise
        except Exception:
            return False
        finally:
            self._tts_proc = None
            if wav_path:
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass

    async def stop_kokoro_worker(self) -> None:
        proc = self._kokoro_proc
        self._kokoro_proc = None
        if proc is None or proc.returncode is not None:
            return
        try:
            if proc.stdin:
                proc.stdin.write(b"__QUIT__\n")
                await proc.stdin.drain()
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass

    async def _speak_edge(self, text: str, lang_hint: str | None = None) -> bool:
        if not self.capabilities.edge_ready:
            return False
        ffplay = shutil.which("ffplay")
        if not ffplay:
            return False
        fd, mp3_path = tempfile.mkstemp(prefix="jarvis_edge_", suffix=".mp3")
        os.close(fd)
        try:
            import edge_tts

            if self.settings.language and self.settings.language != "auto":
                lang = self.settings.language
            else:
                lang = lang_hint or detect_language(text)
            selected_voice = voice_for_language(lang, self.settings.edge_voice)
            self.last_detected_lang = lang
            comm = edge_tts.Communicate(text, voice=selected_voice, rate="-8%", pitch="-10Hz")
            await asyncio.wait_for(comm.save(mp3_path), timeout=12.0)
            if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) < 100:
                return False
            args = [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet"]
            # Clean deep-voice warmth (bass EQ only — zero double-voice echo!)
            if self.settings.voice_fx:
                args += ["-af", "bass=g=5:f=150"]
            args.append(mp3_path)
            play_proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._tts_proc = play_proc
            await asyncio.wait_for(play_proc.wait(), timeout=30.0)
            return play_proc.returncode == 0
        except asyncio.CancelledError:
            self.stop_speaking()
            raise
        except Exception:
            return False
        finally:
            self._tts_proc = None
            try:
                os.unlink(mp3_path)
            except OSError:
                pass

    async def _speak_piper(self, text: str) -> bool:
        if not self.capabilities.piper_ready:
            return False
        player = shutil.which("pw-play") or shutil.which("aplay")
        if not player:
            return False
        fd, wav_path = tempfile.mkstemp(prefix="jarvis_piper_", suffix=".wav")
        os.close(fd)
        try:
            proc = await asyncio.create_subprocess_exec(
                str(_PIPER_BIN),
                "-m", str(_PIPER_MODEL),
                "-c", str(_PIPER_CONFIG),
                "-f", wav_path,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert proc.stdin is not None
            await asyncio.wait_for(proc.communicate(text.encode("utf-8")), timeout=25.0)
            if proc.returncode != 0 or not os.path.exists(wav_path) or os.path.getsize(wav_path) < 200:
                return False
            play_proc = await asyncio.create_subprocess_exec(
                player, wav_path,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._tts_proc = play_proc
            await asyncio.wait_for(play_proc.wait(), timeout=30.0)
            return play_proc.returncode == 0
        except asyncio.CancelledError:
            self.stop_speaking()
            raise
        except Exception:
            return False
        finally:
            self._tts_proc = None
            try:
                os.unlink(wav_path)
            except OSError:
                pass

    async def speak(self, text: str) -> bool:
        if not self.settings.tts_enabled:
            return False
        clean = _clean_for_speech(text)
        if not clean:
            return False
        self.stop_speaking()
        self.speaking = True
        eng = self.settings.tts_engine
        try:
            if eng == "kokoro" and self.capabilities.kokoro_ready:
                if await self._speak_kokoro(clean):
                    return True
            if eng == "edge":
                # Strict single-voice mode: never fall back to robotic spd-say/espeak or a second voice
                return await self._speak_edge(clean) if self.capabilities.edge_ready else False
            if eng in ("auto", "edge") and self.capabilities.edge_ready:
                if await self._speak_edge(clean):
                    return True
            if eng in ("auto", "piper") and self.capabilities.piper_ready:
                if await self._speak_piper(clean):
                    return True
            if not self.capabilities.tts_bin:
                return False
            name = Path(self.capabilities.tts_bin).name
            if name == "spd-say":
                cmd = [self.capabilities.tts_bin, "-w", "-l", "en-gb", "-r", "-8", "-p", "-12", clean]
            elif name == "espeak-ng":
                cmd = [self.capabilities.tts_bin, "-v", "en-gb", "-s", "160", clean]
            else:
                cmd = [self.capabilities.tts_bin, clean]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._tts_proc = proc
            await asyncio.wait_for(proc.wait(), timeout=25.0)
            return proc.returncode == 0
        except asyncio.CancelledError:
            self.stop_speaking()
            raise
        except Exception:
            return False
        finally:
            self.speaking = False
            self._tts_proc = None

    def stop_speaking(self) -> None:
        proc = self._tts_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._tts_proc = None
        self.speaking = False

    async def shutdown(self) -> None:
        self.listening = False
        self.stop_capture()
        self.stop_speaking()
        await self.stop_stt_worker()
        await self.stop_kokoro_worker()
