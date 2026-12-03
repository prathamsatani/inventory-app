"""Admin CLI.

uv run python -m src.cli create-superadmin --email E --fname F --lname L [--phone P]
    Password from $SUPERADMIN_PASSWORD, else prompted. --phone (E.164) lets the
    Superadmin use the WhatsApp bot too.
uv run python -m src.cli maintenance
    Nightly: expire join requests pending 14 days (FR-ONB-10) and delete
    notifications older than 180 days.
uv run python -m src.cli seed-demo
    Idempotent demo data (refused in production). Every demo user's password is
    demo-password-1.
"""

import argparse
import getpass
import os
import sys
from datetime import timedelta
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from src.audit import service as audit
from src.auth.models import AccountStatus, Role, User
from src.auth.phone import normalize_phone
from src.auth.schemas import ConsoleCredentials
from src.auth.security import hash_password
from src.config import settings
from src.database import SessionLocal
from src.notifications.models import Notification
from src.products.models import Product, Vendor

JOIN_REQUEST_TTL = timedelta(days=14)
NOTIFICATION_RETENTION = timedelta(days=180)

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


def create_superadmin(
    email: str, fname: str, lname: str, phone: str | None = None
) -> None:
    if not (1 <= len(fname) <= 50 and 1 <= len(lname) <= 50):
        sys.exit("fname and lname must be 1-50 characters.")
    try:
        phone = normalize_phone(phone) if phone else None
    except ValueError as e:
        sys.exit(f"phone: {e}")
    password = os.environ.get("SUPERADMIN_PASSWORD") or getpass.getpass("Password: ")
    try:
        # Same rules as console setup (length, not equal to email).
        body = ConsoleCredentials(email=email, password=password)
    except ValidationError as e:
        # Not str(e): that would echo the password back.
        sys.exit("; ".join(f"{err['loc'][0]}: {err['msg']}" for err in e.errors()))
    with SessionLocal() as db:
        email = body.email.lower()
        if _user_exists(db, email):
            sys.exit(f"A user with email {email} already exists.")
        if phone and db.scalar(select(User.id).where(User.phone_number == phone)):
            sys.exit(f"A user with phone {phone} already exists.")
        db.add(
            User(
                email=email,
                phone_number=phone,
                fname=fname,
                lname=lname,
                hashed_password=hash_password(body.password),
                role=_role(db, "Superadmin"),
            )
        )
        db.commit()
    print(f"Created Superadmin {email}" + (f" ({phone})" if phone else ""))


def run_maintenance(db: Session) -> tuple[int, int]:
    """Returns (expired join requests, deleted notifications). Caller commits."""
    cutoff = func.now() - JOIN_REQUEST_TTL
    stale = list(
        db.scalars(
            select(User)
            .where(User.status == AccountStatus.pending, User.created_at < cutoff)
            .with_for_update(skip_locked=True)  # an Admin may be deciding right now
        )
    )
    for user in stale:
        audit.log(
            db,
            None,
            "member.join_expired",
            "user",
            user.id,
            before={
                "phone_number": user.phone_number,
                "fname": user.fname,
                "lname": user.lname,
            },
        )
        db.execute(delete(Notification).where(Notification.user_id == user.id))
        db.delete(user)
    deleted = db.execute(
        delete(Notification).where(
            Notification.created_at < func.now() - NOTIFICATION_RETENTION
        )
    ).rowcount
    return len(stale), deleted


def maintenance() -> None:
    with SessionLocal() as db:
        expired, deleted = run_maintenance(db)
        db.commit()
    print(f"Expired {expired} join request(s); deleted {deleted} old notification(s).")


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
    sa.add_argument("--phone", help="WhatsApp number in E.164 form, e.g. +15551234567")
    sub.add_parser("maintenance", help="nightly clean-up (run from cron)")
    sub.add_parser("seed-demo", help="load idempotent demo users and catalog")
    args = parser.parse_args(argv)
    if args.command == "create-superadmin":
        create_superadmin(args.email, args.fname, args.lname, args.phone)
    elif args.command == "maintenance":
        maintenance()
    else:
        seed_demo()


if __name__ == "__main__":
    main()
