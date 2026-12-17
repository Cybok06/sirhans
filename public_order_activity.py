"""Privacy-safe completed orders with explicitly illustrative timelines."""
import random
import re
import time
from datetime import datetime, timedelta, timezone


REFRESH_SECONDS = 20 * 60
SPOTLIGHT_SERVICES = ("MTN NORMAL", "MTN EXPRESS")


def activity_time(value):
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def masked_phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("233") and len(digits) == 12:
        digits = "0" + digits[3:]
    if not re.fullmatch(r"0\d{9}", digits):
        return None
    return digits[:3] + "*****" + digits[-2:]


def public_order_activity(orders, store_slug=None, now=None, services=None):
    """Two MTN spotlights, with masked recipients and recorded timestamps only."""
    now = time.time() if now is None else now
    bucket = int(now // REFRESH_SECONDS)
    selected = []
    for service in SPOTLIGHT_SERVICES:
        name_pattern = r"^\s*" + r"\s+".join(service.split()) + r"\s*$"
        query = {"status": "delivered", "items.serviceName": {"$regex": name_pattern, "$options": "i"}}
        if store_slug is not None:
            query["store_slug"] = store_slug
        projection = {
            "_id": 0, "items.phone": 1, "items.serviceName": 1,
            "items.line_status": 1, "items.delivered_at": 1,
            "created_at": 1, "delivered_at": 1,
        }
        candidates = []
        seen = set()
        for order in orders.find(query, projection).sort("_id", -1).limit(100):
            for item in order.get("items") or []:
                if not isinstance(item, dict):
                    continue
                if " ".join(str(item.get("serviceName") or "").upper().split()) != service:
                    continue
                if str(item.get("line_status") or "delivered").lower() != "delivered":
                    continue
                phone = masked_phone(item.get("phone"))
                if phone and phone not in seen:
                    seen.add(phone)
                    candidates.append({
                        "service": service, "phone": phone,
                        "placed_at": activity_time(order.get("created_at")),
                        "delivered_at": activity_time(item.get("delivered_at") or order.get("delivered_at")),
                    })
        if not candidates:
            continue
        # Stable rotation changes the displayed number at each twenty-minute boundary
        # whenever at least two distinct masked numbers are available.
        random.Random(f"activity:{store_slug}:{service}").shuffle(candidates)
        item = candidates[bucket % len(candidates)]
        item["delivery_seconds"] = None
        if item["placed_at"] and item["delivered_at"]:
            elapsed = int((datetime.fromisoformat(item["delivered_at"]) -
                           datetime.fromisoformat(item["placed_at"])).total_seconds())
            if elapsed >= 0:
                item["delivery_seconds"] = elapsed
        # Example timestamps are separate from the order's recorded timestamps.
        # Both endpoints stay within today or yesterday in Ghana (UTC).
        example_rng = random.Random(f"example:{store_slug}:{service}:{bucket}")
        minutes = example_rng.choice((1, 3, 5))
        example_now = bucket * REFRESH_SECONDS
        today_start = (example_now // 86400) * 86400
        windows = []
        for day_start in (today_start - 86400, today_start):
            # Start placement at 9 AM or later, keep both times on the same
            # day, and never show delivery in the future.
            earliest_delivery = day_start + 9 * 3600 + minutes * 60
            latest_delivery = min(day_start + 86400 - 1, example_now)
            if earliest_delivery <= latest_delivery:
                windows.append((earliest_delivery, latest_delivery))
        earliest_delivery, latest_delivery = example_rng.choice(windows)
        example_delivered = example_rng.randint(earliest_delivery, latest_delivery)
        item["illustrative_minutes"] = minutes
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        item["example_placed_at"] = activity_time(epoch + timedelta(seconds=example_delivered - minutes * 60))
        item["example_delivered_at"] = activity_time(epoch + timedelta(seconds=example_delivered))
        image = ""
        if services is not None:
            doc = services.find_one({"name": {"$regex": name_pattern, "$options": "i"}}, {"image_url": 1})
            image = str((doc or {}).get("image_url") or "")
        item["image_url"] = image if image.startswith(("https://", "http://", "/")) and not image.startswith("//") else ""
        selected.append(item)
    return {
        "items": selected,
        "refresh_after_seconds": max(1, int((bucket + 1) * REFRESH_SECONDS - now)),
    }
