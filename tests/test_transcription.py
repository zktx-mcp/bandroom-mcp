"""Source excerpts and local transcription through the project tools, with an isolated substitute for the CLI."""

import io
import struct
import wave
from types import SimpleNamespace
from pathlib import Path

from bandroom import host
from .conftest import call, error, payload, server_of, tool
from .support import chunk, smf
from .waiting.listening import given, refused


IDENTITY = {"engine": "Test build", "commit": "abc", "model": "Test model", "weights": "def"}


def recording():
    fmt = struct.pack("<HHIIHH", 1, 2, 8000, 32000, 4, 16)
    return chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"JUNK", b"private") + chunk(b"data", bytes(range(256)) * 125))


def test_excerpts_are_project_audio_only_and_preserve_frames(empty, monkeypatch):
    ws = empty["ws"]
    path = Path(ws.references_dir) / "source.wav"
    data = recording()
    path.write_bytes(data)
    args = {"path": "references/source.wav", "start": .125, "end": .75}
    said, wav = given(tool(empty, "listen_source", args))
    assert "work" not in said and said["seconds"] == [.125, .75] and b"private" not in wav
    with wave.open(io.BytesIO(wav), mode="rb") as audio:
        assert (audio.getnframes(), audio.getframerate(), audio.getnchannels()) == (5000, 8000, 2)
        assert audio.readframes(5000) == data[-32000:][4000:24000]
    assert not list(Path(ws.exports_dir).iterdir()) and path.read_bytes() == data
    # One channel of IEEE float, brighter than full scale. No gain, clipping or conversion.
    fmt = struct.pack("<HHIIHHH", 3, 1, 8000, 32000, 4, 32, 0)
    samples = struct.pack("<ffff", 0, 1.25, -1.25, 0)
    path.write_bytes(chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", samples)))
    _, wav = given(tool(empty, "listen_source", {**args, "start": 1/8000, "end": 3/8000}))
    assert wav == chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"fact", struct.pack("<I", 2)) + chunk(b"data", samples[4:-4]))
    path.write_bytes(data)
    for edge in (0, .125, 1.1):
        refused(tool(empty, "listen_source", {**args, "end": edge}), "BAD_ARGUMENT")
    outside = Path(ws.root).parent / "outside.wav"
    outside.write_bytes(data)
    refused(tool(empty, "listen_source", {**args, "path": str(outside)}), "BAD_WAV")
    for bad in (data[:-1], data[:20] + b"\x02" + data[21:]):
        path.write_bytes(bad)
        refused(tool(empty, "listen_source", args), "BAD_WAV")
    path.write_bytes(data)
    read = host.read_bytes

    def replaced(*a, **kw):
        result = read(*a, **kw)
        if a[0] == path:
            Path(ws.dot).rename(Path(ws.root) / "gone")
        return result

    monkeypatch.setattr(host, "read_bytes", replaced)
    refused(tool(empty, "listen_source", args), "PROJECT_REPLACED")


def test_run_keeps_each_draft_intact_without_a_song_change(empty, monkeypatch, caplog):
    ws, store = empty["ws"], empty["store"]
    data = recording()
    path = Path(ws.references_dir) / ("é" * 100 + ".wav")
    path.write_bytes(data)
    before = store.state
    parts = {key: {"system": "test", "unready": None, "program": key} for key in ("cli", "weights")}
    monkeypatch.setattr(host, "analysis", lambda **_: {**parts, "identity": IDENTITY})
    midi = smf("00 FF51 03 07a120", "00 90 3c 44 81 5c 80 3c 00", ppq=220)
    runs = []

    def launch(argv, *, cwd, env, timeout):
        runs.append(Path(cwd))
        assert Path(cwd).parent == Path(ws.cache_dir)
        assert set(env.values()) == {str(cwd)} and timeout > 0
        assert argv[0] == "cli" and argv[argv.index("--model") + 1] == "weights"
        assert argv[argv.index("--session-option") + 1] == "dettato.window_hop_sec=2"
        assert (Path(cwd) / argv[argv.index("--audio") + 1]).read_bytes() == data
        (Path(cwd) / argv[argv.index("--out") + 1]).write_bytes(midi)

    monkeypatch.setattr(host, "start_analysis", launch)
    server = server_of(empty)
    args = {"path": str(path)}
    assert error(call(server, "transcribe", {**args, "window_hop_sec": 3}))["code"] == "BAD_ARGUMENT"

    def state():
        return payload(call(server, "get_transcription"))["run"]

    def start_run():
        answer = payload(call(server, "transcribe", args))["run"]
        assert answer == state() and answer["state"] == "running" and "draft" not in answer
        return answer["id"]

    def finish_run(*, timeout=False, closing=False):
        server.calls.analysis.finish(host.Ran(0, None, timeout, b"", "private diagnostics"), SimpleNamespace(aborted=closing))
        return state()

    monkeypatch.setattr(host, "analysis_result", lambda reply: reply)
    assert state() is None
    token = start_run()
    assert error(call(server, "transcribe", args))["code"] == "TRANSCRIPTION_RUNNING"
    assert len(runs) == 1 and payload(tool(empty, "get_transcription"))["run"] is None
    first = finish_run()
    assert first.items() >= IDENTITY.items()
    assert first["id"] == token and first["state"] == "succeeded" and first["notes"] == 1
    assert error(call(server, "transcribe", {"path": "missing.wav"}))["code"] == "BAD_WAV"
    assert first == state()
    start_run()
    second = finish_run()
    assert first["draft"] != second["draft"]
    assert Path(first["draft"]).read_bytes() == Path(second["draft"]).read_bytes() == midi

    for why in (OSError("private path"), RuntimeError("private diagnostic")):
        with monkeypatch.context() as patch:
            def failed(reply):
                raise why
            patch.setattr(host, "analysis_result", failed)
            token = start_run()
            result = finish_run()
            assert result["id"] == token and result["state"] == "failed" and str(why) not in str(result)
            assert str(why) in caplog.text
    start_run()
    assert "timed out" in finish_run(timeout=True)["error"]["message"]
    start_run()
    assert "closed" in finish_run(closing=True)["error"]["message"]
    assert store.state == before and path.read_bytes() == data and all(not p.exists() for p in runs)
    start_run()
    Path(ws.dot).rename(Path(ws.root) / "old")
    server.calls.analysis.finish(host.Ran(0, None, False, b"", ""), SimpleNamespace(aborted=False))
    assert server.calls.analysis.runs["transcription"]["error"]["code"] == "PROJECT_REPLACED"
    assert error(call(server, "get_transcription"))["code"] == "PROJECT_REPLACED"
    assert len(list(Path(ws.exports_dir).iterdir())) == 2


