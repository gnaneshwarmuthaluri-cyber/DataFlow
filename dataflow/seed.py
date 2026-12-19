"""Seed data: demo user and the derivatives trade flow example."""
from .extensions import db
from .models import Edge, Flow, Node, Path, User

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


def _node(flow, name, system_type, x, y, owner="", narration="", description=""):
    n = Node(flow_id=flow.id, name=name, system_type=system_type, x=x, y=y,
             owner=owner, narration=narration, description=description)
    db.session.add(n)
    db.session.flush()
    return n


def _edge(flow, src, dst, name="", owner=""):
    e = Edge(flow_id=flow.id, source_id=src.id, target_id=dst.id, name=name, owner=owner)
    db.session.add(e)
    db.session.flush()
    return e


def seed_demo_flow(user):
    """Create the 'Derivatives Trade Lifecycle' flow if the user has no flows."""
    if Flow.query.filter_by(owner_id=user.id).first() is not None:
        return None

    main = Flow(
        name="Derivatives Trade Lifecycle",
        description="How a derivatives trade moves from booking to the client account.",
        owner_id=user.id,
    )
    db.session.add(main)
    db.session.flush()

    trade_ops = _node(main, "Trade Ops", "source", 60, 250, owner="Asha (Trade Ops)",
                      narration="Trade is getting booked",
                      description="Trade operations team books the derivatives trade.")
    trading = _node(main, "Trading System", "vendor", 320, 250, owner="Marco (Trading Tech)",
                    narration="Trade is captured in the trading system",
                    description="Vendor trading platform that records executions.")
    warehouse = _node(main, "Data Warehouse", "warehouse", 580, 250, owner="Lena (Data Eng)",
                      narration="Trade data lands in the warehouse",
                      description="Central store for end-of-day trade data.")
    accounting = _node(main, "Accounting System", "downstream", 840, 250, owner="Priya (Accounting)",
                       narration="Accounting books the trade",
                       description="General ledger and accounting entries.")
    blackrock = _node(main, "BlackRock", "downstream", 1100, 250, owner="Client Ops",
                      narration="Now entering BlackRock",
                      description="Client account platform receiving the booked position.")

    bloomberg = _node(main, "Bloomberg Market Data", "source", 60, 60, owner="Market Data Team",
                      narration="Market prices are published",
                      description="Reference and pricing data feed.")
    risk = _node(main, "Risk Engine", "downstream", 580, 450, owner="Ravi (Risk)",
                 narration="Risk exposures are recalculated",
                 description="Calculates exposure, greeks and limits.")
    compliance = _node(main, "Compliance Archive", "downstream", 840, 450, owner="Compliance",
                       narration="Records are archived for compliance",
                       description="Immutable archive for regulatory retention.")
    portal = _node(main, "Client Portal", "downstream", 1100, 60, owner="Client Ops",
                   narration="Client views the position online",
                   description="Self-service portal for client reporting.")

    e1 = _edge(main, trade_ops, trading, "Book trade", owner="Asha (Trade Ops)")
    e2 = _edge(main, trading, warehouse, "Daily pull", owner="Lena (Data Eng)")
    e3 = _edge(main, warehouse, accounting, "Ledger feed", owner="Priya (Accounting)")
    e4 = _edge(main, accounting, blackrock, "Account returned", owner="Client Ops")
    _edge(main, bloomberg, trading, "Price feed", owner="Market Data Team")
    _edge(main, bloomberg, risk, "Market data", owner="Market Data Team")
    _edge(main, trading, risk, "Positions", owner="Ravi (Risk)")
    _edge(main, warehouse, risk, "Risk snapshot", owner="Ravi (Risk)")
    _edge(main, warehouse, compliance, "Archive extract", owner="Compliance")
    _edge(main, accounting, compliance, "Journal archive", owner="Compliance")
    _edge(main, blackrock, portal, "Account sync", owner="Client Ops")
    _edge(main, warehouse, portal, "Reporting feed", owner="Lena (Data Eng)")

    db.session.add(Path(
        flow_id=main.id,
        name="Trade booking to client account",
        description="Trade ops books a trade -> trading system -> daily pull into warehouse "
                    "-> accounting system -> account returned.",
        node_ids=[trade_ops.id, trading.id, warehouse.id, accounting.id, blackrock.id],
        edge_ids=[e1.id, e2.id, e3.id, e4.id],
    ))

    # Sub-flow: drilling into the Trading System.
    sub = Flow(name="Trading System (internal)", owner_id=user.id,
               description="Internal steps inside the vendor trading system.",
               parent_flow_id=main.id, parent_node_id=trading.id)
    db.session.add(sub)
    db.session.flush()
    capture = _node(sub, "Order Capture", "source", 60, 160, owner="Marco (Trading Tech)",
                    narration="Order is captured")
    validation = _node(sub, "Trade Validation", "vendor", 300, 160, owner="Sofia (Trade Support)",
                       narration="Trade is validated")
    booking = _node(sub, "Booking Engine", "vendor", 540, 160, owner="Marco (Trading Tech)",
                    narration="Trade is booked")
    confirm = _node(sub, "Confirmations", "downstream", 780, 160, owner="Sofia (Trade Support)",
                    narration="Confirmation is sent")
    limits = _node(sub, "Pre-trade Limits", "source", 300, 340, owner="Ravi (Risk)",
                   narration="Limits are checked")
    s1 = _edge(sub, capture, validation, "Submit", owner="Marco (Trading Tech)")
    s2 = _edge(sub, validation, booking, "Validated trade", owner="Sofia (Trade Support)")
    s3 = _edge(sub, booking, confirm, "Booking confirmation", owner="Sofia (Trade Support)")
    _edge(sub, limits, validation, "Limit check", owner="Ravi (Risk)")
    db.session.add(Path(flow_id=sub.id, name="Order to confirmation",
                        node_ids=[capture.id, validation.id, booking.id, confirm.id],
                        edge_ids=[s1.id, s2.id, s3.id]))

    # Sub-flow: drilling into the Data Warehouse.
    wh = Flow(name="Data Warehouse (internal)", owner_id=user.id,
              description="Ingestion layers inside the warehouse.",
              parent_flow_id=main.id, parent_node_id=warehouse.id)
    db.session.add(wh)
    db.session.flush()
    staging = _node(wh, "Staging Area", "source", 80, 180, owner="Lena (Data Eng)",
                    narration="Raw files land in staging")
    curated = _node(wh, "Curated Layer", "warehouse", 340, 180, owner="Lena (Data Eng)",
                    narration="Data is cleaned and curated")
    mart = _node(wh, "Accounting Data Mart", "downstream", 600, 180, owner="Priya (Accounting)",
                 narration="Mart is refreshed for accounting")
    w1 = _edge(wh, staging, curated, "Cleanse", owner="Lena (Data Eng)")
    w2 = _edge(wh, curated, mart, "Aggregate", owner="Lena (Data Eng)")
    db.session.add(Path(flow_id=wh.id, name="Staging to mart",
                        node_ids=[staging.id, curated.id, mart.id], edge_ids=[w1.id, w2.id]))

    db.session.commit()
    return main


def seed_all():
    user = get_or_create_demo_user()
    seed_demo_flow(user)
    return user
