import sys
from pathlib import Path
from django.contrib import admin
from django.urls import path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.append(str(BASE_DIR))

import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.home, name='home'),
    path('api/products/', views.get_products, name='get_products'),
    path('api/cart/', views.manage_cart, name='manage_cart'),
    path('api/checkout/', views.checkout_order, name='checkout_order'),
    path('api/ai-chat/', views.ai_chat, name='ai_chat'),
]