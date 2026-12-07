# --- Standard library ---
import json
import logging
import random
import re
import secrets
import string
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from smtplib import SMTPException

# --- Your own modules (keep these FIRST, see note below) ---
from .models import *
from .forms import *
from .decorators import *
from .custom_filters import *
from .context_processors import *

# --- Django and third party (keep these AFTER the star imports) ---
from anymail.exceptions import AnymailError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, logout, login as auth_login
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AnonymousUser, Group, User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail import BadHeaderError, EmailMultiAlternatives, send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Avg, BooleanField, Case, Count, F, IntegerField, OuterRef, Prefetch, Q,
    Subquery, Sum, Value, When,
)
from django.forms import inlineformset_factory
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.dateparse import parse_date
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.timesince import timesince
from django.utils.timezone import is_naive, make_aware, now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
# ---------------------------------------------------------------
# views.py  (make sure these imports exist at the top)
# ---------------------------------------------------------------
import logging

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST



import datetime as dt
from datetime import timedelta


def get_week_range(year, week):
    """Returns the start (Monday) and end (next Monday, exclusive) of the ISO week."""
    start_of_week = dt.datetime.strptime(f'{year}-W{week}-1', "%G-W%V-%u")  # Monday
    start_of_week = timezone.make_aware(start_of_week)
    end_of_week = start_of_week + timedelta(days=7)  # next Monday, not included
    return start_of_week, end_of_week


def percent_change(current, last):
    if last == 0:
        return 100 if current > 0 else 0
    return round(((current - last) / last) * 100)


@allowed_users(allowed_roles=['admin'])
@profile_complete_required
def shop(request):
    today = timezone.now()
    today_year, today_week = today.isocalendar()[0], today.isocalendar()[1]

    # Selected week from ?week=2025-W29, otherwise the current week
    try:
        year, week = map(int, request.GET.get('week', '').split('-W'))
        week_start, week_end = get_week_range(year, week)
    except ValueError:
        year, week = today_year, today_week
        week_start, week_end = get_week_range(year, week)

    # Current week range (based on today)
    current_start, current_end = get_week_range(today_year, today_week)

    # Last week, handling week 1 so we never get week 0
    if today_week == 1:
        last_year = today_year - 1
        last_week = dt.datetime(last_year, 12, 28).isocalendar()[1]  # last ISO week of previous year
    else:
        last_year = today_year
        last_week = today_week - 1
    last_start, last_end = get_week_range(last_year, last_week)

    # ------------------ Data Calculations ------------------
    counted = ['Ongoing', 'Delivered']  # cancelled (Inactive) orders are never counted

    # Orders: this week vs last week
    current_shipping_orders = (
        ShippingOrder.objects
        .filter(orders__status__in=counted,
                created_at__gte=current_start, created_at__lt=current_end)
        .distinct()
        .count()
    )
    last_shipping_orders = (
        ShippingOrder.objects
        .filter(orders__status__in=counted,
                created_at__gte=last_start, created_at__lt=last_end)
        .distinct()
        .count()
    )
    order_percent_change = percent_change(current_shipping_orders, last_shipping_orders)

    # Visitors for the selected week
    visits = Visitor.objects.filter(visited_at__gte=week_start, visited_at__lt=week_end)
    total_visits = visits.count()
    unique_visitors = visits.values('session_key').distinct().count()

    # Sales for the selected week (Order.date is a date, so compare dates)
    total_sales = Order.objects.filter(
        status__in=counted,
        date__gte=week_start.date(),
        date__lt=week_end.date(),
    ).aggregate(total=Sum('total_price'))['total'] or 0

    # New customers: this week vs last week
    current_customers = Customer.objects.filter(
        created_at__gte=current_start, created_at__lt=current_end).count()
    last_customers = Customer.objects.filter(
        created_at__gte=last_start, created_at__lt=last_end).count()
    customer_percent_change = percent_change(current_customers, last_customers)

    # ------------------ Slides ------------------
    slides = Slide.objects.all().order_by('-id')

    # ------------------ Context ------------------
    context = {
        'total_visits': total_visits,
        'unique_visitors': unique_visitors,
        'total_sales': total_sales,
        'slides': slides,
        'order_percent_change': order_percent_change,
        'this_week_order_count': current_shipping_orders,
        'selected_week': f"{year}-W{str(week).zfill(2)}",
        'new_customer_count': current_customers,
        'customer_percent_change': customer_percent_change,
    }

    return render(request, 'shop.html', context)


def verify_code(request, pk):  # Accept user ID from URL
    try:
        user = User.objects.get(pk=pk)  # Get user by primary key
    except User.DoesNotExist:
        return render(request, 'verify_code.html', {'error': 'User does not exist.'})

    if request.method == 'POST':
        entered_code = request.POST.get('code')

        try:
            reset_code = PasswordResetCode.objects.filter(user=user).latest('created_at')

            if reset_code.is_expired():
                return render(request, 'verify_code.html', {'error': 'Code expired. Please request a new one.', 'user': user})

            if entered_code == reset_code.code:
                return redirect('reset', pk=user.id, code=reset_code.code)

            else:
                return render(request, 'verify_code.html', {'error': 'Invalid code. Please try again.', 'user': user})

        except PasswordResetCode.DoesNotExist:
            return render(request, 'verify_code.html', {'error': 'No reset code found for this user.', 'user': user})

    # Initial GET request (page load)
    return render(request, 'verify_code.html', {'user': user})

def reset_password(request, pk, code):
    try:
        user = User.objects.get(pk=pk)
        reset_code = PasswordResetCode.objects.filter(user=user, code=code).latest('created_at')

        # Check expiration
        if reset_code.is_expired():
            return redirect('custom_send_email')  # Expired code

    except (User.DoesNotExist, PasswordResetCode.DoesNotExist):
        return redirect('custom_send_email')  # Invalid user or code

    if request.method == 'POST':
        form = ResetPasswordForm(request.POST)
        if form.is_valid():
            new_password = form.cleaned_data['new_password']
            user.set_password(new_password)
            user.save()
            return redirect('login')
    else:
        form = ResetPasswordForm()

    return render(request, 'reset_password.html', {'form': form})




def product(request, pk):
    product = get_object_or_404(Product, id=pk)
    category = product.category
    goods = Product.objects.filter(category=category).exclude(id=pk)

    # Get customer if authenticated
    customer = None
    if request.user.is_authenticated and not isinstance(request.user, AnonymousUser):
        customer = Customer.objects.filter(user=request.user).first()

    # Guest customer from session
    session_key = request.session.session_key or request.session.save() or request.session.session_key
    guest_customer, _ = GuestCustomer.objects.get_or_create(session_key=session_key)

    # Get admin and customer groups
    admin_group = Group.objects.get(name="admin")
    customer_group = Group.objects.get(name="customer")

    # Annotate comments with group priority (admins = 0, others = 1), sort latest first
    comments = (
        Comment.objects.filter(product=product)
        .select_related('customer__user', 'guest_customer')
        .prefetch_related("replies")
        .annotate(
            group_order=Case(
                When(Q(customer__user__groups=admin_group), then=Value(0)),
                default=Value(1),
                output_field=IntegerField()
            )
        )
        .order_by('group_order', '-time')
    )

    rating_data = product.comments.aggregate(
        average_rating=Avg('rating'),
        total_reviews=Count('rating')
    )
    average_rating = round(rating_data['average_rating'] or 0, 1)
    total_reviews = rating_data['total_reviews']


    # Product images
    main_images = product.images.filter(type='Main')
    other_images = product.images.filter(type='Other')
    product.main_image = main_images.first()

    # Size variants and color logic
    size_variants = ProductSize.objects.filter(product=product).prefetch_related('colors')
    color_variants = ProductColor.objects.filter(product=product).prefetch_related('colors').first()

    has_sizes = size_variants.exists()
    has_colors_only = not has_sizes and color_variants and color_variants.colors.exists()

    # Create size -> colors mapping
    size_color_map = {}
    for variant in size_variants:
        size_color_map[variant.size] = [color.color_name for color in variant.colors.all()]

    context = {
        'product': product,
        'main_images': main_images,
        'other_images': other_images,
        'comments': comments,
        'reply': Reply.objects.all(),  # optional: can be optimized
        'customer': customer,
        'guest_customer': guest_customer,
        'average_rating': average_rating,
        'total_reviews': total_reviews,
        'goods': goods,
        # new context for variant handling
        'has_sizes': has_sizes,
        'has_colors_only': has_colors_only,
        'size_color_map': size_color_map,
        'color_variants': color_variants,
    }

    return render(request, 'description.html', context)


def register(request):
    if request.method == 'POST':
        form = RegistrationForm(request.POST)
        if form.is_valid():
            # Extract form data
            username = form.cleaned_data['username']
            first_name = form.cleaned_data['first_name']
            last_name = form.cleaned_data['last_name']
            number = form.cleaned_data['number']
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']

            # Create the user
            user = User.objects.create_user(
                username=username,
                password=password,
                first_name=first_name,
                last_name=last_name,
                email=email
            )
            user.save()

            # Assign the user to the 'customer' group
            try:
                customer_group = Group.objects.get(name='customer')
                customer_group.user_set.add(user)
            except Group.DoesNotExist:
                messages.error(request, "Customer group does not exist. Please contact the admin.")
                return render(request, 'register.html', {'form': form})

            # Create a Customer instance
            customer = Customer.objects.create(
                user=user,
                username=username,
                first_name=first_name,
                last_name=last_name,
                number=number,
                email=email,
            )
            customer.save()

            messages.success(request, "Registration successful. You can now log in.")
            return redirect('login')
        else:
            # Form is invalid; display specific error messages
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field.capitalize()}: {error}")
    else:
        form = RegistrationForm()

    return render(request, 'register.html', {'form': form})




# ---------------------------------------------------------------
# Settings for the code
# ---------------------------------------------------------------
LINK_CODE_MAX_ATTEMPTS = 5      # wrong guesses allowed per code
LINK_CODE_RESEND_SECONDS = 60   # wait between codes
LINK_CODE_MAX_PER_HOUR = 5      # max codes per hour


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------
def get_matching_guests(customer):
    """Guest records that used the same email as this customer."""
    email = (customer.email or "").strip()
    if not email:
        return GuestCustomer.objects.none()
    return GuestCustomer.objects.filter(email__iexact=email)


def summarize_guest_activity(guests):
    """Counts only. Nothing private is shown before the email is verified."""
    return {
        "orders": Order.objects.filter(guest_customer__in=guests).count(),
        "comments": Comment.objects.filter(guest_customer__in=guests).count(),
        "bag_items": Activities.objects.filter(guest_customer__in=guests, cart=True).count(),
        "notices": Notice.objects.filter(guest_customer__in=guests).count(),
    }


def has_guest_activity(customer):
    """True if we should ask this customer about linking."""
    if customer is None or customer.guest_link_declined:
        return False
    guests = get_matching_guests(customer)
    if not guests.exists():
        return False
    return sum(summarize_guest_activity(guests).values()) > 0


def transfer_guest_data(customer):
    """What signal.py used to do. All-or-nothing."""
    with transaction.atomic():
        for guest in get_matching_guests(customer):
            Order.objects.filter(guest_customer=guest).update(customer=customer, guest_customer=None)
            ShippingOrder.objects.filter(guest_customer=guest).update(customer=customer, guest_customer=None)

            # If the customer already has the exact same item in their bag, keep theirs
            for item in Activities.objects.filter(guest_customer=guest, cart=True):
                already_there = Activities.objects.filter(
                    customer=customer,
                    product=item.product,
                    selected_size=item.selected_size,
                    selected_color=item.selected_color,
                    cart=True,
                ).exists()
                if already_there:
                    item.delete()
            Activities.objects.filter(guest_customer=guest).update(customer=customer, guest_customer=None)

            Comment.objects.filter(guest_customer=guest).update(customer=customer, guest_customer=None)
            Notice.objects.filter(guest_customer=guest).update(customer=customer, guest_customer=None)
            Notice.objects.filter(from_guest_customer=guest).update(
                from_customer=customer, from_guest_customer=None
            )

            guest.delete()  # nothing points at it any more





# ---------------------------------------------------------------
# Views
# ---------------------------------------------------------------
@login_required
def link_guest_prompt(request):
    """Step 1: 'We found earlier activity with your email. Link it?'"""
    customer = Customer.objects.filter(user=request.user).first()
    if not customer or not has_guest_activity(customer):
        return redirect("home")

    if request.method == "POST":
        choice = request.POST.get("choice")

        if choice == "yes":
            try:
                ok, error = _send_link_code(request.user, customer)
            except Exception as exc:
                print("Guest link email failed:", exc)
                ok, error = False, "We couldn't send the code right now. Please try again."
            if not ok:
                messages.error(request, error)
                return redirect("link_guest_prompt")
            return redirect("link_guest_verify")

        if choice == "no":
            if request.POST.get("remember"):
                customer.guest_link_declined = True
                customer.save(update_fields=["guest_link_declined"])
            return redirect("home")

    guests = get_matching_guests(customer)
    return render(request, "link_guest_prompt.html", {
        "summary": summarize_guest_activity(guests),
        "masked_email": mask_email(customer.email),
    })


@login_required
def link_guest_verify(request):
    """Step 2: enter the 5-digit code, then transfer and go home."""
    customer = Customer.objects.filter(user=request.user).first()
    if not customer or not has_guest_activity(customer):
        return redirect("home")

    code_obj = GuestLinkCode.objects.filter(user=request.user, used=False).order_by("-created_at").first()
    if not code_obj:
        return redirect("link_guest_prompt")

    if request.method == "POST":
        entered = (request.POST.get("code") or "").strip()

        if code_obj.is_expired() or code_obj.attempts >= LINK_CODE_MAX_ATTEMPTS:
            messages.error(request, "This code is no longer valid. Please request a new one.")
        elif check_password(entered, code_obj.code_hash):
            code_obj.used = True
            code_obj.save(update_fields=["used"])
            transfer_guest_data(customer)
            messages.success(request, "Done! Your previous activity has been linked to your account.")
            return redirect("home")
        else:
            code_obj.attempts += 1
            code_obj.save(update_fields=["attempts"])
            left = LINK_CODE_MAX_ATTEMPTS - code_obj.attempts
            if left > 0:
                messages.error(request, f"Incorrect code. {left} attempt{'s' if left != 1 else ''} left.")
            else:
                messages.error(request, "Too many wrong attempts. Please request a new code.")

    return render(request, "link_guest_verify.html", {
        "masked_email": mask_email(customer.email),
    })


@login_required
@require_POST
def link_guest_resend(request):
    customer = Customer.objects.filter(user=request.user).first()
    if not customer or not has_guest_activity(customer):
        return redirect("home")

    try:
        ok, error = _send_link_code(request.user, customer)
    except Exception as exc:
        print("Guest link email failed:", exc)
        ok, error = False, "We couldn't send the code right now. Please try again."

    if ok:
        messages.success(request, "A new code has been sent.")
    else:
        messages.error(request, error)
    return redirect("link_guest_verify")


