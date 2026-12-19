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



# ======================================================= GitHub repo analyzer
REPO_RE = re.compile(
    r"^(?:(?:https?://)?(?:www\.)?github\.com/|git@github\.com:)?"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<repo>[A-Za-z0-9._-]{1,100}?)/?(?:\.git)?/?$"
)
GITHUB_API = "https://api.github.com"

LANE_CLIENT = "Client / UI"
LANE_APP = "Application"
LANE_DATA = "Data & Storage"
LANE_EXT = "External / Ops"

KEY_FILES = ("readme.md", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
             "requirements.txt", "pyproject.toml", "package.json", "go.mod", "pom.xml", "gemfile",
             "cargo.toml", "dockerfile")
MAX_KEY_FILE_BYTES = 60_000
SKIP_DIRS = {"examples", "example", "tests", "test", "docs", "doc", "samples", "benchmarks", "fixtures"}


def parse_repo_url(repo_url):
    text = (repo_url or "").strip()
    text = re.sub(r"[?#].*$", "", text)
    m = REPO_RE.match(text)
    if not m or m.group("repo") in (".", ".."):
        raise ImportError_("Enter a GitHub repository as https://github.com/owner/repo or owner/repo")
    repo = m.group("repo")
    if repo.endswith(".git"):
        repo = repo[:-4]
    return m.group("owner"), repo


