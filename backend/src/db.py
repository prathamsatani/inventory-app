"""DynamoDB storage (replaces SQLAlchemy + Postgres).

A small unit of work that copies the parts of SQLAlchemy's Session the routers use:
`get`, `all`, `add`, `delete`, `commit`, plus an identity map, so loading the same
item twice in a request gives the same object.

Layout: one partition per entity type (`pk = "USER"`, `"CART#7"`, ...), `sk` = the
zero-padded integer id. Reads Query the whole partition and the routers filter, sort
and paginate in Python.
# ponytail: full-partition reads; add GSIs if a partition passes ~1 MB.

What replaces the Postgres guarantees:
- Row locks: every item carries `_v`. An update or delete is written on condition
  `_v = <the value we read>`; if someone else got in first, the commit raises
  `Conflict` (409). `lock(obj)` also bumps an item we only read, so two writers that
  both "lock" it can never both commit (used for RBAC invariants).
- Unique indexes: `Model.unique` builds marker items (`UNIQ#<name>#<value>`). They are
  written in the same transaction with attribute_not_exists, so a clash raises
  `UniqueViolation(name)`.
- The cart triggers: `Model.parent_ref` makes every write to a child (a cart line) touch
  its parent (the cart) on condition `status = open` (`GuardViolation`), and
  `Model.frozen_unless` refuses to change a parent once it has left that state.
"""

import dataclasses
import json
import os
import types
import typing
from builtins import id as builtins_id
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, ClassVar

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

APP_TABLE = os.environ.get("APP_TABLE", "inventory-app")
AUDIT_TABLE = os.environ.get("AUDIT_TABLE", "inventory-audit")
_TABLES = {"app": APP_TABLE, "audit": AUDIT_TABLE}
MAX_TRANSACTION = 100  # DynamoDB's TransactWriteItems limit

_ser, _de = TypeSerializer(), TypeDeserializer()
_client = None


def client():
    """One botocore client per process (clients are thread-safe). DYNAMODB_ENDPOINT
    points it at DynamoDB Local in development."""
    global _client
    if _client is None:
        _client = boto3.client(
            "dynamodb",
            endpoint_url=os.environ.get("DYNAMODB_ENDPOINT") or None,
            config=Config(retries={"mode": "standard"}),
        )
    return _client


def reset_client() -> None:
    """Tests: drop the cached client so the next call is created inside mock_aws."""
    global _client
    _client = None


def now() -> datetime:
    return datetime.now(UTC)


class Conflict(Exception):
    """Someone changed the item between our read and our write."""


class UniqueViolation(Exception):
    def __init__(self, constraint: str):
        super().__init__(constraint)
        self.constraint = constraint


class GuardViolation(Exception):
    """A write to a cart that is no longer open (the old SQLSTATE IA409)."""


# --- models -------------------------------------------------------------------------


def entity(cls):
    """@entity on every model: keyword-only dataclass compared by identity (the session
    tracks objects, not values)."""
    return dataclasses.dataclass(eq=False, kw_only=True)(cls)


class Model:
    """Base for the dataclass entities. Subclasses set:

    pk:            partition, e.g. "USER", or "CART#{}" filled from `pk_field`
    pk_field:      attribute that fills the {} in pk
    table:         "app" (default) or "audit"
    unique:        {constraint name: fn(obj) -> str | None}; None means "no marker"
    parent:        (Model class, attribute holding its id) touched on every write
    parent_ok:     {attribute: value} the parent must have (else GuardViolation)
    frozen_unless: {attribute: value} an update/delete needs on the stored item
    """

    pk: ClassVar[str]
    pk_field: ClassVar[str | None] = None
    table: ClassVar[str] = "app"
    unique: ClassVar[dict[str, Callable[[Any], str | None]]] = {}
    parent_ref: ClassVar[tuple[type, str] | None] = None
    parent_ok: ClassVar[dict[str, Any]] = {}
    frozen_unless: ClassVar[dict[str, Any]] = {}

    @classmethod
    def partition(cls, part: Any = None) -> str:
        return cls.pk.format(part) if "{}" in cls.pk else cls.pk

    @staticmethod
    def sort_key(id: int) -> str:
        return f"{id:012d}"

    def key(self) -> dict[str, str]:
        part = getattr(self, self.pk_field) if self.pk_field else None
        return {"pk": self.partition(part), "sk": self.sort_key(self.id)}

    def extra(self) -> dict[str, Any]:
        """Attributes stored next to the fields: GSI keys, TTL (`expires_at`)."""
        return {}


