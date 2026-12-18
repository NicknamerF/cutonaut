import json
import uuid
from contextlib import ExitStack

import numpy as np

from . import __version__
from .common import CutonautError, digest
from .contracts import ENVELOPES
from .curves import values
from .media import ffmpeg, media_input, seconds
from .performance import backend, measured


def amplitude(db):
    return np.power(10., np.asarray(db) / 20)


def pcm_input(path, tl):
    return ["-f", "f32le", "-ar", str(tl.sample_rate), "-ac", str(tl.output["audio_channels"]), "-i", path]


def pcm_output(path, tl):
    return ["-ar", str(tl.sample_rate), "-ac", str(tl.output["audio_channels"]), "-c:a", "pcm_f32le",
            "-f", "f32le", path]


def tempo(rate):
    transforms = []
    while rate < .5:
        transforms.append("atempo=0.5")
        rate *= 2
    while rate > 2:
        transforms.append("atempo=2")
        rate /= 2
    if rate != 1:
        transforms.append(f"atempo={rate:.10g}")
    return transforms


def audio_filter(effect):
    p = effect.get("params", effect)
    kind = effect["type"]
    if kind in {"lowpass", "highpass"}:
        return f"{kind}=f={p['frequency_hz']}:p=2"
    if kind == "eq_band":
        return f"equalizer=f={p['frequency_hz']}:t=q:w={p['q']}:g={p['gain_db']}"
    if kind == "compressor":
        threshold = max(.000976563, amplitude(p["threshold_dbfs"]))
        return (f"acompressor=threshold={threshold}:ratio={p['ratio']}:attack={p['attack_ms']}"
                f":release={p['release_ms']}:makeup={amplitude(p.get('makeup_db', 0))}:knee=2.82843:detection=rms")
    if kind == "pitch_shift":
        return f"rubberband=pitch={2 ** (p['semitones']/12)}"
    if kind == "denoise":
        return f"afftdn=nr={p['strength'] * 12}:nf=-46" if p["strength"] else "anull"
    if kind == "delay":
        times = [p["delay_ms"] * i for i in range(1, 5)]
        gains = [p["mix"] * p["feedback"]**i for i in range(4)]
    elif kind == "reverb":
        times = [round(delay * (.75 + p["room"])) for delay in (19, 31, 47, 71, 103)]
        gains = [p["mix"] * (.45 - .30 * p["damping"]) ** (i / 2 + 1) for i in range(len(times))]
    else:
        raise CutonautError("UNSUPPORTED_OPERATION", kind)
    taps = [(t, g) for t, g in zip(times, gains) if g > 0]
    if not taps:
        return "anull"
    delays = "|".join(str(t) for t, _ in taps)
    decays = "|".join(f"{g:.9f}" for _, g in taps)
    # Headroom before the FFmpeg echo stage keeps the float signal away from filter clipping.
    return f"volume=0.25,aecho=in_gain={1-p['mix']}:out_gain=1:delays={delays}:decays={decays},volume=4"


def segment_audio(item, segment, tl, path, samples):
    rate = float(segment.rate)
    convert = [f"aresample={tl.sample_rate}:async=1:first_pts=0",
               f"aformat=sample_fmts=fltp:channel_layouts={'mono' if tl.output['audio_channels']==1 else 'stereo'}",
               f"apad=whole_dur={seconds(segment.end - segment.start)}",
               f"atrim=duration={seconds(segment.end - segment.start)}"]
    if item.options.get("pitch_mode") == "follow_rate" and rate != 1:
        convert.extend([f"asetrate={round(tl.sample_rate * rate)}", f"aresample={tl.sample_rate}"])
    else:
        convert.extend(tempo(rate))
    gains = item.options.get("stream_gains", {})
    chains = []
    for i, stream in enumerate(item.streams):
        adjustment = [f"volume={gains[stream]}dB"] if gains.get(stream) else []
        chains.append(f"[0:{stream}]{','.join([*convert, *adjustment])}[a{i}]")
    if len(chains) == 1:
        mix = "[a0]"
    else:
        chains.append("".join(f"[a{i}]" for i in range(len(chains))) +
                      f"amix=inputs={len(chains)}:normalize=1:dropout_transition=0[m]")
        mix = "[m]"
    chains.append(f"{mix}apad=whole_len={samples},atrim=end_sample={samples}[out]")
    ffmpeg([*media_input(item.entry["path"], segment.start), "-filter_complex", ";".join(chains),
            "-map", "[out]", *pcm_output(path, tl)])
    if path.stat().st_size != samples * tl.output["audio_channels"] * 4:
        raise CutonautError("AUDIO_SAMPLE_COUNT", f"Incorrect sample count for {item.id}", exit_code=3)


