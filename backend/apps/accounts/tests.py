from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

User = get_user_model()


class UserModelTests(APITestCase):
    def test_create_user(self):
        user = User.objects.create_user(
            email="test@example.com",
            password="testpass123",
            first_name="Test",
            last_name="User",
        )
        self.assertEqual(user.email, "test@example.com")
        self.assertTrue(user.check_password("testpass123"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_active)

    def test_create_superuser(self):
        admin = User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
        )
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.is_active)

    def test_email_is_required(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email="", password="testpass123")

    def test_email_must_be_unique(self):
        User.objects.create_user(
            email="duplicate@example.com",
            password="testpass123",
        )
        with self.assertRaises(IntegrityError):
            User.objects.create_user(
                email="duplicate@example.com",
                password="anotherpass",
            )


class AccountAPITests(APITestCase):
    def setUp(self):
        self.register_url = reverse("accounts:register")
        self.profile_url = reverse("accounts:profile")
        self.user = User.objects.create_user(
            email="existing@example.com",
            password="strongpassword123",
            first_name="Jane",
            last_name="Doe",
        )

    def test_register_user_success(self):
        payload = {
            "email": "  NewUser@Example.COM ",
            "first_name": "John",
            "last_name": "Smith",
            "password": "securepassword123",
        }
        response = self.client.post(self.register_url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["email"], "newuser@example.com")
        self.assertNotIn("password", response.data)

        created_user = User.objects.get(email="newuser@example.com")
        self.assertTrue(created_user.check_password("securepassword123"))

    def test_register_rejects_short_password(self):
        payload = {
            "email": "short@example.com",
            "password": "123",
        }
        response = self.client.post(self.register_url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)

    def test_profile_requires_authentication(self):
        response = self.client.get(self.profile_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_authenticated_user_can_view_and_update_profile(self):
        self.client.force_authenticate(user=self.user)

        get_response = self.client.get(self.profile_url)
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        self.assertEqual(get_response.data["email"], "existing@example.com")

        patch_response = self.client.patch(
            self.profile_url,
            {"first_name": "Janet"},
            format="json",
        )
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Janet")