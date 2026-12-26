"""MP3s for synthetic classroom words only."""
import base64
from pathlib import Path

from core import stable_word_id

ROOT = Path(__file__).with_name("demo_audio")


def clip(data, word):
    path = ROOT / (stable_word_id(word) + ".mp3")
    if path.is_file():
        return path.read_bytes()
    saved = data.get("voice", {}).get(word)
    if saved:
        return base64.b64decode(saved)
    from gtts import gTTS, gTTSError
    try:
        audio = b"".join(gTTS(word, lang="zh-TW", timeout=8).stream())
    except (gTTSError, OSError, ValueError, AssertionError):
        audio = b""
    if not audio.startswith((b"ID3", b"\xff\xf3", b"\xff\xfb", b"\xff\xf2")):
        raise ValueError("Google 語音生成失敗，請稍後再試。原教材不變。")
    return audio


def prepare(data, rows):
    # Keep older recordings for in-progress lessons after a revision.
    voices = data.setdefault("voice", {})
    for word, *_ in rows:
        if not (ROOT / (stable_word_id(word) + ".mp3")).is_file() and word not in voices:
            voices[word] = base64.b64encode(clip(data, word)).decode("ascii")
