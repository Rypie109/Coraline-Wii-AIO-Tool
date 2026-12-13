# Coraline (Wii, RKLE) — file format specification

Recovered from `Coraline_Wii.elf` (unstripped CodeWarrior build: 30,246 symbols, 1,084 object
files) and checked against every file on the disc. All multi-byte values are **big-endian**.
Function names in brackets are the engine routines each rule comes from; their pseudocode is in
`decomp/`.

Validation status, from `tools/inspect_assets.py --validate` and the other tools:

| Data | Entries checked | Result |
|---|---|---|
| Container headers (`vaps`), incl. nested | 269 | all follow the layout rules |
| Animation tracks | 27,083 | sizes exact |
| Mesh records (Mesh3d) | 14,792 | sizes exact |
| Mesh data (Mesh3dData) | 12,757 | sizes exact |
| Textures (TexRom) | 6,337 | sizes exact |
| Skeletons / skins | 160 / 159 | sizes exact |
| Animations: in datasets / streamed | 394 / 228 | sizes exact; every streamed track offset lands inside its entry |
| Placed objects (RomInstance) | 21,274 | entry lists exact; unit rotations; embedded tracks well-formed |
| Collision (ICS) | 4,443 | shape walk ends exactly at the entry size |
| Map cells: Wii / PS2 byte order | 44 / 109 | every list in range, every index inside the instance table |
| Navigation areas / grids | 44 / 13 | sizes exact |
| Compiled scripts | 89 files, 3,961 functions | every function decodes to exactly its stated length |
| Descriptor / archetype / string files | 9 / 1 / 5 | every record parses to end of file |

Anything marked *unverified* below is read from code but not confirmed against data.

---

## 1. Hashing

Names are almost never stored. They are hashed with **Artifact::Crc32** [`Set__Q28Artifact5Crc32FPCvUlb`]:
standard reflected CRC-32 (polynomial 0xEDB88320, init 0xFFFFFFFF, final xor 0xFFFFFFFF,
identical to `zlib.crc32`), over the name bytes with ASCII `A`–`Z` folded to lower case.

Used for asset names, descriptor type IDs, script globals/fields/functions, string-table keys,
sound names and component types. The engine has a reverse table (`ReverseCrc32Mgr`), but the
release build never loads it (`LoadReverseCrc32Headers` is empty), so names have to be recovered
by dictionary: see `tools/hashdb.json` ("exact" = string found verbatim, "guess" = dictionary
attack, about 98% precision measured against random decoys).

---

## 2. Containers

### 2.1 VarArray (`vaps`) [`VarArray_NewROM`, `VarArray_Element`, `VarArray_Find`]

```
+0x00  char[4]  'vaps'
+0x04  u16      1, u16 3                  (version)
+0x08  u32      element count
+0x0C  u16      alignment shift s         data starts at align(0x20 + table size, 1<<s)
+0x0E  u16      flags (0x0c00/0x0d00/0x1c00/0x3c00 seen; not read by the loader)
+0x10  u32      data size
+0x14  u32      type ID (dataset slot, §2.3); 0 for top-level and streamed files
+0x18  u32      conversion/build ID (0x14761fad in streamed level files) [VarArray_ConvertionID]
+0x1C  u32      data offset (always equals the aligned value above)
+0x20  HashCompact (§2.2) with 12-byte elements { u32 key, u32 size, u32 offset-from-data-start }
```

**Element *i* is the *i*-th element of the HashCompact, in table order, not file order.** Other
data refers to entries by this index, and keys can repeat (animation-track arrays), so the order
matters. Lookup by key uses the hash table.

### 2.2 HashCompact [`HashCompact_Find`, `HashCompact_FindAll`]

```
+0x00  u32  bucket count B
+0x04  u32  element count N
+0x08  u32  offset of the bucket array (0x20)
+0x0C  u32  offset of the element array
+0x10  u32  element size
+0x14  u32  flags (0x01000000)
+0x18  8 bytes unused
+0x20  u32[B]  index of the first element in each bucket
       elements; each starts with its u32 key
```

Bucket = key mod B. Bucket *b* holds elements `[first[b], first[b+1])`; the last bucket ends at N.
The table's byte size is the element offset + N × element size.

### 2.3 Dataset [`Dataset_NewROM`, `Dataset_Fixup`, `aFixupTable`]

A Dataset is a VarArray whose elements are VarArrays. Each nested array's type ID (`+0x14`)
selects its slot; there are 24 slots.

