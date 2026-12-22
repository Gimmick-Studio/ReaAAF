"""Minimal WAV / RF64 / BW64 reader and mono writer (no external deps except optional numpy)."""
import os
import struct

WAVE_FORMAT_PCM = 1
WAVE_FORMAT_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE


class WavInfo(object):
    def __init__(self, path):
        self.path = path
        self.channels = 0
        self.rate = 0
        self.bits = 0
        self.fmt_tag = 0
        self.block_align = 0
        self.data_offset = 0
        self.data_size = 0
        self.fmt_chunk = b""
        self.bext = None
        self.time_reference = 0
        self._parse()

    @property
    def is_float(self):
        return self.fmt_tag == WAVE_FORMAT_FLOAT

    @property
    def frames(self):
        return self.data_size // self.block_align if self.block_align else 0

    @property
    def sample_bytes(self):
        return self.block_align // self.channels if self.channels else 0

    def _parse(self):
        with open(self.path, "rb") as f:
            riff = f.read(12)
            if len(riff) < 12 or riff[8:12] not in (b"WAVE",) or riff[0:4] not in (b"RIFF", b"RF64", b"BW64"):
                raise ValueError("not a WAV file")
            ds64_data = None
            fsize = os.path.getsize(self.path)
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                cid, size = hdr[:4], struct.unpack("<I", hdr[4:])[0]
                pos = f.tell()
                if cid == b"ds64":
                    d = f.read(size)
                    ds64_data = struct.unpack_from("<Q", d, 8)[0]
                elif cid == b"fmt ":
                    d = f.read(size)
                    self.fmt_chunk = d
                    tag, ch, rate, _bps, align, bits = struct.unpack_from("<HHIIHH", d, 0)
                    if tag == WAVE_FORMAT_EXTENSIBLE and size >= 40:
                        sub = struct.unpack_from("<H", d, 24)[0]
                        tag = sub
                    self.fmt_tag, self.channels, self.rate = tag, ch, rate
                    self.block_align, self.bits = align, bits
                elif cid == b"bext":
                    d = f.read(size)
                    self.bext = d
                    if len(d) >= 346:
                        lo, hi = struct.unpack_from("<II", d, 338)
                        self.time_reference = lo + (hi << 32)
                elif cid == b"data":
                    self.data_offset = pos
                    if size == 0xFFFFFFFF and ds64_data is not None:
                        size = ds64_data
                    self.data_size = min(size, fsize - pos)
                    if self.fmt_chunk:
                        # we do not need anything after data in practice
                        pass
                    f.seek(pos + size + (size & 1))
                    continue
                f.seek(pos + size + (size & 1))
        if not self.channels or not self.block_align or not self.data_offset:
            raise ValueError("incomplete WAV header")
        if self.fmt_tag not in (WAVE_FORMAT_PCM, WAVE_FORMAT_FLOAT):
            raise ValueError("unsupported WAV encoding (tag %d)" % self.fmt_tag)

    def summary(self):
        """RIFF/WAVE header + fmt chunk, as used in a WAVEDescriptor Summary."""
        fmt = self.fmt_chunk
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
        return bytearray(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + min(self.data_size, 0xFFFFFFF0)) + body)

    def iter_blocks(self, frames_per_block=48000, start=0, count=None):
        """Yields raw interleaved byte blocks, optionally a frame range."""
        step = frames_per_block * self.block_align
        start = max(0, min(int(start), self.frames))
        if count is None:
            count = self.frames - start
        count = max(0, min(int(count), self.frames - start))
        with open(self.path, "rb") as f:
            f.seek(self.data_offset + start * self.block_align)
            left = count * self.block_align
            while left > 0:
                d = f.read(min(step, left))
                if not d:
                    break
                left -= len(d)
                yield d


def _np():
    import numpy
    return numpy


def deinterleave(info, data, channel, to_int24=False):
    """Return mono bytes of channel (0-based). If to_int24, convert any format to 16/24-bit int PCM.
    Returns (bytes, bits, is_float)."""
    np = _np()
    sb = info.sample_bytes
    n = len(data) // info.block_align
    arr = np.frombuffer(data[: n * info.block_align], dtype=np.uint8).reshape(n, info.channels, sb)[:, channel, :]
    bits, flt = info.bits, info.is_float
    if not to_int24:
        return arr.tobytes(), bits, flt
    if not flt and sb in (2, 3):
        return arr.tobytes(), sb * 8, False
    raw = np.ascontiguousarray(arr).reshape(-1)
    if flt:
        x = np.frombuffer(raw.tobytes(), dtype="<f4" if sb == 4 else "<f8").astype(np.float64)
        v = np.clip(np.round(x * 8388607.0), -8388608, 8388607).astype("<i4")
    elif sb == 4:
        v = (np.frombuffer(raw.tobytes(), dtype="<i4") >> 8).astype("<i4")
    elif sb == 1:
        v = ((np.frombuffer(raw.tobytes(), dtype=np.uint8).astype(np.int32) - 128) << 16).astype("<i4")
    else:
        raise ValueError("unsupported sample size")
    b = v.view(np.uint8).reshape(-1, 4)[:, :3]
    return b.tobytes(), 24, False


