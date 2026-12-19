"""Offline Voice ID (speaker verification) using pure numpy spectral embeddings (zero extra RAM)."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import wave
from pathlib import Path

import numpy as np

from jarvis.config import DATA_DIR, ensure_dirs

VOICEPRINT_PATH = DATA_DIR / "voiceprint.npz"
_SAMPLE_RATE = 16000
_N_BANDS = 24
MIN_SPEECH_SECONDS = 0.8  # adapted from OpenUltron voice_id.py: never reject short "yes"/"stop"
ENROLL_LINES = (
    "JARVIS, what's the weather like today?",
    "JARVIS, open my browser and check my projects.",
    "JARVIS, set a reminder for ten minutes to stretch.",
)


def _speech_seconds(wav_path: str) -> float:
    """Estimate active speech seconds (adapted from OpenUltron voice_id.py)."""
    try:
        with wave.open(wav_path, "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            sr = wf.getframerate() or _SAMPLE_RATE
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        step = max(1, int(0.02 * sr))
        usable = (len(samples) // step) * step
        if usable == 0:
            return 0.0
        frames = samples[:usable].reshape(-1, step)
        rms = np.sqrt((frames * frames).mean(axis=1))
        peak = float(rms.max())
        return float((rms > 0.15 * peak).sum() * 0.02) if peak > 0 else 0.0
    except Exception:
        return 0.0


def compute_speaker_embedding(wav_path: str) -> np.ndarray | None:
    """Compute a compact L2-normalized log-spectral speaker fingerprint from a WAV file."""
    try:
        with wave.open(wav_path, "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if sw != 2 or len(raw) < sr:
            return None
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if n_ch > 1:
            samples = samples.reshape(-1, n_ch).mean(axis=1)
        samples /= max(float(np.max(np.abs(samples))), 1.0)

        frame_len = int(0.025 * sr)
        hop = int(0.010 * sr)
        win = np.hanning(frame_len)
        frames = []
        for start in range(0, len(samples) - frame_len, hop):
            seg = samples[start : start + frame_len]
            energy = float(np.sqrt(np.mean(seg * seg)))
            if energy < 0.03:
                continue  # skip silence frames
            spec = np.abs(np.fft.rfft(seg * win)) ** 2
            frames.append(spec)
        if len(frames) < 10:
            return None

        mat = np.stack(frames, axis=0)  # (T, F)
        n_freq = mat.shape[1]
        # Log-spaced filterbank energies (~80 Hz..7500 Hz)
        edges = np.unique(np.geomspace(2, max(3, n_freq - 1), _N_BANDS + 1).astype(int))
        bands = []
        for a, b in zip(edges[:-1], edges[1:]):
            if b <= a:
                b = a + 1
            bands.append(np.log(np.mean(mat[:, a:b], axis=1) + 1e-8))
        feat = np.stack(bands, axis=1)  # (T, B)
        # Mean + std capture vocal tract timbre + variation
        emb = np.concatenate([feat.mean(axis=0), feat.std(axis=0)]).astype(np.float32)
        # Zero-center & L2 normalize
        emb -= emb.mean()
        norm = float(np.linalg.norm(emb))
        if norm < 1e-6:
            return None
        return emb / norm
    except Exception:
        return None


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-6 or nb < 1e-6 or a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


class VoiceIDStore:
    """Stores a single local speaker voiceprint (never leaves the machine)."""

    def __init__(self, path: Path = VOICEPRINT_PATH) -> None:
        self.path = path

    @property
    def enrolled(self) -> bool:
        return self.path.is_file()

    def save_embedding(self, embeddings: list[np.ndarray]) -> bool:
        if not embeddings:
            return False
        ensure_dirs()
        mean_emb = np.mean(np.stack(embeddings, axis=0), axis=0).astype(np.float32)
        mean_emb /= max(float(np.linalg.norm(mean_emb)), 1e-6)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(self.path, embedding=mean_emb)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return True

    def load_embedding(self) -> np.ndarray | None:
        if not self.enrolled:
            return None
        try:
            data = np.load(self.path)
            return data["embedding"].astype(np.float32)
        except Exception:
            return None

    def verify_wav(self, wav_path: str, threshold: float = 0.72) -> tuple[bool, float]:
        ref = self.load_embedding()
        if ref is None:
            return True, 1.0  # not enrolled -> allow
        if _speech_seconds(wav_path) < MIN_SPEECH_SECONDS:
            return True, 1.0  # short commands ("yes", "stop") pass cleanly (OpenUltron rule)
        probe = compute_speaker_embedding(wav_path)
        if probe is None:
            return False, 0.0
        score = cosine_similarity(ref, probe)
        return score >= threshold, round(score, 3)

    def forget(self) -> bool:
        if self.path.exists():
            self.path.unlink()
            return True
        return False


async def record_sample_wav(duration_s: float = 3.0) -> str | None:
    arecord = shutil.which("arecord")
    if not arecord:
        return None
    fd, wav_path = tempfile.mkstemp(prefix="jarvis_vid_", suffix=".wav")
    os.close(fd)
    try:
        proc = await asyncio.create_subprocess_exec(
            arecord, "-q", "-d", str(int(max(2, duration_s))),
            "-f", "S16_LE", "-r", str(_SAMPLE_RATE), "-c", "1", wav_path,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=duration_s + 5.0)
        return wav_path if proc.returncode == 0 and os.path.getsize(wav_path) > 4000 else None
    except Exception:
        try:
            os.unlink(wav_path)
        except OSError:
            pass
        return None