| Type | Contents | Load fix-up |
|---|---|---|
| 0 | TexRom (texture) | `GL_AddTexRom` |
| 3 | Mesh3d | `Mesh3d_SetPtrs`; mesh-data key → type 4 |
| 4 | Mesh3dData | `Mesh3dData_Resolve` |
| 5 | Grid | `Dataset_FixGrid` |
| 6 | ICS (collision) | none (looked up by `Dataset_GetICS`) |
| 9 | AnimTrack | `AnimTrack_Prepare` |
| 12 | BoneArray (skeleton) | none |
| 13 | SkelAnim | track refs → indices into this dataset's type 9 array |
| 14 | RomInstance | mesh / ICS keys resolved, stream entries located |
| 22 | Skin4Rom | `Skin4Rom_FixPtrs` |

### 2.4 Disc layout and streaming [`UTGame::SetCityData`, `StreamMgr::AddStreamFile`]

Each level folder `l_xxxx/` holds:

| File | Loaded as | Holds |
|---|---|---|
| `l_xxxx.wii` | Dataset (`DB_QFile` 20) | grid, animation tracks, skeletons, skins |
| `a_xxxx.wii` | Dataset | level animations (SkelAnim + AnimTrack) |
| `g_xxxx.wii` | Dataset | gameplay-object textures, meshes, tracks, instances |
| `l_xxxx_{r,m,d,t,c,a,i}.wii` | streamed VarArrays, stream types 0–6 | §2.5 |
| `l_xxxx_s.wii` | stream type 9, `CDuplDataFile` | §2.6 |
| `bgm/*.wii`, `vo/vo_{eng,fre,ger,ita,spa}.wii` | FMOD | FSB4 sound banks |
| `scripts/*.ds` | `DScriptMgr` | compiled scripts (§5) |

`global/` holds:
- `global.wii`, `legal.wii`: datasets.
- `a_plyr.wii`: the player-animation dataset.
- `a_strm_s.wii`: stream type 7; 228 streamed SkelAnims, each entry is a SkelAnim with its tracks packed after it (§3.6).
- `gtex_s.wii`: stream type 3; streamed textures.
- `scripts/`, `snd_wii/`, `hbm/`, `icons/`.

### 2.5 Stream types

| Stream type | File | Contents | `_s` table |
|---|---|---|---|
| 0 | `_r` | RomInstance | 1 |
| 1 | `_m` | Mesh3d | 5 |
| 2 | `_d` | Mesh3dData | 4 |
| 3 | `_t`, `global/gtex_s` | TexRom | 3 |
| 4 | `_c` | map cells (`CellStr`) | 0 |
| 5 | `_a` | areas (`MapArea`) | — |
| 6 | `_i` | ICS collision | 2 |
| 7 | `global/a_strm_s` | streamed SkelAnim | — |
| 9 | `_s` | duplicated data | — |

### 2.6 Duplicated-data file `_s` [`CDuplDataFile::Update`, `FindData`, `StreamFileEntry::FindElement`]

The file starts with six consecutive HashCompacts, one per table in the order: cell,
rominstance, ics, texrom, mesh3ddata, mesh3d. Elements are `{ u32 key, u32 byte offset, u32 size }`
(sizes rounded up to 16 bytes). Assets are duplicated per map cell so the DVD reads one cell in one
pass. Tables 1–5 are byte-identical copies of the entries in the matching streamed files, checked
for every level. Only the cell table (1–9 entries per level) is unique: it holds the big-endian
Wii conversions of the cells, whose `_c` copies are still in PS2 byte order (§3.11).

---

## 3. Asset formats

### 3.1 TexRom (type 0) [`TexRom_MipMapImage`, `TexRom_MipMapSizeofLevel`, `GL_AddTexRom`, `TexRom_Palettized_CopyPalette`]

128-byte header:

```
+0x00  u32  PixType   bits 28-31 kind, bits 20-27 bits/pixel, bits 16-19 channel count,
                      low 16 bits = channel bit sizes
+0x04  u16  flags     0x08 wrap S, 0x10 wrap T, 0x100 texture parameter 45,
                      0x400 run-time texture: not uploaded, stored pixels unused
+0x06  u16  width     +0x08 u16 height     +0x0A u8 log2(width)   +0x0B u8 log2(height)
+0x0C  u32  extra bytes between the image and the palette (0 on this disc)
+0x20       GX texture register words written by the converter
+0x2C  u32  name hash (= key)
+0x38  u32  non-zero → animated texture (TexAnimMgr)
+0x80       level-0 image
```

Level size = max(w, bw) × max(h, bh) × bpp / 8. The block size (bw, bh) is 8×8 for compressed
kinds (6, 7, 0x80528004), 4×4 for kinds 4 and 5, and none otherwise. The mip walker exists, but
no texture on the disc stores more than level 0.

