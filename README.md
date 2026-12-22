# ReaAAF

**English** · [Italiano](README.it.md)

**AAF import and export for REAPER, free and open source.**

ReaAAF opens AAF files from the picture edit (Premiere, DaVinci Resolve, Media Composer, Pro Tools) in REAPER, and exports REAPER projects to AAF.

> **Beta, for 64-bit Windows.** Work on copies of your projects and report problems in the [Issues](https://github.com/Gimmick-Studio/ReaAAF/issues).

| Import | Export |
|:---:|:---:|
| ![Import AAF window](docs/import.png) | ![Export AAF window](docs/export.png) |

**Contents:** [Installation](#installation) · [Quick start](#quick-start) · [Import](#import) · [Export](#export) · [Settings per program](#suggested-settings-per-program) · [Limits](#what-doesnt-carry-over) · [Test status](#test-status) · [For developers](#for-developers)

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/U3P12CW9Q2)

## Installation

### With ReaPack (recommended)

Copy this link:

```
https://github.com/Gimmick-Studio/ReaAAF/raw/main/index.xml
```

1. If you don't have it yet, install [ReaPack](https://reapack.com).
2. In REAPER, open *Extensions › ReaPack › Import repositories…*, paste the link and confirm.
3. Open *Extensions › ReaPack › Browse packages* and search for **ReaAAF**.
4. Right-click › *Install*, then *Apply*.
5. Restart REAPER.

### By hand

1. Download `ReaAAF-windows-x64.zip` from the [Releases](https://github.com/Gimmick-Studio/ReaAAF/releases) page.
2. In REAPER, open *Options › Show REAPER resource path in explorer/finder*, then close REAPER.
3. Copy the contents of the zip's `UserPlugins` folder into REAPER's `UserPlugins` folder.
4. Open REAPER again.

You don't need Python either way.

## Quick start

| You want to… | Do this |
|---|---|
| Open an AAF as a new project | *File › Open project* and pick the `.aaf` file |
| Import an AAF and choose the options | *File › Import AAF…* |
| Export the project to AAF | *File › Export project as AAF…* |

The two AAF commands are also in the *Extensions* menu and in the action list (press `?` and search for "ReaAAF"), where you can assign a shortcut.

After opening an AAF as a new project, save it as `.rpp` with *File › Save project as…*.

## Import

### Window options

| Option | What it does |
|---|---|
| **Destination** | *New project* opens a new project. *Current project* adds tracks and markers to the open one, as a single undo step. |
| **Position** | Current project only: at the AAF's timecode or at the edit cursor. |
| **Join L/R mono pairs into stereo tracks** | Joins left/right pairs into one stereo track. |
| **Ignore the video tracks of the AAF** | Imports audio only. Useful when the AAF holds hundreds of camera clips, which slow REAPER down. |
| **Import a video file** | After OK you pick a video, such as an MP4 reference you received separately. It goes on a "Video" track at the top, aligned with the start of the AAF or with the cursor. |
| **Ignore the audio of that video file** | Keeps the picture and silences that video's audio. |

### What gets imported

| Element | In REAPER it becomes |
|---|---|
| Clips | Items with position, length and offset |
| Fades and crossfades | Fades and crossfades, with the curve shape if the AAF gives it |
| Clip gain | Item volume, or a take volume envelope if it changes over time |
| Clip pan | Take pan or take pan envelope |
| Track volume and pan | Fixed values or automation |
| Track mute and solo | Mute and solo |
| Inverted polarity | Inverted polarity |
| Disabled clips | Muted items |
| Stereo and multichannel clips | Stereo or multichannel items; channels stored in separate mono files are joined into one WAV |
| Markers | Markers with their color; markers with a duration become regions |
| Timecode | Project start (new project) |
| Frame rate | Project frame rate, also when you import into the open project |
| Video tracks | Video tracks at the top, linked to the original files |
| Media Composer rendered effects | The processed audio, if it is in the AAF |

### Where it looks for audio files

| Media type | Behavior |
|---|---|
| **Embedded** | Extracted to WAV in the `<AAF name> Media` folder |
| **Linked** | Searched at the path written in the AAF, then by name in the AAF's folder and its subfolders |
| **Avid MXF** | Converted to WAV (experimental) |
| **Video embedded in the AAF** | Not imported |

## Export

### Window options

| Option | Choices | What it does |
|---|---|---|
| **Media** | *Link original WAV files* | The AAF points to your files. Fastest. |
| | *Copy as mono WAV files* | Copies only the parts you use to `<AAF name> Media`, as mono files with BWF timecode. |
| | *Embed audio in the AAF* | All the audio inside a single AAF file. |
| **Edit rate** | *Samples* | Sample-accurate positions. |
| | *Video frames* | Frame positions, as in Avid. |
| **Stereo / multichannel** | *Split into mono tracks* | Each channel on its own mono track. |
| | *Multichannel clips* | A single stereo or multichannel clip. |
| **Mix automation written** | *On tracks* | Track automation, the AAF standard. |
| | *On clips* | Track volume and pan written into the clips. |
| **Handles** | Seconds | Extra audio before and after each clip, when files are copied, embedded or rendered. |
| **Render items AAF cannot describe** | On / Off | Converts to WAV what AAF can't describe: MP3, FLAC, OGG, changed playrate, reverse, loops, inverted polarity. |
| **Export volume / pan automation…** | On / Off | Volume and pan automation and clip gain envelopes. |
| **Export markers, regions and take markers** | On / Off | Markers, regions and take markers. |
| **Include muted items** | On / Off | Exports them as disabled clips instead of skipping them. |
| **Only selected tracks** | On / Off | Exports the selected tracks only. |
| **Include video tracks** | On / Off | Video tracks linked to the original files, not embedded. |
| **Also export the audio of video items** | On / Off | Exports the audio of the video files too. |

The window remembers your last choices. The export works from a temporary copy of the project, so your `.rpp` is never touched.

### How the project is translated

| In REAPER | In the AAF |
|---|---|
| Stereo track (with *Split*) | Two tracks, `Name.L` and `Name.R` |
| Multichannel track (with *Split*) | `Name.1`, `Name.2`, … |
| Items overlapping by more than a crossfade | Extra tracks `Name alt1`, `alt2`, … |
| Items with different channel counts on one track | Extra tracks, for example `Name 2ch` |
| Track volume | Fader, envelope, mute and folder volume, combined |
| Pan of a mono track | Pan of the AAF track, added to the take pan |
| Balance of a stereo track | Level difference between the two channels |
| Linear fade | Linear |
| Fade with a fast start / fast end | Log / Power |
| S-shaped fade | BSpline |
| Fixed lanes (REAPER 7) | Only the lane that plays |
| Track with video items | Video track linked to the original file |

Fade curves are approximate, because each program draws them its own way.

## Suggested settings per program

| Destination | Media | Edit rate | Stereo | Automation |
|---|---|---|---|---|
| **Pro Tools** | Copy as mono WAV | Samples | Split | On clips |
| **Media Composer** | Embed | Video frames | Split | On clips |
| **DaVinci Resolve / Fairlight** | Link or Copy as mono WAV | Video frames | Multichannel clips | On tracks |
| **Premiere / Audition** | Link | Samples | Multichannel clips | On tracks |

These are starting points taken from format documentation. They have not been checked in each of these programs yet.

## What doesn't carry over

AAF has no standard way to describe these:

| Element | Notes |
|---|---|
| FX, EQ, plug-ins and their automation | Render the item or track before exporting |
| Sends and routing | For buses, only folder volume and mute are kept |
| Pan of tracks with more than 2 channels | Not exported |
| Track colors | Not exported |
| MIDI | Not exported |
| Video dissolves | Exported as cuts |

## Test status

| Test | Status |
|---|---|
| Importing a Premiere AAF into REAPER | Tested |
| Exporting from REAPER and comparing with the original AAF | Tested |
| Automatic export and import on every build | Running |
| Installing from ReaPack on Windows | Tested |
| Opening exported AAFs in DaVinci Resolve | Tested on one short film with *Link* and *Video frames*: clips, durations and video tracks are correct. Other settings not tested yet |
| Opening exported AAFs in Pro Tools and Media Composer | Not tested yet |
| macOS | Not available yet |

The full checklist is in [TESTING.md](TESTING.md) (in Italian). If you try ReaAAF with one of these programs, tell me how it went in the [Issues](https://github.com/Gimmick-Studio/ReaAAF/issues).

## For developers

<details>
<summary>Command line</summary>

The converter also works without REAPER:

```
reaaaf export project.rpp output.aaf --media mono --fps 25 --handles 2
reaaaf import file.aaf project.rpp
reaaaf import file.aaf - --place-at 10      # prints the RPP with the AAF moved to 10 s
```

All the options: `reaaaf export -h` and `reaaaf import -h`.
</details>

<details>
<summary>Building</summary>

```
cmake -S extension -B build -DREAPER_SDK=<reaper-sdk>/sdk -DWDL_ROOT=<WDL>
cmake --build build --config Release
pip install -r tool/requirements.txt pyinstaller
pyinstaller --onedir --name reaaaf --paths tool --collect-submodules aaf2 tool/reaaaf_main.py
```

The `build.yml` workflow does this on every push. The `screenshots.yml` workflow, started by hand, remakes the images on this page.
</details>

## Support the project

ReaAAF is free. If it saves you time, you can [buy me a coffee on Ko-fi](https://ko-fi.com/U3P12CW9Q2).

## License

[MIT](LICENSE). ReaAAF uses [pyaaf2](https://github.com/markreidvfx/pyaaf2) (MIT), numpy (BSD), the REAPER SDK and WDL (Cockos).