# ---------------------------------------------------------------
# Updated login_view (only the customer branch changed)
# ---------------------------------------------------------------
def login_view(request):
    if request.method == "POST":
        username = request.POST.get('username')
        password = request.POST.get('password')

        user = authenticate(request, username=username, password=password)

        if user is not None:
            if user.groups.filter(name='customer').exists():
                auth_login(request, user)

                # Optional: log this login as a Visitor
                session_key = request.session.session_key
                if not session_key:
                    request.session.create()
                    session_key = request.session.session_key

                try:
                    customer = Customer.objects.get(user=user)
                except Customer.DoesNotExist:
                    customer = None

                Visitor.objects.create(
                    session_key=session_key,
                    ip_address=request.META.get('REMOTE_ADDR'),
                    customer=customer,
                    visited_at=now()
                )

                # NEW: earlier guest activity with this email? Ask before going home.
                if has_guest_activity(customer):
                    return redirect('link_guest_prompt')

                return redirect('home')

            elif user.groups.filter(name='admin').exists():
                auth_login(request, user)
                return redirect('shop')

            else:
                messages.error(request, "You do not have the appropriate permissions.")
                return redirect('login')
        else:
            messages.error(request, "Invalid username or password.")
            return redirect('login')

    return render(request, 'login.html')

def logoutpage(request):
    logout(request)
    return redirect('login')



def home(request):
    now = timezone.now()
    Coupon.objects.filter(is_active=True, expires_at__isnull=False, expires_at__lt=now).update(is_active=False)
    Notice.objects.filter(broadcast=True, expiry__lt=now).delete()

    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    customer = None
    guest_customer = None

    if request.user.is_authenticated and not isinstance(request.user, AnonymousUser):
        try:
            customer = Customer.objects.get(user=request.user)
        except Customer.DoesNotExist:
            customer = None
    else:
        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
        except GuestCustomer.DoesNotExist:
            guest_customer = None

    # === Visitor Tracking ===
    ip = request.META.get('REMOTE_ADDR')
    Visitor.objects.create(
        session_key=session_key,
        ip_address=ip,
        customer=customer,
        guest_customer=guest_customer
    )

    # === Search & Price Filtering ===
    query = request.GET.get('q', '').strip()
    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')
    filters = Q()

    if query:
        filters &= Q(name__icontains=query)

    if min_price:
        try:
            filters &= Q(price__gte=float(min_price))
        except ValueError:
            pass

    if max_price:
        try:
            filters &= Q(price__lte=float(max_price))
        except ValueError:
            pass

    # Base queryset with prefetched images
    base_products = Product.objects.filter(filters).order_by('-created_at').prefetch_related(
        Prefetch('images', queryset=ProductImage.objects.all()),
        Prefetch('size_variants', queryset=ProductSize.objects.prefetch_related('colors')),
        Prefetch('color_variants', queryset=ProductColor.objects.prefetch_related('colors')),
    )

    # Annotate 'in_cart' status
    if customer:
        cart_subquery = Activities.objects.filter(product=OuterRef('pk'), customer=customer, cart=True)
        base_products = base_products.annotate(in_cart=Subquery(cart_subquery.values('cart')[:1], output_field=BooleanField()))
    elif guest_customer:
        cart_subquery = Activities.objects.filter(product=OuterRef('pk'), guest_customer=guest_customer, cart=True)
        base_products = base_products.annotate(in_cart=Subquery(cart_subquery.values('cart')[:1], output_field=BooleanField()))
    else:
        base_products = base_products.annotate(in_cart=Value(False, output_field=BooleanField()))

    # Process main images for products
    for product in base_products:
        main_img = next((img for img in product.images.all() if img.type == 'Main'), None)
        if not main_img and product.images.exists():
            main_img = product.images.first()
        product.main_image = main_img

    search_results = base_products if query or min_price or max_price else None

    # === Group Products by Category (Max 10 per horizontal track) ===
    category_choices = [choice[0] for choice in Product.CATEGORY_CHOICES]
    categories_data = []

    for cat_code in category_choices:
        cat_products = [p for p in base_products if p.category == cat_code]
        if cat_products:
            categories_data.append({
                'name': cat_code,
                'slug': cat_code,
                'products': cat_products[:10],  # Maximum 10 items initially before View All
                'total_count': len(cat_products)
            })

    # === Admin Profile Lookup ===
    admin = None
    try:
        admin_user = User.objects.filter(groups__name='admin').first()
        if admin_user:
            admin = Customer.objects.filter(user=admin_user).first()
    except Exception:
        admin = None

    # === Notices ===
    broadcast_notices = Notice.objects.filter(broadcast=True).order_by('-created_at')
    personal_notices = []
    if customer:
        personal_notices = Notice.objects.filter(customer=customer, broadcast=False, read=False).order_by('-created_at')
    elif guest_customer:
        personal_notices = Notice.objects.filter(guest_customer=guest_customer, broadcast=False, read=False).order_by('-created_at')

    context = {
        'categories_data': categories_data,
        'search_query': query,
        'search_results': search_results,
        'min_price': min_price if min_price else '',
        'max_price': max_price if max_price else '',
        'customer': customer,
        'admin': admin,
        'broadcast_notices': broadcast_notices,
        'personal_notices': personal_notices,
        'slides': Slide.objects.all(),
    }
    return render(request, 'home.html', context)



def category_view(request, category_name):
    customer = None
    if request.user.is_authenticated and not isinstance(request.user, AnonymousUser):
        try:
            customer = Customer.objects.get(user=request.user)
        except Customer.DoesNotExist:
            customer = None

    query = request.GET.get('q')
    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')

    filters = Q(category__iexact=category_name)

    if query:
        filters &= Q(name__icontains=query)

    if min_price:
        try:
            filters &= Q(price__gte=float(min_price))
        except ValueError:
            pass
            
    if max_price:
        try:
            filters &= Q(price__lte=float(max_price))
        except ValueError:
            pass

    products_list = Product.objects.filter(filters).order_by('-created_at').prefetch_related(
        Prefetch('images', queryset=ProductImage.objects.all()),
        Prefetch('size_variants', queryset=ProductSize.objects.prefetch_related('colors')),
        Prefetch('color_variants', queryset=ProductColor.objects.prefetch_related('colors')),
    )

    for product in products_list:
        product.main_image = product.images.filter(type='Main').first()
        if customer:
            activity = Activities.objects.filter(product=product, customer=customer).first()
            product.in_cart = activity.cart if activity else False
        else:
            product.in_cart = False

    paginator = Paginator(products_list, 15)
    page_number = request.GET.get('page')
    products = paginator.get_page(page_number)

    admin = User.objects.filter(groups__name='admin').first()
    admin_customer = Customer.objects.filter(user=admin).first() if admin else None

    context = {
        'products': products,
        'category_name': category_name,
        'notices': Notice.objects.all(),
        'slides': Slide.objects.all(),
        'query': query,
        'min_price': min_price if min_price else '',
        'max_price': max_price if max_price else '',
        'customer': customer,
        'admin': admin_customer,
    }
    return render(request, 'categories.html', context)

@require_POST
def mark_notice_read(request, notice_id):
    notice = get_object_or_404(Notice, id=notice_id, broadcast=False)

    if request.user.is_authenticated:
        customer = getattr(request.user, 'customer', None)
        allowed = bool(customer) and notice.customer_id == customer.pk
    else:
        guest = GuestCustomer.objects.filter(session_key=request.session.session_key).first()
        allowed = bool(guest) and notice.guest_customer_id == guest.pk

    if not allowed:
        return HttpResponse(status=403)

    action = request.POST.get('action', 'read')   # toast sends "seen" or "read"
    fields = []

    if not notice.toasted:
        notice.toasted = True
        fields.append('toasted')

    if action != 'seen' and not notice.read:
        notice.read = True
        fields.append('read')

    if fields:
        notice.save(update_fields=fields)
    return HttpResponse(status=204)

def order_confirm(request):
    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    customer = None
    guest_customer = None
    latest_transaction = None

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            latest_transaction = (
                Order.objects
                .filter(customer=customer, status='Ongoing')
                .order_by('-date', '-id')
                .values('transaction_id')
                .first()
            )
        except Customer.DoesNotExist:
            customer = None
    else:
        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            latest_transaction = (
                Order.objects
                .filter(guest_customer=guest_customer, status='Ongoing')
                .order_by('-date', '-id')
                .values('transaction_id')
                .first()
            )
        except GuestCustomer.DoesNotExist:
            guest_customer = None

    orders = []
    order_details = []
    shipping = None
    total_quantity = 0
    total_price = 0
    coupon_display = None
    
    subtotal = 0

    if latest_transaction:
        latest_transaction_id = latest_transaction['transaction_id']

        main_images = Prefetch(
            'product__images',
            queryset=ProductImage.objects.filter(type='Main'),
            to_attr='main_images'
        )

        order_filter = {'status': 'Ongoing', 'transaction_id': latest_transaction_id}
        if customer:
            order_filter['customer'] = customer
        elif guest_customer:
            order_filter['guest_customer'] = guest_customer

        orders = (
            Order.objects
            .filter(**order_filter)
            .select_related('product')
            .prefetch_related('details__size', 'details__colors', main_images)
        )

        order_details = (
            OrderDetail.objects
            .filter(order__in=orders)
            .prefetch_related('colors', 'size')
        )

        shipping_filter = {'orders__in': orders}
        if customer:
            shipping_filter['customer'] = customer
        elif guest_customer:
            shipping_filter['guest_customer'] = guest_customer

        shipping = (
            ShippingOrder.objects
            .filter(**shipping_filter)
            .distinct()
            .first()
        )

        total_quantity = orders.aggregate(total=Sum('quantity'))['total'] or 0
        total_price = orders.aggregate(total=Sum('total_price'))['total'] or 0

        # Default subtotal is total_price
        subtotal = total_price
        subtotal = total_price  # Default

        # Check coupon logic
        if shipping and shipping.coupon:
            print("Coupon exists.")

            coupon = shipping.coupon
            coupon_linked = False

            if customer and coupon.used_by_customer.filter(pk=customer.pk).exists():
                coupon_linked = True
                print("Coupon is linked to this authenticated user.")
            elif guest_customer and coupon.used_by_guest.filter(pk=guest_customer.pk).exists():
                coupon_linked = True
                print("Coupon is linked to this guest user.")
            else:
                print("Coupon isn't linked to this user.")

            if coupon_linked:
                if coupon.one_time_use:
                    print("Coupon is one-time use = True.")
                else:
                    print("Coupon is one-time use = False.")

                if coupon.is_percent:
                    discount_rate = coupon.amount / 100
                    try:
                        subtotal = total_price / (1 - discount_rate)
                        print(f"Calculated subtotal from {coupon.amount}% discount: {subtotal}")
                        coupon_display = f"-{coupon.amount}%"
                    except ZeroDivisionError:
                        subtotal = total_price  # fallback
                        print("Invalid discount rate of 100%. Subtotal fallback to total_price.")
                else:
                    subtotal = total_price + coupon.amount
                    coupon_display = f"-₦{coupon.amount}"
                    print(f"Calculated subtotal from ₦{coupon.amount} discount: {subtotal}")
        else:
            print("Coupon doesn't exist.")


    context = {
        'orders': orders,
        'order_details': order_details,
        'shipping': shipping,
        'customer': customer,
        'guest_customer': guest_customer,
        'total_quantity': total_quantity,
        'total_price': total_price,
        'coupon_display': coupon_display,
        'subtotal': subtotal,
    }

    return render(request, 'order_confirm.html', context)



logger = logging.getLogger(__name__)



def profile(request):
    shipping_orders = []
    customer = None
    guest_customer = None
    notices = []

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            shipping_orders = ShippingOrder.objects.filter(customer=customer).order_by('-id')[:5]
            notices = Notice.objects.filter(
                customer=customer, broadcast=False
            ).order_by('-created_at')[:5]
        except Customer.DoesNotExist:
            pass
    else:
        session_key = request.session.session_key
        if not session_key:
            request.session.create()
            session_key = request.session.session_key

        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            shipping_orders = ShippingOrder.objects.filter(guest_customer=guest_customer).order_by('-id')[:5]
            notices = Notice.objects.filter(
                guest_customer=guest_customer, broadcast=False
            ).order_by('-created_at')[:5]
        except GuestCustomer.DoesNotExist:
            pass

    # Build order summary
    order_data = []
    for ship in shipping_orders:
        orders = ship.orders.all()
        total = orders.aggregate(total=Sum('total_price'))['total'] or 0
        date = orders.first().date if orders.exists() else None
        status = orders.first().status if orders.exists() else "Unknown"
        order_data.append({
            'transaction_id': orders.first().transaction_id if orders.exists() else "Unknown",
            'date': date,
            'total': total,
            'status': status,
            'shipping_id': ship.id,
        })

    latest_saved_shipping = ShippingOrder.objects.filter(
        customer=customer if customer else None,
        guest_customer=guest_customer if guest_customer else None,
        save_status='Save'
    ).order_by('-id').first()

    return render(request, 'profile.html', {
        'order_data': order_data,
        'customer': customer,
        'guest_customer': guest_customer,
        'latest_saved_shipping': latest_saved_shipping,
        'notices': notices,
    })

@csrf_exempt
def update_profile(request):
    if request.method == "POST":
        user = request.user
        customer = user.customer

        if request.content_type.startswith('multipart/form-data'):
            first_name = request.POST.get('first_name', '').strip()
            last_name = request.POST.get('last_name', '').strip()
            email = request.POST.get('email', '').strip()
            number = request.POST.get('number', '').strip()
            image = request.FILES.get('image')

            # Check for duplicate email
            if User.objects.filter(email=email).exclude(pk=user.pk).exists():
                return JsonResponse({"status": "error", "message": "This email is already in use."})

            # Update User model
            user.first_name = first_name
            user.last_name = last_name
            user.email = email
            user.save()

            # Update Customer model
            customer.first_name = first_name
            customer.last_name = last_name
            customer.email = email
            customer.number = number
            if image:
                customer.image = image
            customer.save()

            return JsonResponse({"status": "success"})

        return JsonResponse({"status": "error", "message": "Invalid request format."})

@login_required
@csrf_exempt
def verify_current_password(request):
    if request.method == "POST":
        data = json.loads(request.body)
        current_password = data.get('current_password')

        if not request.user.check_password(current_password):
            return JsonResponse({"status": "error", "message": "Current password is incorrect."})

        return JsonResponse({"status": "success"})

@csrf_exempt
@login_required
def change_password(request):
    if request.method == "POST":
        data = json.loads(request.body)
        new_password = data.get('new_password')

        user = request.user
        user.set_password(new_password)
        user.save()

        return JsonResponse({"status": "success"})



def get_cart_count(request):
    """Total quantity in the current user's or guest's cart."""
    if request.user.is_authenticated:
        customer = Customer.objects.filter(user=request.user).first()
        if not customer:
            return 0
        qs = Activities.objects.filter(customer=customer, cart=True)
    else:
        session_key = request.session.session_key
        guest = GuestCustomer.objects.filter(session_key=session_key).first() if session_key else None
        if not guest:
            return 0
        qs = Activities.objects.filter(guest_customer=guest, cart=True)
    return qs.aggregate(total=Sum('quantity'))['total'] or 0


def cart_count_api(request):
    """
    Returns the current total quantity of items in the user's or guest's cart for AJAX badge updates.
    """
    return JsonResponse({'count': get_cart_count(request)})


