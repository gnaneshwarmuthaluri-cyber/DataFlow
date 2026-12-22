# DataFlow

Data moves through a maze of source systems, vendors, warehouses and downstream targets, and it is hard for teams to see who owns which part or how one record travels end to end. DataFlow lets teams draw those data flows as graphs, assign nodes and connections to owners, drill into sub-flows, and highlight a single named end-to-end path through the clutter.

![DataFlow Homepage with folders, flows, What's New and the How it works guide](docs/homepage.png)

![DataFlow showing the Investments DataFlow in swimlane view with the saved path highlighted](docs/demo.png)

## Features

| Feature | Status |
| --- | --- |
| Data flow builder: nodes (`source`, `vendor`, `warehouse`, `downstream`) and named connections, full create/edit/delete, drag to reposition (positions saved), multiple flows | ✅ Working |
| Sub-flow assignment: owner on every node and connection, drill-down into sub-flows with breadcrumbs, owner filter | ✅ Working |
| Path highlighting: **Path** button / saved paths highlight one end-to-end route and dim the rest; build, name and save custom paths | ✅ Working |
| Grouping by system type with colour coding and show/hide toggles | ✅ Working; groups are user-defined: pick a standard group or type any new group name when adding or editing a node |
| Zoom in/out, fit-to-view, mouse-wheel zoom, drag-to-pan | ✅ Working |
| Authentication: email/password (Flask-Login) + GitHub OAuth | ✅ Working |
| Anonymous opt-in telemetry | ✅ Working |
| Swimlanes: per-node swimlane, Swimlanes toolbar toggle with lane bands and lane layout | ✅ Working |
| Import Visio `.vsdx` diagrams | ✅ Working |
| AI / Text to Flow (free built-in parser, optional LLM) | ✅ Working |
| Homepage / Workspace Hub (default after login): folders, flow cards, Home ↔ Builder switch in the top bar | ✅ Working |
| Sharing: read-only links for folders and flows (no login needed), email invites (viewer / editor), "Shared with me" | ✅ Working |
| Automatic "What's New" feed from git history (falls back to `CHANGELOG.json`) | ✅ Working |
| Interactive "How it works" guide with jump-in action buttons | ✅ Working |
| GitHub Repo → DataFlow builder (free local analyzer, optional free LLM enhancement) | ✅ Working |
| Cinematic "GPS" 3D view | ✅ Working: perspective windshield drive along a saved path (canvas), with landmarks, motion between stops and narration; falls back to a 2D storyboard if canvas is unavailable |
| Export as interactive standalone HTML (Jira embed / sharing) | ✅ Working: one self-contained .html file with the read-only viewer, flow data and sub-flows inlined; works offline |

## Quickstart

**Run it locally for free in under a minute.** You only need Python 3.10 or newer. No Docker, no database setup, no paid services: DataFlow uses the free SQLite database built into Python.

```bash
git clone https://github.com/gnaneshwarmuthaluri-cyber/DataFlow.git
cd DataFlow

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python app.py
```

Then open <http://localhost:5000> in your browser and sign in with the demo account:

- **Email:** `demo@dataflow.dev`
- **Password:** `dataflow123`

That's it. On first run the database file (`instance/dataflow.db`) is created automatically and seeded with the **Investments DataFlow** example (Portfolio Ops → Order Management → Investments Warehouse → Fund Accounting → Custodian Bank), plus branches (Market Data Feed, Risk Analytics, Compliance Archive, Investor Portal), a saved path, and two sub-flows (Order Management, Investments Warehouse) with assigned owners.

Re-seed the demo data at any time with `python seed.py --reset` (deletes the demo user's flows and recreates the example, including swimlanes).

### Optional next steps

#### Use PostgreSQL instead of SQLite

```bash
docker compose up -d
cp .env.example .env
# in .env set:
# DATABASE_URL=postgresql://dataflow:dataflow@localhost:5432/dataflow
python app.py
```

If `DATABASE_URL` is not set, DataFlow keeps using the local SQLite file.

#### Enable GitHub sign-in

1. Create an OAuth App at <https://github.com/settings/developers>.
2. Set the callback URL to `http://localhost:5000/auth/github/callback`.
3. Put the credentials in `.env`:
   ```
   GITHUB_CLIENT_ID=...
   GITHUB_CLIENT_SECRET=...
   ```
4. Restart the app. Until these are set, the login page shows a setup hint and email/password sign-in keeps working.

## Homepage / Workspace Hub

After signing in you land on the **Homepage** (`/`). The **Home** / **Builder** switch in the top bar jumps between the workspace and the Graph Builder (`/builder`).

- **Folders & Flows:** create, rename and delete folders; filter flows by folder; create a new flow inside a folder; move a flow with the *Move* dropdown on its card; click a flow card to open it in the Graph Builder. A default **Investments Demo** folder containing **Investments DataFlow** is seeded automatically. Deleting a folder keeps its flows (they become unfiled).
- **Share with others:** *⤴ Share* on a folder or flow lets you
  - enable a **read-only link** (`/shared/flow/<token>` or `/shared/folder/<token>`). Anyone can open it without signing in and explore the interactive graph: highlight paths, toggle swimlanes, zoom and pan, and open sub-flows. Editing is disabled. You can regenerate or disable the link at any time.
  - **invite by email** as *viewer* or *editor*. When that person signs in with the invited email, the item appears under **Shared with me** on their Homepage. Viewers can only look; editors can modify.
- **What's New:** `GET /api/whats-new` reads the latest commits with `git log -n 10` at runtime, so every committed feature shows up automatically. Without a `.git` directory (e.g. in a deployed container) it falls back to the committed `CHANGELOG.json`.
- **How it works:** four quickstart cards: 1) Build or import a flow, 2) Organize with swimlanes & sub-flows, 3) Highlight & save end-to-end paths, 4) Share a folder or link. Their buttons open the sample flow, the `.vsdx` upload, the Repo Analyzer, swimlanes, path highlighting or the share dialog directly.

