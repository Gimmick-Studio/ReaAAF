"""Creates the WAV files referenced by tests/test.rpp (mono 24-bit, stereo 16-bit, 4ch float)."""
import os, struct, sys
import numpy as np

def wav(path, ch, bits, flt=False, secs=10, sr=48000):
    t = np.arange(int(secs * sr)) / sr
    data = np.stack([0.3 * np.sin(2 * np.pi * (220 * (c + 1)) * t) for c in range(ch)], 1)
    if flt:
        raw, tag = data.astype('<f4').tobytes(), 3
    elif bits == 16:
        raw, tag = (data * 32767).astype('<i2').tobytes(), 1
    else:
        v = (data * 8388607).astype('<i4'); raw, tag = v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes(), 1
    sb = bits // 8
    fmt = struct.pack('<HHIIHH', tag, ch, sr, sr * ch * sb, ch * sb, bits)
    body = b'WAVE' + b'fmt ' + struct.pack('<I', 16) + fmt + b'data' + struct.pack('<I', len(raw)) + raw
    open(path, 'wb').write(b'RIFF' + struct.pack('<I', len(body)) + body)

d = os.path.join(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(__file__), 'Media')
os.makedirs(d, exist_ok=True)
wav(os.path.join(d, 'dial_mono.wav'), 1, 24)
wav(os.path.join(d, 'amb_stereo.wav'), 2, 16)
wav(os.path.join(d, 'poly_f8.wav'), 4, 32, flt=True)