@csrf_exempt
def add_to_cart(request, product_id):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            quantity = int(data.get('quantity', 1))
            size = data.get('size')
            color = data.get('color')
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'success': False, 'message': 'Invalid data format'}, status=400)

        try:
            product = Product.objects.get(id=product_id)
        except Product.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Product not found'}, status=404)

        # ✅ Use discounted price if available
        price = product.discounted_price if product.discounted_price is not None and product.discounted_price > 0 else product.price

        # ✅ LOGGED-IN USER
        if request.user.is_authenticated:
            try:
                customer = Customer.objects.get(user=request.user)

                existing = Activities.objects.filter(
                    customer=customer,
                    product=product,
                    selected_size=size,
                    selected_color=color,
                    cart=True
                ).first()

                if existing:
                    if existing.quantity == quantity:
                        print("🟡 Already in cart (authenticated user)")
                        return JsonResponse({'success': False, 'message': 'Already in cart'})
                    else:
                        existing.quantity = quantity
                        existing.save()
                        print("🟢 Quantity updated (authenticated user)")
                        return JsonResponse({
                            'success': True,
                            'message': 'Quantity updated',
                            'cart_count': get_cart_count(request),
                        })
                else:
                    Activities.objects.create(
                        customer=customer,
                        product=product,
                        selected_size=size,
                        selected_color=color,
                        quantity=quantity,
                        price=price,
                        cart=True
                    )
                    print("🟢 New activity created (authenticated user)")
                    return JsonResponse({
                        'success': True,
                        'message': 'Product added to cart',
                        'cart_count': get_cart_count(request),
                    })

            except Customer.DoesNotExist:
                return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)

        # ✅ GUEST USER
        else:
            session_key = request.session.session_key
            if not session_key:
                request.session.create()
                session_key = request.session.session_key

            # Get or create guest customer
            guest_customer, created = GuestCustomer.objects.get_or_create(session_key=session_key)
            if created:
                guest_customer.first_name = f"Guest-{session_key[:6]}"
                guest_customer.save()
                print(f"🆕 Created new GuestCustomer: {guest_customer}")

            # Check for existing matching entry
            existing = Activities.objects.filter(
                guest_customer=guest_customer,
                product=product,
                selected_size=size,
                selected_color=color,
                cart=True
            ).first()

            if existing:
                if existing.quantity == quantity:
                    print("🟡 Already in cart (guest user)")
                    return JsonResponse({'success': False, 'message': 'Already in cart'})
                else:
                    existing.quantity = quantity
                    existing.save()
                    print("🟢 Quantity updated (guest user)")
                    return JsonResponse({
                        'success': True,
                        'message': 'Quantity updated',
                        'cart_count': get_cart_count(request),
                    })
            else:
                Activities.objects.create(
                    guest_customer=guest_customer,
                    product=product,
                    selected_size=size,
                    selected_color=color,
                    quantity=quantity,
                    price=price,
                    cart=True
                )
                print("🟢 New activity created (guest user)")
                return JsonResponse({
                    'success': True,
                    'message': 'Product added to cart',
                    'cart_count': get_cart_count(request),
                })

    # Optional: Clean session cart if any (even though you're no longer using it)
    if 'cart' in request.session:
        del request.session['cart']
        request.session.modified = True
        print("🧹 Old session cart cleared")

    return JsonResponse({'success': False, 'message': 'Invalid request method'}, status=405)

@csrf_exempt
def remove_from_cart(request, activity_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Invalid request method'}, status=405)

    try:
        activity = Activities.objects.get(id=activity_id)
    except Activities.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Activity not found'}, status=404)

    deleted = False
    # Authenticated user
    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            if activity.customer == customer:
                activity.delete()
                deleted = True
        except Customer.DoesNotExist:
            pass
    else:
        # Guest user
        session_key = request.session.session_key
        if session_key:
            try:
                guest = GuestCustomer.objects.get(session_key=session_key)
                if activity.guest_customer == guest:
                    activity.delete()
                    deleted = True
            except GuestCustomer.DoesNotExist:
                pass

    if not deleted:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=403)

    # Calculate remaining cart count
    count = 0
    if request.user.is_authenticated:
        customer = Customer.objects.filter(user=request.user).first()
        if customer:
            count = Activities.objects.filter(customer=customer, cart=True).aggregate(total=Sum('quantity'))['total'] or 0
    else:
        session_key = request.session.session_key
        if session_key:
            guest = GuestCustomer.objects.filter(session_key=session_key).first()
            if guest:
                count = Activities.objects.filter(guest_customer=guest, cart=True).aggregate(total=Sum('quantity'))['total'] or 0

    return JsonResponse({'success': True, 'message': 'Item removed successfully', 'cart_count': count})

def view_cart(request):
    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    raw_activities = []
    customer = None
    guest = None

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            raw_activities = Activities.objects.filter(customer=customer, cart=True).select_related('product')
        except Customer.DoesNotExist:
            pass
    else:
        try:
            guest = GuestCustomer.objects.get(session_key=session_key)
            raw_activities = Activities.objects.filter(guest_customer=guest, cart=True).select_related('product')
        except GuestCustomer.DoesNotExist:
            pass

    # Remove activities where product.limit == 0
    for act in raw_activities:
        if act.product and act.product.limit == 0:
            act.cart = False
            act.save()

    # Refresh filtered activities after cleanup
    if request.user.is_authenticated and customer:
        raw_activities = Activities.objects.filter(customer=customer, cart=True).select_related('product')
    elif guest:
        raw_activities = Activities.objects.filter(guest_customer=guest, cart=True).select_related('product')
    else:
        raw_activities = []

    # Enrich each activity for template display
    enriched_activities = []
    for act in raw_activities:
        enriched_activities.append({
            "id": act.id,
            "product": act.product,
            "quantity": act.quantity,
            "price": float(act.price),  # Ensure float for JSON serialization
            "total_price": float(act.quantity * act.price),
            "selected_color": act.selected_color,
            "selected_size": act.selected_size,
            "details": f"{act.quantity} - {act.selected_color or '-'}"
                       f"{(' size ' + act.selected_size) if act.selected_size else ''}"
        })

    # --- Coupon Logic Integration ---
    applied_coupon_data = request.session.get('applied_coupon', None)

    if applied_coupon_data:
        try:
            coupon = Coupon.objects.get(code__iexact=applied_coupon_data['code'], is_active=True)
            if coupon.expires_at and timezone.now() > coupon.expires_at:
                del request.session['applied_coupon']
                applied_coupon_data = None
            elif coupon.one_time_use and (coupon.used_by_customer.exists() or coupon.used_by_guest.exists()):
                del request.session['applied_coupon']
                applied_coupon_data = None
            else:
                applied_coupon_data = {
                    'code': coupon.code,
                    'amount': float(coupon.amount),
                    'is_percent': coupon.is_percent
                }
        except Coupon.DoesNotExist:
            request.session.pop('applied_coupon', None)
            applied_coupon_data = None
        except Exception as e:
            print(f"Error re-validating coupon: {e}")
            request.session.pop('applied_coupon', None)
            applied_coupon_data = None
    # --- End Coupon Logic ---

    return render(request, 'cart.html', {
        "activities": enriched_activities,
        "applied_coupon": json.dumps(applied_coupon_data) if applied_coupon_data else 'null'
    })

def generate_transaction_id():
    random_part = ''.join(random.choices(string.ascii_uppercase + string.digits, k=5))
    return f"TXN-{random_part}"

def checkout(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "Invalid request method."})

    session_key = request.session.session_key or request.session.create()
    data = json.loads(request.body)
    activity_ids = data.get("activity_ids", [])

    if not activity_ids:
        return JsonResponse({"success": False, "message": "No items selected."})

    customer = None
    guest_customer = None

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            activities = Activities.objects.filter(id__in=activity_ids, customer=customer, cart=True)
        except Customer.DoesNotExist:
            activities = []
    else:
        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            activities = Activities.objects.filter(id__in=activity_ids, guest_customer=guest_customer, cart=True)
        except GuestCustomer.DoesNotExist:
            activities = []

    if not activities:
        return JsonResponse({"success": False, "message": "No valid cart items found."})

    # 🔍 STEP 1: Validate product quantity limits
    product_quantity_map = {}
    for act in activities:
        product = act.product
        if product:
            if product.id not in product_quantity_map:
                product_quantity_map[product.id] = {
                    'product': product,
                    'total_quantity': 0
                }
            product_quantity_map[product.id]['total_quantity'] += act.quantity

    for item in product_quantity_map.values():
        product = item['product']
        total_qty = item['total_quantity']
        if product.limit is not None and total_qty > product.limit:
            return JsonResponse({
                "success": False,
                "message": f"❌ '{product.name}' is limited to {product.limit} item(s). You selected {total_qty}. Please reduce the quantity."
            })

    # ✅ All product limits passed, proceed to order creation
    applied_coupon = request.session.get("applied_coupon")
    use_coupon = applied_coupon is not None
    txn_id = generate_transaction_id()

    for act in activities:
        item_price = Decimal(act.price) * Decimal(act.quantity)

        final_price = item_price
        if use_coupon:
            amount = Decimal(str(applied_coupon.get("amount", 0)))
            if applied_coupon.get("is_percent"):
                discount = (amount / Decimal('100')) * item_price
            else:
                discount = amount

            final_price = item_price - discount
            if final_price < 0:
                final_price = Decimal('0.00')

        order = Order.objects.create(
            product=act.product,
            customer=customer,
            guest_customer=guest_customer,
            total_price=final_price,
            quantity=act.quantity,
            status='Inactive',
            transaction_id=txn_id
        )

        order_detail = OrderDetail.objects.create(order=order)

        if act.selected_size:
            size_obj = ProductSize.objects.filter(size=act.selected_size, product=act.product).first()
            if size_obj:
                order_detail.size = size_obj
                order_detail.save()

        if act.selected_color:
            color_obj = Color.objects.filter(color_name=act.selected_color).first()
            if color_obj:
                order_detail.colors.add(color_obj)

    return JsonResponse({"success": True, "redirect_url": reverse('prepare_payment')})

def validate_shipping_order(request):
    """
    Handles AJAX validation for the shipping form.
    It returns a JSON response with 'success' or an 'error' message.
    """
    if request.method == 'POST' and request.headers.get('x-requested-with') == 'XMLHttpRequest':
        session_key = request.session.session_key
        if not session_key:
            return JsonResponse({'success': False, 'message': 'Session expired. Please refresh the page.'})

        # Get the latest order
        if request.user.is_authenticated:
            try:
                customer = Customer.objects.get(user=request.user)
                latest_order = Order.objects.filter(customer=customer, status="Inactive").order_by('-date', '-id').first()
            except Customer.DoesNotExist:
                latest_order = None
        else:
            try:
                guest_customer = GuestCustomer.objects.get(session_key=session_key)
                latest_order = Order.objects.filter(guest_customer=guest_customer, status="Inactive").order_by('-date', '-id').first()
            except GuestCustomer.DoesNotExist:
                latest_order = None

        if not latest_order:
            return JsonResponse({'success': False, 'message': 'No pending orders found to ship.'})

        transaction_id = latest_order.transaction_id
        orders = Order.objects.filter(transaction_id=transaction_id)

        # Validate stock limits
        product_totals = {}
        for order in orders:
            product = order.product
            if product:
                if product.id not in product_totals:
                    product_totals[product.id] = {'product': product, 'total_qty': 0}
                product_totals[product.id]['total_qty'] += order.quantity

        for item in product_totals.values():
            product = item['product']
            total_qty = item['total_qty']
            if product.limit is not None and total_qty > product.limit:
                error_message = f"⚠️ '{product.name}' is limited to {product.limit}. You selected {total_qty}. Please reduce the quantity."
                return JsonResponse({'success': False, 'message': error_message})

        # If all validations pass
        return JsonResponse({'success': True, 'message': 'Validation successful.'})
    
    # For non-AJAX requests or wrong method
    return JsonResponse({'success': False, 'message': 'Invalid request.'}, status=400)

from django.conf import settings  # Ensure it looks EXACTLY like this
def prepare_payment_ajax(request):
    """
    Handles an AJAX request to prepare payment details.
    This view returns a JSON response with the amount, reference, and email
    needed for the Paystack modal.
    """
    if request.method != 'GET' or not request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'success': False, 'message': 'Invalid request method.'}, status=400)

    session_key = request.session.session_key
    if not session_key:
        return JsonResponse({'success': False, 'message': 'No active session.'})

    customer = None
    guest = None

    if request.user.is_authenticated:
        try:
            customer = request.user.customer
            latest = Order.objects.filter(customer=customer, status='Inactive')\
                                 .order_by('-date', '-id').values('transaction_id').first()
        except Customer.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Customer does not exist.'})
    else:
        guest = GuestCustomer.objects.filter(session_key=session_key).first()
        if not guest:
            return JsonResponse({'success': False, 'message': 'Guest session expired.'})
        
        latest = Order.objects.filter(guest_customer=guest, status='Inactive')\
                             .order_by('-date', '-id').values('transaction_id').first()

    if not latest:
        return JsonResponse({'success': False, 'message': 'No valid order found.'})

    transaction_id = latest['transaction_id']
    
    # Check if a transaction is already initiated with this transaction_id and is active.
    # This prevents creating multiple payments for the same order.
    # You might need to adjust this logic based on your `payment` model and status.
    
    orders = Order.objects.filter(transaction_id=transaction_id)
    total_amount = sum(order.total_price or 0 for order in orders)
    amount_in_kobo = int(total_amount * 100)

    # Email and reference from session
    shipping_data = request.session.get('shipping_data', {})
    email = shipping_data.get('email')
    
    if not email:
        email = customer.user.email if request.user.is_authenticated else guest.email

    reference = transaction_id

    # Make sure we have all the required data
    if not all([email, amount_in_kobo, reference]):
        return JsonResponse({'success': False, 'message': 'Missing payment information.'})

    return JsonResponse({
        'success': True,
        'email': email,
        'amount': amount_in_kobo,
        'reference': reference,
        'paystack_public_key': settings.PAYSTACK_PUBLIC_KEY,
    })

def prepare_payment(request):
    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    customer = None
    guest_customer = None

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            latest_order = Order.objects.filter(customer=customer, status="Inactive").order_by('-date', '-id').first()
        except Customer.DoesNotExist:
            latest_order = None
    else:
        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            latest_order = Order.objects.filter(guest_customer=guest_customer, status="Inactive").order_by('-date', '-id').first()
        except GuestCustomer.DoesNotExist:
            latest_order = None

    orders = []
    total_quantity = 0
    total_price = 0
    transaction_id = None
    applied_coupon = request.session.get("applied_coupon")
    discount_amount = None
    discount_label = None

    if latest_order:
        transaction_id = latest_order.transaction_id
        orders = Order.objects.filter(transaction_id=transaction_id).prefetch_related('details__colors', 'details__size', 'product')
        total_quantity = sum(order.quantity for order in orders)
        total_price = sum(order.total_price for order in orders)

        # Coupon display logic
        if applied_coupon:
            amount = Decimal(str(applied_coupon.get("amount", 0)))
            is_percent = applied_coupon.get("is_percent", False)
            discount_label = f"-{int(amount)}%" if is_percent else f"-₦{int(amount):,}"
            discount_amount = discount_label

    latest_shipping = None
    if request.user.is_authenticated and customer:
        latest_shipping = ShippingOrder.objects.filter(customer=customer, save_status='Save').order_by('-created_at').first()
    elif guest_customer:
        latest_shipping = ShippingOrder.objects.filter(guest_customer=guest_customer, save_status='Save').order_by('-created_at').first()

    return render(request, 'order_summary.html', {
        'latest_order': latest_order,
        'orders': orders,
        'total_quantity': total_quantity,
        'total_price': total_price,
        'transaction_id': transaction_id,
        'latest_shipping': latest_shipping,
        "coupon_display": discount_label,
    })

