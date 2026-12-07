
from django.http import HttpResponse
from django.shortcuts import redirect
from django.contrib.auth.decorators import user_passes_test, login_required


from django.http import HttpResponse
from django.urls import reverse
from django.http import Http404
from django.shortcuts import redirect
from django.contrib import messages

from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect

from .forms import missing_store_fields
from .models import StoreInformation


def profile_complete_required(view_func):
    """Admins must complete their profile and the store information."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        user = request.user

        # Only admins are checked; everyone else passes through
        if user.is_authenticated and user.groups.filter(name='admin').exists():
            problems = []

            # 1. Admin profile
            customer = getattr(user, 'customer', None)
            if customer and not all([
                customer.first_name,
                customer.last_name,
                customer.number,
                customer.email,
            ]):
                problems.append("Complete your profile first.")

            # 2. Store information
            missing = missing_store_fields(StoreInformation.objects.first())
            if missing:
                problems.append(f"Fill in the store settings: {', '.join(missing)}.")

            # Never redirect the settings page to itself
            match = request.resolver_match
            if problems and not (match and match.url_name == 'settings'):
                for problem in problems:
                    messages.warning(request, problem)
                return redirect('settings')

        return view_func(request, *args, **kwargs)
    return wrapper

def allowed_users(allowed_roles=[]):
    def decorator(view_func):
        def wrapper_func(request, *args, **kwargs):
            group = None
            if request.user.groups.exists():
                group = request.user.groups.all()[0].name  # Get the name of the first group
            if group in allowed_roles:
                try:
                    return view_func(request, *args, **kwargs)
                except Http404:
                    # Handle PageNotFound error by redirecting to the school page
                    return redirect('error')
            else:
                return redirect('error')
        return wrapper_func
    return decorator

def admin_only(view_func):
    def wrapper_func(request, *args, **kwargs):
        group = 'admin'  # Set the desired group name
        user_groups = request.user.groups.all()

        for user_group in user_groups:
            if user_group.name == 'customer':
                return redirect('home')
            if user_group.name == 'admin':
                return view_func(request, *args, **kwargs)

        # If the user doesn't belong to any group or none of the groups match
        return redirect('error')

    return wrapper_func



