import logging
import os
import uuid
from typing import Dict, Any
from decimal import Decimal, InvalidOperation

import requests
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from rest_framework import generics, serializers, status
from rest_framework.exceptions import APIException
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken

from .utils import send_password_reset_email, send_verification_email
import cloudinary.uploader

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
    Receipt as ReceiptType,
)

logger = logging.getLogger(__name__)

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

    @transaction.atomic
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


# =====================================================================
# PRODUCT-CART SERIALIZERS (CART ITEMS)
# =====================================================================


# 1. CART ITEM READ (VIEW DETAILS INSIDE THE CART)
class ProductCartDetailsSerializer(serializers.ModelSerializer):
    """Exposes deeply nested item attributes when reading active cart details."""

    # Step: Read product details to view product names/images inside a basket
    product = GetProductSerializer(read_only=True)

    class Meta:
        model = ProductCartType
        fields = ["id", "product", "quantity", "size"]


class AddToCartSerializer(serializers.ModelSerializer):
    """Processes validation logic whenever a user adds a product to a cart."""

    quantity = serializers.IntegerField(default=1)

    class Meta:
        model = ProductCartType
        fields = ["cart", "product", "quantity", "size"]
        validators = []  # ← disables model-level validators
        extra_kwargs = {
            "size": {"required": False, "allow_null": True, "allow_blank": True},
        }

    def get_validators(self):
        # ← THIS is what actually stops DRF's auto-generated UniqueTogetherValidator
        # Without this, DRF ignores validators=[] and still runs its own unique check
        return []

    def validate(self, attrs):
        product = attrs["product"]
        quantity = attrs["quantity"]
        cart = attrs["cart"]

        # Fall back to the product's default size if none was sent
        size = attrs.get("size") or product.defaultSize

        # 1. Check if this exact product+size combo already exists in the cart
        existing_item = ProductCartType.objects.filter(
            cart=cart, product=product, size=size
        ).first()

        # 2. How many units are already sitting in the cart for this line?
        already_in_cart = existing_item.quantity if existing_item else 0

        # 3. Would adding the requested quantity exceed stock?
        total_requested = already_in_cart + quantity

        if total_requested > product.quantity:
            raise serializers.ValidationError(
                f"Cannot add {quantity} more items. You already have {already_in_cart} in your cart, "
                f"and total stock is only {product.quantity}."
            )

        return attrs

    def create(self, validated_data):
        product = validated_data["product"]
        cart = validated_data["cart"]
        quantity = validated_data["quantity"]

        # Fall back to the product's default size if none was sent
        size = validated_data.get("size") or product.defaultSize

        # 1. Try to find an existing cart line for this product+size combo.
        #    If it doesn't exist, create it with the requested quantity.
        #    defaults= only applies on creation, not on lookup.
        cart_item, created = ProductCartType.objects.get_or_create(
            cart=cart,
            product=product,
            size=size,
            defaults={"quantity": quantity},
        )

        if not created:
            # 2. Line already exists — add to the existing quantity instead of duplicating
            cart_item.quantity += quantity
            cart_item.save()

        return cart_item


# =====================================================================
# CART SERIALIZERS
# =====================================================================


# 1. CART VIEW (READ WITH ITEMS LIST)
class CartSerializer(serializers.ModelSerializer):
    """Main overview point linking active consumers to their active items list."""

    # Step: Access child rows via reverse relationship lookup ('product_cart_set')
    items = ProductCartDetailsSerializer(
        source="product_cart_set", many=True, read_only=True
    )
    user_email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = CartType
        fields = ["id", "user", "user_email", "items"]


# 2. INITIALIZE CART (CREATE)
class CartCreateSerializer(serializers.ModelSerializer):
    """Used behind the scenes to automate creation hooks, like user registration signals."""

    class Meta:
        model = CartType
        fields = ["user"]

    def create(self, validated_data: Dict[str, Any]) -> "CartType":
        # Step: Standard record creation for new carts
        return CartType.objects.create(**validated_data)