def cached_audio(item, tl, project, work):
    if not item.streams and item.type not in {"tone", "sequence_audio"}:
        return None, False
    segments = [[str(s.start), str(s.duration), str(s.rate), str(s.to_rate)] for s in item.segments]
    effects = [effect for effect in item.options.get("effects", []) if effect["type"] not in ENVELOPES]
    count = tl.sample(item.end) - tl.sample(item.start)
    nested = sequence_key(item.sequence) if item.sequence else None
    parameters = [__version__, "audio-dsp-4", item.type, item.entry["fingerprint"] if item.entry else nested,
                  item.streams, segments, tl.sample_rate, tl.output["audio_channels"], count, effects,
                  item.options.get("tail_ms"), item.options.get("frequency_hz"), item.options.get("pitch_mode")]
    if gains := item.options.get("stream_gains"):
        parameters.append(sorted(gains.items()))
    key = digest(parameters)
    cache = project.root / "cache" / "audio" / (key + ".f32")
    cache.parent.mkdir(exist_ok=True)
    if cache.is_file() and cache.stat().st_size == count * tl.output["audio_channels"] * 4:
        cache.touch()
        return cache, True
    source = work / f"a-{uuid.uuid4().hex}.f32"
    done = 0
    if item.type == "tone":
        ffmpeg(["-f", "lavfi", "-i", f"sine=f={item.options['frequency_hz']}:r={tl.sample_rate}",
                "-af", f"atrim=end_sample={count}", *pcm_output(source, tl)])
    else:
        local = 0
        part = work / "audio-segment.f32"
        with source.open("wb") as file:
            for segment in item.segments:
                local += segment.duration
                boundary = tl.sample(item.start + local) - tl.sample(item.start)
                length = boundary - done
                if length:
                    if item.sequence:
                        section = work / f"seq-{uuid.uuid4().hex}"
                        section.mkdir()
                        first = tl.sample(segment.start)
                        nested_pcm, _ = mix_audio(item.sequence, project, section, first, first + length)
                    else:
                        segment_audio(item, segment, tl, part, length)
                        nested_pcm = part
                    with nested_pcm.open("rb") as stream:
                        while block := stream.read(1024**2):
                            file.write(block)
                    if item.sequence:
                        nested_pcm.unlink()
                    done = boundary
            zeros = bytes(1024**2)
            remaining = (count - done) * tl.output["audio_channels"] * 4
            while remaining > 0:
                amount = min(len(zeros), remaining)
                file.write(zeros[:amount])
                remaining -= amount
        part.unlink(missing_ok=True)
    if effects:
        intermediate = work / "audio-effects.f32"
        chain = ",".join([*(audio_filter(effect) for effect in effects),
                          f"apad=whole_len={count}", f"atrim=end_sample={count}"])
        ffmpeg([*pcm_input(source, tl), "-af", chain, *pcm_output(intermediate, tl)])
        intermediate.replace(source)
    if source.stat().st_size != count * tl.output["audio_channels"] * 4:
        raise CutonautError("AUDIO_SAMPLE_COUNT", f"Incorrect processed sample count for {item.id}", exit_code=3)
    project.assert_stable()
    source.replace(cache)
    return cache, False


def sequence_key(sequence):
    media = []
    for track in sequence.audio:
        for item in track.items:
            if item.entry:
                media.append(item.entry["fingerprint"])
            if item.sequence:
                media.append(sequence_key(item.sequence))
    return digest([sequence.plan, media])


def ramp_up(time, length):
    return np.clip(time / length, 0, 1)


def envelope(item, time):
    cfg = item.options
    band = cfg.get("audio", {})
    duration = float(item.duration)
    gain = amplitude(values(cfg, "audio.gain_db", band.get("gain_db", -18 if item.type == "tone" else 0), time))
    fade = min(5, duration / 2)
    gain = gain * ramp_up(time, fade) * ramp_up(duration - time, fade)
    for interval, length, mode in (
        (time, item.cross_in, item.curve_in), (duration - time, item.cross_out, item.curve_out),
        (time, cfg.get("bed", {}).get("fade_in_ms", 0), "linear"),
        (duration - time, cfg.get("bed", {}).get("fade_out_ms", 0), "linear"),
    ):
        if length:
            factor = ramp_up(interval, float(length))
            gain *= np.sin(np.pi * factor / 2) if mode == "equal_power" else factor
    for effect in cfg.get("effects", ()):
        kind = effect["type"]
        if kind not in ENVELOPES:
            continue
        p = effect.get("params", effect)
        start, end = effect.get("start_ms", 0), effect.get("end_ms", duration)
        progress = ramp_up(time - start, end - start)
        inside = (time >= start) & (time < end)
        edge = min(5, (end - start) / 2)
        softness = ramp_up(time - start, edge) * ramp_up(end - time, edge)
        if kind == "mute":
            gain *= 1 - softness
        elif kind == "gain":
            gain *= amplitude(p["db"] * softness)
        elif kind == "gain_ramp":
            gain *= amplitude((p["from_db"] + (p["to_db"] - p["from_db"]) * progress) * softness)
        elif kind == "fade_audio":
            progress = progress if p["direction"] == "in" else 1 - progress
            factor = np.sin(np.pi * progress / 2) if p.get("curve") == "equal_power" else progress
            gain *= np.where(inside, factor, 1)
    return gain


