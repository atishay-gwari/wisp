# core/tts.py — optional text-to-speech readout of each step.
# Used by: executor/runner.py.

# pyttsx3 uses COM/SAPI on Windows which must be driven from a single
# dedicated thread.  We keep one worker thread alive for the app lifetime
# and feed it text via a queue.  "Latest wins" — if the user moves to the
# next step before the current one finishes reading, the old speech is
# stopped and replaced.

import queue
import threading
from typing import Optional

import config


class TTSReader:
    """
    Singleton TTS engine wrapper.
    Call speak(text) from any thread; the worker handles sequencing.
    """

    def __init__(self):
        self._q:      queue.Queue = queue.Queue()
        self._engine              = None        # set inside worker thread
        self._available           = False
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def speak(self, text: str):
        """Queue text for reading.  Previous unread text is discarded."""
        if not config.TTS_ENABLED or not text.strip():
            return
        # Drain the queue so only the latest item is spoken
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._q.put(text)

    def stop(self):
        """Interrupt current speech immediately."""
        if self._engine and self._available:
            try:
                self._engine.stop()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Worker (dedicated thread — owns the pyttsx3 engine)
    # ------------------------------------------------------------------

    def _worker(self):
        try:
            import pyttsx3
            self._engine = pyttsx3.init()
            self._engine.setProperty("rate", 175)
            self._engine.setProperty("volume", 0.85)
            self._available = True
        except Exception:
            # pyttsx3 not installed or SAPI unavailable — silently drain queue
            while True:
                self._q.get()
            return

        while True:
            text = self._q.get()
            if not text:
                continue
            try:
                self._engine.say(text)
                self._engine.runAndWait()
            except Exception:
                pass


# Module-level singleton
_reader: Optional[TTSReader] = None


def get_reader() -> TTSReader:
    global _reader
    if _reader is None:
        _reader = TTSReader()
    return _reader


def speak(text: str):
    """Convenience function — speaks text if TTS is enabled."""
    get_reader().speak(text)


def stop():
    """Stop current speech."""
    if _reader:
        _reader.stop()
