"""Admin CLI.

uv run python -m src.cli init
    Create the tables (DynamoDB Local only; on AWS they come from template.yaml)
    and seed roles and permissions. Idempotent.
uv run python -m src.cli create-superadmin --email E --fname F --lname L [--phone P]
    Password from $SUPERADMIN_PASSWORD, else prompted twice. --phone (E.164) lets
    the Superadmin use the WhatsApp bot too.
uv run python -m src.cli set-password --email E
    Reset a console user's password (same sources as above) and sign out all of
    their sessions.
uv run python -m src.cli maintenance
    Nightly: expire join requests pending 14 days (FR-ONB-10). Notifications older
    than 180 days are removed by DynamoDB TTL. On AWS: maintenance_handler.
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

from botocore.exceptions import ClientError
from pydantic import ValidationError

from src.audit import service as audit
from src.auth.models import AccountStatus, User
from src.auth.permissions import role_by_name, seed_rbac
from src.auth.phone import normalize_phone
from src.auth.schemas import ConsoleCredentials
from src.auth.security import hash_password
from src.config import settings
from src.db import Conflict, Session, create_tables, now
from src.notifications.models import Notification
from src.products.models import Product, Vendor

JOIN_REQUEST_TTL = timedelta(days=14)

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


def _user_exists(db, email: str) -> bool:
    return any(u.email and u.email.lower() == email for u in db.all(User))


def init() -> None:
    # On AWS the tables come from template.yaml; only DynamoDB Local needs them made.
    if os.environ.get("DYNAMODB_ENDPOINT"):
        try:
            create_tables()
            print("Created tables.")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceInUseException":
                raise
    seed_rbac(Session())
    print("Roles and permissions ready.")


def _read_credentials(email: str) -> ConsoleCredentials:
    """$SUPERADMIN_PASSWORD, else prompt twice; validated like console setup."""
    password = os.environ.get("SUPERADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Confirm password: ") != password:
            sys.exit("Passwords do not match.")
    try:
        # Same rules as console setup (length, not equal to email).
        return ConsoleCredentials(email=email, password=password)
    except ValidationError as e:
        # Not str(e): that would echo the password back.
        sys.exit("; ".join(f"{err['loc'][0]}: {err['msg']}" for err in e.errors()))


def set_password(email: str) -> None:
    db = Session()
    email = email.strip().lower()
    user = next((u for u in db.all(User) if u.email and u.email.lower() == email), None)
    if user is None:
        sys.exit(f"No user with email {email}.")
    body = _read_credentials(email)
    user.hashed_password = hash_password(body.password)
    user.token_version += 1  # signs out every existing session
    audit.log(db, None, "user.password_reset_cli", "user", user.id)
    db.commit()
    print(f"Password updated for {email}.")


def create_superadmin(
    email: str, fname: str, lname: str, phone: str | None = None
) -> None:
    if not (1 <= len(fname) <= 50 and 1 <= len(lname) <= 50):
        sys.exit("fname and lname must be 1-50 characters.")
    try:
        phone = normalize_phone(phone) if phone else None
    except ValueError as e:
        sys.exit(f"phone: {e}")
    body = _read_credentials(email)
    db = Session()
    email = body.email.lower()
    if _user_exists(db, email):
        sys.exit(f"A user with email {email} already exists.")
    if phone and any(u.phone_number == phone for u in db.all(User)):
        sys.exit(f"A user with phone {phone} already exists.")
    db.add(
        User(
            email=email,
            phone_number=phone,
            fname=fname,
            lname=lname,
            hashed_password=hash_password(body.password),
            role_id=role_by_name(db, "Superadmin").id,
        )
    )
    db.commit()
    print(f"Created Superadmin {email}" + (f" ({phone})" if phone else ""))


def run_maintenance(db: Session) -> int:
    """Expire join requests pending 14 days; returns how many. Each one commits on
    its own; one an Admin decides at the same moment fails on _v and is skipped."""
    cutoff = now() - JOIN_REQUEST_TTL
    expired = 0
    for user in [
        u
        for u in db.all(User)
        if u.status == AccountStatus.pending and u.created_at < cutoff
    ]:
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
        for n in db.all(Notification, user.id):
            db.delete(n)
        db.delete(user)
        try:
            db.commit()
            expired += 1
        except Conflict:
            db.rollback()
    return expired


def maintenance() -> None:
    print(f"Expired {run_maintenance(Session())} join request(s).")


def maintenance_handler(event, context) -> dict:
    """Lambda entry point for the daily EventBridge schedule."""
    return {"expired": run_maintenance(Session())}


def seed_demo() -> None:
    if settings.is_prod:
        sys.exit("seed-demo refuses to run with APP_ENV=production.")
    db = Session()
    hashed = hash_password(DEMO_PASSWORD)
    for email, fname, lname, role in DEMO_USERS:
        if not _user_exists(db, email):
            db.add(
                User(
                    email=email,
                    fname=fname,
                    lname=lname,
                    hashed_password=hashed,
                    role_id=role_by_name(db, role).id,
                )
            )
    db.commit()
    by_email = {u.email: u for u in db.all(User) if u.email}
    admin, superadmin = (
        by_email["admin@example.org"],
        by_email["superadmin@example.org"],
    )
    vendors = {v.name: v for v in db.all(Vendor)}
    products = {(p.vendor_id, p.name) for p in db.all(Product)}
    for vendor_name, items in DEMO_CATALOG.items():
        # Two cart owners (v0.3): office supplies for the Admin, the rest for the
        # Superadmin, so local testing shows two carts.
        owner = admin if vendor_name in ("Staples", "Uline") else superadmin
        vendor = vendors.get(vendor_name) or db.add(
            Vendor(name=vendor_name, owner_id=owner.id)
        )
        for name, price, weight, sku in items:
            if (vendor.id, name) not in products:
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
    sp = sub.add_parser("set-password", help="reset a console user's password")
    sp.add_argument("--email", required=True)
    sub.add_parser("init", help="create local tables and seed roles")
    sub.add_parser("maintenance", help="nightly clean-up")
    sub.add_parser("seed-demo", help="load idempotent demo users and catalog")
    args = parser.parse_args(argv)
    if args.command == "init":
        init()
    elif args.command == "create-superadmin":
        create_superadmin(args.email, args.fname, args.lname, args.phone)
    elif args.command == "set-password":
        set_password(args.email)
    elif args.command == "maintenance":
        maintenance()
    else:
        seed_demo()


if __name__ == "__main__":
    main()
