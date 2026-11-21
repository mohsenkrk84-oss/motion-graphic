"""Synthesize the 60s sound design for the Nemonet video.
No narration: impacts, whooshes, glass clink, bubbling, liquid flow,
heartbeat, transformation blips, ambient documentary music bed.
"""
import numpy as np
from scipy.signal import butter, lfilter
import imageio_ffmpeg, subprocess, os

SR = 44100
DUR = 60.0
rng = np.random.default_rng(42)

def gain_env(n, attack, decay, hold=0.0, hold_end=1.0):
    """simple AD/HD envelope in [0,1], shape (n,)"""
    t = np.arange(n) / SR
    g = np.ones(n)
    na = int(attack * SR)
    if na > 0:
        g[:na] = np.linspace(0, 1, na) ** 2
    return g

def sine_env(n, decay_tau, f0, phase_deg_perm=0):
    t = np.arange(n) / SR
    env = np.exp(-t / decay_tau)
    return np.sin(2 * np.pi * f0 * t) * env

def noise(n):
    return rng.standard_normal(n)

def bandpass(x, f_lo, f_hi, order=4):
    nyq = SR / 2
    b, a = butter(order, [f_lo / nyq, f_hi / nyq], btype="band")
    return lfilter(b, a, x)

def lowpass(x, f_cut, order=4):
    nyq = SR / 2
    b, a = butter(order, f_cut / nyq, btype="low")
    return lfilter(b, a, x)

def highpass(x, f_cut, order=4):
    nyq = SR / 2
    b, a = butter(order, f_cut / nyq, btype="high")
    return lfilter(b, a, x)

def fade_in_out(x, fade_in=0.05, fade_out=0.2):
    n = len(x)
    fi = int(fade_in * SR)
    fo = int(fade_out * SR)
    x = x.copy()
    if fi: x[:fi] *= np.linspace(0, 1, fi)
    if fo and n > fo: x[-fo:] *= np.linspace(1, 0, fo)
    return x

# ---------------- effects ----------------

def impact(dur=0.9, gain=1.0, f0=110, f1=30):
    n = int(dur * SR)
    t = np.arange(n) / SR
    freq = f0 * np.exp(-4.5 * t) + f1
    phase = np.cumsum(freq) / SR * 2 * np.pi
    body = np.sin(phase) * np.exp(-3.2 * t)
    n_ = noise(n)
    thump = lowpass(n_, 240) * np.exp(-7 * t) * 1.4
    # sub sine
    sub = np.sin(2 * np.pi * 38 * t) * np.exp(-2.4 * t) * 0.7
    out = (body * 0.9 + thump + sub)
    return out * gain * fade_in_out(np.ones_like(out), 0.002, 0.08)