Kinds used on the disc:
- **0x30818000**: 8-bit indexed. The image (w × h bytes, GX tiled layout) is followed by the palette: two tables of 256 u16 entries (1024 bytes). The code copies the two halves in parallel, which suggests a 32-bit palette split for the GPU. *Unverified:* which channels each half holds.
- **0x41838880**: only as the two run-time placeholders (flag 0x400).

The loader also handles 0x52048888 (RGBA8), 0x60434000 / 0x70848000 / 0x80528004
(compressed), and RGBA4444 / RGBA5551 / RGB565 variants. No file on the disc uses them.

### 3.2 Mesh3d (type 3, stream `_m`) [`Mesh3d_SetPtrs`, `Mesh3dStr::Resolve`]

```
+0x00  u16  flags (bit 0: colour block present)
+0x02  u8   n = number of switchable external lights (ExtLightMgr)
+0x04  u32  run-time pointer → +0x10
+0x08  u32  key of its Mesh3dData (type 4 / stream `_d`)
+0x0C  u32  run-time pointer → +0x10 + 4n
+0x10  u32[n]  external light IDs
       then 2^n arrays of (vertex count × RGBA8) colours: one precomputed lighting set for
       every on/off combination of the n lights (vertex count from the paired Mesh3dData)
```

### 3.3 Mesh3dData (type 4, stream `_d`) [`Mesh3dData_Resolve`, `Mesh3d_Render`, `Mesh3d_RenderElements`]

124-byte header (31 words):

```
+0x00  u32  flags  low nibble = attributes: 0x3 pos+nrm, 0x9 pos+uv, 0xB pos+nrm+uv (else pos only)
                   bits 16-17 lighting: 0 none, 1 vertex colour, 2 normals, 3 normals + colour material
                   0x800: indices are triangle strips (GX 0x98), otherwise triangle lists (GX 0x90)
+0x04  u32  vertex count V
+0x08/0x0C/0x10  run-time pointers: positions / normals / UVs
+0x14  u32  index count I        +0x18 run-time pointer: indices
+0x1C  u16  group count G        +0x20 run-time pointer: groups
+0x24  f32  U scroll, +0x28 f32 V scroll (texture-matrix translation)
```

Data starts at +0x7C:

```
positions  f32[3] × V, then 32 - (12V & 31) bytes padding (always 1..32)
normals    f32[3] × V, same padding                  (only if nibble 3 or B)
UVs        f32[2] × V, then 32 - (8V & 0x18) bytes   (only if nibble 9 or B)
groups     32 bytes each:
             +0x00 u32 texture key (TexRom)    +0x0C u32 flags (0x10 → re-enable depth test)
             +0x10 u16 first index   +0x12 u16 index count
             +0x14 u16 kind: 1 draw, 3 extra texture layer, 5 frame-buffer effect pass
indices    u16 × I
```

### 3.4 Skin4Rom (type 22) [`Skin4Rom_FixPtrs`, `Skin4_Xform`]

```
+0x00  f32[16]  matrix, multiplied in front of every bone's skin matrix
+0x40  run-time pointer → +0x60
+0x44  u8   skin type
+0x48  u32  record count
+0x60       records
```

| Type | Record | Layout |
|---|---|---|
| 5 | 16 bytes per vertex | f32[3] bind position, u8 bone, 3 bytes padding |
| 6 | 32 bytes per vertex | f32[3] position, u8 bone, 3 bytes padding, f32[3] normal, padding |
| 3 | 48 bytes per 2 vertices | s16 bA0, s16 bA1, f32[3] posA, s16 bB0, s16 bB1, f32[3] posB, f32 wA0, wA1, wB0, wB1 |
| 4 | 80 bytes per 2 vertices | as type 3, then f32[3] nrmA (+0x30), f32[3] nrmB (+0x40) |

Bone fields in types 3 and 4 are byte offsets into the matrix palette (bone × 64). Per bone the
skin matrix is `M = Skin4Rom.matrix × skinMatrix[i] × bone_i` (row-vector order), transposed for
GX. Here `skinMatrix` is the array the character passes to `Skin4_New` (*unverified*: presumably
the inverse bind pose from `BoneArray_MakeInvMtx`). The result is Σ wₖ · (M_bk · p). Output
vertices replace the mesh positions and normals in vertex order. In types 5 and 6 the bone byte is
bone × 4 (the palette is read at `16 × byte`).

