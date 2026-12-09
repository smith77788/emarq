#!/usr/bin/env python3
"""Local Whisper transcription for lead voice messages (no external API).

Usage: transcribe_voice.py <audio_path> [--lang <iso639-1 hint>] [--model small]
Prints one JSON line: {"lang": "<code used>", "text": "<transcript>"}.
Hint = lead's language (from geo / bot UI / detected from texts). Unknown hint → detect,
but limited to hint-family + en (accented English is often misdetected as yoruba/hausa).
"""
import argparse
import json
import sys
import warnings

warnings.filterwarnings("ignore")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("path")
    p.add_argument("--lang", default="")
    p.add_argument("--model", default="small")
    a = p.parse_args()

    import whisper
    from whisper.tokenizer import LANGUAGES

    model = whisper.load_model(a.model)
    hint = (a.lang or "").split("-")[0].lower()
    audio = whisper.pad_or_trim(whisper.load_audio(a.path))
    mel = whisper.log_mel_spectrogram(audio).to(model.device)
    _, probs = model.detect_language(mel)
    cands = {"en", "ru", "uk"}
    if hint in LANGUAGES:
        cands.add(hint)
    lang = max(cands, key=lambda k: probs.get(k, 0.0))
    # free detection only if it's very confident about something outside candidates
    top = max(probs, key=probs.get)
    if top not in cands and probs[top] > 0.9 and top not in ("yo", "ha", "ig", "sn", "sw", "ht"):
        lang = top
    res = model.transcribe(a.path, language=lang, fp16=False, temperature=0,
                           condition_on_previous_text=False)
    print(json.dumps({"lang": lang, "text": res["text"].strip()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
