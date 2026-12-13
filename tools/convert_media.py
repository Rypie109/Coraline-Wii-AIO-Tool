"""Convert Coraline (Wii) audio, video and system files into standard formats.

usage: python -I convert_media.py <game files dir> <out dir> [--only audio,video,system] [--jobs N]

  audio/<folder>/<bank>/<sound>.wav + audio/<folder>/index.json
        every sound in every FMOD FSB4 bank (music, voice-over in five languages, effects),
        decoded from Nintendo DSP ADPCM to 16-bit PCM WAV; loops are kept as WAV 'smpl' loop points
        and voice lines carry their subtitle text in every language
  video/<fmv folder>/<movie>.avi + .wav + video/index.json
        THP movies re-wrapped as MJPEG AVI (the original JPEG frames, not re-encoded) with PCM
        sound, plus the soundtrack as WAV
  system/  disc banner (titles, images, jingle), save icons, HOME-menu archives (images, fonts,
        sounds, MIDI, layouts), FMOD event-project name dump
"""
import sys, os, json, glob, time, argparse, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from concurrent.futures import ProcessPoolExecutor, as_completed

from coraline.audio import parse_fsb4, decode_sample, wav_bytes, LOOP_NORMAL
from coraline.video import thp_to_avi
from coraline import nintendo as N
from coraline.hashes import crc

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LANG_TABLE = {'eng': 'us', 'fre': 'fr', 'ger': 'ge', 'ita': 'it', 'spa': 'sp'}


def safe(s):
    return ''.join(c if c.isalnum() or c in '_-.' else '_' for c in s)[:90]


def subtitle_tables(files):
    """language code -> {hash: text}, read from the game's binary string tables."""
    from coraline import descs
    out = {}
    for lang, code in LANG_TABLE.items():
        p = os.path.join(files, 'global', 'scripts', f'wiistr{code}.txt')
        if os.path.exists(p):
            out[lang] = {h: t for h, t in descs.parse_strings(open(p, "rb").read())[0]}
    return out


def bank_list(files):
    out = []
    for p in sorted(glob.glob(os.path.join(files, '**', '*'), recursive=True)):
        if not os.path.isfile(p) or os.path.getsize(p) < 64: continue
        with open(p, 'rb') as f:
            if f.read(4) != b'FSB4': continue
        rel = os.path.relpath(p, files).replace(os.sep, '/')
        out.append(rel)
    return out


def convert_bank(files, out, rel, subs):
    d = open(os.path.join(files, rel), 'rb').read()
    folder = rel.split('/')[0]
    bank = os.path.splitext(rel.split('/', 1)[1])[0].replace('/', '_')
    kind = 'voice' if '/vo/' in rel else 'music' if '/bgm/' in rel else 'effects'
    lang = bank.rsplit('_', 1)[-1] if kind == 'voice' else None
    dest = os.path.join(out, 'audio', folder, bank)
    os.makedirs(dest, exist_ok=True)
    recs, used = [], set()
    for i, s in enumerate(parse_fsb4(d)):
        base = safe(os.path.splitext(s.name)[0]) or f'sound_{i}'
        fn = base
        k = 1
        while fn in used:
            k += 1; fn = f'{base}_{k}'
        used.add(fn)
        try:
            pcm = decode_sample(d, s)
        except Exception as e:
            recs.append({'name': s.name, 'error': str(e)}); continue
        loop = (s.loop_start, min(s.loop_end, len(pcm) - 1)) if (s.mode & LOOP_NORMAL) and s.loop_end > s.loop_start else None
        with open(os.path.join(dest, fn + '.wav'), 'wb') as f:
            f.write(wav_bytes(pcm, s.rate, loop))
        r = {'name': os.path.splitext(s.name)[0], 'file': f'{bank}/{fn}.wav', 'bank': bank, 'kind': kind,
             'rate': s.rate, 'channels': s.channels, 'seconds': round(len(pcm) / s.rate, 3)}
        if loop: r['loop'] = [loop[0], loop[1]]
        if kind == 'voice':
            r['language'] = lang
            h = crc('sub_' + os.path.splitext(s.name)[0])
            text = subs.get(lang, {}).get(h)
            if text: r['subtitle'] = text
        recs.append(r)
    return folder, rel, recs


