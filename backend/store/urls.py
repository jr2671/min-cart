from django.urls import path
from . import views

urlpatterns =  [
    path('products/', views.get_products, name='get_products'),
    path('orders/create/', views.create_order, name='create_order'),
    path('orders/<str:order_id>/', views.get_order_status, name='get_order_status'),
    path('orders/submit-upi-utr/', views.submit_upi_utr, name='submit_upi_utr'),
    path('payment/upi-submit/', views.submit_upi_utr, name='submit_upi_utr'),   
    path('coins/wallet/', views.get_coin_wallet, name='get_coin_wallet'),
    path('coins/game/', views.reward_game, name='reward_game'),
    path('check-location/', views.check_delivery_zone, name='check_delivery_zone'),
    path("auto-location/", views.auto_detect_zone, name="auto_detect_zone"),
    path("place-order/", views.place_order, name="place_order"),
    path("customer-login/", views.customer_login, name="customer_login"),
    path("my-orders/", views.get_my_orders, name="get_my_orders"),
    path("admin/login/", views.admin_login, name="admin_login"),
    path("admin/products/", views.admin_add_product, name="admin_add_product"),
    path("admin/products/<str:product_id>/", views.admin_update_delete_product, name="admin_update_delete_product"),
    path("admin/orders/", views.admin_get_orders, name="admin_get_orders"),
    path("admin/orders/<str:order_id>/status/", views.admin_update_order_status, name="admin_update_order_status"),
    ]