A skin's bone numbers follow the skeleton it was built for, which is not always the one `char.ddf`
lists. `character_dog_02` (type 6) is listed with the dog skeleton `e8d72c96`, but its vertex
groups match `6e435e38`, another 40-bone dog rig in `l_d3ow` with the same bone types in another
order. Matching is by group position: the centroid of each bone's vertices against that bone's bind
position.

### 3.5 BoneArray (type 12) [`BoneArray_*`, `AnimTableMgr::CreateTranslationTable`]

```
+0x00  u16  bone count (array size)   +0x02 u16 bone count
+0x05  u8   marker count              +0x08 u32 bone-type set hash
+0x0C  bones, 44 bytes each:
         +0x00 f32 quaternion x, y, z, w
         +0x10 f32 translation[3]
         +0x1C f32 scale[3]
         +0x28 u8  parent (255 = root)
         +0x2A u16 bone type (index into apzSkelBoneNames, 239 names; tools/schemas.json "bone_types")
       markers, 32 bytes each: f32 quaternion[4], f32 position[3], u8 parent bone at +0x1C
```

Matrices use row vectors (translation in row 3) [`BoneArray_MakeMtx`]:
`local = Scale × Mtx_QV(q, t)`, `world = local × parent.world`. Bone 1 also gets an optional
offset along its Z row.

`Mtx_Q` writes the textbook rotation matrix of (x, y, z, w) in row-major order. Because the engine
multiplies row vectors, in ordinary column-vector maths the rotation applied is that of the
**conjugate** quaternion.

Animation channels attach to bones by **bone type**, not by index, so one animation can drive
any skeleton that has the same bone types.

### 3.6 SkelAnim (type 13; streamed in `global/a_strm_s`) [`SkelAnim_*`, `SkelAnimStr::Resolve`, `Dataset_FixBoneAnims`]

```
+0x00  char[64]  name
+0x40  f32  start time    +0x44 f32 end time        (ticks: 4800 per second, 3ds Max convention)
+0x48  u32  channel count C (up to 64)              +0x4C u32 (64 in streamed entries)
+0x50  s32  notetrack ref (-1 = none)               +0x54 u32 bone-type set hash
+0x58  u16[64]  bone type of each channel
+0xD8  C × { s32 position ref, s32 rotation ref, s32 scale ref }   (-1 = none; no scale → 1)
```

In datasets, refs are element indices into the same dataset's AnimTrack array. In `a_strm_s`
entries, refs are byte offsets from the start of the SkelAnim, and the tracks are packed after the
header with the notetrack first. Duration = end − start; `SkelAnim_UpdateInterval` recomputes
both from the tracks' first and last keys.

### 3.7 AnimTrack (type 9) [`AnimTrack_Slice`, `AnimTrack_Interp`, `AnimKey_aInterpolators`]

```
+0x00  u8   key type      +0x01 u8 key size in 32-bit words      +0x04 u16 key count
+0x02  u8   flags: bits 0-1 before-first-key mode, bits 2-3 after-last-key mode
               (0 = clamp, otherwise wrap with fmod over the track length),
               0x10 prepared (run time), 0x20 write the wrapped time back to the caller
+0x08  keys (count × key size × 4 bytes)
```

Every key starts with its time in ticks, except LinQ14, whose u8 at +7 is a frame number
(× 160 ticks). The interpolators receive the two bracketing keys and a fraction *t*:

| ID | Key | Layout (f32 unless noted) | Interpolation | Tracks on disc |
|---|---|---|---|---|
| 0 | LinF | t, v | lerp | 0 |
| 1, 12 | LinV | t, v[3] | lerp | 9,267 + 242 |
| 2 | LinQ | t, q[4] | slerp | 0 |
| 3 | LinQV | t, q[4], v[3] | slerp + lerp | 0 |
| 4 | BezF | t, in, out, v | cubic Bézier, tangents × Δt/3 | 237 |
| 5, 13 | BezV | t, in[3], out[3], v[3] | P0 = v₀, P1 = v₀ + out₀·Δt/3, P2 = v₁ + in₁·Δt/3, P3 = v₁ | 1,023 + 658 |
| 8 | TcbQ | t, 5 parameters, q[4] at +24 | slerp (parameters unused) | 0 |
| 9 | SplV | t, v[3], cIn[3], cOut[3] | cubic Bézier with absolute control points | 626 |
| 10 | Note | t, event data | events via `Notetrack_Interp` | 344 |
| 11 | LinQ16 | t, s16 q[4] × 1/32767 | slerp | 227 |
| 14 | LinQ8 | t, s8 q[4] × 1/127 | slerp | 0 |
| 15 | CatV | t, v[3], prev[3], next[3] | Catmull-Rom, 0.5·(2, −5, 4, 3) form | 0 |
| 16 | LinQ14 | 8 bytes, see below | slerp | 14,459 |
| 17 | StpV | t, v[3] | step | 0 |

