#!/usr/bin/env python3
"""
Offline voice benchmark (Phase 5 / P5-05). Offscreen: nothing is played on
the speaker and the microphone is not used.

  TTS  renders a fixed sentence with macOS `say` to a temp WAV file and
       reports the real-time factor (synthesis time / audio length) and the
       child's peak RSS.
  STT  only when whisper.cpp and a model are present (see
       core/offline_voice.availability): transcribes the TTS output, reports
       RTF, peak RSS and word error rate against the known sentence.

Nothing is downloaded. Output: JSON on stdout (and --out FILE).
"""
from __future__ import annotations

import argparse
import json
import platform
import resource
import sys
import tempfile
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import offline_voice as ov  # noqa: E402

SENTENCE = ("Emergency stop. What time is it? Please remind me to call the "
            "accountant tomorrow at nine in the morning.")


def _child_peak_mb() -> float:
    kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(kb / (1024 * 1024 if platform.system() == "Darwin" else 1024), 1)


def _wav_seconds(p: Path) -> float:
    with wave.open(str(p)) as w:
        return w.getnframes() / float(w.getframerate())


def wer(ref: str, hyp: str) -> float:
    r = [w.strip(".,?!").lower() for w in ref.split()]
    h = [w.strip(".,?!").lower() for w in hyp.split()]
    d = [[i + j if i * j == 0 else 0 for j in range(len(h) + 1)] for i in range(len(r) + 1)]
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1,
                          d[i - 1][j - 1] + (r[i - 1] != h[j - 1]))
    return round(d[len(r)][len(h)] / max(1, len(r)), 3)


def run() -> dict:
    res: dict = {"machine": platform.machine(), "macos": platform.mac_ver()[0],
                 "availability": ov.availability()}
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "sample.wav"
        if ov.tts_engine():
            t0 = time.perf_counter()
            ok = ov.speak(SENTENCE, out_file=wav)
            dt = time.perf_counter() - t0
            if ok and wav.exists():
                secs = _wav_seconds(wav)
                res["tts"] = {"ok": True, "audio_s": round(secs, 2), "synth_s": round(dt, 2),
                              "rtf": round(dt / secs, 3), "child_peak_rss_mb": _child_peak_mb()}
            else:
                res["tts"] = {"ok": False}
        stt = ov.stt_engine()
        if stt and wav.exists():
            t0 = time.perf_counter()
            text = ov.transcribe(wav)
            dt = time.perf_counter() - t0
            secs = _wav_seconds(wav)
            res["stt"] = {"ok": text is not None, "engine": stt[1].name, "rtf": round(dt / secs, 3),
                          "child_peak_rss_mb": _child_peak_mb(),
                          "wer": wer(SENTENCE, text or ""), "text": text}
        else:
            res["stt"] = {"ok": False, "skipped": "no offline speech recognition installed"}
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    r = run()
    txt = json.dumps(r, indent=2)
    print(txt)
    if a.out:
        a.out.write_text(txt, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
