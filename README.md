# Coraline (Wii) reverse engineering

Everything here was produced from the disc in `DATA/`, which is left untouched. The full format
specification is in **[FORMATS.md](FORMATS.md)**.

## Using this repository

The repository holds tools and documentation only. No game files, and nothing extracted,
decoded, decompiled or converted from them, are included (see `.gitignore`). Bring your own
legally obtained copy of the game.

1. Install Python 3.10+. The reverse-engineering tools use only the standard library; the
   viewer app also needs `pip install -r requirements.txt`.
2. Extract your disc (for example with Dolphin: *Properties → Filesystem → Extract Entire Disc*)
   and put the result in `DATA/`, so that `DATA/files/global/` exists.
3. Generate the local data files the tools read, from `tools/`:
   - `python -I elfsyms.py ../DATA/files/Coraline_Wii.elf syms.txt` (symbol table)
   - `python -I build_names.py ../DATA/files ../DATA/files/Coraline_Wii.elf` (name dictionary, `hashdb.json`)
4. Run the tools below. `schemas.json` is checked in, because rebuilding it needs IDA Pro.

To regenerate `decomp/` with IDA Pro 9 (Hex-Rays PPC decompiler): run
`python -I tools/make_filemap.py DATA/files/Coraline_Wii.elf ida/filemap.txt`, then
`idat -A -S"ida/decomp_all.py <out dir> ida/filemap.txt" <a copy of Coraline_Wii.elf>`.
Gekko paired-single support needs `SIMD=PAIRED` in a copy of IDA's `cfg/ppc.cfg` placed under
an `IDAUSR` folder of your own.

`tools/dev/` holds the throwaway survey scripts used while working out the formats.

## License and notices

