import math
import hashlib
import hmac
import json
import logging
import os
import re
import random
import urllib.error
import urllib.request
from datetime import datetime
from functools import wraps
import uuid
from bson import ObjectId
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.shortcuts import render
from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .db import mongo_connected, products_col, orders_col, users_col

logger = logging.getLogger(__name__)
location_signer = TimestampSigner(salt="mincart-gaya-zone-v1")
customer_auth_signer = TimestampSigner(salt="mincard-customer-auth-v1")
CUSTOMER_AUTH_TOKEN_AGE_SECONDS = 7 * 24 * 60 * 60
CUSTOMER_LOGIN_ATTEMPT_LIMIT = 5
CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS = 15 * 60
COIN_VALUE_RUPEES = 0.5
ADMIN_PASSWORD = os.environ.get("MINcard_ADMIN_PASSWORD","himudra@123")
admin_signer = TimestampSigner(salt="mincard-owner-admin-salt")
ADMIN_LOGIN_ATTEMPT_LIMIT = 5
ADMIN_LOGIN_ATTEMPT_WINDOW_SECONDS = 15 * 60


def _admin_login_rate_limit_key(request):
    remote_ip = request.META.get("REMOTE_ADDR", "unknown")
    return "admin-login:" + hashlib.sha256(remote_ip.encode("utf-8")).hexdigest()


def _admin_login_is_rate_limited(request):
    return int(cache.get(_admin_login_rate_limit_key(request), 0)) >= ADMIN_LOGIN_ATTEMPT_LIMIT


def _record_admin_login_failure(request):
    key = _admin_login_rate_limit_key(request)
    if not cache.add(key, 1, timeout=ADMIN_LOGIN_ATTEMPT_WINDOW_SECONDS):
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=ADMIN_LOGIN_ATTEMPT_WINDOW_SECONDS)


def admin_required(view_func):
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return Response(
                {"success": False, "message": "Unauthorized: Admin token missing."},
                status=401,
            )

        token = auth_header.split(" ", 1)[1].strip()
        try:
            raw_payload = admin_signer.unsign(token, max_age=43200)
            data = json.loads(raw_payload)
            if not isinstance(data, dict) or data.get("role") != "owner_admin":
                return Response({"success": False, "message": "Invalid admin role."}, status=403)
        except SignatureExpired:
            return Response(
                {"success": False, "message": "Session expire ho gaya hai. Dobara login karein."},
                status=401,
            )
        except (BadSignature, json.JSONDecodeError):
            return Response({"success": False, "message": "Invalid security token."}, status=401)

        return view_func(request, *args, **kwargs)

    return wrapped_view


def _customer_login_rate_limit_keys(phone, remote_ip):
    return [
        "customer-login:" + scope + ":" + hashlib.sha256(value.encode("utf-8")).hexdigest()
        for scope, value in (("phone", phone), ("ip", remote_ip))
    ]


def _customer_login_is_rate_limited(phone, remote_ip):
    return any(
        int(cache.get(key, 0)) >= CUSTOMER_LOGIN_ATTEMPT_LIMIT
        for key in _customer_login_rate_limit_keys(phone, remote_ip)
    )


def _record_customer_login_failure(phone, remote_ip):
    for key in _customer_login_rate_limit_keys(phone, remote_ip):
        if not cache.add(key, 1, timeout=CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS):
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, timeout=CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS)


def _normalize_phone(phone):
    return re.sub(r"\D", "", str(phone or ""))


def _get_or_create_wallet(phone):
    wallet = users_col.find_one({"phone": phone})
    if wallet:
        return wallet
    wallet = {
        "phone": phone,
        "coin_balance": 0,
        "coin_transactions": [],
        "created_at": datetime.utcnow().isoformat()
    }
    users_col.insert_one(wallet)
    return wallet


