import math
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import random
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from functools import wraps
import uuid
from bson import ObjectId
from django.contrib.auth.hashers import check_password, make_password
from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render
from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from .db import db, mongo_connected, products_col, orders_col, users_col, settings_col

orders_collection = orders_col
products_collection = products_col

PRODUCT_IMAGE_LABELS = ("Front", "Back", "Left", "Right", "Upper")


def _normalize_product_images(images_value, primary_image="", existing_images=None):
    raw_images = images_value
    if isinstance(raw_images, str):
        try:
            raw_images = json.loads(raw_images)
        except (TypeError, ValueError, json.JSONDecodeError):
            raw_images = []

    if raw_images is None:
        raw_images = existing_images or []
    elif not isinstance(raw_images, list):
        raw_images = []

    normalized = []
    canonical_labels = {label.casefold(): label for label in PRODUCT_IMAGE_LABELS}
    canonical_labels["top"] = "Upper"
    for index, item in enumerate(raw_images[:5]):
        if isinstance(item, dict):
            url = str(item.get("url") or item.get("image_url") or item.get("src") or "").strip()
            label = str(item.get("label") or "").strip()
        else:
            url = str(item or "").strip()
            label = ""
        if not url:
            continue
        if not label:
            label = PRODUCT_IMAGE_LABELS[index] if index < len(PRODUCT_IMAGE_LABELS) else f"Angle {index + 1}"
        label = canonical_labels.get(label.casefold(), label)
        normalized.append({"label": label, "url": url})

    primary_image = str(primary_image or "").strip()
    if primary_image:
        normalized = [
            image for image in normalized
            if image["url"] != primary_image and image["label"].casefold() != "front"
        ]
        normalized.insert(0, {"label": "Front", "url": primary_image})

    if not normalized:
        normalized = [{"label": "Front", "url": primary_image}] if primary_image else []

    normalized = normalized[:5]
    return normalized
otp_collection = db["customer_otps"] if db is not None else None
coupon_usage_collection = db["coupon_usage"] if db is not None else None
customer_wallets_collection = db["customer_wallets"] if db is not None else None
settings_collection = db["store_settings"] if db is not None else settings_col
store_settings_collection = db["store_settings"] if db is not None else settings_col

logger = logging.getLogger(__name__)
location_signer = TimestampSigner(salt="mincart-gaya-zone-v1")
customer_auth_signer = TimestampSigner(salt="mincart-customer-auth-v1")
customer_signer = TimestampSigner(salt="mincart-customer-salt")
CUSTOMER_AUTH_TOKEN_AGE_SECONDS = 7 * 24 * 60 * 60
CUSTOMER_OTP_MAX_AGE_SECONDS = 5 * 60
CUSTOMER_OTP_COOLDOWN_SECONDS = 60
CUSTOMER_OTP_MAX_ATTEMPTS = 3
CUSTOMER_LOGIN_ATTEMPT_LIMIT = 5
CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS = 15 * 60
MAX_ORDER_ITEM_QTY = 15
MAX_ORDER_ITEMS = 30

def normalize_product_category(category_name, product_name=""):
    category = str(category_name or "").strip().lower()
    name = str(product_name or "").strip().lower()
    if (
        re.search(r"stationery|notebook|pen|pencil|copy|sticky notes|glue|scissors", name)
        or category in {"stationery", "stationery & copy-pen"}
    ):
        return "Stationery & Copy-Pen"
    if category in {
        "groceries", "grocery", "grocery & kitchen", "groceries & kitchen",
        "grocery & stationery", "kitchen", "dairy", "bread", "milk"
    }:
        return "Groceries & Kitchen"
    if category in {
        "snacks", "snacks & fast food", "snacks & drinks", "drinks", "beverages"
    }:
        return "Snacks & Drinks"
    if category in {"skin care", "hair care", "skin & hair care", "personal care"}:
        return "Skin & Hair Care"
    if category == "hardware":
        return "Hardware"
    return str(category_name or "Other").strip()

COUPON_RULES = {
    "MIN50": {
        "active": True,
        "min_subtotal": 199.0,
        "flat_discount": 50.0,
        "free_delivery": False,
        "first_order_only": True,
        "description": "Flat ₹50 off the first order of ₹199 or more.",
    },
    "FREE10": {
        "active": True,
        "min_subtotal": 99.0,
        "flat_discount": 10.0,
        "free_delivery": True,
        "first_order_only": False,
        "description": "Free delivery and ₹10 off orders of ₹99 or more.",
    },
}

_coupon_usage_index_ready = False
_customer_wallets_index_ready = False


class CouponRateThrottle(AnonRateThrottle):
    rate = "30/min"


def _ensure_coupon_usage_index():
    global _coupon_usage_index_ready
    if _coupon_usage_index_ready:
        return True
    if coupon_usage_collection is None:
        return False
    try:
        coupon_usage_collection.create_index(
            [("phone", 1), ("coupon_code", 1)],
            unique=True,
            name="unique_coupon_per_phone",
        )
    except PyMongoError:
        logger.exception("Could not ensure the unique customer coupon index")
        return False
    _coupon_usage_index_ready = True
    return True


def _ensure_customer_wallets_index():
    global _customer_wallets_index_ready
    if _customer_wallets_index_ready:
        return True
    if customer_wallets_collection is None:
        return False
    try:
        customer_wallets_collection.create_index(
            [("phone", 1)],
            unique=True,
            name="unique_customer_wallet_phone",
        )
    except PyMongoError:
        logger.exception("Could not ensure the unique customer wallet index")
        return False
    _customer_wallets_index_ready = True
    return True


def _lock_coupon_atomically(phone, coupon_code, order_id):
    if not _ensure_coupon_usage_index():
        raise PyMongoError("Coupon usage index is unavailable")
    try:
        coupon_usage_collection.insert_one({
            "phone": phone,
            "coupon_code": coupon_code,
            "order_id": str(order_id),
            "used_at": datetime.utcnow().isoformat(),
        })
    except DuplicateKeyError:
        return False
    return True


def _release_coupon_lock(phone, coupon_code, order_id):
    if not phone or not coupon_code or not order_id:
        return False
    if coupon_usage_collection is None:
        raise PyMongoError("Coupon usage collection is unavailable")
    result = coupon_usage_collection.delete_one({
        "phone": phone,
        "coupon_code": coupon_code,
        "order_id": str(order_id),
    })
    return bool(result.deleted_count)


def _evaluate_coupon(phone, coupon_code, subtotal):
    code = str(coupon_code or "").strip().upper()
    if not code:
        return {
            "valid": True,
            "code": "",
            "discount": 0.0,
            "free_delivery": False,
            "message": "",
        }

    rule = COUPON_RULES.get(code)
    if not rule:
        return {"valid": False, "message": f"Coupon '{code}' invalid hai."}

    saved_settings = settings_collection.find_one({"_id": "main_store_config"})
    saved_coupons = saved_settings.get("coupons", {}) if isinstance(saved_settings, dict) else {}
    saved_coupon = saved_coupons.get(code, {}) if isinstance(saved_coupons, dict) else {}
    is_active = (
        _safe_bool(saved_coupon.get("active"), rule["active"])
        if isinstance(saved_coupon, dict)
        else rule["active"]
    )
    if not is_active:
        return {"valid": False, "message": f"Coupon '{code}' abhi active nahi hai."}

    if not re.fullmatch(r"[6-9]\d{9}", str(phone or "")):
        return {"valid": False, "message": "Coupon use karne ke liye valid mobile number dalein."}

    if subtotal < rule["min_subtotal"]:
        return {
            "valid": False,
            "message": (
                f"{code} ke liye minimum cart total "
                f"₹{rule['min_subtotal']:.0f} hona chahiye."
            ),
        }

    if coupon_usage_collection is None:
        raise PyMongoError("Coupon usage collection is unavailable")
    if coupon_usage_collection.find_one({"phone": phone, "coupon_code": code}):
        return {"valid": False, "message": f"Coupon {code} is number par pehle use ho chuka hai."}

    phone_order_filter = {
        "$and": [
            {"$or": [
                {"customer_phone": phone},
                {"phone": phone},
                {"mobile_normalized": phone},
            ]},
            {"order_status": {"$ne": "Cancelled"}},
            {"order_status": {"$ne": "CANCELLED"}},
            {"status": {"$ne": "Cancelled"}},
            {"status": {"$ne": "CANCELLED"}},
        ],
    }
    prior_coupon_order = orders_col.find_one({
        "$and": [
            phone_order_filter,
            {"coupon_code": code},
        ],
    })
    if prior_coupon_order:
        return {"valid": False, "message": f"Coupon {code} is number par pehle use ho chuka hai."}

    if rule["first_order_only"]:
        prior_order = orders_col.find_one(phone_order_filter)
        if prior_order:
            return {"valid": False, "message": f"Coupon {code} sirf first order ke liye valid hai."}

    return {
        "valid": True,
        "code": code,
        "discount": float(rule["flat_discount"]),
        "free_delivery": bool(rule["free_delivery"]),
        "first_order_only": bool(rule["first_order_only"]),
        "message": f"🎉 {code} applied! Aapki ₹{rule['flat_discount']:.0f} ki bachat hui.",
    }


def _delivery_fee(delivery_speed, amount_after_discounts, free_delivery=False):
    speed = 10 if delivery_speed in (10, "10") else 30
    free_threshold = 299 if speed == 10 else 199
    base_fee = 15 if speed == 10 else 25
    if free_delivery or amount_after_discounts >= free_threshold:
        return 0.0
    return float(base_fee)


class OrderRateThrottle(AnonRateThrottle):
    rate = "10/min"
COIN_VALUE_RUPEES = 0.5
ADMIN_PASSWORD = os.environ.get("MINCART_ADMIN_PASSWORD", "")
admin_signer = TimestampSigner(salt="mincart-owner-admin-salt")
ADMIN_LOGIN_ATTEMPT_LIMIT = 5
ADMIN_LOGIN_ATTEMPT_WINDOW_SECONDS = 15 * 60


def _normalize_delivery_time(value):
    allowed_times = ["10 min", "30 min"]
    return value if value in allowed_times else "30 min"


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


def _customer_login_rate_limit_keys(identity, remote_ip):
    return [
        "customer-login:" + scope + ":" + hashlib.sha256(value.encode("utf-8")).hexdigest()
        for scope, value in (("identity", identity), ("ip", remote_ip))
    ]