- The code and documentation in this repository are released under the [MIT License](LICENSE).
- `viewer/lib/three/` is [three.js](https://threejs.org), MIT-licensed by its authors (see its `LICENSE`).
- This is an unofficial fan project. It is not affiliated with or endorsed by the game's developer,
  publisher or licensors. The game, its characters, art, audio and text belong to their respective
  owners; none of it is included here, and you need your own copy of the game to use these tools.

## What's where

| Folder | Contents |
|---|---|
| `decomp/` | Hex-Rays pseudocode for all 13,749 functions in `Coraline_Wii.elf`, one file per original source file (`game/`, `sdk/`, `middleware/`); `INDEX.txt` lists the file → function counts |
| `scripts_decompiled/` | Every `.ds` script as structured pseudo-code (`.lua`) plus an exact instruction listing (`.dsasm`) |
| `extracted/` | Every container unpacked into its raw entries in the game's own formats, with `manifest.csv` per container (element index, key, recovered name, size); `INDEX.txt` summarises all containers |
| `decoded/` | Descriptors (`.ddf`), archetypes (`.at`) and string tables decoded to text; `script_api.txt` lists the 585 native script functions and their C++ implementations |
| `tools/` | The Python tools below, plus `hashdb.json` (name dictionary) and `schemas.json` (descriptor/component schemas, bone-type names) |
| `ida/` | IDA databases and the IDAPython scripts used to produce `decomp/` and the schemas |

## Tools

Run each one with `python -I`, from `tools/`. Paths below are relative to `tools/`.

| Command | Does |
|---|---|
| `extract.py ../DATA/files ../extracted` | Unpack every container (vaps, datasets, streamed files, `_s` cell tables) |
| `decompile_scripts.py ../DATA/files ../scripts_decompiled` | Decompile all scripts |
| `decode_data.py ../DATA/files ../decoded` | Decode descriptors, archetypes and string tables |
| `inspect_assets.py <entry or folder>` | Header-level summary of extracted entries: counts, formats, hierarchy, track key types, instance entries, collision shapes |
| `inspect_assets.py --validate ../extracted` | Check all 87,837 extracted asset entries (13 types) against the layouts in FORMATS.md |
| `build_names.py ../DATA/files ../DATA/files/Coraline_Wii.elf` | Rebuild `hashdb.json`, including the calibrated dictionary attack |
| `build_schemas.py ...` | Rebuild `schemas.json` from the ELF and the IDA dumps in `ida/out/` (only needed if those change) |

## Notes

- **Names.** The game stores CRC-32 hashes, not names. `hashdb.json` marks each recovered name `exact` (the string exists somewhere on the disc or in the ELF) or `guess` (dictionary attack, about 98% precision against random decoys). Decompiled scripts list their guessed names in each file's header. Unrecovered names show as `g_/f_/fn_xxxxxxxx` or `H#xxxxxxxx`.
- **Pseudocode.** The C in `decomp/` is readable, not compilable. The script pseudo-code prints `f(args)` callee-first, although the VM fetches the function value after evaluating its arguments. Every other operand is printed in its real evaluation order.

## Viewer for an extracted copy of the game

`Sharable tool/CoralineViewer.exe` is a single-file Windows app (29 MB, no Python needed) that works straight from anyone's own extracted disc. It bundles the converters, the viewer and a local web server; no game data is included.

1. Extract the disc, for example with Dolphin (right-click the game, then *Properties → Filesystem → Extract Entire Disc*).
2. Run `CoralineViewer.exe` and choose the extracted folder (or drag the folder onto the exe). It finds the game files inside: the folder holding `global/` and the `l_xxxx` level folders, up to three levels down. The folder is remembered for next time.
3. The window shows conversion progress and opens the viewer in the browser.
   - **First run:** it converts the game into `%LOCALAPPDATA%\CoralineViewer\<game id>`. The 3D side is ready after about a minute; audio and movies finish in the background (about 2 minutes in all, 2.9 GB with movies, about 1 GB without).
   - **Later runs:** they reuse the cache and open immediately. A second launch just opens the viewer of the one already running.

The window's *More* menu opens the converted files or the log, converts again from scratch, deletes the converted files (only what the converters wrote), or moves them to another drive; *Include movies* skips or adds the 1.9 GB of movies. Nothing is written to the game folder. Settings and the log live in `%LOCALAPPDATA%\CoralineViewer`.

Command line: `CoralineViewer.exe [game folder] [--no-video] [--rebuild] [--cache DIR] [--port N] [--no-browser] [--headless]`.

From the repository, `CoralineViewer.bat` or `python -I tools/coraline_app.py` runs the same app (Python 3 with `numpy` and `Pillow`). To rebuild the exe: `python -m venv --system-site-packages build/venv`, `build/venv/Scripts/python -m pip install pyinstaller`, then `build/venv/Scripts/python build/build_exe.py` (draws the icon with `build/make_icon.py`, writes `build/dist/CoralineViewer.exe`).

## Walk mode

In a level, *Explore as* picks any character the game has and *Walk around* drops it where the camera is looking (or at the player start, or where Coraline starts in the level's scenes). `W A S D` walk relative to the camera, `Shift` runs, `Space` jumps, dragging orbits the camera, the wheel zooms, `Esc` goes back to flying. Switching character while walking swaps it in place.

- **Animations:** each character's own idle / walk / run clips are chosen by name (shortest plain `idle_0n`, `walk_0n`, `run_0n`, skipping situational variants such as `box_`, `patrol_`, `landwalk`). Missing run → faster walk; no walk at all → the character glides in its idle. Coraline also falls (`fall_01`) and lands (`landstand_01`).
- **Speed:** the game's cycles are in place, so movement speed is measured from how far the feet travel through the walk / run cycle; feet do not slide. Coraline walks 1.3 and runs 3.7 units/s, about 2.1 units tall.
- **Collision:** the exported ICS hulls plus the level's opaque, static visible geometry (the terrain collision is not among the exported hulls), bucketed in a 2 m grid. See-through geometry (foliage, water, effects), hidden `unplaced_objects` and anything animated (doors, cabinets) are left out. Steps up to about a third of the character's height; sliding along walls; falling out of the level returns to the last solid ground. The camera pulls in instead of passing through walls.

## Converted assets and viewer

`converted/` holds everything in standard formats. `tools/convert_assets.py` builds the 3D side (about a minute) and `tools/convert_media.py` builds the audio, video and system files (about 35 s).

| Folder | Contents |
|---|---|
| `levels/<level>.glb` | Every placed object of the level (grid instances, their children, gameplay objects, plus script-spawned objects in an `unplaced_objects` group), textured, with the baked vertex lighting. Node extras carry the instance key, type, archetype and mesh keys. Moving objects carry their position/rotation/scale tracks as `object:<name>` animations |
| `levels/<level>_collision.glb` | The Havok collision (ICS) shapes in the same hierarchy: convex hulls in blue, triangle meshes in orange |
| `characters/<character>.glb` | All 44 characters from `char.ddf`: skinned mesh and skeleton in bind pose |
| `animations/<skeleton>.glb` | The skeleton plus every clip that drives it (about 600 clips over 36 skeletons). Bones are named by bone type, so the clips bind by name to the matching character; clip extras list the SkelAnim keys they came from |
| `scenes/<level>.json` | Scene recreation data: characters placed in the level (NPCs, enemies, the player start) and all 395 in-engine cutscenes. Each cutscene has its actors (character, start position and heading, animation sequence, voice lines with their trigger times), its cameras (eye/target or quaternion, field of view, roll, on/off tracks), and the level objects and sound effects its scripts trigger (doors, collapsing floors, props), with their start times |
| `audio/<folder>/<bank>/*.wav` + `index.json` | All 3,467 sounds from the FMOD FSB4 banks (music, effects, voice in English, French, German, Italian and Spanish), decoded from DSP ADPCM to 16-bit WAV. Loop points are stored as WAV `smpl` chunks, and voice lines carry their subtitles |
| `video/<fmv folder>/*.avi` + `.wav` | All 49 THP movies (English, French, Spanish). The original JPEG frames are repackaged as MJPEG AVI with PCM sound, with no re-encoding. Only the JPEG byte-stuffing is restored, because THP omits it. The soundtrack is also saved as WAV |
| `system/` | Disc banner (titles, images, jingle WAV, layouts), save icons, HOME-menu archives (images, fonts as glyph sheets, speaker sounds as WAV, MIDI, layouts), and a name dump of the FMOD event project |
| `textures/<folder>/*.png` + `index.json` | Every TexRom as RGBA PNG (6,300+) |
| `catalog.json` | Index used by the viewer |

```
cd tools
python -I convert_assets.py ../DATA/files ../converted            # levels, collision, characters, animations, scenes, textures
python -I convert_media.py ../DATA/files ../converted             # audio, video, system files
python -I convert_assets.py ../DATA/files ../converted --only levels --levels l_d1ow
python -I convert_assets.py ../DATA/files ../converted --only characters --embed-anims   # clips inside each character .glb (for Blender)
python -I serve_viewer.py --open                                    # viewer at http://127.0.0.1:8765/viewer/index.html
```

The viewer (`viewer/`, three.js r187 bundled, works offline) has five tabs:
- **Levels.** Fly camera; click an object to inspect it. Toggles cover vertex lighting, textures, object groups, placed characters (playing idles), ambient motion and collision. Ambient motion plays only the objects the game animates by itself: their animator is switched on at load. Cabinets, doors and fridges stay still until a scene's scripts move them. A separate debug toggle loops every object track. A level opens at the player start where the level defines one, and opening it lists its cutscenes. Playing one:
  - spawns the actors at their markers (NPCs who are acting are hidden from their placed spots) and runs their animation sequences on the scene clock;
  - moves the doors and props the scene's scripts trigger, with their sound effects;
  - cuts between the scene cameras;
  - plays the voice lines at their trigger times with paged subtitles in the chosen language.

  Coraline's outfit can be switched. You can scrub, pause, change speed, or drag to leave the scene camera. A link like `index.html#l_d2ow/gravyintro_d2ow` opens a scene directly.
- **Characters.** Clip list, timeline, speed and a skeleton overlay.
- **Audio.** Every sound, filterable by kind and language, with subtitles.
- **Video.** Plays the AVIs in sync with their soundtrack.
- **Textures.** A thumbnail grid with details.

Conversion rules, all taken from the engine code:
- **Textures.** CI8 palettes are two IA8 TLUTs recombined as {G,R} + {A,B}. Opaque groups are alpha-tested (cutoff 0.5, an assumption: the engine's reference value was not recovered). Translucent groups are blended, and additive/multiply modes are stored as material extras.
- **Geometry.** Quaternions are conjugated (row-vector `Mtx_Q`). Vertex colours are converted to linear space.
- **Skinning.** Inverse bind matrices are `Skin4Rom.matrix × inverse(bind world)`.
- **Animation.** Channels drive bones by bone type with absolute local TRS, and a channel without a scale track forces scale 1. Linear and LinQ14 keys are written exactly; Bézier and spline keys are sampled at 30 fps.
- **Level events in cutscenes** (`CameraComponent::NotetrackCB`, `AnimatorComponent::Message`, `AnimCtrl2::NoteTrackCB`, Deimos scripts):
  - At start the cutscene sends `play` to its cameras.
  - Camera note keys send a message (word 8) and can call a script (word 7, flag `0x200`).
  - Message→script components run scripts, which send `world.obj(key).message(...)`, start `createtimer` timers and call each other.
  - An animator that receives its start message can jump to a start fraction, then plays, plays to, or jumps to `time`. Times are fractions of the object's track range, and the whole subtree runs on that clock.
  - Object note keys play a sound (word 5), call a script and message the object.
  - Sound components resolve their FMOD event to WAVs through the event project.
- **Cutscenes** (`CutSceneInGameMgr`, `ActorComponent`, `CameraComponent`):
  - Actors start at their start marker and play their animation list back to back.
  - Each note-track key with flag `0x2000` plays the actor's next voice-over.
  - Voice events map to samples through the level's `vol_*` script functions.
  - Camera positions are local to the cutscene object.
  - The first camera whose on/off track is on is the one shown.
  - Field of view is horizontal (vertical = fov / aspect).
- **Audio.** FSB4 stereo data is interleaved every 2 bytes. Some mini-game music is genuinely stored at 4 kHz.

Known gaps:
- **Missing voice lines.** Six voice lines in Day 1 Normal World point to samples that are not on the disc (cut content).
- **Day 1, Other World doors.** The shared door scripts name the Normal World copies of the doors, which sit about 53 units away in this level's layout. The export redirects those events to the identical door next to Coraline and marks them `redirectedFrom`.
- **Partial engine chain.** The scene simulator follows notes, messages, message→script components, script sends/timers/calls, animators and sound components. Engine-native script calls (26) and effects spawned by notes are not reproduced.
