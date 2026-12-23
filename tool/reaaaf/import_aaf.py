"""AAF -> REAPER project text (.rpp) using pyaaf2."""
import os
import re
import struct
import sys
from fractions import Fraction
from urllib.parse import unquote, urlparse

import aaf2
from aaf2 import components as C
from aaf2 import essence as E
from aaf2 import misc as M
from aaf2 import mobs as MOBS

from .rpp import quote, fnum
from .wavfile import WavInfo, interleave

GAIN_NAMES = ("MonoAudioGain", "Audio Gain", "OperationDef_MonoAudioGain", "StereoAudioGain")
PAN_NAMES = ("MonoAudioPan", "Audio Pan", "OperationDef_MonoAudioPan")
AMPLITUDE_NAMES = ("Amplitude", "ParameterDef_Amplitude", "Level")

# REAPER stores pan-envelope points with the opposite sign of the pan knob (+1 = left).
# Must match PAN_ENV_SIGN in the extension.
PAN_ENV_SIGN = -1.0


class Event(object):
    def __init__(self):
        self.pos = Fraction(0)      # seconds
        self.length = Fraction(0)
        self.offset = Fraction(0)
        self.fadein = Fraction(0)
        self.fadeout = Fraction(0)
        self.gain = 1.0
        self.name = ""
        self.path = None
        self.channel = 1
        self.nch = 1
        self.key = None
        self.muted = False
        self.pan = 0.0
        self.pan_env = None  # [(seconds from item start, -1..+1)]
        self.fi_shape = 0
        self.fo_shape = 0
        self.vol_env = None  # [(seconds from item start, amplitude)]


def rate_of(x):
    return Fraction(str(float(x))) if not hasattr(x, "numerator") else Fraction(x.numerator, x.denominator)


def edit_rate(slot):
    r = slot.edit_rate
    try:
        return Fraction(int(r.numerator), int(r.denominator))
    except AttributeError:
        return Fraction(str(float(r)))


def defname(d):
    try:
        return (d.name or "") + "|" + str(d.auid)
    except Exception:
        return ""


def is_gain_op(op):
    n = defname(op)
    return any(g.lower() in n.lower() for g in GAIN_NAMES) or "9d2ea894" in n


def is_combiner_op(op):
    n = defname(op).lower()
    return "6b46dd7a" in n or "channelcombiner" in n.replace(" ", "")


def is_pan_op(op):
    n = defname(op)
    return any(g.lower() in n.lower() for g in PAN_NAMES) or "9d2ea893" in n


def _is_amp(pn):
    return any(a.lower() in pn.lower() for a in AMPLITUDE_NAMES) or "e4962320" in pn or "e4962321" in pn


def _is_pan(pn):
    return "pan" in pn.lower() or "e4962322" in pn


INTERP_TO_SHAPE = {"15829ec3": 1, "c09153f7": 2, "5b6c85a6": 5}  # log, power, bspline (else linear)


def transition_shape(tr):
    """REAPER fade shape from the interpolation of a Transition's Level parameter."""
    try:
        og = tr["OperationGroup"].value
        for p in og.parameters:
            if isinstance(p, M.VaryingValue) and p.interpolationdef is not None:
                a = str(p.interpolationdef.auid)
                for k, v in INTERP_TO_SHAPE.items():
                    if a.startswith(k):
                        return v
    except Exception:
        pass
    return 0


def tagged(obj, listname, name):
    """Value of an Avid TaggedValue in obj[listname], or None."""
    try:
        if listname not in obj.keys():
            return None
        for tv in obj[listname]:
            if tv.name == name:
                return tv.value
    except Exception:
        pass
    return None


def rgb_to_native(r, g, b):
    if sys.platform.startswith("win"):
        return 0x1000000 | (b << 16) | (g << 8) | r
    return 0x1000000 | (r << 16) | (g << 8) | b


def param_points(og, pred):
    """Returns (points, constant) with points [(fraction 0..1, value)]; (None, None) if absent."""
    for p in og.parameters:
        try:
            pn = defname(p.parameterdef)
        except Exception:
            continue
        if not pred(pn):
            continue
        try:
            if isinstance(p, M.ConstantValue):
                return [(0.0, float(p.value))], True
            if isinstance(p, M.VaryingValue):
                pts = sorted((float(cp.time), float(cp.value)) for cp in p["PointList"])
                if pts:
                    return pts, False
        except Exception:
            pass
    return None, None