def _wallet_payload(phone):
    wallet = _get_or_create_wallet(phone)
    balance = round(float(wallet.get("coin_balance", 0)), 2)
    transactions = list(reversed(wallet.get("coin_transactions", [])))
    return {
        "phone": phone,
        "coin_balance": balance,
        "equivalent_value": round(balance * COIN_VALUE_RUPEES + 1e-9, 2),
        "coin_transactions": transactions
    }


def _add_coins(phone, amount, description, reference_id=None):
    wallet = _get_or_create_wallet(phone)
    transaction = {
        "amount": amount,
        "description": description,
        "reference_id": reference_id,
        "created_at": datetime.utcnow().isoformat()
    }
    users_col.update_one(
        {"phone": phone},
        {
            "$inc": {"coin_balance": amount},
            "$push": {"coin_transactions": transaction}
        }
    )
    return round(float(wallet.get("coin_balance", 0)) + amount, 2)


# Home Page Render karne ke liye (Option B se)
def home(request):
    return render(request, 'index.html', {
        'razorpay_key_id': os.getenv('RAZORPAY_KEY_ID', ''),
    })


# API 1: Database se saare products lana
@api_view(['GET'])
def get_products(request):
    if not mongo_connected:
        return Response(
            {"status": "error", "message": "MongoDB is unavailable; check backend/.env."},
            status=503,
        )

    category = request.GET.get('category')
    query = {"category": category} if category else {}

    products = []
    for item in products_col.find(query):
        item["_id"] = str(item["_id"])
        products.append(item)

    return Response({"status": "success", "products": products})


