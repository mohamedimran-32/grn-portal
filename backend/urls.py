from django.contrib import admin
from django.urls import include, path, re_path

from grn_app.views import frontend_app, health_check

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(('grn_app.urls', 'grn_app'), namespace='grn_app_api')),
    path('health/', health_check, name='health_check'),
    re_path(r'^(?!api/|admin/|health/|assets/).*$', frontend_app, name='frontend_app'),
]
