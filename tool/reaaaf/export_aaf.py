"""REAPER project (.rpp) -> AAF (audio composition) using pyaaf2."""
import json
import os
import re
import sys
from fractions import Fraction

import aaf2
from aaf2.auid import AUID

from . import rpp
from .wavfile import WavInfo, deinterleave, write_mono_wav
from . import video as vid

DISSOLVE_ID = AUID("0c3bea41-fc05-11d2-8a29-0050040ef7d2")   # OperationDef_MonoAudioDissolve
GAIN_ID = AUID("9d2ea894-0968-11d3-8a38-0050040ef7d2")       # OperationDef_MonoAudioGain
PAN_ID = AUID("9d2ea893-0968-11d3-8a38-0050040ef7d2")        # OperationDef_MonoAudioPan
AMPLITUDE_ID = AUID("e4962321-2267-11d3-8a4c-0050040ef7d2")  # ParameterDef_Amplitude
PANPARAM_ID = AUID("e4962322-2267-11d3-8a4c-0050040ef7d2")   # ParameterDef_Pan
LINEAR_ID = AUID("5b6c85a4-0ede-11d3-80a9-006008143e6f")     # InterpolationDef_Linear
COMBINER_ID = AUID("6b46dd7a-132d-4856-ab21-8b751d8462ec")  # OperationDef_AudioChannelCombiner
LEVEL_ID = AUID("e4962320-2267-11d3-8a4c-0050040ef7d2")      # ParameterDef_Level (fade curve)
INTERP_IDS = {
    "linear": ("5b6c85a4-0ede-11d3-80a9-006008143e6f", "LinearInterp"),
    "log": ("15829ec3-1f24-458a-960d-c65bb23c2aa1", "LogInterp"),
    "power": ("c09153f7-bd18-4e5a-ad09-cbdd654fa001", "PowerInterp"),
    "bspline": ("5b6c85a6-0ede-11d3-80a9-006008143e6f", "BSplineInterp"),
}
# REAPER fade shape (0..6) -> AAF interpolation of the fade curve (approximate)
FADE_SHAPE_TO_INTERP = {0: "linear", 1: "log", 2: "power", 3: "log", 4: "power", 5: "bspline", 6: "linear"}


def curve_value(pts, t):
    """Linear interpolation in [(t, v)] (sorted)."""
    if not pts:
        return None
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return pts[-1][1]


def combine(curves, fn, extra_times=()):
    """Combine curves point-wise on the union of their times."""
    curves = [sorted(c) for c in curves if c]
    times = sorted(set([t for c in curves for t, _ in c] + list(extra_times)))
    if not times:
        return None
    return [(t, fn([curve_value(c, t) for c in curves])) for t in times]


class Options(object):
    def __init__(self, media="link", frame_edit_rate=False, handles=2.0, include_muted=False,
                 markers=True, automation=True, selected_only=False, sidecar=None,
                 stereo="split", automation_on="track", video=True):
        self.media = media
        self.frame_edit_rate = frame_edit_rate
        self.handles = max(0.0, float(handles))
        self.include_muted = include_muted
        self.markers = markers
        self.automation = automation
        self.selected_only = selected_only
        self.sidecar = sidecar or {}
        self.stereo = stereo                # split: mono AAF tracks (Pro Tools/Avid) | multi: multichannel clips
        self.automation_on = automation_on  # track: AAF track automation | clip: clip gain / clip pan
        self.video = video                  # linked video tracks


class Clip(object):
    def __init__(self):
        self.path = None
        self.start = 0.0
        self.length = 0.0
        self.offset = 0.0
        self.fadein = 0.0
        self.fadeout = 0.0
        self.gain = 1.0
        self.gain_env = None   # [(t relative to item start, amplitude)]
        self.name = ""
        self.channels = 0      # REAPER take channel mode
        self.guid = None
        self.pan = 0.0         # take pan -1..+1
        self.muted = False
        self.fi_shape = 0
        self.fo_shape = 0


class Track(object):
    def __init__(self, name):
        self.name = name
        self.guid = None
        self.clips = []
        self.vol = None    # [(t, amplitude)]  (fader already applied)
        self.pan = None    # [(t, -1..+1)]     (-1 = left)
        self.mute = False
        self.solo = False
        self.videos = []   # [(position, length, source offset, path)] linked video items


def _f(tokens, i, default=0.0):
    try:
        return float(tokens[i])
    except (TypeError, ValueError, IndexError):
        return default


def resolve_path(p, base_dirs):
    if not p:
        return None
    cand = [p]
    if not os.path.isabs(p) and not re.match(r"^[A-Za-z]:[\\/]", p):
        cand = [os.path.join(b, p) for b in base_dirs if b] + cand
    for c in cand:
        c2 = c.replace("\\", os.sep) if os.sep == "/" and not re.match(r"^[A-Za-z]:", c) else c
        if os.path.isfile(c2):
            return os.path.abspath(c2)
    return None


def _split_takes(item):
    """Return list of (lines, source_node, selected) for each take."""
    takes, cur_lines, cur_src, sel = [], [], None, False
    for e in item.entries:
        if isinstance(e, list) and e and e[0] == "TAKE":
            takes.append((cur_lines, cur_src, sel))
            cur_lines, cur_src, sel = [], None, ("SEL" in e[1:])
            continue
        if isinstance(e, list):
            cur_lines.append(e)
        elif e.name == "SOURCE" and cur_src is None:
            cur_src = e
    takes.append((cur_lines, cur_src, sel))
    return takes