def collect_shipping_info(request):
    """
    Handles AJAX request to save shipping info to the session.
    """
    if request.method == 'POST' and request.headers.get('x-requested-with') == 'XMLHttpRequest':
        # Extract and sanitize form data
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        address1 = request.POST.get('address1', '').strip()
        address2 = request.POST.get('address2', '').strip()
        country = request.POST.get('country')
        state = request.POST.get('state')
        town = request.POST.get('town')
        local_government = request.POST.get('local_government')
        email = request.POST.get('gmail')
        whatsapp_number = request.POST.get('whatsapp_number')
        order_note = request.POST.get('order_note', '').strip()
        delivery_type = request.POST.get('delivery_type', 'Delivery').capitalize()
        save_status = 'Save' if request.POST.get('save_info') else 'Unsave'

        # Basic form validation (can be more extensive)
        if not all([first_name, last_name, email, whatsapp_number, delivery_type]):
             return JsonResponse({'success': False, 'message': 'Please fill in all required fields.'})

        # Logic to save to session
        request.session['shipping_data'] = {
            'first_name': first_name,
            'last_name': last_name,
            'address': f"{address1} {address2}".strip(),
            'country': country,
            'state': state,
            'town': town,
            'local_government': local_government,
            'email': email,
            'whatsapp_number': whatsapp_number,
            'order_note': order_note,
            'mode': delivery_type,
            'save_status': save_status,
        }

        return JsonResponse({'success': True, 'message': 'Shipping information saved successfully.'})

    return JsonResponse({'success': False, 'message': 'Invalid request.'}, status=400)

def payment_success(request):
    # Get the shipping data from the session
    shipping_data = request.session.get('shipping_data')
    if not shipping_data:
        return redirect('view_cart')  # fallback if user somehow skipped form

    # Get the current session key
    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    # Determine if user is logged in or a guest
    customer = None
    guest_customer = None

    if request.user.is_authenticated:
        try:
            customer = Customer.objects.get(user=request.user)
            latest_order = Order.objects.filter(customer=customer, status="Inactive").order_by('-date', '-id').first()
        except Customer.DoesNotExist:
            latest_order = None
    else:
        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            latest_order = Order.objects.filter(guest_customer=guest_customer, status="Inactive").order_by('-date', '-id').first()
        except GuestCustomer.DoesNotExist:
            latest_order = None

    if not latest_order:
        return redirect('view_cart')

    # Gather all orders with the same transaction_id
    transaction_id = latest_order.transaction_id
    orders = Order.objects.filter(transaction_id=transaction_id)

    # Extract data from session
    address = shipping_data.get('address')
    country = shipping_data.get('country')
    state = shipping_data.get('state')
    town = shipping_data.get('town')
    local_government = shipping_data.get('local_government')
    email = shipping_data.get('email')
    whatsapp_number = shipping_data.get('whatsapp_number')
    order_note = shipping_data.get('order_note')
    mode = shipping_data.get('mode')
    save_status = shipping_data.get('save_status')
    first_name = shipping_data.get('first_name')
    last_name = shipping_data.get('last_name')
    # Unsave previous saved shipping address
    if save_status == 'Save':
        if customer:
            ShippingOrder.objects.filter(customer=customer, save_status='Save').update(save_status='Unsave')
        elif guest_customer:
            ShippingOrder.objects.filter(guest_customer=guest_customer, save_status='Save').update(save_status='Unsave')

    # Create the shipping order using data from session
    shipping_order = ShippingOrder.objects.create(
        customer=customer,
        guest_customer=guest_customer,
        address=address,
        country=country,
        state=state,
        town=town,
        local_government=local_government,
        email=email,
        whatsapp_number=whatsapp_number,
        deliverydate=now(),
        order_note=order_note,
        created_at=now(),
        mode=mode,
        save_status=save_status,
    )

    # Associate orders with the shipping order
    shipping_order.orders.set(orders)

    if not request.user.is_authenticated and guest_customer:
        guest_customer.first_name = first_name
        guest_customer.last_name = last_name
        guest_customer.email = email
        guest_customer.number = whatsapp_number
        guest_customer.save()

    notice_message = f"Your order #{transaction_id} has been successfully received! We'll send you an update when it ships."
    if customer:
        if customer.user.groups.filter(name='customer').exists():
            Notice.objects.create(
                notice=notice_message,
                customer=customer,
                url = reverse('order_detail', args=[shipping_order.id])
            )
    elif guest_customer:
        Notice.objects.create(
            notice=notice_message,
            guest_customer=guest_customer,
        )

    # ✅ Notify all admin users
    if customer:
        name = f"{customer.first_name} {customer.last_name}"
    elif guest_customer:
        name = f"{guest_customer.first_name} {guest_customer.last_name}"


    admin_message = f"{name} just ordered some product(s) (#{transaction_id})"
    try:
        admin_group = Group.objects.get(name='admin')
        admin_customers = Customer.objects.filter(user__in=admin_group.user_set.all())
        for admin_customer in admin_customers:
            Notice.objects.create(
                notice=admin_message,
                customer=admin_customer,
                from_customer=customer if customer else None,
                from_guest_customer=guest_customer if guest_customer else None,
                is_system = True,
                url = reverse('edit_order', args=[shipping_order.id])

            )
    except Group.DoesNotExist:
        pass

    orders.update(payment_status="Paid")
    # ✅ Update order status + product stock + clear activities
    orders.update(status="Ongoing")
    for order in orders:
        product = order.product
        quantity = order.quantity
        if product and quantity:
            product.limit = max(product.limit - quantity, 0)
            product.save()

        details = order.details.first()
        if details:
            size = details.size.size if details.size else None
            color_list = list(details.colors.all())

            # If there are colors, handle them
            if color_list:
                for color in color_list:
                    filters = {
                        'product': product,
                        'selected_size': size,
                        'selected_color': color.color_name,
                        'quantity': quantity,
                        'cart': True,
                    }
                    if customer:
                        filters['customer'] = customer
                    elif guest_customer:
                        filters['guest_customer'] = guest_customer

                    Activities.objects.filter(**filters).update(cart=False)

            else:
                # Handle products with no color
                filters = {
                    'product': product,
                    'selected_size': size,
                    'selected_color__isnull': True,
                    'quantity': quantity,
                    'cart': True,
                }
                if customer:
                    filters['customer'] = customer
                elif guest_customer:
                    filters['guest_customer'] = guest_customer

                Activities.objects.filter(**filters).update(cart=False)



    # Update guest customer info if not logged in


    
   

    # Clear the shipping info from session after use
    del request.session['shipping_data']
    return redirect('email')


@require_POST  # replaces the manual 405 check; @csrf_exempt is removed (see notes)
def create_comment_ajax(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'})

    gmail = (data.get('gmail') or '').strip()
    comment = (data.get('comment') or '').strip()
    product_id = data.get('product_id')

    # The rating is optional: no rating is saved as None (NULL), so it never counts in averages.
    try:
        rating = int(data.get('rating') or 0)
    except (TypeError, ValueError):
        rating = 0
    rating = max(0, min(5, rating)) or None

    if not comment or not product_id:
        return JsonResponse({'success': False, 'message': 'Please write a comment.'})

    product = get_object_or_404(Product, id=product_id)

    if request.user.is_authenticated:
        customer = get_object_or_404(Customer, user=request.user)
        author = {'customer': customer}
        commenter_name = f"{customer.first_name} {customer.last_name}".strip()
        display_name = commenter_name
        from_customer = customer
        from_guest = None
    else:
        try:
            validate_email(gmail)
        except ValidationError:
            return JsonResponse({'success': False, 'message': 'Please enter a valid email.'})

        if not request.session.session_key:
            request.session.create()
        guest, _ = GuestCustomer.objects.get_or_create(session_key=request.session.session_key)
        guest.email = gmail
        guest.save()
        author = {'guest_customer': guest}
        commenter_name = guest.full_name() if hasattr(guest, 'full_name') else "Guest User"
        display_name = mask_email(gmail)
        from_customer = None
        from_guest = guest

    # Same person + same product + same text (ignoring upper/lower case) = duplicate
    if Comment.objects.filter(product=product, comment__iexact=comment, **author).exists():
        return JsonResponse({'success': False, 'message': 'You have already posted this comment.'})

    new_comment = Comment.objects.create(product=product, comment=comment, rating=rating, **author)

    url = reverse('product', args=[product.id]) + f"#comment-{new_comment.id}"

    # Send notice to all admin customers
    for admin in Customer.objects.filter(user__is_staff=True):
        Notice.objects.create(
            notice=f"{commenter_name} just commented on {product.name}",
            customer=admin,
            from_customer=from_customer,
            from_guest_customer=from_guest,
            url=url,
        )

    return JsonResponse({
        'success': True,
        'comment_id': new_comment.id,
        'display_name': display_name,
        'comment': comment,
        'rating': rating or 0,  # the page treats 0 as "no stars"
    })

@csrf_exempt
def delete_comment(request):
    if request.method == "POST":
        comment_id = request.POST.get("comment_id")
        try:
            comment = Comment.objects.get(id=comment_id)

            # Check if the comment belongs to logged in customer or guest via session
            if request.user.is_authenticated:
                if hasattr(request.user, 'customer') and comment.customer == request.user.customer:
                    comment.delete()
                    return JsonResponse({"success": True})
                elif request.user.is_superuser:
                    comment.delete()
                    return JsonResponse({"success": True})
                else:
                    return JsonResponse({"success": False, "message": "Not authorized"})
            else:
                session_key = request.session.session_key
                if session_key and comment.guest_customer and comment.guest_customer.session_key == session_key:
                    comment.delete()
                    return JsonResponse({"success": True})
                return JsonResponse({"success": False, "message": "Not authorized"})
        except Comment.DoesNotExist:
            return JsonResponse({"success": False, "message": "Comment not found"})
    return JsonResponse({"success": False, "message": "Invalid request"})

@csrf_exempt
def ajax_create_reply(request):
    if request.method != "POST":
        return JsonResponse({'success': False, 'message': 'Invalid request method'}, status=405)

    # Ensure only admins can reply
    if not request.user.groups.filter(name="admin").exists():
        return JsonResponse({'success': False, 'message': 'Only admins can reply.'})

    try:
        data = json.loads(request.body)
        comment_id = data.get('comment_id')
        reply_text = data.get('reply_text')

        if not comment_id or not reply_text:
            return JsonResponse({'success': False, 'message': 'Missing fields.'})

        comment = Comment.objects.get(id=comment_id)
        customer = Customer.objects.get(user=request.user)

        # Create the reply
        reply = Reply.objects.create(
            comment=comment,
            customer=customer,
            reply=reply_text,
            time=now(),
            replying_customer=comment.customer,
            replying_guest=comment.guest_customer
        )

        # Build the URL to the product and scroll to comment section
        product_id = comment.product.id  # assuming Comment has a FK to Product
        url = reverse('product', args=[product_id]) + f"#comment-{comment.id}"

        # Send notification to the original commenter
        notice_text = "Admin just replied your comment"
        Notice.objects.create(
            notice=notice_text,
            from_customer=customer,  # admin
            customer=comment.customer if comment.customer else None,
            guest_customer=comment.guest_customer if not comment.customer else None,
            url=url
        )

        return JsonResponse({
            'success': True,
            'reply_id': reply.id,
            'reply_text': reply.reply,
            'email': customer.user.email,
            'time': reply.time.strftime('%Y-%m-%d %H:%M:%S')
        })

    except Comment.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Comment not found.'})
    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Admin customer profile not found.'})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)})

@require_POST
def delete_reply(request):
    reply_id = request.POST.get('reply_id')
    try:
        reply = Reply.objects.get(id=reply_id)
        reply.delete()
        return JsonResponse({'success': True})
    except Reply.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Reply not found'})

@csrf_exempt
def update_shipping_address(request, id):
    if request.method == 'POST':
        try:
            shipping = ShippingOrder.objects.get(id=id)
            shipping.address = request.POST.get('address', shipping.address)
            shipping.state = request.POST.get('state', shipping.state)
            shipping.town = request.POST.get('town', shipping.town)
            shipping.local_government = request.POST.get('local_government', shipping.local_government)
            shipping.save()
            return JsonResponse({'success': True})
        except ShippingOrder.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Shipping address not found.'})
    return JsonResponse({'success': False, 'error': 'Invalid method'})

@csrf_exempt
def unsave_shipping_address(request, id):
    if request.method == 'POST':
        try:
            shipping = ShippingOrder.objects.get(id=id)
            shipping.save_status = 'Unsave'
            shipping.save()
            return JsonResponse({'success': True})
        except ShippingOrder.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Shipping address not found.'})
    return JsonResponse({'success': False, 'error': 'Invalid method'})

def apply_coupon(request):
    if request.method == 'POST':
        data = json.loads(request.body)
        code = data.get('coupon_code', '').strip()

        if not code:
            return JsonResponse({'success': False, 'message': 'Coupon code is required.'})

        try:
            coupon = Coupon.objects.get(code__iexact=code, is_active=True)
        except Coupon.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'This coupon is not correct.'})

        if coupon.expires_at and timezone.now() > coupon.expires_at:
            return JsonResponse({'success': False, 'message': 'This coupon has expired.'})

        # ✅ GLOBAL one-time use check: if it's used by *anyone* already
        if coupon.one_time_use and (
            coupon.used_by_customer.exists() or coupon.used_by_guest.exists()
        ):
            return JsonResponse({
                'success': False,
                'message': 'This coupon has already been used.'
            })

        # ✅ Save valid coupon in session
        request.session['applied_coupon'] = {
            'code': coupon.code,
            'amount': float(coupon.amount),
            'is_percent': coupon.is_percent
        }

        return JsonResponse({
            'success': True,
            'amount': float(coupon.amount),
            'is_percent': coupon.is_percent,
            'code': coupon.code
        })

    return JsonResponse({'success': False, 'message': 'Invalid request method.'})

@require_POST
def remove_coupon(request):
    if 'applied_coupon' in request.session:
        del request.session['applied_coupon']
    return JsonResponse({'success': True})

def track_order(request):
    customer = None
    guest_customer = None
    session_key = request.session.session_key

    if request.user.is_authenticated:
        try:
            customer = request.user.customer
            shipping_orders = ShippingOrder.objects.filter(customer=customer).prefetch_related('orders')
        except Customer.DoesNotExist:
            shipping_orders = ShippingOrder.objects.none()
    else:
        if not session_key:
            request.session.create()
            session_key = request.session.session_key

        try:
            guest_customer = GuestCustomer.objects.get(session_key=session_key)
            shipping_orders = ShippingOrder.objects.filter(guest_customer=guest_customer).prefetch_related('orders')
        except GuestCustomer.DoesNotExist:
            shipping_orders = ShippingOrder.objects.none()

    # ✅ Prepare order summary data
    order_data = []
    for shipping in shipping_orders:
        orders = shipping.orders.all()

        if not orders.exists():
            continue

        transaction_id = orders.first().transaction_id
        total = orders.aggregate(total=Sum('total_price'))['total'] or 0
        status = orders.first().status
        created_date = shipping.created_at

        order_data.append({
            'transaction_id': transaction_id,
            'date': created_date,
            'total': total,
            'status': status,
            'shipping_id': shipping.id,  # Optional: can be used for "View" links
        })

    context = {
        'order_data': order_data
    }

    return render(request, 'track_order.html', context)

