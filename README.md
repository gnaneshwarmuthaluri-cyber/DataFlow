# DataFlow

Data moves through a maze of source systems, vendors, warehouses and downstream targets, and it is hard for teams to see who owns which part or how one record travels end to end. DataFlow lets teams draw those data flows as graphs, assign nodes and connections to owners, drill into sub-flows, and highlight a single named end-to-end path through the clutter.

![DataFlow showing the Derivatives Trade Lifecycle with the saved path highlighted](docs/demo.png)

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
| Cinematic "GPS" 3D view | 🚧 Stub: 2D storyboard preview + `TODO(gps-3d)` plan for Three.js/WebGL |
| Export as interactive standalone HTML (Jira embed / sharing) | 🚧 Stub: button + `/api/flows/<id>/export/html` placeholder with `TODO(export)` |

## Quickstart

Requirements: Python 3.10+. Docker is optional (only needed for PostgreSQL).

```bash
git clone https://github.com/<your-org>/dataflow.git
cd dataflow

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env             # optional
python app.py
```

Open <http://localhost:5000> and sign in with the demo account:

- **Email:** `demo@dataflow.dev`
- **Password:** `dataflow123`

On first run the database is created automatically and seeded with the **Derivatives Trade Lifecycle** example (Trade Ops → Trading System → Data Warehouse → Accounting System → BlackRock), plus branches (Bloomberg Market Data, Risk Engine, Compliance Archive, Client Portal), a saved path, and two sub-flows (Trading System, Data Warehouse) with assigned owners.

### Using PostgreSQL

```bash
docker compose up -d
export DATABASE_URL=postgresql://dataflow:dataflow@localhost:5432/dataflow
python app.py
```

If `DATABASE_URL` is not set, DataFlow uses a local SQLite file at `instance/dataflow.db`.

Re-seed the demo data at any time with `python seed.py --reset`.

### GitHub sign-in (optional)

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

## API overview

All `/api` routes (except the telemetry collector) require a signed-in session.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/register`, `/login`, `/logout` | Email/password auth (JSON or form) |
| GET | `/auth/github`, `/auth/github/callback` | GitHub OAuth |
| GET / POST | `/api/flows` | List / create flows (POST accepts `parent_flow_id` / `parent_node_id`) |
| GET / PATCH / DELETE | `/api/flows/<id>` | Read (nodes, edges, paths, sub-flows, breadcrumbs), update, delete. `?owner=` filters by owner |
| POST | `/api/flows/<id>/nodes`, `/api/flows/<id>/edges` | Create node / connection |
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
│   ├── seed.py             # demo user + derivatives trade flow example
│   ├── telemetry.py        # anonymous opt-in telemetry
│   ├── templates/          # login, register, main app
│   └── static/{css,js}/    # styles and the SVG graph front-end
├── tests/                  # pytest suite
├── docs/demo.png           # screenshot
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
