"""ReaAAF command line: reaaaf export / reaaaf import."""
import argparse
import io
import os
import sys

VERSION = "0.1.2"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="reaaaf", description="REAPER <-> AAF converter (pyaaf2)")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd")

    ex = sub.add_parser("export", help="REAPER .rpp -> .aaf")
    ex.add_argument("rpp")
    ex.add_argument("aaf")
    ex.add_argument("--media", choices=["link", "mono", "embed"], default="link",
                    help="link = reference original WAVs; mono = copy as mono WAVs next to the AAF and link them "
                         "(best for Pro Tools); embed = audio inside the AAF")
    ex.add_argument("--srate", type=float, default=0, help="project sample rate (default: from rpp or 48000)")
    ex.add_argument("--fps", type=float, default=25.0)
    ex.add_argument("--drop", action="store_true", help="drop-frame timecode")
    ex.add_argument("--tc-offset", type=float, default=None, help="project start time in seconds (default: PROJOFFS)")
    ex.add_argument("--frame-edit-rate", action="store_true", help="use video frame rate as edit rate (Avid style)")
    ex.add_argument("--base-dir", action="append", default=[], help="folder(s) used to resolve relative media paths")
    ex.add_argument("--name", default=None)
    ex.add_argument("--handles", type=float, default=2.0, help="seconds kept before/after used audio (mono/embed)")
    ex.add_argument("--include-muted", action="store_true")
    ex.add_argument("--no-markers", action="store_true")
    ex.add_argument("--no-automation", action="store_true")
    ex.add_argument("--selected-only", action="store_true", help="only tracks selected in REAPER")
    ex.add_argument("--stereo", choices=["split", "multi"], default="split",
                    help="split = stereo/multichannel tracks as mono AAF tracks (Pro Tools, Avid); "
                         "multi = multichannel clips (Resolve, Premiere)")
    ex.add_argument("--automation-on", choices=["track", "clip"], default="track",
                    help="track = AAF track automation (standard, Resolve/Fairlight); "
                         "clip = written into clip gain / clip pan (Pro Tools)")
    ex.add_argument("--no-video", action="store_true", help="do not write linked video tracks")
    ex.add_argument("--sidecar", default=None, help="JSON written by the REAPER extension (renders, automation)")
    ex.add_argument("--log", default=None)

    im = sub.add_parser("import", help=".aaf -> REAPER .rpp")
    im.add_argument("aaf")
    im.add_argument("rpp", help="output .rpp path, or - for stdout")
    im.add_argument("--media-dir", default=None, help="where to extract embedded media")
    im.add_argument("--no-merge-stereo", action="store_true")
    im.add_argument("--target-offset", type=float, default=None,
                    help="merge mode: start time of the destination project; items are placed by timecode")
    im.add_argument("--place-at", type=float, default=None,
                    help="merge mode: put the start of the AAF at this project time (e.g. edit cursor)")
    im.add_argument("--no-video", action="store_true", help="ignore the video tracks of the AAF")
    im.add_argument("--add-video", default=None, help="also import this video file, aligned with the start of the AAF")
    im.add_argument("--add-video-mute", action="store_true", help="silence the audio of the added video file")
    im.add_argument("--log", default=None)

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2

    messages = []

    def log(msg):
        messages.append(msg)
        sys.stderr.write(msg + "\n")

    code = 0
    try:
        if a.cmd == "export":
            from .export_aaf import read_project, Exporter, Options, load_sidecar
            bases = a.base_dir + [os.path.dirname(os.path.abspath(a.rpp))]
            opts = Options(a.media, a.frame_edit_rate, a.handles, a.include_muted, not a.no_markers,
                           not a.no_automation, a.selected_only, load_sidecar(a.sidecar), a.stereo, a.automation_on,
                           not a.no_video)
            info = read_project(a.rpp, bases, log, opts)
            srate = a.srate or info["srate"]
            if not srate:  # most common sample rate of the media
                from .wavfile import WavInfo
                rates = {}
                for t in info["tracks"]:
                    for c in t.clips:
                        try:
                            r = WavInfo(c.path).rate
                            rates[r] = rates.get(r, 0) + 1
                        except Exception:
                            pass
                srate = max(rates, key=rates.get) if rates else 48000
                log("sample rate: %d Hz (from the media)" % srate)
            tc = a.tc_offset if a.tc_offset is not None else info["offset"]
            name = a.name or os.path.splitext(os.path.basename(a.aaf))[0]
            e = Exporter(a.aaf, srate, a.fps, a.drop, tc, opts, log, name)
            n = e.run(info)
            log("OK: %d AAF tracks, %d media files -> %s" % (n, len(e.media), a.aaf))
        else:
            from .import_aaf import Importer
            imp = Importer(a.aaf, log, a.media_dir)
            text = imp.run(merge_stereo=not a.no_merge_stereo, target_offset=a.target_offset, place_at=a.place_at,
                           ignore_video=a.no_video, add_video=a.add_video, add_video_mute=a.add_video_mute)
            if a.rpp == "-":
                out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
                out.write(text)
                out.flush()
            else:
                with open(a.rpp, "w", encoding="utf-8") as fh:
                    fh.write(text)
            log("OK: imported %s" % a.aaf)
    except Exception as ex:  # report and fail
        import traceback
        log("ERROR: %s" % ex)
        if a.cmd == "export" and os.path.exists(a.aaf):
            try:
                os.remove(a.aaf)
            except OSError:
                pass
        log(traceback.format_exc())
        code = 1
    if a.log:
        with open(a.log, "w", encoding="utf-8") as fh:
            fh.write("\n".join(messages) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
