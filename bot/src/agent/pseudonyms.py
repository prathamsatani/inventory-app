"""Members' names never reach the model (design 7.14).

Tool results carry people as UserRef objects ({"id", "name"}); `scrub` swaps each
name for a stable token [[M<id>]] and remembers the first name, `restore` puts first
names back into the reply and drops tokens it doesn't know, so the model can't
invent people. The mapping lives in the conversation, because a token from an
earlier turn may come back later.
"""

import re
from typing import Any

TOKEN = re.compile(r"\[\[M(\d+)\]\]")
PERSON_KEYS = ("owner", "created_by", "ordered_by", "decided_by", "by", "user")


def token(user_id: int) -> str:
    return f"[[M{user_id}]]"


class Names:
    def __init__(self, known: dict[str, str] | None = None):
        self.known: dict[str, str] = dict(known or {})  # "12" -> "Priya"

    def remember(self, user_id: int, name: str) -> str:
        self.known[str(user_id)] = (name or "").split(" ")[0] or "someone"
        return token(user_id)

    def scrub(self, value: Any) -> Any:
        """A copy of a tool result with every {"id", "name"} person replaced by its
        token. Other fields are kept; phone numbers never appear in tool results."""
        if isinstance(value, list):
            return [self.scrub(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for k, v in value.items():
            if (
                k in PERSON_KEYS
                and isinstance(v, dict)
                and isinstance(v.get("id"), int)
            ):
                out[k] = self.remember(v["id"], str(v.get("name", "")))
            else:
                out[k] = self.scrub(v)
        return out

    def restore(self, text: str) -> str:
        return TOKEN.sub(lambda m: self.known.get(m.group(1), ""), text)
