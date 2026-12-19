"""Seed data: demo user and the Investments DataFlow example."""
from .extensions import db
from .models import Edge, Flow, Folder, Node, Path, User

DEMO_EMAIL = "demo@dataflow.dev"
DEMO_PASSWORD = "dataflow123"


def get_or_create_demo_user():
    user = User.query.filter_by(email=DEMO_EMAIL).first()
    if user is None:
        user = User(email=DEMO_EMAIL, name="Demo User")
        user.set_password(DEMO_PASSWORD)
        db.session.add(user)
        db.session.commit()
    return user


def _node(flow, name, system_type, x, y, owner="", narration="", description="", swimlane=""):
    n = Node(flow_id=flow.id, name=name, system_type=system_type, x=x, y=y,
             owner=owner, narration=narration, description=description, swimlane=swimlane)
    db.session.add(n)
    db.session.flush()
    return n


def _edge(flow, src, dst, name="", owner=""):
    e = Edge(flow_id=flow.id, source_id=src.id, target_id=dst.id, name=name, owner=owner)
    db.session.add(e)
    db.session.flush()
    return e


def seed_demo_flow(user):
    """Create the 'Investments DataFlow' flow if the user has no flows."""
    if Flow.query.filter_by(owner_id=user.id).first() is not None:
        return None

    main = Flow(
        name="Investments DataFlow",
        description="How an investment order moves from booking to custodian settlement.",
        owner_id=user.id,
    )
    db.session.add(main)
    db.session.flush()

    order_ops = _node(main, "Portfolio Ops", "source", 60, 250, owner="Asha (Portfolio Ops)",
                      narration="Investment order is getting booked",
                      description="Portfolio operations team books the investment order.", swimlane="Front Office")
    trading = _node(main, "Order Management", "vendor", 320, 250, owner="Marco (Order Mgmt)",
                    narration="Order is captured in order management",
                    description="Vendor order management platform that records orders.", swimlane="Front Office")
    warehouse = _node(main, "Investments Warehouse", "warehouse", 580, 250, owner="Lena (Data Eng)",
                      narration="Investment data lands in the warehouse",
                      description="Central store for end-of-day order data.", swimlane="Data Platform")
    accounting = _node(main, "Fund Accounting", "downstream", 840, 250, owner="Priya (Accounting)",
                       narration="Fund accounting books the order",
                       description="General ledger and accounting entries.", swimlane="Finance & Risk")
    custodian = _node(main, "Custodian Bank", "downstream", 1100, 250, owner="Client Ops",
                      narration="Now entering Custodian Bank",
                      description="Custodian platform receiving the booked position.", swimlane="External / Client")

    market_feed = _node(main, "Market Data Feed", "source", 60, 60, owner="Market Data Team",
                      narration="Market prices are published",
                      description="Reference and pricing data feed.", swimlane="Data Platform")
    risk = _node(main, "Risk Analytics", "downstream", 580, 450, owner="Ravi (Risk)",
                 narration="Risk exposures are recalculated",
                 description="Calculates exposure, greeks and limits.", swimlane="Finance & Risk")
    compliance = _node(main, "Compliance Archive", "downstream", 840, 450, owner="Compliance",
                       narration="Records are archived for compliance",
                       description="Immutable archive for regulatory retention.", swimlane="Finance & Risk")
    portal = _node(main, "Investor Portal", "downstream", 1100, 60, owner="Client Ops",
                   narration="Client views the position online",
                   description="Self-service portal for client reporting.", swimlane="External / Client")

    e1 = _edge(main, order_ops, trading, "Book order", owner="Asha (Portfolio Ops)")
    e2 = _edge(main, trading, warehouse, "Daily pull", owner="Lena (Data Eng)")
    e3 = _edge(main, warehouse, accounting, "Ledger feed", owner="Priya (Accounting)")
    e4 = _edge(main, accounting, custodian, "Account returned", owner="Client Ops")
    _edge(main, market_feed, trading, "Price feed", owner="Market Data Team")
    _edge(main, market_feed, risk, "Market data", owner="Market Data Team")
    _edge(main, trading, risk, "Positions", owner="Ravi (Risk)")
    _edge(main, warehouse, risk, "Risk snapshot", owner="Ravi (Risk)")
    _edge(main, warehouse, compliance, "Archive extract", owner="Compliance")
    _edge(main, accounting, compliance, "Journal archive", owner="Compliance")
    _edge(main, custodian, portal, "Account sync", owner="Client Ops")
    _edge(main, warehouse, portal, "Reporting feed", owner="Lena (Data Eng)")

    db.session.add(Path(
        flow_id=main.id,
        name="Order booking to custodian settlement",
        description="Portfolio ops books an order -> order management -> daily pull into warehouse "
                    "-> fund accounting -> account returned.",
        node_ids=[order_ops.id, trading.id, warehouse.id, accounting.id, custodian.id],
        edge_ids=[e1.id, e2.id, e3.id, e4.id],
    ))

    # Sub-flow: drilling into Order Management.
    sub = Flow(name="Order Management (internal)", owner_id=user.id,
               description="Internal steps inside the vendor order management system.",
               parent_flow_id=main.id, parent_node_id=trading.id)
    db.session.add(sub)
    db.session.flush()
    capture = _node(sub, "Order Capture", "source", 60, 160, owner="Marco (Order Mgmt)",
                    narration="Order is captured", swimlane="Front Office")
    validation = _node(sub, "Order Validation", "vendor", 300, 160, owner="Sofia (Order Support)",
                       narration="Order is validated", swimlane="Front Office")
    booking = _node(sub, "Booking Engine", "vendor", 540, 160, owner="Marco (Order Mgmt)",
                    narration="Order is booked", swimlane="Front Office")
    confirm = _node(sub, "Confirmations", "downstream", 780, 160, owner="Sofia (Order Support)",
                    narration="Confirmation is sent", swimlane="Front Office")
    limits = _node(sub, "Pre-order Limits", "source", 300, 340, owner="Ravi (Risk)",
                   narration="Limits are checked", swimlane="Finance & Risk")
    s1 = _edge(sub, capture, validation, "Submit", owner="Marco (Order Mgmt)")
    s2 = _edge(sub, validation, booking, "Validated order", owner="Sofia (Order Support)")
    s3 = _edge(sub, booking, confirm, "Booking confirmation", owner="Sofia (Order Support)")
    _edge(sub, limits, validation, "Limit check", owner="Ravi (Risk)")
    db.session.add(Path(flow_id=sub.id, name="Order to confirmation",
                        node_ids=[capture.id, validation.id, booking.id, confirm.id],
                        edge_ids=[s1.id, s2.id, s3.id]))

    # Sub-flow: drilling into the Investments Warehouse.
    wh = Flow(name="Investments Warehouse (internal)", owner_id=user.id,
              description="Ingestion layers inside the warehouse.",
              parent_flow_id=main.id, parent_node_id=warehouse.id)
    db.session.add(wh)
    db.session.flush()
    staging = _node(wh, "Staging Area", "source", 80, 180, owner="Lena (Data Eng)",
                    narration="Raw files land in staging", swimlane="Data Platform")
    curated = _node(wh, "Curated Layer", "warehouse", 340, 180, owner="Lena (Data Eng)",
                    narration="Data is cleaned and curated", swimlane="Data Platform")
    mart = _node(wh, "Accounting Data Mart", "downstream", 600, 180, owner="Priya (Accounting)",
                 narration="Mart is refreshed for accounting", swimlane="Finance & Risk")
    w1 = _edge(wh, staging, curated, "Cleanse", owner="Lena (Data Eng)")
    w2 = _edge(wh, curated, mart, "Aggregate", owner="Lena (Data Eng)")
    db.session.add(Path(flow_id=wh.id, name="Staging to mart",
                        node_ids=[staging.id, curated.id, mart.id], edge_ids=[w1.id, w2.id]))

    db.session.commit()
    return main


DEFAULT_FOLDER = "Investments Demo"


def seed_default_folder(user):
    """Put the demo Investments DataFlow into a default 'Investments Demo' folder."""
    folder = Folder.query.filter_by(owner_id=user.id, name=DEFAULT_FOLDER).first()
    demo = Flow.query.filter_by(owner_id=user.id, name="Investments DataFlow", parent_flow_id=None).first()
    if folder is None:
        if demo is None or demo.folder_id is not None:
            return None
        folder = Folder(name=DEFAULT_FOLDER, owner_id=user.id,
                        description="Sample workspace with the Investments DataFlow example.")
        db.session.add(folder)
        db.session.flush()
    if demo is not None and demo.folder_id is None:
        demo.folder_id = folder.id
    db.session.commit()
    return folder


def seed_all():
    user = get_or_create_demo_user()
    seed_demo_flow(user)
    seed_default_folder(user)
    return user
