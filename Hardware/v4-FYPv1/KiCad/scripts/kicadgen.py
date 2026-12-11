"""Minimal KiCad 9 schematic generator.

Writes hierarchical .kicad_sch files where every symbol pin gets a short wire
stub ending in a net label, global label, power symbol or no-connect flag.
Stock symbols are copied (flattened) from the installed KiCad libraries;
custom symbols are built from pin tables.
"""
import copy
import math
import os
import re
import uuid

KICAD_SHARE = r"C:\Program Files\KiCad\9.0\share\kicad"
GRID = 1.27
PITCH = 2.54
SCH_VERSION = "20250114"
SYM_VERSION = "20241209"
_NS = uuid.UUID("6f1c2f0e-4a51-4f43-9e43-2b1a8f0c7d11")


# --------------------------------------------------------------------------
# S-expressions
# --------------------------------------------------------------------------
class Q(str):
    """Quoted string atom."""


def parse_sexpr(text):
    tokens = re.finditer(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+', text)
    stack, cur = [], []
    for m in tokens:
        t = m.group(0)
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif t.startswith('"'):
            cur.append(Q(t[1:-1].replace('\\"', '"').replace("\\\\", "\\")))
        else:
            cur.append(t)
    return cur


def fmt_num(v):
    if isinstance(v, str):
        return v
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _atom(a):
    if isinstance(a, Q):
        return '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(a, bool):
        return "yes" if a else "no"
    if isinstance(a, (int, float)):
        return fmt_num(a)
    return str(a)


def dump_sexpr(node, indent=0):
    if not isinstance(node, list):
        return _atom(node)
    if not any(isinstance(c, list) for c in node):
        return "(" + " ".join(_atom(c) for c in node) + ")"
    pad = "\t" * (indent + 1)
    head = []
    rest = []
    for c in node:
        if isinstance(c, list) or rest:
            rest.append(c)
        else:
            head.append(c)
    out = "(" + " ".join(_atom(c) for c in head)
    for c in rest:
        out += "\n" + pad + dump_sexpr(c, indent + 1)
    return out + "\n" + "\t" * indent + ")"


def find(node, key):
    for c in node:
        if isinstance(c, list) and c and c[0] == key:
            return c
    return None


def find_all(node, key):
    return [c for c in node if isinstance(c, list) and c and c[0] == key]


def uid(*parts):
    return str(uuid.uuid5(_NS, "/".join(str(p) for p in parts)))


def font(size=1.27, bold=False):
    f = ["font", ["size", size, size]]
    if bold:
        f.append(["bold", "yes"])
    return f


def effects(size=1.27, justify=None, hide=False, bold=False):
    e = ["effects", font(size, bold)]
    if justify:
        e.append(["justify"] + justify.split())
    if hide:
        e.append(["hide", "yes"])
    return e


# --------------------------------------------------------------------------
# Library symbols
# --------------------------------------------------------------------------
_lib_cache = {}


def _load_lib(lib):
    if lib not in _lib_cache:
        path = os.path.join(KICAD_SHARE, "symbols", lib + ".kicad_sym")
        with open(path, encoding="utf-8") as f:
            root = parse_sexpr(f.read())[0]
        _lib_cache[lib] = {s[1]: s for s in find_all(root, "symbol")}
    return _lib_cache[lib]


def _rename_units(sym, old, new):
    for c in sym:
        if isinstance(c, list) and c and c[0] == "symbol":
            name = c[1]
            if name.startswith(old + "_"):
                c[1] = Q(new + name[len(old):])


def stock_symbol(lib, name):
    """Return a flattened copy of a stock library symbol, named 'name'."""
    syms = _load_lib(lib)
    sym = copy.deepcopy(syms[name])
    ext = find(sym, "extends")
    if ext:
        parent = stock_symbol(lib, ext[1])
        props = find_all(sym, "property")
        flat = [c for c in parent if not (isinstance(c, list) and c and c[0] == "property")]
        flat[1] = Q(name)
        # keep parent's structure, swap in child's properties right after flags
        idx = next(i for i, c in enumerate(flat) if isinstance(c, list) and c[0] == "symbol")
        flat[idx:idx] = props
        _rename_units(flat, ext[1], name)
        sym = flat
    return sym


def set_property(sym, key, value):
    p = next((p for p in find_all(sym, "property") if p[1] == key), None)
    if p is None:
        p = ["property", Q(key), Q(value), ["at", 0, 0, 0], effects(hide=True)]
        idx = max(i for i, c in enumerate(sym) if isinstance(c, list) and c[0] == "property") + 1
        sym.insert(idx, p)
    else:
        p[2] = Q(value)


def symbol_pins(sym):
    """List of dicts: number, name, type, x, y, angle (lib coords, y up)."""
    pins = []

    def walk(node, unit):
        for c in node:
            if not isinstance(c, list) or not c:
                continue
            if c[0] == "symbol":
                m = re.search(r"_(\d+)_(\d+)$", c[1])
                u, style = (int(m.group(1)), int(m.group(2))) if m else (0, 1)
                if style in (0, 1):
                    walk(c, u)
            elif c[0] == "pin":
                at = find(c, "at")
                pins.append(dict(
                    number=str(find(c, "number")[1]), name=str(find(c, "name")[1]),
                    type=c[1], x=float(at[1]), y=float(at[2]),
                    angle=float(at[3]) if len(at) > 3 else 0.0, unit=unit,
                    hidden=find(c, "hide") is not None))
    walk(sym, 0)
    return pins


# --------------------------------------------------------------------------
# Custom symbols
# --------------------------------------------------------------------------
def _name_w(names):
    return max([len(n.replace("~{", "").replace("}", "")) for n in names if n] or [0])


def _snap_up(v, step=PITCH):
    return math.ceil(v / step - 1e-9) * step


def ic_symbol(name, ref, value, left=(), right=(), top=(), bottom=(),
              footprint="", datasheet="", description="", tb_pitch=PITCH,
              pin_len=PITCH, min_size=(0, 0)):
    """Rectangle IC symbol. Each side is a list of (number, pin_name, type) or
    None for an empty slot. left/right listed top->bottom, top/bottom
    listed left->right."""
    char = 1.0
    lw, rw = _name_w([p[1] for p in left if p]), _name_w([p[1] for p in right if p])
    nt = max(len(top), len(bottom))
    width = max((lw + rw) * char + 6, (nt + 1) * tb_pitch, 10.16, min_size[0])
    half_w = _snap_up(width / 2)
    nlr = max(len(left), len(right))
    tw, bw = _name_w([p[1] for p in top if p]), _name_w([p[1] for p in bottom if p])
    height = max((nlr + 1) * PITCH, (tw + bw) * char + 6 if nt else 0, 7.62, min_size[1])
    half_h = _snap_up(height / 2)

    pins = []

    def add(p, x, y, ang):
        if p is None:
            return
        num, pname, ptype = p
        pins.append(["pin", ptype, "line", ["at", x, y, ang], ["length", pin_len],
                     ["name", Q(pname), effects()], ["number", Q(num), effects()]])

    def col(side, x, ang):
        y0 = (len(side) - 1) * PITCH / 2
        y0 = _snap_up(y0) if round(y0 / PITCH) * PITCH != y0 else y0
        for i, p in enumerate(side):
            add(p, x, y0 - i * PITCH, ang)

    def row(side, y, ang):
        x0 = -(len(side) - 1) * tb_pitch / 2
        x0 = -_snap_up(-x0) if round(x0 / PITCH) * PITCH != x0 else x0
        for i, p in enumerate(side):
            add(p, x0 + i * tb_pitch, y, ang)

    col(left, -half_w - pin_len, 0)
    col(right, half_w + pin_len, 180)
    row(top, half_h + pin_len, 270)
    row(bottom, -half_h - pin_len, 90)

    sym = ["symbol", Q(name),
           ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
           ["property", Q("Reference"), Q(ref), ["at", 0, half_h + 1.27 + (pin_len if top else 0), 0], effects()],
           ["property", Q("Value"), Q(value), ["at", 0, -half_h - 1.27 - (pin_len if bottom else 0), 0], effects()],
           ["property", Q("Footprint"), Q(footprint), ["at", 0, 0, 0], effects(hide=True)],
           ["property", Q("Datasheet"), Q(datasheet), ["at", 0, 0, 0], effects(hide=True)],
           ["property", Q("Description"), Q(description), ["at", 0, 0, 0], effects(hide=True)],
           ["symbol", Q(name + "_0_1"),
            ["rectangle", ["start", -half_w, half_h], ["end", half_w, -half_h],
             ["stroke", ["width", 0.254], ["type", "default"]], ["fill", ["type", "background"]]]],
           ["symbol", Q(name + "_1_1")] + pins,
           ["embedded_fonts", "no"]]
    return sym


def power_symbol(net):
    """Global power symbol for an arbitrary net name, cloned from power:VDD."""
    sym = copy.deepcopy(_load_lib("power")["VDD"])
    sym[1] = Q(net)
    _rename_units(sym, "VDD", net)
    set_property(sym, "Value", net)
    set_property(sym, "Description", f"Power symbol creates a global label with name \"{net}\"")
    for p in symbol_pins_raw(sym):
        find(p, "name")[1] = Q(net)
    return sym


def symbol_pins_raw(node):
    out = []
    for c in node:
        if isinstance(c, list) and c:
            if c[0] == "pin":
                out.append(c)
            elif c[0] == "symbol":
                out.extend(symbol_pins_raw(c))
    return out


def write_symbol_lib(path, symbols):
    root = ["kicad_symbol_lib", ["version", SYM_VERSION], ["generator", Q("fyp_kicadgen")],
            ["generator_version", Q("9.0")]] + symbols
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_sexpr(root) + "\n")


