"""Simplified STEP (AP214) models built from coloured boxes, for parts without a vendor model.

Model coordinates follow KiCad's 3D convention: mm, origin = footprint origin, +Z up from the
board surface, +Y = footprint -y (i.e. up on screen). Boxes are given in FOOTPRINT coordinates
(y down) and converted here.
"""
import os


class Step:
    def __init__(self, name):
        self.name = name
        self.lines = []
        self.n = 0
        self.solids = []      # (solid_id, rgb)

    def add(self, text):
        self.n += 1
        self.lines.append(f"#{self.n}={text};")
        return self.n

    def box(self, x0, y0, z0, x1, y1, z1, rgb):
        """Axis-aligned box from footprint coords (y down)."""
        xs = (min(x0, x1), max(x0, x1))
        ys = (-max(y0, y1), -min(y0, y1))          # footprint y-down -> model y-up
        zs = (min(z0, z1), max(z0, z1))
        pts = []
        for i in range(8):
            p = (xs[i & 1], ys[(i >> 1) & 1], zs[(i >> 2) & 1])
            pts.append(p)
        cp = [self.add(f"CARTESIAN_POINT('',({p[0]:.4f},{p[1]:.4f},{p[2]:.4f}))") for p in pts]
        vp = [self.add(f"VERTEX_POINT('',#{c})") for c in cp]
        edges = {}

        def edge(a, b):
            key = (min(a, b), max(a, b))
            if key not in edges:
                s, e = key
                d = [pts[e][k] - pts[s][k] for k in range(3)]
                ln = max(abs(v) for v in d)
                dr = self.add("DIRECTION('',({:.1f},{:.1f},{:.1f}))".format(*(v / ln for v in d)))
                vec = self.add(f"VECTOR('',#{dr},{ln:.4f})")
                line = self.add(f"LINE('',#{cp[s]},#{vec})")
                edges[key] = self.add(f"EDGE_CURVE('',#{vp[s]},#{vp[e]},#{line},.T.)")
            return edges[key], (a < b)

        faces = [((0, 2, 3, 1), (0, 0, -1)), ((4, 5, 7, 6), (0, 0, 1)), ((0, 1, 5, 4), (0, -1, 0)),
                 ((2, 6, 7, 3), (0, 1, 0)), ((2, 0, 4, 6), (-1, 0, 0)), ((1, 3, 7, 5), (1, 0, 0))]
        face_ids = []
        for loop, nrm in faces:
            oes = []
            for a, b in zip(loop, loop[1:] + loop[:1]):
                eid, fwd = edge(a, b)
                oes.append(self.add(f"ORIENTED_EDGE('',*,*,#{eid},{'.T.' if fwd else '.F.'})"))
            el = self.add("EDGE_LOOP('',({}))".format(",".join(f"#{o}" for o in oes)))
            fob = self.add(f"FACE_OUTER_BOUND('',#{el},.T.)")
            p0, p1 = pts[loop[0]], pts[loop[1]]
            ref = [p1[k] - p0[k] for k in range(3)]
            rl = max(abs(v) for v in ref)
            n_id = self.add("DIRECTION('',({:.1f},{:.1f},{:.1f}))".format(*nrm))
            r_id = self.add("DIRECTION('',({:.1f},{:.1f},{:.1f}))".format(*(v / rl for v in ref)))
            ax = self.add(f"AXIS2_PLACEMENT_3D('',#{cp[loop[0]]},#{n_id},#{r_id})")
            pl = self.add(f"PLANE('',#{ax})")
            face_ids.append(self.add(f"ADVANCED_FACE('',(#{fob}),#{pl},.T.)"))
        shell = self.add("CLOSED_SHELL('',({}))".format(",".join(f"#{f}" for f in face_ids)))
        solid = self.add(f"MANIFOLD_SOLID_BREP('{self.name}',#{shell})")
        self.solids.append((solid, rgb))

    def write(self, path):
        body = list(self.lines)
        n = self.n

        def add(t):
            nonlocal n
            n += 1
            body.append(f"#{n}={t};")
            return n
        app = add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
        add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app})")
        pc = add(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
        prod = add(f"PRODUCT('{self.name}','{self.name}','',(#{pc}))")
        pdf = add(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
        pdc = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
        pd = add(f"PRODUCT_DEFINITION('design','',#{pdf},#{pdc})")
        pds = add(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")
        lu = add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
        au = add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
        su = add("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
        unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),#{lu},'distance_accuracy_value','')")
        ctx = add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc}))"
                  f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{lu},#{au},#{su}))REPRESENTATION_CONTEXT('',''))")
        o = add("CARTESIAN_POINT('',(0.,0.,0.))")
        z = add("DIRECTION('',(0.,0.,1.))")
        x = add("DIRECTION('',(1.,0.,0.))")
        ax = add(f"AXIS2_PLACEMENT_3D('',#{o},#{z},#{x})")
        rep = add("ADVANCED_BREP_SHAPE_REPRESENTATION('',(#{},{}),#{})".format(
            ax, ",".join(f"#{s}" for s, _ in self.solids), ctx))
        add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{rep})")
        styled = []
        for sid, (r, g, b) in self.solids:
            col = add(f"COLOUR_RGB('',{r:.3f},{g:.3f},{b:.3f})")
            fsc = add(f"FILL_AREA_STYLE_COLOUR('',#{col})")
            fas = add(f"FILL_AREA_STYLE('',(#{fsc}))")
            ssfa = add(f"SURFACE_STYLE_FILL_AREA(#{fas})")
            sss = add(f"SURFACE_SIDE_STYLE('',(#{ssfa}))")
            ssu = add(f"SURFACE_STYLE_USAGE(.BOTH.,#{sss})")
            psa = add(f"PRESENTATION_STYLE_ASSIGNMENT((#{ssu}))")
            styled.append(add(f"STYLED_ITEM('color',(#{psa}),#{sid})"))
        add("MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({}),#{})".format(
            ",".join(f"#{s}" for s in styled), ctx))
        head = ["ISO-10303-21;", "HEADER;",
                f"FILE_DESCRIPTION(('Simplified model of {self.name} (FYP_v1 generator)'),'2;1');",
                f"FILE_NAME('{os.path.basename(path)}','2026-10-25T00:00:00',(''),(''),'fyp_kicadgen','','');",
                "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));", "ENDSEC;", "DATA;"]
        with open(path, "w", newline="\n") as f:
            f.write("\n".join(head + body + ["ENDSEC;", "END-ISO-10303-21;", ""]))