class Importer(object):
    def __init__(self, aaf_path, log, media_dir=None):
        self.path = os.path.abspath(aaf_path)
        self.log = log
        self.dir = os.path.dirname(self.path)
        self.media_dir = media_dir or os.path.splitext(self.path)[0] + " Media"
        self.mxf_channels = {}
        self.extracted = {}
        self._index = None
        self.srate = None
        self.tc_rate = None
        self._drives = None

    # ---------- media lookup ----------
    def url_to_path(self, url):
        if not url:
            return None
        u = url.strip()
        if u.lower().startswith("file:"):
            p = urlparse(u)
            path = unquote(p.path)
            if p.netloc and p.netloc.lower() not in ("", "localhost"):
                path = "//" + p.netloc + path
            if re.match(r"^/[A-Za-z]:", path):
                path = path[1:]
        else:
            path = unquote(u)
        return path

    def windows_drives(self):
        """{volume label (lower case): 'E:\\'} for the drives mounted on this Windows computer."""
        if self._drives is not None:
            return self._drives
        self._drives = {}
        if not sys.platform.startswith("win"):
            return self._drives
        try:
            import ctypes
            import string
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i, letter in enumerate(string.ascii_uppercase):
                if not mask & (1 << i):
                    continue
                root = letter + ":\\"
                buf = ctypes.create_unicode_buffer(261)
                if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
                    self._drives[buf.value.lower()] = root
                self._drives.setdefault("#" + letter, root)
        except Exception:
            pass
        return self._drives

    def drive_candidates(self, path):
        """'/LaCie 7/Proj/a.wav' or '/Volumes/LaCie 7/...' (macOS) -> the same file on a Windows drive."""
        p = path.replace("\\", "/")
        if not p.startswith("/") or not sys.platform.startswith("win"):
            return []
        parts = [x for x in p.split("/") if x]
        if parts and parts[0].lower() == "volumes":
            parts = parts[1:]
        if not parts:
            return []
        drives = self.windows_drives()
        out = []
        root = drives.get(parts[0].lower())
        if root:  # first folder = volume label
            out.append(root + "\\".join(parts[1:]))
        for k, r in drives.items():
            if k.startswith("#"):
                out.append(r + "\\".join(parts))      # same path on every drive
                out.append(r + "\\".join(parts[1:]))  # first folder was the volume name
        return out

    def find_file(self, path):
        if not path:
            return None
        cands = [path]
        if sys.platform.startswith("win"):
            cands.append(path.replace("/", "\\"))
            cands += self.drive_candidates(path)
        for c in cands:
            if os.path.isfile(c):
                return os.path.abspath(c)
        base = re.split(r"[\\/:]", path)[-1]
        if not base:
            return None
        if self._index is None:
            self._index = {}
            count = 0
            for root, dirs, files in os.walk(self.dir):
                depth = root[len(self.dir):].count(os.sep)
                if depth > 4:
                    dirs[:] = []
                for fn in files:
                    self._index.setdefault(fn.lower(), os.path.join(root, fn))
                    count += 1
                if count > 20000:
                    break
        return self._index.get(base.lower())

    def ensure_media_dir(self):
        if not os.path.isdir(self.media_dir):
            os.makedirs(self.media_dir)

    def extract_embedded(self, smob):
        key = str(smob.mob_id)
        if key in self.extracted:
            return self.extracted[key]
        self.ensure_media_dir()
        safe = re.sub(r'[\\/:*?"<>|]+', "_", smob.name or "embedded") or "embedded"
        dst = os.path.join(self.media_dir, safe + ".wav")
        n = 2
        while os.path.exists(dst) or dst in self.extracted.values():
            dst = os.path.join(self.media_dir, "%s_%d.wav" % (safe, n))
            n += 1
        desc = smob.descriptor
        if isinstance(desc, E.PCMDescriptor):
            smob.export_audio(dst)
        else:
            stream = smob.essence.open("r")
            head = stream.read(4)
            with open(dst, "wb") as out:
                if head in (b"RIFF", b"RF64", b"FORM"):
                    out.write(head)
                else:
                    summ = bytes(desc["Summary"].value) if "Summary" in desc.keys() else b""
                    if not summ.startswith(b"RIFF"):
                        raise ValueError("unsupported embedded essence")
                    out.write(summ)
                    out.write(b"data" + struct.pack("<I", 0))
                    out.write(head)
                while True:
                    d = stream.read(1 << 20)
                    if not d:
                        break
                    out.write(d)
            if head not in (b"RIFF", b"RF64", b"FORM"):
                self._fix_riff(dst, len(summ))
        self.extracted[key] = dst
        return dst

    @staticmethod
    def _fix_riff(path, summary_len):
        size = os.path.getsize(path)
        with open(path, "r+b") as f:
            f.seek(4)
            f.write(struct.pack("<I", min(size - 8, 0xFFFFFFFF)))
            f.seek(summary_len + 4)
            f.write(struct.pack("<I", min(size - summary_len - 8, 0xFFFFFFFF)))

    @staticmethod
    def mxf_sound_format(path, ch, bits):
        """Channel count and bit depth from the sound descriptor in the MXF header."""
        with open(path, "rb") as f:
            head = f.read(1 << 20)
        def tag(code, valid):
            i = head.find(code)
            while i >= 0:
                v = int.from_bytes(head[i + 4:i + 8], "big")
                if v in valid:
                    return v
                i = head.find(code, i + 1)
            return None
        c = tag(b"\x3d\x07\x00\x04", range(1, 65))
        b = tag(b"\x3d\x01\x00\x04", (16, 24, 32))
        if c and b:
            return c, b
        return ch, bits

    def convert_mxf(self, mxf_path, desc):
        """Experimental: dump PCM from an OP-Atom audio MXF into a WAV."""
        key = "mxf:" + mxf_path
        if key in self.extracted:
            return self.extracted[key]
        self.ensure_media_dir()
        try:
            bits = int(desc["QuantizationBits"].value)
            rate = int(float(desc["SampleRate"].value)) if "AudioSamplingRate" not in desc.keys() else int(float(desc["AudioSamplingRate"].value))
            ch = int(desc["Channels"].value) if "Channels" in desc.keys() else 1
        except Exception:
            bits, rate, ch = 24, self.srate or 48000, 1
        # the MXF header is more reliable: for the halves of a stereo file Resolve writes
        # Channels = 2 in the AAF, but each OP-Atom file holds one channel
        ch, bits = self.mxf_sound_format(mxf_path, ch, bits)
        self.mxf_channels[mxf_path] = ch
        dst = os.path.join(self.media_dir, os.path.splitext(os.path.basename(mxf_path))[0] + ".wav")
        sb = (bits + 7) // 8
        with open(mxf_path, "rb") as f, open(dst, "wb") as out:
            fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * ch * sb, ch * sb, bits)
            out.write(b"RIFF\0\0\0\0WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data\0\0\0\0")
            total = 0
            while True:
                k = f.read(16)
                if len(k) < 16:
                    break
                b0 = f.read(1)
                if not b0:
                    break
                L = b0[0]
                if L & 0x80:
                    n = L & 0x7F
                    L = int.from_bytes(f.read(n), "big")
                # sound essence element: 06 0e 2b 34 01 02 01 01 0d 01 03 01 16 ..
                if k[:4] == b"\x06\x0e\x2b\x34" and k[4] == 0x01 and k[8:12] == b"\x0d\x01\x03\x01" and k[12] in (0x16, 0x06):
                    left = L
                    while left > 0:
                        d = f.read(min(left, 1 << 20))
                        if not d:
                            break
                        out.write(d)
                        left -= len(d)
                        total += len(d)
                else:
                    f.seek(L, 1)
            out.seek(4)
            out.write(struct.pack("<I", min(36 + total, 0xFFFFFFFF)))
            out.seek(40)
            out.write(struct.pack("<I", min(total, 0xFFFFFFFF)))
        if total == 0:
            os.remove(dst)
            return None
        self.extracted[key] = dst
        return dst

    def media_for_source_mob(self, smob):
        """Return (path, nch) for a file SourceMob or (None, n)."""
        desc = smob.descriptor
        nch = 1
        try:
            if "Channels" in desc.keys():
                nch = int(desc["Channels"].value)
        except Exception:
            pass
        if smob.essence is not None:
            if isinstance(desc, E.DigitalImageDescriptor):
                self.log("WARN embedded video '%s' not imported (link the video instead)" % smob.name)
                return None, nch
            try:
                return self.extract_embedded(smob), nch
            except Exception as ex:
                self.log("WARN cannot extract embedded media '%s': %s" % (smob.name, ex))
                return None, nch
        locs = []
        try:
            locs = list(desc["Locator"].value or [])
        except Exception:
            pass
        if isinstance(desc, E.MultipleDescriptor):
            for sub in desc["FileDescriptors"].value or []:
                try:
                    locs += list(sub["Locator"].value or [])
                except Exception:
                    pass
        tried = []
        for loc in locs:
            url = None
            try:
                url = loc["URLString"].value
            except Exception:
                try:
                    url = loc["Name"].value
                except Exception:
                    pass
            p = self.url_to_path(url)
            tried.append(p)
            found = self.find_file(p)
            if found:
                is_picture = isinstance(desc, E.DigitalImageDescriptor) or (
                    isinstance(desc, E.MultipleDescriptor) and any(
                        isinstance(x, E.DigitalImageDescriptor) for x in (desc["FileDescriptors"].value or [])))
                if is_picture:
                    return found, nch  # linked video: REAPER opens it as a video item
                if found.lower().endswith(".mxf"):
                    conv = self.convert_mxf(found, desc)
                    if conv:
                        self.log("converted MXF media -> %s" % conv)
                        return conv, self.mxf_channels.get(found, nch)
                    self.log("WARN MXF media not convertible: %s" % found)
                    return found, nch
                return found, nch
        if not tried and smob.name:
            found = self.find_file(smob.name)
            if found:
                return found, nch
        self.log("WARN media offline for '%s' (looked for: %s)" % (smob.name, ", ".join(str(t) for t in tried) or "-"))
        return (tried[0] if tried else None), nch

    # ---------- resolving source chains ----------
    def resolve(self, sc, ctx_rate, depth=0):
        """Follow a SourceClip down to file media. Returns (path, channel, nch, offset_seconds, name)."""
        offset = Fraction(sc.start or 0) / ctx_rate
        mob = sc.mob
        if mob is None or depth > 12:
            return None
        try:
            slot = mob.slot_at(sc.slot_id)
        except Exception:
            return None
        srate = edit_rate(slot)
        desc = mob.descriptor if isinstance(mob, MOBS.SourceMob) else None
        # descriptor classes unknown to pyaaf2 (compressed audio in Media Composer) are plain AAFObjects
        unknown = type(desc).__name__ == "AAFObject" and "Locator" in desc.keys()
        if desc is not None and (unknown or isinstance(desc, (E.FileDescriptor, E.MultipleDescriptor))) \
                and not isinstance(desc, E.TapeDescriptor):
            sound_slots = [s for s in mob.slots if (s.segment.media_kind or "").lower() == "sound"]
            try:
                ch = int(slot["PhysicalTrackNumber"].value or 0)
            except Exception:
                ch = 0
            if not ch:
                ch = (sound_slots.index(slot) + 1) if slot in sound_slots else 1
            path, nch = self.media_for_source_mob(mob)
            if path and os.path.isfile(path) and path.lower().endswith((".wav", ".bwf", ".wave")):
                try:
                    nch = WavInfo(path).channels
                except Exception:
                    pass
            if mob.essence is not None:
                ch = 1 if nch == 1 else ch
            if not nch or nch < ch:
                nch = max(nch or 1, ch) if len(sound_slots) > 1 else 1
                if len(sound_slots) <= 1:
                    ch = 1
            return path, ch, nch, offset, mob.name
        # descend: find component at offset inside slot segment
        seg = slot.segment
        t_units = offset * srate
        return self._descend(seg, t_units, srate, depth, mob.name)

    def _descend(self, seg, t_units, srate, depth, name):
        if isinstance(seg, C.Sequence):
            for idx, pos, comp in seg.positions():
                if isinstance(comp, C.Transition):
                    continue
                if pos <= t_units < pos + comp.length or idx == len(seg.components) - 1:
                    return self._descend(comp, t_units - pos, srate, depth, name)
            return None
        if isinstance(seg, C.SourceClip):
            r = self.resolve(seg, srate, depth + 1)
            if r is None:
                return None
            path, ch, nch, off, nm = r
            return path, ch, nch, off + Fraction(t_units) / srate, name or nm
        if isinstance(seg, C.OperationGroup) and len(seg.segments):
            return self._descend(seg.segments[0], t_units, srate, depth, name)
        if isinstance(seg, C.Selector):
            return self._descend(seg["Selected"].value, t_units, srate, depth, name)
        if isinstance(seg, C.EssenceGroup):
            ch = list(seg["Choices"].value or [])
            return self._descend(ch[0], t_units, srate, depth, name) if ch else None
        if isinstance(seg, C.NestedScope):
            sl = list(seg["Slots"].value or [])
            for x in reversed(sl):  # topmost layer that has media at this time
                r = self._descend(x, t_units, srate, depth, name)
                if r is not None:
                    return r
        return None

    @staticmethod
    def speed_ratio(og):
        pts, _ = param_points(og, lambda pn: "speedratio" in pn.lower())
        return pts[0][1] if pts else None

    # ---------- composition walking ----------
    def walk(self, seg, pos, rate, out, gain=1.0, env=None):
        """pos in edit units of rate. Appends Events to out; returns nothing.
        env = (start_s, length_s, [(fraction, amplitude)]) of an enclosing clip-gain curve."""
        if isinstance(seg, C.Sequence):
            comps = list(seg.positions())
            evs_by_index = {}
            for idx, p, comp in comps:
                if isinstance(comp, C.Transition):
                    continue
                before = len(out)
                self.walk(comp, pos + p, rate, out, gain, env)
                evs_by_index[idx] = out[before:]
            for idx, p, comp in comps:
                if not isinstance(comp, C.Transition):
                    continue
                L = Fraction(comp.length) / rate
                shape = transition_shape(comp)
                prev = evs_by_index.get(idx - 1)
                nxt = evs_by_index.get(idx + 1)
                for e in prev or []:
                    e.fadeout = max(e.fadeout, L)
                    e.fo_shape = shape
                for e in nxt or []:
                    e.fadein = max(e.fadein, L)
                    e.fi_shape = shape
            return
        if isinstance(seg, C.SourceClip):
            if seg.mob is None:
                return
            r = self.resolve(seg, rate)
            if r is None:
                self.log("WARN unresolved clip at %.3fs" % float(Fraction(pos) / rate))
                return
            e = Event()
            e.path, e.channel, e.nch, e.offset, e.name = r
            e.pos = Fraction(pos) / rate
            e.length = Fraction(seg.length) / rate
            e.gain = gain
            if env:
                st, L, pts = env
                e.vol_env = [(st + fr * L - e.pos, v) for fr, v in pts]
            try:
                if "Name" in seg.keys() and seg["Name"].value:
                    e.name = seg["Name"].value
            except Exception:
                pass
            out.append(e)
            return
        if isinstance(seg, C.OperationGroup):
            g, en = gain, env
            op = seg.operation
            if is_combiner_op(op):
                self.walk_combiner(seg, pos, rate, out, gain, env)
                return
            if is_gain_op(op):
                pts, const = param_points(seg, _is_amp)
                if pts and const:
                    g = gain * pts[0][1]
                elif pts and max(v for _, v in pts) - min(v for _, v in pts) < 1e-6:
                    g = gain * pts[0][1]  # Premiere writes a fixed clip gain as a flat curve
                elif pts and env is None:
                    en = (Fraction(pos) / rate, Fraction(seg.length) / rate, [(Fraction(fr), v * gain) for fr, v in pts])
                    g = 1.0
                # Media Composer: keyframed clip volume, on top of the clip gain
                kpts, kconst = param_points(seg, lambda pn: "avidcontrolclipratio" in pn.lower())
                if kpts and max(v for _, v in kpts) - min(v for _, v in kpts) < 1e-6:
                    g *= kpts[0][1]
                elif kpts and en is None:
                    en = (Fraction(pos) / rate, Fraction(seg.length) / rate, [(Fraction(fr), v) for fr, v in kpts])
            elif is_pan_op(op):
                # clip pan (Pro Tools style): becomes take pan / take pan envelope
                pts, const = param_points(seg, _is_pan)
                before = len(out)
                if len(seg.segments):
                    self.walk(seg.segments[0], pos, rate, out, g, en)
                if pts:
                    st, L = Fraction(pos) / rate, Fraction(seg.length) / rate
                    for e in out[before:]:
                        if const:
                            e.pan = max(-1.0, min(1.0, e.pan + 2.0 * pts[0][1] - 1.0))
                        else:
                            e.pan_env = [(st + Fraction(fr) * L - e.pos, 2.0 * v - 1.0) for fr, v in pts]
                return
            elif "dissolve" not in defname(op).lower():
                rnd = seg["Rendering"].value if "Rendering" in seg.keys() else None
                if rnd is not None:
                    # effect rendered by the editing system (e.g. Media Composer EQ / AudioSuite)
                    self.log("using rendered media for effect '%s'" % (op.name if op else "?"))
                    self.walk(rnd, pos, rate, out, g, en)
                    return
                if len(seg.segments):
                    src = seg.segments[0]
                    num = tagged(src, "ComponentAttributeList", "_MIXMATCH_RATE_NUM")
                    if num:
                        # Avid: a clip with its own frame rate; what is inside counts in that rate
                        inner = Fraction(int(num), int(tagged(src, "ComponentAttributeList", "_MIXMATCH_RATE_DENOM") or 1))
                        before = len(out)
                        self.walk(src, Fraction(pos) * inner / rate, inner, out, g, en)
                        end = Fraction(pos + seg.length) / rate
                        for e in out[before:]:
                            e.length = max(Fraction(0), min(e.length, end - e.pos))
                        out[before:] = [e for e in out[before:] if e.length > 0]
                        ratio = self.speed_ratio(seg)
                        if ratio and abs(ratio - float(rate / inner)) > 0.002:
                            self.log("WARN speed change of '%s' ignored" % op.name)
                        return
                    self.log("WARN effect '%s' ignored" % (op.name if op else "?"))
            if len(seg.segments):
                self.walk(seg.segments[0], pos, rate, out, g, en)
            return
        if isinstance(seg, C.Selector):
            if tagged(seg, "ComponentAttributeList", "_DISABLE_CLIP_FLAG"):
                alts = list(seg["Alternates"].value or []) if "Alternates" in seg.keys() else []
                if alts:
                    before = len(out)
                    self.walk(alts[0], pos, rate, out, gain, env)
                    for e in out[before:]:
                        e.muted = True
                    return
            self.walk(seg["Selected"].value, pos, rate, out, gain, env)
            return
        if isinstance(seg, C.EssenceGroup):
            ch = list(seg["Choices"].value or [])
            if ch:
                self.walk(ch[0], pos, rate, out, gain, env)
            return
        if isinstance(seg, C.NestedScope):
            slots = list(seg["Slots"].value or [])
            if slots:
                self.walk(slots[-1], pos, rate, out, gain, env)
            return
        # Filler, Timecode, etc: nothing

    def join_mono(self, paths):
        """Combine split mono files into one interleaved WAV (cached). Returns path or None."""
        key = "join:" + "|".join(paths)
        if key in self.extracted:
            return self.extracted[key]
        try:
            if not all(p and os.path.isfile(p) and p.lower().endswith((".wav", ".bwf", ".wave")) for p in paths):
                return None
            self.ensure_media_dir()
            stem = os.path.splitext(os.path.basename(paths[0]))[0]
            stem = re.sub(r"[ ._-]+(L|Left|A1|Sx)$", "", stem, flags=re.I) or stem
            dst = os.path.join(self.media_dir, "%s.%dch.wav" % (stem, len(paths)))
            n = 2
            while os.path.exists(dst) and dst not in self.extracted.values():
                dst = os.path.join(self.media_dir, "%s.%dch_%d.wav" % (stem, len(paths), n))
                n += 1
            if interleave(paths, dst) is None:
                return None
            self.extracted[key] = dst
            self.log("joined split mono -> %s" % os.path.basename(dst))
            return dst
        except Exception as ex:
            self.log("WARN could not join split mono files: %s" % ex)
            return None

    def walk_combiner(self, seg, pos, rate, out, gain, env):
        """AudioChannelCombiner: one multichannel clip (Resolve, Premiere, Pro Tools multichannel export)."""
        parts = []
        for x in seg.segments:
            tmp = []
            self.walk(x, pos, rate, tmp, gain, env)
            parts.append(tmp[0] if tmp else None)
        evs = [e for e in parts if e is not None]
        if not evs:
            return
        L = Fraction(seg.length) / rate  # Resolve writes wrong SourceClip lengths; the group length is right
        first = evs[0]
        same = all(e.path == first.path and e.offset == first.offset for e in evs) and len(evs) == len(parts)
        chans = [e.channel for e in evs]
        if same and first.path and chans == list(range(1, len(evs) + 1)) and first.nch == len(evs):
            e = first
            e.channel = 0
            e.length = L
            if len(evs) == 2:
                g, p = self._balance(evs[0].gain, evs[1].gain)
                e.gain = -g if evs[0].gain < 0 else g
                e.pan = p
            out.append(e)
            return
        # channels from different mono files with the same timing: join them (Combine Split Mono)
        if len(evs) == len(parts) and all(e.nch == 1 and e.offset == first.offset for e in evs):
            joined = self.join_mono([e.path for e in evs])
            if joined:
                e = first
                e.path, e.channel, e.nch, e.length = joined, 0, len(evs), L
                if len(evs) == 2:
                    g, p = self._balance(evs[0].gain, evs[1].gain)
                    e.gain = -g if evs[0].gain < 0 else g
                    e.pan = p
                out.append(e)
                return
        # otherwise one mono item per channel, panned for stereo
        for k, e in enumerate(parts):
            if e is None:
                continue
            e.length = L
            if len(parts) == 2:
                e.pan = -1.0 if k == 0 else 1.0
            out.append(e)

    def pick_composition(self, f):
        comps = [m for m in f.content.mobs if isinstance(m, MOBS.CompositionMob)]
        top = []
        try:
            top = list(f.content.toplevel())
        except Exception:
            pass
        cands = top or comps

        def nsound(m):
            return sum(1 for s in m.slots if isinstance(s, aaf2.mobslots.TimelineMobSlot)
                       and (s.segment.media_kind or "").lower() == "sound")
        cands = sorted(cands, key=nsound, reverse=True)
        if not cands:
            raise ValueError("no composition found in AAF")
        if len(cands) > 1:
            self.log("compositions found: %s - using '%s'" % (", ".join(repr(c.name) for c in cands), cands[0].name))
        return cands[0]

    def find_timecode(self, comp):
        for s in comp.slots:
            seg = s.segment
            segs = [seg]
            if isinstance(seg, C.Sequence):
                segs = list(seg.components)
            for x in segs:
                if isinstance(x, C.Timecode):
                    fps = x.fps or 25
                    r = edit_rate(s) or Fraction(fps)
                    self.tc_rate = r
                    self.tc_drop = bool(x.drop)
                    return Fraction(int(x.start)) / r, fps, bool(x.drop)
        return Fraction(0), None, False

    def track_automation(self, seg, origin, rate):
        """Unwrap track-level gain/pan OperationGroups. Returns (segment, vol, pan) with
        vol/pan as [(seconds, value)] (pan -1..+1, -1 = left)."""
        vol = pan = None

        def is_track_op(x):
            while isinstance(x, C.OperationGroup) and len(x.segments) and \
                    (is_gain_op(x.operation) or is_pan_op(x.operation)):
                x = x.segments[0]
            return isinstance(x, C.Sequence)

        while isinstance(seg, C.OperationGroup) and len(seg.segments) \
                and (is_gain_op(seg.operation) or is_pan_op(seg.operation)) and is_track_op(seg):
            L = Fraction(seg.length) / rate
            st = Fraction(-origin) / rate
            if is_gain_op(seg.operation):
                pts, _ = param_points(seg, _is_amp)
                if pts:
                    v = [(st + Fraction(fr) * L, val) for fr, val in pts]
                    vol = v if vol is None else [(t, x * self._value_at(vol, t)) for t, x in v]
            else:
                pts, _ = param_points(seg, _is_pan)
                if pts:
                    pan = [(st + Fraction(fr) * L, 2.0 * val - 1.0) for fr, val in pts]
            seg = seg.segments[0]
        return seg, vol, pan

    @staticmethod
    def _value_at(pts, t):
        prev = pts[0]
        for p in pts:
            if p[0] >= t:
                if p[0] == prev[0]:
                    return p[1]
                k = float((t - prev[0]) / (p[0] - prev[0]))
                return prev[1] + (p[1] - prev[1]) * k
            prev = p
        return pts[-1][1]

    def run(self, merge_stereo=True, target_offset=None, place_at=None, ignore_video=False,
            add_video=None, add_video_mute=False):
        self.ignore_video = ignore_video
        self.add_video = add_video
        self.add_video_mute = add_video_mute
        return self._run(merge_stereo, target_offset, place_at)

    def _run(self, merge_stereo=True, target_offset=None, place_at=None):
        f = aaf2.open(self.path, "r")
        try:
            comp = self.pick_composition(f)
            tc_start, fps, drop = self.find_timecode(comp)
            tracks, markers = [], []
            self.mutesolo = {}
            self.video_tracks = []
            self.edit_srate = None
            for s in comp.slots:
                kind = (s.segment.media_kind or "").lower() if s.segment is not None else ""
                if isinstance(s, aaf2.mobslots.EventMobSlot) or \
                        kind.replace(" ", "").endswith("descriptivemetadata"):
                    try:
                        r = edit_rate(s)
                        seg = s.segment
                        items = seg.components if isinstance(seg, C.Sequence) else [seg]
                        for m in items:
                            try:
                                pos = Fraction(int(m["Position"].value)) / r
                                txt = m["Comment"].value if "Comment" in m.keys() else ""
                                if "CommentMarkerUser" in m.keys():  # Resolve writes the marker name here
                                    mname = m["CommentMarkerUser"].value or ""
                                    if mname and mname not in txt:
                                        txt = "%s: %s" % (mname, txt) if txt else mname
                                color = 0
                                if "CommentMarkerColor" in m.keys() and m["CommentMarkerColor"].value:
                                    cv = m["CommentMarkerColor"].value
                                    color = rgb_to_native(int(cv["red"]) >> 8, int(cv["green"]) >> 8, int(cv["blue"]) >> 8)
                                mlen = Fraction(int(m["Length"].value or 0)) / r if "Length" in m.keys() else 0
                                markers.append((pos, txt or "Marker", color, mlen if mlen > Fraction(1) / r else 0))
                            except Exception:
                                pass
                    except Exception:
                        pass
                    continue
                if kind == "picture" and getattr(self, "ignore_video", False):
                    continue
                if kind == "picture" and isinstance(s, aaf2.mobslots.TimelineMobSlot):
                    vrate = edit_rate(s)
                    seg = s.segment
                    # Premiere / Avid: a NestedScope holds the video layers (V1, V2...); keep every layer
                    layers = list(seg["Slots"].value or []) if isinstance(seg, C.NestedScope) else [seg]
                    base = s.name or "V"
                    found = []
                    for li, layer in enumerate(layers, 1):
                        vevs = []
                        self.walk(layer, 0, vrate, vevs)
                        vevs = [e for e in vevs if e.path]
                        if vevs:
                            name = base if len(layers) == 1 else "%s%d" % ("V" if base in ("", "V") else base + " ", li)
                            found.append((name, vevs))
                    # the top layer is drawn on top: REAPER shows upper tracks over lower ones
                    self.video_tracks.extend(reversed(found))
                    continue
                if kind != "sound" or not isinstance(s, aaf2.mobslots.TimelineMobSlot):
                    continue
                rate = edit_rate(s)
                origin = int(s["Origin"].value or 0) if "Origin" in s.keys() else 0
                evs = []
                seg, vol, pan = self.track_automation(s.segment, origin, rate)
                self.walk(seg, -origin, rate, evs)
                if self.edit_srate is None and rate.denominator == 1 and rate >= 8000:
                    self.edit_srate = int(rate)
                mute = bool(tagged(s, "TimelineMobAttributeList", "AudioMixerCompMute"))
                solo = bool(tagged(s, "TimelineMobAttributeList", "AudioMixerCompSolo"))
                self.mutesolo[len(tracks)] = (mute, solo)
                tracks.append((s.name or "Audio %d" % (len(tracks) + 1), evs, vol, pan))
            if self.srate is None:
                rates = {}
                for t in tracks:
                    for e in t[1]:
                        if e.path and os.path.isfile(e.path) and e.path.lower().endswith((".wav", ".bwf", ".wave")):
                            try:
                                r = WavInfo(e.path).rate
                                rates[r] = rates.get(r, 0) + 1
                            except Exception:
                                pass
                if rates:
                    self.srate = max(rates, key=rates.get)
            if self.srate is None:
                self.srate = self.edit_srate
            if self.srate is None:
                for t in tracks:
                    for e in t[1]:
                        if e.path and os.path.isfile(e.path):
                            try:
                                self.srate = WavInfo(e.path).rate
                                break
                            except Exception:
                                pass
                    if self.srate:
                        break
            tracks = [(n, e, v, p, self.mutesolo.get(i, (False, False))) for i, (n, e, v, p) in enumerate(tracks)]
            if merge_stereo:
                tracks = self.merge_pairs(tracks)
            shift = Fraction(0)
            if place_at is not None:
                shift = Fraction(str(place_at))
            elif target_offset is not None:
                shift = tc_start - Fraction(str(target_offset))
            first = min([e.pos for t in tracks for e in t[1]] or [Fraction(0)])
            if first + shift < 0:
                self.log("WARN the AAF starts %.3fs before the project start: early clips are clipped" % float(-(first + shift)))
            return self.to_rpp(tracks, markers, tc_start, fps, shift)
        finally:
            f.close()

    @staticmethod
    def _balance(gl, gr):
        """(gain, balance -1..+1) from left/right channel gains (REAPER stereo balance)."""
        gl, gr = abs(gl), abs(gr)
        g = max(gl, gr)
        if g <= 0:
            return 0.0, 0.0
        if gr >= gl:
            return g, 1.0 - gl / gr
        return g, -(1.0 - gr / gl)

    def _merge_curves(self, va, vb):
        """L/R track gain curves -> (vol curve, pan curve)."""
        if not va and not vb:
            return None, None
        va = va or [(Fraction(0), 1.0)]
        vb = vb or [(Fraction(0), 1.0)]
        times = sorted(set([t for t, _ in va] + [t for t, _ in vb]))
        vol, pan = [], []
        for t in times:
            g, p = self._balance(self._value_at(va, t), self._value_at(vb, t))
            vol.append((t, g))
            pan.append((t, p))
        if all(abs(p) < 1e-9 for _, p in pan):
            pan = None
        return vol, pan

    @staticmethod
    def _pair_names(a, b, files=False):
        """True for left/right twins ("Dial_L"/"Dial_R", "x.A1"/"x.A2" for files).
        A bare trailing number is a track number, never a channel ("Audio 1"/"Audio 2" are two tracks)."""
        left = r"(L|Left|Sx)" if not files else r"(L|Left|Sx|A1|Ch1)"
        right = r"(R|Right|Dx)" if not files else r"(R|Right|Dx|A2|Ch2)"
        ma = re.match(r"^(.*?)[ ._-]+" + left + "$", a or "", re.I) or re.match(r"^(.*?)\." + left + "$", a or "", re.I)
        mb = re.match(r"^(.*?)[ ._-]+" + right + "$", b or "", re.I) or re.match(r"^(.*?)\." + right + "$", b or "", re.I)
        return bool(ma and mb and ma.group(1) == mb.group(1))

    def merge_pairs(self, tracks):
        out, i = [], 0
        while i < len(tracks):
            if i + 1 < len(tracks):
                (na, a, va, pa, msa), (nb, b, vb, pb, msb) = tracks[i], tracks[i + 1]
                if a and len(a) == len(b) and all(
                        x.path == y.path and x.path is not None and x.nch == 2 and x.channel == 1 and y.channel == 2
                        and x.muted == y.muted
                        and x.pos == y.pos and x.length == y.length and x.offset == y.offset for x, y in zip(a, b)):
                    for x, y in zip(a, b):
                        x.channel = 0
                        g, p = self._balance(x.gain, y.gain)
                        x.gain = -g if x.gain < 0 else g
                        x.pan = p
                    name = re.sub(r"[ ._-]+(L|Left|Sx)$", "", na, flags=re.I) or na
                    vol, pan = self._merge_curves(va, vb)
                    out.append((name, a, vol, pan, msa))
                    i += 2
                    continue
                # split mono: two mono files of a stereo pair on L/R tracks with identical edits
                stem = lambda p: os.path.splitext(os.path.basename(p or ""))[0]
                if a and len(a) == len(b) and (self._pair_names(na, nb) or all(
                        self._pair_names(stem(x.path), stem(y.path), files=True) for x, y in zip(a, b))) and all(
                        x.path and y.path and x.path != y.path and x.nch == 1 and y.nch == 1 and x.pos == y.pos
                        and x.length == y.length and x.offset == y.offset and x.muted == y.muted for x, y in zip(a, b)):
                    joined = [self.join_mono([x.path, y.path]) for x, y in zip(a, b)]
                    if all(joined):
                        for x, y, j in zip(a, b, joined):
                            x.path, x.channel, x.nch = j, 0, 2
                            g, p = self._balance(x.gain, y.gain)
                            x.gain = -g if x.gain < 0 else g
                            x.pan = p
                        name = re.sub(r"[ ._-]+(L|Left|Sx)$", "", na, flags=re.I) or na
                        vol, pan = self._merge_curves(va, vb)
                        out.append((name, a, vol, pan, msa))
                        i += 2
                        continue
            if i + 1 < len(tracks):
                na, nb = tracks[i][0], tracks[i + 1][0]
                if self._pair_names(na, nb) and tracks[i][3] is None and tracks[i + 1][3] is None:
                    out.append(tracks[i][:3] + ([(Fraction(0), -1.0)],) + tracks[i][4:])
                    out.append(tracks[i + 1][:3] + ([(Fraction(0), 1.0)],) + tracks[i + 1][4:])
                    i += 2
                    continue
            out.append(tracks[i])
            i += 1
        return out

    @staticmethod
    def _env(L, tag, pts, shift, conv, indent):
        sp = " " * indent
        L.append(sp + "<" + tag)
        L.append(sp + "  ACT 1 -1")
        L.append(sp + "  VIS 1 1 1")
        L.append(sp + "  LANEHEIGHT 0 0")
        L.append(sp + "  ARM 0")
        L.append(sp + "  DEFSHAPE 0 -1 -1")
        for t, v in pts:
            L.append(sp + "  PT %s %s 0" % (fnum(max(0.0, float(t + shift))), fnum(round(conv(v), 9))))
        L.append(sp + ">")

    def to_rpp(self, tracks, markers, tc_start, fps, shift=Fraction(0)):
        L = ['<REAPER_PROJECT 0.1 "7.0" 0']
        if self.srate:
            L.append("  SAMPLERATE %d 1 0" % self.srate)
        L.append("  PROJOFFS %s 0 0" % fnum(float(tc_start)))
        if getattr(self, "tc_rate", None):
            # project frame rate: 4th value of TIMEMODE (whole fps) and 5th = 0 non-drop, 1 drop-frame,
            # 2 = NTSC rate (x1000/1001) non-drop
            r = float(self.tc_rate)
            nominal = int(round(r))
            ntsc = abs(r - nominal * 1000.0 / 1001.0) < 0.005 and abs(r - nominal) > 0.005
            flag = (1 if getattr(self, "tc_drop", False) else 2) if ntsc else 0
            L.append("  TIMEMODE 1 2 -1 %d %d 0 -1 0" % (nominal, flag))
            L.append("  SMPTESYNC 0 %d 100 40 1000 300 0 0 1 0 0" % nominal)
        for i, mk in enumerate(sorted(markers, key=lambda x: x[0]), 1):
            pos, txt, color = mk[0], mk[1], mk[2]
            mlen = mk[3] if len(mk) > 3 else 0
            p0 = fnum(max(0.0, float(pos + shift)))
            if mlen:
                L.append("  MARKER %d %s %s 1 %d" % (i, p0, quote(txt), color))
                L.append("  MARKER %d %s \"\" 1" % (i, fnum(max(0.0, float(pos + mlen + shift)))))
            else:
                L.append("  MARKER %d %s %s 0 %d" % (i, p0, quote(txt), color))
        if getattr(self, "add_video", None):
            # a separate reference video, aligned with the start of the AAF timeline
            vp = self.add_video
            end = max([float(e.pos + e.length) for t in tracks for e in t[1]] or [0.0])
            dur = None
            try:
                from .video import probe_mp4, ffprobe
                if vp.lower().endswith((".mov", ".mp4", ".m4v")):
                    info = probe_mp4(vp)
                    if info:
                        dur = float(Fraction(info[3]) / info[2])
                if dur is None:
                    meta = ffprobe(vp)
                    if meta and meta.get("format", {}).get("duration"):
                        dur = float(meta["format"]["duration"])
            except Exception:
                dur = None
            dur = dur or max(end, 1.0)
            L.append("  <TRACK")
            L.append("    NAME %s" % quote("Video"))
            L.append("    <ITEM")
            L.append("      POSITION %s" % fnum(max(0.0, float(shift))))
            L.append("      LENGTH %s" % fnum(dur))
            L.append("      LOOP 0")
            L.append("      NAME %s" % quote(os.path.basename(vp)))
            # take volume 0 = the guide audio of the video is silent, the picture still plays
            L.append("      VOLPAN 1 0 %s -1" % ("0" if self.add_video_mute else "1"))
            L.append("      <SOURCE VIDEO")
            L.append("        FILE %s" % quote(vp))
            L.append("      >")
            L.append("    >")
            L.append("  >")
        for name, evs in getattr(self, "video_tracks", []):
            L.append("  <TRACK")
            L.append("    NAME %s" % quote(name))
            for e in sorted(evs, key=lambda x: x.pos):
                pos = e.pos + shift
                if pos + e.length <= 0:
                    continue
                L.append("    <ITEM")
                L.append("      POSITION %s" % fnum(max(0.0, float(pos))))
                L.append("      LENGTH %s" % fnum(float(e.length)))
                L.append("      LOOP 0")
                L.append("      NAME %s" % quote(e.name or os.path.basename(e.path)))
                L.append("      SOFFS %s" % fnum(float(e.offset)))
                L.append("      <SOURCE VIDEO")
                L.append("        FILE %s" % quote(e.path))
                L.append("      >")
                L.append("    >")
            L.append("  >")
        for name, evs, vol, pan, (mute, solo) in tracks:
            L.append("  <TRACK")
            L.append("    NAME %s" % quote(name))
            if mute or solo:
                L.append("    MUTESOLO %d %d 0" % (1 if mute else 0, 2 if solo else 0))
            svol = vol[0][1] if vol and all(abs(v - vol[0][1]) < 1e-9 for _, v in vol) else 1.0
            span = pan[0][1] if pan and all(abs(v - pan[0][1]) < 1e-9 for _, v in pan) else 0.0
            L.append("    VOLPAN %s %s -1 -1 1" % (fnum(round(svol, 9)), fnum(round(span, 9))))
            if vol and len(vol) > 1 and any(abs(v - vol[0][1]) > 1e-9 for _, v in vol):
                self._env(L, "VOLENV2", vol, shift, lambda v: v, 4)
            if pan and len(pan) > 1 and any(abs(v - pan[0][1]) > 1e-9 for _, v in pan):
                self._env(L, "PANENV2", pan, shift, lambda v: PAN_ENV_SIGN * v, 4)
            for e in sorted(evs, key=lambda x: x.pos):
                pos = e.pos + shift
                length, offset = e.length, e.offset
                if pos < 0:
                    if pos + length <= 0:
                        continue
                    length += pos
                    offset -= pos
                    pos = Fraction(0)
                L.append("    <ITEM")
                L.append("      POSITION %s" % fnum(float(pos)))
                L.append("      LENGTH %s" % fnum(float(length)))
                L.append("      LOOP 0")
                L.append("      FADEIN %d %s 0 1 0 0 0" % (e.fi_shape, fnum(float(e.fadein))))
                L.append("      FADEOUT %d %s 0 1 0 0 0" % (e.fo_shape, fnum(float(e.fadeout))))
                if e.muted:
                    L.append("      MUTE 1 0")
                # negative AAF gain = polarity inversion (take volume < 0 in REAPER)
                L.append("      VOLPAN %s %s %s -1" % (fnum(round(abs(e.gain), 9)), fnum(round(e.pan, 9)),
                                                    "-1" if e.gain < 0 else "1"))
                L.append("      NAME %s" % quote(e.name or os.path.basename(e.path or "") or "clip"))
                L.append("      SOFFS %s" % fnum(float(offset)))
                if e.channel and e.nch > 1:
                    L.append("      CHANMODE %d" % (2 + e.channel))
                if e.path:
                    L.append("      <SOURCE WAVE")
                    L.append("        FILE %s" % quote(e.path))
                    L.append("      >")
                else:
                    L.append("      <SOURCE EMPTY")
                    L.append("      >")
                if e.vol_env:
                    self._env(L, "VOLENV", [(Fraction(t), v) for t, v in e.vol_env], Fraction(0), lambda v: v, 6)
                if e.pan_env:
                    self._env(L, "PANENV", [(Fraction(t), v) for t, v in e.pan_env], Fraction(0), lambda v: PAN_ENV_SIGN * v, 6)
                L.append("    >")
            L.append("  >")
        L.append(">")
        return "\n".join(L) + "\n"
