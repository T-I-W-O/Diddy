from django.contrib import admin

# Register your models here.
from .models import *
REGISTER = {StoreInformation, ProductSpecification, Activities, Notice, Slide, Customer, Product, Order, ProductImage, ProductSize, ProductColor, Coupon, Color, Review, Comment, Reply, PasswordResetCode, ShippingOrder, OrderDetail, GuestCustomer}
admin.site.register(REGISTER)