# --------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------
_DIRS = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def rot_lib(x, y, rot):
    a = math.radians(rot)
    return (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))


def to_sch(X, Y, rot, x, y):
    xr, yr = rot_lib(x, y, rot)
    return (round(X + xr, 4), round(Y - yr, 4))


def outward(pin_angle, rot):
    """Unit vector (schematic coords, y down) pointing away from the body."""
    dx, dy = _DIRS[int(pin_angle) % 360]
    dx, dy = rot_lib(-dx, -dy, rot)
    return (round(dx), round(-dy))


def snap(v):
    return round(round(v / GRID) * GRID, 4)


# --------------------------------------------------------------------------
# Schematic sheet
# --------------------------------------------------------------------------
class Project:
    def __init__(self, name, root_uuid, lib_nick):
        self.name = name
        self.root_uuid = root_uuid
        self.lib_nick = lib_nick
        self.pwr_count = 0
        self.flg_count = 0
        self.power_nets = {}       # net -> lib_id
        self.global_nets = set()
        self.custom_symbols = {}   # name -> sexpr (unprefixed)
        self.sheets = []
        self.expected = {}         # (ref, pin) -> net or None for NC

    def power_lib_id(self, net):
        return self.power_nets[net]


class Sheet:
    def __init__(self, project, name, filename, title, page):
        self.p = project
        self.name = name
        self.filename = filename
        self.title = title
        self.page = page
        self.uuid = uid("sheet", name)
        self.lib_symbols = {}
        self.items = []
        self.occupied = {}  # stub-end point -> net, to catch accidental shorts
        project.sheets.append(self)

    # ---- library management ------------------------------------------------
    def _use_symbol(self, lib_id):
        if lib_id in self.lib_symbols:
            return self.lib_symbols[lib_id]
        lib, name = lib_id.split(":", 1)
        if lib == self.p.lib_nick:
            sym = copy.deepcopy(self.p.custom_symbols[name])
        else:
            sym = stock_symbol(lib, name)
        sym[1] = Q(lib_id)
        self.lib_symbols[lib_id] = sym
        return sym

    # ---- primitive items ---------------------------------------------------
    def wire(self, a, b):
        if a == b:
            return
        self.items.append(["wire", ["pts", ["xy", a[0], a[1]], ["xy", b[0], b[1]]],
                           ["stroke", ["width", 0], ["type", "default"]],
                           ["uuid", Q(uid(self.name, "w", a, b))]])

    def junction(self, at):
        self.items.append(["junction", ["at", at[0], at[1]], ["diameter", 0], ["color", 0, 0, 0, 0],
                           ["uuid", Q(uid(self.name, "j", at))]])

    def no_connect(self, at):
        self.items.append(["no_connect", ["at", at[0], at[1]], ["uuid", Q(uid(self.name, "nc", at))]])

    def text(self, s, at, size=1.27, bold=False, justify="left bottom"):
        self.items.append(["text", Q(s), ["exclude_from_sim", "no"], ["at", at[0], at[1], 0],
                           effects(size, justify, bold=bold), ["uuid", Q(uid(self.name, "t", s, at))]])

    def block(self, title, x1, y1, x2, y2):
        self.items.append(["rectangle", ["start", x1, y1], ["end", x2, y2],
                           ["stroke", ["width", 0.254], ["type", "dash"]], ["fill", ["type", "none"]],
                           ["uuid", Q(uid(self.name, "rect", title))]])
        self.text(title, (x1 + 1.27, y1 - 1.27), size=2.0, bold=True)

    def _label_angle(self, d):
        return {(1, 0): (0, "left"), (-1, 0): (180, "right"), (0, -1): (90, "left"), (0, 1): (270, "right")}[d]

    def label(self, net, at, d, is_global):
        ang, just = self._label_angle(d)
        if is_global:
            item = ["global_label", Q(net), ["shape", "bidirectional"], ["at", at[0], at[1], ang],
                    ["fields_autoplaced", "yes"], effects(justify=just),
                    ["uuid", Q(uid(self.name, "gl", net, at))],
                    ["property", Q("Intersheetrefs"), Q("${INTERSHEET_REFS}"), ["at", at[0], at[1], 0],
                     effects(justify=just, hide=True)]]
        else:
            item = ["label", Q(net), ["at", at[0], at[1], ang], ["fields_autoplaced", "yes"],
                    effects(justify=just + " bottom"), ["uuid", Q(uid(self.name, "l", net, at))]]
        self.items.append(item)

    # ---- symbol instances --------------------------------------------------
    def _instance(self, lib_id, ref, value, at, rot, fields, ref_pos, val_pos, hide_ref=False,
                  in_bom=True, field_angle=0, just=None):
        sym = self._use_symbol(lib_id)
        pins = symbol_pins(sym)
        u = uid(self.name, "sym", ref)
        props = [
            ["property", Q("Reference"), Q(ref), ["at", ref_pos[0], ref_pos[1], field_angle],
             effects(justify=just, hide=hide_ref)],
            ["property", Q("Value"), Q(value), ["at", val_pos[0], val_pos[1], field_angle], effects(justify=just)],
        ]
        base = {p[1]: p[2] for p in find_all(sym, "property")}
        for key in ("Footprint", "Datasheet", "Description"):
            props.append(["property", Q(key), Q(fields.get(key, base.get(key, ""))), ["at", at[0], at[1], 0],
                          effects(hide=True)])
        for key, v in fields.items():
            if key in ("Footprint", "Datasheet", "Description"):
                continue
            props.append(["property", Q(key), Q(v), ["at", at[0], at[1], 0], effects(hide=True)])
        node = ["symbol", ["lib_id", Q(lib_id)], ["at", at[0], at[1], rot], ["unit", 1],
                ["exclude_from_sim", "no"], ["in_bom", "yes" if in_bom else "no"], ["on_board", "yes"],
                ["dnp", "no"], ["uuid", Q(u)]] + props
        for num in sorted({p["number"] for p in pins}, key=str):
            node.append(["pin", Q(num), ["uuid", Q(uid(u, "pin", num))]])
        node.append(["instances", ["project", Q(self.p.name),
                                   ["path", Q(f"/{self.p.root_uuid}/{self.uuid}"),
                                    ["reference", Q(ref)], ["unit", 1]]]])
        self.items.append(node)
        return pins

    def power(self, net, at, d):
        """Place a power symbol whose graphic points along direction d."""
        if net == "PWR_FLAG":
            lib_id = "power:PWR_FLAG"
            self.p.flg_count += 1
            ref = f"#FLG{self.p.flg_count:02d}"
        else:
            lib_id = self.p.power_lib_id(net)
            self.p.pwr_count += 1
            ref = f"#PWR{self.p.pwr_count:03d}"
        is_gnd = net == "GND"
        # graphic of GND points down (lib -y); others point up (lib +y)
        if net == "PWR_FLAG":
            rot = {(0, -1): 0, (0, 1): 180, (-1, 0): 90, (1, 0): 270}[d]
        elif is_gnd:
            rot = {(0, 1): 0, (0, -1): 180, (1, 0): 90, (-1, 0): 270}[d]
        else:
            rot = {(0, -1): 0, (0, 1): 180, (-1, 0): 90, (1, 0): 270}[d]
        dist = 4.6 if is_gnd else 3.9
        tx, ty = at[0] + d[0] * dist, at[1] + d[1] * dist
        if d[0]:
            tx += d[0] * len(net) * 0.55
            ty = at[1]
        fa = 90 if rot in (90, 270) else 0
        self._instance(lib_id, ref, net, at, rot, {}, at, (round(tx, 2), round(ty, 2)),
                       hide_ref=True, in_bom=False, field_angle=fa)

    def place(self, ref, lib_id, value, at, nets, rot=0, fields=None, stub=PITCH,
              ref_at=None, val_at=None, merge_power=True, in_bom=True):
        """Place a symbol and connect each pin per nets {pin_number: net}.

        net strings: power-net names -> power symbol; 'NC' -> no-connect flag;
        names in project.global_nets -> global label; anything else -> local
        label. Pins missing from nets raise an error (nothing dangles silently).
        """
        fields = dict(fields or {})
        sym = self._use_symbol(lib_id)
        pins = symbol_pins(sym)
        X, Y = at

        # default field placement
        xs, ys = [], []
        for p in pins:
            sx, sy = to_sch(X, Y, rot, p["x"], p["y"])
            xs.append(sx)
            ys.append(sy)
        fa = 90 if rot in (90, 270) else 0
        just = None
        if ref_at is None or val_at is None:
            if len(pins) <= 3 and max(ys) - min(ys) > max(xs) - min(xs):   # vertical 2-pin
                d_ref, d_val = (X + 2.54 + len(ref) * 0.5, Y - 1.27), (X + 2.54 + len(value) * 0.5, Y + 1.27)
            elif len(pins) <= 3:                                             # horizontal 2-pin
                d_ref, d_val = (X, Y - 2.8), (X, Y + 2.8)
            else:                                                            # IC: above top-left corner
                bx0, by0, _, _ = self._body_bbox(sym, X, Y, rot)
                d_ref, d_val = (bx0 - 0.635, by0 - 3.3), (bx0 - 0.635, by0 - 1.0)
                just = "right"
            ref_at = ref_at or d_ref
            val_at = val_at or d_val
        ref_at = (round(ref_at[0], 2), round(ref_at[1], 2))
        val_at = (round(val_at[0], 2), round(val_at[1], 2))
        self._instance(lib_id, ref, value, at, rot, fields, ref_at, val_at, field_angle=fa, just=just,
                       in_bom=in_bom)

        # connectivity
        by_pos = {}
        for p in pins:
            pos = to_sch(X, Y, rot, p["x"], p["y"])
            for v in pos:
                if abs(v / GRID - round(v / GRID)) > 1e-6:
                    raise ValueError(f"{ref} pin {p['number']} off grid at {pos}")
            by_pos.setdefault(pos, []).append(p)
        missing = [p["number"] for p in pins if p["number"] not in nets]
        if missing:
            raise ValueError(f"{ref}: no net given for pins {missing}")
        extra = set(nets) - {p["number"] for p in pins}
        if extra:
            raise ValueError(f"{ref}: nets given for unknown pins {sorted(extra)}")

        ends = []  # (pos, end, d, net)
        for pos, plist in by_pos.items():
            pnets = {nets[p["number"]] for p in plist}
            if len(pnets) != 1:
                raise ValueError(f"{ref}: stacked pins {[p['number'] for p in plist]} on different nets {pnets}")
            net = pnets.pop()
            for p in plist:
                self.p.expected[(ref, p["number"])] = None if net == "NC" else net
            d = outward(plist[0]["angle"], rot)
            if net == "NC":
                self.no_connect(pos)
                continue
            end = (round(pos[0] + d[0] * stub, 4), round(pos[1] + d[1] * stub, 4))
            ends.append((pos, end, d, net))

        # group runs of the same power net along one side into a single symbol
        handled = set()
        if merge_power:
            sides = {}
            for e in ends:
                pos, end, d, net = e
                key = (d, end[0] if d[0] else end[1])
                sides.setdefault(key, []).append(e)
            for (d, _), lst in sides.items():
                axis = 1 if d[0] else 0
                lst.sort(key=lambda e: e[1][axis])
                run = []
                for e in lst + [None]:
                    if e is not None and run and e[3] == run[-1][3] and e[3] in self.p.power_nets:
                        run.append(e)
                        continue
                    if len(run) > 1:
                        self._power_run(run, d)
                        handled.update(id(r) for r in run)
                    run = [e] if e is not None else []
        for e in ends:
            if id(e) in handled:
                continue
            pos, end, d, net = e
            self.wire(pos, end)
            self._claim(end, net, ref)
            if net in self.p.power_nets or net == "PWR_FLAG":
                self.power(net, end, d)
            else:
                self.label(net, end, d, net in self.p.global_nets)
        return pins

    def _power_run(self, run, d):
        net = run[0][3]
        for pos, end, _, _ in run:
            self.wire(pos, end)
            self._claim(end, net, "run")
        for a, b in zip(run, run[1:]):
            self.wire(a[1], b[1])
        for e in run[1:-1]:
            self.junction(e[1])
        mid = run[(len(run) - 1) // 2][1]
        self.power(net, mid, d)

    def _claim(self, pt, net, who):
        if pt in self.occupied and self.occupied[pt] != net:
            raise ValueError(f"{self.name}: point {pt} used by {self.occupied[pt]} and {net} ({who})")
        self.occupied[pt] = net

    def _body_bbox(self, sym, X, Y, rot):
        pts = []
        for c in sym:
            if isinstance(c, list) and c and c[0] == "symbol":
                for g in c:
                    if isinstance(g, list) and g and g[0] == "rectangle":
                        s, e = find(g, "start"), find(g, "end")
                        pts += [to_sch(X, Y, rot, float(s[1]), float(s[2])),
                                to_sch(X, Y, rot, float(e[1]), float(e[2]))]
        if not pts:
            pins = symbol_pins(sym)
            pts = [to_sch(X, Y, rot, p["x"], p["y"]) for p in pins]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def pwr_flag(self, net, at, d=(0, -1)):
        """PWR_FLAG on a net: a short wire to a power symbol / label plus the flag."""
        end = (at[0] + d[0] * PITCH, at[1] + d[1] * PITCH)
        self.wire(at, end)
        self.power("PWR_FLAG", end, d)
        back = (-d[0], -d[1])
        if net in self.p.power_nets:
            self.power(net, at, back)
        else:
            self.label(net, at, back, net in self.p.global_nets)

    # ---- output -------------------------------------------------------------
    def sexpr(self, root=False, extra=()):
        node = ["kicad_sch", ["version", SCH_VERSION], ["generator", Q("eeschema")],
                ["generator_version", Q("9.0")], ["uuid", Q(self.p.root_uuid if root else self.uuid)],
                ["paper", Q("A4")],
                ["title_block", ["title", Q(self.title)], ["date", Q("2026-10-21")], ["rev", Q("1")],
                 ["comment", 1, Q("Author: Muftee Mysan")]],
                ["lib_symbols"] + list(self.lib_symbols.values())]
        node += self.items
        node += list(extra)
        if root:
            node.append(["sheet_instances", ["path", Q("/"), ["page", Q("1")]]])
        node.append(["embedded_fonts", "no"])
        return node

    def write(self, folder, root=False, extra=()):
        with open(os.path.join(folder, self.filename), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump_sexpr(self.sexpr(root, extra)) + "\n")


def sheet_symbol(project, sheet, at, size):
    x, y = at
    w, h = size
    return ["sheet", ["at", x, y], ["size", w, h], ["exclude_from_sim", "no"], ["in_bom", "yes"],
            ["on_board", "yes"], ["dnp", "no"], ["fields_autoplaced", "yes"],
            ["stroke", ["width", 0.1524], ["type", "solid"]], ["fill", ["color", 0, 0, 0, 0.0]],
            ["uuid", Q(sheet.uuid)],
            ["property", Q("Sheetname"), Q(sheet.name), ["at", x, round(y - 0.7116, 4), 0],
             effects(justify="left bottom")],
            ["property", Q("Sheetfile"), Q(sheet.filename), ["at", x, round(y + h + 0.5846, 4), 0],
             effects(justify="left top")],
            ["instances", ["project", Q(project.name),
                           ["path", Q(f"/{project.root_uuid}"), ["page", Q(str(sheet.page))]]]]]