def glass_clink(dur=0.35, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    partials = [(2600, 0.9, 0.06), (3900, 0.5, 0.045), (5200, 0.28, 0.035), (7300, 0.15, 0.025)]
    out = np.zeros(n)
    for f, g, tau in partials:
        out += np.sin(2 * np.pi * f * t) * np.exp(-t / tau) * g
    out += highpass(noise(n), 3000) * np.exp(-t * 60) * 1.1   # tick
    return out * gain * fade_in_out(np.ones(n), 0.002, 0.03)

def whoosh(dur=0.8, gain=1.0, f_from=280, f_to=1500):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = f_from + (f_to - f_from) * (t / dur)
    # chunked bandpass with sweeping center
    out = np.zeros(n)
    chunk = int(0.05 * SR)
    for i in range(0, n, chunk):
        seg = noise(min(chunk, n - i))
        tt = i / SR + np.arange(len(seg)) / SR
        f_c = f_from + (f_to - f_from) * (tt / dur)
        f_c = np.mean(f_c)
        for f0 in np.linspace(f_c * 0.7, f_c * 1.4, 3):
            b, a = butter(3, [f0 * 0.7 / (SR/2), f0 * 1.4 / (SR/2)], btype="band")
            out[i:i+len(seg)] += lfilter(b, a, seg) * 0.5
    env = np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 1.5
    return out * env * gain * fade_in_out(np.ones(n), 0.05, 0.08)

def low_whoosh():
    return whoosh(0.5, 0.55, 200, 900)

def bubble(freq=None, dur=0.14, gain=1.0):
    f = freq if freq is not None else rng.uniform(160, 520)
    n = int(dur * SR)
    t = np.arange(n) / SR
    pitch = f * (1 - 0.35 * (t / dur))
    phase = np.cumsum(pitch) / SR * 2 * np.pi
    out = np.sin(phase) * np.exp(-t * 28) * (np.sin(np.pi * t / dur) ** 2)
    out += lowpass(noise(n), 420) * np.exp(-t * 30) * 0.08
    return out * gain

def heartbeat(dur=0.32, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    lub = np.sin(2 * np.pi * 54 * t) * np.exp(-t * 22) * (t < 0.13)
    t2 = t - 0.21
    dub = np.sin(2 * np.pi * 47 * t2) * np.exp(-t2 * 26) * (t2 >= 0) * (t2 < 0.13) * 0.75
    n_ = lowpass(noise(n), 180) * (np.exp(-t * 14) * 0.35)
    return (lub + dub + n_) * gain

def pluck(dur=0.09, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.sin(2 * np.pi * rng.uniform(2400, 3900) * t) * np.exp(-t * 80)
    out += highpass(noise(n), 5000) * np.exp(-t * 120) * 0.5
    return out * gain

def suspense(dur=1.4, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = (np.sin(2 * np.pi * 48 * t) * np.exp(-t * 1.8)
           + np.sin(2 * np.pi * 72.3 * t) * np.exp(-t * 2.4) * 0.6
           + np.sin(2 * np.pi * 96.2 * t) * np.exp(-t * 2.2) * 0.35)
    ping = np.sin(2 * np.pi * 6200 * t) * np.exp(-t * 9) * 0.10
    return (out * 1.1 + ping) * gain * fade_in_out(np.ones(n), 0.02, 0.35)

def mech_impact(dur=0.28, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    phase = np.cumsum(170 * np.exp(-6 * t) + 60) / SR * 2 * np.pi
    body = np.sin(phase) * np.exp(-10 * t)
    click = highpass(noise(n), 2200) * np.exp(-t * 160) * 1.2
    low = np.sin(2 * np.pi * 95 * t) * np.exp(-t * 22) * 0.6
    out = body * 0.7 + click + low
    return out * gain * fade_in_out(np.ones(n), 0.002, 0.05)

def plate_place(dur=0.3, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    thump = lowpass(noise(n), 420) * np.exp(-t * 18) * 1.5
    rim = np.sin(2 * np.pi * 3300 * t) * np.exp(-t * 42) * 0.22
    return (thump + rim) * gain * fade_in_out(np.ones(n), 0.002, 0.06)

def logo_chime(dur=1.6, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    partials = [(784, 0.7, 0.55), (1175, 0.42, 0.7), (1568, 0.22, 0.8)]
    out = np.zeros(n)
    for f, g, tau in partials:
        out += np.sin(2 * np.pi * f * t) * np.exp(-t / tau) * g
    out += highpass(noise(n), 5200) * np.exp(-t * 4) * 0.02
    return out * gain * fade_in_out(np.ones(n), 0.06, 0.7)

def flow(dur=6.0, gain=1.0):
    """looping-friendly liquid flow"""
    n = int(dur * SR)
    t = np.arange(n) / SR
    m = np.zeros(n)
    m += 0.4 + 0.25 * np.sin(2 * np.pi * 0.5 * t + 1.2)
    m += 0.15 * np.sin(2 * np.pi * 1.35 * t)
    m = np.maximum(m, 0.05)
    x = lowpass(noise(n), 700) * m
    x *= 1.1
    return x * gain * fade_in_out(np.ones(n), 0.1, 0.6)

def music_bed(dur=60.0, gain=1.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    # chord: C3 E3 G3 B3 + C4
    chords = [130.81, 164.81, 196.00, 246.94, 261.63]
    out = np.zeros(n)
    for i, f in enumerate(chords):
        for det in (0.6, -0.6):
            out += np.sin(2 * np.pi * f * (1 + det / 1000) * t) * (0.30 - i * 0.035)
    out *= 0.16
    # gentle pad swells
    swell = 0.5 + 0.5 * np.sin(2 * np.pi * t / 17.0 + 1.1)
    out *= (0.55 + 0.45 * swell)
    # slow low pulse
    out += np.sin(2 * np.pi * 32.7 * t) * 0.10 * (0.6 + 0.4 * np.sin(2 * np.pi * t / 11.4))
    # rising tension 17-41s (band brightness shimmer)
    tension = np.clip((t - 17) / 8.0, 0.0, 1.0) * np.clip((41 - t) / 7.0, 0.0, 1.0)
    hm = t
    hum = (np.sin(2 * np.pi * 392 * hm) * 0.16
           + np.sin(2 * np.pi * 587.33 * hm) * 0.10) * tension
    out = out + hum * 0.35
    # resolve 51+
    resolve = np.clip((t - 51) / 4.0, 0.0, 1.0)
    out = out * (1 - 0.55 * resolve)
    # structure envelope
    env = np.ones(n)
    env[:int(1.5 * SR)] = np.linspace(0, 1, int(1.5 * SR)) ** 2
    env[int(57 * SR):] = np.linspace(1, 0, n - int(57 * SR)) ** 2
    out *= env * gain
    return out

# ---------------- assembly ----------------

def place(buffer, t_offset, duration, gain=1.0):
    n = min(buffer.shape[0], int(duration * SR))
    start = int(t_offset * SR)
    end = min(start + n, int(DUR * SR))
    if end <= start:
        return
    seg = buffer[: end - start]
    buf = np.zeros(int(DUR * SR))
    return buf

# -> simpler: build via list of (start, audio)
def mix_all():
    n = int(DUR * SR)
    mix = np.zeros((n, 2))

    def add(audio, t_off, g=1.0, pan=0.0):
        """add mono audio to stereo mix with optional stereo pan -1..1"""
        start = int(t_off * SR)
        end = start + len(audio)
        if start >= n:
            return
        end = min(end, n)
        seg = audio[: end - start]
        if len(seg) == 0:
            return
        l = np.cos((pan * 0.5 + 0.5) * np.pi / 2) * g
        r = np.sin((pan * 0.5 + 0.5) * np.pi / 2) * g
        mix[start:end, 0] += seg * l
        mix[start:end, 1] += seg * r

    music = music_bed()
    mix[:, 0] += music * 0.95
    mix[:, 1] += music * 0.95

    # scene 1
    add(impact(1.0, 1.35), 0.05, 1.0)                  # deep cinematic impact
    add(glass_clink(0.35, 0.85), 2.05, 1.0, pan=0.35) # glass clink
    add(low_whoosh(), 4.55, 0.8, pan=-0.2)             # spin whoosh
    add(suspense(1.4, 0.9), 5.5, 1.0)                  # suspense hit at question mark

    # scene 2 transition
    add(whoosh(0.9, 1.1), 8.0, 1.0)                    # circular zoom whoosh
    add(mech_impact(0.28, 1.15), 9.35, 1.0)            # mechanical typography impact
    add(flow(4.0, 0.10), 10.2, 1.0)                    # subtle biological bubbling bed
    for i, tt in enumerate(np.linspace(9.8, 13.5, 9)):
        add(bubble(None, 0.14, 0.5), tt, 1.0)

    # scene 3
    add(whoosh(0.8, 0.9), 17.0, 1.0)                   # transition whoosh
    for i, tt in enumerate(np.linspace(18.2, 29.2, 22)):
        add(bubble(None, 0.13, 0.34), tt, 1.0)         # microscopic bubbling
    add(pluck(0.09, 0.55), 19.1)                       # carbs label pinned
    add(pluck(0.09, 0.5), 23.0)                        # fermentation
    add(pluck(0.09, 0.5), 26.9)                        # ethanol
    add(pluck(0.06, 0.4), 24.6)
    add(pluck(0.06, 0.4), 28.1)

    # scene 4
    add(whoosh(0.8, 0.9), 30.0, 1.0)                   # transition
    add(flow(9.5, 0.55), 30.8, 1.0)                    # flowing blood
    add(impact(0.35, 0.8), 30.5, 1.0)                  # low cinematic impact
    add(whoosh(0.6, 0.7), 35.55, 1.0)                  # silhouette transition
    # heartbeat bed 32.2-40.8
    bt = 32.4
    while bt < 40.6:
        add(heartbeat(0.32, 0.95), bt, 1.0)
        bt += 0.78
    add(impact(0.55, 1.1), 37.7, 1.0)                  # dizziness
    add(mech_impact(0.28, 0.9), 39.0, 1.0)             # balance
    add(mech_impact(0.28, 0.9), 40.05, 1.0)            # blur

    # scene 5
    add(whoosh(0.8, 0.85), 41.0, 1.0)                  # transition
    add(plate_place(0.3, 1.1), 41.5, 1.0)              # plate placement
    add(low_whoosh(), 44.4, 0.6, pan=0.2)              # food movement
    add(whoosh(0.7, 0.75), 46.6, 1.0)                  # transition to intestines
    add(suspense(1.1, 0.75), 46.8, 1.0)                # suspense accent
    add(pluck(0.06, 0.45), 47.3)
    add(pluck(0.06, 0.45), 47.8)

    # scene 6
    add(whoosh(0.9, 0.75), 51.0, 1.0)                  # closing transition
    add(impact(1.1, 1.0), 52.0, 1.0)                   # soft cinematic impact
    add(logo_chime(1.7, 0.9), 57.6, 1.0)               # logo reveal
    add(impact(0.9, 0.85), 59.2, 1.0)                  # final gentle impact

    return mix

def main():
    mix = mix_all()
    # normalize
    peak = np.max(np.abs(mix))
    if peak > 0:
        mix = mix / peak * 0.92
    out = os.path.join("out", "soundtrack.wav")
    os.makedirs("out", exist_ok=True)
    from scipy.io.wavfile import write
    wav = (mix * 32767).astype(np.int16)
    write(out, SR, wav)
    print("wrote", out, "duration", DUR, "peak", peak)

if __name__ == "__main__":
    main()