def _customer_login_is_rate_limited(identity, remote_ip):
    return any(
        int(cache.get(key, 0)) >= CUSTOMER_LOGIN_ATTEMPT_LIMIT
        for key in _customer_login_rate_limit_keys(identity, remote_ip)
    )


def _record_customer_login_failure(identity, remote_ip):
    for key in _customer_login_rate_limit_keys(identity, remote_ip):
        if not cache.add(key, 1, timeout=CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS):
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, timeout=CUSTOMER_LOGIN_ATTEMPT_WINDOW_SECONDS)


def _normalize_phone(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def _get_or_create_wallet(phone):
    if not _ensure_customer_wallets_index():
        logger.warning("Customer wallet unique index is unavailable")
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


def _apply_wallet_transaction_once(phone, amount, description, reference_id):
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return False
    if not phone or not reference_id or not math.isfinite(amount) or amount == 0:
        return False

    reference_id = str(reference_id)
    _get_or_create_wallet(phone)
    existing_wallet = users_col.find_one({"phone": phone}) or {}
    if any(
        transaction.get("reference_id") == reference_id
        for transaction in existing_wallet.get("coin_transactions", [])
        if isinstance(transaction, dict)
    ):
        return False

    transaction = {
        "amount": amount,
        "description": description,
        "reference_id": reference_id,
        "created_at": datetime.utcnow().isoformat(),
    }
    result = users_col.update_one(
        {
            "phone": phone,
            "coin_transactions.reference_id": {"$ne": reference_id},
        },
        {
            "$inc": {"coin_balance": amount},
            "$push": {"coin_transactions": transaction},
        },
    )
    if result.matched_count:
        return True

    existing_wallet = users_col.find_one({"phone": phone}) or {}
    if any(
        transaction.get("reference_id") == reference_id
        for transaction in existing_wallet.get("coin_transactions", [])
        if isinstance(transaction, dict)
    ):
        return False
    raise PyMongoError("Wallet transaction was not applied")


def _order_wallet_reference(order):
    value = order.get("_id") or order.get("order_id") or order.get("id")
    return str(value) if value is not None else ""


def _order_wallet_query(order, reference_id):
    if order.get("_id") is not None:
        return {"_id": order["_id"]}
    if order.get("order_id") is not None:
        return {"order_id": str(order["order_id"])}
    return {"id": reference_id}


def _credit_earned_coins_on_delivery(order):
    if str(order.get("order_status") or "").casefold() != "delivered":
        return 0

    phone = _normalize_phone(order.get("customer_phone") or order.get("phone"))
    reference_id = _order_wallet_reference(order)
    try:
        earned = float(order.get("coins_earned") or 0)
    except (TypeError, ValueError):
        logger.error("Order %s has an invalid earned coin amount", reference_id)
        return 0
    if not phone or not reference_id or not math.isfinite(earned) or earned <= 0:
        return 0

    credited = _apply_wallet_transaction_once(
        phone,
        earned,
        f"+{earned:g} coins from delivered Order #{reference_id}",
        reference_id,
    )
    order_query = _order_wallet_query(order, reference_id)
    orders_col.update_one(
        {**order_query, "order_status": "Delivered"},
        {"$set": {"coins_credited": True}},
    )
    return earned if credited else 0


def _refund_redeemed_coins_on_cancellation(order):
    phone = _normalize_phone(order.get("customer_phone") or order.get("phone"))
    reference_id = _order_wallet_reference(order)
    try:
        redeemed = float(order.get("coins_redeemed") or 0)
    except (TypeError, ValueError):
        logger.error("Order %s has an invalid redeemed coin amount", reference_id)
        return 0
    if not phone or not reference_id or not math.isfinite(redeemed) or redeemed <= 0:
        return 0

    refunded = _apply_wallet_transaction_once(
        phone,
        redeemed,
        f"+{redeemed:g} redeemed coins refunded for cancelled Order #{reference_id}",
        f"cancel-refund:{reference_id}",
    )
    order_query = _order_wallet_query(order, reference_id)
    orders_col.update_one(
        {**order_query, "order_status": {"$in": ["Cancelled", "CANCELLED", "Canceled", "CANCELED"]}},
        {"$set": {"coins_refunded": True}},
    )
    return redeemed if refunded else 0


# Home Page Render karne ke liye (Option B se)
def home(request):
    return render(request, 'index.html', {
        'razorpay_key_id': os.getenv('RAZORPAY_KEY_ID', ''),
    })


def shop_portal_page(request):
    return render(request, 'shop.html')


def delivery_portal_page(request):
    return render(request, 'delivery.html')


# API 1: Database se saare products lana
@api_view(['GET'])
def get_products(request):
    if not mongo_connected:
        return Response(
            {"status": "error", "message": "MongoDB is unavailable; check backend/.env."},
            status=503,
        )

    category = request.query_params.get("category", "").strip()
    query_filter = (
        {"category": category}
        if category and category.casefold() != "all"
        else {}
    )
    docs = list(products_collection.find(query_filter))
    docs.sort(key=lambda doc: str(doc.get("_id", "")), reverse=True)
    clean_products = []

    for doc in docs:
        product_id = str(
            doc.get("product_id")
            or doc.get("id")
            or doc.get("_id")
            or ""
        )
        if not product_id:
            continue

        stock = _safe_non_negative_int(doc.get("stock", 10), 10)
        in_stock = bool(doc.get("in_stock", True)) and stock > 0
        main_image = str(doc.get("image") or doc.get("image_url") or "").strip()
        images = _normalize_product_images(doc.get("images"), main_image)

        clean_products.append({
            "id": product_id,
            "product_id": product_id,
            "name": doc.get("name") or "Product",
            "hindi_name": str(doc.get("hindi_name") or doc.get("hi") or "")[:200],
            "category": normalize_product_category(
                doc.get("category") or "Groceries",
                doc.get("name") or "Product"
            ),
            "price": float(doc.get("price") or 0),
            "mrp": float(doc.get("mrp") or doc.get("price") or 0),
            "unit": doc.get("unit") or doc.get("weight") or "1 pack",
            "image": main_image,
            "image_url": main_image,
            "images": images,
            "description": doc.get("description") or "",
            "in_stock": bool(in_stock),
            "stock": stock,
            "is_top_deal": bool(doc.get("is_top_deal", False)),
            "delivery_time": _normalize_delivery_time(doc.get("delivery_time")),
        })

    return Response({
        "success": True,
        "status": "success",
        "count": len(clean_products),
        "products": clean_products
    })


@api_view(["POST"])
def scan_product(request):
    image = request.data.get("image")
    if hasattr(image, "read"):
        try:
            image_bytes = image.read()
            mime_type = getattr(image, "content_type", "image/jpeg") or "image/jpeg"
        except Exception:
            logger.exception("Could not read scanner image")
            return Response({"success": False, "error": "Image could not be read."}, status=400)
    elif isinstance(image, str):
        try:
            header, encoded = image.split(",", 1) if "," in image else ("", image)
            mime_type = header.split(";")[0].replace("data:", "") or "image/jpeg"
            image_bytes = base64.b64decode(encoded)
        except Exception:
            return Response({"success": False, "error": "Invalid image data."}, status=400)
    else:
        return Response({"success": False, "error": "A product image is required."}, status=400)

    if not image_bytes or len(image_bytes) > 8 * 1024 * 1024:
        return Response({"success": False, "error": "Image is empty or too large."}, status=400)

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return Response({
            "success": False,
            "error": "Product scanner is not configured.",
        }, status=503)

    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + urllib.parse.quote(model, safe="-_.")
        + ":generateContent"
    )
    payload = {
        "contents": [{
            "parts": [
                {"text": (
                    "Identify the main grocery or household product in this photo. "
                    "Return only a short JSON object with one key: keyword. "
                    "Use a simple store search keyword such as milk, notebook, turmeric, "
                    "LED bulb, or chips. Do not add explanation."
                )},
                {
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    }
                },
            ]
        }],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 80}
    }
    request_obj = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request_obj, timeout=15) as response:
            gemini_data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        logger.exception("Gemini scanner request failed")
        return Response({"success": False, "error": "Product scan service unavailable."}, status=503)

    try:
        text = gemini_data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.I))
        keyword = str(parsed.get("keyword") or "").strip()
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        logger.exception("Gemini scanner returned an invalid response")
        return Response({"success": False, "error": "Product could not be identified."}, status=502)
    if not keyword or len(keyword) > 80:
        return Response({"success": False, "error": "Product could not be identified."}, status=502)

    if not mongo_connected:
        return Response({"success": False, "error": "Product catalog unavailable."}, status=503)
    pattern = re.compile(re.escape(keyword), re.I)
    docs = list(products_collection.find({
        "$or": [
            {"name": pattern},
            {"hi": pattern},
            {"hindi_name": pattern},
            {"category": pattern},
        ]
    }).limit(20))
    matches = []
    for doc in docs:
        product_id = str(doc.get("product_id") or doc.get("id") or doc.get("_id") or "")
        if product_id:
            matches.append({
                "product_id": product_id,
                "name": str(doc.get("name") or "Product"),
                "category": str(doc.get("category") or ""),
                "price": doc.get("price"),
                "unit": str(doc.get("unit") or ""),
            })
    return Response({
        "success": True,
        "detected_keyword": keyword,
        "matches": matches,
    })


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
    images = _normalize_product_images(data.get("images"), image_url)
    if images and not image_url:
        image_url = images[0]["url"]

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
        "images": images,
        "delivery_time": _normalize_delivery_time(data.get("delivery_time")),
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
    update_fields["delivery_time"] = _normalize_delivery_time(data.get("delivery_time"))

    if "name" in data and str(data["name"]).strip():
        update_fields["name"] = str(data["name"]).strip()
    if "hindi_name" in data:
        update_fields["hindi_name"] = str(data["hindi_name"]).strip()
    if "category" in data and str(data["category"]).strip():
        update_fields["category"] = str(data["category"]).strip()
    if "image_url" in data:
        update_fields["image_url"] = str(data["image_url"]).strip()
        update_fields["images"] = _normalize_product_images(
            existing.get("images"),
            update_fields["image_url"],
            existing.get("images"),
        )
    if "images" in data:
        existing_images = existing.get("images") or []
        incoming_primary = str(data.get("image_url") or existing.get("image_url") or existing.get("image") or "").strip()
        normalized_images = _normalize_product_images(data.get("images"), incoming_primary, existing_images)
        update_fields["images"] = normalized_images
        if normalized_images:
            update_fields["image_url"] = normalized_images[0]["url"]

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

    if str(new_status or "").casefold() == "delivered":
        delivered_order = dict(existing)
        delivered_order.update(update_fields)
        try:
            _credit_earned_coins_on_delivery(delivered_order)
        except PyMongoError:
            logger.exception("Could not credit delivery coins for order %s", order_id)
            return Response({
                "success": False,
                "message": "Order delivered ho gaya, lekin reward coins credit nahi ho paye. Retry karein.",
            }, status=503)

    if str(new_status or "").casefold() in {"cancelled", "canceled"}:
        cancelled_order = dict(existing)
        cancelled_order.update(update_fields)
        try:
            _refund_redeemed_coins_on_cancellation(cancelled_order)
        except PyMongoError:
            logger.exception("Could not refund redeemed coins after cancelling order %s", order_id)
            return Response({
                "success": False,
                "message": "Order cancel ho gaya, lekin redeemed coins refund nahi ho paye. Retry karein.",
            }, status=503)

        coupon_code = str(existing.get("coupon_code") or "").strip().upper()
        phone = str(existing.get("customer_phone") or existing.get("phone") or "").strip()
        lock_order_id = existing.get("order_id") or existing.get("_id") or order_id
        if coupon_code and phone:
            try:
                _release_coupon_lock(phone, coupon_code, lock_order_id)
            except PyMongoError:
                logger.exception("Could not release coupon lock after cancelling order %s", order_id)
                return Response({
                    "success": False,
                    "message": "Order cancel ho gaya, lekin coupon release nahi ho paya. Retry karein.",
                }, status=503)

    return Response({"success": True, "message": f"Order {order_id} update ho gaya!"})