@api_view(["POST"])
def admin_login(request):
    if not ADMIN_PASSWORD:
        return Response(
            {"success": False, "message": "Admin password is not configured."},
            status=503,
        )

    password = str(request.data.get("password", ""))
    if not password:
        return Response({"success": False, "message": "Password dalein."}, status=400)
    if _admin_login_is_rate_limited(request):
        return Response(
            {"success": False, "message": "Bahut attempts hue. 15 minute baad dobara try karein."},
            status=429,
        )

    if hmac.compare_digest(password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")):
        cache.delete(_admin_login_rate_limit_key(request))
        token = admin_signer.sign(json.dumps({"role": "owner_admin"}))
        return Response({
            "success": True,
            "token": token,
            "message": "Admin login successful!",
        })

    _record_admin_login_failure(request)
    return Response({"success": False, "message": "Galat Admin Password!"}, status=401)


@api_view(["POST"])
@admin_required
def admin_add_product(request):
    data = request.data
    name = str(data.get("name", "")).strip()
    hindi_name = str(data.get("hindi_name", "")).strip()
    category = str(data.get("category", "Groceries")).strip()
    image_url = str(data.get("image_url", "")).strip()

    try:
        price = float(data.get("price", 0))
        mrp = float(data.get("mrp", price))
        stock = int(data.get("stock", 0))
    except (ValueError, TypeError):
        return Response(
            {"success": False, "message": "Price aur Stock sahi numbers mein dalein."},
            status=400,
        )

    if not name or not math.isfinite(price) or price <= 0 or stock < 0:
        return Response(
            {"success": False, "message": "Product ka naam, sahi price (>0) aur stock zaroori hai."},
            status=400,
        )
    if not math.isfinite(mrp):
        return Response({"success": False, "message": "MRP sahi number mein dalein."}, status=400)

    product_doc = {
        "product_id": f"PRD-{uuid.uuid4().hex[:6].upper()}",
        "name": name,
        "hindi_name": hindi_name,
        "category": category,
        "price": price,
        "mrp": mrp if mrp >= price else price,
        "stock": stock,
        "image_url": image_url,
        "in_stock": stock > 0,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    result = products_col.insert_one(product_doc)
    product_doc["_id"] = str(result.inserted_id)
    return Response(
        {"success": True, "product": product_doc, "message": "Product add ho gaya!"},
        status=201,
    )


@api_view(["PUT", "DELETE"])
@admin_required
def admin_update_delete_product(request, product_id):
    product_query = {"product_id": product_id}
    existing = products_col.find_one(product_query)
    if not existing:
        product_query = {
            "_id": ObjectId(product_id) if ObjectId.is_valid(product_id) else product_id
        }
        existing = products_col.find_one(product_query)
    if not existing:
        return Response({"success": False, "message": "Product nahi mila."}, status=404)

    if request.method == "DELETE":
        products_col.delete_one(product_query)
        return Response({"success": True, "message": "Product delete ho gaya."})

    data = request.data
    update_fields = {"updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    if "name" in data and str(data["name"]).strip():
        update_fields["name"] = str(data["name"]).strip()
    if "hindi_name" in data:
        update_fields["hindi_name"] = str(data["hindi_name"]).strip()
    if "category" in data and str(data["category"]).strip():
        update_fields["category"] = str(data["category"]).strip()
    if "image_url" in data:
        update_fields["image_url"] = str(data["image_url"]).strip()

    try:
        if "price" in data:
            price = float(data["price"])
            if not math.isfinite(price) or price <= 0:
                return Response(
                    {"success": False, "message": "Price 0 se zyada hona chahiye."},
                    status=400,
                )
            update_fields["price"] = price
        if "mrp" in data:
            mrp = float(data["mrp"])
            if not math.isfinite(mrp):
                return Response({"success": False, "message": "MRP sahi number mein dalein."}, status=400)
            update_fields["mrp"] = mrp
        if "stock" in data:
            stock = int(data["stock"])
            if stock < 0:
                return Response(
                    {"success": False, "message": "Stock negative nahi ho sakta."},
                    status=400,
                )
            update_fields["stock"] = stock
            update_fields["in_stock"] = stock > 0
    except (ValueError, TypeError):
        return Response({"success": False, "message": "Invalid number format."}, status=400)

    products_col.update_one(product_query, {"$set": update_fields})
    return Response({"success": True, "message": "Product update ho gaya!"})


@api_view(["GET"])
@admin_required
def admin_get_orders(request):
    orders = list(orders_col.find({}))
    orders.sort(key=lambda order: str(order.get("_id", "")), reverse=True)
    for order in orders:
        order.setdefault("order_id", str(order.get("_id", "")))
        if "order_status" not in order and order.get("status"):
            order["order_status"] = order["status"]
        order.pop("_id", None)
    return Response({"success": True, "orders": orders})


@api_view(["POST"])
@admin_required
def admin_update_order_status(request, order_id):
    allowed_statuses = [
        "Order Placed", "Packed", "Out for Delivery", "Delivered", "Cancelled",
        "PLACED", "CONFIRMED",
    ]
    allowed_payments = [
        "Pending", "QR_Verification_Pending", "Paid", "Failed",
        "PENDING", "COD_PENDING", "PENDING_VERIFICATION", "Pending (COD)",
    ]

    new_status = request.data.get("order_status")
    new_payment = request.data.get("payment_status")
    update_fields = {}

    if new_status:
        if new_status not in allowed_statuses:
            return Response({"success": False, "message": "Invalid order status."}, status=400)
        update_fields["order_status"] = new_status

    if new_payment:
        if new_payment not in allowed_payments:
            return Response({"success": False, "message": "Invalid payment status."}, status=400)
        update_fields["payment_status"] = new_payment

    if not update_fields:
        return Response(
            {"success": False, "message": "Koi update data nahi bheja gaya."},
            status=400,
        )

    order_query = {"order_id": order_id}
    existing = orders_col.find_one(order_query)
    if not existing:
        order_query = {
            "_id": ObjectId(order_id) if ObjectId.is_valid(order_id) else order_id
        }
        existing = orders_col.find_one(order_query)
    if not existing:
        return Response({"success": False, "message": "Order ID nahi mila."}, status=404)

    if new_status and "status" in existing:
        update_fields["status"] = new_status
    result = orders_col.update_one(order_query, {"$set": update_fields})
    if result.matched_count == 0:
        return Response({"success": False, "message": "Order ID nahi mila."}, status=404)

    return Response({"success": True, "message": f"Order {order_id} update ho gaya!"})


# API 2: Secure Order Create karna (Asli price database se calculate hoga)
@api_view(['POST'])
def create_order(request):
    data = request.data
    valid_location, location_data = verify_order_location_token(data.get("location_token"))
    if not valid_location:
        return Response({"error": location_data}, status=400)

    items = data.get("items", [])
    customer_name = data.get("customer_name", "")
    customer_phone = data.get("phone")
    address = data.get("address")
    payment_method = data.get("payment_method", "COD")
    use_coins = bool(data.get("use_coins", False))
    try:
        requested_coins = float(data.get("coins_to_use", 0) or 0)
    except (TypeError, ValueError):
        return Response({"error": "Invalid MinCoins amount"}, status=400)

    if not items or not customer_phone or not address:
        return Response({"error": "Items, phone aur address zaroori hai"}, status=400)

    total_amount = 0
    verified_items = []

    for item in items:
        try:
            product_id = ObjectId(item["product_id"])
        except Exception:
            return Response({"error": "Galat product ID hai"}, status=400)

        product = products_col.find_one({"_id": product_id})
        if not product:
            return Response({"error": "Product database mein nahi mila"}, status=404)

        qty = int(item.get("qty", 1))
        if qty <= 0:
            continue

        asli_price = float(product["price"])
        total_amount += asli_price * qty

        verified_items.append({
            "product_id": str(product["_id"]),
            "name": product["name"],
            "price": asli_price,
            "qty": qty
        })

    if not verified_items:
        return Response({"error": "Koi valid item nahi hai"}, status=400)

    phone = _normalize_phone(customer_phone)
    if not phone:
        return Response({"error": "Valid phone number required for MinCoins wallet"}, status=400)

    wallet = _get_or_create_wallet(phone)
    balance = round(float(wallet.get("coin_balance", 0)), 2)
    coin_discount = 0
    coins_redeemed = 0.0
    if use_coins and balance > 0:
        max_coins_by_amount = max(0, int(total_amount * 8 + 1e-9)) / 4
        requested_quarter_coins = max(0, int(requested_coins * 4 + 1e-9)) / 4
        available_quarter_coins = max(0, int(balance * 4 + 1e-9)) / 4
        coins_redeemed = min(requested_quarter_coins, available_quarter_coins, max_coins_by_amount)
        coin_discount = round(coins_redeemed * COIN_VALUE_RUPEES + 1e-9, 2)

    payable_amount = round(max(0, total_amount - coin_discount), 2)

    order_doc = {
        "customer_name": customer_name,
        "customer_phone": phone,
        "address": address,
        "items": verified_items,
        "total_amount": total_amount,
        "payable_amount": payable_amount,
        "coin_discount": coin_discount,
        "coins_redeemed": coins_redeemed,
        "delivery_location": {
            "area": location_data.get("area"),
            "pincode": location_data.get("pincode"),
            "distance_km": location_data.get("distance"),
            "eta": location_data.get("eta"),
            "lat": location_data.get("lat"),
            "lng": location_data.get("lng"),
        },
        "payment_method": payment_method,
        "payment_status": "COD_PENDING" if payment_method == "COD" else "PENDING",
        "order_status": "CONFIRMED" if payment_method == "COD" else "PLACED",
        "created_at": datetime.utcnow().isoformat()
    }

    result = orders_col.insert_one(order_doc)
    users_col.update_one(
        {"phone": phone},
        {"$set": {"name": customer_name, "house_address": address}},
        upsert=True,
    )

    if coins_redeemed:
        users_col.update_one(
            {"phone": phone},
            {
                "$inc": {"coin_balance": -coins_redeemed},
                "$push": {
                    "coin_transactions": {
                        "amount": -coins_redeemed,
                        "description": f"-{coins_redeemed} coins redeemed for Order #{str(result.inserted_id)}",
                        "reference_id": str(result.inserted_id),
                        "created_at": datetime.utcnow().isoformat()
                    }
                }
            }
        )

    reward_coins = 0
    if payment_method == "COD" or payment_method not in ("PhonePe", "Paytm", "UPI (GPay/QR)", "UPI_MANUAL"):
        reward_coins = random.randint(2, 5)
        _add_coins(phone, reward_coins, f"+{reward_coins} coins from Order #{str(result.inserted_id)}", str(result.inserted_id))

    wallet_payload = _wallet_payload(phone)

    return Response({
        "status": "success",
        "order_id": str(result.inserted_id),
        "total_amount": total_amount,
        "payable_amount": payable_amount,
        "coin_discount": coin_discount,
        "coins_redeemed": coins_redeemed,
        "coins_earned": reward_coins,
        "wallet": wallet_payload
    }, status=201)


# API 3: Order ID se live status check karna
@api_view(['GET'])
def get_order_status(request, order_id):
    try:
        obj_id = ObjectId(order_id)
    except Exception:
        return Response({"error": "Galat order ID hai"}, status=400)

    order = orders_col.find_one({"_id": obj_id})
    if not order:
        return Response({"error": "Order nahi mila"}, status=404)

    order["_id"] = str(order["_id"])
    return Response({"status": "success", "order": order})


@api_view(['POST'])
def submit_upi_utr(request):
    order_id = request.data.get("order_id")
    utr = str(request.data.get("utr", "")).strip()

    # 1. Check: Order ID aur 12-digit numeric UTR valid hai ya nahi
    if not order_id or not re.fullmatch(r"\d{12}", utr):
        return Response(
            {"error": "Kripya sahi 12-digit numeric UTR number daalein."},
            status=400
        )

    # 2. Check: Kya ye UTR pehle kisi aur order mein use ho chuka hai? (Fraud Prevention)
    existing_utr = orders_col.find_one({"utr_number": utr})
    if existing_utr:
        return Response(
            {"error": "Ye UTR number pehle hi use ho chuka hai!"},
            status=400
        )

    # 3. Check: Order database mein exist karta hai aur abhi PENDING hai
    try:
        order = orders_col.find_one({"_id": ObjectId(order_id)})
    except Exception:
        return Response({"error": "Invalid Order ID"}, status=400)

    if not order:
        return Response({"error": "Order nahi mila"}, status=404)

    if order.get("payment_status") != "PENDING":
        return Response({"error": "Is order ka payment pehle hi submit ho chuka hai."}, status=400)

    # 4. UTR save karein (Status ko PENDING_VERIFICATION rakhein, PAID nahi)
    orders_col.update_one(
        {"_id": ObjectId(order_id)},
        {"$set": {
            "payment_method": "UPI_MANUAL",
            "utr_number": utr,
            "payment_status": "PENDING_VERIFICATION",
            "utr_submitted_at": datetime.utcnow().isoformat()
        }}
    )

    phone = _normalize_phone(order.get("customer_phone"))
    if phone and not order.get("coins_earned"):
        coins_earned = random.randint(2, 5)
        _add_coins(phone, coins_earned, f"+{coins_earned} coins from Order #{order_id}", order_id)
        orders_col.update_one(
            {"_id": ObjectId(order_id)},
            {"$set": {"coins_earned": coins_earned}}
        )

    return Response({
        "status": "success",
        "message": "UTR submit ho gaya! Verification ke baad aapka order confirm ho jayega."
    })


@api_view(['GET'])
def get_coin_wallet(request):
    phone = _normalize_phone(request.GET.get("phone", ""))
    if not phone:
        return Response({"error": "Phone number required"}, status=400)
    return Response({"status": "success", **_wallet_payload(phone)})


@api_view(['POST'])
def reward_game(request):
    phone = _normalize_phone(request.data.get("phone"))
    game = str(request.data.get("game", "mini-game")).strip()[:80]
    completion_id = str(request.data.get("completion_id", "")).strip()
    try:
        score = int(request.data.get("score", 0) or 0)
    except (TypeError, ValueError):
        score = 0
    try:
        moves = int(request.data.get("moves", 0) or 0)
    except (TypeError, ValueError):
        moves = 0
    try:
        pairs = int(request.data.get("pairs", 0) or 0)
    except (TypeError, ValueError):
        pairs = 0

    if not phone:
        return Response({"error": "Phone number required"}, status=400)
    game_rules = {
        "Catch the Grocery": score >= 15,
        "Memory Match": pairs == 6 and 0 < moves <= 9,
        "10s Tap Rush": score >= 11,
    }
    if game not in game_rules:
        return Response({"error": "Unsupported game"}, status=400)
    if not game_rules[game]:
        return Response({
            "status": "success",
            "coins_earned": 0,
            "reason": "Game requirement not met",
            "wallet": _wallet_payload(phone)
        })

    if completion_id:
        existing_wallet = users_col.find_one({"phone": phone})
        already_rewarded = any(
            transaction.get("reference_id") == completion_id
            for transaction in (existing_wallet or {}).get("coin_transactions", [])
        )
        if already_rewarded:
            return Response({"status": "success", "coins_earned": 0, "wallet": _wallet_payload(phone)})

    coins = 0.25
    _add_coins(phone, coins, f"+{coins} coins from {game}", completion_id or None)
    return Response({
        "status": "success",
        "coins_earned": coins,
        "wallet": _wallet_payload(phone)
    })


# Chandi Sthan, Gaya, Bihar (823001)
STORE_LAT = 24.589876
STORE_LNG = 84.728622
STORE_PINCODE = "823001"
EXPRESS_RADIUS_KM = 2.0      # 0 se 2 km: 10-15 mins delivery
MAX_DELIVERY_RADIUS_KM = 3.0 # 2 se 3 km: 20-25 mins delivery


def calculate_distance_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(R * c, 2)


def fetch_clean_address(lat, lng):
    url = f"https://nominatim.openstreetmap.org/reverse?format=json&lat={lat}&lon={lng}&zoom=18&addressdetails=1"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "MinCartGaya/2.0 (support@mincart.in)"}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        logger.warning("Reverse geocoding failed (%s).", type(exc).__name__)
        return "Gaya Local Area", STORE_PINCODE

    address = data.get("address", {}) if isinstance(data, dict) else {}
    if not isinstance(address, dict):
        logger.warning("Reverse geocoding returned an invalid address.")
        return "Gaya Local Area", STORE_PINCODE

    pincode = address.get("postcode") or STORE_PINCODE
    locality = (
        address.get("neighbourhood")
        or address.get("suburb")
        or address.get("road")
        or address.get("village")
        or address.get("town")
        or "Chandi Sthan Area"
    )
    city = address.get("city") or address.get("state_district") or "Gaya"
    locality = str(locality)
    city = str(city)
    clean_area = f"{locality}, {city}" if locality.lower() != city.lower() else city
    return clean_area, str(pincode)


def _detect_coordinate_zone(lat, lng):
    if (
        not math.isfinite(lat)
        or not math.isfinite(lng)
        or not 6.0 <= lat <= 38.0
        or not 68.0 <= lng <= 98.0
    ):
        return Response({"deliverable": False, "message": "Invalid location coordinates."}, status=400)

    lat = round(lat, 6)
    lng = round(lng, 6)
    distance = calculate_distance_km(STORE_LAT, STORE_LNG, lat, lng)
    area, pincode = fetch_clean_address(lat, lng)
    if distance > MAX_DELIVERY_RADIUS_KM:
        return Response({
            "deliverable": False,
            "area": area,
            "pincode": pincode,
            "distance_km": distance,
            "message": f"Abhi sirf Chandi Sthan se {MAX_DELIVERY_RADIUS_KM} km ke andar delivery chalu hai (Aapki doori: {distance} km)."
        })

    delivery_time = "10-15 mins" if distance <= EXPRESS_RADIUS_KM else "20-25 mins"
    location_data = {
        "mode": "gps",
        "lat": lat,
        "area": area,
        "pincode": pincode,
        "lng": lng,
        "distance": distance,
        "eta": delivery_time,
        "zone": "EXPRESS" if distance <= EXPRESS_RADIUS_KM else "FAST",
    }
    secure_token = location_signer.sign(json.dumps(location_data))

    return Response({
        "deliverable": True,
        "area": area,
        "pincode": pincode,
        "distance_km": distance,
        "eta": delivery_time,
        "zone": location_data["zone"],
        "location_token": secure_token,
        "message": f"Delivery available in {delivery_time}",
    })


@api_view(["POST"])
def auto_detect_zone(request):
    lat = request.data.get("lat")
    lng = request.data.get("lng")
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return Response({"deliverable": False, "message": "Valid GPS coordinates nahi mile."}, status=400)
    return _detect_coordinate_zone(lat, lng)


@api_view(["POST"])
def check_delivery_zone(request):
    lat = request.data.get("lat")
    lng = request.data.get("lng")
    pincode = str(request.data.get("pincode", "")).strip()

    if lat is not None or lng is not None:
        try:
            lat = float(lat)
            lng = float(lng)
        except (TypeError, ValueError):
            return Response({"deliverable": False, "message": "Valid GPS coordinates nahi mile."}, status=400)
        return _detect_coordinate_zone(lat, lng)

    if pincode:
        if pincode == STORE_PINCODE:
            location_data = {
                "mode": "pincode",
                "area": f"Pincode {pincode}",
                "pincode": pincode,
            }
            return Response({
                "deliverable": True,
                "location_token": location_signer.sign(json.dumps(location_data)),
                "message": f"Pincode {pincode} par delivery available hai!"
            })
        else:
            return Response({
                "deliverable": False,
                "message": f"Sorry, pincode {pincode} par abhi delivery chalu nahi hai."
            })

    return Response({"deliverable": False, "message": "Kripya map par pin set karein ya pincode dalein."}, status=400)


def verify_order_location_token(token):
    if not isinstance(token, str) or not token:
        return False, "Delivery location confirm karein."
    try:
        raw_data = location_signer.unsign(token, max_age=3600)
    except (BadSignature, SignatureExpired):
        return False, "Location expire ya tamper hui hai. Kripya location refresh karein."

    try:
        location_data = json.loads(raw_data)
    except json.JSONDecodeError:
        return False, "Location token invalid hai. Kripya location refresh karein."
    if not isinstance(location_data, dict):
        return False, "Location token invalid hai. Kripya location refresh karein."

    if location_data.get("mode") == "pincode":
        if location_data.get("pincode") == STORE_PINCODE:
            return True, location_data
        return False, "Pincode delivery zone se bahar hai."

    if location_data.get("mode") != "gps":
        return False, "Location token invalid hai. Kripya location refresh karein."
    try:
        lat = float(location_data["lat"])
        lng = float(location_data["lng"])
        distance = float(location_data["distance"])
    except (KeyError, TypeError, ValueError):
        return False, "Location token invalid hai. Kripya location refresh karein."

    if (
        not math.isfinite(lat)
        or not math.isfinite(lng)
        or not math.isfinite(distance)
        or not -90 <= lat <= 90
        or not -180 <= lng <= 180
    ):
        return False, "Location token invalid hai. Kripya location refresh karein."

    verified_distance = calculate_distance_km(STORE_LAT, STORE_LNG, lat, lng)
    if distance != verified_distance or verified_distance > MAX_DELIVERY_RADIUS_KM:
        return False, "Delivery radius se bahar hai."
    return True, location_data


place_order = create_order


@api_view(["POST"])
def customer_login(request):
    phone = str(request.data.get("phone", "")).strip()
    pin = str(request.data.get("pin", "")).strip()
    name = str(request.data.get("name", "")).strip()[:120]
    house_address = str(request.data.get("house_address", "")).strip()[:500]

    if not re.fullmatch(r"[0-9]{10}", phone):
        return Response(
            {"success": False, "message": "Kripya sahi 10-digit mobile number dalein."},
            status=400,
        )
    if not re.fullmatch(r"[0-9]{4}", pin):
        return Response(
            {"success": False, "message": "PIN exactly 4 digits ka hona chahiye."},
            status=400,
        )

    remote_ip = request.META.get("REMOTE_ADDR", "unknown")
    if _customer_login_is_rate_limited(phone, remote_ip):
        return Response(
            {"success": False, "message": "Bahut attempts hue. 15 minute baad dobara try karein."},
            status=429,
        )

    existing_user = users_col.find_one({"phone": phone})
    pin_hash = existing_user.get("pin_hash") if existing_user else None
    is_new = not bool(pin_hash)

    if pin_hash and not check_password(pin, pin_hash):
        _record_customer_login_failure(phone, remote_ip)
        return Response(
            {"success": False, "message": "Phone number ya PIN sahi nahi hai."},
            status=401,
        )

    now = datetime.utcnow().isoformat()
    updated_name = name or (existing_user or {}).get("name", "")
    updated_address = house_address or (existing_user or {}).get("house_address", "")
    user_updates = {
        "name": updated_name,
        "house_address": updated_address,
        "last_login": now,
    }

    if existing_user:
        if is_new:
            user_updates["pin_hash"] = make_password(pin)
        update_result = users_col.update_one({"phone": phone}, {"$set": user_updates})
        if not update_result.matched_count:
            return Response(
                {"success": False, "message": "Account update nahi ho paya. Dobara try karein."},
                status=409,
            )
    else:
        users_col.insert_one({
            "phone": phone,
            "name": updated_name,
            "house_address": updated_address,
            "pin_hash": make_password(pin),
            "coin_balance": 0,
            "coin_transactions": [],
            "created_at": now,
            "last_login": now,
        })

    auth_token = customer_auth_signer.sign(phone)
    return Response({
        "success": True,
        "is_new": is_new,
        "user": {
            "phone": phone,
            "name": updated_name,
            "house_address": updated_address,
        },
        "auth_token": auth_token,
        "expires_in": CUSTOMER_AUTH_TOKEN_AGE_SECONDS,
        "message": (
            "Min-Card PIN set ho gaya. Dhyan rahe: bina SMS verification ke phone ownership confirm nahi hoti."
            if is_new
            else f"Welcome back{', ' + updated_name if updated_name else ''}!"
        ),
    }, status=201 if is_new else 200)


def _get_orders_for_phone(phone):
    orders = []
    for field in ("phone", "customer_phone"):
        cursor = orders_col.find({field: phone})
        if isinstance(cursor, list):
            orders.extend(cursor)
        else:
            orders.extend(cursor.sort("_id", -1).limit(50))

    unique_orders = {}
    for order in orders:
        order_key = str(order.get("_id", ""))
        unique_orders.setdefault(order_key, order)
    return sorted(
        unique_orders.values(),
        key=lambda order: str(order.get("_id", "")),
        reverse=True,
    )


@api_view(["GET"])
def get_my_orders(request):
    authorization = request.headers.get("Authorization", "")
    auth_token = (
        authorization[7:].strip()
        if authorization.lower().startswith("bearer ")
        else request.query_params.get("auth_token", "")
    )
    if not auth_token:
        return Response(
            {"success": False, "message": "Min-Card mein login karein."},
            status=401,
        )

    try:
        phone = customer_auth_signer.unsign(
            auth_token,
            max_age=CUSTOMER_AUTH_TOKEN_AGE_SECONDS,
        )
    except (BadSignature, SignatureExpired):
        return Response(
            {"success": False, "message": "Login expire ho gaya. Dobara login karein."},
            status=401,
        )
    if not re.fullmatch(r"[0-9]{10}", phone):
        return Response(
            {"success": False, "message": "Min-Card login token invalid hai."},
            status=401,
        )

    orders_list = _get_orders_for_phone(phone)
    for order in orders_list:
        order.pop("_id", None)

    return Response({
        "success": True,
        "orders": orders_list[:50],
    })