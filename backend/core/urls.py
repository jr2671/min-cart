from django.contrib import admin
from django.urls import path, include 
from django.views.generic import TemplateView
from store import views
import views as core_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path(
        'owner-admin/',
        TemplateView.as_view(template_name='admin.html'),
        name='admin_panel',
    ),
    path('shop/', views.shop_portal_page, name='shop_portal_page'),
    path('delivery/', views.delivery_portal_page, name='delivery_portal_page'),
    path('', views.home, name='home'),
    path('api/orders/', views.create_order, name='create_order'),
    path('api/ai-chat/', core_views.ai_chat, name='ai_chat'),
    path('api/checkout/', core_views.checkout_order, name='checkout_order'),
    path('api/payments/create/', core_views.create_payment_order, name='create_payment_order'),
    path('api/payments/verify/', core_views.verify_payment, name='verify_payment'),
    path('api/', include('store.urls')),
]