Database upgrades are automatic: on startup DataFlow adds the new `flows.folder_id`, `flows.share_token` and `flows.is_shared` columns to existing SQLite or PostgreSQL databases.

## Using the app

- **Build:** *+ Node* adds a node; *⇢ Connect* then click a source node and a target node. Drag nodes to move them. Click a node or connection to edit its name, type, owner, narration or description, or press Delete.
- **Sub-flows:** nodes with a sub-flow show a *sub-flow ↗* badge. Select any node and choose *Create sub-flow* / *Open sub-flow*. Use the breadcrumbs at the top to go back.
- **Owners:** assign an owner in the details panel; use the *Owner* dropdown to focus on one team member's part of the flow.
- **Paths:** click a saved path in the sidebar or press *✦ Path* to highlight it. *+ Build* lets you click nodes in order (or connections), then name and save the path.
- **Groups:** toggle *Sources*, *Vendors*, *Warehouses*, *Downstreams* and any custom groups. When you add a node (or edit one in the inspector), the **Group** field suggests the standard groups but accepts any new name you type; new groups get their own colour and show/hide toggle.
- **Views:** switch between *Graph* and the *GPS 3D* windshield drive. Pick a saved path, then use *Play*, *Pause*, *Prev* and *Next* to travel between stops.
- **View only / Edit mode:** every flow on the Homepage has **View only** (read-only; the server also rejects edits sent from view-only mode) and **Edit mode** (the normal builder). People a flow was shared with as *viewer* only get View only.

## Swimlanes

Every node has an optional **swimlane**: a team or domain row such as `Front Office`, `Data Platform`, `Finance & Risk` or `External / Client`.

- Set or change it in the **Details** panel (select a node → *Swimlane*), or when adding a node. The API accepts `swimlane` on node create/update/get.
- Click **▤ Swimlanes** in the toolbar to draw horizontal lane bands with headers on the left and lay every node out in its lane. Nodes without a swimlane go into an **Unassigned** lane.
- In swimlane view you can still highlight paths, zoom/pan, hide groups, and select nodes. Dragging a node left/right saves its horizontal position; dragging it into another lane reassigns its swimlane.
- The seeded *Investments DataFlow* example (and its sub-flows) already has swimlanes assigned.
- Existing databases are migrated automatically on startup (the `swimlane` column is added). To restore the seeded example with swimlanes: `python seed.py --reset`.

## Import / AI Build

Click **⇪ Import / AI Build** in the toolbar (or **⇪ Import / AI** next to *+ New* in the sidebar). The dialog has two tabs.

### Upload .vsdx (Visio)

Upload a Visio `.vsdx` file and DataFlow creates a new flow from it:

- shapes with text become nodes, and their positions are kept (scaled and flipped from Visio coordinates);
- connectors (`<Connect>` elements) become directed connections, keeping connector labels;
- swimlane / lane shapes assign nodes to swimlanes;
- `system_type` is inferred from the name and the connections;
- a main path (the longest route) is detected and saved automatically.