def _get(lines, key):
    for l in lines:
        if l and l[0] == key:
            return l[1:]
    return None


def _pts(v):
    """sidecar automation: number -> constant; list -> points"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return [(0.0, float(v))]
    return [(float(t), float(x)) for t, x in v]


def read_project(rpp_path, base_dirs, log, opts=None):
    opts = opts or Options()
    side = opts.sidecar
    s_items = side.get("items", {})
    s_tracks = side.get("tracks", {})
    s_takevol = side.get("takevol", {})
    s_fades = side.get("fades", {})
    skip_items = set(side.get("skip_items", []))
    with open(rpp_path, "r", encoding="utf-8", errors="replace") as fh:
        proj = rpp.parse(fh.read())
    sr = proj.get("SAMPLERATE", [])
    info = {
        # only a sample rate the project forces counts; otherwise the media decide
        "srate": (_f(sr, 0, 0) or None) if int(_f(sr, 1, 0)) == 1 else None,
        "offset": _f(proj.get("PROJOFFS", []), 0, 0.0),
        "markers": [],
        "tracks": [],
    }
    regions = {}
    for m in proj.lines("MARKER"):
        idx, pos, name = m[1], _f(m, 2), (m[3] if len(m) > 3 else "")
        flags = int(_f(m, 4, 0))
        color = int(_f(m, 5, 0))
        if flags & 1:  # region: start line, then end line with the same index
            if idx in regions:
                r = regions.pop(idx)
                r[3] = max(0.0, pos - r[0])
                continue
            r = [pos, name or "Region %s" % idx, color, 0.0]
            regions[idx] = r
            info["markers"].append(r)
            continue
        info["markers"].append((pos, name or "Marker %s" % idx, color))

    selected = set(side.get("selected_tracks", []))
    for tn, tnode in enumerate(proj.children("TRACK"), 1):
        name = (tnode.get("NAME") or ["Track %d" % tn])[0] or "Track %d" % tn
        track = Track(name)
        track.guid = tnode.args[0] if tnode.args else None
        if opts.selected_only:
            is_sel = (track.guid in selected) if selected else (int(_f(tnode.get("SEL"), 0, 0)) & 1)
            if not is_sel:
                continue
        # automation
        ms = tnode.get("MUTESOLO")
        track.mute = bool(int(_f(ms, 0, 0))) if ms else False
        track.solo = bool(int(_f(ms, 1, 0))) if ms else False
        st = s_tracks.get(track.guid or "", {})
        if st:
            track.vol, track.pan = _pts(st.get("vol")), _pts(st.get("pan"))
            track.mute = bool(st.get("mute", track.mute))
            track.solo = bool(st.get("solo", track.solo))
        else:
            vp = tnode.get("VOLPAN")
            if vp:
                track.vol = [(0.0, _f(vp, 0, 1.0))]
                track.pan = [(0.0, _f(vp, 1, 0.0))]
        for item in tnode.children("ITEM"):
            ilines = list(item.lines())
            pos = _f(_get(ilines, "POSITION"), 0)
            length = _f(_get(ilines, "LENGTH"), 0)
            iguid = (_get(ilines, "IGUID") or [None])[0]
            mute = _get(ilines, "MUTE")
            if iguid and iguid in skip_items:
                continue  # fixed item lane that does not play
            muted = bool(mute and _f(mute, 0) == 1)
            if muted and not opts.include_muted:
                log("skip muted item at %.3fs on '%s'" % (pos, name))
                continue
            takes = _split_takes(item)
            take = next((t for t in takes if t[2]), takes[0])
            tlines, src, _ = take
            c = Clip()
            c.guid = iguid
            c.start, c.length = pos, length
            c.name = (_get(tlines, "NAME") or [""])[0]
            c.offset = _f(_get(tlines, "SOFFS"), 0)
            fi, fo = _get(ilines, "FADEIN"), _get(ilines, "FADEOUT")
            c.fadein = max(_f(fi, 1), _f(fi, 2)) if fi else 0.0
            c.fadeout = max(_f(fo, 1), _f(fo, 2)) if fo else 0.0
            c.fi_shape = int(_f(fi, 0, 0)) if fi else 0
            c.fo_shape = int(_f(fo, 0, 0)) if fo else 0
            fd = s_fades.get(iguid or "")
            if fd:  # [in shape, in curvature, out shape, out curvature] from REAPER
                c.fi_shape = _curved_shape(int(fd[0]), float(fd[1]), True)
                c.fo_shape = _curved_shape(int(fd[2]), float(fd[3]), False)
            c.muted = muted
            vp = _get(ilines, "VOLPAN")
            item_vol = abs(_f(vp, 0, 1.0)) if vp else 1.0
            if take is takes[0]:
                take_vol = _f(vp, 2, 1.0) if vp and len(vp) > 2 else 1.0
                c.pan = _f(vp, 1, 0.0) if vp else 0.0
            else:
                tvp = _get(tlines, "VOLPAN")
                take_vol = _f(tvp, 2, _f(tvp, 0, 1.0)) if tvp else 1.0
                c.pan = _f(tvp, 1, 0.0) if tvp else 0.0
            c.gain = item_vol * abs(take_vol)
            flipped = take_vol < 0
            c.channels = int(_f(_get(tlines, "CHANMODE"), 0, 0))
            if iguid and iguid in s_takevol:
                c.gain_env = _pts(s_takevol[iguid])

            if opts.video and src is not None and not muted:
                vs, voff = src, c.offset
                while vs is not None and vs.args and vs.args[0] == "SECTION":
                    voff += _f(vs.get("STARTPOS"), 0)
                    vs = next(vs.children("SOURCE"), None)
                if vs is not None:
                    vpath = (vs.get("FILE") or [None])[0]
                    if (vs.args and vs.args[0] == "VIDEO") or vid.is_video_path(vpath):
                        rp = resolve_path(vpath, base_dirs)
                        if rp:
                            track.videos.append((pos, length, voff, rp))
                        elif vpath:
                            # offline here: keep the link, the receiving application can relink it
                            if not os.path.isabs(vpath) and not re.match(r"^[A-Za-z]:[\\/]", vpath) and base_dirs:
                                vpath = os.path.join(base_dirs[-1], vpath)  # relative to the project folder
                            log("WARN video file not found, linked as offline: %s" % vpath)
                            track.videos.append((pos, length, voff, vpath))

            ov = s_items.get(iguid or "")
            if flipped and not (ov and ov.get("polarity_baked")):
                log("WARN '%s' at %.3fs: polarity inversion lost (enable 'render' in the export options)" % (c.name, pos))
            if ov:  # rendered by REAPER
                c.path = ov["file"]
                c.offset = float(ov.get("offset", 0.0))
                if "chanmode" in ov:
                    c.channels = int(ov["chanmode"])
                track.clips.append(c)
                continue
            if src is None:
                continue
            rate = _get(tlines, "PLAYRATE")
            if rate and abs(_f(rate, 0, 1.0) - 1.0) > 1e-9:
                log("SKIP '%s' at %.3fs: playrate %.4f (enable 'render' in the export options)" % (c.name, pos, _f(rate, 0)))
                continue
            s = src
            while s is not None and s.args and s.args[0] == "SECTION":
                mode = s.get("MODE")
                if mode and int(_f(mode, 0)) != 0:
                    log("SKIP '%s' at %.3fs: reversed/looped section (enable 'render' in the export options)" % (c.name, pos))
                    s = None
                    break
                c.offset += _f(s.get("STARTPOS"), 0)
                s = next(s.children("SOURCE"), None)
            if s is None:
                continue
            stype = s.args[0] if s.args else ""
            fpath = (s.get("FILE") or [None])[0]
            if stype != "WAVE":
                if stype == "VIDEO" or vid.is_video_path(fpath):
                    log("note: video item '%s' at %.3fs - picture linked, its guide audio not exported" % (c.name, pos))
                elif stype not in ("EMPTY", "MIDI", "MIDIPOOL"):
                    log("SKIP '%s' at %.3fs: source type %s (%s) is not WAV (enable 'render' in the export options)" % (c.name, pos, stype, fpath or "-"))
                continue
            path = resolve_path(fpath, base_dirs)
            if not path:
                log("SKIP '%s' at %.3fs: media file not found: %s" % (c.name, pos, fpath))
                continue
            c.path = path
            track.clips.append(c)
        info["tracks"].append(track)
    for mk in side.get("markers", []):  # take markers, already in project time
        info["markers"].append((float(mk[0]), mk[1], int(mk[2]) if len(mk) > 2 else 0))
    if not opts.markers:
        info["markers"] = []
    return info


def _product(xs):
    r = 1.0
    for x in xs:
        r *= x
    return r


def _curved_shape(shape, curvature, fade_in):
    """A linear REAPER fade bent with its curvature handle behaves like a log/power curve."""
    if shape == 0 and abs(curvature) > 0.05:
        fast_start = curvature > 0 if fade_in else curvature < 0
        return 1 if fast_start else 2
    return shape


def _channels_for(chanmode, nch, log, where):
    if chanmode == 0:
        return list(range(1, nch + 1))
    if chanmode == 1:
        return [2, 1] if nch >= 2 else [1]
    if chanmode == 2:
        log("WARN %s: 'mono downmix' channel mode cannot be represented, using channel 1" % where)
        return [1]
    if chanmode in (3, 4):
        return [min(chanmode - 2, nch)]
    k = chanmode - 2
    if 1 <= k <= nch:
        return [k]
    log("WARN %s: channel mode %d not supported, using all channels" % (where, chanmode))
    return list(range(1, nch + 1))


def _trivial(points, neutral):
    return not points or all(abs(v - neutral) < 1e-6 for _, v in points)


class Exporter(object):
    def __init__(self, out_path, srate, fps, drop, tc_offset, opts, log, name):
        self.out_path = out_path
        self.srate = int(srate)
        self.fps = fps
        self.drop = drop
        self.tc_offset = tc_offset
        self.opts = opts
        self.mode = opts.media  # link | mono | embed
        self.log = log
        self.name = name
        self.fps_rational = self._fps_rational(fps)
        self.edit_rate = self.fps_rational if opts.frame_edit_rate else Fraction(self.srate)
        self.media = {}
        self.media_dir = None
        self.used = {}     # path -> set(channels)
        self.ranges = {}   # path -> [start_s, end_s] used (without handles)
        self.trim = {}     # path -> first frame kept in the copied/embedded media
        self._tape = None
        self._wav = {}
        self._written = set()

    def wavinfo(self, path):
        if path not in self._wav:
            self._wav[path] = WavInfo(path)
        return self._wav[path]

    @staticmethod
    def _fps_rational(fps):
        for nominal in (24, 30, 48, 60):
            ntsc = Fraction(nominal * 1000, 1001)
            if abs(fps - float(ntsc)) < 0.01:
                return ntsc
        return Fraction(int(round(fps)))

    def units(self, seconds):
        return int(round(seconds * self.edit_rate))

    # ---------- media ----------
    def tape_clip(self, f, start, length):
        """Reference from a source mob to a 'tape' carrying the timecode, as Premiere and Avid write it.
        Resolve takes the frame rate of audio clips from here: without it, it reads samples as frames
        and the Pro Tools / individual clips render becomes hundreds of hours long."""
        if self._tape is None:
            fps = int(round(float(self.fps_rational)))
            day = fps * 3600 * 24
            tape = f.create.SourceMob("REAPER")
            f.content.mobs.append(tape)
            tape.descriptor = f.create.TapeDescriptor()
            slot = tape.create_timeline_slot(edit_rate=self.fps_rational, slot_id=1)
            seq = f.create.Sequence(media_kind="sound")
            seq.components.append(f.create.Filler("sound", day * 2))
            seq.length = day * 2
            slot.segment = seq
            slot.name = "A1"
            slot["PhysicalTrackNumber"].value = 1
            tslot = tape.create_timeline_slot(edit_rate=self.fps_rational, slot_id=2)
            tc = f.create.Timecode(fps, drop=self.drop, length=day)
            tc.start = 0
            tslot.segment = tc
            tslot.name = "TC1"
            tslot["PhysicalTrackNumber"].value = 1
            self._tape = tape
        clip = self._tape.create_source_clip(slot_id=1, start=0, length=1, media_kind="sound")
        clip.start = int(start)  # samples since midnight (BWF time reference)
        clip.length = int(length)
        return clip

    def master_for(self, f, path):
        if path in self.media:
            return self.media[path]
        info = self.wavinfo(path)
        used = sorted(self.used.get(path, ())) if self.mode != "link" else list(range(1, info.channels + 1))
        name = os.path.splitext(os.path.basename(path))[0]
        mmob = f.create.MasterMob(name)
        f.content.mobs.append(mmob)

        # frame range kept for copied/embedded media (used range + handles)
        first, count = 0, info.frames
        if self.mode != "link" and path in self.ranges:
            a, b = self.ranges[path]
            h = self.opts.handles
            first = max(0, int((a - h) * info.rate))
            last = min(info.frames, int((b + h) * info.rate) + 1)
            count = max(1, last - first)
        self.trim[path] = first

        def add_master_slot(ch, smob, sslot_id, slen):
            mslot = mmob.create_timeline_slot(edit_rate=info.rate, slot_id=ch)
            clip = smob.create_source_clip(slot_id=sslot_id, start=0, length=slen, media_kind="sound")
            clip.start = 0
            clip.length = slen
            mslot.segment = clip
            mslot["PhysicalTrackNumber"].value = ch

        if self.mode == "link":
            smob = self._file_source_mob(f, name, info, path, info.channels)
            for ch in range(1, info.channels + 1):
                add_master_slot(ch, smob, ch, info.frames)
        elif self.mode == "mono":
            if self.media_dir is None:
                self.media_dir = os.path.splitext(self.out_path)[0] + " Media"
                if not os.path.isdir(self.media_dir):
                    os.makedirs(self.media_dir)
            for ch in used:
                suffix = "" if info.channels == 1 else ".A%d" % ch
                dst = os.path.join(self.media_dir, name + suffix + ".wav")
                n = 2
                while dst in self._written:
                    dst = os.path.join(self.media_dir, "%s%s_%d.wav" % (name, suffix, n))
                    n += 1
                self._written.add(dst)
                write_mono_wav(dst, info, ch - 1, info.bext, first, count)
                minfo = WavInfo(dst)
                smob = self._file_source_mob(f, os.path.basename(dst), minfo, dst, 1)
                add_master_slot(ch, smob, 1, minfo.frames)
        else:  # embed
            for ch in used:
                smob = f.create.SourceMob("%s.A%d" % (name, ch))
                f.content.mobs.append(smob)
                essencedata, sslot = smob.create_essence(info.rate, "sound")
                desc = f.create.PCMDescriptor()
                smob.descriptor = desc
                stream = essencedata.open("w")
                bits = None
                for block in info.iter_blocks(start=first, count=count):
                    mono, bits, _ = deinterleave(info, block, ch - 1, to_int24=True)
                    stream.write(mono)
                bits = bits or 24
                desc["Channels"].value = 1
                desc["BlockAlign"].value = bits // 8
                desc["SampleRate"].value = info.rate
                desc["AverageBPS"].value = info.rate * bits // 8
                desc["QuantizationBits"].value = bits
                desc["AudioSamplingRate"].value = info.rate
                desc.length = count
                sslot.segment = self.tape_clip(f, info.time_reference + first, count)
                add_master_slot(ch, smob, 1, count)
        entry = (mmob, info)
        self.media[path] = entry
        return entry

    def _file_source_mob(self, f, name, info, path, nch):
        smob = f.create.SourceMob(name)
        f.content.mobs.append(smob)
        desc = f.create.WAVEDescriptor()
        desc["SampleRate"].value = info.rate
        desc["Summary"].value = info.summary()
        desc["Length"].value = info.frames
        desc["ContainerFormat"].value = f.dictionary.lookup_containerdef("AAF")
        desc["Locator"].append(aaf2.ama.create_network_locator(f, os.path.abspath(path)))
        smob.descriptor = desc
        for ch in range(1, nch + 1):
            slot = smob.create_empty_slot(edit_rate=info.rate, media_kind="sound", slot_id=ch)
            slot.segment = self.tape_clip(f, info.time_reference, info.frames)
            slot["PhysicalTrackNumber"].value = ch
        return smob

    # ---------- definitions / helpers ----------
    def defs(self, f):
        d = f.create.OperationDef(DISSOLVE_ID, "Mono Audio Dissolve", "")
        d.media_kind = "sound"
        d["NumberInputs"].value = 2
        d["IsTimeWarp"].value = False
        f.dictionary.register_def(d)
        self.dissolve = d
        amp = f.create.ParameterDef(AMPLITUDE_ID, "Amplitude", "", "Rational")
        f.dictionary.register_def(amp)
        pan = f.create.ParameterDef(PANPARAM_ID, "Pan", "", "Rational")
        f.dictionary.register_def(pan)
        g = f.create.OperationDef(GAIN_ID, "Mono Audio Gain", "")
        g.media_kind = "sound"
        g["NumberInputs"].value = 1
        g["IsTimeWarp"].value = False
        g["ParametersDefined"].append(amp)
        f.dictionary.register_def(g)
        p = f.create.OperationDef(PAN_ID, "Mono Audio Pan", "")
        p.media_kind = "sound"
        p["NumberInputs"].value = 1
        p["IsTimeWarp"].value = False
        p["ParametersDefined"].append(pan)
        f.dictionary.register_def(p)
        cmb = f.create.OperationDef(COMBINER_ID, "Audio Channel Combiner", "")
        cmb.media_kind = "sound"
        cmb["NumberInputs"].value = -1
        cmb["IsTimeWarp"].value = False
        f.dictionary.register_def(cmb)
        self.combiner = cmb
        self.interps = {}
        for key, (auid, nm) in INTERP_IDS.items():
            idef = f.create.InterpolationDef(AUID(auid), nm, "")
            f.dictionary.register_def(idef)
            self.interps[key] = idef
        interp = self.interps["linear"]
        level = f.create.ParameterDef(LEVEL_ID, "Level", "", "Rational")
        f.dictionary.register_def(level)
        d["ParametersDefined"].append(level)
        self.level_def = level
        self.gain_def, self.amp_def, self.pan_def, self.panp_def, self.interp = g, amp, p, pan, interp

    @staticmethod
    def _rat(x):
        return Fraction(x).limit_denominator(1 << 20)

    def param(self, f, pdef, points, length_s):
        """Constant or varying parameter from [(t, value)] with t relative to the segment start."""
        pts = sorted(points)
        if len(pts) == 1 or all(abs(v - pts[0][1]) < 1e-9 for _, v in pts):
            return f.create.ConstantValue(pdef, self._rat(pts[0][1]))
        vv = f.create.VaryingValue(pdef, self.interp)
        L = float(length_s) if length_s > 0 else 1.0
        # value at segment start / end so the curve is fully defined
        if pts[0][0] > 0:
            pts.insert(0, (0.0, pts[0][1]))
        if pts[-1][0] < L:
            pts.append((L, pts[-1][1]))
        for t, v in pts:
            if t < 0 or t > L:
                continue
            vv.add_keyframe(self._rat(t / L), self._rat(v))
        return vv

    def wrap(self, f, opdef, pdef, seg, points, length_units):
        og = f.create.OperationGroup(opdef, length=length_units, media_kind="sound")
        og.segments.append(seg)
        og.parameters.append(self.param(f, pdef, points, float(Fraction(length_units) / self.edit_rate)))
        return og

    def transition(self, f, n, cut, shape=0):
        t = f.create.Transition(media_kind="sound", length=n)
        og = f.create.OperationGroup(self.dissolve, length=n, media_kind="sound")
        interp = self.interps.get(FADE_SHAPE_TO_INTERP.get(shape, "linear"), self.interp)
        vv = f.create.VaryingValue(self.level_def, interp)
        vv.add_keyframe(Fraction(0), Fraction(0))
        vv.add_keyframe(Fraction(1), Fraction(1))
        og.parameters.append(vv)
        t["OperationGroup"].value = og
        t["CutPoint"].value = cut
        return t

    @staticmethod
    def _slice(curve, a, b):
        """Part of an absolute-time curve between a and b, as times relative to a."""
        if not curve:
            return None
        pts = sorted(curve)
        out = [(0.0, curve_value(pts, a))]
        out += [(t - a, v) for t, v in pts if a < t < b]
        out.append((b - a, curve_value(pts, b)))
        return out

    def clip_segment(self, f, c, trk_vol=None, trk_pan=None):
        """Segment for one clip. c.src_chs = list of source channels (more than one = multichannel clip).
        trk_vol / trk_pan: track curves to write on the clip (clip-automation mode)."""
        start = self.units(c.offset - self.trim.get(c.path, 0) / float(self.wavinfo(c.path).rate))
        start = max(0, start)
        length = c.units_len
        mmob = c.mmob
        chs = c.src_chs
        gains = getattr(c, "chan_gains", None) or [1.0] * len(chs)
        inputs = []
        for ch, g in zip(chs, gains):
            sc = mmob.create_source_clip(slot_id=ch, start=start, length=length, media_kind="sound")
            sc.start = start
            sc.length = length
            if len(chs) > 1 and abs(g - 1.0) > 1e-6:
                sc = self.wrap(f, self.gain_def, self.amp_def, sc, [(0.0, g)], length)
            inputs.append(sc)
        if len(inputs) == 1:
            seg = inputs[0]
            gain = c.gain * gains[0]
        else:
            seg = f.create.OperationGroup(self.combiner, length=length, media_kind="sound")
            for x in inputs:
                seg.segments.append(x)
            gain = c.gain
        dur = length / float(self.edit_rate)
        vol = None
        if self.opts.automation:
            curves = [[(0.0, gain)]]
            if c.gain_env:
                curves.append(c.gain_env)
            if trk_vol:
                curves.append(self._slice(trk_vol, c.start, c.start + dur))
            vol = combine(curves, _product)
        else:
            vol = [(0.0, gain)]
        if vol and not _trivial(vol, 1.0):
            seg = self.wrap(f, self.gain_def, self.amp_def, seg, vol, length)
        if trk_pan and self.opts.automation:
            pts = self._slice(trk_pan, c.start, c.start + dur)
            seg = self.wrap(f, self.pan_def, self.panp_def, seg, [(t, (v + 1.0) / 2.0) for t, v in pts], length)
        if c.muted:  # Avid / Resolve "disabled clip": silent Filler selected, clip kept as alternate
            sel = f.create.Selector(media_kind="sound", length=length)
            sel["Selected"].value = f.create.Filler("sound", length)
            sel["Alternates"].append(seg)
            sel["ComponentAttributeList"].append(f.create.TaggedValue("_DISABLE_CLIP_FLAG", 1, "aafInt32"))
            return sel
        return seg

    def build_sequence(self, f, seq, lane, trk_vol=None, trk_pan=None):
        comps, total = [], 0      # total = timeline end of sequence
        prev = None
        for c in lane:
            s = c.u_start
            if prev is not None and s < total:      # crossfade with previous
                ov = total - s
                comps.append(self.transition(f, ov, ov // 2, c.fi_shape))
                total = total - ov
            else:
                pfo = prev.u_fo if prev is not None else 0
                fi = c.u_fi
                gap = s - total
                if pfo:
                    comps.append(self.transition(f, pfo, 0, prev.fo_shape))
                    total -= pfo
                F = gap + pfo + fi
                if F > 0:
                    comps.append(f.create.Filler("sound", F))
                    total += F
                if fi:
                    comps.append(self.transition(f, fi, 0, c.fi_shape))
                    total -= fi
            comps.append(self.clip_segment(f, c, trk_vol, trk_pan))
            total += c.units_len
            prev = c
        if prev is not None and prev.u_fo:
            comps.append(self.transition(f, prev.u_fo, 0, prev.fo_shape))
            comps.append(f.create.Filler("sound", prev.u_fo))
        length = 0
        for comp in comps:
            seq.components.append(comp)
            length += -comp.length if isinstance(comp, aaf2.components.Transition) else comp.length
        seq.length = length
        return length

    @staticmethod
    def assign_lanes(clips):
        lanes = []
        result = []
        for c in sorted(clips, key=lambda x: (x.u_start, -x.units_len)):
            placed = False
            for li, lane in enumerate(lanes):
                last = lane["last"]
                end = lane["end"]
                if c.u_start >= end:
                    ok = True
                else:
                    ov = end - c.u_start
                    ok = (c.u_start > last.u_start and c.u_start + c.units_len > end
                          and ov <= c.units_len and ov + lane["lead"] <= last.units_len)
                if ok:
                    lead = (end - c.u_start) if c.u_start < end else c.u_fi
                    if c.u_start < end:
                        last.u_fo = 0
                        c.u_fi = 0
                    lane.update(end=c.u_start + c.units_len, last=c, lead=lead)
                    result[li].append(c)
                    placed = True
                    break
            if not placed:
                lanes.append(dict(end=c.u_start + c.units_len, last=c, lead=c.u_fi))
                result.append([c])
        return result

    def track_curves(self, t, w, k, items, warned):
        """Volume / pan curves (absolute seconds; pan -1..+1) for one AAF track. pan None = don't write."""
        vol = t.vol
        pan = None
        if w == 1:
            # take pan becomes track pan while the clip plays (AAF pan is track based)
            steps = []
            for c in items:
                if abs(c.pan) > 1e-6:
                    a = c.start
                    b = c.start + c.units_len / float(self.edit_rate)
                    steps.append((a, b, c.pan))
            base = t.pan or [(0.0, 0.0)]
            if steps:
                times = []
                for a, b, _ in steps:
                    times += [a - 0.0005, a, b - 0.0005, b]

                def take_pan_at(tt):
                    for a, b, q in steps:
                        if a <= tt < b - 0.0004:
                            return q
                    return 0.0
                pan = [(tt, max(-1.0, min(1.0, curve_value(sorted(base), tt) + take_pan_at(tt))))
                       for tt in sorted(set([p[0] for p in base] + [x for x in times if x >= 0]))]
            else:
                pan = t.pan
            if _trivial(pan, 0.0):
                pan = None
        elif w == 2 and k is None:
            # stereo multichannel clip: the track pan is a balance control
            pan = None if _trivial(t.pan, 0.0) else t.pan
        elif w == 2:
            # split stereo: hard left / right, track balance as channel gain
            if not _trivial(t.pan, 0.0):
                bal = [(tt, min(1.0, 1.0 - v) if k == 0 else min(1.0, 1.0 + v)) for tt, v in t.pan]
                vol = combine([vol or [(0.0, 1.0)], bal], lambda xs: xs[0] * xs[1])
            pan = [(0.0, -1.0 if k == 0 else 1.0)]
        elif not _trivial(t.pan, 0.0) and t.name not in warned:
            warned.add(t.name)
            self.log("WARN track '%s': pan of tracks with more than 2 channels is not exported" % t.name)
        return vol, pan

    def run(self, info):
        f = aaf2.open(self.out_path, "w")
        try:
            self.defs(f)
            comp = f.create.CompositionMob(self.name)
            comp.usage = "Usage_TopLevel"
            f.content.mobs.append(comp)

            # pre-pass: used channels and time ranges of each file
            for t in info["tracks"]:
                for c in t.clips:
                    try:
                        w = self.wavinfo(c.path)
                    except Exception:
                        continue
                    chs = _channels_for(c.channels, w.channels, lambda m: None, "")
                    self.used.setdefault(c.path, set()).update(chs)
                    r = self.ranges.setdefault(c.path, [c.offset, c.offset + c.length])
                    r[0], r[1] = min(r[0], c.offset), max(r[1], c.offset + c.length)

            aaf_tracks = []  # (name, clips, track, width, channel index)
            max_end = 0
            for t in info["tracks"]:
                groups = {}
                for c in t.clips:
                    try:
                        mmob, winfo = self.master_for(f, c.path)
                    except Exception as ex:
                        self.log("SKIP '%s' at %.3fs: %s (%s)" % (c.name, c.start, ex, c.path))
                        continue
                    where = "'%s' at %.3fs" % (c.name, c.start)
                    chs = _channels_for(c.channels, winfo.channels, self.log, where)
                    src_dur = Fraction(winfo.frames, winfo.rate)
                    if c.offset < 0 or c.offset >= float(src_dur):
                        self.log("SKIP %s: start offset outside the source" % where)
                        continue
                    src_len = src_dur - Fraction(c.offset).limit_denominator(1 << 30)
                    length = c.length
                    if length > float(src_len) + 1e-6:
                        self.log("WARN %s: item longer than its source (loop?) - trimmed" % where)
                        length = float(src_len)
                    c.mmob = mmob
                    c.u_start = self.units(c.start)
                    c.units_len = max(1, min(self.units(length), self.units(float(src_len))))
                    fi, fo = self.units(c.fadein), self.units(c.fadeout)
                    if fi + fo > c.units_len:
                        k = c.units_len / float(fi + fo)
                        fi, fo = int(fi * k), int(fo * k)
                    c.u_fi, c.u_fo = fi, fo
                    c.chs = chs
                    groups.setdefault(len(chs), []).append(c)
                    max_end = max(max_end, c.u_start + c.units_len + fo)
                if not groups:
                    if not (t.videos and self.opts.video):  # a video-only track gets no empty audio track
                        aaf_tracks.append((t.name, [], t, 1, 0))
                    continue
                main_w = max(groups, key=lambda w: len(groups[w]))
                for w in sorted(groups, key=lambda w: (w != main_w, w)):
                    base = t.name if w == main_w else "%s %dch" % (t.name, w)
                    for li, lane in enumerate(self.assign_lanes(groups[w])):
                        lname = base if li == 0 else "%s alt%d" % (base, li)

                        def bal(c, k):  # take pan on a stereo clip = balance
                            if w != 2 or not c.pan:
                                return 1.0
                            return min(1.0, 1.0 - c.pan) if k == 0 else min(1.0, 1.0 + c.pan)

                        if w > 1 and self.opts.stereo == "multi":
                            items = []
                            for c in lane:
                                cc = Clip()
                                cc.__dict__.update(c.__dict__)
                                cc.src_chs = list(c.chs)
                                cc.chan_gains = [bal(c, k) for k in range(w)]
                                items.append(cc)
                            aaf_tracks.append((lname, items, t, w, None))
                            continue
                        for k in range(w):
                            if w == 1:
                                n = lname
                            elif w == 2:
                                n = lname + (".L" if k == 0 else ".R")
                            else:
                                n = "%s.%d" % (lname, k + 1)
                            items = []
                            for c in lane:
                                cc = Clip()
                                cc.__dict__.update(c.__dict__)
                                cc.src_chs = [c.chs[k]]
                                cc.chan_gains = [bal(c, k)]
                                items.append(cc)
                            aaf_tracks.append((n, items, t, w, k))

            if self.opts.video:
                for t in info["tracks"]:
                    for vpos, vlen, _o, _p in t.videos:
                        max_end = max(max_end, self.units(vpos + vlen))

            # automation may extend past the last clip
            for _n, _i, t, _w, _k in aaf_tracks:
                for pts in (t.vol, t.pan):
                    if pts and self.opts.automation:
                        max_end = max(max_end, self.units(max(p[0] for p in pts)))

            # timecode track
            tc_fps = int(round(float(self.fps_rational)))
            tc_rate = self.fps_rational
            total_frames = int(max_end / self.edit_rate * tc_rate) + 1
            tc_slot = comp.create_timeline_slot(edit_rate=tc_rate)
            tc = f.create.Timecode(tc_fps, drop=self.drop, length=max(total_frames, 1))
            tc.start = int(round(self.tc_offset * float(tc_rate)))
            tc_slot.segment = tc
            tc_slot.name = "TC1"
            tc_slot["PhysicalTrackNumber"].value = 1

            # linked video tracks (picture reference), before the audio tracks
            nvideo = 0
            if self.opts.video:
                vmobs = {}
                rates = set()
                fr = self.fps_rational
                layers = []
                # bottom layer (V1) first: in REAPER the upper tracks are in front
                vtracks = [t for t in reversed(info["tracks"]) if t.videos]
                for t in vtracks:
                    vseq = f.create.Sequence(media_kind="picture")
                    cur = 0
                    for vpos, vlen, voff, vpath in sorted(t.videos):
                        if vpath not in vmobs:
                            vmobs[vpath] = vid.link_video(f, vpath, fr, voff + vlen, self.log)
                            if os.path.isfile(vpath) and not vpath.lower().endswith(vid.IMAGE_EXT):
                                m0, s0 = vmobs[vpath]
                                rates.update(Fraction(x.edit_rate) for x in m0.slots if x.slot_id == s0)
                        mmob, sid = vmobs[vpath]
                        st = int(vpos * float(fr) + 0.5)
                        ln = max(1, int(vlen * float(fr) + 0.5))
                        if st < cur:  # overlapping video items: trim the later one
                            ln -= cur - st
                            voff += (cur - st) / float(fr)
                            st = cur
                            if ln <= 0:
                                continue
                        if st > cur:
                            vseq.components.append(f.create.Filler("picture", st - cur))
                        vst = max(0, int(voff * float(fr) + 0.5))
                        sc = mmob.create_source_clip(slot_id=sid, start=vst, length=ln, media_kind="picture")
                        sc.start = vst
                        sc.length = ln
                        vseq.components.append(sc)
                        cur = st + ln
                    total_v = int(max_end / self.edit_rate * fr) + 1
                    if cur < total_v:
                        vseq.components.append(f.create.Filler("picture", total_v - cur))
                        cur = total_v
                    vseq.length = cur
                    layers.append(vseq)
                    nvideo += 1
                if layers:
                    vslot = comp.create_timeline_slot(edit_rate=fr)
                    vslot["PhysicalTrackNumber"].value = 1
                    if len(layers) == 1:
                        vslot.name = vtracks[0].name or "V1"
                        vslot.segment = layers[0]
                    else:
                        # one picture slot holding all the layers, like Premiere: Resolve ignores further slots
                        ns = f.create.NestedScope(media_kind="picture")
                        ns.length = max(q.length for q in layers)
                        ns["Slots"].extend(layers)
                        vslot.name = "Video"
                        vslot.segment = ns
                # a 50p camera clip in a 25 fps project is normal, 25 fps video in a 30 fps project is a mistake
                if rates and not any(abs(float(r) / float(fr) - k) < 0.0005 for r in rates for k in (1, 2, 4)):
                    self.log("WARN frame rate: the project is at %.3f fps, the video files at %s fps"
                             % (float(fr), ", ".join("%.3f" % float(r) for r in sorted(rates))))
                if nvideo:
                    self.log("video: %d linked video track(s), %d file(s)" % (nvideo, len(vmobs)))

            warned_pan = set()
            for idx, (name, items, t, w, k) in enumerate(aaf_tracks, 1):
                slot = comp.create_timeline_slot(edit_rate=self.edit_rate)
                slot.name = name
                slot["PhysicalTrackNumber"].value = idx
                if t.mute:
                    slot["TimelineMobAttributeList"].append(f.create.TaggedValue("AudioMixerCompMute", 1, "aafInt32"))
                if t.solo:
                    slot["TimelineMobAttributeList"].append(f.create.TaggedValue("AudioMixerCompSolo", 1, "aafInt32"))
                vol, pan = (self.track_curves(t, w, k, items, warned_pan) if self.opts.automation else (None, None))
                clip_mode = self.opts.automation_on == "clip"
                seq = f.create.Sequence(media_kind="sound")
                n = self.build_sequence(f, seq, items, vol if clip_mode else None, pan if clip_mode else None)
                if n < max_end:
                    seq.components.append(f.create.Filler("sound", max_end - n))
                    seq.length = max_end
                seg = seq
                if not clip_mode:
                    if not _trivial(vol, 1.0):
                        seg = self.wrap(f, self.gain_def, self.amp_def, seg, vol, max_end)
                    if pan:
                        seg = self.wrap(f, self.pan_def, self.panp_def, seg, [(tt, (v + 1.0) / 2.0) for tt, v in pan], max_end)
                slot.segment = seg

            # markers
            first_sound_slot = next((sl.slot_id for sl in comp.slots if sl.media_kind == "Sound"), None)
            if info["markers"]:
                ev = f.create.EventMobSlot()
                ev["EditRate"].value = self.edit_rate
                ev["SlotID"].value = max(s.slot_id for s in comp.slots) + 1
                ev.name = "Markers"
                ev["PhysicalTrackNumber"].value = 1
                seq = f.create.Sequence(media_kind="DescriptiveMetadata")
                for mk in sorted(info["markers"], key=lambda x: x[0]):
                    pos, mname, color = mk[0], mk[1], mk[2]
                    mlen = mk[3] if len(mk) > 3 else 0.0
                    m = f.create.DescriptiveMarker()
                    rgb = native_to_rgb(color)
                    if rgb:
                        m["CommentMarkerColor"].value = {"red": rgb[0] * 257, "green": rgb[1] * 257, "blue": rgb[2] * 257}
                    m["Position"].value = self.units(pos)
                    m["Length"].value = max(1, self.units(mlen))
                    m["Comment"].value = mname
                    m["DescribedSlots"].value = set([first_sound_slot]) if first_sound_slot else set()
                    seq.components.append(m)
                ev.segment = seq
                comp.slots.append(ev)
            f.save()
            return len(aaf_tracks)
        finally:
            f.close()


def native_to_rgb(color):
    """REAPER native marker color (0x1000000 flag) -> (r, g, b) 0..255, or None."""
    if not color or not (color & 0x1000000):
        return None
    c = color & 0xFFFFFF
    if sys.platform.startswith("win"):
        return (c & 255, (c >> 8) & 255, (c >> 16) & 255)
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


def load_sidecar(path):
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
