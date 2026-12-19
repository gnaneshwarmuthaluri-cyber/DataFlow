"""Import / generate flows from Visio (.vsdx) files and free-form text.

Everything here is pure Python (zipfile + xml.etree) plus requests for the
optional LLM call. No paid services are required: without an LLM API key the
built-in local parser turns arrow notation, swimlane prefixes, bullet lists and
simple English sentences into a flow.
"""
import io
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

import requests

SYSTEM_TYPES = ("source", "vendor", "warehouse", "downstream")

# Layout constants (canvas pixels)
NODE_W, NODE_H = 176, 70
COL_GAP, ROW_GAP = 90, 60
ORIGIN_X, ORIGIN_Y = 80, 90


class ImportError_(ValueError):
    """Raised when an uploaded file or prompt cannot be turned into a flow."""


# =============================================================== layout utils
def infer_system_type(name, indeg=None, outdeg=None):
    n = (name or "").lower()
    if any(k in n for k in ("warehouse", "lake", "staging", "curated", "data mart", "store")):
        return "warehouse"
    if any(k in n for k in ("custodian", "accounting", "ledger", "portal", "archive", "risk",
                            "report", "compliance", "settlement", "client", "investor", "downstream",
                            "analytics", "finance")):
        return "downstream"
    if any(k in n for k in ("vendor", "management", "oms", "platform", "engine", "trading", "system",
                            "booking", "validation")):
        return "vendor"
    if any(k in n for k in ("ops", "feed", "source", "capture", "input", "market data", "front")):
        return "source"
    if indeg is not None:
        if indeg == 0:
            return "source"
        if outdeg == 0:
            return "downstream"
    return "vendor"


def _ranks(names, edges):
    """Longest-path rank per node (topological order). Cycles are broken."""
    idx = {n: i for i, n in enumerate(names)}
    succ = defaultdict(list)
    indeg = {n: 0 for n in names}
    for s, t, _ in edges:
        if s in idx and t in idx and s != t:
            succ[s].append(t)
            indeg[t] += 1
    rank = {n: 0 for n in names}
    queue = deque([n for n in names if indeg[n] == 0])
    seen = 0
    while queue:
        n = queue.popleft()
        seen += 1
        for m in succ[n]:
            rank[m] = max(rank[m], rank[n] + 1)
            indeg[m] -= 1
            if indeg[m] == 0:
                queue.append(m)
    if seen < len(names):  # cycle: fall back to input order for the rest
        for i, n in enumerate(names):
            if indeg[n] > 0:
                rank[n] = max(rank[n], i)
    return rank


def layout(nodes, edges):
    """Assign x/y: columns by flow rank, rows stacked within a column."""
    names = [n["name"] for n in nodes]
    edges = [(e["source"], e["target"], e.get("label", "")) for e in edges]
    rank = _ranks(names, edges)
    lanes = []
    for n in nodes:
        lane = n.get("swimlane") or ""
        if lane and lane not in lanes:
            lanes.append(lane)
    cols = defaultdict(list)
    for n in nodes:
        cols[rank[n["name"]]].append(n)
    for col, members in cols.items():
        members.sort(key=lambda n: lanes.index(n["swimlane"]) if n.get("swimlane") in lanes else len(lanes))
        for row, n in enumerate(members):
            n["x"] = ORIGIN_X + col * (NODE_W + COL_GAP)
            n["y"] = ORIGIN_Y + row * (NODE_H + ROW_GAP)
    return nodes


def longest_route(names, edges):
    """Return (node_names, edge_indexes) of a longest route, or None."""
    succ = defaultdict(list)
    for i, (s, t, _) in enumerate(edges):
        if s != t:
            succ[s].append((t, i))
    best = ([], [])

    def dfs(node, path, epath, visited):
        nonlocal best
        if len(path) > len(best[0]):
            best = (list(path), list(epath))
        for nxt, ei in succ[node]:
            if nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                epath.append(ei)
                dfs(nxt, path, epath, visited)
                path.pop()
                epath.pop()
                visited.remove(nxt)

    starts = [n for n in names if not any(t == n for _, t, _ in edges)] or list(names)
    for s in starts[:50]:
        dfs(s, [s], [], {s})
    return best if len(best[0]) >= 2 else None


