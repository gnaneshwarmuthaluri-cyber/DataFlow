"""Seed the demo user and the derivatives trade flow example.

Usage: python seed.py [--reset]
  --reset  delete all flows owned by the demo user and re-create the example.
"""
import sys

from dataflow import create_app
from dataflow.extensions import db
from dataflow.models import Flow
from dataflow.seed import DEMO_EMAIL, DEMO_PASSWORD, get_or_create_demo_user, seed_demo_flow


def main():
    app = create_app({"AUTO_SEED": False})
    with app.app_context():
        user = get_or_create_demo_user()
        if "--reset" in sys.argv:
            for flow in Flow.query.filter_by(owner_id=user.id, parent_flow_id=None).all():
                db.session.delete(flow)
            db.session.commit()
        flow = seed_demo_flow(user)
        print("Seeded demo flow." if flow else "Demo user already has flows; nothing to do (use --reset).")
        print(f"Demo login: {DEMO_EMAIL} / {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
