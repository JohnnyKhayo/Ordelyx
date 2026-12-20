from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import serializers

from apps.organizations.models import Membership, Organization

User = get_user_model()


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "is_active", "created_at", "updated_at",]
        read_only_fields = ["id", "slug", "is_active", "created_at", "updated_at",]


class OrganizationCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ["name"]

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Organization name cannot be empty.")
        return value

    @transaction.atomic
    def create(self, validated_data):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            raise serializers.ValidationError("Authentication required to create an organization.")

        for attempt in range(5):
            try:
                with transaction.atomic():
                    organization = Organization.objects.create(**validated_data)
                break
            except IntegrityError:
                if attempt == 4:
                    raise serializers.ValidationError({"name": "Could not generate a unique organization URL. Please try again."})
                
        Membership.objects.create(user=request.user,organization=organization, role=Membership.Role.OWNER,)
        return organization


# Read Serializer for Organization Members
class MembershipSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)

    class Meta:
        model = Membership
        fields = ["id", "email", "first_name", "last_name", "role", "is_active", "joined_at",]
        read_only_fields = ["id", "email", "first_name", "last_name", "joined_at"]


# Add / Reactivate Member Serializer (Blocks OWNER role)
class MembershipCreateSerializer(serializers.Serializer):
    # Only allow ADMIN and STAFF when adding members (never OWNER)
    ALLOWED_ROLES = [
        (Membership.Role.ADMIN, Membership.Role.ADMIN.label),
        (Membership.Role.STAFF, Membership.Role.STAFF.label),
    ]

    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=ALLOWED_ROLES, default=Membership.Role.STAFF,)

    def validate_email(self, value):
        normalized_email = value.strip().lower()
        try:
            user = User.objects.get(email=normalized_email, is_active=True)
        except User.DoesNotExist:
            raise serializers.ValidationError("No active user found with this email address.")
        return user

    def validate(self, attrs):
        organization = self.context["organization"]
        caller_membership = self.context["caller_membership"]
        target_user = attrs["email"]
        requested_role = attrs["role"]

        # [FIX B] Role Hierarchy: Only OWNER can add an ADMIN
        if (requested_role == Membership.Role.ADMIN
            and caller_membership.role != Membership.Role.OWNER):
            raise serializers.ValidationError({"role": "Only an organization owner can assign the Admin role."})

        attrs["target_user"] = target_user
        return attrs

    # Atomic transaction + UniqueConstraint fallback for concurrent requests
    @transaction.atomic
    def create(self, validated_data):
        organization = self.context["organization"]
        user = validated_data["target_user"]
        role = validated_data["role"]

        existing = (Membership.objects.select_for_update()
            .filter(organization=organization, user=user)
            .first())

        if existing:
            if existing.is_active:
                raise serializers.ValidationError({"email": "This user is already an active member of this organization."})
            # Reactivate previously deactivated membership
            existing.role = role
            existing.is_active = True
            existing.save(update_fields=["role", "is_active"])
            return existing

        try:
            return Membership.objects.create(user=user, organization=organization, role=role,)
        except IntegrityError:
            raise serializers.ValidationError({"email": "This user is already a member of this organization."})


# Update Member Role / Status Serializer
class MembershipUpdateSerializer(serializers.ModelSerializer):
    # Prevent promoting anyone to OWNER via standard role update
    ALLOWED_ROLES = [
        (Membership.Role.ADMIN, Membership.Role.ADMIN.label),
        (Membership.Role.STAFF, Membership.Role.STAFF.label),
    ]

    role = serializers.ChoiceField(choices=ALLOWED_ROLES, required=False)

    class Meta:
        model = Membership
        fields = ["role", "is_active"]