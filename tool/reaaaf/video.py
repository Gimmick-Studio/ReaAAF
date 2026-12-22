"""Linked video for AAF: probe a video file and create the mobs that reference it."""
import json
import os
import shutil
import struct
import subprocess
from fractions import Fraction

import aaf2

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif")
VIDEO_EXT = IMAGE_EXT + (".mov", ".mp4", ".m4v", ".mxf", ".avi", ".mkv", ".mts", ".m2ts", ".mpg", ".mpeg", ".webm", ".wmv")


def is_video_path(p):
    return bool(p) and p.lower().endswith(VIDEO_EXT)


# ---------------------------------------------------------------- probing
def _atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        hsize = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hsize = 16
        elif size == 0:
            size = end - pos
        if size < hsize:
            return
        yield typ, pos + hsize, pos + size
        pos += size


def probe_mp4(path):
    """(width, height, fps Fraction, frames) from a MOV/MP4 header, or None."""
    with open(path, "rb") as f:
        end = os.path.getsize(path)
        for typ, a, b in _atoms(f, 0, end):
            if typ != b"moov":
                continue
            for t2, a2, b2 in _atoms(f, a, b):
                if t2 != b"trak":
                    continue
                w = h = 0
                handler = None
                timescale = duration = 0
                delta = count = 0
                for t3, a3, b3 in _atoms(f, a2, b2):
                    if t3 == b"tkhd":
                        f.seek(b3 - 8)
                        w, h = struct.unpack(">II", f.read(8))
                        w, h = w >> 16, h >> 16
                    elif t3 == b"mdia":
                        for t4, a4, b4 in _atoms(f, a3, b3):
                            if t4 == b"hdlr":
                                f.seek(a4 + 8)
                                handler = f.read(4)
                            elif t4 == b"mdhd":
                                f.seek(a4)
                                ver = f.read(1)[0]
                                if ver == 1:
                                    f.seek(a4 + 20)
                                    timescale, duration = struct.unpack(">IQ", f.read(12))
                                else:
                                    f.seek(a4 + 12)
                                    timescale, duration = struct.unpack(">II", f.read(8))
                            elif t4 == b"minf":
                                for t5, a5, b5 in _atoms(f, a4, b4):
                                    if t5 != b"stbl":
                                        continue
                                    for t6, a6, b6 in _atoms(f, a5, b5):
                                        if t6 == b"stts":
                                            f.seek(a6 + 4)
                                            n = struct.unpack(">I", f.read(4))[0]
                                            for _ in range(n):
                                                c, d = struct.unpack(">II", f.read(8))
                                                if not delta:
                                                    delta = d
                                                count += c
                if handler == b"vide" and w and h and timescale:
                    fps = Fraction(timescale, delta) if delta else Fraction(25)
                    frames = count or int(Fraction(duration, timescale) * fps)
                    return w, h, fps, frames
    return None


