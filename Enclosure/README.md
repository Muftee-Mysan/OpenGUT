# OpenGUT Enclosures

| Enclosure | Fits boards | Made | Parts | CAD | Print files |
|---|---|---|---|---|---|
| [**v1-v2**](v1-v2) | v1, v2 | Feb – Apr 2026 | Top cover, bottom cover, skin-contact cone (with Littmann diaphragm) | SolidWorks (`.SLDPRT`, `Assembly.SLDASM`) | `STL/` |
| [**v3**](v3) | v3 | Oct 2026 (designed by Robin) | Case top, case bottom | STEP | `STL/` |
| v4 / FYPv1 | v4 / FYPv1 | not designed yet | – | – | – |

Design rules for the v4 / FYPv1 enclosure (mounting holes, antenna keep-out, side openings) are in [`Hardware/v4-FYPv1/Docs/ENCLOSURE_GUIDELINES.txt`](../Hardware/v4-FYPv1/Docs/ENCLOSURE_GUIDELINES.txt).

## Printing
- Print the files in each version's `STL/` folder. PLA or PETG works; print the covers flat side down.
- Each `CAD/` folder has the editable source if you need to change a part (SolidWorks for v1-v2, STEP for v3, which opens in any CAD tool).

---

## v1-v2 enclosure: assembly guide

Three 3D-printed parts house the electronics and give a skin interface.

| Top cover: protective upper shell | Bottom cover: base for the PCB | Cone: skin-contact interface |
|---|---|---|
| <img src="v1-v2/Images/TopCover.png" width="260"/> | <img src="v1-v2/Images/BottomCover.png" width="260"/> | <img src="v1-v2/Images/Cone.png" width="260"/> |

### 1. Attach the diaphragm
Attach a standard Littmann stethoscope diaphragm directly to the cone ([example diaphragm](https://www.ebay.com/itm/366332360002)).

<p align="center">
  <img src="v1-v2/Images/Litmann.jpg" width="300"/>
</p>

### 2. Fit the PCB and cone
- Screw the PCB into the mounting points on the bottom cover.
- Glue the cone to the bottom cover with hot glue.

<p align="center">
  <img src="v1-v2/Images/Assembly.png" width="400"/>
</p>

- Close with the top cover; it locks with a lip-and-groove joint.

### 3. Check
Make sure every part sits firmly and is aligned before use.

---

## v3 enclosure
A two-part case for the v3 board: `case-bottom` holds the PCB, a LiPo cell and the microSD card; `case-top` closes it and carries the OpenGUT logo and the mode icons. A Littmann diaphragm sits on the outside of the bottom as the skin contact.

| Closed | Top | Bottom with diaphragm |
|---|---|---|
| <img src="v3/Images/OpenGUT-v3_enclosure_closed.jpg" width="240"/> | <img src="v3/Images/OpenGUT-v3_enclosure_top.jpg" width="240"/> | <img src="v3/Images/OpenGUT-v3_enclosure_bottom_diaphragm.jpg" width="240"/> |

<p align="center">
  <img src="../Hardware/v3/Images/OpenGUT-v3_pcb_in_case_2.jpg" width="320"/>
  <br/>
  <em>Inside: the v3 PCB, battery and microSD card in the case bottom.</em>
</p>

| Folder | Files |
|---|---|
| [`v3/CAD/`](v3/CAD) | `case-top.step`, `case-bottom.step` |
| [`v3/STL/`](v3/STL) | `case-top.stl`, `case-bottom.stl` |
| [`v3/Images/`](v3/Images) | Photos of the finished device |