No Visio file handy? Use the included sample [`docs/sample_investments_flow.vsdx`](docs/sample_investments_flow.vsdx), which contains the generic Investments DataFlow example with swimlanes. It is also linked from the upload tab (regenerate it with `python tools/make_sample_vsdx.py`).

API: `POST /api/flows/import/vsdx` (multipart form: `file`, optional `name`).

### AI / Text to Flow

Describe a flow and DataFlow builds it, lays it out, saves it and opens it. Supported input includes:

- arrow notation: `Portfolio Ops -> Order Management (Book order) -> Investments Warehouse (Daily pull) -> Custodian Bank`
- swimlane prefixes: `[Front Office] Portfolio Ops -> [Data Platform] Investments Warehouse`
- bulleted lists and plain-English sentences: `Portfolio Ops sends orders to Order Management.`, `Data flows from Order Management to Investments Warehouse.`

By default **no API key is needed**: a free built-in local parser handles the text. If you configure an LLM, DataFlow asks it for structured JSON instead, and falls back to the local parser if the call fails. A badge next to the flow name shows whether it was created by the LLM, the local parser, or a Visio import.

### Free LLM presets

| Option | Settings |
| --- | --- |
| **Default (zero setup)** | Built-in local parser & repo analyzer: free, no key, nothing to install |
| **Ollama (free local LLM)** | `LLM_API_BASE=http://localhost:11434/v1` · `LLM_MODEL=llama3.2` · `LLM_API_KEY=ollama` |
| **Groq (free cloud tier)** | `LLM_API_BASE=https://api.groq.com/openai/v1` · `LLM_MODEL=llama-3.3-70b-versatile` · `LLM_API_KEY=<your Groq key>` |
| **OpenRouter (free models)** | `LLM_API_BASE=https://openrouter.ai/api/v1` · `LLM_MODEL=meta-llama/llama-3.3-70b-instruct:free` · `LLM_API_KEY=<your OpenRouter key>` |

Any other OpenAI-compatible chat completions API works too. Put the settings in `.env` and restart.

API: `POST /api/flows/generate` with `{"name": "...", "prompt": "...", "use_llm": true}`. The response includes `generator` (`llm`, `local` or `local-fallback`).

### From GitHub Repo

Open **Import / AI Build → From GitHub Repo** (or *Build from GitHub repo* on the Homepage), paste `https://github.com/owner/repo` or `owner/repo`, and DataFlow builds how the repository works:

1. It fetches the repo metadata, the recursive file tree and a few small key files (`README.md`, `docker-compose.yml`, `requirements.txt` / `pyproject.toml` / `package.json`, …) from the public GitHub API. Set `GITHUB_TOKEN` to raise the rate limit.
2. The **free local analyzer** (default, no key) detects real components such as the frontend, backend API, routes, services, workers, pipelines, databases, caches, queues, storage, external integrations and CI/CD. It places them in swimlanes (*Client / UI*, *Application*, *Data & Storage*, *External / Ops*), adds directed connections with narration, and detects the main request / data path.
3. Optionally tick **Enhance with LLM** to let a configured (free) LLM refine the architecture. Any LLM error falls back to the local analyzer.

API: `POST /api/flows/import/repo` with `{"repo_url": "https://github.com/owner/repo", "name": "...", "use_llm": false}`. The response includes `generator` (`repo-local`, `repo-llm` or `repo-local-fallback`).

## API overview