def probe_image(path):
    """(width, height) of a PNG / JPEG, or None."""
    with open(path, "rb") as f:
        head = f.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", head[16:24])
        if head[:2] == b"\xff\xd8":
            f.seek(2)
            while True:
                b = f.read(4)
                if len(b) < 4 or b[0] != 0xFF:
                    return None
                marker, size = b[1], struct.unpack(">H", b[2:4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    d = f.read(5)
                    h, w = struct.unpack(">HH", d[1:5])
                    return w, h
                f.seek(size - 2, 1)
    return None


def ffprobe(path):
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
                             capture_output=True, timeout=60, check=True).stdout
        return json.loads(out.decode("utf-8", "replace"))
    except Exception:
        return None


# ---------------------------------------------------------------- AAF mobs
def file_url(path):
    """file:// URL for a path that may not exist on this computer (offline media)."""
    from urllib.parse import quote
    p = path.replace("\\", "/")
    if os.path.isabs(path) and os.path.exists(os.path.dirname(path) or "/"):
        try:
            import pathlib
            return pathlib.Path(path).as_uri()
        except ValueError:
            pass
    if len(p) > 1 and p[1] == ":":
        p = "/" + p
    if not p.startswith("/"):
        p = "/" + p
    return "file://" + quote(p, safe="/:")


def _picture_slot_id(mob):
    for s in mob.slots:
        if (s.segment.media_kind or "").lower() == "picture":
            return s.slot_id
    return None


def _ffprobe_info(path):
    """(width, height, fps Fraction, frames) read with ffprobe, if it is installed; else None."""
    try:
        meta = ffprobe(path) or {}
        for st in meta.get("streams", []):
            if st.get("codec_type") != "video":
                continue
            rate = Fraction(st.get("r_frame_rate") or "0/1")
            if rate <= 0:
                return None
            secs = float(st.get("duration") or meta.get("format", {}).get("duration") or 0)
            frames = int(st.get("nb_frames") or 0) or int(round(secs * float(rate)))
            return (int(st["width"]), int(st["height"]), rate, frames) if frames > 0 else None
    except Exception:
        pass
    return None


def link_video(f, path, fps_rational, fallback_seconds, log):
    """MasterMob (and slot id of its picture slot) linked to the video file at path."""
    name = os.path.splitext(os.path.basename(path.replace("\\", "/")))[0]
    ext = path.lower()
    online = os.path.isfile(path)
    if online and ext.endswith(".mxf"):
        # detailed link (keeps the ids of the MXF, so Avid can relink it)
        before = set(m.mob_id for m in f.content.mobs)
        try:
            m = aaf2.mxf.MXFFile(path)
            m.ama = True
            mmob = m.link(f)
            sid = _picture_slot_id(mmob) if mmob is not None else None
            if sid is not None and all(x.segment.length > 0 for x in mmob.slots if x.slot_id == sid):
                return mmob, sid
        except Exception:
            pass  # not every kind of MXF is supported: a basic link works too
        for mid in [m.mob_id for m in f.content.mobs if m.mob_id not in before]:
            f.content.mobs.pop(mid)  # leftovers of a failed link would make the AAF invalid

    info = None
    if ext.endswith(IMAGE_EXT):
        try:
            wh = probe_image(path) if online else None
        except Exception:
            wh = None
        w, h = wh or (1920, 1080)
        # a still: as long as the timeline needs it
        info = (w, h, fps_rational, max(1, int(round(fallback_seconds * float(fps_rational)))))
    if info is None and online and ext.endswith((".mov", ".mp4", ".m4v")):
        try:
            info = probe_mp4(path)
        except Exception:
            info = None
    if info is None and online and not ext.endswith(IMAGE_EXT):
        info = _ffprobe_info(path)
    if info:
        w, h, rate, frames = info
    else:
        w, h, rate = 1920, 1080, fps_rational
        frames = int(round(fallback_seconds * float(rate)))
        if online and not ext.endswith(".mxf"):
            log("WARN video '%s': size and length not read from the file, using 1920x1080" % name)

    smob = f.create.SourceMob(name)
    f.content.mobs.append(smob)
    d = f.create.CDCIDescriptor()
    d["ComponentWidth"].value = 8
    d["HorizontalSubsampling"].value = 2
    d["VerticalSubsampling"].value = 1
    d["FrameLayout"].value = "FullFrame"
    d["VideoLineMap"].value = [0, 0]
    d["ImageAspectRatio"].value = "%d/%d" % (w, h)
    d["StoredWidth"].value = w
    d["StoredHeight"].value = h
    d["SampleRate"].value = rate
    d["Length"].value = max(1, frames)
    d["ContainerFormat"].value = f.dictionary.lookup_containerdef("External")
    loc = f.create.NetworkLocator()
    loc["URLString"].value = file_url(os.path.abspath(path) if online else path)
    d["Locator"].append(loc)
    smob.descriptor = d
    sslot = smob.create_empty_slot(edit_rate=rate, media_kind="picture", slot_id=1)
    sslot.segment.length = max(1, frames)

    mmob = f.create.MasterMob(name)
    f.content.mobs.append(mmob)
    mslot = mmob.create_timeline_slot(edit_rate=rate, slot_id=1)
    mslot.segment = smob.create_source_clip(slot_id=1, start=0, length=max(1, frames), media_kind="picture")
    return mmob, 1
