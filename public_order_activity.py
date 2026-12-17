"""Privacy-safe completed orders with their recorded delivery timelines."""
import re
from datetime import datetime, timezone


REFRESH_SECONDS = 15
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


def public_order_activity(orders, store_slug=None, services=None):
    """Two MTN spotlights, with masked recipients and recorded timestamps only."""
    selected = []
    for service in SPOTLIGHT_SERVICES:
        name_pattern = r"^\s*" + r"\s+".join(service.split()) + r"\s*$"
        query = {"status": "delivered", "items.serviceName": {"$regex": name_pattern, "$options": "i"}}
        if store_slug is not None:
            query["store_slug"] = store_slug
        # Rank by delivery, including per-line timestamps in bulk orders.
        # Legacy records without a delivery timestamp use their last status
        # update for ordering only; their displayed delivery time stays empty.
        pipeline = [
            {"$match": query},
            {"$unwind": "$items"},
            {"$match": {
                "items.serviceName": {"$regex": name_pattern, "$options": "i"},
                "$or": [{"items.line_status": "delivered"},
                        {"items.line_status": {"$exists": False}}],
            }},
            {"$addFields": {
                "activity_delivered_at": {"$ifNull": ["$items.delivered_at", "$delivered_at"]},
                "activity_sort_time": {"$ifNull": ["$items.delivered_at", {"$ifNull": [
                    "$delivered_at", {"$ifNull": ["$updated_at", "$created_at"]}]}]},
            }},
            {"$sort": {"activity_sort_time": -1, "_id": -1}},
            {"$limit": 100},
            {"$project": {"_id": 0, "phone": "$items.phone", "placed_at": "$created_at",
                          "delivered_at": "$activity_delivered_at"}},
        ]
        item = None
        for record in orders.aggregate(pipeline):
            phone = masked_phone(record.get("phone"))
            if phone:
                item = {
                    "service": service, "phone": phone,
                    "placed_at": activity_time(record.get("placed_at")),
                    "delivered_at": activity_time(record.get("delivered_at")),
                }
                break
        if item is None:
            continue
        item["delivery_seconds"] = None
        if item["placed_at"] and item["delivered_at"]:
            elapsed = int((datetime.fromisoformat(item["delivered_at"]) -
                           datetime.fromisoformat(item["placed_at"])).total_seconds())
            if elapsed >= 0:
                item["delivery_seconds"] = elapsed
        image = ""
        if services is not None:
            doc = services.find_one({"name": {"$regex": name_pattern, "$options": "i"}}, {"image_url": 1})
            image = str((doc or {}).get("image_url") or "")
        item["image_url"] = image if image.startswith(("https://", "http://", "/")) and not image.startswith("//") else ""
        selected.append(item)
    return {
        "items": selected,
        "refresh_after_seconds": REFRESH_SECONDS,
    }