All `/api` routes require a signed-in session, except the telemetry collector, `/api/whats-new` and the public `/api/shared/...` read-only endpoints.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/register`, `/login`, `/logout` | Email/password auth (JSON or form) |
| GET | `/auth/github`, `/auth/github/callback` | GitHub OAuth |
| GET / POST | `/api/flows` | List / create flows (POST accepts `parent_flow_id` / `parent_node_id`) |
| GET / PATCH / DELETE | `/api/flows/<id>` | Read (nodes, edges, paths, sub-flows, breadcrumbs), update, delete. `?owner=` filters by owner |
| POST | `/api/flows/<id>/nodes`, `/api/flows/<id>/edges` | Create node / connection |
| POST | `/api/flows/import/vsdx` | Create a flow from an uploaded Visio file |
| POST | `/api/flows/generate` | Create a flow from text (LLM or local parser) |
| POST | `/api/flows/import/repo` | Build a flow from a public GitHub repository |
| GET | `/api/workspace` | Homepage data: folders, flows, shared with me |
| GET / POST | `/api/folders` | List / create folders |
| GET / PATCH / DELETE | `/api/folders/<id>` | Read, rename, delete a folder (flows are kept) |
| GET | `/api/shares/<flow or folder>/<id>` | Sharing state (link + invites) |
| POST | `/api/shares/<flow or folder>/<id>/link` | Enable / disable / regenerate the read-only link (`enabled`, `regenerate`) |
| POST | `/api/shares/<flow or folder>/<id>/invites` | Invite by email (`email`, `role` = `viewer` / `editor`) |
| DELETE | `/api/shares/invites/<id>` | Remove an invite |
| GET | `/api/shared/flow/<token>`, `/api/shared/folder/<token>` | Public read-only data for share links |
| GET | `/api/whats-new` | Latest changes from git history (or `CHANGELOG.json`) |
| GET | `/`, `/builder` | Homepage, Graph Builder |
| GET | `/shared/flow/<token>`, `/shared/folder/<token>` | Public read-only pages (no login) |
| GET / PATCH / DELETE | `/api/nodes/<id>`, `/api/edges/<id>` | Read, update (incl. `x`/`y`, `owner`), delete |
| PUT | `/api/flows/<id>/positions` | Bulk save node positions |
| GET / POST | `/api/nodes/<id>/subflow` | Open or create a node's sub-flow |
| GET / POST | `/api/flows/<id>/paths` | List / save paths (`node_ids` or `edge_ids`) |
| PATCH / DELETE | `/api/paths/<id>` | Update / delete a saved path |
| GET | `/api/flows/<id>/route?from=&to=` | Shortest route between two nodes |
| GET | `/api/flows/<id>/export/html` | Interactive standalone HTML export (read-only; add ?download=1 to download) |
| GET / POST | `/api/telemetry/status`, `/api/telemetry/consent` | Telemetry status / opt-in choice |
| POST | `/api/telemetry` | Reference collector for anonymous events |

## Project structure

```
dataflow/
├── app.py                  # entry point (python app.py)
├── seed.py                 # manual seeding (python seed.py --reset)
├── dataflow/
│   ├── __init__.py         # app factory, DB selection, auto-seed
│   ├── models.py           # User, Flow, Node, Edge, Path, settings, telemetry
│   ├── auth.py             # email/password + GitHub OAuth routes
│   ├── api.py              # JSON API, standalone HTML export, telemetry endpoints
│   ├── seed.py             # demo user + Investments DataFlow example
│   ├── importers.py        # .vsdx parser, local text parser, GitHub repo analyzer, optional LLM client
│   ├── workspace.py        # folders, sharing (links + email invites), public shares, What's New
│   ├── access.py           # owner / invited viewer / invited editor access checks
│   ├── telemetry.py        # anonymous opt-in telemetry
│   ├── templates/          # login, register, homepage, builder, shared read-only view
│   └── static/{css,js}/    # styles and the SVG graph front-end
├── tests/                  # pytest suite
├── docs/homepage.png       # Homepage screenshot
├── docs/demo.png           # Graph Builder screenshot
├── CHANGELOG.json          # What's New fallback when .git is not available
├── docs/sample_investments_flow.vsdx  # sample Visio file for import
├── tools/make_sample_vsdx.py          # regenerates the sample
├── docker-compose.yml      # PostgreSQL 16
├── requirements.txt
├── .env.example
├── CONTRIBUTING.md
└── LICENSE
```

## Privacy & telemetry

Telemetry is **off by default** and strictly opt-in. It is enabled only if you click **Allow** on the first-run banner or set `DATAFLOW_TELEMETRY=true`. When enabled, DataFlow sends a single anonymous event containing only:

- `event`: the event name (e.g. `first_run`)
- `app_version`: the DataFlow version
- `install_id`: a random identifier generated locally, not tied to any account

No email addresses, names, IP-derived identifiers, flow contents or other personal data are collected or sent. Clicking **No thanks** stores your choice and keeps telemetry disabled. By default events go to the app's own `/api/telemetry` endpoint (a reference collector that stores them in your local database); set `DATAFLOW_TELEMETRY_ENDPOINT` to point elsewhere.

## Tests

```bash
pip install -r requirements.txt
pytest
```

## Roadmap

- Optional spoken narration (Web Speech API) in the GPS view.

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
