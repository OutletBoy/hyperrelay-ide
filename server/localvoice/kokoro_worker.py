"""The PC voice's engine process. NOT imported by HyperRelay.

It runs under the ENGINE's own Python (``<engine folder>/venv``), never the
IDE's, started by ``server/localvoice/engine.py`` when a voice is first
needed and stopped when the IDE exits or the voice sits unused.

It opens no network port at all: requests arrive on stdin and audio leaves
on stdout, so nothing on the PC, the network or the phone can reach it
except the IDE that started it. (The plan asked for 127.0.0.1 only; a pipe
is narrower still.) When stdin closes -- the IDE exited, or was killed --
the loop below reads end-of-file and the process ends by itself.

Protocol, one request at a time:
    start  -> {"ready": true, "voices": N}           (one JSON line)
    ask    <- {"text": "...", "voice": "af_heart", "speed": 1.0, "lang": "en-us"}
    answer -> {"ok": true, "bytes": N, "seconds": S}  then N bytes of WAV
           or {"ok": false, "error": "plain words"}
Audio is made in memory and written to the pipe; nothing touches the disk
(plan D8).

Only the standard library, numpy and kokoro_onnx: this file must run on the
engine's Python 3.12 as it is installed.
"""
import io
import json
import sys
import wave


def _wav_bytes(samples, rate):
    import numpy as np
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(rate))
        out.writeframes(pcm)
    return buf.getvalue()


def _send(pipe, header, body=b""):
    pipe.write((json.dumps(header) + "\n").encode("utf-8"))
    if body:
        pipe.write(body)
    pipe.flush()


def main(argv):
    pipe = sys.stdout.buffer
    # Anything a library prints must not land in the audio stream.
    sys.stdout = sys.stderr
    try:
        from kokoro_onnx import Kokoro
        engine = Kokoro(argv[1], argv[2])
        voices = set(engine.get_voices())
    except Exception as exc:  # noqa: BLE001 - reported to the IDE, then exit
        _send(pipe, {"ready": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 1
    _send(pipe, {"ready": True, "voices": len(voices)})
    for line in sys.stdin.buffer:
        try:
            ask = json.loads(line.decode("utf-8"))
            voice = str(ask.get("voice") or "")
            if voice not in voices:
                _send(pipe, {"ok": False, "error": "That voice is not in the voice file."})
                continue
            samples, rate = engine.create(
                str(ask.get("text") or ""), voice=voice,
                speed=float(ask.get("speed") or 1.0), lang=str(ask.get("lang") or "en-us"))
            body = _wav_bytes(samples, rate)
            _send(pipe, {"ok": True, "bytes": len(body), "seconds": round(len(samples) / rate, 3)}, body)
        except Exception as exc:  # noqa: BLE001 - one bad sentence never ends the engine
            _send(pipe, {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
