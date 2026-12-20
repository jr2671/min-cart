import json
from bson import ObjectId
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.signing import TimestampSigner
from django.test import TestCase
from django.urls import reverse
from unittest.mock import call, patch

from store.db import _MemoryCollection


def allowed_pincode_location_token():
    from store.views import STORE_LAT, STORE_LNG
    return TimestampSigner(salt='mincart-gaya-zone-v1').sign(json.dumps({
        'mode': 'pincode',
        'area': 'Pincode 823001',
        'pincode': '823001',
        'lat': STORE_LAT,
        'lng': STORE_LNG,
        'distance': 0,
        'distance_km': 0,
    }))


class MemoryCollectionTests(TestCase):
    def test_update_one_upsert_creates_profile_document(self):
        collection = _MemoryCollection()

        result = collection.update_one(
            {'phone': '9876543210'},
            {'$set': {'name': 'Test User', 'house_address': 'Patna'}},
            upsert=True,
        )

        self.assertEqual(result.matched_count, 0)
        profile = collection.find_one({'phone': '9876543210'})
        self.assertEqual(profile['name'], 'Test User')
        self.assertEqual(profile['house_address'], 'Patna')
        self.assertIn('_id', profile)


class CheckoutOrderTests(TestCase):
    def test_checkout_rejects_order_without_location_token(self):
        response = self.client.post(
            reverse('checkout_order'),
            data={
                'customer_name': 'Test User',
                'phone': '9876543210',
                'address': 'Patna',
                'payment_method': 'Cash on Delivery (COD)',
                'delivery_speed': 30,
                'items': [{'id': 1, 'quantity': 1}],
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('location', response.json()['message'].lower())

    @patch('views.orders_collection.insert_one')
    @patch('views.users_collection.update_one')
    def test_valid_order_is_placed(self, update_user, insert_order):
        response = self.client.post(
            reverse('checkout_order'),
            data={
                'customer_name': 'Test User',
                'phone': '9876543210',
                'address': 'Patna',
                'payment_method': 'Cash on Delivery (COD)',
                'delivery_speed': 30,
                'location_token': allowed_pincode_location_token(),
                'items': [{'id': 1, 'quantity': 1}],
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['status'], 'success')
        self.assertTrue(result['order_id'].startswith('MP-'))
        update_user.assert_called_once_with(
            {'phone': '9876543210'},
            {'$set': {'name': 'Test User', 'house_address': 'Patna'}},
            upsert=True,
        )

    def test_empty_cart_is_rejected(self):
        response = self.client.post(
            reverse('checkout_order'),
            data={
                'customer_name': 'Test User',
                'phone': '9876543210',
                'address': 'Patna',
                'location_token': allowed_pincode_location_token(),
                'items': [],
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)

    def test_online_order_requires_verified_payment(self):
        response = self.client.post(
            reverse('checkout_order'),
            data={
                'customer_name': 'Test User',
                'phone': '9876543210',
                'address': 'Patna',
                'payment_method': 'UPI (GPay/QR)',
                'delivery_speed': 30,
                'location_token': allowed_pincode_location_token(),
                'items': [{'id': 1, 'quantity': 1}],
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 402)


class ProductApiTests(TestCase):
    @patch('store.views.mongo_connected', True)
    @patch('store.views.products_col.find')
    def test_products_endpoint_returns_documents_from_products_collection(self, find_products):
        find_products.return_value = [{
            '_id': ObjectId('656565656565656565656565'),
            'name': 'Sample Atta',
            'hindi_name': 'नमूना आटा',
            'price': 240,
            'cost_price': 125,
        }]

        response = self.client.get(reverse('get_products'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['products'][0]['name'], 'Sample Atta')
        self.assertEqual(response.json()['products'][0]['hindi_name'], 'नमूना आटा')
        self.assertEqual(response.json()['products'][0]['delivery_time'], '30 min')
        self.assertTrue(response.json()['success'])
        self.assertEqual(response.json()['count'], 1)
        self.assertEqual(response.json()['products'][0]['id'], '656565656565656565656565')
        self.assertEqual(response.json()['products'][0]['product_id'], '656565656565656565656565')
        self.assertTrue(response.json()['products'][0]['in_stock'])
        self.assertEqual(response.json()['products'][0]['category'], 'Groceries & Kitchen')
        self.assertNotIn('cost_price', response.json()['products'][0])
        find_products.assert_called_once_with({})

    @patch('store.views.mongo_connected', True)
    @patch('store.views.products_col.find')
    def test_products_endpoint_normalizes_combined_categories(self, find_products):
        find_products.return_value = [
            {
                '_id': ObjectId('656565656565656565656566'),
                'name': 'Mudra Stationery',
                'category': 'Grocery & Stationery',
                'price': 80,
            },
            {
                '_id': ObjectId('656565656565656565656567'),
                'name': 'Rice',
                'category': 'Grocery & Stationery',
                'price': 120,
            },
        ]

        response = self.client.get(reverse('get_products'))

        categories = [
            product['category'] for product in response.json()['products']
        ]
        self.assertEqual(categories, [
            'Groceries & Kitchen',
            'Stationery & Copy-Pen',
        ])

    @patch('store.views.mongo_connected', True)
    @patch('store.views.products_col.find')
    def test_products_endpoint_filters_by_category(self, find_products):
        find_products.return_value = []

        response = self.client.get(reverse('get_products'), {'category': 'Stationery'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['count'], 0)
        find_products.assert_called_once_with({'category': 'Stationery'})

    @patch('store.views.mongo_connected', False)
    def test_products_endpoint_reports_unavailable_database(self):
        response = self.client.get(reverse('get_products'))

        self.assertEqual(response.status_code, 503)


class AdminApiTests(TestCase):
    def admin_token(self):
        from store.views import admin_signer
        return admin_signer.sign(json.dumps({"role": "owner_admin"}))

    def test_owner_admin_page_is_served(self):
        response = self.client.get(reverse('admin_panel'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'loginSection')

    @patch('store.views.ADMIN_PASSWORD', 'test-admin-password')
    @patch('store.views._admin_login_is_rate_limited', return_value=False)
    def test_admin_login_returns_signed_token(self, _rate_limited):
        response = self.client.post(
            reverse('admin_login'),
            data=json.dumps({'password': 'test-admin-password'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        from store.views import admin_signer
        self.assertEqual(
            json.loads(admin_signer.unsign(response.json()['token']))['role'],
            'owner_admin',
        )

    def test_admin_product_endpoint_requires_a_valid_token(self):
        response = self.client.post(
            reverse('admin_add_product'),
            data=json.dumps({'name': 'Sample product', 'price': 10}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 401)

    @patch('store.views.products_col.insert_one')
    def test_admin_can_add_product_with_signed_token(self, insert_product):
        insert_product.return_value.inserted_id = ObjectId('656565656565656565656565')

        response = self.client.post(
            reverse('admin_add_product'),
            data=json.dumps({
                'name': 'Sample product',
                'hindi_name': 'नमूना',
                'price': 10,
                'mrp': 8,
                'stock': 3,
                'image_url': 'https://example.test/product.jpg',
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 201)
        product = insert_product.call_args.args[0]
        self.assertEqual(product['mrp'], 10)
        self.assertTrue(product['in_stock'])
        self.assertEqual(product['delivery_time'], '30 min')
        self.assertEqual(response.json()['product']['_id'], '656565656565656565656565')

    @patch('store.views.products_col.insert_one')
    def test_admin_can_add_ten_minute_product(self, insert_product):
        insert_product.return_value.inserted_id = ObjectId('656565656565656565656565')

        response = self.client.post(
            reverse('admin_add_product'),
            data=json.dumps({
                'name': 'Express product',
                'price': 10,
                'stock': 3,
                'delivery_time': '10 min',
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(insert_product.call_args.args[0]['delivery_time'], '10 min')

    @patch('store.views.products_col.insert_one')
    def test_admin_add_invalid_delivery_time_defaults_to_30_minutes(
        self, insert_product
    ):
        insert_product.return_value.inserted_id = ObjectId('656565656565656565656565')

        response = self.client.post(
            reverse('admin_add_product'),
            data=json.dumps({
                'name': 'Invalid delivery product',
                'price': 10,
                'stock': 3,
                'delivery_time': '45 min',
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(insert_product.call_args.args[0]['delivery_time'], '30 min')

    @patch('store.views.products_col.delete_one')
    @patch('store.views.products_col.find_one', return_value={'product_id': 'PRD-123456'})
    def test_admin_can_delete_product(self, _find_product, delete_product):
        response = self.client.delete(
            reverse('admin_update_delete_product', args=['PRD-123456']),
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        delete_product.assert_called_once_with({'product_id': 'PRD-123456'})

    @patch('store.views.products_col.update_one')
    @patch('store.views.products_col.find_one')
    def test_admin_can_update_seeded_product_by_mongo_id(self, find_product, update_product):
        product_id = ObjectId('656565656565656565656565')
        find_product.side_effect = [None, {'_id': product_id, 'price': 10, 'mrp': 12}]
        update_product.return_value.matched_count = 1

        response = self.client.put(
            reverse('admin_update_delete_product', args=[str(product_id)]),
            data=json.dumps({'price': 11, 'stock': 2}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        update_product.assert_called_once()
        self.assertEqual(update_product.call_args.args[0], {'_id': product_id})
        self.assertEqual(
            update_product.call_args.args[1]['$set']['delivery_time'],
            '30 min',
        )

    @patch('store.views.orders_col.find')
    def test_admin_orders_list_includes_order_id_without_mongo_id(self, find_orders):
        find_orders.return_value = [{
            '_id': ObjectId('656565656565656565656565'),
            'customer_name': 'Test User',
        }]

        response = self.client.get(
            reverse('admin_get_orders'),
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['orders'][0]['order_id'], '656565656565656565656565')
        self.assertNotIn('_id', response.json()['orders'][0])

    @patch('store.views.orders_col.update_one')
    @patch('store.views.orders_col.find_one')
    def test_admin_can_update_existing_order_status(self, find_order, update_order):
        find_order.return_value = {'order_id': 'MP-123', 'status': 'Order Placed'}
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('admin_update_order_status', args=['MP-123']),
            data=json.dumps({'order_status': 'Packed'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        update_order.assert_called_once_with(
            {'order_id': 'MP-123'},
            {'$set': {'order_status': 'Packed', 'status': 'Packed'}},
        )

    @patch('store.views._refund_redeemed_coins_on_cancellation')
    @patch('store.views.orders_col.update_one')
    @patch('store.views.orders_col.find_one')
    def test_admin_cancellation_refunds_redeemed_coins(
        self, find_order, update_order, refund_coins
    ):
        find_order.return_value = {
            'order_id': 'MP-123',
            'customer_phone': '9876543210',
            'coins_redeemed': 2.5,
        }
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('admin_update_order_status', args=['MP-123']),
            data=json.dumps({'order_status': 'Cancelled'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        refund_coins.assert_called_once()
        cancelled_order = refund_coins.call_args.args[0]
        self.assertEqual(cancelled_order['order_status'], 'Cancelled')
        self.assertEqual(cancelled_order['coins_redeemed'], 2.5)

    @patch('store.views._credit_earned_coins_on_delivery', return_value=3)
    @patch('store.views.orders_col.update_one')
    @patch('store.views.orders_col.find_one')
    def test_admin_delivery_credits_earned_coins(
        self, find_order, update_order, credit_coins
    ):
        find_order.return_value = {
            'order_id': 'MP-123',
            'status': 'Out for Delivery',
            'customer_phone': '9876543210',
            'coins_earned': 3,
        }
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('admin_update_order_status', args=['MP-123']),
            data=json.dumps({'order_status': 'Delivered'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        delivered_order = credit_coins.call_args.args[0]
        self.assertEqual(delivered_order['order_status'], 'Delivered')
        self.assertEqual(delivered_order['coins_earned'], 3)

    @patch('store.views.products_col.find')
    @patch('store.views.orders_col.find')
    def test_admin_master_overview_splits_sales_and_low_stock(
        self, find_orders, find_products
    ):
        find_orders.return_value = [
            {
                'order_id': 'UPI-1',
                'total_amount': 250,
                'payment_method': 'UPI_MANUAL',
                'payment_status': 'Paid',
                'order_status': 'Placed',
            },
            {
                'order_id': 'COD-1',
                'total_amount': 180,
                'payment_method': 'COD',
                'payment_status': 'COD_PENDING',
                'order_status': 'Delivered',
                'delivery_partner': {'name': 'Rider One', 'phone': '9876543210'},
            },
        ]
        find_products.return_value = [
            {'name': 'Low stock', 'stock': 2, 'in_stock': True},
            {'name': 'Out of stock', 'stock': 10, 'in_stock': False},
        ]

        response = self.client.get(
            reverse('admin_master_overview'),
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['upi_sales'], 250)
        self.assertEqual(response.json()['cod_sales'], 180)
        self.assertEqual(response.json()['low_stock_count'], 2)
        self.assertEqual(response.json()['riders_summary'][0]['pending_cod_cash'], 180)

    @patch('store.views.orders_col.update_one')
    def test_admin_can_verify_payment(self, update_order):
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('admin_verify_payment', args=['MP-123']),
            data=json.dumps({'payment_status': 'Paid', 'utr_number': 'UTR-123456'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        update_order.assert_called_once()
        self.assertEqual(
            update_order.call_args.args[1]['$set']['payment_status'],
            'Paid',
        )

    @patch('store.views.orders_col.update_many')
    def test_admin_can_settle_rider_cash(self, update_orders):
        update_orders.return_value.modified_count = 2

        response = self.client.post(
            reverse('admin_settle_rider_cash'),
            data=json.dumps({'rider_phone': '9876543210'}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], '2 COD orders ka cash settled mark ho gaya!')

    @patch('store.views.settings_collection.update_one')
    def test_admin_can_update_store_settings(self, update_settings):
        response = self.client.post(
            reverse('admin_store_settings'),
            data=json.dumps({
                'store_open': False,
                'max_radius_km': 5,
                'delivery_charge': 20,
                'free_delivery_above': 250,
                'top_deals_percent': 55,
                'coupons': {
                    'MIN50': {'active': True, 'discount': 60, 'min_order': 300},
                    'FREE10': {'active': False, 'discount': 10, 'min_order': 99},
                },
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.admin_token()}',
        )

        self.assertEqual(response.status_code, 200)
        update_settings.assert_called_once()
        self.assertFalse(update_settings.call_args.args[1]['$set']['store_open'])
        self.assertEqual(
            update_settings.call_args.args[1]['$set']['top_deals_percent'],
            55,
        )

    @patch('store.views.settings_collection.find_one')
    def test_public_store_config_does_not_require_admin_token(self, find_settings):
        find_settings.return_value = {
            'store_open': True,
            'max_radius_km': 5,
            'delivery_charge': 15,
            'free_delivery_above': 199,
            'coupons': {},
        }

        response = self.client.get(reverse('get_public_store_config'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['settings']['max_radius_km'], 5)
        self.assertEqual(response.json()['settings']['top_deals_percent'], 40)


class ShopPortalApiTests(TestCase):
    def setUp(self):
        cache.clear()

    def shop_token(self):
        from store.views import shop_signer
        return shop_signer.sign(json.dumps({'role': 'shop_staff'}))

    @patch('store.views.store_settings_collection.find_one')
    def test_public_store_status_uses_store_settings(self, find_settings):
        find_settings.return_value = {'_id': 'main_store', 'is_open': False}

        response = self.client.get(reverse('public_store_status'))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['is_open'])

    @patch('store.views.orders_collection.find')
    def test_shop_get_orders_returns_three_queues(self, find_orders):
        find_orders.side_effect = [
            [{'order_id': 'ORDER-1', 'created_at': '2026-12-13T10:00:00'}],
            [{'order_id': 'ORDER-2', 'created_at': '2026-12-13T09:00:00'}],
            [{'order_id': 'ORDER-3', 'created_at': '2026-12-13T08:00:00'}],
        ]

        response = self.client.get(
            reverse('shop_get_orders'),
            HTTP_AUTHORIZATION=f'Bearer {self.shop_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['counts']['to_pack'], 1)
        self.assertEqual(response.json()['counts']['packed'], 1)
        self.assertEqual(response.json()['counts']['handed_over'], 1)

    @patch('store.views.products_collection.update_one')
    @patch('store.views.products_collection.find_one')
    def test_shop_can_set_exact_stock(self, find_product, update_product):
        find_product.return_value = {'product_id': 'PRD-123', 'name': 'Pen', 'stock': 2}

        response = self.client.post(
            reverse('shop_update_stock', args=['PRD-123']),
            data=json.dumps({'stock': 7}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.shop_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['in_stock'])
        self.assertEqual(response.json()['stock'], 7)
        update_product.assert_called_once_with(
            {'product_id': 'PRD-123'},
            {'$set': {'in_stock': True, 'stock': 7}},
        )

    @patch('store.views.get_store_open_status', return_value=False)
    def test_create_order_is_blocked_when_store_closed(self, _open_status):
        response = self.client.post(
            '/api/orders/create/',
            data=json.dumps({'items': [], 'phone': '9876543210', 'address': 'Patna'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
        self.assertIn('temporarily closed', response.json()['message'])


class DeliveryPortalApiTests(TestCase):
    def rider_token(self):
        from store.views import delivery_signer
        return delivery_signer.sign(json.dumps({
            'role': 'delivery_partner',
            'rider_name': 'Test Rider',
            'rider_phone': '9876543210',
        }))

    @patch('store.views.orders_collection.find')
    def test_delivery_get_orders_serializes_all_three_queues(self, find_orders):
        find_orders.side_effect = [
            [{
                '_id': ObjectId('656565656565656565656565'),
                'order_id': 'ORDER-1',
                'customer_name': 'Customer',
                'delivery_otp': '1234',
                'order_status': 'Packed',
            }],
            [{
                '_id': ObjectId('656565656565656565656566'),
                'order_id': 'ORDER-2',
                'customer_name': 'Customer Two',
                'order_status': 'Out for Delivery',
                'delivery_partner': {'phone': '9876543210'},
            }],
            [{
                '_id': ObjectId('656565656565656565656567'),
                'order_id': 'ORDER-3',
                'customer_name': 'Customer Three',
                'order_status': 'Delivered',
                'delivery_partner': {'phone': '9876543210'},
                'payment_method': 'COD',
                'total_amount': 120,
                'delivered_at': '2026-12-13 10:00:00',
            }],
        ]

        response = self.client.get(
            reverse('delivery_get_orders'),
            HTTP_AUTHORIZATION=f'Bearer {self.rider_token()}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['ready_orders'][0]['order_id'], 'ORDER-1')
        self.assertTrue(response.json()['ready_orders'][0]['has_otp'])
        self.assertEqual(response.json()['stats']['delivered_today'], 1)
        self.assertEqual(response.json()['stats']['cod_cash_in_hand'], 120)

    @patch('store.views.orders_collection.update_one')
    def test_delivery_pickup_supports_custom_order_id(self, update_order):
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('delivery_pickup_order', args=['ORDER-123']),
            HTTP_AUTHORIZATION=f'Bearer {self.rider_token()}',
        )

        self.assertEqual(response.status_code, 200)
        query = update_order.call_args.args[0]
        self.assertEqual(query['$and'][0]['$or'][0]['order_id'], 'ORDER-123')

    @patch('store.views._credit_earned_coins_on_delivery', return_value=3)
    @patch('store.views.orders_collection.update_one')
    @patch('store.views.orders_collection.find_one')
    def test_delivery_complete_verifies_otp_and_updates_order(
        self, find_order, update_order, credit_coins
    ):
        find_order.return_value = {
            '_id': ObjectId('656565656565656565656565'),
            'order_id': 'ORDER-123',
            'delivery_otp': '2468',
            'payment_method': 'COD',
            'customer_phone': '9876543210',
            'coins_earned': 3,
        }
        update_order.return_value.matched_count = 1

        response = self.client.post(
            reverse('delivery_complete_order', args=['ORDER-123']),
            data=json.dumps({'otp': '2468', 'cod_collected': True}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.rider_token()}',
        )

        self.assertEqual(response.status_code, 200)
        update_fields = update_order.call_args.args[1]['$set']
        self.assertEqual(update_fields['order_status'], 'Delivered')
        self.assertEqual(update_fields['payment_status'], 'Paid')
        credit_coins.assert_called_once()
        self.assertEqual(credit_coins.call_args.args[0]['order_status'], 'Delivered')

    def test_memory_collection_supports_order_filter_and_or_queries(self):
        from store.db import _MemoryCollection
        collection = _MemoryCollection()
        collection.insert_one({
            '_id': ObjectId('656565656565656565656565'),
            'order_id': 'ORDER-123',
            'order_status': 'Packed',
        })

        document = collection.find_one({
            '$and': [
                {'$or': [
                    {'order_id': 'ORDER-123'},
                    {'id': 'ORDER-123'},
                ]},
                {'order_status': {'$in': ['Packed', 'Ready for Pickup']}},
            ],
        })

        self.assertEqual(document['order_id'], 'ORDER-123')


class StoreOrderApiTests(TestCase):
    def setUp(self):
        cache.clear()
        mongo_patcher = patch('store.views.mongo_connected', True)
        mongo_patcher.start()
        self.addCleanup(mongo_patcher.stop)
        coupon_collection_patcher = patch(
            'store.views.coupon_usage_collection',
            _MemoryCollection(),
        )
        coupon_collection_patcher.start()
        self.addCleanup(coupon_collection_patcher.stop)

    def test_coupon_validation_uses_catalog_price_and_returns_free_delivery(self):
        product_id = ObjectId('656565656565656565656565')
        with (
            patch('store.views._ensure_coupon_usage_index', return_value=True),
            patch('store.views.products_col.find_one', return_value={
                '_id': product_id,
                'price': 120,
                'stock': 5,
                'in_stock': True,
            }),
            patch('store.views.settings_collection.find_one', return_value=None),
            patch('store.views.coupon_usage_collection.find_one', return_value=None),
            patch('store.views.orders_col.find_one', return_value=None),
        ):
            response = self.client.post(
                reverse('validate_coupon'),
                data={
                    'phone': '9876543210',
                    'coupon_code': 'FREE10',
                    'delivery_speed': 30,
                    'items': [{'product_id': str(product_id), 'qty': 1}],
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['subtotal'], 120)
        self.assertEqual(response.json()['discount'], 10)
        self.assertEqual(response.json()['delivery_fee'], 0)
        self.assertEqual(response.json()['total_amount'], 110)

    def test_min50_coupon_rejects_subtotal_below_199(self):
        product_id = ObjectId('656565656565656565656565')
        with (
            patch('store.views._ensure_coupon_usage_index', return_value=True),
            patch('store.views.products_col.find_one', return_value={
                '_id': product_id,
                'price': 198,
                'stock': 5,
                'in_stock': True,
            }),
            patch('store.views.settings_collection.find_one', return_value=None),
            patch('store.views.coupon_usage_collection.find_one', return_value=None),
        ):
            response = self.client.post(
                reverse('validate_coupon'),
                data={
                    'phone': '9876543210',
                    'coupon_code': 'MIN50',
                    'items': [{'product_id': str(product_id), 'qty': 1}],
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn('₹199', response.json()['message'])

    @patch('store.views.secrets.randbelow', return_value=2345)
    @patch('store.views._add_coins')
    @patch('store.views._wallet_payload', return_value={})
    @patch('store.views._get_or_create_wallet', return_value={'coin_balance': 0})
    @patch('store.views.users_col.update_one')
    @patch('store.views.orders_col.insert_one')
    @patch('store.views.products_col.find_one_and_update', create=True)
    @patch('store.views.verify_order_location_token', return_value=(True, {'pincode': '823001'}))
    @patch('store.views.get_store_open_status', return_value=True)
    def test_orders_place_alias_returns_order_id_and_delivery_otp(
        self, _store_open, _verify_location, reserve_product, insert_order,
        _update_user, _get_wallet, _wallet_payload, _add_coins, _randbelow
    ):
        product_id = ObjectId('656565656565656565656565')
        reserve_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
            'stock': 9,
            'in_stock': True,
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/place/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'items': [{'product_id': str(product_id), 'qty': 1}],
                'location_token': 'verified-by-test',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['order_id'], '656565656565656565656566')
        self.assertEqual(response.json()['delivery_otp'], '3345')

    def test_order_uses_database_price_and_validates_coupon(self):
        from unittest.mock import patch

        product_id = ObjectId('656565656565656565656565')
        inserted_id = ObjectId('656565656565656565656566')
        product = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 100,
            'stock': 0,
            'in_stock': True,
        }
        with (
            patch('store.views.mongo_connected', True),
            patch('store.views.get_store_open_status', return_value=True),
            patch('store.views.verify_order_location_token', return_value=(
                True, {'pincode': '823001', 'distance_km': 0}
            )),
            patch('store.views._get_or_create_wallet', return_value={'coin_balance': 0}),
            patch('store.views._wallet_payload', return_value={}),
            patch('store.views._add_coins') as add_coins,
            patch('store.views.random.randint', return_value=4),
            patch('store.views.products_col.find_one_and_update', return_value=product, create=True) as reserve,
            patch('store.views.products_col.update_one') as update_product,
            patch('store.views.orders_col.find_one', return_value=None),
            patch('store.views.orders_col.insert_one') as insert_order,
            patch('store.views.settings_collection.find_one', return_value=None),
            patch('store.views.coupon_usage_collection.find_one', return_value=None),
            patch('store.views._ensure_coupon_usage_index', return_value=True),
            patch('store.views._lock_coupon_atomically', return_value=True),
            patch('store.views.users_col.update_one'),
        ):
            insert_order.return_value.inserted_id = inserted_id
            response = self.client.post(
                '/api/orders/place/',
                data={
                    'customer_name': 'Test User',
                    'phone': '9876543210',
                    'address': 'Patna Main Road',
                    'payment_method': 'COD',
                    'coupon_code': 'FREE10',
                    'items': [{
                        'product_id': str(product_id),
                        'qty': 2,
                        'price': 0,
                        'line_total': 0,
                    }],
                    'location_token': 'verified-by-test',
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 201)
        order = insert_order.call_args.args[0]
        self.assertEqual(order['items'][0]['price'], 100)
        self.assertEqual(order['items'][0]['line_total'], 200)
        self.assertEqual(order['coupon_discount'], 10)
        self.assertEqual(order['delivery_fee'], 0)
        self.assertEqual(order['payable_amount'], 190)
        self.assertEqual(order['coins_earned'], 4)
        self.assertFalse(order['coins_credited'])
        add_coins.assert_not_called()
        self.assertEqual(reserve.call_args.args[0]['$and'][2]['stock'], {'$gte': 2})
        update_product.assert_called_once_with(
            {'$or': [{'product_id': str(product_id)}, {'id': str(product_id)}, {'_id': product_id}]},
            {'$set': {'in_stock': False, 'stock': 0}},
        )

    def test_delivery_credit_uses_wallet_transaction_reference(self):
        from store.views import _credit_earned_coins_on_delivery

        order_id = ObjectId('656565656565656565656566')
        order = {
            '_id': order_id,
            'customer_phone': '9876543210',
            'order_status': 'Delivered',
            'coins_earned': 3,
        }
        with (
            patch('store.views._apply_wallet_transaction_once', return_value=True) as apply_transaction,
            patch('store.views.orders_col.update_one') as update_order,
        ):
            credited = _credit_earned_coins_on_delivery(order)

        self.assertEqual(credited, 3)
        self.assertEqual(apply_transaction.call_args.args[1], 3)
        self.assertEqual(apply_transaction.call_args.args[3], str(order_id))
        update_order.assert_called_once_with(
            {'_id': order_id, 'order_status': 'Delivered'},
            {'$set': {'coins_credited': True}},
        )

    @patch('store.views._add_coins')
    @patch('store.views.random.randint', return_value=4)
    @patch('store.views.orders_col.update_one')
    @patch('store.views.orders_col.find_one')
    def test_upi_utr_submission_defers_order_coins_until_delivery(
        self, find_order, update_order, _randint, add_coins
    ):
        order_id = ObjectId('656565656565656565656566')
        find_order.side_effect = [
            None,
            {
                '_id': order_id,
                'customer_phone': '9876543210',
                'payment_status': 'PENDING',
                'coins_earned': 0,
            },
        ]

        response = self.client.post(
            reverse('submit_upi_utr'),
            data=json.dumps({'order_id': str(order_id), 'utr': '123456789012'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        update_fields = update_order.call_args.args[1]['$set']
        self.assertEqual(update_fields['coins_earned'], 4)
        self.assertFalse(update_fields['coins_credited'])
        add_coins.assert_not_called()

    def test_wallet_transaction_reference_prevents_duplicate_credit(self):
        from store.views import _apply_wallet_transaction_once

        wallet = {'phone': '9876543210', 'coin_balance': 2, 'coin_transactions': []}
        wallet_after_credit = {
            **wallet,
            'coin_balance': 5,
            'coin_transactions': [{'reference_id': 'order-123'}],
        }
        with (
            patch('store.views._get_or_create_wallet', return_value=wallet),
            patch('store.views.users_col.find_one', side_effect=[wallet, wallet_after_credit]),
            patch('store.views.users_col.update_one') as update_wallet,
        ):
            update_wallet.return_value.matched_count = 0
            applied = _apply_wallet_transaction_once(
                '9876543210',
                3,
                'Order reward',
                'order-123',
            )

        self.assertFalse(applied)
        update_filter = update_wallet.call_args.args[0]
        self.assertEqual(
            update_filter['coin_transactions.reference_id'],
            {'$ne': 'order-123'},
        )
        self.assertEqual(update_wallet.call_count, 1)

    def test_cancellation_refund_preserves_fractional_mincoins(self):
        from store.views import _refund_redeemed_coins_on_cancellation

        order = {
            '_id': ObjectId('656565656565656565656566'),
            'customer_phone': '9876543210',
            'order_status': 'Cancelled',
            'coins_redeemed': 2.5,
        }
        with (
            patch('store.views._apply_wallet_transaction_once', return_value=True) as apply_transaction,
            patch('store.views.orders_col.update_one'),
        ):
            refunded = _refund_redeemed_coins_on_cancellation(order)

        self.assertEqual(refunded, 2.5)
        self.assertEqual(apply_transaction.call_args.args[1], 2.5)
        self.assertEqual(apply_transaction.call_args.args[3], 'cancel-refund:656565656565656565656566')

    def test_order_rejects_unavailable_stock(self):
        from unittest.mock import patch

        product_id = ObjectId('656565656565656565656565')
        with (
            patch('store.views.mongo_connected', True),
            patch('store.views.get_store_open_status', return_value=True),
            patch('store.views.verify_order_location_token', return_value=(
                True, {'pincode': '823001'}
            )),
            patch('store.views._get_or_create_wallet', return_value={'coin_balance': 0}),
            patch('store.views.products_col.find_one_and_update', return_value=None, create=True),
            patch('store.views.products_col.find_one', return_value={
                'name': 'Sold Out Atta',
                'stock': 0,
                'in_stock': False,
            }),
            patch('store.views.orders_col.insert_one') as insert_order,
        ):
            response = self.client.post(
                '/api/orders/place/',
                data={
                    'customer_name': 'Test User',
                    'phone': '9876543210',
                    'address': 'Patna Main Road',
                    'items': [{'product_id': str(product_id), 'qty': 1}],
                    'location_token': 'verified-by-test',
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'OUT_OF_STOCK')
        insert_order.assert_not_called()

    def test_used_coupon_releases_reserved_stock(self):
        from unittest.mock import patch

        product_id = ObjectId('656565656565656565656565')
        product = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 100,
            'stock': 4,
            'in_stock': True,
        }
        with (
            patch('store.views.get_store_open_status', return_value=True),
            patch('store.views.verify_order_location_token', return_value=(
                True, {'pincode': '823001'}
            )),
            patch('store.views._get_or_create_wallet', return_value={'coin_balance': 0}),
            patch('store.views.products_col.find_one_and_update', return_value=product, create=True),
            patch('store.views.products_col.update_one') as restore_stock,
            patch('store.views.settings_collection.find_one', return_value=None),
            patch('store.views.orders_col.find_one', return_value={
                'order_status': 'Order Placed',
            }),
            patch('store.views.coupon_usage_collection.find_one', return_value=None),
            patch('store.views._ensure_coupon_usage_index', return_value=True),
            patch('store.views.orders_col.insert_one') as insert_order,
        ):
            response = self.client.post(
                '/api/orders/place/',
                data={
                    'customer_name': 'Test User',
                    'phone': '9876543210',
                    'address': 'Patna Main Road',
                    'coupon_code': 'FREE10',
                    'items': [{'product_id': str(product_id), 'qty': 1}],
                    'location_token': 'verified-by-test',
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn('pehle use ho chuka hai', response.json()['error'])
        self.assertEqual(restore_stock.call_args.args[1]['$inc'], {'stock': 1})
        insert_order.assert_not_called()

    def test_create_order_requires_a_valid_location_token(self):
        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'items': [],
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('location', response.json()['error'].lower())

    def test_create_order_rejects_tampered_location_token(self):
        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'address': 'Patna',
                'items': [],
                'location_token': allowed_pincode_location_token() + 'tampered',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('location', response.json()['error'].lower())

    @patch('store.views.users_col.update_one')
    @patch('store.views.orders_col.insert_one')
    @patch('store.views.products_col.find_one_and_update', create=True)
    def test_create_order_defaults_to_cod_and_confirms_it(
        self, reserve_product, insert_order, update_user
    ):
        product_id = ObjectId('656565656565656565656565')
        reserve_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
            'stock': 9,
            'in_stock': True,
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'items': [{'product_id': str(product_id), 'qty': 1}],
                'location_token': allowed_pincode_location_token(),
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        order = insert_order.call_args[0][0]
        self.assertEqual(order['payment_method'], 'COD')
        self.assertEqual(order['payment_status'], 'COD_PENDING')
        self.assertEqual(order['order_status'], 'CONFIRMED')
        self.assertEqual(order['order_type'], '30 min')
        self.assertEqual(order['delivery_location']['pincode'], '823001')
        self.assertEqual(
            update_user.call_args_list[0],
            call(
                {'phone': '9876543210'},
                {'$set': {'name': 'Test User', 'house_address': 'Patna'}},
                upsert=True,
            ),
        )

    @patch('store.views.orders_col.insert_one')
    @patch('store.views.products_col.find_one_and_update', create=True)
    def test_create_order_keeps_non_cod_payment_pending(self, reserve_product, insert_order):
        product_id = ObjectId('656565656565656565656565')
        reserve_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
            'stock': 9,
            'in_stock': True,
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'payment_method': 'PhonePe',
                'items': [{'product_id': str(product_id), 'qty': 1}],
                'location_token': allowed_pincode_location_token(),
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        order = insert_order.call_args[0][0]
        self.assertEqual(order['payment_method'], 'PhonePe')
        self.assertEqual(order['payment_status'], 'PENDING')
        self.assertEqual(order['order_status'], 'PLACED')

    @patch('store.views.orders_col.insert_one')
    @patch('store.views.products_col.find_one_and_update', create=True)
    def test_create_order_uses_ten_minute_mode(self, reserve_product, insert_order):
        product_id = ObjectId('656565656565656565656565')
        reserve_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
            'stock': 9,
            'in_stock': True,
            'delivery_time': '30 min',
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'items': [{'product_id': str(product_id), 'qty': 1}],
                'delivery_speed': 10,
                'location_token': allowed_pincode_location_token(),
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(insert_order.call_args.args[0]['order_type'], '10 min')

    @patch('store.views.orders_col.insert_one')
    @patch('store.views.products_col.find_one_and_update', create=True)
    def test_create_order_uses_server_ten_minute_product_data(
        self, reserve_product, insert_order
    ):
        product_id = ObjectId('656565656565656565656565')
        reserve_product.return_value = {
            '_id': product_id,
            'name': 'Express Atta',
            'price': 240,
            'stock': 9,
            'in_stock': True,
            'delivery_time': '10 min',
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
                'customer_name': 'Test User',
                'address': 'Patna',
                'items': [{'product_id': str(product_id), 'qty': 1}],
                'delivery_speed': 30,
                'location_token': allowed_pincode_location_token(),
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(insert_order.call_args.args[0]['order_type'], '10 min')


class CustomerAuthApiTests(TestCase):
    @patch('store.views._customer_login_is_rate_limited', return_value=False)
    @patch('store.views.users_col.find_one', return_value=None)
    @patch('store.views.users_col.insert_one')
    def test_customer_login_registers_pin_hash_and_returns_signed_token(
        self, insert_user, _find_user, _rate_limit
    ):
        response = self.client.post(
            reverse('customer_login'),
            data={
                'phone': '9876543210',
                'pin': '2468',
                'name': 'Test User',
                'house_address': 'Patna',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertTrue(result['is_new'])
        self.assertEqual(result['user']['phone'], '9876543210')
        self.assertTrue(check_password('2468', insert_user.call_args[0][0]['pin_hash']))
        self.assertNotIn('pin', insert_user.call_args[0][0])
        from store.views import customer_auth_signer
        self.assertEqual(customer_auth_signer.unsign(result['auth_token']), '9876543210')

    @patch('store.views._customer_login_is_rate_limited', return_value=False)
    @patch('store.views.users_col.find_one', return_value=None)
    @patch('store.views.users_col.insert_one')
    def test_customer_login_accepts_email_and_pin(
        self, insert_user, _find_user, _rate_limit
    ):
        response = self.client.post(
            reverse('customer_login'),
            data={
                'email': 'User@example.com',
                'pin': '2468',
                'name': 'Email User',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertEqual(result['user']['email'], 'user@example.com')
        self.assertTrue(check_password('2468', insert_user.call_args[0][0]['pin_hash']))
        from store.views import customer_auth_signer
        self.assertEqual(
            customer_auth_signer.unsign(result['auth_token']),
            'user@example.com',
        )

    def test_email_login_token_cannot_load_phone_orders(self):
        from store.views import customer_auth_signer
        response = self.client.get(
            reverse('get_my_orders'),
            HTTP_AUTHORIZATION=f"Bearer {customer_auth_signer.sign('user@example.com')}",
        )

        self.assertEqual(response.status_code, 401)

    @patch('store.views._customer_login_is_rate_limited', return_value=False)
    @patch('store.views._record_customer_login_failure')
    @patch('store.views.users_col.find_one')
    @patch('store.views.users_col.update_one')
    def test_customer_login_checks_existing_pin(
        self, update_user, find_user, record_failure, _rate_limit
    ):
        find_user.return_value = {
            'phone': '9876543210',
            'pin_hash': make_password('1357'),
            'name': 'Saved User',
            'house_address': 'Saved address',
        }
        update_user.return_value.matched_count = 1

        wrong_pin_response = self.client.post(
            reverse('customer_login'),
            data={'phone': '9876543210', 'pin': '1111'},
            content_type='application/json',
        )
        self.assertEqual(wrong_pin_response.status_code, 401)
        record_failure.assert_called_once_with('9876543210', '127.0.0.1')

        response = self.client.post(
            reverse('customer_login'),
            data={'phone': '9876543210', 'pin': '1357'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['is_new'])
        self.assertEqual(response.json()['user']['name'], 'Saved User')

    def test_customer_login_rejects_invalid_phone_and_pin(self):
        response = self.client.post(
            reverse('customer_login'),
            data={'phone': '12345', 'pin': '12'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])

    @patch('store.views._customer_login_is_rate_limited', return_value=True)
    @patch('store.views.users_col.find_one')
    def test_customer_login_blocks_rate_limited_attempts(self, find_user, _rate_limit):
        response = self.client.post(
            reverse('customer_login'),
            data={'phone': '9876543210', 'pin': '1234'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 429)
        find_user.assert_not_called()

    @patch('store.views.mongo_connected', True)
    @patch('store.views.orders_collection.find')
    def test_my_orders_requires_otp_token_and_returns_safe_orders(self, find_orders):
        from store.views import customer_auth_signer, customer_signer
        phone = '9876543210'
        safe_order = {
            '_id': 'private-database-id',
            'order_id': 'ORDER-1',
            'customer_phone': phone,
            'order_status': 'Out for Delivery',
            'delivery_otp': '1234',
            'items': [{'name': '<Rice>', 'qty': 2}],
            'private_field': 'must not be returned',
        }
        expected_phone_query = {'$or': [
            {'customer_phone': phone},
            {'phone': phone},
        ]}
        find_orders.side_effect = lambda query: (
            [safe_order] if query == expected_phone_query else []
        )

        unauthorized = self.client.get(reverse('get_my_orders'), {'phone': phone})
        self.assertEqual(unauthorized.status_code, 401)
        find_orders.assert_not_called()

        response = self.client.get(
            reverse('get_my_orders'),
            HTTP_AUTHORIZATION=f'Bearer {customer_auth_signer.sign(phone)}',
        )
        self.assertEqual(response.status_code, 401)
        find_orders.assert_not_called()

        otp_token = customer_signer.sign(json.dumps({'role': 'customer', 'phone': phone}))
        response = self.client.get(
            reverse('get_my_orders'),
            HTTP_AUTHORIZATION=f'Bearer {otp_token}',
        )
        self.assertEqual(response.status_code, 200)
        order = response.json()['orders'][0]
        self.assertEqual(order['order_id'], 'ORDER-1')
        self.assertEqual(order['delivery_otp'], '1234')
        self.assertEqual(order['items'], [{'name': '<Rice>', 'qty': 2}])
        self.assertNotIn('_id', order)
        self.assertNotIn('private_field', order)

        other_phone_token = customer_signer.sign(json.dumps({
            'role': 'customer',
            'phone': '9123456789',
        }))
        other_phone_response = self.client.get(
            reverse('get_my_orders'),
            HTTP_AUTHORIZATION=f'Bearer {other_phone_token}',
        )
        self.assertEqual(other_phone_response.status_code, 200)
        self.assertEqual(other_phone_response.json()['orders'], [])

    @patch('store.views.mongo_connected', True)
    @patch('store.views.orders_collection.find')
    def test_live_orders_uses_logged_in_phone(self, find_orders):
        from store.views import customer_signer
        phone = '9876543210'
        token = customer_signer.sign(json.dumps({'role': 'customer', 'phone': phone}))
        find_orders.return_value = [{
            '_id': 'database-id',
            'order_id': 'ORDER-LIVE',
            'customer_phone': phone,
            'order_status': 'Confirmed',
        }]

        mismatch = self.client.get(
            reverse('get_live_orders'),
            {'phone': '9123456789'},
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(mismatch.status_code, 403)

        response = self.client.get(
            reverse('get_live_orders'),
            {'phone': phone},
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['orders'][0]['order_id'], 'ORDER-LIVE')

    @patch('store.views.mongo_connected', True)
    @patch('store.views.otp_collection')
    @patch('store.views.OTPRateThrottle.allow_request', return_value=True)
    def test_customer_otp_verification_returns_signed_customer_token(self, _allow_request, otp_collection):
        import hashlib
        import hmac
        from datetime import datetime, timedelta
        from django.conf import settings
        from store.views import customer_signer

        phone = '9876543210'
        otp = '2468'
        digest = hmac.new(
            settings.SECRET_KEY.encode('utf-8'),
            f'{phone}:{otp}'.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        otp_collection.find_one.return_value = {
            'phone': phone,
            'otp_digest': digest,
            'attempts': 0,
            'expires_at': datetime.utcnow() + timedelta(minutes=5),
        }
        otp_collection.delete_one.return_value.deleted_count = 1

        response = self.client.post(
            reverse('customer_verify_otp'),
            data={'phone': phone, 'otp': otp},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        token = response.json()['token']
        self.assertEqual(
            json.loads(customer_signer.unsign(token)),
            {'role': 'customer', 'phone': phone},
        )
        otp_collection.delete_one.assert_called_once_with({'phone': phone})

    @patch('store.views.mongo_connected', True)
    @patch('store.views.otp_collection')
    @patch('store.views.users_col.update_one')
    @patch('store.views.OTPRateThrottle.allow_request', return_value=True)
    def test_customer_can_reset_pin_once_with_phone_otp(
        self, _allow_request, update_user, otp_collection
    ):
        import hashlib
        import hmac
        from datetime import datetime, timedelta
        from django.conf import settings
        from store.views import check_password

        phone = '9876543210'
        otp = '2468'
        digest = hmac.new(
            settings.SECRET_KEY.encode('utf-8'),
            f'{phone}:{otp}'.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        otp_collection.find_one.side_effect = [
            {
                'phone': phone,
                'otp_digest': digest,
                'attempts': 0,
                'expires_at': datetime.utcnow() + timedelta(minutes=5),
            },
            None,
        ]
        otp_collection.delete_one.return_value.deleted_count = 1
        update_user.return_value.matched_count = 1

        response = self.client.post(
            reverse('customer_reset_pin'),
            data={'phone': phone, 'otp': otp, 'new_pin': '1357'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertTrue(check_password(
            '1357',
            update_user.call_args.args[1]['$set']['pin_hash'],
        ))
        self.assertNotIn('new_pin', update_user.call_args.args[1]['$set'])

        reused_otp_response = self.client.post(
            reverse('customer_reset_pin'),
            data={'phone': phone, 'otp': otp, 'new_pin': '4321'},
        )
        self.assertEqual(reused_otp_response.status_code, 400)
        self.assertEqual(update_user.call_count, 1)

    @patch('store.views.mongo_connected', True)
    @patch('store.views.otp_collection')
    @patch('store.views.users_col.update_one')
    @patch('store.views.OTPRateThrottle.allow_request', return_value=True)
    def test_customer_pin_reset_rejects_invalid_pin_without_consuming_otp(
        self, _allow_request, update_user, otp_collection
    ):
        response = self.client.post(
            reverse('customer_reset_pin'),
            data={'phone': '9876543210', 'otp': '2468', 'new_pin': '12'},
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
        otp_collection.find_one.assert_not_called()
        update_user.assert_not_called()


class DeliveryZoneTests(TestCase):
    def test_delivery_radius_is_five_km(self):
        from store.views import MAX_DELIVERY_RADIUS_KM
        self.assertEqual(MAX_DELIVERY_RADIUS_KM, 5.0)

    @patch('store.views.fetch_clean_address', return_value=('Chandi Sthan, Gaya', '823001'))
    @patch('store.views.calculate_distance_km')
    def test_five_km_delivery_radius_boundary(self, calculate_distance, _lookup_area):
        calculate_distance.return_value = 5.0
        response = self.client.post(
            '/api/auto-location/',
            data=json.dumps({'lat': 24.589876, 'lng': 84.728622}),
            content_type='application/json',
        )
        self.assertTrue(response.json()['deliverable'])

        calculate_distance.return_value = 5.0001
        response = self.client.post(
            '/api/auto-location/',
            data=json.dumps({'lat': 24.589876, 'lng': 84.728622}),
            content_type='application/json',
        )
        self.assertFalse(response.json()['deliverable'])

    @patch('store.views.fetch_clean_address', return_value=('Chandi Sthan, Gaya', '823001'))
    @patch('store.views.calculate_distance_km')
    def test_ten_minute_zone_ends_at_one_point_five_km(self, calculate_distance, _lookup_area):
        for distance, expected_zone, expected_eta in (
            (1.5, 'EXPRESS', '10-15 mins'),
            (1.5001, 'FAST', '20-25 mins'),
        ):
            with self.subTest(distance=distance):
                calculate_distance.return_value = distance
                response = self.client.post(
                    '/api/auto-location/',
                    data=json.dumps({'lat': 24.589876, 'lng': 84.728622}),
                    content_type='application/json',
                )
                self.assertTrue(response.json()['deliverable'])
                self.assertEqual(response.json()['zone'], expected_zone)
                self.assertEqual(response.json()['eta'], expected_eta)

    def test_allowed_pincode_returns_a_verifiable_location_token(self):
        response = self.client.post(
            '/api/check-location/',
            data=json.dumps({'pincode': '823001'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result['deliverable'])
        from store.views import verify_order_location_token
        is_valid, location = verify_order_location_token(result['location_token'])
        self.assertTrue(is_valid)
        self.assertEqual(location['pincode'], '823001')
        self.assertEqual(location['distance_km'], location['distance'])

    @patch('store.views.fetch_clean_address', return_value=('Chandi Sthan, Gaya', '823001'))
    def test_gps_zone_returns_eta_and_signed_token(self, _lookup_area):
        response = self.client.post(
            '/api/auto-location/',
            data=json.dumps({'lat': 24.589876, 'lng': 84.728622}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result['deliverable'])
        self.assertEqual(result['eta'], '10-15 mins')
        self.assertIn('location_token', result)
        from store.views import verify_order_location_token
        is_valid, location = verify_order_location_token(result['location_token'])
        self.assertTrue(is_valid)
        self.assertEqual(location['pincode'], '823001')

    def test_auto_location_rejects_coordinates_outside_india(self):
        response = self.client.post(
            '/api/auto-location/',
            data=json.dumps({'lat': 0, 'lng': 0}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['deliverable'])
