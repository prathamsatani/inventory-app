"""Phone numbers are stored in E.164 form: + then 8-15 digits (FR-ONB-2)."""

import re
from typing import Annotated

from pydantic import AfterValidator

_E164 = re.compile(r"\+[1-9]\d{7,14}")


def normalize_phone(value: str) -> str:
    """Accepts WhatsApp's wa_id ("15551234567") or a formatted number.

    Raises ValueError unless the result is valid E.164.
    """
    digits = re.sub(r"[\s().-]", "", value.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    elif not digits.startswith("+"):
        digits = "+" + digits
    if not _E164.fullmatch(digits):
        raise ValueError(
            "Enter a phone number in international form, e.g. +15551234567."
        )
    return digits


Phone = Annotated[str, AfterValidator(normalize_phone)]
