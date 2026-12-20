from rest_framework.routers import DefaultRouter
from .views import CustomerViewSet, SupplierViewSet

app_name = "partners"

router = DefaultRouter()
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/suppliers", SupplierViewSet, basename="supplier",)
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/customers", CustomerViewSet, basename="customer",)

urlpatterns = router.urls