**LinQ14** packs a quaternion into 8 bytes. x, y and z are the s16 words at +0, +2 and +4 (top
14 bits significant). w is the s16 built as
`(byte6 << 8) | ((byte1 << 6) & 0xC0) | ((byte3 << 4) & 0x30) | ((byte5 << 2) & 0x0C)`.
All four are scaled by 1/32767, and byte 7 is the key's frame.

### 3.8 RomInstance: placed objects (type 14, stream `_r`) [`RomInstance_*`, `Dataset_FixInstance`, `RomInstanceStr::Resolve`, `FactoryMgr::CreateObj`, `ComponentContainerMgr::CreateContainer`]

Each RomInstance is one placed object with its own transform. Cells reach it by index through the
grid (§3.10).

108-byte header:

```
+0x00  u32  instance key
+0x04  u32  instance type; picks the archetype when +0x18 is 0 (types 2, 5 and 7, and type 1 with
            certain subtypes, map to fixed archetypes; type 4 creates nothing)
+0x08  u32  subtype hash         +0x0C u32 activation key (checked through FactoryMgr's active callback)
+0x10  u32  flags                +0x14 u32 hash (not traced)
+0x18  u32  archetype hash (0 = choose by instance type)
+0x1C  f32  position[3]
+0x28  f32  rotation quaternion (x, y, z, w); world matrix = Mtx_QV(rotation, position)
            lights (type 7) store zeros; instances with a camera entry store camera values here
+0x38  5 × u32  run-time pointers to the payloads of entries 21–25 (-1 in the file)
+0x4C  f32  bounding radius around the local origin
+0x50  f32  AABB min[3]          +0x5C f32 AABB max[3]
+0x68  u32  entry-list length in words
+0x6C  entries { u32 kind, u32 length in words including this 8-byte head, payload }
```

Instance types on the disc: 17 (11,170), 2 (7,308), 0 (1,090), 7 (1,016), 4 (689), 6 (1).

| Kind | Payload | Words | Entries on disc |
|---|---|---|---|
| 0, 1 | Mesh: Mesh3d key (replaced by a pointer at load), mesh name hash | 4 | 14,806 |
| 2 | Collision: ICS key, ICS name hash | 4 | 5,269 |
| 4 | Light parameters | 21 | 1,016 |
| 5 | Camera parameters | 28 | 407 |
| 8 | One hash (not traced) | 3 | 3,176 |
| 12 | Tree data (TreeComponent) | — | 0 |
| 14 | Component data for the archetype's components (`ComponentContainerGeneral::Init`; a 2-word entry means none) | varies | 10,513 |
| 19 | Cell info | 4 | 347 |
| 20 | Children: u32 count, then child instance keys (streamed recursively) | 3 + n | 1,635 |
| 21 | Position track: an AnimTrack (BezV / LinV keys) | varies | 1,113 |
| 22 | Rotation track: AnimTrack (LinQ14 / LinQ16) | varies | 1,278 |
| 23 | Notetrack: AnimTrack (Note) | varies | 217 |
| 24 | Spline path: AnimTrack (SplV), read by `SplineLocomotion` | varies | 610 |
| 25 | Second vector track: AnimTrack (BezV2 / LinV2), *unverified*: probably scale | varies | 636 |

### 3.9 ICS collision (type 6, stream `_i`) [`IcsStr::Resolve`, `HavokPhysics::CreateShapeFromStream`, `HavokData_*`]

```
+0x00  u32  0x1EE7BABE
+0x04  f32  centre[3]                  (becomes an hkVector4 with w = 1)
+0x10  f32  3×3 matrix (rows)          (becomes an hkMatrix3)
+0x34  u32  shape count
+0x40  shapes, each a u32 kind followed by its body
```

Triangle soup (kind 1), built as an hkpMeshShape inside an hkpMoppBvTreeShape:

```
+0x00  u32  vertex count V      +0x04 u32 triangle count T      +0x08 u32 MOPP code bytes M
+0x0C  f32  MOPP code offset[3], f32 scale
+0x1C  f32  vertices[V][3]
       u16  triangles[T][3], padded to 4 bytes
       u8   MOPP code[M], padded to 16 bytes
```

Convex hull (any other kind), built as an hkpConvexVerticesShape:

