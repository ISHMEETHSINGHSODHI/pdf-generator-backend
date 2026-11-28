from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from doc_templates.views import AssetViewSet, FontsView, PageSizesView, TemplateViewSet
from documents.views import DownloadView, GenerateView, RefDownloadView

router = DefaultRouter()
router.register("templates", TemplateViewSet, basename="template")
router.register("assets", AssetViewSet, basename="asset")

api_v1 = [
    path("page-sizes/", PageSizesView.as_view(), name="page-sizes"),
    path("fonts/", FontsView.as_view(), name="fonts"),
    path("generate/<slug:slug>/", GenerateView.as_view(), name="generate"),
    path("documents/<str:token>/download/", DownloadView.as_view(), name="document-download"),
    path("", include(router.urls)),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
    # short download link built from a field value, e.g. /d/ABC1234567
    path("d/<path:ref>", RefDownloadView.as_view(), name="document-by-ref"),
]

if settings.DEBUG:
    # In production serve MEDIA_ROOT (template assets) from nginx.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
