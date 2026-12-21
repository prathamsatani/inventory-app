"""The bot's own DynamoDB table (design 7.11; replaces schema bot). Only the bot's
IAM role can reach it.

Items (`pk`, no sort key), timestamps as unix seconds:
- INBOUND#<wa id>  every message Meta delivered; a conditional put de-duplicates
                   redeliveries (FR-BOT-14). TTL 7 days.
- CONTACT#<phone>  last_inbound_at (the 24-hour window) and the rate-limit counter.
- ONBOARD#<phone>  sign-up state for an unknown number (design 7.3). TTL 24 h after
                   the last change; the code also treats an idle row as gone.
- CONV#<phone>     the current agent conversation (7.9). TTL 30 days.
- ACTION#<phone>   the change waiting for Confirm (7.6). TTL = its expiry.
- QUOTA#<key>      free-tier request counters per model and minute / day (7.12).

No locks: SQS FIFO hands one phone's messages to one invocation at a time.
"""

import json
import os
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

INBOUND_TTL = 7 * 86400
CONVERSATION_TTL = 30 * 86400  # design 7.9: deleted 30 days after the last message
ONBOARDING_IDLE = 24 * 3600


@dataclass
class Onboarding:
    phone: str
    step: str
    fname: str | None = None
    lname: str | None = None
    profile_name: str | None = None
    updated_at: int = 0


