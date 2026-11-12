"""Admin CLI.

uv run python -m src.cli create-superadmin --email E --fname F --lname L
    Password from $SUPERADMIN_PASSWORD, else prompted.
uv run python -m src.cli seed-demo
    Idempotent demo data (refused in production). Every demo user's password is
    demo-password-1.
"""

import argparse
import getpass
import os
import sys
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import func, select

from src.auth.models import Role, User
from src.auth.schemas import Register
from src.auth.security import hash_password
from src.config import settings
from src.database import SessionLocal
from src.products.models import Product, Vendor

DEMO_PASSWORD = "demo-password-1"
DEMO_USERS = [
    ("superadmin@example.org", "Sam", "Rivera", "Superadmin"),
    ("admin@example.org", "Alex", "Morgan", "Admin"),
    ("user1@example.org", "Jordan", "Lee", "General User"),
    ("user2@example.org", "Priya", "Shah", "General User"),
    ("user3@example.org", "Chris", "Okafor", "General User"),
]
DEMO_CATALOG = {
    "Staples": [
        ("A4 copy paper, 500 sheets", "6.15", "2.500", "STP-A4-500"),
        ("Ballpoint pens, blue, 12-pack", "4.99", "0.150", "STP-PEN-12"),
        ("Sticky notes 76x76mm, 12 pads", "8.49", "0.400", "STP-NOTE-12"),
        ("Lever arch files, 10-pack", "21.90", "4.000", "STP-LAF-10"),
    ],
    "Uline": [
        ("Shipping boxes 12x9x6, 25-pack", "34.00", "6.800", "ULN-S4123"),
        ("Packing tape, 6 rolls", "17.50", "1.200", "ULN-S423"),
        ("Bubble wrap roll 12in x 30ft", "12.75", "0.900", "ULN-S1764"),
    ],
    "Costco Business Center": [
        ("Ground coffee 1.13kg", "18.99", "1.130", "CBC-COF-113"),
        ("Bottled water, 40 x 500ml", "6.49", "20.000", "CBC-H2O-40"),
        ("Paper towels, 12 rolls", "22.99", "3.200", "CBC-PT-12"),
        ("Dish soap 2.66L", "9.99", "2.800", "CBC-DS-266"),
    ],
    "Amazon Business": [
        ("Disinfecting wipes, 3 x 75", "11.49", "1.500", None),
        ("AA batteries, 24-pack", "15.99", "0.600", None),
        ("USB-C charging cable 2m", "9.49", "0.080", None),
        ("Whiteboard markers, 8 colours", "7.99", "0.200", None),
    ],
}


def _role(db, name: str) -> Role:
    return db.scalar(select(Role).where(Role.name == name))


def _user_exists(db, email: str) -> bool:
    return db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None


def create_superadmin(email: str, fname: str, lname: str) -> None:
    password = os.environ.get("SUPERADMIN_PASSWORD") or getpass.getpass("Password: ")
    try:
        # Same rules as self-registration (length, not equal to email, field sizes).
        body = Register(email=email, password=password, fname=fname, lname=lname)
    except ValidationError as e:
        # Not str(e): that would echo the password back.
        sys.exit("; ".join(f"{err['loc'][0]}: {err['msg']}" for err in e.errors()))
    with SessionLocal() as db:
        email = body.email.lower()
        if _user_exists(db, email):
            sys.exit(f"A user with email {email} already exists.")
        db.add(
            User(
                email=email,
                fname=body.fname,
                lname=body.lname,
                hashed_password=hash_password(body.password),
                role=_role(db, "Superadmin"),
            )
        )
        db.commit()
    print(f"Created Superadmin {email}")


def seed_demo() -> None:
    if settings.is_prod:
        sys.exit("seed-demo refuses to run with APP_ENV=production.")
    with SessionLocal() as db:
        hashed = hash_password(DEMO_PASSWORD)
        for email, fname, lname, role in DEMO_USERS:
            if not _user_exists(db, email):
                db.add(
                    User(
                        email=email,
                        fname=fname,
                        lname=lname,
                        hashed_password=hashed,
                        role=_role(db, role),
                    )
                )
        for vendor_name, products in DEMO_CATALOG.items():
            vendor = db.scalar(select(Vendor).where(Vendor.name == vendor_name))
            if vendor is None:
                vendor = Vendor(name=vendor_name)
                db.add(vendor)
                db.flush()
            for name, price, weight, sku in products:
                exists = db.scalar(
                    select(Product.id).where(
                        Product.vendor_id == vendor.id, Product.name == name
                    )
                )
                if not exists:
                    db.add(
                        Product(
                            vendor_id=vendor.id,
                            name=name,
                            price=Decimal(price),
                            weight=Decimal(weight),
                            sku=sku,
                        )
                    )
        db.commit()
    print(f"Demo data ready. Users {', '.join(u[0] for u in DEMO_USERS)}")
    print(f"all have the password {DEMO_PASSWORD!r}.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sa = sub.add_parser("create-superadmin", help="create a Superadmin account")
    sa.add_argument("--email", required=True)
    sa.add_argument("--fname", required=True)
    sa.add_argument("--lname", required=True)
    sub.add_parser("seed-demo", help="load idempotent demo users and catalog")
    args = parser.parse_args(argv)
    if args.command == "create-superadmin":
        create_superadmin(args.email, args.fname, args.lname)
    else:
        seed_demo()


if __name__ == "__main__":
    main()