def order_detail(request, shipping_id):
    shipping = get_object_or_404(
        ShippingOrder.objects.prefetch_related(
            'orders__product',
            'orders__details__size',
            'orders__details__colors'
        ), 
        id=shipping_id
    )

    orders = shipping.orders.all()
    subtotal = orders.aggregate(total=Sum('total_price'))['total'] or 0

    coupon = shipping.coupon
    discount = 0
    grand_total = subtotal

    if coupon:
        if coupon.is_percent:
            discount = (coupon.amount / 100) * subtotal
        else:
            discount = coupon.amount

        if discount > subtotal:
            discount = subtotal

        grand_total = subtotal - discount

    context = {
        'shipping': shipping,
        'orders': orders,
        'subtotal': int(subtotal),
        'discount': int(discount),
        'grand_total': int(grand_total),
        'coupon': coupon,
    }
    return render(request, 'order_details.html', context)

# ---------------------------------------------------------------
# views.py  (make sure these imports exist at the top)
# ---------------------------------------------------------------
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST


def _get_notice_owner(request):
    """Return (customer, guest_customer) for whoever is viewing the page."""
    if request.user.is_authenticated:
        customer = Customer.objects.filter(user=request.user).first()
        return customer, None

    session_key = request.session.session_key
    if not session_key:
        request.session.create()
        session_key = request.session.session_key

    guest_customer = GuestCustomer.objects.filter(session_key=session_key).first()
    return None, guest_customer


def notification(request):
    customer, guest_customer = _get_notice_owner(request)

    if customer:
        base = Notice.objects.filter(customer=customer)
    elif guest_customer:
        base = Notice.objects.filter(guest_customer=guest_customer)
    else:
        base = Notice.objects.none()

    active_filter = request.GET.get('filter', 'all')
    if active_filter not in ('all', 'unread', 'read'):
        active_filter = 'all'

    # Broadcasts are announcements: shown under "All" only, never counted as read/unread
    tracked = base.filter(broadcast=False)

    all_count = base.count()
    unread_count = tracked.filter(read=False).count()
    read_count = tracked.filter(read=True).count()

    if active_filter == 'unread':
        notices = tracked.filter(read=False)
    elif active_filter == 'read':
        notices = tracked.filter(read=True)
    else:
        notices = base

    return render(request, 'notification.html', {
        'notices': notices.order_by('-created_at'),
        'customer': customer,
        'guest_customer': guest_customer,
        'active_filter': active_filter,
        'all_count': all_count,
        'unread_count': unread_count,
        'read_count': read_count,
    })


@require_POST
def mark_all_notices_read(request):
    customer, guest_customer = _get_notice_owner(request)

    if customer:
        Notice.objects.filter(
            customer=customer, broadcast=False, read=False
        ).update(read=True)
    elif guest_customer:
        Notice.objects.filter(
            guest_customer=guest_customer, broadcast=False, read=False
        ).update(read=True)

    # Go back to the same filter tab the user was on
    url = reverse('notification')
    chosen = request.POST.get('filter')
    if chosen in ('all', 'unread', 'read'):
        url += f'?filter={chosen}'
    return redirect(url)



@allowed_users(allowed_roles=['admin'])
@profile_complete_required
def products(request):
    today = timezone.now().date()
    start_of_week = today - timedelta(days=today.weekday())  # Monday

    # -------- Weekly Filtered Orders (kept for other sections if needed) --------
    weekly_orders = Order.objects.filter(
        status__in=['Ongoing', 'Delivered'],
        date__gte=start_of_week
    )

    # -------- Pie Chart: Top 5 Most Plentiful Products (by limit) --------
    # Get products ordered by their 'limit' (stock) in descending order
    most_plentiful_products = Product.objects.all().order_by('-limit')[:5]
    pie_labels = [p.name for p in most_plentiful_products]
    pie_data = [p.limit for p in most_plentiful_products] # Use the 'limit' as data

    # -------- Bar Chart: Top 5 Most Populated Categories (by number of products) --------
    # Count products per category and order by the count
    most_populated_categories = (
        Product.objects
        .values('category') # Group by category
        .annotate(product_count=Count('id')) # Count products in each group
        .order_by('-product_count')[:5] # Get top 5 categories by product count
    )
    bar_labels = [item['category'] for item in most_populated_categories]
    bar_data = [item['product_count'] for item in most_populated_categories]

    # -------- Totals and Stock Status --------
    total_products = Product.objects.count()
    finished_products = Product.objects.filter(limit=0).count()
    low_stock_products = Product.objects.filter(limit__lte=5).exclude(limit=0).count()

    try:
        admin_group = Group.objects.get(name='admin')
        admin_users = admin_group.user_set.all()
        admin_customers = Customer.objects.filter(user__in=admin_users)

        admin_notices = Notice.objects.filter(
            customer__in=admin_customers
        ).order_by('-created_at')[:10]
    except Group.DoesNotExist:
        admin_notices = Notice.objects.none()

    # -------- Product Table Data (for inventory list - sorted by created_at) --------
    all_products_sorted = Product.objects.all().order_by('-created_at')

    product_data = []
    for product in all_products_sorted:
        orders = Order.objects.filter(
            product=product,
            status__in=['Ongoing', 'Delivered']
        )
        unit_sold = orders.aggregate(total=Sum('quantity'))['total'] or 0
        revenue = unit_sold * product.price

        # Stock status
        if product.limit == 0:
            status = 'Out'
        elif product.limit <= 5:
            status = 'Low'
        else:
            status = 'OK'

        product_data.append({
            'id': product.pk,
            'name': product.name,
            'limit': product.limit,
            'unit_sold': unit_sold,
            'revenue': revenue,
            'price':product.price,
            'status': status,
            'discounted_price': float(product.discounted_price) if product.discounted_price else None,
            'created_at': product.created_at.isoformat()
        })

    # -------- Context --------
    context = {
        'total_products': total_products,
        'finished_products': finished_products,
        'low_stock_products': low_stock_products,
        'pie_labels': pie_labels,
        'pie_data': pie_data,
        'bar_labels': bar_labels,
        'bar_data': bar_data,
        'product_data': product_data,
        'admin_notices': admin_notices,
    }

    return render(request, 'product.html', context)

@profile_complete_required
def customer(request):
    customer_count = Customer.objects.count()
    guest_customer_count = GuestCustomer.objects.count()
    pie_labels = []
    pie_data = []

    bar_labels = []
    bar_data = []

    # Pie Chart - Registered Customers
    customer_chart_data = []
    for customer in Customer.objects.all():
        orders = Order.objects.filter(customer=customer, status__in=['Ongoing', 'Delivered'])
        total_spent = orders.aggregate(total=Sum('total_price'))['total'] or 0
        if total_spent > 0:
            customer_chart_data.append((f'{customer.first_name} {customer.last_name}', total_spent))

    customer_chart_data.sort(key=lambda x: x[1], reverse=True)

    for name, spent in customer_chart_data[:5]:
        pie_labels.append(name)
        pie_data.append(float(spent))

    # Bar Chart - Guest Customers
    guest_chart_data = []
    for guest in GuestCustomer.objects.all():
        orders = Order.objects.filter(guest_customer=guest, status__in=['Ongoing', 'Delivered'])
        total_spent = orders.aggregate(total=Sum('total_price'))['total'] or 0
        if total_spent > 0:
            guest_chart_data.append((f'{guest.first_name or "Guest"} {guest.last_name or ""}', total_spent))

    guest_chart_data.sort(key=lambda x: x[1], reverse=True)

    for name, spent in guest_chart_data[:5]:
        bar_labels.append(name)
        bar_data.append(float(spent))

    return render(request, 'customer.html', {
        'pie_labels': pie_labels,
        'pie_data': pie_data,
        'bar_labels': bar_labels,
        'bar_data': bar_data,
        'customer_count': customer_count,
        'guest_customer_count': guest_customer_count,
    })

# This is a new helper function that we'll use for the API endpoint
def get_customer_data_json(request):
    data = []

    # Registered Customers
    for customer in Customer.objects.all():
        orders = Order.objects.filter(customer=customer, status__in=['Ongoing', 'Delivered'])
        total_spent = orders.aggregate(total=Sum('total_price'))['total'] or 0
        order_count = orders.count()

        data.append({
            'id': customer.id, # We need the ID for the URL
            'name': f'{customer.first_name} {customer.last_name}',
            'first_name': customer.first_name, # Added for search
            'last_name': customer.last_name, # Added for search
            'email': customer.email,
            'phone': customer.number,
            'orders': order_count,
            'total_spent': float(total_spent), # Convert Decimal to float for JSON
            'status': 'Customer',
            'type': 'customer' # A new field to easily identify the type
        })

    # Guest Customers
    for guest in GuestCustomer.objects.all():
        orders = Order.objects.filter(guest_customer=guest, status__in=['Ongoing', 'Delivered'])
        total_spent = orders.aggregate(total=Sum('total_price'))['total'] or 0
        order_count = orders.count()
        
        # We need the ID for the URL. Use a distinct key to avoid conflicts.
        data.append({
            'id': guest.id, 
            'name': f'{guest.first_name or "Guest"} {guest.last_name or ""}',
            'first_name': guest.first_name, # Added for search
            'last_name': guest.last_name, # Added for search
            'email': guest.email or '',
            'phone': guest.number or '',
            'orders': order_count,
            'total_spent': float(total_spent), # Convert Decimal to float for JSON
            'status': 'Guest',
            'type': 'guest' # A new field to easily identify the type
        })

    # Sort data list by order count (descending)
    data.sort(key=lambda x: x['orders'], reverse=True)

    return JsonResponse({'customers': data})


@allowed_users(allowed_roles=['admin'])
@profile_complete_required
def admin_notice(request):
    customer = request.user.customer
    Notice.objects.filter(broadcast=True, expiry__lt=timezone.now()).delete()

    # Retrieve general notices (broadcast=True)
    general_notifications = Notice.objects.filter(broadcast=True).order_by('-created_at')

    # Retrieve all other notices (broadcast=False)
    normal_notifications = Notice.objects.filter(broadcast=False,customer=customer).order_by('-created_at')

    context = {
        'general_notifications': general_notifications,
        'normal_notifications': normal_notifications,
    }
    return render(request, 'admin-notice.html',context)

@require_POST
@csrf_exempt  # Only use this for testing; better to use CSRF token in production
def mark_notice_as_read(request):
    import json
    data = json.loads(request.body)
    notice_id = data.get("notice_id")

    try:
        notice = Notice.objects.get(id=notice_id)
        notice.read = True
        notice.save()
        return JsonResponse({"success": True})
    except Notice.DoesNotExist:
        return JsonResponse({"success": False, "error": "Notice not found"}, status=404)


# ------------------------------------------------------------
# Imports: merge these with the ones already at the top of views.py
# (keep your existing import paths for the decorators and models)
# ------------------------------------------------------------
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render

from .forms import ProductForm, ProductMediaForm
from .models import (
    Color,
    Product,
    ProductColor,
    ProductImage,
    ProductSize,
    ProductSpecification,
    ProductVideo,
)
# from .decorators import allowed_users, profile_complete_required   # <- your existing imports


@allowed_users(allowed_roles=['admin'])
@profile_complete_required
def add_product(request):
    if request.method == 'POST':
        product_form = ProductForm(request.POST)
        media_form = ProductMediaForm(request.POST, request.FILES)

        # all([...]) checks both forms so both can show their errors.
        # Price / discount rules (including the schedule) live in ProductForm.clean().
        if all([product_form.is_valid(), media_form.is_valid()]):
            errors = []

            # === General product colors ===
            general_color_names = [c.strip() for c in request.POST.getlist('general_colors[]') if c.strip()]
            has_general_colors = bool(general_color_names)

            # === Sizes + colors (sizes[0][name], sizes[0][colors][]) ===
            sizes = {}
            for key in request.POST:
                if key.startswith('sizes['):
                    parts = key.replace('sizes[', '').replace(']', '').split('[')
                    if len(parts) == 2:
                        idx, field = parts
                        sizes.setdefault(idx, {'size': '', 'colors': []})
                        if field == 'name':
                            sizes[idx]['size'] = request.POST[key]
                    elif len(parts) == 3:
                        idx = parts[0]
                        sizes.setdefault(idx, {'size': '', 'colors': []})
                        sizes[idx]['colors'].extend(request.POST.getlist(key))

            cleaned_sizes = []
            size_only_error = False
            for item in sizes.values():
                size = item['size'].strip()
                colors = [c.strip() for c in item['colors'] if c.strip()]
                if size and not colors:
                    size_only_error = True
                elif size and colors:
                    cleaned_sizes.append({'size': size, 'colors': colors})

            if size_only_error:
                errors.append("You can't add only size. Please specify at least one color for each size.")
            if has_general_colors and cleaned_sizes:
                errors.append("You cannot fill both 'Product Color' and 'Size + Color'. Please choose only one.")

            # === Specifications (spec_names[] / spec_values[]) ===
            spec_names = request.POST.getlist('spec_names[]')
            spec_values = request.POST.getlist('spec_values[]')
            specs = []
            spec_error = False
            for name, value in zip(spec_names, spec_values):
                name, value = name.strip(), value.strip()
                if not name and not value:
                    continue                      # empty rows are ignored
                if not name or not value:
                    spec_error = True
                    continue
                if len(name) > 100 or len(value) > 255:
                    errors.append("A specification name or value is too long.")
                    continue
                specs.append((name, value))
            if spec_error:
                errors.append("Each specification needs both a name and a value.")

            # === Stop here if anything is wrong: nothing has been saved yet ===
            if errors:
                for error in dict.fromkeys(errors):       # unique, in order
                    messages.error(request, error)
            else:
                # All-or-nothing: if something fails, no half-created product is left behind
                with transaction.atomic():
                    product = product_form.save()

                    # --- Images (slot 1 is always an image; the main one is always an image) ---
                    main_slot = media_form.cleaned_data['main_slot']
                    for slot, file in media_form.cleaned_data['images']:
                        ProductImage.objects.create(
                            product=product,
                            image=file,
                            type='Main' if slot == main_slot else 'Other',
                        )

                    # --- Videos ---
                    for order, (slot, file) in enumerate(media_form.cleaned_data['videos']):
                        ProductVideo.objects.create(product=product, video=file, order=order)

                    # --- General colors ---
                    if has_general_colors:
                        color_objs = [Color.objects.get_or_create(color_name=name)[0] for name in general_color_names]
                        product_color = ProductColor.objects.create(product=product)
                        product_color.colors.set(color_objs)

                    # --- Sizes + colors ---
                    for item in cleaned_sizes:
                        size_obj = ProductSize.objects.create(product=product, size=item['size'])
                        color_objs = [Color.objects.get_or_create(color_name=name)[0] for name in item['colors']]
                        size_obj.colors.set(color_objs)

                    # --- Specifications (kept in the order they were entered) ---
                    for order, (name, value) in enumerate(specs):
                        ProductSpecification.objects.create(product=product, name=name, value=value, order=order)

                messages.success(request, "Product added successfully.")
                return redirect('admin-products')
        else:
            messages.error(request, "Please fix the form errors.")

    else:
        product_form = ProductForm()
        media_form = ProductMediaForm()

    return render(request, 'add-product.html', {
        'product_form': product_form,
        'media_form': media_form,
        'categories': Product.CATEGORY_CHOICES,
    })





@allowed_users(allowed_roles=['admin'])
@login_required
def delete_product(request, pk):
    product = get_object_or_404(Product, pk=pk)
    product.delete()
    messages.success(request, f"Product '{product.name}' has been deleted successfully.")
    return redirect('admin-products')  # Replace with your actual product list URL name

logger = logging.getLogger(__name__)