def _plain(value):
    """DynamoDB returns numbers as Decimal; the payloads are plain JSON."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _dynamo(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_dynamo(v) for v in value]
    return value


def _conditional(e: ClientError) -> bool:
    return e.response["Error"]["Code"] == "ConditionalCheckFailedException"


class Store:
    def __init__(self, table: str | None = None, endpoint: str | None = None):
        self.name = table or os.environ.get("BOT_TABLE", "inventory-bot")
        self.table = boto3.resource(
            "dynamodb",
            endpoint_url=endpoint or os.environ.get("DYNAMODB_ENDPOINT") or None,
        ).Table(self.name)

    # inbound

    def save_inbound(self, message: dict[str, Any]) -> bool:
        """False when Meta already delivered this message (redelivery)."""
        now = int(time.time())
        try:
            self.table.put_item(
                Item=_dynamo(
                    {
                        "pk": f"INBOUND#{message['wa_message_id']}",
                        **message,
                        "received_at": now,
                        "expires_at": now + INBOUND_TTL,
                    }
                ),
                ConditionExpression="attribute_not_exists(pk)",
            )
            return True
        except ClientError as e:
            if _conditional(e):
                return False
            raise

    def forget_inbound(self, wa_message_id: str) -> None:
        """Undo save_inbound when the message could not be queued."""
        self.table.delete_item(Key={"pk": f"INBOUND#{wa_message_id}"})

    def inbound(self, wa_message_id: str) -> dict | None:
        item = self.table.get_item(Key={"pk": f"INBOUND#{wa_message_id}"}).get("Item")
        return _plain(item) if item else None

    # contacts

    def touch_contact(self, phone: str, at: int) -> None:
        """last_inbound_at = max(stored, at): a late redelivery never moves it back."""
        try:
            self.table.update_item(
                Key={"pk": f"CONTACT#{phone}"},
                UpdateExpression="SET last_inbound_at = :at",
                ConditionExpression="attribute_not_exists(last_inbound_at) "
                "OR last_inbound_at < :at",
                ExpressionAttributeValues={":at": at},
            )
        except ClientError as e:
            if not _conditional(e):
                raise

    def contact(self, phone: str) -> dict | None:
        item = self.table.get_item(
            Key={"pk": f"CONTACT#{phone}"}, ConsistentRead=True
        ).get("Item")
        return _plain(item) if item else None

    def save_rate(self, phone: str, window_start: int, count: int) -> None:
        self.table.update_item(
            Key={"pk": f"CONTACT#{phone}"},
            UpdateExpression="SET rate_window_start = :s, rate_count = :c",
            ExpressionAttributeValues={":s": window_start, ":c": count},
        )

    # onboarding

    def onboarding(self, phone: str) -> Onboarding | None:
        item = self.table.get_item(
            Key={"pk": f"ONBOARD#{phone}"}, ConsistentRead=True
        ).get("Item")
        if not item:
            return None
        item = _plain(item)
        return Onboarding(
            **{k: item.get(k) for k in Onboarding.__dataclass_fields__ if k in item}
        )

    def save_onboarding(self, row: Onboarding) -> None:
        row.updated_at = int(time.time())
        self.table.put_item(
            Item={
                "pk": f"ONBOARD#{row.phone}",
                **{k: v for k, v in asdict(row).items() if v is not None},
                "expires_at": row.updated_at + ONBOARDING_IDLE,
            }
        )

    def delete_onboarding(self, phone: str) -> None:
        self.table.delete_item(Key={"pk": f"ONBOARD#{phone}"})

    # agent (design 7.4-7.12)

    def conversation(self, phone: str) -> dict | None:
        """The current conversation, a JSON document (Gemini contents, names, ...)."""
        item = self.table.get_item(
            Key={"pk": f"CONV#{phone}"}, ConsistentRead=True
        ).get("Item")
        return json.loads(item["doc"]) if item else None

    def save_conversation(self, phone: str, doc: dict) -> None:
        self.table.put_item(
            Item={
                "pk": f"CONV#{phone}",
                "doc": json.dumps(doc, separators=(",", ":")),
                "expires_at": int(time.time()) + CONVERSATION_TTL,
            }
        )

    def delete_conversation(self, phone: str) -> None:
        self.table.delete_item(Key={"pk": f"CONV#{phone}"})

    def save_action(self, phone: str, action: dict) -> None:
        """At most one waiting action per phone: a new one replaces the old."""
        self.table.put_item(
            Item={
                "pk": f"ACTION#{phone}",
                "doc": json.dumps(action),
                "id": action["id"],
                "state": "waiting",
                "expires_at": action["expires_at"],
            }
        )

    def action(self, phone: str) -> dict | None:
        """The waiting, unexpired action, if any."""
        item = self.table.get_item(
            Key={"pk": f"ACTION#{phone}"}, ConsistentRead=True
        ).get("Item")
        if not item or item["state"] != "waiting" or item["expires_at"] < time.time():
            return None
        return json.loads(item["doc"])

    def decide_action(self, phone: str, action_id: str, state: str) -> dict | None:
        """waiting -> confirmed | cancelled, once: a double tap gets None the second
        time, as does an expired or replaced action."""
        try:
            item = self.table.update_item(
                Key={"pk": f"ACTION#{phone}"},
                UpdateExpression="SET #s = :new",
                ConditionExpression="#s = :waiting AND id = :id AND expires_at > :now",
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues={
                    ":new": state,
                    ":waiting": "waiting",
                    ":id": action_id,
                    ":now": int(time.time()),
                },
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except ClientError as e:
            if _conditional(e):
                return None
            raise
        return json.loads(item["doc"])

    def take_quota(self, key: str, limit: int, ttl: int) -> bool:
        """One request against a free-tier counter shared by every Lambda; False when
        the counter is already at its limit (design 7.12)."""
        try:
            self.table.update_item(
                Key={"pk": f"QUOTA#{key}"},
                UpdateExpression="ADD n :one SET expires_at = :exp",
                ConditionExpression="attribute_not_exists(n) OR n < :limit",
                ExpressionAttributeValues={
                    ":one": 1,
                    ":limit": limit,
                    ":exp": int(time.time()) + ttl,
                },
            )
        except ClientError as e:
            if _conditional(e):
                return False
            raise
        return True

    # setup

    def ping(self) -> None:
        self.table.load()

    def create_table(self) -> None:
        """Tests and DynamoDB Local; on AWS the table comes from template.yaml."""
        self.table.meta.client.create_table(
            TableName=self.name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
        )
