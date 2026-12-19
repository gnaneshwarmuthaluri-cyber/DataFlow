# DataFlow

Data moves through a maze of source systems, vendors, warehouses and downstream targets, and it is hard for teams to see who owns which part or how one record travels end to end. DataFlow lets teams draw those data flows as graphs, assign nodes and connections to owners, drill into sub-flows, and highlight a single named end-to-end path through the clutter.

![DataFlow showing the Investments DataFlow in swimlane view with the saved path highlighted](docs/demo.png)

## Features

| Feature | Status |
| --- | --- |
| Data flow builder: nodes (`source`, `vendor`, `warehouse`, `downstream`) and named connections, full create/edit/delete, drag to reposition (positions saved), multiple flows | ✅ Working |
| Sub-flow assignment: owner on every node and connection, drill-down into sub-flows with breadcrumbs, owner filter | ✅ Working |
| Path highlighting: **Path** button / saved paths highlight one end-to-end route and dim the rest; build, name and save custom paths | ✅ Working |
| Grouping by system type with colour coding and show/hide toggles | ✅ Working |
| Zoom in/out, fit-to-view, mouse-wheel zoom, drag-to-pan | ✅ Working |
| Authentication: email/password (Flask-Login) + GitHub OAuth | ✅ Working |
| Anonymous opt-in telemetry | ✅ Working |
| Swimlanes: per-node swimlane, Swimlanes toolbar toggle with lane bands and lane layout | ✅ Working |
| Import Visio `.vsdx` diagrams | ✅ Working |
| AI / Text to Flow (free built-in parser, optional LLM) | ✅ Working |
| Cinematic "GPS" 3D view | 🚧 Stub: 2D storyboard preview + `TODO(gps-3d)` plan for Three.js/WebGL |
| Export as interactive standalone HTML (Jira embed / sharing) | 🚧 Stub: button + `/api/flows/<id>/export/html` placeholder with `TODO(export)` |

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

## Using the app

- **Build:** *+ Node* adds a node; *⇢ Connect* then click a source node and a target node. Drag nodes to move them. Click a node or connection to edit its name, type, owner, narration or description, or press Delete.
- **Sub-flows:** nodes with a sub-flow show a *sub-flow ↗* badge. Select any node and choose *Create sub-flow* / *Open sub-flow*. Use the breadcrumbs at the top to go back.
- **Owners:** assign an owner in the details panel; use the *Owner* dropdown to focus on one team member's part of the flow.
- **Paths:** click a saved path in the sidebar or press *✦ Path* to highlight it. *+ Build* lets you click nodes in order (or connections), then name and save the path.
- **Groups:** toggle *Sources*, *Vendors*, *Warehouses*, *Downstreams*.
- **Views:** switch between *Graph* and the *GPS 3D* preview.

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

Optional LLM configuration (any OpenAI-compatible chat completions API):

```bash
# OpenAI, Groq, xAI, ...
LLM_API_KEY=your-key
LLM_API_BASE=https://api.openai.com/v1   # optional, this is the default
LLM_MODEL=gpt-4o-mini                    # optional

# or a free local Ollama server
LLM_API_KEY=ollama                       # any non-empty value enables the LLM path
LLM_API_BASE=http://localhost:11434/v1
LLM_MODEL=llama3.1
```

API: `POST /api/flows/generate` with `{"name": "...", "prompt": "...", "use_llm": true}`. The response includes `generator` (`llm`, `local` or `local-fallback`).

## API overview

All `/api` routes (except the telemetry collector) require a signed-in session.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/register`, `/login`, `/logout` | Email/password auth (JSON or form) |
| GET | `/auth/github`, `/auth/github/callback` | GitHub OAuth |
| GET / POST | `/api/flows` | List / create flows (POST accepts `parent_flow_id` / `parent_node_id`) |
| GET / PATCH / DELETE | `/api/flows/<id>` | Read (nodes, edges, paths, sub-flows, breadcrumbs), update, delete. `?owner=` filters by owner |
| POST | `/api/flows/<id>/nodes`, `/api/flows/<id>/edges` | Create node / connection |
| POST | `/api/flows/import/vsdx` | Create a flow from an uploaded Visio file |
| POST | `/api/flows/generate` | Create a flow from text (LLM or local parser) |
| GET / PATCH / DELETE | `/api/nodes/<id>`, `/api/edges/<id>` | Read, update (incl. `x`/`y`, `owner`), delete |
| PUT | `/api/flows/<id>/positions` | Bulk save node positions |
| GET / POST | `/api/nodes/<id>/subflow` | Open or create a node's sub-flow |
| GET / POST | `/api/flows/<id>/paths` | List / save paths (`node_ids` or `edge_ids`) |
| PATCH / DELETE | `/api/paths/<id>` | Update / delete a saved path |
| GET | `/api/flows/<id>/route?from=&to=` | Shortest route between two nodes |
| GET | `/api/flows/<id>/export/html` | Interactive HTML export (stub) |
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
│   ├── api.py              # JSON API, export stub, telemetry endpoints
│   ├── seed.py             # demo user + Investments DataFlow example
│   ├── importers.py        # .vsdx parser, local text parser, optional LLM client
│   ├── telemetry.py        # anonymous opt-in telemetry
│   ├── templates/          # login, register, main app
│   └── static/{css,js}/    # styles and the SVG graph front-end
├── tests/                  # pytest suite
├── docs/demo.png           # screenshot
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

- Cinematic "GPS" 3D view with Three.js camera transitions and per-node narration (nodes already store `narration`).
- Standalone interactive HTML export for Jira boards and sharing.

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
