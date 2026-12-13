# Full Hex-Rays decompile of every function, split into the original source files.
import os, bisect, idc, idautils, ida_auto, ida_name, ida_hexrays, ida_pro, ida_lines, ida_funcs
ida_auto.auto_wait()
root = idc.ARGV[1]
fm = [l.split(None, 1) for l in open(idc.ARGV[2]) if l.strip()]
starts = [int(a, 16) for a, _ in fm]; files = [n.strip() for _, n in fm]
def group(fn):
    lo = fn.lower()
    if lo.startswith('hk'): return 'middleware/havok'
    if lo.startswith('fmod'): return 'middleware/fmod'
    if lo.endswith('.cxx'): return 'middleware/livemove'
    if lo.startswith(('hbm', 'lyt_', 'ut_')): return 'sdk/nw4hbm'
    if lo.endswith(('.c', '.cp', '.s')): return 'sdk'
    return 'game'
ida_hexrays.init_hexrays_plugin()
handles = {}; counts = {}; fails = 0; total = 0
for ea in idautils.Functions():
    i = bisect.bisect_right(starts, ea) - 1
    src = files[i] if i >= 0 else 'unknown.c'
    path = os.path.join(root, group(src), src + ('' if src.endswith('.c') else '.c'))
    if path not in handles:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handles[path] = open(path, 'w', encoding='utf-8')
        handles[path].write(f"// Decompiled from Coraline_Wii.elf - original source file: {src}\n"
                            f"// Hex-Rays pseudocode (not compilable as-is). Addresses are Wii virtual addresses.\n")
    out = handles[path]
    name = idc.get_func_name(ea)
    dem = ida_name.demangle_name(name, 0) or name
    out.write(f"\n// ===== {ea:08X}  {name}\n// {dem}\n")
    total += 1
    try:
        cf = ida_hexrays.decompile(ea)
        out.write(str(cf) + "\n")
    except Exception as e:
        fails += 1
        out.write(f"// decompile failed ({e}); disassembly:\n")
        f = ida_funcs.get_func(ea)
        for h in idautils.Heads(f.start_ea, f.end_ea):
            out.write("//   %08X  %s\n" % (h, ida_lines.tag_remove(idc.generate_disasm_line(h, 0) or '')))
    counts[src] = counts.get(src, 0) + 1
for h in handles.values(): h.close()
with open(os.path.join(root, 'INDEX.txt'), 'w') as ix:
    ix.write(f"{total} functions, {fails} fell back to disassembly, {len(counts)} source files\n")
    for s in sorted(counts): ix.write(f"{group(s)}/{s}: {counts[s]}\n")
ida_pro.qexit(0)
