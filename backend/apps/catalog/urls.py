from rest_framework.routers import DefaultRouter
from .views import ProductCategoryViewSet, ProductViewSet

app_name = "catalog"
router = DefaultRouter()
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/categories", ProductCategoryViewSet, basename="category",)
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/products", ProductViewSet, basename="product",)

urlpatterns = router.urls