MAX_IMAGES_PER_PRODUCT = 5

def get_or_create_color_case_insensitive(color_name):
    color_qs = Color.objects.filter(color_name__iexact=color_name)
    if color_qs.exists():
        return color_qs.first()
    return Color.objects.create(color_name=color_name)



# ------------------------------------------------------------
# Imports: merge with the ones already at the top of views.py
# ------------------------------------------------------------
import json
import logging

from django.contrib import messages
from django.db import transaction
from django.forms import inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render

from .forms import (
    MAX_MEDIA_PER_PRODUCT,
    ProductEditForm,
    ProductImageEditForm,
    ProductNewMediaForm,
    ProductVideoEditForm,
)
from .models import (
    Color,
    Product,
    ProductColor,
    ProductImage,
    ProductSize,
    ProductSpecification,
    ProductVideo,
)
# from .decorators import allowed_users                       # <- your existing import
# get_or_create_color_case_insensitive already exists in your project

logger = logging.getLogger(__name__)

MAX_VIDEOS_PER_PRODUCT = 4      # inside the 5-box total, so at least one box is always left for an image


def resolve_color(color_id, color_name):
    """
    Colors are shared between products, so a color is never renamed in place
    (that would silently rename it everywhere). If the name changed, the right
    shared Color is looked up or created instead.
    """
    if color_id != 'new':
        existing = Color.objects.filter(id=color_id).first()
        if existing and existing.color_name == color_name:
            return existing
    return get_or_create_color_case_insensitive(color_name)


def active_forms(formset):
    """Forms that will be kept: filled in and not marked for deletion."""
    return [f for f in formset.forms if f.cleaned_data and not f.cleaned_data.get('DELETE')]


@allowed_users(allowed_roles=['admin'])
def edit_product(request, pk):
    product = get_object_or_404(Product, pk=pk)

    # These only hold the files that already exist (replace / delete).
    # New files come from the empty boxes (ProductNewMediaForm), and the 5-box total is checked below.
    ProductImageFormSet = inlineformset_factory(
        Product, ProductImage,
        form=ProductImageEditForm,
        extra=0, can_delete=True,
    )
    ProductVideoFormSet = inlineformset_factory(
        Product, ProductVideo,
        form=ProductVideoEditForm,
        extra=0, can_delete=True,
    )

    media_errors = []
    main_choice = ''

    if request.method == 'POST':
        product_form = ProductEditForm(request.POST, instance=product)
        image_formset = ProductImageFormSet(request.POST, request.FILES, instance=product, prefix='images')
        video_formset = ProductVideoFormSet(request.POST, request.FILES, instance=product, prefix='videos')
        new_media_form = ProductNewMediaForm(request.POST, request.FILES)

        # A list (not "and") so every form shows its errors at once
        overall_valid = all([
            product_form.is_valid(),
            image_formset.is_valid(),
            video_formset.is_valid(),
            new_media_form.is_valid(),
        ])

        # === Media: 5 boxes in total, at least one image, exactly one main image ===
        main_choice = request.POST.get('main_choice', '')
        kept_images, kept_videos, new_images, new_videos = [], [], [], []

        if overall_valid:
            kept_images = active_forms(image_formset)
            kept_videos = active_forms(video_formset)
            new_images = new_media_form.cleaned_data['images']     # [(box_number, file)]
            new_videos = new_media_form.cleaned_data['videos']

            total = len(kept_images) + len(kept_videos) + len(new_images) + len(new_videos)
            if total > MAX_MEDIA_PER_PRODUCT:
                media_errors.append(
                    f"A product can have {MAX_MEDIA_PER_PRODUCT} files in total (images and videos). "
                    f"Remove {total - MAX_MEDIA_PER_PRODUCT} to continue."
                )

            if len(kept_videos) + len(new_videos) > MAX_VIDEOS_PER_PRODUCT:
                media_errors.append(f"A product can have at most {MAX_VIDEOS_PER_PRODUCT} videos.")

            if not (kept_images or new_images):
                media_errors.append("A product must have at least one image. A video can't be the main file.")
            else:
                valid_choices = (
                    {f'img:{f.instance.pk}' for f in kept_images}
                    | {f'new:{box}' for box, _ in new_images}
                )
                if main_choice not in valid_choices:
                    media_errors.append("Choose one image as the main image.")

            if media_errors:
                overall_valid = False

        # === Sizes / colors payload ===
        try:
            product_variations_data = json.loads(request.POST.get('product_variations_json', '{}'))
        except json.JSONDecodeError:
            messages.error(request, "Invalid data submitted for product variations.")
            overall_valid = False
            product_variations_data = {}

        # Normalise the payload: blank rows are ignored, half-filled sizes are rejected
        sizes_payload = []
        general_payload = []
        if isinstance(product_variations_data, dict):
            for size_data in product_variations_data.get('sizes', []):
                size_value = (size_data.get('value') or '').strip()
                colors = [
                    {'id': c.get('id'), 'name': (c.get('name') or '').strip()}
                    for c in size_data.get('colors', [])
                ]
                colors = [c for c in colors if c['name']]
                if not size_value and not colors:
                    continue
                if not size_value or not colors:
                    messages.error(request, "Every size needs a name and at least one color.")
                    overall_valid = False
                    continue
                sizes_payload.append({'id': size_data.get('id'), 'value': size_value, 'colors': colors})

            for c in product_variations_data.get('general_colors', []):
                name = (c.get('name') or '').strip()
                if name:
                    general_payload.append({'id': c.get('id'), 'name': name})

        if sizes_payload and general_payload:
            messages.error(request, "A product cannot have both sizes and general colors. Please choose one or neither.")
            overall_valid = False

        # === Specifications: read and validate BEFORE anything is saved ===
        # The section sends a marker so a missing list is never mistaken for "delete everything"
        specs_submitted = request.POST.get('specs_submitted') == '1'
        specs_data = []   # (existing_id_or_None, name, value)
        if specs_submitted:
            spec_ids = request.POST.getlist('spec_ids[]')
            spec_names = request.POST.getlist('spec_names[]')
            spec_values = request.POST.getlist('spec_values[]')

            spec_half_filled = False
            spec_too_long = False
            for row_id, name, value in zip(spec_ids, spec_names, spec_values):
                name, value = name.strip(), value.strip()
                if not name and not value:
                    continue                          # cleared or empty rows are dropped
                if not name or not value:
                    spec_half_filled = True
                    continue
                if len(name) > 100 or len(value) > 255:
                    spec_too_long = True
                    continue
                specs_data.append((int(row_id) if row_id.isdigit() else None, name, value))

            if spec_half_filled:
                messages.error(request, "Each specification needs both a name and a value.")
                overall_valid = False
            if spec_too_long:
                messages.error(request, "A specification name or value is too long.")
                overall_valid = False

        if overall_valid:
            try:
                with transaction.atomic():
                    # Product (including the discount price and schedule)
                    product_form.save()

                    # Existing files: replaced files are saved, files marked for deletion are removed
                    image_formset.save()
                    video_formset.save()

                    # New files from the empty boxes
                    new_image_by_box = {}
                    for box, f in new_images:
                        new_image_by_box[box] = ProductImage.objects.create(product=product, image=f, type='Other')
                    for box, f in new_videos:
                        ProductVideo.objects.create(product=product, video=f)

                    # Exactly one main image, and it is always an image
                    kind, _, ident = main_choice.partition(':')
                    if kind == 'img':
                        main_id = int(ident)
                    else:
                        main_id = new_image_by_box[int(ident)].id
                    ProductImage.objects.filter(product=product).update(type='Other')
                    ProductImage.objects.filter(product=product, pk=main_id).update(type='Main')

                    submitted_product_size_ids = set()
                    submitted_colors_for_each_size = {}

                    # --- Sizes and their colors ---
                    for size_data in sizes_payload:
                        size_value = size_data.get('value')
                        size_id = size_data.get('id')

                        if size_id == 'new':
                            current_size = ProductSize.objects.create(product=product, size=size_value)
                        else:
                            current_size = get_object_or_404(ProductSize, id=size_id, product=product)
                            current_size.size = size_value
                            current_size.save()

                        submitted_product_size_ids.add(current_size.id)
                        submitted_colors_for_each_size[current_size.id] = set()

                        for color_data in size_data.get('colors', []):
                            color_obj = resolve_color(color_data.get('id'), color_data.get('name'))
                            current_size.colors.add(color_obj)
                            submitted_colors_for_each_size[current_size.id].add(color_obj.id)

                    # --- Remove sizes that were not submitted ---
                    ProductSize.objects.filter(product=product).exclude(id__in=submitted_product_size_ids).delete()

                    # --- Remove colors that were taken off a size ---
                    for ps in ProductSize.objects.filter(product=product):
                        existing_ids = set(ps.colors.values_list('id', flat=True))
                        keep_ids = submitted_colors_for_each_size.get(ps.id, set())
                        for color_id in existing_ids - keep_ids:
                            ps.colors.remove(color_id)

                    # --- General product colors (only when the product is in "colors" mode) ---
                    if general_payload:
                        product_color_variant, _ = ProductColor.objects.get_or_create(product=product)
                        submitted_general_color_ids = set()

                        for color_data in general_payload:
                            color_obj = resolve_color(color_data.get('id'), color_data.get('name'))
                            product_color_variant.colors.add(color_obj)
                            submitted_general_color_ids.add(color_obj.id)

                        existing_general_ids = set(product_color_variant.colors.values_list('id', flat=True))
                        for color_id in existing_general_ids - submitted_general_color_ids:
                            product_color_variant.colors.remove(color_id)
                    else:
                        # "None" or "Sizes & colors" mode: no general colors are kept
                        ProductColor.objects.filter(product=product).delete()

                    # --- Specifications (edit, add, remove, keep the order shown on the page) ---
                    if specs_submitted:
                        kept_spec_ids = set()
                        for order, (spec_id, name, value) in enumerate(specs_data):
                            spec = None
                            if spec_id is not None:
                                # product=product makes sure a row from another product can't be touched
                                spec = ProductSpecification.objects.filter(id=spec_id, product=product).first()

                            if spec:
                                spec.name = name
                                spec.value = value
                                spec.order = order
                                spec.save()
                            else:
                                spec = ProductSpecification.objects.create(
                                    product=product, name=name, value=value, order=order
                                )
                            kept_spec_ids.add(spec.id)

                        ProductSpecification.objects.filter(product=product).exclude(id__in=kept_spec_ids).delete()

                messages.success(request, "Product updated successfully.")
                return redirect('admin-products')

            except Exception as e:
                logger.exception("Error updating product for product ID: %s", pk)
                messages.error(request, f"An error occurred while saving changes: {e}")
        else:
            messages.error(request, 'Please correct the errors below.')

    else:
        product_form = ProductEditForm(instance=product)
        image_formset = ProductImageFormSet(instance=product, prefix='images')
        video_formset = ProductVideoFormSet(instance=product, prefix='videos')
        new_media_form = ProductNewMediaForm()

    # How many empty boxes to show to begin with: whatever is left of the 5
    existing_total = image_formset.initial_form_count() + video_formset.initial_form_count()

    context = {
        'product': product,
        'product_form': product_form,
        'image_formset': image_formset,
        'video_formset': video_formset,
        'new_media_form': new_media_form,
        'media_errors': media_errors,
        'main_choice': main_choice,
        'max_media': MAX_MEDIA_PER_PRODUCT,
        'max_videos': MAX_VIDEOS_PER_PRODUCT,
        'empty_visible': max(0, MAX_MEDIA_PER_PRODUCT - existing_total),
    }
    return render(request, 'edit_product.html', context)

@allowed_users(allowed_roles=['admin']) # Re-add if you have this
def test(request):
    if request.method == 'POST':
        title = request.POST.get('title')
        description = request.POST.get('description')
        image = request.FILES.get('image')

        errors = {}
        if not title:
            errors['title'] = 'Title is required.'
        if not description:
            errors['description'] = 'Description is required.'
        if not image:
            errors['image'] = 'Image is required.'

        if errors:
            return JsonResponse({'success': False, 'errors': errors})

        slide = Slide.objects.create(title=title, description=description, image=image)
        slide_data = {
            'id': slide.id,
            'title': slide.title,
            'description': slide.description,
            'image_url': slide.image.url,
        }
        return JsonResponse({'success': True, 'slide': slide_data})

    slides = Slide.objects.all().order_by('-id')  # or '-created_at' if you have a timestamp

    return render(request, 'shop.html',{'slides':slides})

@csrf_exempt  # Only if you're not sending CSRF token with DELETE — can be avoided with JS token
def delete_slide(request, slide_id):
    if request.method == 'POST':
        try:
            slide = Slide.objects.get(id=slide_id)
            slide.delete()
            return JsonResponse({'success': True})
        except Slide.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Slide not found'})
    return JsonResponse({'success': False, 'error': 'Invalid request method'})

@allowed_users(allowed_roles=['admin'])
@profile_complete_required
def orders(request):
    # Get admin users and their notices
    admin_group = Group.objects.get(name='admin')
    admin_users = admin_group.user_set.all()
    admin_customers = Customer.objects.filter(user__in=admin_users)
    admin_notices = Notice.objects.filter(
        customer__in=admin_customers
    ).order_by('-created_at')[:10]

    # Fetch shipping orders
    shipping_orders = (
        ShippingOrder.objects
        .prefetch_related('orders__product', 'customer', 'guest_customer')
        .order_by('-created_at')
    )

    # Counts using distinct to avoid duplicates
    total_orders_count = shipping_orders.count()
    inactive_orders_count  = shipping_orders.filter(orders__status='Inactive').distinct().count()
    ongoing_orders_count   = shipping_orders.filter(orders__status='Ongoing').distinct().count()
    delivered_orders_count = shipping_orders.filter(orders__status='Delivered').distinct().count()
    
    valid_orders = Order.objects.filter(status__in=['Ongoing', 'Delivered'])

    # --- Pie Chart: Most Ordered Products ---
    product_orders = (
        valid_orders
        .values('product__name')
        .annotate(total_quantity=Sum('quantity'))
        .order_by('-total_quantity')[:5]
    )
    pie_labels = [p['product__name'] for p in product_orders]
    pie_data = [p['total_quantity'] for p in product_orders]

    # --- Bar Chart: Most Ordered Categories ---
    category_orders = (
        valid_orders
        .values('product__category')
        .annotate(total_quantity=Sum('quantity'))
        .order_by('-total_quantity')[:5]
    )
    bar_labels = [c['product__category'] for c in category_orders]
    bar_data = [c['total_quantity'] for c in category_orders]

    # Build shipping order data for the template
    shipping_order_data = []
    for so in shipping_orders:
        orders_qs = so.orders.all()

        if orders_qs.exists():
            first_order = orders_qs.first()
            transaction_id = first_order.transaction_id
            status = first_order.status
        else:
            transaction_id = ""
            status = "Failed"

        products_count = orders_qs.count()
        total_price = orders_qs.aggregate(total=Sum('total_price'))['total'] or 0
        total_quantity = orders_qs.aggregate(total=Sum('quantity'))['total'] or 0

        if so.customer:
            customer_name = f"{so.customer.first_name} {so.customer.last_name}"
        elif so.guest_customer:
            customer_name = f"{so.guest_customer.first_name} {so.guest_customer.last_name}"
        else:
            customer_name = "Unknown"

        shipping_order_data.append({
            'id': so.id,
            'transaction_id': transaction_id,
            'products_count': products_count,
            'total_price': float(total_price),
            'total_quantity': total_quantity,
            'customer_name': customer_name.strip(),
            'status': status,
        })

    # Final context
    context = {
        'total_orders': total_orders_count,
        'inactive_orders': inactive_orders_count,
        'ongoing_orders': ongoing_orders_count,
        'delivered_orders': delivered_orders_count,
        'shipping_order_data': json.dumps(shipping_order_data),
        'admin_notices': admin_notices,  # added to pass to template
        'pie_labels': pie_labels,
        'pie_data': pie_data,
        'bar_labels': bar_labels,
        'bar_data': bar_data,
    }

    return render(request, 'order.html', context)

