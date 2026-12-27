"""Native KiCad 9.0.2 pcbnew 4-layer circular PCB builder (runs under KiCad Windows Python)."""
import math, xml.etree.ElementTree as ET
from pathlib import Path
import pcbnew

MM = pcbnew.FromMM

def load_xml_netlist(xml_path: Path):
    root = ET.parse(xml_path).getroot()
    comps = {}
    for c in root.findall("./components/comp"):
        ref = c.attrib["ref"]
        if ref.startswith("#"): continue
        comps[ref] = (c.findtext("value", ""), c.findtext("footprint", "").split(":")[-1])
    nets, pad_nets = [(0, "")], {}
    for n in root.findall("./nets/net"):
        nid, name = int(n.attrib["code"]), n.attrib["name"]
        nets.append((nid, name))
        for nd in n.findall("node"):
            pad_nets[(nd.attrib["ref"], nd.attrib["pin"])] = name
    return comps, nets, pad_nets

def init_4layer_circle(out_path: Path, nets: list, cx=100.0, cy=100.0, r=45.0):
    b = pcbnew.NewBoard(str(out_path))
    b.SetCopperLayerCount(4)
    ds = b.GetDesignSettings()
    ds.m_TrackMinWidth, ds.m_ViasMinSize, ds.m_ViasMinDrill = MM(0.127), MM(0.40), MM(0.20)
    ds.m_CopperEdgeClearance = MM(0.30)
    net_objs = {}
    for nid, name in nets:
        if nid == 0: continue
        ni = pcbnew.NETINFO_ITEM(b, name, nid)
        b.Add(ni); net_objs[name] = ni
    edge = pcbnew.PCB_SHAPE(b)
    edge.SetShape(pcbnew.SHAPE_T_CIRCLE); edge.SetLayer(pcbnew.Edge_Cuts)
    edge.SetCenter(pcbnew.VECTOR2I(MM(cx), MM(cy))); edge.SetEnd(pcbnew.VECTOR2I(MM(cx + r), MM(cy)))
    edge.SetWidth(MM(0.15)); b.Add(edge)
    return b, net_objs

def add_fp(b, pretty_dir: Path, fp_name: str, ref: str, val: str, x: float, y: float, rot: float, layer: str, pad_nets: dict, net_objs: dict):
    fp = pcbnew.FootprintLoad(str(pretty_dir), fp_name)
    if fp is None: raise RuntimeError(f"Failed to load footprint {fp_name} from {pretty_dir}")
    b.Add(fp)
    fp.SetReference(ref); fp.SetValue(val)
    fp.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    if layer == "B.Cu": fp.Flip(fp.GetPosition(), False)
    if abs(rot) > 1e-6: fp.SetOrientationDegrees(rot)
    for pad in fp.Pads():
        key = (ref, pad.GetNumber())
        if key in pad_nets and pad_nets[key] in net_objs:
            pad.SetNet(net_objs[pad_nets[key]])
    return fp

def add_circle_zone(b, net_obj, layer_id, cx=100.0, cy=100.0, r=44.3, npts=64):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer_id); z.SetNet(net_obj)
    z.SetLocalClearance(MM(0.25)); z.SetMinThickness(MM(0.20))
    z.SetThermalReliefGap(MM(0.35)); z.SetThermalReliefSpokeWidth(MM(0.35))
    ol = z.Outline(); ol.NewOutline()
    for i in range(npts):
        a = 2.0 * math.pi * i / npts
        ol.Append(MM(cx + r * math.cos(a)), MM(cy + r * math.sin(a)))
    b.Add(z)

def finish_and_save(b, out_path: Path):
    pcbnew.SaveBoard(str(out_path), b)
    b2 = pcbnew.LoadBoard(str(out_path))
    pcbnew.ZONE_FILLER(b2).Fill(b2.Zones())
    pcbnew.SaveBoard(str(out_path), b2)
