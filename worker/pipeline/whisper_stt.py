import asyncio
import re
import threading
from io import BytesIO

import numpy as np
import soundfile as sf


class WhisperSTT:
    def __init__(self, model_size: str = "small") -> None:
        self.model_size = model_size
        self._model = None
        self._lock = threading.Lock()

    @property
    def model(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    import whisper

                    self._model = whisper.load_model(self.model_size)
        return self._model

    def _transcribe(self, audio: BytesIO) -> str:
        audio.seek(0)
        samples, _ = sf.read(audio, dtype="float32")
        samples = np.asarray(samples)
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        result = self.model.transcribe(
            samples,
            fp16=False,
            language="en",
            task="transcribe",
            condition_on_previous_text=False,
            verbose=False,
        )
        return result.get("text", "").strip()

    async def transcribe(self, audio: BytesIO) -> str:
        transcript = await asyncio.to_thread(self._transcribe, audio)
        if not transcript:
            raise RuntimeError("Whisper returned an empty transcript")
        return transcript


class CorrectionService:
    def __init__(self) -> None:
        self.replacements = {"Jawa": "Java", "Jaw": "Java", "Possum": "Rossum"}

    def clean(self, text: str) -> str:
        for wrong, right in self.replacements.items():
            text = re.sub(rf"\b{re.escape(wrong)}\b", right, text)
        return " ".join(text.split())
