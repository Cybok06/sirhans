import json
import unittest

import mongomock

from public_order_activity import masked_phone, public_order_activity


class PublicOrderActivityTests(unittest.TestCase):
    def setUp(self):
        self.orders = mongomock.MongoClient().test.orders

    def add_order(self, slug="alpha", status="delivered", phone="0241234530", **item_fields):
        self.orders.insert_one({
            "store_slug": slug, "status": status,
            "order_id": "PRIVATE-ORDER", "customer_email": "private@example.com",
            "items": [{"phone": phone, "serviceName": "MTN", "line_status": "delivered", **item_fields}],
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
        self.assertEqual({"service", "phone", "illustrative_minutes"}, set(payload["items"][0]))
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
        self.assertEqual(3, len(result["items"]))
        self.assertTrue(all(item["illustrative_minutes"] in (1, 3, 5) for item in result["items"]))
        self.assertEqual(result["items"], public_order_activity(self.orders, now=2500)["items"])
        self.assertEqual(1150, result["refresh_after_seconds"])
        self.assertEqual(1200, public_order_activity(self.orders, now=3600)["refresh_after_seconds"])

    def test_invalid_numbers_and_duplicate_masks_are_omitted(self):
        self.add_order(phone="bad")
        self.add_order()
        self.add_order(phone="0249999930")
        items = public_order_activity(self.orders, now=0)["items"]
        self.assertEqual(1, len(items))


if __name__ == "__main__":
    unittest.main()
