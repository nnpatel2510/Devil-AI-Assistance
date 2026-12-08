"""Local speaker matching for the microphone input.

The assistant buffers one utterance on-device, compares a Resemblyzer speaker
embedding with the locally stored enrollment, and only releases matching audio
to the conversation. No raw enrollment audio is kept or sent to a service.

This is a convenience filter, not anti-spoofing or high-assurance identity
proof. A recording or a close voice match may pass it.
"""
from __future__ import annotations

import importlib.util
import queue
import threading
from collections import deque
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
MATCH_THRESHOLD = 0.76
_encoder = None
_encoder_lock = threading.Lock()


def is_installed() -> bool:
    try:
        return importlib.util.find_spec("resemblyzer") is not None
    except Exception:
        return False


def make_embedding(pcm) -> list[float]:
    """Create a speaker vector from mono 16 kHz signed 16-bit samples."""
    global _encoder
    from resemblyzer import VoiceEncoder, preprocess_wav

    with _encoder_lock:
        if _encoder is None:
            try:
                import torch
                torch.set_num_threads(max(1, min(2, (torch.get_num_threads() or 2))))
            except Exception:
                pass
            _encoder = VoiceEncoder(device="cpu", verbose=False)

    samples = np.asarray(pcm)
    if samples.ndim > 1:
        samples = samples.reshape(-1)
    if samples.dtype.kind in "iu":
        samples = samples.astype(np.float32) / 32768.0
    else:
        samples = samples.astype(np.float32)
    if samples.size < SAMPLE_RATE:
        raise ValueError("Speak for at least one second so the voice can be matched.")
    if float(np.sqrt(np.mean(samples * samples))) < 0.004:
        raise ValueError("The recording was too quiet. Check the microphone and try again.")

    prepared = preprocess_wav(samples, source_sr=SAMPLE_RATE)
    if prepared.size < SAMPLE_RATE:
        raise ValueError("Not enough clear speech was recorded. Try again in a quiet room.")
    vector = np.asarray(_encoder.embed_utterance(prepared), dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    if not norm:
        raise ValueError("The speaker model returned an empty voice profile.")
    vector /= norm
    return vector.tolist()


def _similarity(first, second) -> float:
    a = np.asarray(first, dtype=np.float32).reshape(-1)
    b = np.asarray(second, dtype=np.float32).reshape(-1)
    if not a.size or a.size != b.size:
        return -1.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom else -1.0


class VoiceGate:
    """Non-blocking mic gate. Its worker verifies complete utterances locally."""

    def __init__(self, profile, on_match: Callable[[list[np.ndarray]], None],
                 logger: Callable[[str], None] = print,
                 threshold: float = MATCH_THRESHOLD):
        self._profile = list(profile) if isinstance(profile, (list, tuple)) else []
        self._on_match = on_match
        self._logger = logger
        self._threshold = float(threshold)
        self._queue: queue.Queue = queue.Queue(maxsize=160)
        self._profile_lock = threading.Lock()
        self._warned_empty = False
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="DevilVoiceGate")
        self._thread.start()

    @property
    def has_profile(self) -> bool:
        with self._profile_lock:
            return bool(self._profile)

    def set_profile(self, profile) -> None:
        with self._profile_lock:
            self._profile = list(profile or [])
        self._warned_empty = False

    def feed(self, samples) -> None:
        """Copy a microphone frame into a bounded queue; never block the mic."""
        try:
            frame = np.asarray(samples, dtype=np.int16).reshape(-1).copy()
            if frame.size:
                self._queue.put_nowait(frame)
        except queue.Full:
            pass
        except Exception as exc:
            self._logger(f"Voice lock: audio frame skipped ({exc}).")

    def feed_bytes(self, data: bytes) -> None:
        try:
            self.feed(np.frombuffer(data, dtype=np.int16))
        except Exception:
            pass

    def _finish(self, frames: list[np.ndarray], speech_ms: float) -> None:
        if speech_ms < 850:
            return
        with self._profile_lock:
            profile = list(self._profile)
        if not profile:
            if not self._warned_empty:
                self._logger(
                    "AUTH: Voice lock is on, but no profile is enrolled. "
                    "Open CUSTOMISE and choose ENROLL MY VOICE.")
                self._warned_empty = True
            return
        try:
            pcm = np.concatenate(frames)
            vector = make_embedding(pcm)
            score = _similarity(profile, vector)
            if score >= self._threshold:
                self._on_match(frames)
            else:
                self._logger("AUTH: Speaker did not match the enrolled voice; audio discarded.")
        except Exception as exc:
            self._logger(f"AUTH: Voice check failed closed — {exc}")

    def _run(self) -> None:
        preroll: deque[np.ndarray] = deque(maxlen=5)
        frames: list[np.ndarray] = []
        speech_ms = quiet_ms = 0.0
        noise_floor = 0.002
        active = False

        while True:
            frame = self._queue.get()
            if frame is None:
                return
            duration_ms = frame.size * 1000.0 / SAMPLE_RATE
            floats = frame.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(floats * floats))) if floats.size else 0.0
            threshold = max(noise_floor * 3.5, 0.004)

            if rms >= threshold:
                if not active:
                    frames = list(preroll)
                    speech_ms = 0.0
                    quiet_ms = 0.0
                    active = True
                frames.append(frame)
                speech_ms += duration_ms
                quiet_ms = 0.0
            else:
                noise_floor += (rms - noise_floor) * (0.03 if rms < noise_floor else 0.002)
                if active:
                    frames.append(frame)
                    quiet_ms += duration_ms
                else:
                    preroll.append(frame)

            if active and (quiet_ms >= 600 or speech_ms >= 18000):
                self._finish(frames, speech_ms)
                frames = []
                speech_ms = quiet_ms = 0.0
                active = False
                preroll.clear()