@measured("audio_mix")
def mix_audio(tl, project, work, start_sample, end_sample, stems=()):
    backend("audio_mix", "numpy_cpu")
    channels = tl.output["audio_channels"]
    tracks = []
    hits = 0
    built = 0
    uses_ducking = any("ducking" in bus for bus in tl.buses.values())
    block_size = tl.sample_rate // (20 if uses_ducking else 4)
    preroll, mix_end = start_sample, end_sample
    if uses_ducking:
        preroll = max(0, start_sample - 22 * tl.sample_rate) // block_size * block_size
        last = tl.sample(tl.frame_time(tl.frame(tl.duration)))
        mix_end = max(end_sample, min(last, (end_sample + block_size - 1) // block_size * block_size))
    for track in tl.audio:
        entries = []
        for item in track.items:
            start, end = tl.sample(item.start), tl.sample(item.end)
            if end <= preroll or start >= mix_end:
                continue
            path, hit = cached_audio(item, tl, project, work)
            if path:
                entries.append((item, start, end, path))
                hits += hit
                built += not hit
        tracks.append((track, entries))
    pcm = work / "premaster.f32"
    state = {key: 1. for key in tl.buses}
    with ExitStack() as stack:
        output = stack.enter_context(pcm.open("wb"))
        stem_files = [(spec["bus_ids"], stack.enter_context((work / f"stem-{spec['artifact_id']}.f32").open("wb")))
                      for spec in stems]
        for pos in range(preroll, mix_end, block_size):
            high = min(mix_end, pos + block_size)
            size = high - pos
            buses = {bus: np.zeros((size, channels), dtype=np.float64) for bus in ("master", *tl.buses)}
            time = np.arange(pos, high, dtype=np.float64) * 1000 / tl.sample_rate
            for track, items in tracks:
                signal = np.zeros_like(buses["master"])
                for item, start, end, path in items:
                    if start >= high or end <= pos:
                        continue
                    begin, stop = max(start, pos), min(end, high)
                    data = np.fromfile(path, dtype="<f4", count=(stop - begin) * channels,
                                       offset=(begin - start) * channels * 4).reshape(-1, channels)
                    local = time[begin-pos:stop-pos] - float(item.start)
                    data *= envelope(item, local)[:, None]
                    if channels == 2:
                        pan = values(item.options, "audio.pan", item.options.get("audio", {}).get("pan", 0), local)
                        data[:, 0] *= 1 - np.maximum(0, pan)
                        data[:, 1] *= 1 + np.minimum(0, pan)
                    signal[begin-pos:stop-pos] += data
                gain = amplitude(values(track.options, "gain_db", track.options.get("gain_db", 0), time))
                buses[track.options.get("bus_id", "master")] += signal * np.asarray(gain)[..., None]
            for bus, cfg in tl.buses.items():
                gain = amplitude(values(cfg, "gain_db", cfg.get("gain_db", 0), time))
                buses[bus] *= np.asarray(gain)[..., None]
            for bus, cfg in tl.buses.items():
                if duck := cfg.get("ducking"):
                    level = float(np.sqrt(np.mean(buses[duck["trigger_bus_id"]] ** 2)))
                    target = float(amplitude(duck["attenuation_db"])) if level >= amplitude(duck["threshold_dbfs"]) else 1.
                    ms = duck["attack_ms"] if target < state[bus] else duck["release_ms"]
                    decay = np.exp(-np.arange(1, size + 1) * 1000 / (tl.sample_rate * ms))
                    curve = target + (state[bus] - target) * decay
                    state[bus] = curve[-1]
                    buses[bus] *= curve[:, None]
                buses["master"] += buses[bus]
            if high > start_sample:
                skip = max(0, start_sample - pos)
                take = min(size, end_sample - pos)
                output.write(buses["master"][skip:take].astype("<f4").tobytes())
                for names, file in stem_files:
                    section = sum(buses[name][skip:take] for name in names)
                    file.write(section.astype("<f4").tobytes())
    return pcm, {"audio_hits": hits, "audio_built": built}


@measured("loudness_measurement")
def loudness(args, preparation=None):
    prefilter = preparation + "," if preparation else ""
    _, _, log = ffmpeg([*args, "-vn", "-af",
                        prefilter + "loudnorm=I=-16:LRA=11:TP=-1.5:print_format=json",
                        "-f", "null", "-"], level="info")
    try:
        data = json.loads(log[log.rindex("{"):log.rindex("}") + 1])
        def metric(name):
            value = float(data[name])
            return value if np.isfinite(value) else None
        return {"lufs": metric("input_i"), "true_peak_dbtp": metric("input_tp"), "lra": metric("input_lra")}
    except (ValueError, KeyError) as error:
        raise CutonautError("LOUDNESS_MEASURE", "FFmpeg loudnorm did not return valid measurements", exit_code=3) from error


def master_filter(gain, limit, sample_rate, limiter):
    chain = f"volume={gain:.6f}dB"
    if limiter:
        chain += (f",aresample=192000,alimiter=limit={amplitude(limit):.9f}:attack=5:release=50:"
                  f"level=0:latency=1,aresample={sample_rate}")
    return chain


@measured("audio_mastering")
def measure_master(tl, pcm, output, encode):
    """Use the same gain, limiter and decoded AAC QC for delivery and audio preflight."""
    from .timeline import require
    from .media import hardware

    backend("audio_mastering", "ffmpeg_cpu")
    filters = hardware()["filters"]
    require("loudnorm" in filters, "FILTER_UNAVAILABLE", "FFmpeg needs loudnorm for true-peak QC")
    config = tl.plan.get("master_audio", {})
    normal = config.get("normalization", "two_pass") == "two_pass"
    limiter = config.get("limiter", True)
    require(not limiter or "alimiter" in filters, "FILTER_UNAVAILABLE", "FFmpeg needs alimiter for mastering")
    target = config.get("target_lufs", -16)
    limit = config.get("true_peak_limit_dbtp", -1.5)
    max_gain = config.get("max_master_gain_db", 6)
    strategy = config.get("peak_strategy", "preserve")
    pre = loudness(pcm_input(pcm, tl))
    output_limit = limit - .15
    headroom = output_limit - pre["true_peak_dbtp"] if pre["true_peak_dbtp"] is not None else None
    requested = target - pre["lufs"] if normal and pre["lufs"] is not None else None
    reasons = []
    gain = 0.
    if requested is not None:
        gain = min(max_gain, requested)
        if gain < requested:
            reasons.append("max_master_gain")
        if strategy == "preserve" and headroom is not None and headroom < gain:
            gain = headroom
            reasons.append("true_peak_headroom")
        if strategy == "limit" and headroom is not None and gain > headroom:
            reasons.append("limiter_engaged_estimate")
    elif normal:
        reasons.append("integrated_loudness_unavailable")
    iterations = 0
    for attempt in range(3):
        iterations += 1
        encode(master_filter(gain, output_limit, tl.sample_rate, limiter))
        final = loudness(media_input(output))
        peak = final["true_peak_dbtp"]
        if (not normal and not limiter) or peak is None or peak <= limit + .2 or attempt == 2:
            break
        trim = peak - limit + .25
        if not normal and limiter:
            output_limit -= trim
        else:
            gain -= trim
        if "decoded_aac_peak_trim" not in reasons:
            reasons.append("decoded_aac_peak_trim")
    if normal and final["lufs"] is not None and abs(final["lufs"] - target) > 1:
        tl.warn("LOUDNESS_TARGET_NOT_REACHED", f"Measured {final['lufs']:.1f} LUFS; target {target} LUFS")
    if (normal or limiter) and peak is not None and peak > limit + .2:
        tl.warn("TRUE_PEAK_TARGET_NOT_REACHED", f"Measured {peak:.2f} dBTP; target at most {limit} dBTP")
    return {
        "status": "silence" if peak is None else ("too_short_or_below_gate" if final["lufs"] is None else "measured"),
        "pre_master_lufs": pre["lufs"], "pre_master_true_peak_dbtp": pre["true_peak_dbtp"],
        "pre_master_lra_lu": pre["lra"], "final_lufs": final["lufs"], "final_true_peak_dbtp": peak,
        "final_lra_lu": final["lra"], "applied_master_gain_db": round(gain, 3),
        "target_lufs": target if normal else None, "true_peak_limit_dbtp": limit if normal or limiter else None,
        "peak_strategy": strategy, "requested_master_gain_db": round(requested, 3) if requested is not None else None,
        "linear_gain_headroom_db": round(headroom, 3) if headroom is not None else None,
        "gain_constraints": reasons, "aac_attempts": iterations,
    }
