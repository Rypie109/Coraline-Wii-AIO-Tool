# IDAPython batch script: decompile functions whose (mangled) names match regexes.
# usage: idat -A -S"decomp.py <patterns.txt> <out.c>" db
import re, sys, os
import idc, idaapi, idautils, ida_auto, ida_funcs, ida_name, ida_hexrays, ida_pro

ida_auto.auto_wait()
args = idc.ARGV[1:]
pat_file, out_file = args[0], args[1]
pats = [re.compile(l.strip()) for l in open(pat_file, encoding='utf-8') if l.strip() and not l.startswith('#')]
ok = ida_hexrays.init_hexrays_plugin()
with open(out_file, 'w', encoding='utf-8') as out:
    out.write(f"// hexrays={ok}\n")
    n = 0
    for ea in idautils.Functions():
        name = idc.get_func_name(ea)
        if not any(p.search(name) for p in pats):
            continue
        dem = ida_name.demangle_name(name, 0) or name
        out.write(f"\n// ===== {ea:08X} {name}\n// {dem}\n")
        try:
            cf = ida_hexrays.decompile(ea)
            out.write(str(cf) + "\n")
        except Exception as e:
            out.write(f"// decompile failed: {e}\n")
        n += 1
    out.write(f"\n// {n} functions\n")
ida_pro.qexit(0)