def finalize(spec):
    """Normalize a parsed spec: dedupe nodes, drop bad edges, infer types, layout, path."""
    nodes, seen = [], set()
    for n in spec.get("nodes", []) or []:
        if isinstance(n, str):
            n = {"name": n}
        name = str(n.get("name") or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        st = n.get("system_type") if n.get("system_type") in SYSTEM_TYPES else None
        nodes.append({
            "name": name[:200],
            "system_type": st,
            "swimlane": str(n.get("swimlane") or "").strip()[:120],
            "owner": str(n.get("owner") or "").strip()[:120],
            "narration": str(n.get("narration") or "").strip()[:300],
            "description": str(n.get("description") or "").strip(),
            "x": n.get("x"),
            "y": n.get("y"),
        })
    if not nodes:
        raise ImportError_("No nodes could be found")
    by_lower = {n["name"].lower(): n["name"] for n in nodes}
    edges = []
    pairs = set()
    for e in spec.get("edges", []) or []:
        if isinstance(e, (list, tuple)):
            e = {"source": e[0] if len(e) > 0 else "", "target": e[1] if len(e) > 1 else "",
                 "label": e[2] if len(e) > 2 else ""}
        s = by_lower.get(str(e.get("source") or e.get("from") or "").strip().lower())
        t = by_lower.get(str(e.get("target") or e.get("to") or "").strip().lower())
        if s and t and s != t and (s, t) not in pairs:
            pairs.add((s, t))
            edges.append((s, t, str(e.get("label") or "").strip()[:200]))

    indeg, outdeg = defaultdict(int), defaultdict(int)
    for s, t, _ in edges:
        outdeg[s] += 1
        indeg[t] += 1
    for n in nodes:
        if not n["system_type"]:
            n["system_type"] = infer_system_type(n["name"], indeg[n["name"]], outdeg[n["name"]])

    edge_dicts = [{"source": s, "target": t, "label": l} for s, t, l in edges]
    if any(n["x"] is None or n["y"] is None for n in nodes):
        layout(nodes, edge_dicts)
    for n in nodes:
        n["x"], n["y"] = float(n["x"]), float(n["y"])

    names = [n["name"] for n in nodes]
    paths = []
    for p in spec.get("paths", []) or []:
        if isinstance(p, list):
            p = {"nodes": p}
        pn = [by_lower[str(x).strip().lower()] for x in (p.get("nodes", []) or [])
              if str(x).strip().lower() in by_lower]
        if len(pn) >= 2:
            paths.append({"name": str(p.get("name") or "Main path")[:200], "nodes": pn})
    if not paths:
        route = longest_route(names, edges)
        if route:
            paths.append({"name": "Main path", "nodes": route[0]})
    return {"nodes": nodes, "edges": edge_dicts, "paths": paths}


# ============================================================== text parser
ARROW_RE = re.compile(r"\s*(?:-{1,2}>|→|=>|—>|⟶|⇒)\s*")
LANE_PREFIX_RE = re.compile(r"^\s*\[([^\]]+)\]\s*")
EDGE_LABEL_RE = re.compile(r"\s*\(([^()]+)\)\s*$")
BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")

VERB = (r"(?:sends?|sent|feeds?|fed|pushes|pushed|loads?|loaded|flows?|flowed|passes|passed|"
        r"delivers?|delivered|writes?|pulls?|pulled|transfers?|exports?|publishes|published|"
        r"moves?|moved|goes|go|is sent|are sent|is loaded|is pulled|provides?|provided|routes?|routed)")
PREP = r"(?:to|into|onto|towards)"
NL_PATTERNS = [
    # "data flows from X to Y"
    re.compile(rf"\bfrom\s+(?P<src>.+?)\s+{PREP}\s+(?P<dst>.+?)\s*[.;]?$", re.I),
    # "X sends data to Y"
    re.compile(rf"^(?P<src>.+?)\s+{VERB}\s+(?:(?:the|a|an)\s+)?(?:[\w-]+\s+){{0,3}}?{PREP}\s+(?P<dst>.+?)\s*[.;]?$", re.I),
    # "X feeds Y" / "X loads Y" (verb directly followed by the target)
    re.compile(r"^(?P<src>.+?)\s+(?:feeds?|loads?|supplies|supply|updates?)\s+(?P<dst>.+?)\s*[.;]?$", re.I),
    # "X to Y"
    re.compile(rf"^(?P<src>[^,]+?)\s+{PREP}\s+(?P<dst>.+?)\s*[.;]?$", re.I),
]
LEAD_RE = re.compile(r"^(?:then|next|afterwards|after that|finally|and|first|subsequently)[,\s]+", re.I)


def _clean_name(text):
    text = BULLET_RE.sub("", text or "").strip()
    text = text.strip(" \t.:;,-\"'")
    text = re.sub(r"^(?:the|a|an)\s+", "", text, flags=re.I)
    return text.strip()


def _split_lane(token):
    m = LANE_PREFIX_RE.match(token)
    if m:
        return m.group(1).strip(), token[m.end():]
    return None, token


def parse_text(text):
    """Parse free-form text into a flow spec using simple rules."""
    nodes = {}   # lower -> node dict
    edges = []
    order = []

    def add_node(raw, lane=None):
        lane2, raw = _split_lane(raw)
        lane = lane2 or lane
        label = None
        m = EDGE_LABEL_RE.search(raw)
        if m:
            label = m.group(1).strip()
            raw = raw[:m.start()]
        name = _clean_name(raw)
        if not name:
            return None, None
        key = name.lower()
        if key not in nodes:
            nodes[key] = {"name": name, "swimlane": lane or ""}
            order.append(key)
        elif lane and not nodes[key]["swimlane"]:
            nodes[key]["swimlane"] = lane
        return nodes[key]["name"], label

    def add_edge(s, t, label=""):
        if s and t and s != t:
            edges.append({"source": s, "target": t, "label": label or ""})

    lines = (text or "").replace("\r", "").split("\n")
    for line in lines:
        if not line.strip():
            continue
        line_lane, body = _split_lane(BULLET_RE.sub("", line))
        if ARROW_RE.search(body):
            parts = ARROW_RE.split(body)
            prev = None
            for part in parts:
                # "(label)" written right after the arrow: "A -> (daily) B"
                lbl_before = ""
                lead = re.match(r"^\s*\(([^)]+)\)\s*(.*)$", part)
                if lead:
                    lbl_before, part = lead.group(1).strip(), lead.group(2)
                name, lbl_after = add_node(part, line_lane)
                if name is None:
                    continue
                if prev is not None:
                    add_edge(prev, name, lbl_before or lbl_after or "")
                prev = name
            continue

        sentence = LEAD_RE.sub("", body.strip())
        matched = False
        for pat in NL_PATTERNS:
            m = pat.search(sentence)
            if m:
                src, _ = add_node(m.group("src"), line_lane)
                dst, _ = add_node(m.group("dst"), line_lane)
                if src and dst and src != dst:
                    add_edge(src, dst)
                    matched = True
                    break
        if matched:
            continue
        # A bare line naming a system: add it as an isolated node.
        if len(sentence.split()) <= 6 and not sentence.endswith(("?", "!")):
            add_node(sentence, line_lane)

    # Consecutive bullet lines without arrows: chain them in order.
    if not edges and len(order) >= 2:
        bullet_lines = [ln for ln in lines if BULLET_RE.match(ln)]
        if len(bullet_lines) >= 2:
            seq = [nodes[k]["name"] for k in order]
            for a, b in zip(seq, seq[1:]):
                add_edge(a, b)

    return {"nodes": [nodes[k] for k in order], "edges": edges}


# ===================================================================== LLM
LLM_SYSTEM_PROMPT = """You convert descriptions of data flows into JSON. Return ONLY a JSON object:
{"nodes": [{"name": str, "system_type": "source"|"vendor"|"warehouse"|"downstream",
            "swimlane": str, "owner": str, "narration": str}],
 "edges": [{"source": <node name>, "target": <node name>, "label": str}],
 "paths": [{"name": str, "nodes": [<node name>, ...]}]}
Use short system names. Leave unknown fields as empty strings."""


def llm_config():
    return {
        "api_key": os.environ.get("LLM_API_KEY", "").strip(),
        "api_base": (os.environ.get("LLM_API_BASE", "").strip() or "https://api.openai.com/v1").rstrip("/"),
        "model": os.environ.get("LLM_MODEL", "").strip() or "gpt-4o-mini",
    }


def llm_configured():
    return bool(llm_config()["api_key"])


def _extract_json(content):
    content = (content or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", content, re.S)
    if fence:
        content = fence.group(1)
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < 0:
        raise ImportError_("LLM response did not contain JSON")
    return json.loads(content[start:end + 1])


def generate_with_llm(prompt, timeout=60):
    cfg = llm_config()
    headers = {"Authorization": "Bearer " + cfg["api_key"], "Content-Type": "application/json"}
    payload = {
        "model": cfg["model"],
        "temperature": 0,
        "messages": [
            {"role": "system", "content": LLM_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    resp = requests.post(cfg["api_base"] + "/chat/completions", json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    data = _extract_json(content)
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        raise ImportError_("LLM response JSON has no nodes")
    return data


def generate_from_text(prompt, use_llm=True):
    """Return (spec, generator) where generator is 'llm', 'local' or 'local-fallback'."""
    if use_llm and llm_configured():
        try:
            return finalize(generate_with_llm(prompt)), "llm"
        except (requests.RequestException, ImportError_, KeyError, ValueError, json.JSONDecodeError):
            # Fall back to the free local parser if the LLM call fails.
            return finalize(parse_text(prompt)), "local-fallback"
    return finalize(parse_text(prompt)), "local"


# ==================================================================== VSDX
V_NS = "{http://schemas.microsoft.com/office/visio/2012/main}"


def _cells(shape):
    return {cell.get("N"): cell.get("V") for cell in shape.findall(V_NS + "Cell")}


def _shape_text(shape):
    t = shape.find(V_NS + "Text")
    if t is None:
        return ""
    return re.sub(r"\s+", " ", "".join(t.itertext())).strip()


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _walk_shapes(container, parent_offset=(0.0, 0.0), out=None):
    """Collect (shape, abs_pin_x, abs_pin_y, cells) for all shapes, descending into groups."""
    if out is None:
        out = []
    shapes = container.find(V_NS + "Shapes")
    if shapes is None:
        return out
    for shape in shapes.findall(V_NS + "Shape"):
        c = _cells(shape)
        px = _num(c.get("PinX")) + parent_offset[0]
        py = _num(c.get("PinY")) + parent_offset[1]
        out.append((shape, px, py, c))
        if shape.find(V_NS + "Shapes") is not None:
            # Child coordinates are relative to the group's local origin.
            w, h = _num(c.get("Width")), _num(c.get("Height"))
            locx, locy = _num(c.get("LocPinX"), w / 2), _num(c.get("LocPinY"), h / 2)
            _walk_shapes(shape, (px - locx, py - locy), out)
    return out


LANE_HINTS = ("swimlane", "lane", "separator")


def parse_vsdx(data):
    """Parse .vsdx bytes into a flow spec (first page that has shapes)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ImportError_("The uploaded file is not a valid .vsdx (Visio) file")
    page_files = sorted(
        (n for n in zf.namelist() if re.match(r"visio/pages/page\d+\.xml$", n)),
        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)),
    )
    if not page_files:
        raise ImportError_("No Visio pages found in the .vsdx file")

    for page in page_files:
        try:
            root = ET.fromstring(zf.read(page))
        except ET.ParseError:
            continue
        spec = _parse_page(root)
        if spec["nodes"]:
            return finalize(spec)
    raise ImportError_("No shapes with text were found in the .vsdx file")


def _parse_page(root):
    shapes = _walk_shapes(root)

    connects_el = root.find(V_NS + "Connects")
    connects = list(connects_el.findall(V_NS + "Connect")) if connects_el is not None else []
    connector_ids = {c.get("FromSheet") for c in connects}

    lanes, candidates, connectors = [], {}, {}
    for shape, px, py, c in shapes:
        sid = shape.get("ID")
        name_u = ((shape.get("NameU") or "") + " " + (shape.get("Name") or "")).lower()
        text = _shape_text(shape)
        w, h = abs(_num(c.get("Width"))), abs(_num(c.get("Height")))
        is_connector = sid in connector_ids or "connector" in name_u or shape.get("Type") == "Edge"
        if is_connector:
            connectors[sid] = text
            continue
        has_children = shape.find(V_NS + "Shapes") is not None
        is_lane = any(hint in name_u for hint in LANE_HINTS) or (has_children and bool(text)
                                                                  and "container" in name_u)
        if is_lane:
            lanes.append({"name": text or "Lane %d" % (len(lanes) + 1), "cx": px, "cy": py, "w": w, "h": h})
            continue
        if has_children and not text:
            continue  # unlabelled group container; children are handled separately
        if not text:
            continue
        candidates[sid] = {"name": text, "cx": px, "cy": py, "w": w, "h": h}

    # Unique node names (Visio allows duplicate labels).
    used = {}
    for n in candidates.values():
        base = n["name"]
        if base in used:
            used[base] += 1
            n["name"] = "%s (%d)" % (base, used[base])
        else:
            used[base] = 1

    # Swimlane assignment: containing lane rectangle; vertical bands match on x only.
    for n in candidates.values():
        lane_name = ""
        for l in lanes:
            if abs(n["cx"] - l["cx"]) <= l["w"] / 2 and abs(n["cy"] - l["cy"]) <= l["h"] / 2:
                lane_name = l["name"]
                break
        if not lane_name:
            for l in lanes:
                if l["h"] > l["w"] and abs(n["cx"] - l["cx"]) <= l["w"] / 2:
                    lane_name = l["name"]
                    break
        n["swimlane"] = lane_name

    # Edges from <Connect> pairs.
    ends = defaultdict(dict)
    for c in connects:
        frm, to = c.get("FromSheet"), c.get("ToSheet")
        cell = c.get("FromCell") or ""
        part = c.get("FromPart") or ""
        if cell.startswith("Begin") or part == "9":
            ends[frm]["begin"] = to
        elif cell.startswith("End") or part == "12":
            ends[frm]["end"] = to

    edges = []
    for cid, pair in ends.items():
        s, t = pair.get("begin"), pair.get("end")
        if s in candidates and t in candidates:
            edges.append({"source": candidates[s]["name"], "target": candidates[t]["name"],
                          "label": connectors.get(cid, "")})

    # Coordinates: Visio uses inches, origin bottom-left. Scale to pixels and flip Y.
    nodes = list(candidates.values())
    if nodes:
        scale = 110.0  # px per inch
        min_left = min(n["cx"] - n["w"] / 2 for n in nodes)
        max_top = max(n["cy"] + n["h"] / 2 for n in nodes)
        for n in nodes:
            n["x"] = round(ORIGIN_X + (n["cx"] - n["w"] / 2 - min_left) * scale)
            n["y"] = round(ORIGIN_Y + (max_top - (n["cy"] + n["h"] / 2)) * scale)
    return {"nodes": nodes, "edges": edges}