@allowed_users(allowed_roles=['admin'])
def edit_order(request, shipping_id):
    shipping_order = get_object_or_404(ShippingOrder, id=shipping_id)

    # Determine if this is a customer or guest
    if shipping_order.customer:
        person = shipping_order.customer
        person_type = "customer"
    else:
        person = shipping_order.guest_customer
        person_type = "guest"

    orders = shipping_order.orders.select_related('product').all()

    product_data = []
    total_amount = 0  # Track total here

    for order in orders:
        details = OrderDetail.objects.filter(order=order).prefetch_related('colors')
        size_name = None
        colors_list = []

        for detail in details:
            if detail.size:
                size_name = detail.size.size
            colors_list.extend([color.color_name for color in detail.colors.all()])

        price = order.product.discounted_price or order.product.price
        total_amount += price * order.quantity  # accumulate

        product_data.append({
            "image": order.product.images.filter(type='Main').first().image.url if order.product.images.exists() else None,
            "name": order.product.name,
            "quantity": order.quantity,
            "price": price,
            "size": size_name,
            "colors": colors_list,
        })

    context = {
        "shipping_order": shipping_order,
        "person": person,
        "person_type": person_type,
        "orders": orders,
        "product_data": product_data,
        "total_amount": total_amount,
    }

    return render(request, 'edit_order.html', context)



def ongoing_email(shipping_order):
    person = shipping_order.customer or shipping_order.guest_customer
    recipient = shipping_order.email or getattr(person, "email", None)
    if not recipient:
        return

    name = getattr(person, "first_name", None) or "Customer"
    send_mail(
        "Your order is ongoing",
        f"Hello {name},\n\nYour order is now ongoing. We will update you when its status changes.\n\nThank you.",
        settings.DEFAULT_FROM_EMAIL,
        [recipient],
    )




class InsufficientStock(Exception):
    pass


def _adjust_stock(order, new_status):
    """
    Keep Product.limit in sync when an order's status changes.

    An order holds stock while it is Ongoing or Delivered.
      - Ongoing/Delivered -> Inactive : stock is added back
      - Inactive -> Ongoing/Delivered : stock is removed again
      - Ongoing <-> Delivered         : no change
    """
    was_active = order.status != "Inactive"
    will_be_active = new_status != "Inactive"

    if was_active == will_be_active:
        return  # no real change (e.g. Ongoing <-> Delivered, or Inactive -> Inactive)

    if not order.product_id or not order.quantity:
        return

    # Lock the product row so two admins can't change the same stock at once
    product = Product.objects.select_for_update().get(pk=order.product_id)
    if product.limit is None:
        return  # unlimited stock, nothing to track

    if will_be_active:
        # Cancelled order is coming back, so take the stock out again
        if product.limit < order.quantity:
            raise InsufficientStock(
                f"Not enough stock of {product.name} to reactivate this order "
                f"({product.limit} left, {order.quantity} needed)."
            )
        product.limit -= order.quantity
    else:
        # Order is being cancelled, so put the stock back
        product.limit += order.quantity

    product.save(update_fields=["limit"])


@allowed_users(allowed_roles=['admin'])
@require_POST
def update_order_status(request, shipping_id):
    shipping_order = get_object_or_404(ShippingOrder, id=shipping_id)

    status = request.POST.get("status")
    reason = request.POST.get("inactive_reason", "").strip()

    if status not in ("Ongoing", "Delivered", "Inactive"):
        return JsonResponse({"success": False, "error": "Invalid order status."})

    orders = list(shipping_order.orders.all())
    if not orders:
        return JsonResponse({"success": False, "error": "This shipping order has no orders."})

    # Payment status is read from the database, never from the browser
    if status == "Delivered" and any(o.payment_status != "Paid" for o in orders):
        return JsonResponse({"success": False, "error": "Only paid orders can be marked as Delivered."})

    if status == "Inactive" and not reason:
        return JsonResponse({"success": False, "error": "Please enter a reason for cancellation."})

    # A reason is only kept while the order is cancelled
    if status != "Inactive":
        reason = ""

    status_changed = any(o.status != status for o in orders)
    reason_changed = shipping_order.cancellation_reason != reason

    try:
        with transaction.atomic():
            for order in orders:
                _adjust_stock(order, status)   # must run BEFORE the status is changed
                order.status = status
                order.save(update_fields=["status"])

            shipping_order.cancellation_reason = reason
            shipping_order.save(update_fields=["cancellation_reason"])
    except InsufficientStock as e:
        return JsonResponse({"success": False, "error": str(e)})

    # Email only when something actually changed
    message = "Order status updated successfully."
    try:
        if status == "Inactive" and (status_changed or reason_changed):
            request.session["inactive_reason"] = reason  # used by rejection_email
            rejection_email(request, shipping_order)
        elif status == "Delivered" and status_changed:
            delivery_email(request, shipping_order)
        elif status == "Ongoing" and status_changed:
            ongoing_email(shipping_order)
    except Exception:
        logging.getLogger(__name__).exception("Order status email failed")
        message = "Order status saved, but the email could not be sent."

    return JsonResponse({
        "success": True,
        "message": message,
        "status": status,
        "cancellation_reason": reason,
    })


def notification_list_view(request):
    # ✅ 1. Delete expired broadcast notifications
    Notice.objects.filter(broadcast=True, expiry__lt=timezone.now()).delete()

    # ✅ 2. Get only active broadcast notifications
    notifications = Notice.objects.filter(broadcast=True).order_by('-created_at')

    data = [
        {
            'id': n.id,
            'notice': n.notice,
            'expiry': n.expiry.strftime('%Y-%m-%d') if n.expiry else 'No Expiry'
        }
        for n in notifications
    ]

    return JsonResponse({'notifications': data})

@csrf_exempt
def create_notification_view(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'Invalid request method.'}, status=405)

    try:
        body = json.loads(request.body)
        notice_text = body.get('notice', '').strip()
        expiry_date = body.get('expiry', '').strip()

        # Check that both fields are provided
        if not notice_text:
            return JsonResponse({'error': 'Notice message is required.'}, status=400)
        if not expiry_date:
            return JsonResponse({'error': 'Expiration date is required.'}, status=400)

        # Parse and validate expiry date
        try:
            naive_expiry = datetime.strptime(expiry_date, '%Y-%m-%d')
            expiry = timezone.make_aware(naive_expiry)
        except ValueError:
            return JsonResponse({'error': 'Invalid date format. Use YYYY-MM-DD.'}, status=400)

        # Check if date is in the past
        if expiry < timezone.now():
            return JsonResponse({'error': 'You cannot choose a past expiration date.'}, status=400)

        # Create the broadcasted notice
        Notice.objects.create(
            notice=notice_text,
            broadcast=True,
            expiry=expiry
        )

        return JsonResponse({'message': 'Notification created successfully.'})

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

@csrf_exempt
def delete_notification_view(request, notice_id):
    if request.method == 'DELETE':
        try:
            notice = Notice.objects.get(id=notice_id, broadcast=True)
            notice.delete()
            return JsonResponse({'message': 'Notification deleted successfully.'})
        except Notice.DoesNotExist:
            return JsonResponse({'error': 'Notification not found.'}, status=404)
    return JsonResponse({'error': 'Invalid request method.'}, status=405)

def get_all_coupons(request):
    if request.method == "GET":
        now = timezone.now()

        # Deactivate expired coupons
        expired_coupons = Coupon.objects.filter(
            is_active=True,
            expires_at__isnull=False,
            expires_at__lt=now
        )
        expired_coupons.update(is_active=False)

        all_coupons = Coupon.objects.all().order_by('-id')

        data = []
        for coupon in all_coupons:
            is_expired = coupon.expires_at and coupon.expires_at < now
            used_by_display = None

            if coupon.one_time_use:
                # First check registered customers
                if coupon.used_by_customer.exists():
                    user = coupon.used_by_customer.first()
                    used_by_display = f"{user.first_name} {user.last_name} (Registered)"
                # Then check guest customers
                elif coupon.used_by_guest.exists():
                    guest = coupon.used_by_guest.first()
                    used_by_display = f"{guest.first_name or 'Guest'} {guest.last_name or ''} (Unregistered)"

            data.append({
                'id': coupon.id,
                'code': coupon.code,
                'amount': str(coupon.amount),
                'is_percent': coupon.is_percent,
                'expires_at': coupon.expires_at.strftime('%Y-%m-%d') if coupon.expires_at else None,
                'is_active': coupon.is_active,
                'is_expired': is_expired,
                'used_by_display': used_by_display
            })

        return JsonResponse({'coupons': data})

@csrf_exempt
def delete_coupon(request, coupon_id):
    if request.method == "DELETE":
        try:
            coupon = Coupon.objects.get(id=coupon_id)
            coupon.delete()
            return JsonResponse({'success': True})
        except Coupon.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Coupon not found'}, status=404)

@csrf_exempt
@require_POST
def create_coupon_ajax(request):
    try:
        data = json.loads(request.body.decode('utf-8'))

        name = data.get('name')
        percentage_discount = data.get('percentageDiscount')
        normal_price_discount = data.get('normalPriceDiscount')
        expiry_date = data.get('expiryDate')

        if not name:
            return JsonResponse({'success': False, 'error': 'Coupon name is required.'}, status=400)

        if percentage_discount and normal_price_discount:
            return JsonResponse({'success': False, 'error': 'Cannot use both discount types.'}, status=400)

        if not percentage_discount and not normal_price_discount:
            return JsonResponse({'success': False, 'error': 'One discount type is required.'}, status=400)

        # Validate expiry date
        aware_expiry = None
        if expiry_date:
            date_obj = parse_date(expiry_date)
            if not date_obj:
                return JsonResponse({'success': False, 'error': 'Invalid date format.'}, status=400)

            # Convert date to datetime at midnight
            expiry_datetime = datetime.combine(date_obj, datetime.min.time())

            # Make it timezone aware
            if is_naive(expiry_datetime):
                aware_expiry = make_aware(expiry_datetime)

            # Check for past date
            if aware_expiry < timezone.now():
                return JsonResponse({'success': False, 'error': 'Expiry date cannot be in the past.'}, status=400)

        is_percent = bool(percentage_discount)
        amount = percentage_discount if is_percent else normal_price_discount

        coupon = Coupon.objects.create(
            code=name,
            amount=amount,
            is_percent=is_percent,
            expires_at=aware_expiry
        )

        return JsonResponse({
            'success': True,
            'coupon': {
                'id': coupon.id,
                'code': coupon.code,
                'amount': str(coupon.amount),
                'is_percent': coupon.is_percent,
                'expires_at': coupon.expires_at.strftime('%Y-%m-%d') if coupon.expires_at else None
            }
        })

    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


def customer_detail_view(request, type, id):
    if type == 'customer':
        person = get_object_or_404(Customer, id=id)
        shipping_orders = ShippingOrder.objects.filter(customer=person)
    elif type == 'guest':
        person = get_object_or_404(GuestCustomer, id=id)
        shipping_orders = ShippingOrder.objects.filter(guest_customer=person)
    else:
        return render(request, '404.html', status=404)

    # Aggregate data for each shipping order
    shipping_orders_data = []
    for s_order in shipping_orders:
        orders = s_order.orders.all()
        if orders.exists():
            shipping_orders_data.append({
                'id': s_order.id,
                'transaction_id': orders.first().transaction_id,  # pick any
                'item_count': orders.count(),
                'total_amount': orders.aggregate(total=Sum('total_price'))['total'],
                'total_quantity': orders.aggregate(total_qty=Sum('quantity'))['total_qty'],
                'order_date': s_order.created_at,
                'status': orders.first().status  # same for all orders in shipping
            })

    return render(request, 'customer_detail.html', {
        'person': person,
        'type': type.capitalize(),
        'shipping_orders': shipping_orders_data
    })

@login_required
@require_POST
def update_profile_ajax(request):
    try:
        customer = request.user.customer
        user = request.user  # Access the linked User object
        
        # 1. Check current state BEFORE updating to see if profile was incomplete
        was_incomplete = not all([customer.first_name, customer.last_name, customer.number])

        # 2. Get data from request
        first_name = request.POST.get('firstName', '').strip()
        last_name = request.POST.get('lastName', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()
        image = request.FILES.get('image')

        # 3. Validation: Check if empty
        if not all([first_name, last_name, email, phone]):
            return JsonResponse({'status': 'error', 'message': 'Please fill all required fields.'}, status=400)

        # 4. Validation: Check if email exists (excluding current user)
        if Customer.objects.filter(email=email).exclude(id=customer.id).exists():
            return JsonResponse({'status': 'error', 'message': 'This email is already in use by another account.'}, status=400)

        # 5. Save Changes to BOTH Customer and User models
        # Update Customer Profile
        customer.first_name = first_name
        customer.last_name = last_name
        customer.email = email
        customer.number = phone
        
        if image:
            customer.image = image
            
        customer.save()

        # Update the Auth User model so they stay in sync
        user.first_name = first_name
        user.last_name = last_name
        user.email = email
        user.save()

        # 6. Determine the message based on the previous state
        if was_incomplete:
            success_message = "Profile completed! You can now navigate the page."
        else:
            success_message = "Profile successfully updated."

        return JsonResponse({
            'status': 'success', 
            'message': success_message,
            'image_url': customer.image.url
        })

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)



@allowed_users(allowed_roles=['admin'])
def setting(request):
    try:
        customer = request.user.customer
    except Customer.DoesNotExist:
        customer = None

    # There is only one store record
    store = StoreInformation.objects.first()

    if request.method == 'POST':
        store_form = StoreInformationForm(request.POST, instance=store or StoreInformation())
        if store_form.is_valid():
            store_form.save()
            messages.success(request, 'Store information saved.')
            return redirect('settings')
        messages.error(request, 'Please correct the store information errors below.')
    else:
        store_form = StoreInformationForm(instance=store)

    context = {
        'customer': customer,
        'store_form': store_form,
        'store_incomplete': bool(missing_store_fields(store)),
        'edit_store': store_form.is_bound or bool(missing_store_fields(store)),
    }
    return render(request, 'admin_profile.html', context)


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def send_html_email(subject, text_content, html_content, to_email, reply_to=None):
    """The one place every email is sent from. Raises if Resend rejects it."""
    message = EmailMultiAlternatives(
        subject=subject,
        body=text_content,
        from_email=settings.DEFAULT_FROM_EMAIL,  # must be on your verified Resend domain
        to=[to_email],
        reply_to=reply_to or None,
    )
    message.attach_alternative(html_content, "text/html")
    message.send(fail_silently=False)


def store_reply_to():
    """Customer replies go to the store's own address."""
    store = get_store_info()
    return [store.gmail] if store and store.gmail else None