# =====================================================================
# ORDER / OrderedProduct SERIALIZERS
# =====================================================================
class GetOrderedProduct(serializers.ModelSerializer):
    product = GetProductSerializer(read_only=True)

    class Meta:
        model = OrderproductTypes
        fields = ["id", "product", "order", "quantity", "price_at_purchase"]


class GetOrderSerializer(serializers.ModelSerializer):
    items = GetOrderedProduct(source="order_items", many=True, read_only=True)  # ← fix
    user_email = serializers.EmailField(
        source="user.email", read_only=True
    )  # ← add this

    class Meta:
        model = OrderTypes
        fields = [
            "id",
            "status",
            "total_price",
            "user",
            "items",
            "user_email",
            "created_at",
        ]


class AddOrderSerializer(serializers.ModelSerializer):
    items = GetOrderedProduct(source="order_items", many=True, read_only=True)  # ← fix

    class Meta:
        model = OrderTypes
        fields = [
            "id",
            "status",
            "total_price",
            "created_at",
            "updated_at",
            "user",
            "items",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "status",
            "total_price",
            "items",
        ]

    @transaction.atomic
    def create(self, validated_data: Dict[str, Any]) -> OrderTypes:
        user = validated_data["user"]
        cart_items = list(
            ProductCartType.objects.filter(cart__user=user)
            .select_related("product")
            .select_for_update()
        )
        if not cart_items:
            raise serializers.ValidationError(
                "Your cart is empty. Cannot place an order."
            )

        quantities: dict[int, int] = {}
        for item in cart_items:
            if not item.quantity or item.quantity < 1:
                raise serializers.ValidationError(
                    "Cart items must have a quantity greater than zero."
                )
            quantities[item.product_id] = (
                quantities.get(item.product_id, 0) + item.quantity
            )

        products = {
            product.pk: product
            for product in ProductType.objects.select_for_update().filter(
                pk__in=quantities
            )
        }
        if len(products) != len(quantities):
            raise serializers.ValidationError(
                "A product in your cart is no longer available."
            )
        for product_id, quantity in quantities.items():
            if quantity > products[product_id].quantity:
                raise serializers.ValidationError(
                    f"Not enough stock for {products[product_id].name}."
                )

        total_price = sum(
            (products[product_id].price * quantity)
            for product_id, quantity in quantities.items()
        )
        order = OrderTypes.objects.create(
            user=user,
            status=OrderTypes.StatusChoices.PENDING,
            total_price=total_price,
        )

        OrderproductTypes.objects.bulk_create(
            [
                OrderproductTypes(
                    order=order,
                    product=products[product_id],
                    quantity=quantity,
                    price_at_purchase=products[product_id].price,
                )
                for product_id, quantity in quantities.items()
            ]
        )
        for product_id, quantity in quantities.items():
            products[product_id].quantity -= quantity
        ProductType.objects.bulk_update(list(products.values()), ["quantity"])
        ProductCartType.objects.filter(pk__in=[item.pk for item in cart_items]).delete()

        return order


class CreateUser(generics.CreateAPIView):
    queryset = UserType.objects.all()
    serializer_class = CreateUserSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(
            {
                "message": "User created successfully",
                "data": GetUserSerializer(serializer.instance).data,
            },
            status=status.HTTP_201_CREATED,
            headers=headers,
        )


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "refresh": str(refresh),
                "access": str(refresh.access_token),
                "user": GetUserSerializer(user).data,
            }
        )


class UserUpdateView(generics.RetrieveUpdateAPIView):
    serializer_class = updateUserSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user


