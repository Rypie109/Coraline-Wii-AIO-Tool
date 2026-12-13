# IDAPython: list every call to the descriptor / component registration functions with the
# constant arguments resolved (ints, string literals, data addresses). Output: JSON lines.
import json, idc, idautils, ida_auto, ida_hexrays, ida_pro, ida_bytes

ida_auto.auto_wait()
out_path = idc.ARGV[1]
TARGETS = {
    'RegisterType__7DescMgrFiPCcPFP3XMLPv_iPFPv_viP15DescriptorEntryiPFPv_v': 'desc',
    'RegisterComponent__12ArchetypeMgrFiiP24ComponentStructDescEntryi': 'component',
    'AddFunction__10DScriptMgrFPCciPFii_vPv': 'script_fn',
    'AddClassFunction__10DScriptMgrFPQ22VM8VMObjectPCcPCciPFii_vPv': 'script_method',
}
ida_hexrays.init_hexrays_plugin()

def cstr(ea):
    s = idc.get_strlit_contents(ea, -1, idc.STRTYPE_C)
    return s.decode('latin1') if s else None

def arg_value(e):
    while e.op == ida_hexrays.cot_cast: e = e.x
    if e.op == ida_hexrays.cot_num: return {'int': e.numval()}
    if e.op == ida_hexrays.cot_obj:
        ea = e.obj_ea
        return {'addr': ea, 'name': idc.get_name(ea), 'str': cstr(ea)}
    if e.op == ida_hexrays.cot_ref and e.x.op == ida_hexrays.cot_obj:
        ea = e.x.obj_ea
        return {'addr': ea, 'name': idc.get_name(ea), 'str': cstr(ea)}
    if e.op == ida_hexrays.cot_str:
        return {'str': e.string}
    return {'expr': e.dstr()}

class V(ida_hexrays.ctree_visitor_t):
    def __init__(self, f, out):
        super().__init__(ida_hexrays.CV_FAST); self.f, self.out = f, out
    def visit_expr(self, e):
        if e.op == ida_hexrays.cot_call and e.x.op == ida_hexrays.cot_obj:
            nm = idc.get_name(e.x.obj_ea)
            if nm in TARGETS:
                self.out.write(json.dumps({'kind': TARGETS[nm], 'caller': idc.get_func_name(self.f),
                                           'at': e.ea, 'args': [arg_value(a) for a in e.a]}) + '\n')
        return 0

callers = set()
for nm in TARGETS:
    ea = idc.get_name_ea_simple(nm)
    for x in idautils.CodeRefsTo(ea, 0):
        f = idc.get_func_attr(x, idc.FUNCATTR_START)
        if f != idc.BADADDR: callers.add(f)
with open(out_path, 'w', encoding='utf-8') as out:
    for f in sorted(callers):
        try:
            cf = ida_hexrays.decompile(f)
            V(f, out).apply_to(cf.body, None)
        except Exception as ex:
            out.write(json.dumps({'error': str(ex), 'caller': idc.get_func_name(f)}) + '\n')
ida_pro.qexit(0)