METAL = (0.78, 0.78, 0.80)
GOLD = (0.85, 0.70, 0.30)
BLACK = (0.10, 0.10, 0.11)
DARK = (0.18, 0.18, 0.20)
BEIGE = (0.93, 0.89, 0.78)
WHITE = (0.95, 0.95, 0.95)


def adau7002(path):
    """ADI CB-8-6 WLCSP: 0.76 x 1.56 mm body, 0.4 mm pitch, 0.26 mm balls, 0.56 mm seated."""
    s = Step("ADAU7002_WLCSP-8")
    s.box(-0.38, -0.78, 0.18, 0.38, 0.78, 0.56, DARK)
    for r in range(4):
        for c in range(2):
            x, y = -0.2 + 0.4 * c, -0.6 + 0.4 * r
            s.box(x - 0.11, y - 0.11, 0.0, x + 0.11, y + 0.11, 0.18, METAL)
    s.box(-0.32, -0.72, 0.56, -0.20, -0.60, 0.57, WHITE)                 # ball A1 marker
    s.write(path)


def jst_ph_s2b_sm4(path):
    """JST S2B-PH-SM4-TB: side-entry 2-pin PH, housing ~5.9 x 6.6 x 4.75 mm, cable enters from +y."""
    s = Step("JST_S2B-PH-SM4-TB")
    s.box(-2.95, -2.2, 0.0, 2.95, 4.4, 4.75, BEIGE)                      # housing
    s.box(-2.1, 4.38, 0.9, 2.1, 4.41, 3.7, DARK)                          # mating opening (visual)
    for x in (-1.0, 1.0):                                                 # signal leads to rear pads
        s.box(x - 0.32, -3.6, 0.0, x + 0.32, -2.2, 0.25, GOLD)
    for x in (-3.35, 3.35):                                               # fitting nails (MP)
        s.box(x - 0.5, 1.9, 0.0, x + 0.5, 3.9, 0.25, METAL)               # solder tab
        s.box(x - 0.15, 1.9, 0.25, x + 0.15, 3.9, 2.5, METAL)             # nail plate on housing side
    s.write(path)