```
+0x00  u32  vertex-group count N    +0x04 u32 vertex count    +0x08 u32 plane count P
+0x0C  f32  AABB min[3], pad, AABB max[3], pad
+0x2C  N × 48 bytes: four vertices each, stored as x[4], y[4], z[4]
       P × f32[4] planes
```

Several shapes in one entry are combined into a list shape. On the disc: 8,506 hulls and 42
triangle soups.

### 3.10 Grid: the level's instance table (type 5, in the main level dataset) [`Dataset_FixGrid`, `CityMgr`, `CityGridCellIterator_*`]

```
+0x00  u32  instance count N          +0x04 run-time pointer → +0x10
+0x08  u16  second-table count M      +0x0C run-time pointer → second table
+0x10  N × 12 bytes CityGridInstance { u32 RomInstance key, u16 reference count, u16, u32 object pointer }
       M × 8 bytes, second table (not traced: a u32 rising in steps of 0x80, then a u16 count)
```

The run-time fields are 0 in the file. Size = 16 + 12N + 8M for every level.

### 3.11 Map cells (stream `_c`; `_s` table 0) [`CellStr::Resolve`, `CityGridCellIterator_New`]

The `_c` files keep every cell in PS2 byte order (little-endian), unconverted. The Wii build streams
cells from the `_s` cell table instead. That table holds big-endian conversions of the cells the Wii
game uses, with each field swapped at its own width (u8, u16, u32); one flag byte also differs.
Layout, big-endian form:

```
+0x00  u8[4]  byte 3 = view count V
+0x04  8 × u32 offsets (relocated at load): the bounds (96 bytes), a 32-byte block (not traced), then
           key lists of cells, instances, collision, meshes, mesh data and textures (u32 keys)
+0x24  6 × { u16 0, u16 count } for those six key lists
+0x3C  6 × u32 offsets (relocated; all empty on the disc)
+0x54  u8[4]; u8[4] flags (bit 7 of +0x58 set in the Wii copies)
+0x64  u16, u16 permanent-object count     +0x68 u32 offset of the permanent-object index list (u16[])
+0x6C  V × u32 offsets of view lists, each { u16 count, u16 indices into the grid's instance table }
```

The bounds are six planes `{ f32 nx, ny, nz, d }`; a point is inside when `n·p ≤ d` for all six.
On the disc they are axis-aligned boxes. For example, Day 2 Normal World's garden cell spans
x −97…96, z −108…55, and the house cells x −177…−159.

The cell key list names the cells loaded together with this one: each house room lists all nine
house cells. Cells whose lists are all empty only mark out space inside such a group.

The key lists give the streamer every resource the cell needs; their counts equal the level's `_s`
table sizes. The view lists and the permanent list select which grid instances exist while the
cell is loaded. In `_s` a level may convert only some of its cells (Day 2 Normal World converts
one of twelve), so the full set of grid instances per cell comes from the instance key lists of
the `_c` cells. Almost every placed object of a level belongs to at least one cell; the game draws
only those of the cell the player is in and of the cells linked to it.

### 3.12 Areas: AI navigation (stream `_a`) [`AiMapStr`, `MapCellMgr::UpdateInt`, `MapArea_*`]

```
+0x00  u32  area key (0x00N00000)
+0x04  f32  AABB min[3], max[3]
+0x1C  u32  count A        +0x20 / +0x24 run-time pointers (u32 table, MapAreaData)
+0x28  u32  non-zero → MapAreaData present
+0x2C  run-time pointer → +0x40         +0x30 u32 size B of the block at +0x40
+0x40  B bytes (not traced), then u32[A], then MapAreaData
```

MapAreaData:

```
+0x00  u32 sector count S    +0x04 u32 neighbour-area count    +0x08 u32 portal count
+0x0C  u32 saved-portal count             +0x14 u32 sector-offset table bytes
+0x18  u32 sector block bytes             +0x1C..+0x30 run-time pointers
+0x34  u32[S] sector offsets (relative to the sector block), then the sector block, then u32
       neighbour-area keys, 28-byte portals, and 8-byte { save key, portal index } records
```

A sector is a 36-byte header, then its planes, then a u32 list:

| Header byte | Meaning |
|---|---|
| `+0x14` | kind: 1 and 2 are not walkable |
| `+0x16` | u32-list count |
| `+0x17` | plane count |

Planes are f32[4] each, or 4 bytes each for kind 1. The first plane, negated, is the ground plane.
A point is inside a sector when it is inside all of its planes (`Point_in_ConvexHull`). The
saved-portal records restore each portal's open or closed state from the mission save. 6 of the
44 areas carry no navigation data.

---

## 4. 0x1BADBABE data files

