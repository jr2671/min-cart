import json
from bson import ObjectId
from django.contrib.auth.hashers import check_password, make_password
from django.core.signing import TimestampSigner
from django.test import TestCase
from django.urls import reverse
from unittest.mock import call, patch

from store.db import _MemoryCollection


def allowed_pincode_location_token():
    return TimestampSigner(salt='mincart-gaya-zone-v1').sign(json.dumps({
        'mode': 'pincode',
        'area': 'Pincode 823001',
        'pincode': '823001',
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
            'price': 240,
        }]

        response = self.client.get(reverse('get_products'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['products'][0]['name'], 'Sample Atta')
        find_products.assert_called_once_with({})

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
        self.assertEqual(response.json()['product']['_id'], '656565656565656565656565')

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


class StoreOrderApiTests(TestCase):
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
    @patch('store.views.products_col.find_one')
    def test_create_order_defaults_to_cod_and_confirms_it(
        self, find_product, insert_order, update_user
    ):
        product_id = ObjectId('656565656565656565656565')
        find_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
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
    @patch('store.views.products_col.find_one')
    def test_create_order_keeps_non_cod_payment_pending(self, find_product, insert_order):
        product_id = ObjectId('656565656565656565656565')
        find_product.return_value = {
            '_id': product_id,
            'name': 'Sample Atta',
            'price': 240,
        }
        insert_order.return_value.inserted_id = ObjectId('656565656565656565656566')

        response = self.client.post(
            '/api/orders/create/',
            data={
                'phone': '9876543210',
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

    @patch('store.views.orders_col.find')
    def test_my_orders_requires_signed_token_and_uses_its_phone(self, find_orders):
        from store.views import customer_auth_signer
        phone = '9876543210'
        token = customer_auth_signer.sign(phone)
        find_orders.side_effect = lambda query: (
            [{'_id': 'order-b', 'order_id': 'B', 'phone': phone}]
            if query == {'phone': phone}
            else [{'_id': 'order-a', 'order_id': 'A', 'customer_phone': phone}]
        )

        unauthorized = self.client.get(reverse('get_my_orders'), {'phone': phone})
        self.assertEqual(unauthorized.status_code, 401)

        response = self.client.get(
            reverse('get_my_orders'),
            {'phone': '0000000000'},
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [order['order_id'] for order in response.json()['orders']],
            ['B', 'A'],
        )
        self.assertNotIn('_id', response.json()['orders'][0])

        query_token_response = self.client.get(
            reverse('get_my_orders'),
            {'auth_token': token, 'phone': '0000000000'},
        )
        self.assertEqual(query_token_response.status_code, 200)


class DeliveryZoneTests(TestCase):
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
