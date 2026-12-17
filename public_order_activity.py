"""Privacy-safe public activity; durations are explicitly illustrative."""
import random
import re
import time


REFRESH_SECONDS = 20 * 60


def masked_phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("233") and len(digits) == 12:
        digits = "0" + digits[3:]
    if not re.fullmatch(r"0\d{9}", digits):
        return None
    return digits[:3] + "*****" + digits[-2:]


def public_order_activity(orders, store_slug=None, now=None):
    """Return only masked recipients and service names from delivered orders.

    Store activity never falls back to another store's orders. No real phone,
    order ID, customer identity, or order timestamp leaves this function.
    """
    now = time.time() if now is None else now
    bucket = int(now // REFRESH_SECONDS)
    query = {"status": "delivered"}
    if store_slug is not None:
        query["store_slug"] = store_slug
    projection = {
        "_id": 0, "items.phone": 1, "items.serviceName": 1,
        "items.line_status": 1,
    }
    candidates = []
    seen = set()
    for order in orders.find(query, projection).sort("_id", -1).limit(100):
        for item in order.get("items") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("line_status") or "delivered").lower() != "delivered":
                continue
            phone = masked_phone(item.get("phone"))
            service = str(item.get("serviceName") or "").strip()[:80]
            key = (service, phone)
            if phone and service and key not in seen:
                seen.add(key)
                candidates.append({"service": service, "phone": phone})
    rng = random.Random(f"activity:{store_slug or 'public'}:{bucket}")
    selected = rng.sample(candidates, min(1, len(candidates)))
    for item in selected:
        item["illustrative_minutes"] = rng.choice((1, 3, 5))
    return {
        "items": selected,
        "refresh_after_seconds": max(1, int((bucket + 1) * REFRESH_SECONDS - now)),
    }
