# Decompile every function belonging to the listed original source files into one output file.
import bisect, idc, idautils, ida_auto, ida_name, ida_hexrays, ida_pro
ida_auto.auto_wait()
want_file, filemap, out_path = idc.ARGV[1], idc.ARGV[2], idc.ARGV[3]
want = [l.strip() for l in open(want_file) if l.strip()]
fm = [l.split(None, 1) for l in open(filemap) if l.strip()]
starts = [int(a, 16) for a, _ in fm]; files = [n.strip() for _, n in fm]
ida_hexrays.init_hexrays_plugin()
with open(out_path, 'w', encoding='utf-8') as out:
    for src in want:
        out.write(f"\n\n// ######## {src}\n")
        for ea in idautils.Functions():
            i = bisect.bisect_right(starts, ea) - 1
            if i < 0 or files[i] != src: continue
            name = idc.get_func_name(ea)
            out.write(f"\n// ===== {ea:08X} {name}\n// {ida_name.demangle_name(name, 0) or name}\n")
            try: out.write(str(ida_hexrays.decompile(ea)) + "\n")
            except Exception as e: out.write(f"// decompile failed: {e}\n")
ida_pro.qexit(0)