def person_details(shipping_order):
    """Return (email or None, display name) for the customer or guest on an order."""
    customer, guest = shipping_order.customer, shipping_order.guest_customer
    person = customer or guest
    email = shipping_order.email or (person.email if person else None)

    if customer:
        name = f"{customer.first_name} {customer.last_name}".strip()
    elif guest:
        name = f"{guest.first_name or 'Guest'} {guest.last_name or ''}".strip()
    else:
        name = "Customer"
    return email, name


# ---------------------------------------------------------------------------
# Password recovery
# ---------------------------------------------------------------------------
@csrf_exempt  # Optional if you're sending the CSRF token from JS
def resend_otp_email(request, pk):
    if request.method != "POST":
        return JsonResponse({'success': False, 'message': 'Invalid request method.'}, status=400)

    try:
        user = User.objects.get(pk=pk)
        code = str(random.randint(10000, 99999))
        PasswordResetCode.objects.create(user=user, code=code)

        html_content = render_to_string('emails/password_reset.html', {'user': user, 'code': code}, request=request)
        text_content = f"Hello {user.username},\n\nUse this code to reset your password: {code}\n\nThanks."

        send_html_email('Password Recovery Code', text_content, html_content, user.email)
        return JsonResponse({'success': True, 'message': 'OTP resent successfully.'})

    except User.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'User not found.'}, status=404)
    except AnymailError:
        logger.exception("Resend rejected the OTP email")
        return JsonResponse({'success': False, 'message': 'Could not send the email. Please try again.'}, status=502)
    except Exception:
        logger.exception("Unexpected error resending OTP")
        return JsonResponse({'success': False, 'message': 'Something went wrong.'}, status=500)


def custom_send_email(request):
    if request.method == 'POST':
        email = request.POST.get('to_email')

        if not email:
            return render(request, 'email_form.html', {'error': 'Email is required.'})

        try:
            user = User.objects.get(email=email)
            code = str(random.randint(10000, 99999))
            PasswordResetCode.objects.create(user=user, code=code)

            html_content = render_to_string('emails/password_reset.html', {'user': user, 'code': code}, request=request)
            text_content = (
                f"Hello {user.username},\n\n"
                "You requested a password reset.\n"
                f"Use this code to verify your identity: {code}\n\n"
                "If this wasn't you, please ignore this email."
            )

            send_html_email('Password Recovery Code', text_content, html_content, email)
            return redirect('verify_code', pk=user.id)

        except User.DoesNotExist:
            return render(request, 'email_form.html', {'error': 'No user with that email address exists.'})
        except AnymailError:
            logger.exception("Resend rejected the password reset email")
            return render(request, 'email_form.html', {'error': 'We could not send the email. Please try again shortly.'})
        except Exception:
            logger.exception("Unexpected error sending password reset")
            return render(request, 'email_form.html', {'error': 'Something went wrong. Please try again.'})

    return render(request, 'email_form.html')


# ---------------------------------------------------------------------------
# Order status emails (return True if sent, False if not)
# ---------------------------------------------------------------------------
def rejection_email(request, shipping_order, reason=None):
    """Cancellation email. Reason: argument, else the saved one, else the session."""
    reason = (
        reason
        or shipping_order.cancellation_reason
        or request.session.get("inactive_reason")
        or "No reason provided."
    )

    to_email, username = person_details(shipping_order)
    if not to_email:
        logger.warning("Rejection email skipped: no email for shipping order %s", shipping_order.pk)
        return False

    orders = shipping_order.orders.all()
    first_order = orders.first()
    store = get_store_info()

    contact_lines = ""
    if store:
        details = [d for d in (store.number, store.gmail) if d]
        if details:
            contact_lines = "\n" + "\n".join(details)

    context = {
        "username": username,
        "orders": orders,
        "shipping": shipping_order,
        "reason": reason,
        "now": timezone.now(),
    }
    text_content = f"""Hello {username},

Thank you for shopping with us. Unfortunately, we are unable to process your order at this time.

Reason:
{reason}

We sincerely apologize for any inconvenience. If payment was processed, you will be refunded to your original payment method.

If you believe this was a mistake or need help placing a new order, please contact us:{contact_lines}

Kind regards,
Diddy
Customer Service Team
"""
    subject = f"Update on Your Order – {first_order.transaction_id if first_order else 'Order'}"

    try:
        html_content = render_to_string("emails/rejection_email.html", context, request=request)
        send_html_email(subject, text_content, html_content, to_email, store_reply_to())
        logger.info("Rejection email sent to %s", to_email)
        sent = True
    except Exception:
        logger.exception("Rejection email failed for shipping order %s", shipping_order.pk)
        sent = False

    request.session.pop("inactive_reason", None)
    request.session.modified = True
    return sent


def delivery_email(request, shipping_order):
    to_email, username = person_details(shipping_order)
    if not to_email:
        logger.warning("Delivery email skipped: no email for shipping order %s", shipping_order.pk)
        return False

    orders = shipping_order.orders.all()
    total_quantity = sum(order.quantity for order in orders)
    total_price = sum(order.total_price for order in orders)

    context = {
        "username": username,
        "orders": orders,
        "shipping": shipping_order,
        "now": timezone.now(),
        "total_quantity": total_quantity,
        "total_price": total_price,
        "applied_coupon": shipping_order.coupon,
    }
    transaction_ids = ', '.join(o.transaction_id for o in orders if o.transaction_id)
    text_content = f"""Hello {username},

Good news — your order {transaction_ids} has been marked as delivered.

Delivery Details:
Date: {timezone.now().date()}
Address: {shipping_order.address}

Thank you for shopping with us!

Kind regards,
Diddy
Customer Service Team
"""
    first_order = orders.first()
    subject = f"Your Order [{first_order.transaction_id if first_order else 'Order'}] Has Been Delivered"

    try:
        html_content = render_to_string("emails/delivery_email.html", context, request=request)
        send_html_email(subject, text_content, html_content, to_email, store_reply_to())
        logger.info("Delivery email sent to %s", to_email)
        return True
    except Exception:
        logger.exception("Delivery email failed for shipping order %s", shipping_order.pk)
        return False


def ongoing_email(shipping_order):
    to_email, username = person_details(shipping_order)
    if not to_email:
        return False

    text_content = (
        f"Hello {username},\n\n"
        "Your order is now ongoing. We will update you when its status changes.\n\n"
        "Thank you."
    )
    html_content = text_content.replace("\n", "<br>")

    try:
        send_html_email("Your order is ongoing", text_content, html_content, to_email, store_reply_to())
        return True
    except Exception:
        logger.exception("Ongoing email failed for shipping order %s", shipping_order.pk)
        return False


# ---------------------------------------------------------------------------
# Order confirmation
# ---------------------------------------------------------------------------
def create_order_email(request):
    current_year = timezone.now().year
    customer = None
    guest_customer = None
    session_key = request.session.session_key

    # 1. Identify the user
    if request.user.is_authenticated:
        try:
            customer = request.user.customer
        except Customer.DoesNotExist:
            customer = None
    else:
        if not session_key:
            request.session.create()
            session_key = request.session.session_key
        guest_customer = GuestCustomer.objects.filter(session_key=session_key).first()

    if not customer and not guest_customer:
        logger.warning("No customer or guest_customer resolved for this request.")
        return redirect("order_confirm")

    # 2. Find latest ongoing order
    latest_transaction = (
        Order.objects.filter(customer=customer, status="Ongoing") if customer
        else Order.objects.filter(guest_customer=guest_customer, status="Ongoing")
    ).order_by("-date", "-id").values("transaction_id").first()

    if not latest_transaction:
        logger.info("No ongoing order found.")
        return redirect("order_confirm")

    transaction_id = latest_transaction["transaction_id"]

    # --- PART 1: Calculation + saving (must succeed) ---
    try:
        with transaction.atomic():
            main_images = Prefetch(
                "product__images",
                queryset=ProductImage.objects.filter(type="Main"),
                to_attr="main_images",
            )

            orders = (
                Order.objects.filter(
                    transaction_id=transaction_id,
                    status="Ongoing",
                    customer=customer if customer else None,
                    guest_customer=guest_customer if guest_customer else None,
                )
                .select_related("product")
                .prefetch_related("details__size", "details__colors", main_images)
            )

            order_details = OrderDetail.objects.filter(order__in=orders).prefetch_related("colors", "size")

            shipping = (
                ShippingOrder.objects.filter(
                    orders__in=orders,
                    customer=customer if customer else None,
                    guest_customer=guest_customer if guest_customer else None,
                )
                .distinct()
                .first()
            )

            if not shipping:
                logger.warning("No shipping info found for transaction %s", transaction_id)
                return redirect("order_confirm")

            total_quantity = orders.aggregate(total=Sum("quantity"))["total"] or 0
            total_price = orders.aggregate(total=Sum("total_price"))["total"] or 0

            to_email = shipping.email or (customer.user.email if customer else guest_customer.email)
            username = customer.user.username if customer else guest_customer.first_name or "Guest"

            # Coupon logic — part of the atomic save
            applied_coupon = request.session.get("applied_coupon")

            if applied_coupon:
                coupon_code = applied_coupon.get("code")
                try:
                    coupon_obj = Coupon.objects.get(code__iexact=coupon_code, is_active=True)

                    if customer and not coupon_obj.used_by_customer.filter(id=customer.id).exists():
                        coupon_obj.used_by_customer.add(customer)
                    elif guest_customer and not coupon_obj.used_by_guest.filter(id=guest_customer.id).exists():
                        coupon_obj.used_by_guest.add(guest_customer)

                    if not coupon_obj.one_time_use:
                        coupon_obj.one_time_use = True
                        coupon_obj.is_active = False
                        coupon_obj.save()

                    shipping.coupon = coupon_obj
                    shipping.save()
                    logger.info("Coupon '%s' marked and linked.", coupon_code)

                except Coupon.DoesNotExist:
                    logger.warning("Applied coupon '%s' does not exist.", coupon_code)

                request.session.pop("applied_coupon", None)
                request.session.modified = True

    except Exception:
        logger.exception("Order calculation/save failed for transaction %s", transaction_id)
        raise

    # --- PART 2: Email (never blocks the customer) ---
    if not to_email:
        logger.warning("Confirmation email skipped: no email for transaction %s", transaction_id)
        return redirect("order_confirm")

    try:
        context = {
            "customer": customer,
            "guest_customer": guest_customer,
            "orders": orders,
            "order_details": order_details,
            "shipping": shipping,
            "total_quantity": total_quantity,
            "total_price": total_price,
            "applied_coupon": applied_coupon,
            "now": current_year,
        }
        html_content = render_to_string("emails/order_summary.html", context, request=request)
        text_content = f"""Hello {username},

Thank you for shopping with us!

Order Summary:
Total Items: {total_quantity}
Total Price: ₦{total_price}

Address:
{shipping.address}, {shipping.town}, {shipping.state}, {shipping.country}

Contact:
Email: {shipping.email}
WhatsApp: {shipping.whatsapp_number}

Regards,
Your Store Team
"""
        send_html_email("Your Order Confirmation", text_content, html_content, to_email, store_reply_to())
        logger.info("Confirmation email sent to %s", to_email)

    except Exception:
        logger.exception("Confirmation email failed for transaction %s", transaction_id)

    return redirect("order_confirm")


# ---------------------------------------------------------------------------
# Coupon gift
# ---------------------------------------------------------------------------
@csrf_exempt
@require_POST
def send_coupon_email(request):
    try:
        data = json.loads(request.body.decode('utf-8'))
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Invalid request.'}, status=400)

    email = data.get('email')
    coupon_code = data.get('coupon_code')

    if not email:
        return JsonResponse({'success': False, 'error': 'Email is required.'}, status=400)
    if not coupon_code:
        return JsonResponse({'success': False, 'error': 'Coupon code is required.'}, status=400)

    try:
        coupon = Coupon.objects.get(code=coupon_code)
    except Coupon.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Coupon not found.'}, status=404)

    expires = coupon.expires_at.strftime('%Y-%m-%d') if coupon.expires_at else 'No expiry'
    context = {
        'code': coupon.code,
        'amount': coupon.amount,
        'is_percent': coupon.is_percent,
        'expires_at': expires,
    }
    text_content = (
        "Hello,\n\n"
        f"You've received a coupon: {coupon.code}\n"
        f"Discount: {'' if coupon.is_percent else '₦'}{coupon.amount}{'%' if coupon.is_percent else ''}\n"
        f"Expiry Date: {expires}\n\n"
        "Enjoy your savings!"
    )

    try:
        html_content = render_to_string('emails/coupon_gift.html', context, request=request)
        send_html_email('🎁 You Received a Coupon!', text_content, html_content, email, store_reply_to())
        return JsonResponse({'success': True, 'message': 'Email sent!'})
    except AnymailError:
        logger.exception("Resend rejected the coupon email")
        return JsonResponse({'success': False, 'error': 'Could not send the email. Please try again.'}, status=502)
    except Exception:
        logger.exception("Unexpected error sending coupon email")
        return JsonResponse({'success': False, 'error': 'Something went wrong.'}, status=500)


# ---------------------------------------------------------------------------
# Guest-link verification code
# ---------------------------------------------------------------------------
def _send_link_code(user, customer):
    """Create + email a 5-digit code. Returns (ok, error_message)."""
    current_time = timezone.now()

    recent = GuestLinkCode.objects.filter(user=user, created_at__gte=current_time - timedelta(hours=1))
    if recent.count() >= LINK_CODE_MAX_PER_HOUR:
        return False, "Too many codes requested. Please try again in a while."

    last = recent.order_by("-created_at").first()
    if last and (current_time - last.created_at).total_seconds() < LINK_CODE_RESEND_SECONDS:
        return False, "Please wait a minute before requesting another code."

    code = f"{secrets.randbelow(100000):05d}"

    store = get_store_info()
    store_name = store.store_name if store and store.store_name else "DIDDY"

    context = {
        "customer": customer,
        "code": code,
        "summary": summarize_guest_activity(get_matching_guests(customer)),
        "store_info": store,
        **get_time_context(),
    }
    # There is no request object in this function, so none is passed (the old code used an undefined one)
    html_body = render_to_string("emails/guest_link_code_email.html", context)

    text_body = (
        f"Hello {customer.first_name},\n\n"
        f"Your {store_name} verification code is: {code}\n\n"
        "Enter it to link your previous guest activity to your account. "
        "It expires in 10 minutes.\n\n"
        "If you didn't request this, you can ignore this email. Nothing will be linked."
    )

    try:
        send_html_email(f"Your {store_name} verification code", text_body, html_body, customer.email)
    except Exception:
        logger.exception("Guest link code email failed for user %s", user.pk)
        return False, "We could not send the code. Please try again shortly."

    # Save the code only after the email went out, so a failed send doesn't use up the hourly limit
    GuestLinkCode.objects.create(user=user, code_hash=make_password(code))
    return True, None



@require_POST
def mark_all_notices_read_json(request):
    customer, guest_customer = _get_notice_owner(request)

    updated = 0
    if customer:
        updated = Notice.objects.filter(
            customer=customer, broadcast=False, read=False
        ).update(read=True)
    elif guest_customer:
        updated = Notice.objects.filter(
            guest_customer=guest_customer, broadcast=False, read=False
        ).update(read=True)

    # Called from JavaScript (no page reload): answer with JSON
    wants_json = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )
    if wants_json:
        return JsonResponse({'success': True, 'updated': updated})

    # Normal form post (the customer notifications page): go back to the same filter tab
    url = reverse('notification')
    chosen = request.POST.get('filter')
    if chosen in ('all', 'unread', 'read'):
        url += f'?filter={chosen}'
    return redirect(url)