class ActivateAccountView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return self.activate(request.query_params)

    def post(self, request):
        return self.activate(request.data)

    def activate(self, data):
        uidb64 = data.get("uid")
        token = data.get("token")
        if not uidb64 or not token:
            return Response(
                {"detail": "Both uid and token are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user_id = force_str(urlsafe_base64_decode(uidb64))
            user = UserType.objects.get(pk=user_id)
        except (TypeError, ValueError, OverflowError, UserType.DoesNotExist):
            return Response(
                {"detail": "Invalid or expired activation link."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not default_token_generator.check_token(user, token):
            return Response(
                {"detail": "Invalid or expired activation link."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user.is_verified:
            user.is_verified = True
            user.save(update_fields=["is_verified"])
        return Response({"detail": "Account activated."})


class ProductCreateView(generics.CreateAPIView):
    queryset = ProductType.objects.all()
    serializer_class = CreatProductSerializer
    permission_classes = [IsAdminUser]
    authentication_classes = [JWTAuthentication]

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        product = response.data
        response.data = {
            "message": f'"{product["name"]}" was created successfully and is now available in the store.',
            "product": product,
        }
        return response


class ProductUpdateView(generics.UpdateAPIView):
    queryset = ProductType.objects.all()
    serializer_class = upddateProductSerializer
    permission_classes = [IsAdminUser]
    authentication_classes = [JWTAuthentication]
    lookup_url_kwarg = "product_id"


class ProductListView(generics.ListAPIView):
    queryset = ProductType.objects.select_related("category").all()
    serializer_class = GetProductSerializer
    permission_classes = [AllowAny]


class ProductDetailView(generics.RetrieveAPIView):
    queryset = ProductType.objects.select_related("category").all()
    serializer_class = GetProductSerializer
    permission_classes = [AllowAny]
    lookup_url_kwarg = "product_id"


class CartDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        cart, _ = CartType.objects.get_or_create(user=request.user)
        return Response(CartSerializer(cart).data)


class CartAddItemView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        cart, _ = CartType.objects.get_or_create(user=request.user)
        data = request.data.copy()
        data["cart"] = cart.pk

        serializer = AddToCartSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        item = serializer.save()
        return Response(
            ProductCartDetailsSerializer(item).data,
            status=status.HTTP_200_OK,
        )


class CartDecrementItemView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request, item_id):
        item = get_object_or_404(
            ProductCartType.objects.select_for_update().filter(
                cart__user=request.user
            ),
            pk=item_id,
        )
        if not item.quantity or item.quantity <= 1:
            item.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        item.quantity -= 1
        item.save(update_fields=["quantity"])
        return Response(ProductCartDetailsSerializer(item).data)


class CartRemoveItemView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def delete(self, request, item_id):
        item = get_object_or_404(
            ProductCartType.objects.filter(cart__user=request.user),
            pk=item_id,
        )
        item.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def post(self, request, item_id):
        return self.delete(request, item_id)


class OrderCheckoutView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    # Atomic: if Flutterwave fails, the order, stock and cart changes roll back
    @transaction.atomic
    def post(self, request):
        secret_key = os.environ.get("FLW_SECRET_KEY")
        if not secret_key:
            return Response(
                {"detail": "Payment is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        serializer = AddOrderSerializer(data={"user": request.user.pk})
        serializer.is_valid(raise_exception=True)
        order = serializer.save()

        receipt = ReceiptType.objects.create(
            order=order,
            user=request.user,
            tx_ref=uuid.uuid4().hex,
            amount_paid=order.total_price,
            currency=os.environ.get("FLW_CURRENCY", "NGN"),
        )
        link = self.create_payment_link(request, receipt, secret_key)
        return Response(
            {
                "success": True,
                "message": "Payment initialized successfully",
                "link": link,
                "order_id": order.pk,
            },
            status=status.HTTP_201_CREATED,
        )

    def create_payment_link(self, request, receipt, secret_key):
        user = request.user
        try:
            response = requests.post(
                "https://api.flutterwave.com/v3/payments",
                headers={"Authorization": f"Bearer {secret_key}"},
                json={
                    "tx_ref": receipt.tx_ref,
                    "amount": str(receipt.amount_paid),
                    "currency": receipt.currency,
                    # Frontend page; Flutterwave appends ?transaction_id=... to it
                    "redirect_url": os.environ.get(
                        "FRONTEND_DOMAIN", "http://localhost:5173"
                    ).rstrip("/")
                    + "/payment/verify",
                    "customer": {
                        "email": user.email,
                        "name": user.name,
                        "phonenumber": user.phone,
                    },
                },
                timeout=15,
            )
            if not response.ok:
                logger.error(
                    "Flutterwave rejected payment (%s): %s",
                    response.status_code,
                    response.text,
                )
            response.raise_for_status()
            return response.json()["data"]["link"]
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise APIException(
                "Could not start the payment with the payment provider."
            ) from exc


class OrderHistoryListView(generics.ListAPIView):
    serializer_class = GetOrderSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            OrderTypes.objects.filter(user=self.request.user)
            .prefetch_related("order_items__product")
            .order_by("-created_at")
        )


class OrderDetailView(generics.RetrieveAPIView):
    serializer_class = GetOrderSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = "order_id"

    def get_queryset(self):
        return (
            OrderTypes.objects.filter(user=self.request.user)
            .prefetch_related("order_items__product")
        )


class PaymentVerifyView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        transaction_id = request.query_params.get("transaction_id")
        if not transaction_id or not transaction_id.isdigit():
            return Response(
                {"detail": "A numeric transaction_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        secret_key = os.environ.get("FLW_SECRET_KEY")
        if not secret_key:
            return Response(
                {"detail": "Payment verification is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            response = requests.get(
                f"https://api.flutterwave.com/v3/transactions/{transaction_id}/verify",
                headers={"Authorization": f"Bearer {secret_key}"},
                timeout=10,
            )
            response.raise_for_status()
            result = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise APIException(
                "Could not verify the transaction with the payment provider."
            ) from exc

        payment = result.get("data")
        if result.get("status") != "success" or not isinstance(payment, dict):
            return Response(
                {"detail": "The payment provider did not confirm this transaction."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        tx_ref = payment.get("tx_ref")
        provider_id = payment.get("id")
        if not tx_ref or not provider_id:
            return Response(
                {"detail": "The provider response is missing transaction details."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        receipt = get_object_or_404(
            ReceiptType.objects.select_related("order"),
            tx_ref=tx_ref,
        )
        try:
            amount = Decimal(str(payment.get("amount")))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise APIException("The payment provider returned an invalid amount.") from exc

        if (
            payment.get("status") != "successful"
            or amount != receipt.amount_paid
            or payment.get("currency") != receipt.currency
        ):
            return Response(
                {"detail": "Payment details do not match the pending order."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            receipt = ReceiptType.objects.select_for_update().get(pk=receipt.pk)
            if (
                receipt.flw_transaction_id
                and receipt.flw_transaction_id != str(provider_id)
            ):
                return Response(
                    {"detail": "This receipt is linked to a different transaction."},
                    status=status.HTTP_409_CONFLICT,
                )
            if receipt.order.status not in (
                OrderTypes.StatusChoices.PENDING,
                OrderTypes.StatusChoices.PAID,
            ):
                return Response(
                    {"detail": "This order cannot be marked as paid."},
                    status=status.HTTP_409_CONFLICT,
                )

            receipt.flw_transaction_id = str(provider_id)
            receipt.status = ReceiptType.StatusChoices.SUCCESSFUL
            receipt.save(update_fields=["flw_transaction_id", "status"])
            if receipt.order.status != OrderTypes.StatusChoices.PAID:
                receipt.order.status = OrderTypes.StatusChoices.PAID
                receipt.order.save(update_fields=["status", "updated_at"])

        return Response(
            {
                "detail": "Payment verified.",
                "order": GetOrderSerializer(receipt.order).data,
            }
        )


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = UserType.objects.filter(
            email__iexact=serializer.validated_data["email"]
        ).first()
        if user:
            send_password_reset_email(user)
        return Response(
            {"detail": "If that account exists, a reset link has been sent."}
        )


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user_id = force_str(
                urlsafe_base64_decode(serializer.validated_data["uid"])
            )
            user = UserType.objects.get(pk=user_id)
        except (TypeError, ValueError, OverflowError, UserType.DoesNotExist):
            return Response(
                {"detail": "Invalid or expired password reset link."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not default_token_generator.check_token(
            user, serializer.validated_data["token"]
        ):
            return Response(
                {"detail": "Invalid or expired password reset link."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        new_password = serializer.validated_data["new_password"]
        try:
            validate_password(new_password, user)
        except DjangoValidationError as exc:
            return Response(
                {"new_password": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(new_password)
        user.save(update_fields=["password"])
        return Response({"detail": "Password has been reset."})


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True)