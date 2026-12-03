def mask(phone: str | None) -> str:
    """Phone numbers are personal data: logs show only enough to tell them apart."""
    if not phone:
        return "-"
    return f"{phone[:3]}…{phone[-2:]}"