def _product_identity_query(product_id):
    alternatives = [
        {"product_id": product_id},
        {"id": product_id},
    ]
    if ObjectId.is_valid(product_id):
        alternatives.append({"_id": ObjectId(product_id)})
    return {"$or": alternatives}


def _rollback_reserved_stock(reserved_items):
    successful = True
    for item in reversed(reserved_items):
        try:
            products_col.update_one(
                item["product_query"],
                {
                    "$inc": {"stock": item["qty"]},
                    "$set": {"in_stock": True},
                },
            )
        except PyMongoError:
            successful = False
            logger.exception(
                "Failed to restore stock for product %s",
                item["product_id"],
            )
    return successful


def _stock_reservation_failure(reserved_items, message, status, code=None):
    if not _rollback_reserved_stock(reserved_items):
        return Response({
            "status": "error",
            "error": "Stock reservation cleanup failed. Please contact support before retrying.",
            "code": "STOCK_ROLLBACK_FAILED",
        }, status=503)
    response_data = {"status": "error", "error": message}
    if code:
        response_data["code"] = code
    return Response(response_data, status=status)


@api_view(["POST"])
@throttle_classes([CouponRateThrottle])
def validate_coupon(request):
    data = request.data
    if not isinstance(data, dict):
        return Response({"success": False, "message": "Invalid coupon request."}, status=400)

    phone = data.get("phone")
    phone = phone.strip() if isinstance(phone, str) else ""
    coupon_code = data.get("coupon_code")
    coupon_code = coupon_code.strip().upper() if isinstance(coupon_code, str) else ""
    raw_items = data.get("items")
    if not re.fullmatch(r"[6-9]\d{9}", phone):
        return Response({
            "success": False,
            "message": "Coupon use karne ke liye valid 10-digit mobile number dalein.",
        }, status=400)
    if not coupon_code or len(coupon_code) > 32:
        return Response({"success": False, "message": "Coupon code dalein."}, status=400)
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > MAX_ORDER_ITEMS:
        return Response({"success": False, "message": "Cart khali hai ya invalid items hain."}, status=400)
    if not mongo_connected:
        return Response({
            "success": False,
            "message": "Coupon service is temporarily unavailable.",
        }, status=503)
    if not _ensure_coupon_usage_index():
        return Response({
            "success": False,
            "message": "Coupon service is temporarily unavailable.",
        }, status=503)

    quantities = {}
    for item in raw_items:
        if not isinstance(item, dict):
            return Response({"success": False, "message": "Invalid cart item."}, status=400)
        product_id = item.get("product_id")
        quantity = item.get("qty")
        if (
            not isinstance(product_id, str)
            or not product_id.strip()
            or len(product_id) > 128
            or isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or quantity < 1
        ):
            return Response({"success": False, "message": "Invalid cart item."}, status=400)
        product_id = product_id.strip()
        quantities[product_id] = quantities.get(product_id, 0) + quantity
        if quantities[product_id] > MAX_ORDER_ITEM_QTY:
            return Response({
                "success": False,
                "message": "Ek item ki maximum quantity 15 ho sakti hai.",
            }, status=400)

    subtotal = 0.0
    try:
        for product_id, quantity in quantities.items():
            product = products_col.find_one(_product_identity_query(product_id))
            stock = _safe_non_negative_int((product or {}).get("stock", 0), 0)
            if (
                not product
                or product.get("in_stock") is False
                or stock < quantity
            ):
                return Response({
                    "success": False,
                    "message": "Cart ka koi item out of stock ya unavailable ho gaya hai.",
                    "stock_changed": True,
                }, status=409)
            try:
                price = float(product["price"])
            except (KeyError, TypeError, ValueError):
                logger.error("Product %s has an invalid price during coupon validation", product_id)
                return Response({
                    "success": False,
                    "message": "Product price unavailable hai. Catalog refresh karein.",
                }, status=503)
            if not math.isfinite(price) or price < 0:
                logger.error("Product %s has an invalid price during coupon validation", product_id)
                return Response({
                    "success": False,
                    "message": "Product price unavailable hai. Catalog refresh karein.",
                }, status=503)
            subtotal = round(subtotal + price * quantity, 2)

        evaluation = _evaluate_coupon(phone, coupon_code, subtotal)
    except PyMongoError:
        logger.exception("Could not validate coupon %s", coupon_code)
        return Response({
            "success": False,
            "message": "Coupon service is temporarily unavailable.",
        }, status=503)

    if not evaluation["valid"]:
        return Response({
            "success": False,
            "coupon_error": True,
            "message": evaluation["message"],
        }, status=400)

    discount = min(subtotal, float(evaluation["discount"]))
    delivery_speed = data.get("delivery_speed", 30)
    delivery_fee = _delivery_fee(
        delivery_speed,
        max(0.0, subtotal - discount),
        evaluation["free_delivery"],
    )
    return Response({
        "success": True,
        "coupon_code": evaluation["code"],
        "subtotal": subtotal,
        "discount": discount,
        "free_delivery": evaluation["free_delivery"],
        "delivery_fee": delivery_fee,
        "total_amount": round(max(0.0, subtotal - discount) + delivery_fee, 2),
        "message": evaluation["message"],
    })