def ck_js102011saqn(path):
    """C&K JS102011SAQN: SPDT right-angle slide, ~9.0 x 3.6 x 3.5 mm frame, actuator towards +y."""
    s = Step("SW_SPDT_CK_JS102011SAQN")
    s.box(-4.5, -1.8, 0.0, 4.5, 1.8, 3.5, METAL)                          # metal frame/body
    s.box(-3.8, -1.6, 3.49, 3.8, 1.6, 3.51, DARK)                         # cover detail
    s.box(-2.0, 1.8, 1.0, -0.5, 3.8, 2.5, BLACK)                          # actuator (one end of its slot)
    for x in (-2.5, 0.0, 2.5):                                            # terminals to rear pads
        s.box(x - 0.3, -3.25, 0.0, x + 0.3, -1.8, 0.2, METAL)
    s.write(path)


def hro_type_c_31_m_12(path):
    """HRO TYPE-C-31-M-12 USB-C receptacle (top mount): shell 8.94 x 7.30 x 3.16 mm, receptacle
    opening at +y (board edge), SMD contacts at the rear (y = -4.045), 4 THT shell legs.
    Geometry from KiCad's Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12 footprint."""
    s = Step("USB_C_Receptacle_HRO_TYPE-C-31-M-12")
    s.box(-4.47, -3.65, 0.0, 4.47, 3.65, 3.16, METAL)                     # shell
    s.box(-4.17, 3.64, 0.30, 4.17, 3.70, 2.86, BLACK)                     # mating opening
    s.box(-3.30, 3.60, 1.33, 3.30, 3.72, 1.83, DARK)                      # tongue
    for x, w in ((-3.25, 0.6), (-2.45, 0.6), (-1.75, 0.3), (-1.25, 0.3), (-0.75, 0.3), (-0.25, 0.3),
                 (0.25, 0.3), (0.75, 0.3), (1.25, 0.3), (1.75, 0.3), (2.45, 0.6), (3.25, 0.6)):
        s.box(x - w / 2 + 0.05, -4.60, 0.0, x + w / 2 - 0.05, -3.65, 0.15, GOLD)   # SMD tails
    for x in (-4.32, 4.32):                                               # shell legs (THT)
        s.box(x - 0.3, -3.90, -1.0, x + 0.3, -2.36, 1.0, METAL)
        s.box(x - 0.3, 0.55, -1.0, x + 0.3, 1.55, 1.0, METAL)
    s.write(path)


def write_all(folder):
    os.makedirs(folder, exist_ok=True)
    hro_type_c_31_m_12(os.path.join(folder, "USB_C_Receptacle_HRO_TYPE-C-31-M-12.step"))
    adau7002(os.path.join(folder, "ADAU7002_WLCSP-8_1.56x0.76mm_P0.4mm.step"))
    jst_ph_s2b_sm4(os.path.join(folder, "JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal.step"))
    ck_js102011saqn(os.path.join(folder, "SW_SPDT_CK_JS102011SAQN.step"))
