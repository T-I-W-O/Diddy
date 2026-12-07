from .models import *
from django.utils import timezone

from .models import Product


def categories_data(request):
    categories = Product.objects.values_list('category', flat=True).distinct()

    return {
        'categories_data': [
            {
                'name': name,
                'slug': name,
            }
            for name in categories
        ]
    }

from django.db.models import Sum


def cart_count(request):
    count = 0
    if request.user.is_authenticated:
        customer = Customer.objects.filter(user=request.user).first()
        if customer:
            count = Activities.objects.filter(customer=customer, cart=True).aggregate(
                total=Sum('quantity')
            )['total'] or 0
    else:
        session_key = request.session.session_key
        if session_key:
            guest = GuestCustomer.objects.filter(session_key=session_key).first()
            if guest:
                count = Activities.objects.filter(guest_customer=guest, cart=True).aggregate(
                    total=Sum('quantity')
                )['total'] or 0
    return {'cart_count': count}

def store_information(request):
    info = StoreInformation.objects.first()
    return {
        "store_info": info,
    }
    
def broadcast_notices(request):
    notices = Notice.objects.filter(broadcast=True).order_by("-created_at")
    return {
        "broadcast_notices": notices,
    }

from .models import Notice, GuestCustomer

def unread_notice_count(request):
    count = 0
    if request.user.is_authenticated:
        customer = getattr(request.user, 'customer', None)
        if customer:
            count = Notice.objects.filter(
                customer=customer, broadcast=False, read=False
            ).count()
    else:
        key = request.session.session_key
        if key:
            guest = GuestCustomer.objects.filter(session_key=key).first()
            if guest:
                count = Notice.objects.filter(
                    guest_customer=guest, broadcast=False, read=False
                ).count()
    return {'unread_notice_count': count}

from .models import GuestCustomer, Notice  # adjust the import path if your models live elsewhere


def _current_user_notices(request):
    """Every notice addressed to whoever is using the site right now:
    a customer, an admin (admins are customers too) or a guest."""
    if request.user.is_authenticated:
        customer = getattr(request.user, 'customer', None)
        return Notice.objects.filter(customer=customer) if customer else Notice.objects.none()

    session_key = request.session.session_key
    if session_key:
        guest = GuestCustomer.objects.filter(session_key=session_key).first()
        if guest:
            return Notice.objects.filter(guest_customer=guest)

    return Notice.objects.none()


def notices(request):
    """ONE context processor for both navbars (replaces toast_notices and notice_context).
    Customer pages and admin pages get exactly the same data, so they can't disagree."""
    mine = _current_user_notices(request)
    unread = mine.filter(read=False)

    pop_ups = (
        unread.filter(broadcast=False, toasted=False)
        .order_by('-created_at')[:3]            # at most 3 pop-ups at a time
    )

    return {
        'toast_notices': list(pop_ups),          # pop-ups
        'active_notice': unread.first(),         # same values the bell used before
        'unread_notice_count': unread.count(),
    }

from django.utils import timezone

from .models import StoreInformation


# ---------------------------------------------------------------
# Plain helpers (usable anywhere, with or without a request)
# ---------------------------------------------------------------
def get_store_info():
    """The store's details, or None if nothing has been saved yet."""
    return StoreInformation.objects.first()


def get_time_context():
    """Time values for templates."""
    current = timezone.now()
    if timezone.is_aware(current):
        current = timezone.localtime(current)
    return {
        "now": current,                 # {{ now|date:"j F Y" }}, {{ now.year }}
        "today": current.date(),        # {{ today }}
        "current_year": current.year,   # {{ current_year }}
    }


# ---------------------------------------------------------------
# Context processors (these two go in settings.py)
# ---------------------------------------------------------------
def store_info(request):
    """Adds {{ store_info }} to every template."""
    return {"store_info": get_store_info()}


def current_time(request):
    """Adds {{ now }}, {{ today }} and {{ current_year }} to every template."""
    return get_time_context()


def user_role(request):
    """
    Adds {{ is_admin }}, {{ is_customer }} and {{ user_role }} to every template.

    - Not logged in            -> both False, user_role is None
    - In the 'admin' group     -> is_admin True,    user_role == "admin"
    - In the 'customer' group  -> is_customer True, user_role == "customer"
    (If someone is in both groups, user_role is "admin".)
    """
    user = getattr(request, "user", None)

    if user is None or not user.is_authenticated:
        return {"is_admin": False, "is_customer": False, "user_role": None}

    # Only hit the database once per request, even if this runs again
    group_names = getattr(request, "_cached_group_names", None)
    if group_names is None:
        group_names = set(user.groups.values_list("name", flat=True))
        request._cached_group_names = group_names

    is_admin = "admin" in group_names
    is_customer = "customer" in group_names

    if is_admin:
        role = "admin"
    elif is_customer:
        role = "customer"
    else:
        role = None

    return {"is_admin": is_admin, "is_customer": is_customer, "user_role": role}