def convert_movie(files, out, rel):
    d = open(os.path.join(files, rel), 'rb').read()
    avi, wav, info = thp_to_avi(d)
    stem = os.path.splitext(rel)[0]
    p = os.path.join(out, 'video', stem)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.avi', 'wb') as f: f.write(avi)
    if wav:
        with open(p + '.wav', 'wb') as f: f.write(wav)
    info.update({'id': stem, 'source': rel, 'file': f'{stem}.avi', 'audioFile': f'{stem}.wav' if wav else None,
                 'bytes': len(avi), 'language': {'fmv': 'english', 'fmv_fr': 'french', 'fmv_sp': 'spanish'}.get(rel.split('/')[0])})
    return info


def convert_system(files, out):
    from PIL import Image
    sysdir = os.path.join(out, 'system')
    recs = []

    def save_png(img, rel):
        p = os.path.join(sysdir, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        Image.fromarray(img, 'RGBA').save(p); recs.append({'file': rel, 'type': 'image', 'width': int(img.shape[1]), 'height': int(img.shape[0])})

    def save_raw(data, rel, typ):
        p = os.path.join(sysdir, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f: f.write(data)
        recs.append({'file': rel, 'type': typ})

    def handle(path, data, prefix):
        """Convert one archive member; returns nothing, records outputs."""
        data = N.unwrap(data)
        stem, ext = os.path.splitext(path)
        try:
            if data[:4] == b'\x55\xaa\x38\x2d':
                for p2, d2 in N.u8_files(data):
                    handle(f'{stem}/{p2}', d2, prefix)
                return
            if ext == '.tpl' or data[:4] == b'\x00\x20\xaf\x30':
                imgs = N.tpl_images(data)
                for i, (img, info) in enumerate(imgs):
                    save_png(img, f'{prefix}/{stem}' + (f'_{i}' if len(imgs) > 1 else '') + '.png')
                return
            if data[:4] == b'BNS ':
                save_raw(N.bns_to_wav(data), f'{prefix}/{stem}.wav', 'audio'); return
            if data[:4] == b'RWAV':
                save_raw(N.rwav_to_wav(data), f'{prefix}/{stem}.wav', 'audio'); return
            if data[:4] == b'RFNT':
                for i, img in enumerate(N.brfnt_sheets(data)):
                    save_png(img, f'{prefix}/{stem}_glyphs{i}.png')
                save_raw(data, f'{prefix}/{path}', 'font'); return
        except Exception as e:
            recs.append({'file': f'{prefix}/{path}', 'error': repr(e)})
        typ = {'.mid': 'midi', '.brlyt': 'layout', '.brlan': 'layout animation'}.get(ext, 'data')
        save_raw(data, f'{prefix}/{path}', typ)

    # banner
    titles, u8 = N.imet_banner(open(os.path.join(files, 'opening.bnr'), 'rb').read())
    os.makedirs(sysdir, exist_ok=True)
    for p, d in N.u8_files(u8):
        handle(p.replace('meta/', ''), d, 'banner')
    # icons, HOME menu
    for p in sorted(glob.glob(os.path.join(files, 'global', 'icons', '*.tpl'))):
        handle(os.path.basename(p), open(p, 'rb').read(), 'icons')
    for p in sorted(glob.glob(os.path.join(files, 'global', 'hbm', '*'))):
        name = os.path.basename(p)
        d = open(p, 'rb').read()
        if name.endswith(('.txt', '.csv')):
            save_raw(d, f'home_menu/{name}', 'text'); continue
        handle(name, d, 'home_menu')
    # FMOD event project: name dump
    fev = os.path.join(files, 'global', 'snd_wii', 'coraline.fev')
    if os.path.exists(fev):
        names = N.fev_strings(open(fev, 'rb').read())
        save_raw(('\n'.join(names) + '\n').encode('utf-8'), 'fmod/coraline_fev_names.txt', 'text')
    for txt in ('system.cnf',):
        p = os.path.join(files, txt)
        if os.path.exists(p): save_raw(open(p, 'rb').read(), txt, 'text')
    with open(os.path.join(sysdir, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump({'bannerTitles': titles, 'files': recs}, f, indent=1)
    return len(recs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files'); ap.add_argument('out')
    ap.add_argument('--only'); ap.add_argument('--jobs', type=int)
    a = ap.parse_args()
    parts = set(a.only.split(',')) if a.only else {'audio', 'video', 'system'}
    t0 = time.time()
    cat_path = os.path.join(a.out, 'catalog.json')
    catalog = json.load(open(cat_path, encoding='utf-8')) if os.path.exists(cat_path) else {}
    with ProcessPoolExecutor(max_workers=a.jobs or os.cpu_count()) as ex:
        futs = {}
        if 'audio' in parts:
            subs = subtitle_tables(a.files)
            for rel in bank_list(a.files):
                futs[ex.submit(convert_bank, a.files, a.out, rel, subs)] = ('audio', rel)
        if 'video' in parts:
            for p in sorted(glob.glob(os.path.join(a.files, 'fmv*', '**', '*.thp'), recursive=True)):
                rel = os.path.relpath(p, a.files).replace(os.sep, '/')
                futs[ex.submit(convert_movie, a.files, a.out, rel)] = ('video', rel)
        if 'system' in parts:
            futs[ex.submit(convert_system, a.files, a.out)] = ('system', 'system')
        audio, videos = {}, []
        for f in as_completed(futs):
            kind, name = futs[f]
            try:
                r = f.result()
            except Exception:
                print(f'FAILED {kind} {name}:\n{traceback.format_exc()}', flush=True); continue
            if kind == 'audio':
                folder, rel, recs = r
                audio.setdefault(folder, []).extend(recs)
                print(f'audio {rel}: {len(recs)} sounds', flush=True)
            elif kind == 'video':
                videos.append(r); print(f'video {name}: {r["frames"]} frames, {r["duration"]}s', flush=True)
            else:
                print(f'system files: {r} outputs', flush=True)
    if 'audio' in parts:
        cat = []
        for folder, recs in sorted(audio.items()):
            recs.sort(key=lambda r: (r.get('kind', ''), r.get('bank', ''), r.get('name', '')))
            with open(os.path.join(a.out, 'audio', folder, 'index.json'), 'w', encoding='utf-8') as f:
                json.dump(recs, f, indent=0, ensure_ascii=False)
            cat.append({'folder': folder, 'sounds': len(recs), 'index': f'audio/{folder}/index.json',
                        'seconds': round(sum(r.get('seconds', 0) for r in recs), 1)})
        order = ['global', 'l_titl', 'l_d1ow', 'l_d1nw', 'l_d2ow', 'l_d2nw', 'l_d2dw', 'l_d3ow', 'l_d3nw', 'l_d3dw', 'l_d4ow', 'l_d4nw', 'l_d4dw', 'l_cred']
        cat.sort(key=lambda r: order.index(r['folder']) if r['folder'] in order else 99)
        catalog['audio'] = cat
    if 'video' in parts:
        videos.sort(key=lambda r: r['id'])
        with open(os.path.join(a.out, 'video', 'index.json'), 'w', encoding='utf-8') as f:
            json.dump(videos, f, indent=1)
        catalog['video'] = videos
    if 'system' in parts:
        catalog['system'] = 'system/index.json'
    with open(cat_path, 'w', encoding='utf-8') as f:
        json.dump(catalog, f, indent=1)
    print(f'done in {time.time() - t0:.0f}s -> {a.out}')


if __name__ == '__main__':
    main()