def _gh_headers(raw=False):
    headers = {"Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "DataFlow-repo-analyzer"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def fetch_repo(owner, repo, timeout=15):
    """Fetch public repo metadata, the recursive file tree and a few small key files."""
    try:
        meta_resp = requests.get("%s/repos/%s/%s" % (GITHUB_API, owner, repo), headers=_gh_headers(), timeout=timeout)
    except requests.RequestException as exc:
        raise ImportError_("Could not reach GitHub: %s" % exc.__class__.__name__)
    if meta_resp.status_code == 404:
        raise ImportError_("Repository %s/%s was not found (is it public?)" % (owner, repo))
    if meta_resp.status_code in (403, 429):
        raise ImportError_("GitHub API rate limit reached. Try again later or set GITHUB_TOKEN.")
    if meta_resp.status_code >= 400:
        raise ImportError_("GitHub returned HTTP %s for %s/%s" % (meta_resp.status_code, owner, repo))
    meta = meta_resp.json()
    branch = meta.get("default_branch") or "main"
    files = []
    try:
        tree_resp = requests.get("%s/repos/%s/%s/git/trees/%s" % (GITHUB_API, owner, repo, branch),
                                 params={"recursive": "1"}, headers=_gh_headers(), timeout=timeout)
        if tree_resp.ok:
            files = [t["path"] for t in tree_resp.json().get("tree", []) if t.get("type") == "blob"]
    except (requests.RequestException, ValueError, KeyError):
        files = []

    contents = {}
    candidates = []
    for path in files:
        base = path.rsplit("/", 1)[-1].lower()
        depth = path.count("/")
        top = path.split("/", 1)[0].lower()
        if top in SKIP_DIRS:
            continue
        if base in KEY_FILES and depth <= 1:
            candidates.append((KEY_FILES.index(base), depth, path))
    candidates.sort()
    for _, _, path in candidates[:6]:
        try:
            r = requests.get("%s/repos/%s/%s/contents/%s" % (GITHUB_API, owner, repo, path),
                             params={"ref": branch}, headers=_gh_headers(raw=True), timeout=timeout)
            if r.ok:
                contents[path] = r.text[:MAX_KEY_FILE_BYTES]
        except requests.RequestException:
            continue
    return {
        "owner": owner,
        "repo": repo,
        "full_name": meta.get("full_name") or "%s/%s" % (owner, repo),
        "description": meta.get("description") or "",
        "language": meta.get("language") or "",
        "topics": meta.get("topics") or [],
        "default_branch": branch,
        "html_url": meta.get("html_url") or "https://github.com/%s/%s" % (owner, repo),
        "files": files,
        "contents": contents,
    }


def _has(paths_lower, *patterns):
    return any(re.search(p, f) for f in paths_lower for p in patterns)


def _first_match(files, *patterns):
    for p in patterns:
        for f in files:
            if re.search(p, f.lower()):
                return f
    return None


def analyze_repo_locally(info):
    """Free, offline heuristic: detect architecture components from the file tree and manifests."""
    files = info.get("files") or []
    core = [f for f in files if f.split("/", 1)[0].lower() not in SKIP_DIRS]
    fl = [f.lower() for f in core]
    blobs = "\n".join(t for p, t in (info.get("contents") or {}).items()
                      if p.split("/", 1)[0].lower() not in SKIP_DIRS
                      and not p.lower().endswith("readme.md")).lower()
    manifest = blobs + "\n" + "\n".join(fl)
    lang = (info.get("language") or "").lower()
    name = info.get("full_name") or info.get("repo") or "repository"

    def dep(*words):
        return any(re.search(r"(^|[^a-z0-9])" + re.escape(w) + r"([^a-z0-9]|$)", manifest) for w in words)

    nodes, edges = [], []

    def add(n, lane, st, narration, desc=""):
        if n not in [x["name"] for x in nodes]:
            nodes.append({"name": n, "swimlane": lane, "system_type": st, "narration": narration,
                          "description": desc})
        return n

    def link(a, b, label=""):
        if a and b and a != b:
            edges.append({"source": a, "target": b, "label": label})

    # ---- client / UI
    has_frontend_dir = _has(fl, r"^(frontend|client|web|ui|webapp|web-app|apps/web)/")
    has_templates = _has(fl, r"(^|/)templates/.*\.html$", r"\.jsx$", r"\.tsx$", r"\.vue$", r"\.svelte$")
    has_spa = dep("react", "vue", "svelte", "next", "angular", "@angular/core", "vite")
    is_web_framework = dep("flask", "django", "fastapi", "express", "rails", "spring-boot", "gin-gonic", "starlette")
    ui = None
    if has_frontend_dir or has_spa:
        fw = next((w for w in ("Next.js", "React", "Vue", "Svelte", "Angular")
                   if dep(w.lower().replace(".js", ""))), "Web")
        ui = add("%s Frontend" % fw if fw != "Web" else "Web Frontend", LANE_CLIENT, "source",
                 "Users interact with the %s frontend" % fw)
    elif has_templates or is_web_framework:
        ui = add("Web Browser / UI", LANE_CLIENT, "source", "Users open the web UI in a browser")
    elif _has(fl, r"(^|/)(cli|cmd|commands)/", r"__main__\.py$", r"(^|/)cli\.py$"):
        ui = add("CLI / Users", LANE_CLIENT, "source", "Users run commands or scripts")
    else:
        ui = add("Users / Callers", LANE_CLIENT, "source", "Users or other systems call the project")

    # ---- application
    entry = _first_match(files, r"^(app|main|server|manage|wsgi|asgi|run)\.py$", r"^src/(main|index|server|app)\.(js|ts)$",
                         r"^(server|index|app)\.(js|ts)$", r"^cmd/[^/]+/main\.go$", r"^main\.go$")
    backend = None
    if is_web_framework or entry or _has(fl, r"(^|/)(routes|views|controllers|api|routers|endpoints|handlers)/"):
        fw = next((label for key, label in (("flask", "Flask"), ("fastapi", "FastAPI"), ("django", "Django"),
                                             ("express", "Express"), ("rails", "Rails"), ("spring-boot", "Spring"),
                                             ("starlette", "Starlette")) if dep(key)), None)
        if not fw:
            fw = {"python": "Python", "javascript": "Node.js", "typescript": "Node.js", "go": "Go",
                  "java": "Java", "ruby": "Ruby", "rust": "Rust"}.get(lang, "")
        backend = add(("Backend API (%s)" % fw) if fw else "Backend / Application", LANE_APP, "vendor",
                      "Incoming requests reach the application entrypoint%s" % (" (%s)" % entry if entry else ""))
    else:
        backend = add("%s Application" % (lang.title() if lang else "Core"), LANE_APP, "vendor",
                      "The application code processes the input")
    link(ui, backend, "HTTP requests" if backend.startswith("Backend") else "input")

    layers = []
    if _has(fl, r"(^|/)(routes|views|controllers|routers|endpoints|handlers|urls\.py|api)/"):
        layers.append(add("Routes / API Endpoints", LANE_APP, "vendor", "Routes dispatch each request to the right handler"))
    if _has(fl, r"(^|/)(services|service|core|domain|usecases|use_cases|logic|lib)/") :
        layers.append(add("Services / Business Logic", LANE_APP, "vendor", "Business logic transforms and validates the data"))
    if _has(fl, r"(^|/)(models|schemas|repositories|repository|dao|db|database)/", r"(^|/)models\.py$"):
        layers.append(add("Data Models / ORM", LANE_APP, "warehouse", "Models map application data to storage"))
    prev = backend
    for layer in layers:
        link(prev, layer, "")
        prev = layer

    workers = None
    if dep("celery", "rq", "bullmq", "bull", "sidekiq", "dramatiq") or _has(fl, r"(^|/)(workers?|tasks|jobs|queues?)/"):
        workers = add("Background Workers / Jobs", LANE_APP, "vendor", "Long-running work is processed asynchronously")
        link(backend, workers, "enqueue jobs")

    pipeline = None
    if _has(fl, r"(^|/)(pipelines?|etl|ingest|ingestion|dags)/") or dep("airflow", "dagster", "prefect", "luigi"):
        pipeline = add("Data Pipeline / ETL", LANE_APP, "warehouse", "Pipelines ingest, clean and load data")
        link(prev, pipeline, "batch data")

    ml = None
    if dep("torch", "tensorflow", "scikit-learn", "sklearn", "transformers", "openai", "langchain", "llama-index") \
            or _has(fl, r"^(ml|training)/|\.(onnx|safetensors)$"):
        ml = add("ML / AI Component", LANE_APP, "vendor", "Models score, classify or generate results")
        link(prev, ml, "features / prompts")

    # ---- data & storage
    stores = []
    db_kind = next((label for key, label in (("postgres", "PostgreSQL"), ("psycopg", "PostgreSQL"), ("pg", "PostgreSQL"),
                                             ("mysql", "MySQL"), ("mariadb", "MariaDB"), ("mongodb", "MongoDB"),
                                             ("mongoose", "MongoDB"), ("sqlite", "SQLite"), ("elasticsearch", "Elasticsearch"))
                    if dep(key)), None)
    if db_kind or _has(fl, r"\.sqlite3?$", r"(^|/)migrations/") or dep("sqlalchemy", "prisma", "sequelize", "typeorm", "django"):
        stores.append(add("%s Database" % (db_kind or "Application"), LANE_DATA, "warehouse",
                          "Application data is stored and queried here"))
    if dep("redis", "memcached", "ioredis"):
        stores.append(add("Cache (Redis)" if dep("redis", "ioredis") else "Cache (Memcached)", LANE_DATA, "warehouse",
                          "Frequently used data and queues are cached"))
    if dep("kafka", "rabbitmq", "pika", "amqp", "nats"):
        stores.append(add("Message Queue / Stream", LANE_DATA, "warehouse", "Events are buffered between producers and consumers"))
    if dep("boto3", "minio", "google-cloud-storage", "azure-storage-blob") or _has(fl, r"^(uploads?|storage|media)/"):
        stores.append(add("File / Object Storage", LANE_DATA, "warehouse", "Files and artifacts are stored"))
    writer = pipeline or prev
    for s in stores:
        link(writer if s.startswith("Message") is False else (workers or backend), s, "read / write")
    if workers and stores and stores[0] != writer:
        link(workers, stores[0], "")

    # ---- external / ops
    externals = []
    if _has(fl, r"(^|/)(clients?|integrations?|connectors?|adapters?|providers?)/") or dep("requests", "axios", "httpx"):
        externals.append(add("External APIs / Integrations", LANE_EXT, "downstream", "The app calls third-party services"))
    if ml and dep("openai", "langchain", "llama-index"):
        externals.append(add("LLM Provider API", LANE_EXT, "downstream", "Prompts are sent to an LLM endpoint"))
    if _has(fl, r"^\.github/workflows/", r"^\.gitlab-ci\.yml$", r"^jenkinsfile$"):
        externals.append(add("CI/CD Pipelines", LANE_EXT, "downstream", "Every push is built and tested automatically"))
    if _has(fl, r"(^|/)dockerfile$", r"^docker-compose\.ya?ml$", r"^compose\.ya?ml$", r"(^|/)(k8s|helm|deploy|infra|terraform)/"):
        externals.append(add("Containers / Deployment", LANE_EXT, "downstream", "The app is packaged and deployed"))
    for x in externals:
        if x == "External APIs / Integrations" or x == "LLM Provider API":
            link(ml if x == "LLM Provider API" else prev, x, "API calls")
        elif x == "CI/CD Pipelines":
            link(x, "Containers / Deployment" if "Containers / Deployment" in externals else backend, "build & test")
        else:
            link(x, backend, "runs")

    # outputs back to the user
    if ui and backend:
        link(prev if prev != backend or not layers else prev, ui, "responses / results")

    # results flow back to the caller from the last processing/storage step
    last = stores[0] if stores else (pipeline or (layers[-1] if layers else backend))
    if last != ui:
        link(last, ui, "responses / results")

    # ---- main path: UI -> backend -> layers -> storage -> external -> back to UI
    chain = [ui, backend] + layers
    for tail in (pipeline, stores[0] if stores else None, ext_api_name(externals)):
        if tail and tail not in chain:
            chain.append(tail)
    if ui not in chain[1:]:
        chain.append(ui)
    pairset = {(e["source"], e["target"]) for e in edges}
    # drop optional middle steps that are not directly connected, keeping the chain walkable
    pruned = [chain[0]]
    for x in chain[1:]:
        if (pruned[-1], x) in pairset:
            pruned.append(x)
    chain = pruned
    paths = []
    if len(chain) >= 3 and all((x, y) in pairset for x, y in zip(chain, chain[1:])):
        paths.append({"name": "Main request / data path", "nodes": chain})
    desc = "Auto-generated from GitHub repository %s" % name
    if info.get("description"):
        desc += ": " + info["description"]
    return {"nodes": nodes, "edges": edges, "paths": paths, "description": desc}


def ext_api_name(externals):
    return "External APIs / Integrations" if "External APIs / Integrations" in externals else None


def repo_summary_for_llm(info, local_spec):
    files = info.get("files") or []
    readme = ""
    for path, text in (info.get("contents") or {}).items():
        if path.lower().endswith("readme.md"):
            readme = text[:4000]
    detected = ", ".join(n["name"] for n in local_spec["nodes"])
    return (
        "Repository: %s\nDescription: %s\nPrimary language: %s\nTopics: %s\n\n"
        "Files (%d total, first 300):\n%s\n\nDetected components (heuristic): %s\n\nREADME excerpt:\n%s\n\n"
        "Describe how this repository works as a data/request flow: components as nodes with swimlanes "
        "chosen from 'Client / UI', 'Application', 'Data & Storage', 'External / Ops', directed edges, "
        "short narration per node, and the main request/data path."
        % (info.get("full_name"), info.get("description"), info.get("language"), ", ".join(info.get("topics") or []),
           len(files), "\n".join(files[:300]), detected, readme)
    )


def analyze_github_repo(repo_url, use_llm=False, fetch=None):
    """Return (spec, generator, info). generator: 'repo-local', 'repo-llm', 'repo-local-fallback'."""
    owner, repo = parse_repo_url(repo_url)
    info = (fetch or fetch_repo)(owner, repo)
    local = analyze_repo_locally(info)
    generator = "repo-local"
    spec = local
    if use_llm and llm_configured():
        try:
            llm_spec = generate_with_llm(repo_summary_for_llm(info, local))
            if not llm_spec.get("paths") and local.get("paths"):
                pass
            spec = llm_spec
            generator = "repo-llm"
        except (requests.RequestException, ImportError_, KeyError, ValueError, json.JSONDecodeError):
            generator = "repo-local-fallback"
    out = finalize(spec)
    out["description"] = local.get("description", "")
    return out, generator, info
