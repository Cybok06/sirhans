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

    def test_all_sources_delivered_status_and_private_fields(self):
        self.add_order()
        self.add_order(slug="beta", phone="0551234567", serviceName="MTN EXPRESS")
        self.add_order(status="processing", phone="0201234567")
        self.add_order(phone="0271234567", line_status="failed")
        payload = public_order_activity(self.orders)
        self.assertEqual(2, len(payload["items"]))
        self.assertEqual("024*****30", payload["items"][0]["phone"])
        self.assertEqual({"service", "phone", "delivery_seconds", "placed_at", "delivered_at", "image_url"}, set(payload["items"][0]))
        serialized = json.dumps(payload)
        for secret in ("0241234530", "0551234567", "020", "027", "PRIVATE-ORDER", "private@example.com"):
            self.assertNotIn(secret, serialized)

    def test_no_delivered_orders_hides_activity(self):
        self.add_order(slug="beta", status="processing")
        self.assertEqual([], public_order_activity(self.orders)["items"])

    def test_single_latest_per_service_and_fifteen_second_refresh(self):
        for suffix in range(10):
            self.add_order(phone=f"02412345{suffix:02d}")
        result = public_order_activity(self.orders)
        self.assertEqual(1, len(result["items"]))
        self.assertIsNone(result["items"][0]["delivery_seconds"])
        self.assertEqual(result["items"], public_order_activity(self.orders)["items"])
        self.assertEqual(15, result["refresh_after_seconds"])
        self.assertEqual(15, public_order_activity(self.orders)["refresh_after_seconds"])

    def test_two_mtn_services_remain_stable_without_new_deliveries(self):
        for service in ("MTN NORMAL", "MTN EXPRESS", "TELECEL", "MTN"):
            for suffix in (30, 31):
                self.add_order(phone=f"02412345{suffix}", serviceName=service)
        placed = datetime(2026, 12, 17, 12, 0)
        delivered = datetime(2026, 12, 17, 12, 12)
        self.orders.update_many({}, {"$set": {"created_at": placed, "delivered_at": delivered}})
        services = mongomock.MongoClient().test.services
        for service in ("MTN NORMAL", "MTN EXPRESS"):
            services.insert_one({"name": service, "image_url": "https://example.com/" + service + ".png"})
        first = public_order_activity(self.orders, services=services)
        next_selection = public_order_activity(self.orders, services=services)
        self.assertEqual(["MTN NORMAL", "MTN EXPRESS"], [item["service"] for item in first["items"]])
        for initial, following in zip(first["items"], next_selection["items"]):
            self.assertEqual(initial["phone"], following["phone"])
            self.assertEqual("2026-12-17T12:00:00+00:00", initial["placed_at"])
            self.assertEqual("2026-12-17T12:12:00+00:00", initial["delivered_at"])
            self.assertEqual(720, initial["delivery_seconds"])
            self.assertTrue(initial["image_url"].startswith("https://example.com/"))

    def test_missing_timestamps_are_not_invented(self):
        self.add_order()
        result = public_order_activity(self.orders)["items"][0]
        self.assertIsNone(result["placed_at"])
        self.assertIsNone(result["delivered_at"])
        self.assertIsNone(result["delivery_seconds"])

    def test_exact_duration_across_midnight_and_invalid_chronology(self):
        self.add_order()
        self.orders.update_one({}, {"$set": {
            "created_at": datetime(2026, 12, 17, 23, 59, 45),
            "delivered_at": datetime(2026, 12, 18, 0, 1, 5),
        }})
        self.assertEqual(80, public_order_activity(self.orders)["items"][0]["delivery_seconds"])
        self.orders.update_one({}, {"$set": {"delivered_at": datetime(2026, 12, 17, 23, 58)}})
        self.assertIsNone(public_order_activity(self.orders)["items"][0]["delivery_seconds"])

    def test_selected_number_keeps_its_own_order_timestamps(self):
        self.add_order(phone="0241234530", delivered_at=datetime(2026, 11, 15, 6, 42))
        self.orders.update_one({}, {"$set": {
            "created_at": datetime(2026, 11, 14, 14, 39),
            "delivered_at": datetime(2026, 11, 15, 7, 0),
        }})
        self.add_order(phone="0241234531")
        self.orders.update_one({"items.phone": "0241234531"}, {"$set": {
            "created_at": datetime(2026, 12, 17, 8, 0),
            "delivered_at": datetime(2026, 12, 17, 8, 7),
        }})
        expected = {
            "024*****30": ("2026-11-14T14:39:00+00:00", "2026-11-15T06:42:00+00:00", 57780),
            "024*****31": ("2026-12-17T08:00:00+00:00", "2026-12-17T08:07:00+00:00", 420),
        }
        item = public_order_activity(self.orders)["items"][0]
        self.assertEqual("024*****31", item["phone"])
        self.assertEqual(expected[item["phone"]],
                         (item["placed_at"], item["delivered_at"], item["delivery_seconds"]))
        # An older order completing now becomes the last delivered order.
        self.orders.update_one({"items.phone": "0241234530"}, {"$set": {
            "items.0.delivered_at": datetime(2026, 12, 17, 9, 0),
        }})
        item = public_order_activity(self.orders)["items"][0]
        self.assertEqual("024*****30", item["phone"])
        self.assertEqual("2026-11-14T14:39:00+00:00", item["placed_at"])
        self.assertEqual("2026-12-17T09:00:00+00:00", item["delivered_at"])
        self.assertNotIn("illustrative_minutes", item)
        self.assertNotIn("example_placed_at", item)
        self.assertNotIn("example_delivered_at", item)

    def test_latest_line_in_bulk_order_wins_even_for_same_mask(self):
        self.orders.insert_one({
            "status": "delivered", "created_at": datetime(2026, 12, 17, 12, 0),
            "items": [
                {"serviceName": "MTN NORMAL", "phone": "0241234530", "line_status": "delivered",
                 "delivered_at": datetime(2026, 12, 17, 12, 5)},
                {"serviceName": "MTN NORMAL", "phone": "0249999930", "line_status": "delivered",
                 "delivered_at": datetime(2026, 12, 17, 12, 10)},
            ],
        })
        item = public_order_activity(self.orders)["items"][0]
        self.assertEqual("2026-12-17T12:10:00+00:00", item["delivered_at"])
        self.assertEqual(600, item["delivery_seconds"])

    def test_latest_delivery_uses_all_stores_and_direct_orders(self):
        self.add_order(slug="alpha", phone="0241234530")
        self.add_order(slug="beta", phone="0241234531")
        self.orders.update_one({"store_slug": "alpha"}, {"$set": {"delivered_at": datetime(2026, 12, 17, 12, 0)}})
        self.orders.update_one({"store_slug": "beta"}, {"$set": {"delivered_at": datetime(2026, 12, 17, 13, 0)}})
        self.assertEqual("024*****31", public_order_activity(self.orders)["items"][0]["phone"])
        self.add_order(slug=None, phone="0241234532")
        self.orders.update_one({"items.phone": "0241234532"}, {"$set": {"delivered_at": datetime(2026, 12, 17, 14, 0)}})
        self.assertEqual("024*****32", public_order_activity(self.orders)["items"][0]["phone"])

    def test_invalid_numbers_and_duplicate_masks_are_omitted(self):
        self.add_order(phone="bad")
        self.add_order()
        self.add_order(phone="0249999930")
        items = public_order_activity(self.orders)["items"]
        self.assertEqual(1, len(items))


if __name__ == "__main__":
    unittest.main()
