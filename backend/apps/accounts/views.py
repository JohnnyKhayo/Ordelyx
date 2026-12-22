from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import UserCreateSerializer, UserSerializer


class RegisterView(APIView):
    """
    Register a new user.
    """
    permission_classes = [AllowAny]

    @extend_schema(request=UserCreateSerializer,responses={201: UserSerializer},)
    def post(self, request):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class ProfileView(APIView):
    """
    Retrieve or update the authenticated user's profile.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: UserSerializer})
    def get(self, request):
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    @extend_schema(request=UserSerializer,responses={200: UserSerializer},)
    def patch(self, request):
        serializer = UserSerializer(request.user,data=request.data,partial=True,)
        
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
