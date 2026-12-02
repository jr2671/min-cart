from django.contrib import admin
from django.urls import path
from store import views
import views as core_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.home, name='home'),
    path('api/products/', views.get_products, name='get_products'),
    path('api/orders/', views.create_order, name='create_order'),
    path('api/checkout/', core_views.checkout_order, name='checkout_order'),
]