def write_mono_wav(dst, info, channel, bext=None, start=0, count=None):
    """Write channel (0-based) of info into a mono WAV at dst, same sample format.
    start/count select a frame range; the BWF time reference is moved accordingly."""
    sb = info.sample_bytes
    tag = WAVE_FORMAT_FLOAT if info.is_float else WAVE_FORMAT_PCM
    fmt = struct.pack("<HHIIHH", tag, 1, info.rate, info.rate * sb, sb, info.bits)
    if count is None:
        count = info.frames - start
    if bext and len(bext) >= 346 and start:
        bext = bytearray(bext)
        tr = info.time_reference + int(start)
        struct.pack_into("<II", bext, 338, tr & 0xFFFFFFFF, tr >> 32)
        bext = bytes(bext)
    total = count * sb
    big = total > 0xFFFFFFF0 - 1024
    with open(dst, "wb") as f:
        f.write((b"RF64" if big else b"RIFF") + struct.pack("<I", 0xFFFFFFFF if big else 0) + b"WAVE")
        if big:
            f.write(b"ds64" + struct.pack("<I", 28) + struct.pack("<QQQI", 0, total, count, 0))
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        if bext:
            f.write(b"bext" + struct.pack("<I", len(bext)) + bext + (b"\0" if len(bext) & 1 else b""))
        f.write(b"data" + struct.pack("<I", 0xFFFFFFFF if big else total))
        for block in info.iter_blocks(start=start, count=count):
            mono, _, _ = deinterleave(info, block, channel)
            f.write(mono)
        if total & 1:
            f.write(b"\0")
        end = f.tell()
        if big:
            f.seek(20)
            f.write(struct.pack("<Q", end - 8))
        else:
            f.seek(4)
            f.write(struct.pack("<I", end - 8))


def interleave(paths, dst):
    """Join mono WAVs (same rate / format) into one multichannel WAV. Returns dst or None."""
    np = _np()
    infos = [WavInfo(p) for p in paths]
    a = infos[0]
    if any(i.channels != 1 or i.rate != a.rate or i.sample_bytes != a.sample_bytes or i.is_float != a.is_float
           for i in infos):
        return None
    n = min(i.frames for i in infos)
    sb, ch = a.sample_bytes, len(infos)
    tag = WAVE_FORMAT_FLOAT if a.is_float else WAVE_FORMAT_PCM
    fmt = struct.pack("<HHIIHH", tag, ch, a.rate, a.rate * sb * ch, sb * ch, a.bits)
    total = n * sb * ch
    big = total > 0xFFFFFFF0 - 1024
    with open(dst, "wb") as f:
        f.write((b"RF64" if big else b"RIFF") + struct.pack("<I", 0xFFFFFFFF if big else 0) + b"WAVE")
        if big:
            f.write(b"ds64" + struct.pack("<I", 28) + struct.pack("<QQQI", 0, total, n, 0))
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        if a.bext:
            f.write(b"bext" + struct.pack("<I", len(a.bext)) + a.bext + (b"\0" if len(a.bext) & 1 else b""))
        f.write(b"data" + struct.pack("<I", 0xFFFFFFFF if big else total))
        gens = [i.iter_blocks(48000, 0, n) for i in infos]
        while True:
            blocks = [next(g, None) for g in gens]
            if any(b is None for b in blocks):
                break
            m = min(len(b) for b in blocks) // sb
            arrs = [np.frombuffer(b[: m * sb], dtype=np.uint8).reshape(m, sb) for b in blocks]
            f.write(np.stack(arrs, axis=1).tobytes())
        if total & 1:
            f.write(b"\0")
        end = f.tell()
        if big:
            f.seek(20)
            f.write(struct.pack("<Q", end - 8))
        else:
            f.seek(4)
            f.write(struct.pack("<I", end - 8))
    return dst
