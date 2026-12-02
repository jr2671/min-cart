from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

# Create your views here.
from rest_framework.decorators import api_view
from rest_framework.response import Response
from db import db, orders_collection, products_collection

@api_view(['GET'])
def get_products(request):
    products = list(products_collection.find({}, {'_id': 0}))
    return Response(products)

@api_view(['POST'])
@csrf_exempt
def create_order(request):
    try:
        order_data = request.data
        if not isinstance(order_data, dict):
            return Response({"status": "error", "message": "Invalid order data."}, status=400)

        required_fields = ('customer_name', 'phone', 'address', 'items')
        missing = [field for field in required_fields if not order_data.get(field)]
        if missing:
            return Response(
                {"status": "error", "message": "Missing required order fields."},
                status=400,
            )

        inserted = orders_collection.insert_one(order_data)
        order_id = order_data.get('order_id') or getattr(inserted, 'inserted_id', None)
        return Response({
            "status": "success",
            "message": "Order placed successfully!",
            "order_id": str(order_id) if order_id is not None else None,
        }, status=201)
    except Exception as exc:
        return Response(
            {"status": "error", "message": str(exc)},
            status=500,
        )
def home(request):
    return render(request, 'index.html')