def _hints(cls) -> dict[str, Any]:
    cache = cls.__dict__.get("_hint_cache")
    if cache is None:
        hints = typing.get_type_hints(cls)
        cache = {f.name: hints[f.name] for f in dataclasses.fields(cls)}
        cls._hint_cache = cache
    return cache


def _base(tp):
    """int | None -> int"""
    if isinstance(tp, types.UnionType) or typing.get_origin(tp) is typing.Union:
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(args) != 1:
            return tp
        tp = args[0]
    return typing.get_origin(tp) or tp


def _to_dynamo(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict | list):
        # Floats are not allowed in DynamoDB; JSON round trip turns them into Decimal.
        return json.loads(json.dumps(value, default=str), parse_float=Decimal)
    return value


def _from_dynamo(value, tp):
    tp = _base(tp)
    if value is None:
        return None
    if tp is datetime:
        return datetime.fromisoformat(value)
    if tp is date:
        return date.fromisoformat(value)
    if isinstance(tp, type) and issubclass(tp, Enum):
        return tp(value)
    if tp is int:
        return int(value)
    if tp is bool:
        return bool(value)
    if tp in (dict, list):
        return _plain(value)
    return value


def _plain(value):
    """Decimals inside maps back to int where they are whole (JSON-like data)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal) and value == value.to_integral_value():
        return int(value)
    return value


def to_item(obj: Model) -> dict[str, Any]:
    item = {
        name: _to_dynamo(getattr(obj, name))
        for name in _hints(type(obj))
        if getattr(obj, name) is not None
    }
    item.update({k: v for k, v in obj.extra().items() if v is not None})
    item.update(obj.key())
    return item


def from_item(cls, item: dict[str, Any]):
    obj = cls(**{n: _from_dynamo(item.get(n), tp) for n, tp in _hints(cls).items()})
    obj._v = int(item.get("_v", 0))
    return obj


def _attrs(item: dict) -> dict:
    return {k: _ser.serialize(v) for k, v in item.items()}


def _unattrs(raw: dict) -> dict:
    return {k: _de.deserialize(v) for k, v in raw.items()}


# --- session ------------------------------------------------------------------------


def next_id(name: str, count: int = 1) -> int:
    """Atomic counter per entity type; keeps the API's integer ids. Returns the last
    of `count` reserved ids."""
    out = client().update_item(
        TableName=APP_TABLE,
        Key=_attrs({"pk": "COUNTER", "sk": name}),
        UpdateExpression="ADD n :c",
        ExpressionAttributeValues=_attrs({":c": count}),
        ReturnValues="UPDATED_NEW",
    )
    return int(_de.deserialize(out["Attributes"]["n"]))


class Session:
    def __init__(self):
        self._map: dict[tuple, Model] = {}  # (table, pk, sk) -> obj
        self._stored: dict[int, dict] = {}  # id(obj) -> item as last read/written
        self._reset()

    def _reset(self) -> None:
        self._fresh: set[int] = set()  # read or written since the last commit/rollback
        self._new: list[Model] = []
        self._deleted: list[Model] = []
        self._locks: list[Model] = []
        self._checks: list[Model] = []
        self._bumped: list = []

    def rollback(self) -> None:
        """Undo pending changes (a failed commit does this too). Like SQLAlchemy,
        every object stays in the identity map but is expired: the next get/all
        reads it again, in place."""
        for obj in self._new:
            self._map.pop((obj.table, *obj.key().values()), None)
        for obj in self._map.values():
            self._refresh(obj, self._stored[id(obj)])
        self._reset()

    def expire(self) -> None:
        """Re-read every object on its next get/all (pending changes are kept)."""
        self._fresh = set()

    # reads

    def _refresh(self, obj: Model, item: dict) -> None:
        fresh = from_item(type(obj), item)
        for name in _hints(type(obj)):
            setattr(obj, name, getattr(fresh, name))
        if "_v" in item:  # a read; a rollback restores fields only
            obj._v = fresh._v
        self._stored[id(obj)] = to_item(obj)

    def _adopt(self, cls, item: dict) -> Model:
        k = (cls.table, item["pk"], item["sk"])
        obj = self._map.get(k)
        if obj is None:
            obj = from_item(cls, item)
            obj._db = self  # lets models resolve relations (user.role)
            self._map[k] = obj
            self._stored[id(obj)] = to_item(obj)
        elif id(obj) not in self._fresh and to_item(obj) == self._stored.get(id(obj)):
            self._refresh(obj, item)  # expired and not changed in memory: reload
        self._fresh.add(id(obj))
        return obj

    def get(self, cls, id: int | None, part: Any = None):
        if id is None:
            return None
        k = (cls.table, cls.partition(part), cls.sort_key(id))
        obj = self._map.get(k)
        if obj is not None and (builtins_id(obj) in self._fresh or obj in self._new):
            return None if obj in self._deleted else obj
        out = client().get_item(
            TableName=_TABLES[cls.table],
            Key=_attrs({"pk": k[1], "sk": k[2]}),
            ConsistentRead=True,
        )
        if "Item" not in out:
            return None
        obj = self._adopt(cls, _unattrs(out["Item"]))
        return None if obj in self._deleted else obj

    def all(self, cls, part: Any = None, *, newest_first: bool = False) -> list:
        """Every item in the partition, in id order (strongly consistent)."""
        return self._query(
            cls,
            {
                "TableName": _TABLES[cls.table],
                "KeyConditionExpression": "pk = :pk",
                "ExpressionAttributeValues": _attrs({":pk": cls.partition(part)}),
                "ConsistentRead": True,
                "ScanIndexForward": not newest_first,
            },
        )

    def index(self, cls, index: str, attr: str, value: Any) -> list:
        """Items of a sparse GSI whose hash key `attr` equals `value` (eventually
        consistent: re-check with a conditional write before trusting it)."""
        items = self._query(
            cls,
            {
                "TableName": _TABLES[cls.table],
                "IndexName": index,
                "KeyConditionExpression": "#a = :v",
                "ExpressionAttributeNames": {"#a": attr},
                "ExpressionAttributeValues": _attrs({":v": value}),
            },
        )
        return items

    def _query(self, cls, args: dict) -> list:
        objs, start = [], None
        while True:
            out = client().query(
                **args, **({"ExclusiveStartKey": start} if start else {})
            )
            objs += [self._adopt(cls, _unattrs(i)) for i in out["Items"]]
            start = out.get("LastEvaluatedKey")
            if not start:
                break
        return [o for o in objs if o not in self._deleted]

    # writes

    def add(self, obj: Model) -> Model:
        if getattr(obj, "id", None) is None:
            obj.id = next_id(type(obj).__name__)
        obj._v = 0
        obj._db = self
        self._new.append(obj)
        self._fresh.add(id(obj))
        self._map[(obj.table, *obj.key().values())] = obj
        return obj

    def add_all(self, objs: Iterable[Model]) -> None:
        for o in objs:
            self.add(o)

    def delete(self, obj: Model) -> None:
        if obj in self._new:
            self._new.remove(obj)
            self._map.pop((obj.table, *obj.key().values()), None)
        else:
            self._deleted.append(obj)

    def lock(self, obj: Model) -> None:
        """Make the commit fail if `obj` changed since we read it, and change it, so
        any other transaction that locked it fails instead (no write skew)."""
        self._locks.append(obj)

    def check(self, obj: Model) -> None:
        """Make the commit fail (Conflict) if `obj` changed since we read it, without
        changing it: transactions that only check the same item do not conflict with
        each other, only with one that writes or locks it."""
        self._checks.append(obj)

    def is_new(self, obj: Model) -> bool:
        return obj in self._new

    def commit(self) -> None:
        ops, why = self._plan()
        if not ops:
            self._settle()
            return
        if len(ops) > MAX_TRANSACTION:
            self.rollback()
            raise RuntimeError(f"transaction too large ({len(ops)} writes)")
        try:
            client().transact_write_items(TransactItems=ops)
        except ClientError as e:
            self.rollback()
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            reasons = e.response.get("CancellationReasons") or []
            for reason, kind in zip(reasons, why, strict=False):
                if reason.get("Code") == "ConditionalCheckFailed":
                    if kind[0] == "unique":
                        raise UniqueViolation(kind[1]) from None
                    if kind[0] == "guard":
                        raise GuardViolation() from None
                    raise Conflict() from None
            raise Conflict() from None  # TransactionConflict: a concurrent write
        self._settle()

    def _plan(self) -> tuple[list[dict], list[tuple]]:
        ops: list[dict] = []
        why: list[tuple] = []  # what each op's condition protects, for errors
        touched: set[tuple] = set()  # objects that are written in this transaction
        children: list[Model] = []
        claimed: set[tuple] = set()  # unique markers written by this transaction

        def put(obj, item, cond, values, kind=("version",)):
            ops.append(
                {
                    "Put": {
                        "TableName": _TABLES[obj.table],
                        "Item": _attrs(item),
                        "ConditionExpression": cond,
                        **(
                            {"ExpressionAttributeValues": _attrs(values)}
                            if values
                            else {}
                        ),
                    }
                }
            )
            why.append(kind)

        def markers(obj, before: dict | None, after: dict | None):
            for name, fn in obj.unique.items():
                old = fn(_ns(type(obj), before)) if before else None
                new = fn(obj) if after else None
                if old == new:
                    continue
                if old is not None:
                    ops.append(
                        {
                            "Delete": {
                                "TableName": APP_TABLE,
                                "Key": _attrs({"pk": f"UNIQ#{name}#{old}", "sk": "-"}),
                            }
                        }
                    )
                    why.append(("marker",))
                if new is not None:
                    if (name, new) in claimed:  # two new rows in this transaction
                        self.rollback()
                        raise UniqueViolation(name)
                    claimed.add((name, new))
                    ops.append(
                        {
                            "Put": {
                                "TableName": APP_TABLE,
                                "Item": _attrs(
                                    {
                                        "pk": f"UNIQ#{name}#{new}",
                                        "sk": "-",
                                        "owner_pk": obj.key()["pk"],
                                        "owner_sk": obj.key()["sk"],
                                    }
                                ),
                                "ConditionExpression": "attribute_not_exists(pk)",
                            }
                        }
                    )
                    why.append(("unique", name))

        def frozen(obj, stored):
            for attr, val in obj.frozen_unless.items():
                if stored.get(attr) != _to_dynamo(val):
                    self.rollback()
                    raise GuardViolation()

        for obj in self._new:
            item = {**to_item(obj), "_v": 0}
            put(obj, item, "attribute_not_exists(pk)", None)
            markers(obj, None, item)
            touched.add(id(obj))
            children.append(obj)
        for obj in list(self._map.values()):
            if obj in self._new or obj in self._deleted:
                continue
            stored = self._stored[id(obj)]
            item = to_item(obj)
            if item == stored:
                continue
            if hasattr(obj, "updated_at"):  # SQLAlchemy's onupdate=now()
                obj.updated_at = now()
                item = to_item(obj)
            frozen(obj, stored)
            put(obj, {**item, "_v": obj._v + 1}, "#v = :v", {":v": obj._v})
            ops[-1]["Put"]["ExpressionAttributeNames"] = {"#v": "_v"}
            markers(obj, stored, item)
            touched.add(id(obj))
            children.append(obj)
        for obj in self._deleted:
            stored = self._stored[id(obj)]
            frozen(obj, stored)
            ops.append(
                {
                    "Delete": {
                        "TableName": _TABLES[obj.table],
                        "Key": _attrs(obj.key()),
                        "ConditionExpression": "#v = :v",
                        "ExpressionAttributeNames": {"#v": "_v"},
                        "ExpressionAttributeValues": _attrs({":v": obj._v}),
                    }
                }
            )
            why.append(("version",))
            markers(obj, stored, None)
            touched.add(id(obj))
            children.append(obj)

        # Parents: a child write needs its parent in the allowed state. A parent that
        # is itself written here is checked in Python against what was stored (its
        # own _v condition proves that is still current); otherwise it is touched.
        bumps: dict[tuple, tuple[type, Any, dict]] = {}
        for obj in children:
            if not obj.parent_ref:
                continue
            pcls, attr = obj.parent_ref
            pid = getattr(obj, attr)
            pobj = self._map.get((pcls.table, pcls.partition(), pcls.sort_key(pid)))
            if pobj is not None and id(pobj) in touched:
                if pobj in self._new:
                    continue
                stored = self._stored[id(pobj)]
                if any(
                    stored.get(a) != _to_dynamo(v) for a, v in obj.parent_ok.items()
                ):
                    self.rollback()
                    raise GuardViolation()
                continue
            bumps[(pcls, pid)] = (pcls, pid, obj.parent_ok)
        for pcls, pid, ok in bumps.values():
            names = {"#v": "_v", **{f"#g{i}": a for i, a in enumerate(ok)}}
            values = {
                ":one": 1,
                **{f":g{i}": _to_dynamo(v) for i, v in enumerate(ok.values())},
            }
            cond = (
                " AND ".join(f"#g{i} = :g{i}" for i in range(len(ok)))
                or "attribute_exists(pk)"
            )
            ops.append(
                {
                    "Update": {
                        "TableName": _TABLES[pcls.table],
                        "Key": _attrs(
                            {"pk": pcls.partition(), "sk": pcls.sort_key(pid)}
                        ),
                        "UpdateExpression": "ADD #v :one",
                        "ConditionExpression": cond,
                        "ExpressionAttributeNames": names,
                        "ExpressionAttributeValues": _attrs(values),
                    }
                }
            )
            why.append(("guard",))
        for obj in self._locks:
            if id(obj) in touched:
                continue  # already written on condition _v = read value
            ops.append(
                {
                    "Update": {
                        "TableName": _TABLES[obj.table],
                        "Key": _attrs(obj.key()),
                        "UpdateExpression": "ADD #v :one",
                        "ConditionExpression": "#v = :v",
                        "ExpressionAttributeNames": {"#v": "_v"},
                        "ExpressionAttributeValues": _attrs({":one": 1, ":v": obj._v}),
                    }
                }
            )
            why.append(("version",))
        locked = {id(o) for o in self._locks}
        bumped = {
            (pcls.table, pcls.partition(), pcls.sort_key(pid)) for pcls, pid in bumps
        }
        for obj in self._checks:
            if (
                id(obj) in touched
                or id(obj) in locked
                or obj in self._new
                or (obj.table, *obj.key().values()) in bumped
            ):
                continue  # already conditioned on its _v (or new) in this transaction
            ops.append(
                {
                    "ConditionCheck": {
                        "TableName": _TABLES[obj.table],
                        "Key": _attrs(obj.key()),
                        "ConditionExpression": "#v = :v",
                        "ExpressionAttributeNames": {"#v": "_v"},
                        "ExpressionAttributeValues": _attrs({":v": obj._v}),
                    }
                }
            )
            why.append(("version",))
        self._bumped = [k for k in bumps] + [
            obj for obj in self._locks if id(obj) not in touched
        ]
        return ops, why

    def _settle(self) -> None:
        """After a successful commit: what we wrote is now what is stored."""
        for obj in self._deleted:
            self._map.pop((obj.table, *obj.key().values()), None)
            self._stored.pop(id(obj), None)
        for obj in self._map.values():
            item = to_item(obj)
            if obj in self._new:
                obj._v = 0
            elif item != self._stored[id(obj)]:
                obj._v += 1
            self._stored[id(obj)] = item
        for b in getattr(self, "_bumped", []):
            if isinstance(b, Model):
                b._v += 1
            else:
                pcls, pid = b
                p = self._map.get((pcls.table, pcls.partition(), pcls.sort_key(pid)))
                if p is not None:
                    p._v += 1
        self._new, self._deleted, self._locks, self._bumped = [], [], [], []
        self._checks = []
        self._fresh = set()  # expire on commit, as SQLAlchemy does


def _ns(cls, item: dict):
    """The stored version of an object, for computing its old unique markers."""
    return from_item(cls, item)


# --- tables -------------------------------------------------------------------------


def create_tables() -> None:
    """Tests and DynamoDB Local. Production tables come from template.yaml, which must
    declare the same keys and indexes."""
    c = client()
    s = {"AttributeType": "S"}
    c.create_table(
        TableName=APP_TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": n, **s}
            for n in ("pk", "sk", "outbox_pk", "wa_message_id")
        ],
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "outbox",
                "KeySchema": [
                    {"AttributeName": "outbox_pk", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "by_wa_id",
                "KeySchema": [{"AttributeName": "wa_message_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    )
    c.create_table(
        TableName=AUDIT_TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": n, **s} for n in ("pk", "sk")],
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
    )


def ping() -> None:
    client().describe_table(TableName=APP_TABLE)
