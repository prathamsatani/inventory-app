"""SQS FIFO queue between the webhook and the processor Lambda (design 7.1)."""

import json
import os
from typing import Any

import boto3


class InboundQueue:
    def __init__(self, url: str):
        self.url = url
        self.sqs = boto3.client(
            "sqs", endpoint_url=os.environ.get("SQS_ENDPOINT") or None
        )

    def send(self, msg: dict[str, Any]) -> None:
        # Group per phone: strictly in order per member, members in parallel.
        self.sqs.send_message(
            QueueUrl=self.url,
            MessageBody=json.dumps(msg),
            MessageGroupId=msg["phone"],
            MessageDeduplicationId=msg["wa_message_id"][:128],
        )