These all begin with u32 0x1BADBABE. Without that magic, the engine treats the file as source
text (XML, or script source).

### 4.1 Descriptors (`.ddf`) [`DescMgr::LoadFile`, `RegisterType`, `ParseXMLDescriptor`, `SetDefaults`]

After the magic comes a run of records, each a 20-byte header, a u32 size and that many bytes of
the C struct:

```
u32  record name hash    u32  type ID = Crc32(type name)   u32  10000   u32  0x00010001
u32  converter pointer (garbage)
```

The 41 types are registered with
`RegisterType(id, name, xmlParser, fixup, structSize, DescriptorEntry*, count, flip)`. 33 of them
carry a table of 84-byte `DescriptorEntry`s:

| Word | Meaning |
|---|---|
| 0 | field type |
| 1 | struct offset |
| 2 | name |
| 3 | keyword attribute (rows indexed by name) |
| 4 / 5 | name table / count (enum, bitfield, keyword rows) |
| 6 | row counter offset |
| 7 | row stride / string length / list length |
| 8 | custom parser |
| 10 / 11 / 12–14 | default: float / int / vec3 |
| 15–17 | debug-menu min / max / step |

Field types:

| Type | Meaning |
|---|---|
| 0 | Row group (named section, possibly an array) |
| 1 | Float (also the fallback for unknown types) |
| 2 | Int |
| 3 | Angle, stored in radians (degrees × 0.0174533) |
| 4 | cos(angle) |
| 5 | cos(angle / 2) |
| 6 | Vec3 |
| 7 | Bool |
| 9 | Name hash |
| 10 | Hashes of `name`, `name_lod1`, … |
| 11 | char[n] |
| 12 | RGBA (0–255 → 4 floats) |
| 13 | Enum index |
| 14 | Bit field |
| 15 | Custom parser |

The other 8 types (character, animtable, characterblendmask, halodesc, font, ragdoll, sfxbanks,
sounds) are parsed by hand-written XML functions. `decode_data.py` dumps those field by field and
lists the XML tags their parser reads.

`sounds.ddf` and `sndbnk.ddf` are XML text, read by `DescMgr::AddXML`.

### 4.2 Archetypes (`.at`) [`ArchetypeMgr::LoadFile`, `ParseFile`, `RegisterComponent`]

```
repeat until end of file:
  u32 archetype count
  per archetype: 88-byte header:
      +0x00 name hash   +0x04 flags (deprecated / persistent / globalsave bytes)   +0x08 component count
      +0x0C up to 16 component pointers (run time)
      +0x4C factory hash   +0x50 update-script hash   +0x54 event-script hash
    per component:
      12-byte header (+0x04 = component type hash), u32 size, struct bytes
      then, for each schema field of type 6 or 9, in schema order:
        s32 table index; if -1: u32 rows, u32 row bytes, then rows × row bytes + 4 bytes of table
        (tables are shared: a later index refers to an earlier inline table)
```

Each of the 95 component types is registered with
`RegisterComponent(type hash, struct size, ComponentStructDescEntry*, count)`. Entries are 24 bytes:
`{ u32 field name hash, u32 type, u32 offset, 3 × u32 reserved }`.

| Component field type | Meaning |
|---|---|
| 1, 11, 12, 13, 16 | Float variants |
| 2 | 32-bit int / bool / hash |
| 3 | Vec3 |
| 5 | String → hash |
| 6, 9 | Table (trailing data, above) |
| 7 | pos[3] + quat[4] |
| 8 | Bounding box: min[3], max[3] |
| 10 | Bool |
| 14, 15 | int[4] |

### 4.3 String tables (`wiistr{us,fr,ge,it,sp}.txt`) [`StringMgr`, `DB_GetString`]

After the magic: records of `{ u32 key hash, u32 byte length including NUL, bytes }`, with no
padding. About 1,150 strings per language.

### 4.4 Plain-text files

- `filt_*.txt`: word-filter lists.
- `l_cred/scripts/credits.cre`: credits text.
- `hbm/config.txt`, `hbm/*.csv`: Nintendo HOME Menu configuration.

---

## 5. Deimos scripts (`.ds`) [`DScriptMgr::LoadScript`, `VM::RunCode`, `VM::Call`, `vm.cpp`]

### File layout

```
u32 0x1BADBABE   u32 function count
per function:  u32 name hash   u32 parameter count   u32 code words   u32 code[...]
```

A file that doesn't start with the magic is compiled from source at load time. The flex/bison
compiler is in the binary (`parse.cpp`, `syntaxtree.cpp`, `IntermediateCode`), but every shipped
script is precompiled.

