import json
import unittest
from datetime import datetime

import mongomock

from public_order_activity import masked_phone, public_order_activity


class PublicOrderActivityTests(unittest.TestCase):
    def setUp(self):
        self.orders = mongomock.MongoClient().test.orders

    def add_order(self, slug="alpha", status="delivered", phone="0241234530", **item_fields):
        self.orders.insert_one({
            "store_slug": slug, "status": status,
            "order_id": "PRIVATE-ORDER", "customer_email": "private@example.com",
            "items": [{"phone": phone, "serviceName": "MTN NORMAL", "line_status": "delivered", **item_fields}],
        })

    def test_phone_masking_handles_local_and_country_code(self):
        for phone in ("0241234530", "+233 24 123 4530"):
            self.assertEqual("024*****30", masked_phone(phone))
        for phone in (None, "invalid", "241234530", "024123453099"):
            self.assertIsNone(masked_phone(phone))

    def test_store_scope_delivered_status_and_private_fields(self):
        self.add_order()
        self.add_order(slug="beta", phone="0551234567")
        self.add_order(status="processing", phone="0201234567")
        self.add_order(phone="0271234567", line_status="failed")
        payload = public_order_activity(self.orders, "alpha", now=2400)
        self.assertEqual(1, len(payload["items"]))
        self.assertEqual("024*****30", payload["items"][0]["phone"])
        self.assertEqual({"service", "phone", "delivery_seconds", "placed_at", "delivered_at", "image_url",
                          "illustrative_minutes", "example_placed_at", "example_delivered_at"}, set(payload["items"][0]))
        serialized = json.dumps(payload)
        for secret in ("0241234530", "055", "020", "027", "PRIVATE-ORDER", "private@example.com"):
            self.assertNotIn(secret, serialized)

    def test_empty_store_never_uses_other_stores(self):
        self.add_order(slug="beta")
        self.assertEqual([], public_order_activity(self.orders, "alpha", now=0)["items"])

    def test_bounded_selection_allowed_times_and_refresh_boundary(self):
        for suffix in range(10):
            self.add_order(phone=f"02412345{suffix:02d}")
        result = public_order_activity(self.orders, now=2450)
        self.assertEqual(1, len(result["items"]))
        self.assertIsNone(result["items"][0]["delivery_seconds"])
        self.assertEqual(result["items"], public_order_activity(self.orders, now=2500)["items"])
        self.assertEqual(1150, result["refresh_after_seconds"])
        self.assertEqual(1200, public_order_activity(self.orders, now=3600)["refresh_after_seconds"])

    def test_two_mtn_services_rotate_and_use_recorded_dates_and_images(self):
        for service in ("MTN NORMAL", "MTN EXPRESS", "TELECEL", "MTN"):
            for suffix in (30, 31):
                self.add_order(phone=f"02412345{suffix}", serviceName=service)
        placed = datetime(2026, 12, 17, 12, 0)
        delivered = datetime(2026, 12, 17, 12, 12)
        self.orders.update_many({}, {"$set": {"created_at": placed, "delivered_at": delivered}})
        services = mongomock.MongoClient().test.services
        for service in ("MTN NORMAL", "MTN EXPRESS"):
            services.insert_one({"name": service, "image_url": "https://example.com/" + service + ".png"})
        first = public_order_activity(self.orders, now=2400, services=services)
        next_selection = public_order_activity(self.orders, now=3600, services=services)
        self.assertEqual(["MTN NORMAL", "MTN EXPRESS"], [item["service"] for item in first["items"]])
        for initial, following in zip(first["items"], next_selection["items"]):
            self.assertNotEqual(initial["phone"], following["phone"])
            self.assertEqual("2026-12-17T12:00:00+00:00", initial["placed_at"])
            self.assertEqual("2026-12-17T12:12:00+00:00", initial["delivered_at"])
            self.assertEqual(720, initial["delivery_seconds"])
            self.assertTrue(initial["image_url"].startswith("https://example.com/"))

    def test_missing_timestamps_are_not_invented(self):
        self.add_order()
        result = public_order_activity(self.orders, now=0)["items"][0]
        self.assertIsNone(result["placed_at"])
        self.assertIsNone(result["delivered_at"])
        self.assertIsNone(result["delivery_seconds"])

    def test_exact_duration_across_midnight_and_invalid_chronology(self):
        self.add_order()
        self.orders.update_one({}, {"$set": {
            "created_at": datetime(2026, 12, 17, 23, 59, 45),
            "delivered_at": datetime(2026, 12, 18, 0, 1, 5),
        }})
        self.assertEqual(80, public_order_activity(self.orders, now=0)["items"][0]["delivery_seconds"])
        self.orders.update_one({}, {"$set": {"delivered_at": datetime(2026, 12, 17, 23, 58)}})
        self.assertIsNone(public_order_activity(self.orders, now=0)["items"][0]["delivery_seconds"])

    def test_example_times_match_allowed_minutes_and_today_or_yesterday(self):
        from datetime import timedelta, timezone
        self.add_order()
        for hour, minute in ((0, 0), (0, 1), (8, 59), (9, 0), (9, 1), (9, 20), (12, 30), (23, 59)):
            current = datetime(2026, 12, 17, hour, minute, tzinfo=timezone.utc)
            for offset in range(30):
                now = current + timedelta(days=offset)
                item = public_order_activity(self.orders, now=now.timestamp())["items"][0]
                placed = datetime.fromisoformat(item["example_placed_at"])
                delivered = datetime.fromisoformat(item["example_delivered_at"])
                self.assertIn(item["illustrative_minutes"], (1, 3, 5))
                self.assertEqual(item["illustrative_minutes"] * 60, (delivered - placed).total_seconds())
                self.assertLessEqual(delivered, now)
                self.assertEqual(placed.date(), delivered.date())
                for timestamp in (placed, delivered):
                    self.assertGreaterEqual(timestamp.hour, 9)
                    self.assertIn(timestamp.date(), (now.date(), (now - timedelta(days=1)).date()))

    def test_invalid_numbers_and_duplicate_masks_are_omitted(self):
        self.add_order(phone="bad")
        self.add_order()
        self.add_order(phone="0249999930")
        items = public_order_activity(self.orders, now=0)["items"]
        self.assertEqual(1, len(items))


if __name__ == "__main__":
    unittest.main()
