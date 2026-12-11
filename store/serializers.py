from rest_framework import serializers
from typing import TYPE_CHECKING, Dict, Any
from decimal import Decimal
from django.contrib.auth import authenticate
from rest_framework.exceptions import AuthenticationFailed
from .utils import send_verification_email
import cloudinary.uploader
from rest_framework import serializers

# from django.contrib.auth import get_user_model
# User = get_user_model()


from .models import (
    # Category as CategoryType,
    Product as ProductType,
    Cart as CartType,
    Product_cart as ProductCartType,
    User as UserType,
    Order as OrderTypes,
    OrderedProduct as OrderproductTypes,
)

# =====================================================================
# USER SERIALIZERS
# =====================================================================


class GetUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserType
        fields = ["id", "name", "phone", "email", "image"]


class CreateUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserType
        fields = [
            "id",
            "name",
            "username",
            "phone",
            "email",
            "image",
            "password",
            "created_at",
            "updated_at",
        ]

        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {"password": {"write_only": True}}

    def create(self, validated_data: Dict[str, Any]) -> UserType:
        # Extracting password and removing it with .pop() to  Prevents Storing Raw Passwords
        password = validated_data.pop("password", None)

        # Hardcode core account flags directly into payload: force is_verified=False to require email verification, and is_active=True so Django's auth system can recognize the account during login.
        validated_data["is_verified"] = False
        validated_data["is_active"] = (
            True  # Ensure active so your login can read it later
        )

        # 2. Create the user instance with your remaining custom fields
        user = UserType.objects.create(**validated_data)

        # 3. Use Django's built-in tool to safely hash and set the password
        if password:
            user.set_password(password)
            user.save()

        # 4. ◄ NEW TRIGGER: Fire the frontend verification link immediately!
        send_verification_email(user)

        return user


class updateUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserType
        fields = [
            "name",
            "username",
            "phone",
            "email",
            "image",
            "password",
        ]
        extra_kwargs = {"password": {"write_only": True, "required": False}}

    def update(self, instance: "UserType", validated_data: Dict[str, Any]) -> UserType:
        # 1. Pop password before super().update() runs — prevents storing it as plain text
        password = validated_data.pop("password", None)

        # 2. If a new profile image is being uploaded, delete the old one from Cloudinary
        #    to avoid accumulating orphaned files that cost storage money
        new_image = validated_data.get("image")
        if new_image and instance.image:
            old_public_id = instance.image.name
            try:
                cloudinary.uploader.destroy(old_public_id)
            except Exception as e:
                print("DELETE FAILED:", e)

        # 3. Hash and apply the new password if one was provided
        if password:
            instance.set_password(password)

        # 4. Let the parent update() handle all remaining fields and call .save()
        return super().update(instance, validated_data)


# class UpdateUserSerializer(serializers.ModelSerializer):
#     class Meta:
#         model = UserType
#         fields = [
#             "name",
#             "username",
#             "phone",
#             "email",
#             "image",
#             "password",
#         ]
#         extra_kwargs = {"password": {"write_only": True, "required": False}}

#     def update(self, instance: "UserType", validated_data: Dict[str, Any]) -> UserType:
#         # 1. Pop the password so super().update() doesn't write plain text
#         password = validated_data.pop("password", None)

#         # 2. Handle Cloudinary cleanup
#         new_image = validated_data.get("image")
#         if new_image and instance.image:
#             old_public_id = instance.image.name
#             try:
#                 cloudinary.uploader.destroy(old_public_id)
#             except Exception as e:
#                 print("DELETE FAILED:", e)

#         # 3. Hash password safely if a new one was provided
#         if password:
#             instance.set_password(password)

#         # 4. Let super().update() update remaining fields (name, phone, image) and call .save()
#         return super().update(instance, validated_data)


class LoginSerializer(serializers.Serializer):
    # 1. Define the input fields required for logging in
    email = serializers.CharField(write_only=True)
    password = serializers.CharField(
        write_only=True,
        style={
            "input_type": "password"
        },  # Helps browsable API render a password dot-field
    )

    def validate(self, attrs):
        email = attrs.get("email")
        password = attrs.get("password")

        # 1. Django's authenticate() checks the credentials against the database.
        # user = authenticate(username=email, password=password)
        #    Returns None if wrong — never raises an exception itself.
        #    The "username" kwarg here is just authenticate()'s generic parameter
        #    name; it's matched against whatever USERNAME_FIELD ("email") is.
        user = authenticate(username=email, password=password)

        # 2. Reject invalid credentials — one message for both wrong email and wrong password
        #    (combining them prevents attackers from knowing which field was wrong)
        if not user:
            raise AuthenticationFailed("Invalid email or password.")

        # 3. Reject deactivated accounts
        if not user.is_active:
            raise AuthenticationFailed("This user account has been deactivated.")

        # 4. Reject unverified accounts, but also resend the verification email
        #    so the user isn't stuck if their original link expired
        if not user.is_verified:
            send_verification_email(user)
            raise AuthenticationFailed(
                "Your email is not verified. "
                "A new verification link has been sent to your email."
            )

        # 5. Attach the user object so the view can access it via serializer.validated_data["user"]
        attrs["user"] = user
        return attrs


# =====================================================================
# PRODUCT SERIALIZERS
# =====================================================================


class GetProductSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source="category.name", read_only=True)
    sizes = serializers.SerializerMethodField()

    class Meta:
        model = ProductType
        fields = [
            "id",
            "name",
            "price",
            "category",
            "sizes",
            "defaultSize",
            "image",
            "new_hit",
            "quantity",
        ]

    def get_sizes(self, obj):
        return ["S", "M", "L", "XL"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.image and (
            str(instance.image).startswith("http://")
            or str(instance.image).startswith("https://")
        ):
            data["image"] = str(instance.image)
        return data


class AdminGetProduct(serializers.ModelSerializer):
    category = serializers.CharField(source="category.name", read_only=True)
    sizes = serializers.SerializerMethodField()

    class Meta:
        model = ProductType
        fields = [
            "id",
            "name",
            "price",
            "category",
            "sizes",
            "defaultSize",
            "image",
            "new_hit",
            "quantity",
            "created_at",
            "updated_at",
        ]

    def get_sizes(self, obj):
        return ["S", "M", "L", "XL"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.image and (
            str(instance.image).startswith("http://")
            or str(instance.image).startswith("https://")
        ):
            data["image"] = str(instance.image)
        return data


class CreatProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductType
        fields = [
            "name",
            "price",
            "category",
            "defaultSize",
            "image",
            "new_hit",
            "quantity",
        ]

    def validate_price(self, value: Decimal) -> Decimal:
        # Step: Enforce zero-negative threshold pricing business logic
        if value <= 0:
            raise serializers.ValidationError(
                "Price must be a positive value greater than zero."
            )
        return value

    def create(self, validated_data: Dict[str, Any]) -> ProductType:

        return ProductType.objects.create(**validated_data)


class upddateProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductType
        fields = [
            "name",
            "price",
            "category",
            "defaultSize",
            "image",
            "new_hit",
            "quantity",
        ]

    def update(
        self, instance: "ProductType", validated_data: Dict[str, Any]
    ) -> "ProductType":
        # Delete old image from Cloudinary if a new one is being uploaded
        new_image = validated_data.get("image")
        if new_image and instance.image:
            old_public_id = instance.image.name
            try:
                cloudinary.uploader.destroy(old_public_id)
            except Exception:
                pass  # Don't crash the update if deletion fails

        return super().update(instance, validated_data)