### Machine model

The VM is register-based. Each call frame has up to 256 registers, each an 8-byte VarType
`{ u16 type, u16 0, u32 value }`. VarType types are 0 nil, 1 bool/int, 2 number (f32), 3 string,
4 table, 5 function, 6 hash, 7 iterator.

- Parameters arrive in r0…r(n−1).
- Globals (functions included) live in one hash table keyed by Crc32.
- Tables have 17 buckets and are keyed by Crc32 for string keys, otherwise by the raw value.

### Instruction encoding

The low byte of each word is the opcode. The operand fields are:
- `A` = bits 8–15, `B` = bits 16–23, `C` = bits 24–31.
- `X8` = word >> 8 (signed) and `X16` = word >> 16 (signed).
- `+w` means the next code word is an operand.

| Op | Mnemonic | Effect |
|---|---|---|
| 1 | LOADNIL | r[X8] = nil |
| 2 | LOADBOOL | r[A] = X16 ≠ 0 |
| 3 | LOADNUM +w | r[X8] = f32(w) |
| 4 | LOADSTR +str | r[X8] = inline C string padded to 4 bytes |
| 5 | LOADHASH +w | r[X8] = hash w |
| 6 | MOVE | r[X16] = r[A] |
| 7 | GETGLOBAL +w | r[X8] = G[w] (nil if absent) |
| 8 | SETGLOBAL +w | G[w] = r[X8] |
| 9 | COPYGLOBAL +w1 +w2 | G[w2] = G[w1] |
| 10–13 | ADD, SUB, MUL, DIV | r[C] = r[A] op r[B] |
| 14 | CONCAT | r[C] = str(r[A]) .. str(r[B]) |
| 15 | NOT | r[X16] = not r[A] |
| 16–19 | EQ, NE, LT, GT | r[C] = r[A] op r[B] (strings compare with strcmp) |
| 20–21 | AND, OR | r[C] = r[A] op r[B] |
| 22 | NEWTABLE | r[X8] = {} |
| 23 | GETFIELD +w | r[X16] = r[A][w] |
| 24 | GETINDEX | r[C] = r[A][key(r[B])] |
| 25 | SETFIELD +w | r[A][w] = r[X16] |
| 26 | SETINDEX | r[A][key(r[B])] = r[C] |
| 27 | ITERINIT | r[A] = iterator over r[B]; r[C] = first value |
| 28 | ITERNEXT | r[X16] = next value of r[A] (nil at end) |
| 29 | JMP | pc = X8 (word index in the function) |
| 30–31 | JMPIF, JMPIFNOT | if (not) r[A]: pc = X16 |
| 32 | CALL +ret | call r[A] with r[B..B+C−1]; result → r[ret] (−1 = discard) |
| 33 | RET | return |
| 34 | RETVAL | return r[X8] |
| 35 | LINE | source line X8 (debug) |

A call runs in a new frame based at caller base + B, which overlaps the caller's registers from
B up. The compiler evaluates arguments before it loads the function value.

The 585 native functions are registered with `AddFunction(name, params, impl)` (globals) and
`AddClassFunction(table, name, qualified, params, impl)` (methods). They are listed with their C++
implementations in `decoded/script_api.txt`.

---

## 6. Standard formats

| Files | Format |
|---|---|
| `bgm/*.wii`, `vo/vo_*.wii`, `snd_wii/*.fsb` | FMOD FSB4 sound banks |
| `snd_wii/coraline.fev` | FMOD Designer event project |
| `fmv*/**/*.thp` | Nintendo THP video |
| `hbm/*.arc` | Nintendo U8 archives (HOME Menu) |
| `*.tpl` | Nintendo TPL textures |
| `opening.bnr` | IMET banner |
| `coraline_wii.dol` | boot executable (same code as the ELF) |

---

## 7. Executable

`Coraline_Wii.elf` maps code to 1,084 object files through the per-file section symbols in its
symbol table. `decomp/` holds Hex-Rays pseudocode for all 13,749 functions, one file per original
source file:

| Folder | Contents | Files |
|---|---|---|
| `game/` | engine and game code | 431 |
| `sdk/` | Revolution SDK, MSL C/C++, TRK | 292 |
| `sdk/nw4hbm/` | NW4HBM | 31 |
| `middleware/havok/` | Havok | 242 |
| `middleware/fmod/` | FMOD | 77 |
| `middleware/livemove/` | AiLive LiveMove | 6 |

Pseudocode is not compilable as-is. Paired-single (Gekko) instructions appear as inline `psq_*`
asm.
