# IDAPython: for every descriptor XML parser function, list the XML_Tag* reads it performs:
# tag string, reader kind (1f/1i/1b/1z/3f/4f/4i...) and the destination expression text.
import json, re, idc, idautils, ida_auto, ida_hexrays, ida_pro

ida_auto.auto_wait()
funcs_file, out_path = idc.ARGV[1], idc.ARGV[2]
wanted = [l.strip() for l in open(funcs_file) if l.strip()]
ida_hexrays.init_hexrays_plugin()

def strarg(e):
    while e.op == ida_hexrays.cot_cast: e = e.x
    if e.op == ida_hexrays.cot_obj:
        s = idc.get_strlit_contents(e.obj_ea, -1, idc.STRTYPE_C)
        return s.decode('latin1') if s else idc.get_name(e.obj_ea)
    if e.op == ida_hexrays.cot_str: return e.string
    return e.dstr()

class V(ida_hexrays.ctree_visitor_t):
    def __init__(self, fname, out):
        super().__init__(ida_hexrays.CV_FAST); self.fname, self.out = fname, out
    def visit_expr(self, e):
        if e.op == ida_hexrays.cot_call and e.x.op == ida_hexrays.cot_obj:
            nm = idc.get_name(e.x.obj_ea) or ''
            m = re.match(r'XML_Tag(\w+?)__', nm)
            if m and len(e.a) >= 3:
                self.out.write(json.dumps({'func': self.fname, 'kind': m.group(1), 'tag': strarg(e.a[1]),
                                           'dest': [a.dstr() for a in list(e.a)[2:]]}) + '\n')
        return 0

with open(out_path, 'w', encoding='utf-8') as out:
    for nm in wanted:
        ea = idc.get_name_ea_simple(nm)
        if ea == idc.BADADDR: continue
        try:
            V(nm, out).apply_to(ida_hexrays.decompile(ea).body, None)
        except Exception as ex:
            out.write(json.dumps({'func': nm, 'error': str(ex)}) + '\n')
ida_pro.qexit(0)