def test_separation_handoff_publication_and_reuse(empty, monkeypatch):
    ws, store = empty["ws"], empty["store"]
    before = store.state
    source = Path(ws.references_dir) / ("a" * 190 + ".wav")
    args = {"path": str(source)}
    server = server_of(empty)
    runs = []

    def parts(*, task):
        data = {k: {"system": "test", "unready": None, "program": task if k == "weights" else k} for k in ("cli", "weights")}
        return {**data, "identity": IDENTITY}

    def launch(argv, *, cwd, env, timeout):
        runs.append((Path(cwd), argv))

    def finish(*, closing=False, timeout=False):
        server.calls.analysis.finish(host.Ran(0, None, timeout, b"", ""), SimpleNamespace(aborted=closing))
        return payload(call(server, "get_separation"))["run"]

    def start():
        run = payload(call(server, "separate_stems", args))["run"]
        assert run["state"] == "running" and run["rate"] == 44100
        return run["id"]

    monkeypatch.setattr(host, "analysis", parts)
    monkeypatch.setattr(host, "start_analysis", launch)
    monkeypatch.setattr(host, "analysis_result", lambda reply: reply)
    source.write_bytes(recording())
    start()
    assert error(call(server, "transcribe", args))["code"] == "SEPARATION_RUNNING"
    assert "closed" in finish(closing=True)["error"]["message"]
    assert len(runs) == 1 and not runs[0][0].exists()
    start()
    assert "conversion timed out" in finish(timeout=True)["error"]["message"]
    assert len(runs) == 2

    def wave_bytes(channels, frames):
        block = 4 * channels
        fmt = struct.pack("<HHIIHHH", 3, channels, 44100, 44100 * block, block, 32, 0)
        return chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", bytes(frames * block)))

    start()
    (runs[-1][0] / "source.wav").write_bytes(wave_bytes(1, 44100))
    failure = finish()
    assert failure["state"] == "failed" and "conversion" in failure["error"]["message"] and len(runs) == 3

    token = start()
    folder, argv = runs[-1]
    assert argv[1].endswith("resample.mjs")
    prepared = wave_bytes(2, 44100)
    (folder / "source.wav").write_bytes(prepared)
    assert finish()["state"] == "running"
    assert runs[-1][0] == folder and (folder / "source.wav").exists()
    _, argv = runs[-1]
    assert argv[argv.index("--model") + 1] == "separation" and argv[argv.index("--out-format") + 1] == "float32"
    output = folder / argv[argv.index("--out-dir") + 1]
    output.mkdir()
    names = ("vocals", "drums", "bass", "other")
    for name in names:
        (output / (name + ".wav")).write_bytes(prepared if name != "other" else wave_bytes(2, 44099))
    failed = finish()
    assert failed["id"] == token and failed["state"] == "failed" and not folder.exists()
    assert not list(Path(ws.exports_dir).iterdir())

    mono = wave_bytes(1, 4410)
    source.write_bytes(mono)
    token = start()
    folder, argv = runs[-1]
    assert "--out-dir" in argv and (folder / "source.wav").read_bytes() == mono
    (folder / "stems").mkdir()
    for name in names:
        (folder / "stems" / (name + ".wav")).write_bytes(mono)
    with monkeypatch.context() as patch:
        def fail_removal(_):
            raise OSError("private cleanup failure")
        patch.setattr(host, "remove_tree", fail_removal)
        done = finish()
    assert done["state"] == "succeeded" and "could not be removed" in str(done["warnings"])
    assert "private cleanup failure" not in str(done)
    assert set(done["stems"]) == set(names)
    for name, saved in done["stems"].items():
        assert Path(saved).stem.startswith("aaa") and Path(saved).stem.endswith(f".{name}.{token}")
        assert Path(saved).read_bytes() == mono
    chosen = Path(done["stems"]["bass"])
    payload(call(server, "transcribe", {"path": str(chosen)}))
    folder, argv = runs[-1]
    assert argv[argv.index("--model") + 1] == "transcription" and (folder / "source.wav").read_bytes() == mono
    (folder / "draft.mid").write_bytes(smf("00 90 3c 44 81 5c 80 3c 00"))
    assert finish() == done
    draft = payload(call(server, "get_transcription"))["run"]
    assert Path(draft["draft"]).name.startswith(chosen.stem + ".transcription-")
    assert source.read_bytes() == mono and store.state == before