# API 2: Secure order creation with server-owned prices and stock.
@api_view(["POST"])
@throttle_classes([OrderRateThrottle])
def create_order(request):
    try:
        store_open = get_store_open_status()
    except PyMongoError:
        logger.exception("Could not check store status before order placement")
        return Response(
            {"status": "error", "error": "Order service is temporarily unavailable."},
            status=503,
        )
    if not store_open:
        closed_message = "Min-cart store abhi temporarily closed hai. Thodi der baad try karein."
        return Response({
            "success": False,
            "status": "error",
            "error": closed_message,
            "message": closed_message,
        }, status=400)

    data = request.data
    if not isinstance(data, dict):
        return Response({"status": "error", "error": "Invalid order details."}, status=400)

    valid_location, location_data = verify_order_location_token(data.get("location_token"))
    if not valid_location:
        return Response({"status": "error", "error": location_data}, status=400)

    customer_name = data.get("customer_name")
    customer_name = customer_name.strip()[:60] if isinstance(customer_name, str) else ""
    customer_phone = data.get("phone")
    customer_phone = customer_phone.strip() if isinstance(customer_phone, str) else ""
    address = data.get("address", data.get("house_address"))
    address = address.strip()[:200] if isinstance(address, str) else ""
    if len(customer_name) < 2:
        return Response({"status": "error", "error": "Sahi naam dalein."}, status=400)
    if not re.fullmatch(r"[6-9]\d{9}", customer_phone):
        return Response({
            "status": "error",
            "error": "Valid 10-digit Indian mobile number dalein.",
        }, status=400)
    if len(address) < 5:
        return Response({"status": "error", "error": "Poora ghar/gali ka pata dalein."}, status=400)

    payment_method = str(data.get("payment_method", "COD")).strip()
    if payment_method == "Cash on Delivery (COD)":
        payment_method = "COD"
    allowed_payment_methods = {
        "COD", "PhonePe", "Paytm", "UPI (GPay/QR)", "UPI_MANUAL",
        "Net Banking", "Other Payment",
    }
    if payment_method not in allowed_payment_methods:
        return Response({"status": "error", "error": "Unsupported payment method."}, status=400)

    use_coins = data.get("use_coins", False)
    if not isinstance(use_coins, bool):
        return Response({"status": "error", "error": "Invalid MinCoins option."}, status=400)
    try:
        requested_coins = float(data.get("coins_to_use", 0) or 0)
    except (TypeError, ValueError):
        return Response({"status": "error", "error": "Invalid MinCoins amount."}, status=400)
    if not math.isfinite(requested_coins) or requested_coins < 0:
        return Response({"status": "error", "error": "Invalid MinCoins amount."}, status=400)

    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > MAX_ORDER_ITEMS:
        return Response({"status": "error", "error": "Cart is empty or contains invalid items."}, status=400)

    quantities = {}
    for item in raw_items:
        if not isinstance(item, dict):
            return Response({"status": "error", "error": "Invalid cart item."}, status=400)
        product_id = item.get("product_id")
        qty = item.get("qty")
        if not isinstance(product_id, str) or not product_id.strip() or len(product_id) > 128:
            return Response({"status": "error", "error": "Galat product ID hai."}, status=400)
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            return Response({"status": "error", "error": "Invalid item quantity."}, status=400)
        product_id = product_id.strip()
        quantities[product_id] = quantities.get(product_id, 0) + qty
        if quantities[product_id] > MAX_ORDER_ITEM_QTY:
            return Response({
                "status": "error",
                "error": "Ek item ki quantity 1 se 15 ke beech honi chahiye.",
            }, status=400)

    if not mongo_connected:
        return Response(
            {"status": "error", "error": "Order service is temporarily unavailable."},
            status=503,
        )

    raw_coupon_code = data.get("coupon_code", "")
    if not isinstance(raw_coupon_code, str) or len(raw_coupon_code) > 32:
        return Response({"status": "error", "error": "Invalid coupon code."}, status=400)
    coupon_code = raw_coupon_code.strip().upper()

    phone = _normalize_phone(customer_phone)
    try:
        wallet = _get_or_create_wallet(phone)
    except PyMongoError:
        logger.exception("Could not load customer wallet before order placement")
        return Response({"status": "error", "error": "Order service is temporarily unavailable."}, status=503)
    try:
        balance = float(wallet.get("coin_balance", 0))
    except (TypeError, ValueError):
        logger.error("Customer wallet has an invalid coin balance")
        return Response({"status": "error", "error": "Order service is temporarily unavailable."}, status=503)
    if not math.isfinite(balance) or balance < 0:
        logger.error("Customer wallet has an invalid coin balance")
        return Response({"status": "error", "error": "Order service is temporarily unavailable."}, status=503)

    reserved_items = []
    verified_items = []
    subtotal = 0.0
    has_ten_minute_item = False
    for product_id, qty in quantities.items():
        product_query = _product_identity_query(product_id)
        reservation_query = {
            "$and": [
                product_query,
                {"in_stock": {"$ne": False}},
                {"stock": {"$gte": qty}},
            ],
        }
        try:
            product = products_col.find_one_and_update(
                reservation_query,
                {"$inc": {"stock": -qty}},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError:
            logger.exception("Could not reserve stock for product %s", product_id)
            return _stock_reservation_failure(
                reserved_items,
                "Order service is temporarily unavailable.",
                503,
            )

        if not product:
            try:
                available_product = products_col.find_one(product_query)
            except PyMongoError:
                logger.exception("Could not look up unavailable product %s", product_id)
                return _stock_reservation_failure(
                    reserved_items,
                    "Order service is temporarily unavailable.",
                    503,
                )
            product_name = (
                available_product.get("name", "Product")
                if available_product else "Product"
            )
            return _stock_reservation_failure(
                reserved_items,
                f"{product_name} is out of stock or the requested quantity is unavailable.",
                400,
                "OUT_OF_STOCK",
            )

        reserved_items.append({"product_id": product_id, "product_query": product_query, "qty": qty})
        stock_remaining = _safe_non_negative_int(product.get("stock", 0), 0)
        if stock_remaining <= 0:
            try:
                products_col.update_one(
                    product_query,
                    {"$set": {"in_stock": False, "stock": 0}},
                )
            except PyMongoError:
                logger.exception("Could not mark product %s out of stock", product_id)
                return _stock_reservation_failure(
                    reserved_items,
                    "Order service is temporarily unavailable.",
                    503,
                )

        try:
            price = float(product["price"])
        except (KeyError, TypeError, ValueError):
            return _stock_reservation_failure(
                reserved_items,
                "Product price is unavailable. Please refresh the catalog.",
                503,
            )
        if not math.isfinite(price) or price < 0:
            return _stock_reservation_failure(
                reserved_items,
                "Product price is unavailable. Please refresh the catalog.",
                503,
            )
        if _normalize_delivery_time(product.get("delivery_time")) == "10 min":
            has_ten_minute_item = True

        line_total = round(price * qty, 2)
        subtotal = round(subtotal + line_total, 2)
        verified_items.append({
            "product_id": str(product.get("product_id") or product.get("id") or product.get("_id") or product_id),
            "name": str(product.get("name") or "Product")[:120],
            "price": price,
            "qty": qty,
            "line_total": line_total,
        })

    try:
        coupon_evaluation = _evaluate_coupon(phone, coupon_code, subtotal)
    except PyMongoError:
        logger.exception("Could not validate coupon %s", coupon_code)
        return _stock_reservation_failure(
            reserved_items, "Coupon service is temporarily unavailable.", 503
        )
    if not coupon_evaluation["valid"]:
        return _stock_reservation_failure(
            reserved_items,
            coupon_evaluation["message"],
            400,
            "INVALID_COUPON",
        )

    coupon_code = coupon_evaluation["code"]
    coupon_discount = min(subtotal, float(coupon_evaluation["discount"]))
    order_id = ObjectId()
    coupon_locked = False
    if coupon_code:
        try:
            coupon_locked = _lock_coupon_atomically(phone, coupon_code, order_id)
        except PyMongoError:
            logger.exception("Could not reserve coupon %s", coupon_code)
            return _stock_reservation_failure(
                reserved_items, "Coupon service is temporarily unavailable.", 503
            )
        if not coupon_locked:
            return _stock_reservation_failure(
                reserved_items,
                f"Coupon {coupon_code} is number par pehle use ho chuka hai.",
                400,
                "COUPON_ALREADY_USED",
            )

    discounted_subtotal = round(max(0.0, subtotal - coupon_discount), 2)
    balance = round(balance, 2)
    coin_discount = 0.0
    coins_redeemed = 0.0
    if use_coins and balance > 0:
        max_coins_by_amount = max(0, int(discounted_subtotal * 8 + 1e-9)) / 4
        requested_quarter_coins = max(0, int(requested_coins * 4 + 1e-9)) / 4
        available_quarter_coins = max(0, int(balance * 4 + 1e-9)) / 4
        coins_redeemed = min(requested_quarter_coins, available_quarter_coins, max_coins_by_amount)
        coin_discount = round(coins_redeemed * COIN_VALUE_RUPEES + 1e-9, 2)

    payable_before_delivery = round(max(0, discounted_subtotal - coin_discount), 2)
    requested_speed = data.get("delivery_speed", 30)
    delivery_speed = 10 if requested_speed in (10, "10") else 30
    delivery_fee = _delivery_fee(
        delivery_speed,
        payable_before_delivery,
        coupon_evaluation["free_delivery"],
    )
    payable_amount = round(payable_before_delivery + delivery_fee, 2)
    delivery_otp = str(secrets.randbelow(9000) + 1000)
    reward_coins = 0
    if payment_method == "COD" or payment_method not in ("PhonePe", "Paytm", "UPI (GPay/QR)", "UPI_MANUAL"):
        reward_coins = random.randint(2, 5)
    order_doc = {
        "_id": order_id,
        "customer_name": customer_name,
        "customer_phone": phone,
        "mobile_normalized": phone,
        "address": address,
        "items": verified_items,
        "total_amount": subtotal,
        "coupon_code": coupon_code,
        "coupon_discount": coupon_discount,
        "delivery_fee": delivery_fee,
        "payable_amount": payable_amount,
        "coin_discount": coin_discount,
        "coins_redeemed": coins_redeemed,
        "delivery_location": {
            "area": location_data.get("area"),
            "pincode": location_data.get("pincode"),
            "distance_km": location_data.get("distance_km", location_data.get("distance")),
            "eta": location_data.get("eta"),
            "lat": location_data.get("lat"),
            "lng": location_data.get("lng"),
        },
        "payment_method": payment_method,
        "payment_status": "COD_PENDING" if payment_method == "COD" else "PENDING",
        "order_status": "CONFIRMED" if payment_method == "COD" else "PLACED",
        "delivery_otp": delivery_otp,
        "coins_earned": reward_coins,
        "coins_credited": False,
        "order_type": "10 min" if delivery_speed == 10 or has_ten_minute_item else "30 min",
        "created_at": datetime.utcnow().isoformat(),
    }

    try:
        result = orders_col.insert_one(order_doc)
    except PyMongoError:
        logger.exception("Could not save order after stock reservation")
        stock_restored = _rollback_reserved_stock(reserved_items)
        coupon_released = True
        if coupon_locked:
            try:
                _release_coupon_lock(phone, coupon_code, order_id)
            except PyMongoError:
                logger.exception("Could not release coupon after failed order save")
                coupon_released = False
        if not stock_restored or not coupon_released:
            return Response({
                "status": "error",
                "error": "Order save cleanup failed. Please contact support before retrying.",
                "code": "ORDER_SAVE_CLEANUP_FAILED",
            }, status=503)
        return Response({
            "status": "error",
            "error": "Order could not be saved. Please try again.",
        }, status=503)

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
                        "created_at": datetime.utcnow().isoformat(),
                    }
                },
            },
        )

    wallet_payload = _wallet_payload(phone)
    response_data = {
        "success": True,
        "status": "success",
        "order_id": str(result.inserted_id),
        "delivery_otp": delivery_otp,
        "total_amount": subtotal,
        "payable_amount": payable_amount,
        "coupon_code": coupon_code,
        "coupon_discount": coupon_discount,
        "delivery_fee": delivery_fee,
        "coin_discount": coin_discount,
        "coins_redeemed": coins_redeemed,
        "coins_earned": reward_coins,
        "wallet": wallet_payload,
    }
    customer_token = _customer_token_for_verified_phone(request, phone)
    if customer_token:
        response_data["customer_token"] = customer_token
    return Response(response_data, status=201)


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
    phone = _normalize_phone(order.get("customer_phone"))
    update_fields = {
        "payment_method": "UPI_MANUAL",
        "utr_number": utr,
        "payment_status": "PENDING_VERIFICATION",
        "utr_submitted_at": datetime.utcnow().isoformat(),
    }
    if phone and not order.get("coins_earned"):
        update_fields["coins_earned"] = random.randint(2, 5)
        update_fields["coins_credited"] = False
    orders_col.update_one(
        {"_id": ObjectId(order_id)},
        {"$set": update_fields},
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
EXPRESS_RADIUS_KM = 1.5
MAX_DELIVERY_RADIUS_KM = 5.0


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


def fetch_pincode_coordinates(pincode):
    if pincode == STORE_PINCODE:
        return STORE_LAT, STORE_LNG, "Chandi Sthan, Gaya"

    url = (
        "https://nominatim.openstreetmap.org/search?"
        + urllib.parse.urlencode({
            "format": "jsonv2",
            "postalcode": pincode,
            "countrycodes": "in",
            "limit": 1,
            "addressdetails": 1,
        })
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "MinCartGaya/2.0 (support@mincart.in)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            results = json.loads(response.read().decode("utf-8"))
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        logger.warning("Pincode geocoding failed (%s).", type(exc).__name__)
        return None

    if not isinstance(results, list) or not results:
        return None
    result = results[0]
    try:
        lat = float(result["lat"])
        lng = float(result["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    address = result.get("address") or {}
    area = (
        address.get("suburb")
        or address.get("neighbourhood")
        or address.get("city_district")
        or address.get("county")
        or result.get("display_name")
        or f"Pincode {pincode}"
    )
    return lat, lng, str(area)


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
        "distance_km": distance,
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
        if not re.fullmatch(r"\d{6}", pincode):
            return Response({
                "deliverable": False,
                "message": "Kripya sahi 6-digit pincode dalein."
            }, status=400)

        coordinates = fetch_pincode_coordinates(pincode)
        if not coordinates:
            return Response({
                "deliverable": False,
                "message": "Pincode ka location nahi mila. GPS location ya dusra pincode try karein."
            })

        lat, lng, area = coordinates
        distance = calculate_distance_km(STORE_LAT, STORE_LNG, lat, lng)
        if distance > MAX_DELIVERY_RADIUS_KM:
            return Response({
                "deliverable": False,
                "area": area,
                "pincode": pincode,
                "distance_km": distance,
                "message": f"Pincode {pincode} Chandi Sthan se {MAX_DELIVERY_RADIUS_KM} km ke bahar hai (doori: {distance} km)."
            })

        delivery_time = "10-15 mins" if distance <= EXPRESS_RADIUS_KM else "20-25 mins"
        location_data = {
            "mode": "pincode",
            "area": area,
            "pincode": pincode,
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "distance": distance,
            "distance_km": distance,
            "eta": delivery_time,
            "zone": "EXPRESS" if distance <= EXPRESS_RADIUS_KM else "FAST",
        }
        return Response({
            "deliverable": True,
            "area": area,
            "pincode": pincode,
            "distance_km": distance,
            "eta": delivery_time,
            "zone": location_data["zone"],
            "location_token": location_signer.sign(json.dumps(location_data)),
            "message": f"Pincode {pincode} par delivery available hai ({delivery_time})."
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
        try:
            lat = float(location_data["lat"])
            lng = float(location_data["lng"])
            distance = float(location_data.get("distance_km", location_data.get("distance")))
        except (KeyError, TypeError, ValueError):
            return False, "Pincode location token invalid hai."
        verified_distance = calculate_distance_km(STORE_LAT, STORE_LNG, lat, lng)
        if (
            not math.isfinite(distance)
            or distance != verified_distance
            or verified_distance > MAX_DELIVERY_RADIUS_KM
        ):
            return False, "Pincode delivery radius se bahar hai."
        return True, location_data

    if location_data.get("mode") != "gps":
        return False, "Location token invalid hai. Kripya location refresh karein."
    try:
        lat = float(location_data["lat"])
        lng = float(location_data["lng"])
        distance = float(location_data.get("distance_km", location_data.get("distance")))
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
    email = str(request.data.get("email", "")).strip().lower()
    pin = str(request.data.get("pin", "")).strip()
    name = str(request.data.get("name", "")).strip()[:120]
    house_address = str(request.data.get("house_address", "")).strip()[:500]

    if phone and not re.fullmatch(r"[0-9]{10}", phone):
        return Response(
            {"success": False, "message": "Kripya sahi 10-digit mobile number dalein."},
            status=400,
        )
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return Response(
            {"success": False, "message": "Kripya sahi email address dalein."},
            status=400,
        )
    if not phone and not email:
        return Response(
            {"success": False, "message": "Mobile number ya email address zaroori hai."},
            status=400,
        )
    if not re.fullmatch(r"[0-9]{4}", pin):
        return Response(
            {"success": False, "message": "PIN exactly 4 digits ka hona chahiye."},
            status=400,
        )

    identity = email or phone
    remote_ip = request.META.get("REMOTE_ADDR", "unknown")
    if _customer_login_is_rate_limited(identity, remote_ip):
        return Response(
            {"success": False, "message": "Bahut attempts hue. 15 minute baad dobara try karein."},
            status=429,
        )

    existing_user = users_col.find_one({"email": email}) if email else users_col.find_one({"phone": phone})
    pin_hash = existing_user.get("pin_hash") if existing_user else None
    is_new = not bool(pin_hash)

    if pin_hash and not check_password(pin, pin_hash):
        _record_customer_login_failure(identity, remote_ip)
        return Response(
            {"success": False, "message": "Phone number ya PIN sahi nahi hai."},
            status=401,
        )

    now = datetime.utcnow().isoformat()
    updated_name = name or (existing_user or {}).get("name", "")
    updated_address = house_address or (existing_user or {}).get("house_address", "")
    user_updates = {
        "email": email or (existing_user or {}).get("email", ""),
        "name": updated_name,
        "house_address": updated_address,
        "last_login": now,
    }

    if existing_user:
        if is_new:
            user_updates["pin_hash"] = make_password(pin)
        identity_query = {"email": email} if email else {"phone": phone}
        update_result = users_col.update_one(identity_query, {"$set": user_updates})
        if not update_result.matched_count:
            return Response(
                {"success": False, "message": "Account update nahi ho paya. Dobara try karein."},
                status=409,
            )
    else:
        users_col.insert_one({
            "phone": phone,
            "email": email,
            "name": updated_name,
            "house_address": updated_address,
            "pin_hash": make_password(pin),
            "coin_balance": 0,
            "coin_transactions": [],
            "created_at": now,
            "last_login": now,
        })

    auth_token = customer_auth_signer.sign(identity)
    return Response({
        "success": True,
        "is_new": is_new,
        "user": {
            "phone": phone or (existing_user or {}).get("phone", ""),
            "email": email or (existing_user or {}).get("email", ""),
            "name": updated_name,
            "house_address": updated_address,
        },
        "auth_token": auth_token,
        "expires_in": CUSTOMER_AUTH_TOKEN_AGE_SECONDS,
        "message": (
            "Min-Cart PIN set ho gaya. Dhyan rahe: bina SMS verification ke phone ownership confirm nahi hoti."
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


def _customer_token_for_verified_phone(request, phone):
    authorization = request.headers.get("Authorization", "")
    if not authorization.lower().startswith("bearer "):
        return None

    token = authorization[7:].strip()
    try:
        payload = json.loads(
            customer_signer.unsign(token, max_age=CUSTOMER_AUTH_TOKEN_AGE_SECONDS)
        )
    except (BadSignature, SignatureExpired, json.JSONDecodeError):
        return None
    if (
        isinstance(payload, dict)
        and payload.get("role") == "customer"
        and payload.get("phone") == phone
    ):
        return customer_signer.sign(json.dumps({"role": "customer", "phone": phone}))
    return None


class OTPRateThrottle(AnonRateThrottle):
    rate = "5/min"


def customer_required(view_func):
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        authorization = request.headers.get("Authorization", "")
        if not authorization.lower().startswith("bearer "):
            return Response({
                "success": False,
                "message": "Pehle apna mobile number verify karein.",
            }, status=401)

        try:
            payload = json.loads(
                customer_signer.unsign(
                    authorization[7:].strip(),
                    max_age=CUSTOMER_AUTH_TOKEN_AGE_SECONDS,
                )
            )
        except SignatureExpired:
            return Response({
                "success": False,
                "message": "Session expire ho gaya hai. Dobara OTP verify karein.",
            }, status=401)
        except (BadSignature, json.JSONDecodeError):
            return Response({
                "success": False,
                "message": "Invalid customer session.",
            }, status=401)

        if not isinstance(payload, dict):
            return Response({
                "success": False,
                "message": "Invalid customer session.",
            }, status=403)
        phone = payload.get("phone")
        if (
            payload.get("role") != "customer"
            or not isinstance(phone, str)
            or not re.fullmatch(r"[6-9]\d{9}", phone)
        ):
            return Response({
                "success": False,
                "message": "Invalid customer session.",
            }, status=403)
        request.customer_phone = phone
        return view_func(request, *args, **kwargs)
    return wrapped_view


def _customer_orders_response(phone):
    query = {
        "$or": [
            {"customer_phone": phone},
            {"phone": phone},
        ],
    }
    cursor = orders_collection.find(query)
    if hasattr(cursor, "limit"):
        raw_orders = list(cursor.sort("_id", -1).limit(20))
    else:
        raw_orders = sorted(
            cursor,
            key=lambda order: str(order.get("_id", "")),
            reverse=True,
        )[:20]

    safe_orders = []
    for order in raw_orders:
        status = str(order.get("order_status") or order.get("status") or "Order Placed")[:60]
        active = status.casefold() not in {"delivered", "cancelled", "canceled"}
        raw_items = order.get("items")
        safe_items = []
        if isinstance(raw_items, list):
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                try:
                    quantity = int(item.get("qty", item.get("quantity", 0)))
                except (TypeError, ValueError):
                    continue
                if quantity < 1:
                    continue
                safe_items.append({
                    "name": str(item.get("name") or "Item")[:120],
                    "qty": quantity,
                })

        raw_partner = order.get("delivery_partner")
        safe_partner = None
        if isinstance(raw_partner, dict) and status.casefold() == "out for delivery":
            rider_name = str(raw_partner.get("name") or raw_partner.get("rider_name") or "")[:80]
            rider_phone = str(raw_partner.get("phone") or raw_partner.get("rider_phone") or "")
            if not re.fullmatch(r"\+?[0-9]{7,15}", rider_phone):
                rider_phone = ""
            if rider_name or rider_phone:
                safe_partner = {"name": rider_name, "phone": rider_phone}

        otp = str(order.get("delivery_otp") or "")
        if not active or not re.fullmatch(r"\d{4}", otp):
            otp = None

        safe_orders.append({
            "order_id": str(order.get("order_id") or order.get("_id") or "")[:100],
            "order_status": status,
            "items": safe_items,
            "total_amount": order.get("payable_amount", order.get("total_amount")),
            "payment_method": str(order.get("payment_method") or "")[:40],
            "payment_status": str(order.get("payment_status") or "")[:40],
            "house_address": str(order.get("address") or order.get("house_address") or "")[:200],
            "created_at": str(order.get("created_at") or "")[:60],
            "delivered_at": str(order.get("delivered_at") or "")[:60],
            "delivery_otp": otp,
            "delivery_partner": safe_partner,
        })
    return Response({"success": True, "phone": phone, "orders": safe_orders})


@api_view(["POST"])
@throttle_classes([OTPRateThrottle])
def customer_send_otp(request):
    if not isinstance(request.data, dict):
        return Response({"success": False, "message": "Invalid request."}, status=400)
    phone = request.data.get("phone")
    phone = phone.strip() if isinstance(phone, str) else ""
    if not re.fullmatch(r"[6-9]\d{9}", phone):
        return Response({
            "success": False,
            "message": "Valid 10-digit Indian mobile number dalein.",
        }, status=400)

    if not settings.DEBUG:
        return Response({
            "success": False,
            "message": "OTP delivery is unavailable because no SMS provider is configured.",
        }, status=503)
    if not mongo_connected or otp_collection is None:
        return Response({
            "success": False,
            "message": "OTP service is temporarily unavailable.",
        }, status=503)

    now = datetime.utcnow()
    try:
        existing = otp_collection.find_one({"phone": phone})
        if existing and existing.get("sent_at"):
            sent_at = existing["sent_at"]
            if not isinstance(sent_at, datetime):
                return Response({
                    "success": False,
                    "message": "OTP service is temporarily unavailable.",
                }, status=503)
            if sent_at.tzinfo is not None:
                sent_at = sent_at.replace(tzinfo=None)
            elapsed = (now - sent_at).total_seconds()
            if elapsed < CUSTOMER_OTP_COOLDOWN_SECONDS:
                wait_seconds = max(1, int(CUSTOMER_OTP_COOLDOWN_SECONDS - elapsed))
                return Response({
                    "success": False,
                    "message": f"Naya OTP bhejne ke liye {wait_seconds} seconds rukhein.",
                }, status=429)

        otp = str(secrets.randbelow(9000) + 1000)
        otp_digest = hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            f"{phone}:{otp}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        otp_collection.update_one(
            {"phone": phone},
            {"$set": {
                "phone": phone,
                "otp_digest": otp_digest,
                "attempts": 0,
                "sent_at": now,
                "expires_at": now + timedelta(seconds=CUSTOMER_OTP_MAX_AGE_SECONDS),
            }},
            upsert=True,
        )
    except PyMongoError:
        logger.exception("Could not create customer OTP")
        return Response({
            "success": False,
            "message": "OTP service is temporarily unavailable.",
        }, status=503)

    logger.info("Development OTP created for phone ending in %s", phone[-4:])
    return Response({
        "success": True,
        "message": f"Development OTP created for +91 {phone}.",
        "dev_otp": otp,
    })


def _consume_customer_otp(phone, entered_otp):
    if not mongo_connected or otp_collection is None:
        return False, "OTP service is temporarily unavailable.", 503

    try:
        record = otp_collection.find_one({"phone": phone})
        if not record:
            return False, "Pehle OTP request karein.", 400

        expires_at = record.get("expires_at")
        if not isinstance(expires_at, datetime):
            otp_collection.delete_one({"phone": phone})
            return False, "OTP expire ho gaya hai. Naya OTP mangwayein.", 400
        if expires_at.tzinfo is not None:
            expires_at = expires_at.replace(tzinfo=None)
        now = datetime.utcnow()
        if now > expires_at:
            otp_collection.delete_one({"phone": phone})
            return False, "OTP expire ho gaya hai. Naya OTP mangwayein.", 400

        try:
            attempts = int(record.get("attempts", 0))
        except (TypeError, ValueError):
            attempts = CUSTOMER_OTP_MAX_ATTEMPTS
        if attempts >= CUSTOMER_OTP_MAX_ATTEMPTS:
            otp_collection.delete_one({"phone": phone})
            return False, "3 galat attempts ke baad OTP block ho gaya. Naya OTP mangwayein.", 400

        expected_digest = hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            f"{phone}:{entered_otp}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        saved_digest = str(record.get("otp_digest") or "")
        if not hmac.compare_digest(expected_digest, saved_digest):
            next_attempts = attempts + 1
            if next_attempts >= CUSTOMER_OTP_MAX_ATTEMPTS:
                otp_collection.delete_one({"phone": phone})
                return False, "3 galat attempts ke baad OTP block ho gaya. Naya OTP mangwayein.", 400
            otp_collection.update_one(
                {"phone": phone},
                {"$set": {"attempts": next_attempts}},
            )
            return (
                False,
                f"Galat OTP! {CUSTOMER_OTP_MAX_ATTEMPTS - next_attempts} attempts baaki hain.",
                400,
            )

        delete_result = otp_collection.delete_one({"phone": phone})
        if not delete_result.deleted_count:
            return False, "OTP already used. Naya OTP request karein.", 409
    except PyMongoError:
        logger.exception("Could not verify customer OTP")
        return False, "OTP service is temporarily unavailable.", 503

    return True, "", 200


@api_view(["POST"])
@throttle_classes([OTPRateThrottle])
def customer_verify_otp(request):
    if not isinstance(request.data, dict):
        return Response({"success": False, "message": "Invalid request."}, status=400)
    phone = request.data.get("phone")
    phone = phone.strip() if isinstance(phone, str) else ""
    entered_otp = request.data.get("otp")
    entered_otp = entered_otp.strip() if isinstance(entered_otp, str) else ""
    if not re.fullmatch(r"[6-9]\d{9}", phone) or not re.fullmatch(r"\d{4}", entered_otp):
        return Response({
            "success": False,
            "message": "Sahi mobile number aur 4-digit OTP dalein.",
        }, status=400)

    verified, message, status = _consume_customer_otp(phone, entered_otp)
    if not verified:
        return Response({"success": False, "message": message}, status=status)

    token = customer_signer.sign(json.dumps({"role": "customer", "phone": phone}))
    return Response({
        "success": True,
        "token": token,
        "phone": phone,
        "message": "Mobile number verify ho gaya!",
    })


@api_view(["POST"])
@throttle_classes([OTPRateThrottle])
def customer_reset_pin(request):
    if not isinstance(request.data, dict):
        return Response({"success": False, "message": "Invalid request."}, status=400)
    phone = request.data.get("phone")
    phone = phone.strip() if isinstance(phone, str) else ""
    entered_otp = request.data.get("otp")
    entered_otp = entered_otp.strip() if isinstance(entered_otp, str) else ""
    new_pin = request.data.get("new_pin")
    new_pin = new_pin.strip() if isinstance(new_pin, str) else ""

    if (
        not re.fullmatch(r"[6-9]\d{9}", phone)
        or not re.fullmatch(r"\d{4}", entered_otp)
        or not re.fullmatch(r"\d{4}", new_pin)
    ):
        return Response({
            "success": False,
            "message": "Sahi mobile number, 4-digit OTP aur naya 4-digit PIN dalein.",
        }, status=400)

    verified, message, status = _consume_customer_otp(phone, entered_otp)
    if not verified:
        return Response({"success": False, "message": message}, status=status)
    if not mongo_connected or users_col is None:
        return Response({
            "success": False,
            "message": "PIN reset service is temporarily unavailable.",
        }, status=503)

    try:
        users_col.update_one(
            {"phone": phone},
            {"$set": {
                "pin_hash": make_password(new_pin),
                "pin_updated_at": datetime.utcnow().isoformat(),
            }},
        )
    except PyMongoError:
        logger.exception("Could not reset customer PIN")
        return Response({
            "success": False,
            "message": "PIN reset service is temporarily unavailable.",
        }, status=503)

    return Response({
        "success": True,
        "message": "Agar is number se account juda hai, PIN reset ho gaya. Naye PIN se login karein.",
    })


@api_view(["GET"])
@customer_required
def customer_my_orders(request):
    if not mongo_connected:
        return Response({
            "success": False,
            "message": "Orders service is temporarily unavailable.",
        }, status=503)
    return _customer_orders_response(request.customer_phone)


@api_view(["GET"])
@customer_required
def get_live_orders(request):
    phone = request.GET.get("phone", "").strip()
    if not re.fullmatch(r"[6-9]\d{9}", phone):
        return Response({
            "success": False,
            "message": "Valid 10-digit mobile number required.",
        }, status=400)
    if phone != request.customer_phone:
        return Response({
            "success": False,
            "message": "Logged-in mobile number does not match.",
        }, status=403)
    if not mongo_connected:
        return Response({
            "success": False,
            "message": "Orders service is temporarily unavailable.",
        }, status=503)
    return _customer_orders_response(request.customer_phone)


@api_view(["GET"])
@customer_required
def get_my_orders(request):
    if not mongo_connected:
        return Response({
            "success": False,
            "message": "Orders service is temporarily unavailable.",
        }, status=503)
    return _customer_orders_response(request.customer_phone)

import os
import hmac
import json
import secrets
from functools import wraps
from datetime import datetime
from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
from rest_framework.decorators import api_view
from rest_framework.response import Response

# Alag-alag passwords/PINs (Live server par Environment Variables se set karein)
SHOP_STAFF_PASSWORD = os.environ.get("MINCART_SHOP_PASSWORD", "")
DELIVERY_PARTNER_PIN = os.environ.get("MINCART_DELIVERY_PIN", "")

# Alag salts taaki tokens cross-use na ho sakein
shop_signer = TimestampSigner(salt="mincart-shop-staff-salt")
delivery_signer = TimestampSigner(salt="mincart-delivery-rider-salt")


# --- SECURITY DECORATORS ---
def shop_required(view_func):
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return Response({"success": False, "message": "Shop login token missing."}, status=401)
        token = auth_header.split(" ", 1)[1].strip()
        try:
            payload = json.loads(shop_signer.unsign(token, max_age=43200))
            if payload.get("role") != "shop_staff":
                return Response({"success": False, "message": "Access denied."}, status=403)
        except (SignatureExpired, BadSignature):
            return Response({"success": False, "message": "Shop session expire ho gaya hai. Dobara login karein."}, status=401)
        return view_func(request, *args, **kwargs)
    return wrapped_view


def delivery_required(view_func):
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return Response({"success": False, "message": "Delivery login token missing."}, status=401)
        token = auth_header.split(" ", 1)[1].strip()
        try:
            payload = json.loads(delivery_signer.unsign(token, max_age=43200))
            if payload.get("role") != "delivery_partner":
                return Response({"success": False, "message": "Access denied."}, status=403)
            request.rider_info = {
                "name": payload.get("rider_name"),
                "phone": payload.get("rider_phone"),
            }
        except (SignatureExpired, BadSignature):
            return Response({"success": False, "message": "Rider session expire ho gaya hai. Dobara login karein."}, status=401)
        return view_func(request, *args, **kwargs)
    return wrapped_view


# ==========================================
# A. RETAILER SHOP PORTAL APIs
# ==========================================
def get_store_open_status():
    document = store_settings_collection.find_one({"_id": "main_store"})
    return True if not document else bool(document.get("is_open", True))


@api_view(["POST"])
def shop_login(request):
    password = str(request.data.get("password", ""))
    if not password:
        return Response({"success": False, "message": "Shop password dalein."}, status=400)

    if hmac.compare_digest(password.encode("utf-8"), SHOP_STAFF_PASSWORD.encode("utf-8")):
        token = shop_signer.sign(json.dumps({"role": "shop_staff"}))
        return Response({
            "success": True,
            "token": token,
            "message": "Min-cart Shop Portal unlocked!"
        })
    return Response({"success": False, "message": "Galat Shop Password!"}, status=401)


@api_view(["GET"])
def public_store_status(request):
    return Response({
        "success": True,
        "is_open": get_store_open_status()
    })


@api_view(["POST"])
@shop_required
def shop_toggle_store(request):
    new_status = not get_store_open_status()
    store_settings_collection.update_one(
        {"_id": "main_store"},
        {"$set": {
            "is_open": new_status,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }},
        upsert=True
    )
    message = (
        "Store ab OPEN hai. Naye orders aane shuru ho jayenge."
        if new_status
        else "Store ab CLOSED hai. Naye orders temporarily ruk gaye hain."
    )
    return Response({
        "success": True,
        "is_open": new_status,
        "message": message
    })


@api_view(["GET"])
@shop_required
def shop_get_orders(request):
    today_prefix = datetime.now().strftime("%Y-%m-%d")
    projection = {"_id": 0, "delivery_otp": 0}

    to_pack = list(orders_collection.find(
        {"order_status": "Order Placed"},
        projection
    ))
    packed = list(orders_collection.find(
        {"order_status": "Packed"},
        projection
    ))
    handed_over = list(orders_collection.find(
        {
            "order_status": {"$in": ["Out for Delivery", "Delivered"]},
            "created_at": {"$regex": f"^{today_prefix}"}
        },
        projection
    ))

    to_pack.sort(key=lambda order: str(order.get("created_at", "")))
    packed.sort(key=lambda order: str(order.get("created_at", "")))
    handed_over.sort(
        key=lambda order: str(order.get("created_at", "")),
        reverse=True
    )

    return Response({
        "success": True,
        "is_open": get_store_open_status(),
        "to_pack": to_pack,
        "packed": packed,
        "handed_over": handed_over,
        "counts": {
            "to_pack": len(to_pack),
            "packed": len(packed),
            "handed_over": len(handed_over)
        }
    })


@api_view(["POST"])
@shop_required
def shop_mark_packed(request, order_id):
    # Sirf "Order Placed" status wale order ko hi "Packed" kiya ja sakta hai
    result = orders_collection.update_one(
        {"order_id": order_id, "order_status": "Order Placed"},
        {"$set": {
            "order_status": "Packed",
            "packed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "shop_issue": ""
        }}
    )
    if result.matched_count == 0:
        return Response({
            "success": False,
            "message": "Order pehle se packed hai ya invalid hai."
        }, status=400)
    return Response({
        "success": True,
        "message": f"Order {order_id} Packed ho gaya! Rider ko pickup notification mil jayega."
    })


@api_view(["POST"])
@shop_required
def shop_report_issue(request, order_id):
    note = str(request.data.get("issue_note", "")).strip()[:150]
    if not note:
        return Response({
            "success": False,
            "message": "Issue ka reason likhein (jaise: Pen out of stock)."
        }, status=400)

    result = orders_collection.update_one(
        {"order_id": order_id, "order_status": "Order Placed"},
        {"$set": {
            "shop_issue": note,
            "issue_reported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }}
    )
    if result.matched_count == 0:
        return Response({
            "success": False,
            "message": "Order nahi mila ya pehle hi pack ho chuka hai."
        }, status=404)
    return Response({
        "success": True,
        "message": "Issue flag save ho gaya! Admin aur customer ko update dikhega."
    })


@api_view(["POST"])
@shop_required
def shop_update_stock(request, product_id):
    product = products_collection.find_one({"product_id": product_id})
    if not product:
        return Response({"success": False, "message": "Product nahi mila."}, status=404)

    if "stock" in request.data and request.data.get("stock") is not None:
        try:
            new_stock = int(request.data.get("stock"))
        except (ValueError, TypeError):
            return Response({
                "success": False,
                "message": "Sahi stock number dalein."
            }, status=400)
        if new_stock < 0 or new_stock > 10000:
            return Response({
                "success": False,
                "message": "Stock 0 se 10,000 ke beech hona chahiye."
            }, status=400)
        new_in_stock = new_stock > 0
    else:
        new_in_stock = not bool(product.get("in_stock", True))
        current_stock = int(product.get("stock", 0))
        new_stock = (
            current_stock if current_stock > 0 else 10
        ) if new_in_stock else 0

    products_collection.update_one(
        {"product_id": product_id},
        {"$set": {"in_stock": new_in_stock, "stock": new_stock}}
    )
    return Response({
        "success": True,
        "in_stock": new_in_stock,
        "stock": new_stock,
        "message": f"{product.get('name', 'Item')} ka stock update ho gaya ({new_stock})."
    })


shop_toggle_stock = shop_update_stock


# ==========================================
# B. DELIVERY PARTNER PORTAL APIs
# ==========================================
def _order_filter(order_id):
    conditions = [{"order_id": str(order_id)}, {"id": str(order_id)}]
    if ObjectId.is_valid(str(order_id)):
        conditions.append({"_id": ObjectId(str(order_id))})
    return {"$or": conditions}


def _serialize_order(document):
    display_id = str(
        document.get("order_id")
        or document.get("id")
        or document.get("_id")
        or ""
    )
    location = document.get("delivery_location") or {}
    return {
        "order_id": display_id,
        "customer_name": (
            document.get("customer_name")
            or document.get("name")
            or "Customer"
        ),
        "phone": document.get("phone") or document.get("customer_phone") or "",
        "house_address": (
            document.get("house_address")
            or document.get("address")
            or ""
        ),
        "area": location.get("area") or document.get("area") or "",
        "lat": location.get("lat") or document.get("lat"),
        "lng": location.get("lng") or document.get("lng"),
        "distance_km": (
            location.get("distance_km")
            or document.get("distance_km")
            or ""
        ),
        "items": document.get("items") or [],
        "total_amount": (
            document.get("total_amount")
            or document.get("total")
            or document.get("amount")
            or 0
        ),
        "payment_method": document.get("payment_method") or "COD",
        "payment_status": document.get("payment_status") or "Pending",
        "order_status": document.get("order_status") or "Order Placed",
        "created_at": str(document.get("created_at") or ""),
        "delivered_at": str(document.get("delivered_at") or ""),
        "has_otp": bool(document.get("delivery_otp")),
    }


@api_view(["POST"])
def delivery_login(request):
    rider_name = str(request.data.get("rider_name", "")).strip()
    rider_phone = str(request.data.get("rider_phone", "")).strip()
    pin = str(request.data.get("pin", ""))

    if not rider_name or len(rider_phone) != 10 or not rider_phone.isdigit():
        return Response({"success": False, "message": "Apna naam aur sahi 10-digit mobile number dalein."}, status=400)

    if hmac.compare_digest(pin.encode("utf-8"), DELIVERY_PARTNER_PIN.encode("utf-8")):
        token = delivery_signer.sign(json.dumps({
            "role": "delivery_partner",
            "rider_name": rider_name,
            "rider_phone": rider_phone
        }))
        return Response({
            "success": True,
            "token": token,
            "rider": {"name": rider_name, "phone": rider_phone},
            "message": f"Welcome {rider_name}! Min-cart Duty active."
        })
    return Response({"success": False, "message": "Galat Delivery PIN!"}, status=401)


@api_view(["GET"])
@delivery_required
def delivery_get_orders(request):
    rider_phone = request.rider_info["phone"]
    today_prefix = datetime.now().strftime("%Y-%m-%d")

    ready_docs = list(orders_collection.find({
        "order_status": {"$in": ["Packed", "Ready for Pickup"]}
    }))
    my_docs = list(orders_collection.find({
        "order_status": "Out for Delivery",
        "delivery_partner.phone": rider_phone
    }))
    completed_docs = list(orders_collection.find({
        "order_status": "Delivered",
        "delivery_partner.phone": rider_phone,
        "delivered_at": {"$regex": f"^{today_prefix}"}
    }))
    ready_docs.sort(key=lambda document: str(document.get("_id", "")))
    my_docs.sort(key=lambda document: str(document.get("_id", "")))
    completed_docs.sort(
        key=lambda document: str(document.get("_id", "")),
        reverse=True
    )

    cod_collected_today = sum(
        float(
            document.get("total_amount")
            or document.get("total")
            or document.get("amount")
            or 0
        )
        for document in completed_docs
        if str(document.get("payment_method", "")).upper() == "COD"
    )

    return Response({
        "success": True,
        "ready_orders": [_serialize_order(document) for document in ready_docs],
        "my_deliveries": [_serialize_order(document) for document in my_docs],
        "completed_orders": [
            _serialize_order(document) for document in completed_docs
        ],
        "stats": {
            "delivered_today": len(completed_docs),
            "cod_cash_in_hand": round(cod_collected_today, 2)
        }
    })


@api_view(["POST"])
@delivery_required
def delivery_pickup_order(request, order_id):
    query = {
        "$and": [
            _order_filter(order_id),
            {"order_status": {"$in": ["Packed", "Ready for Pickup"]}}
        ]
    }
    result = orders_collection.update_one(
        query,
        {"$set": {
            "order_status": "Out for Delivery",
            "delivery_partner": request.rider_info,
            "picked_up_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }}
    )
    if result.matched_count == 0:
        return Response({
            "success": False,
            "message": "Order pehle hi kisi aur rider ne pick kar liya hai ya packed nahi hai."
        }, status=400)
    return Response({
        "success": True,
        "message": "Order pickup ho gaya! Ab My Deliveries tab mein dekhein."
    })


@api_view(["POST"])
@delivery_required
def delivery_complete_order(request, order_id):
    rider_phone = request.rider_info["phone"]
    entered_otp = str(request.data.get("otp", "")).strip()
    cod_collected = bool(request.data.get("cod_collected", False))

    query = {
        "$and": [
            _order_filter(order_id),
            {
                "order_status": "Out for Delivery",
                "delivery_partner.phone": rider_phone
            }
        ]
    }
    order = orders_collection.find_one(query)
    if not order:
        return Response({"success": False, "message": "Order nahi mila ya aapke naam par assigned nahi hai."}, status=404)

    # Agar order mein 4-digit OTP save hai toh verify karein
    saved_otp = str(order.get("delivery_otp", "")).strip()
    if saved_otp and not hmac.compare_digest(entered_otp.encode("utf-8"), saved_otp.encode("utf-8")):
        return Response({"success": False, "message": "Galat Delivery OTP! Customer ke 'My Orders' se 4-digit OTP poochein."}, status=400)

    update_fields = {
        "order_status": "Delivered",
        "delivered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    if str(order.get("payment_method", "")).upper() == "COD" and cod_collected:
        update_fields["payment_status"] = "Paid"

    result = orders_collection.update_one(
        {"_id": order["_id"]},
        {"$set": update_fields}
    )
    if result.matched_count == 0:
        return Response({"success": False, "message": "Order status update nahi ho paya."}, status=409)

    delivered_order = dict(order)
    delivered_order.update(update_fields)
    try:
        coins_credited = _credit_earned_coins_on_delivery(delivered_order)
    except PyMongoError:
        logger.exception("Could not credit delivery coins for order %s", order_id)
        return Response({
            "success": False,
            "message": "Order delivered ho gaya, lekin reward coins credit nahi ho paye. Admin se sampark karein.",
        }, status=503)

    return Response({
        "success": True,
        "coins_credited": coins_credited,
        "message": "Order successfully Delivered mark ho gaya!"
    })


# ==========================================
# OWNER MASTER ANALYTICS & STORE CONTROL
# ==========================================
def _safe_non_negative_int(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _safe_non_negative_float(value, default=0.0):
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


def _safe_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return value != 0
    return default


def _normalized_order_status(order):
    status = order.get("order_status") or order.get("status") or ""
    return str(status).strip().lower()


def _normalized_payment_status(order):
    status = order.get("payment_status") or ""
    return str(status).strip().lower()


@api_view(["GET"])
@admin_required
def admin_master_overview(request):
    orders = list(orders_collection.find({}, {"_id": 0}))
    products = list(products_collection.find({}, {"_id": 0}))

    upi_sales = 0.0
    cod_sales = 0.0
    rider_hisab = {}

    for order in orders:
        status = _normalized_order_status(order)
        amount = _safe_non_negative_float(order.get("total_amount", 0), 0.0)
        method = str(order.get("payment_method", "COD")).strip().upper()
        payment_status = _normalized_payment_status(order)
        is_paid = payment_status in {"paid", "success", "completed"}
        is_upi = (
            "UPI" in method
            or method in {"PHONEPE", "PAYTM", "GPAY"}
        )

        if status != "cancelled":
            if is_upi and is_paid:
                upi_sales += amount
            elif method == "COD" and (status == "delivered" or is_paid):
                cod_sales += amount

        rider = order.get("delivery_partner") or {}
        rider_phone = str(rider.get("phone") or "").strip()
        if rider_phone and status == "delivered":
            rider_summary = rider_hisab.setdefault(rider_phone, {
                "rider_name": rider.get("name") or "Rider",
                "rider_phone": rider_phone,
                "delivered_count": 0,
                "pending_cod_cash": 0,
                "pending_order_ids": []
            })
            rider_summary["delivered_count"] += 1
            if method == "COD" and not order.get("cod_settled_to_owner", False):
                rider_summary["pending_cod_cash"] += amount
                rider_summary["pending_order_ids"].append(order.get("order_id"))

    low_stock_products = []
    for product in products:
        stock = _safe_non_negative_int(product.get("stock", 0), 0)
        if stock <= 3 or not _safe_bool(product.get("in_stock"), True):
            low_stock_products.append(product)

    return Response({
        "success": True,
        "upi_sales": round(upi_sales, 2),
        "cod_sales": round(cod_sales, 2),
        "low_stock_count": len(low_stock_products),
        "low_stock_products": low_stock_products,
        "riders_summary": list(rider_hisab.values())
    })


@api_view(["POST"])
@admin_required
def admin_verify_payment(request, order_id):
    new_pay_status = str(request.data.get("payment_status", "Paid")).strip()
    utr_number = str(request.data.get("utr_number", "")).strip()

    if new_pay_status not in {"Paid", "Pending", "Failed"}:
        return Response({"success": False, "message": "Invalid payment status."}, status=400)
    if utr_number and not re.fullmatch(r"[A-Za-z0-9\-]{6,30}", utr_number):
        return Response({"success": False, "message": "Sahi UTR / Transaction ID dalein."}, status=400)

    update_data = {
        "payment_status": new_pay_status,
        "payment_verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    if utr_number:
        update_data["utr_number"] = utr_number

    result = orders_collection.update_one(
        {"order_id": order_id},
        {"$set": update_data}
    )
    if result.matched_count == 0:
        return Response({"success": False, "message": "Order nahi mila."}, status=404)

    return Response({
        "success": True,
        "message": f"Order {order_id} payment '{new_pay_status}' update ho gaya!"
    })


@api_view(["POST"])
@admin_required
def admin_assign_rider(request, order_id):
    rider_name = str(request.data.get("rider_name", "")).strip()
    rider_phone = str(request.data.get("rider_phone", "")).strip()

    if not rider_name or len(rider_phone) != 10 or not rider_phone.isdigit():
        return Response({
            "success": False,
            "message": "Rider ka naam aur 10-digit mobile number dalein."
        }, status=400)

    result = orders_collection.update_one(
        {"order_id": order_id},
        {"$set": {
            "delivery_partner": {"name": rider_name, "phone": rider_phone},
            "order_status": "Out for Delivery",
            "assigned_by_owner_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }}
    )
    if result.matched_count == 0:
        return Response({"success": False, "message": "Order nahi mila."}, status=404)

    return Response({
        "success": True,
        "message": f"{rider_name} ko Order {order_id} assign ho gaya!"
    })


@api_view(["POST"])
@admin_required
def admin_settle_rider_cash(request):
    rider_phone = str(request.data.get("rider_phone", "")).strip()
    if len(rider_phone) != 10 or not rider_phone.isdigit():
        return Response({
            "success": False,
            "message": "Valid rider phone number chahiye."
        }, status=400)

    result = orders_collection.update_many(
        {
            "delivery_partner.phone": rider_phone,
            "payment_method": "COD",
            "order_status": "Delivered",
            "cod_settled_to_owner": {"$ne": True}
        },
        {"$set": {
            "cod_settled_to_owner": True,
            "payment_status": "Paid",
            "cod_settled_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }}
    )
    return Response({
        "success": True,
        "message": f"{result.modified_count} COD orders ka cash settled mark ho gaya!"
    })


DEFAULT_STORE_SETTINGS = {
    "_id": "main_store_config",
    "store_open": True,
    "max_radius_km": 5.0,
    "delivery_charge": 15,
    "free_delivery_above": 199,
    "top_deals_percent": 40,
    "coupons": {
        code: {
            "active": rule["active"],
            "discount": rule["flat_discount"],
            "min_order": rule["min_subtotal"],
            "free_delivery": rule["free_delivery"],
            "first_order_only": rule["first_order_only"],
            "description": rule["description"],
        }
        for code, rule in COUPON_RULES.items()
    },
}


def _merge_store_settings(config):
    merged = {
        key: value
        for key, value in DEFAULT_STORE_SETTINGS.items()
        if key != "_id"
    }
    if isinstance(config, dict):
        merged.update(config)
    default_coupons = DEFAULT_STORE_SETTINGS["coupons"]
    saved_coupons = config.get("coupons", {}) if isinstance(config, dict) else {}
    if not isinstance(saved_coupons, dict):
        saved_coupons = {}
    merged["coupons"] = {
        code: {
            **defaults,
            "active": _safe_bool(
                saved_coupons.get(code, {}).get("active", defaults["active"])
                if isinstance(saved_coupons.get(code, {}), dict)
                else defaults["active"],
                defaults["active"],
            ),
        }
        for code, defaults in default_coupons.items()
    }
    return merged


@api_view(["GET", "POST"])
@admin_required
def admin_store_settings(request):
    if request.method == "GET":
        config = settings_collection.find_one(
            {"_id": "main_store_config"},
            {"_id": 0}
        )
        if not config:
            settings_collection.insert_one(DEFAULT_STORE_SETTINGS.copy())
            config = _merge_store_settings(None)
        else:
            config = _merge_store_settings(config)
        return Response({"success": True, "settings": config})

    try:
        store_open = _safe_bool(request.data.get("store_open", True), True)
        max_radius_km = float(request.data.get("max_radius_km", 5.0))
        delivery_charge = int(request.data.get("delivery_charge", 15))
        free_delivery_above = int(request.data.get("free_delivery_above", 199))
        top_deals_percent = int(request.data.get("top_deals_percent", 40))
    except (ValueError, TypeError):
        return Response({
            "success": False,
            "message": "Numbers sahi format mein dalein."
        }, status=400)

    if not 0.5 <= max_radius_km <= 25:
        return Response({
            "success": False,
            "message": "Delivery radius 0.5 km se 25 km ke beech hona chahiye."
        }, status=400)
    if delivery_charge < 0 or free_delivery_above < 0:
        return Response({
            "success": False,
            "message": "Charges negative nahi ho sakte."
        }, status=400)
    if not 0 <= top_deals_percent <= 90:
        return Response({
            "success": False,
            "message": "Top Deals OFF percentage 0 se 90 ke beech hona chahiye."
        }, status=400)

    raw_coupons = request.data.get("coupons", {})
    if not isinstance(raw_coupons, dict):
        return Response({
            "success": False,
            "message": "Coupons valid object hone chahiye."
        }, status=400)

    clean_coupons = {}
    for code in ("MIN50", "FREE10"):
        coupon = raw_coupons.get(code, {})
        if not isinstance(coupon, dict):
            return Response({
                "success": False,
                "message": f"{code} coupon valid object nahi hai."
            }, status=400)
        defaults = DEFAULT_STORE_SETTINGS["coupons"][code]
        clean_coupons[code] = {
            **defaults,
            "active": _safe_bool(coupon.get("active", defaults["active"]), defaults["active"]),
        }

    updated_config = {
        "store_open": store_open,
        "max_radius_km": max_radius_km,
        "delivery_charge": delivery_charge,
        "free_delivery_above": free_delivery_above,
        "top_deals_percent": top_deals_percent,
        "coupons": clean_coupons,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    settings_collection.update_one(
        {"_id": "main_store_config"},
        {"$set": updated_config},
        upsert=True
    )
    return Response({
        "success": True,
        "message": "Store rules update ho gaye. Coupon offers ke amount aur minimum fixed hain.",
        "settings": updated_config
    })


@api_view(["GET"])
def get_public_store_config(request):
    config = settings_collection.find_one(
        {"_id": "main_store_config"},
        {"_id": 0}
    )
    if not config:
        config = _merge_store_settings(None)
    else:
        config = _merge_store_settings(config)
    return Response({"success": True, "settings": config})