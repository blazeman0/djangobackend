from django.contrib import admin

from .models import (
    Cart,
    Category,
    Order,
    OrderedProduct,
    Product,
    Product_cart,
    Receipt,
    User,
)


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ["id", "email", "name", "is_staff", "is_active"]
    search_fields = ["email", "name"]
    list_filter = ["is_staff", "is_active"]
    # Passwords are hashed; change them with `manage.py changepassword`
    exclude = ["password"]


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["id", "name"]


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "price", "category", "quantity", "defaultSize", "new_hit"]
    list_filter = ["category", "new_hit"]
    search_fields = ["name"]


class ProductCartInline(admin.TabularInline):
    model = Product_cart
    extra = 0


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ["id", "user"]
    inlines = [ProductCartInline]


class OrderedProductInline(admin.TabularInline):
    model = OrderedProduct
    extra = 0


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["id", "user", "total_price"]
    inlines = [OrderedProductInline]


admin.site.register(Receipt)
