from django.http import HttpResponseRedirect
from django.urls import reverse
import logging

from django.core.cache import cache

from .models import Product

logger = logging.getLogger(__name__)

class Handle404Middleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if response.status_code == 404:
            return HttpResponseRedirect(reverse('home'))  # Redirect to the landing page

        return response
    
    




class ClearExpiredDiscountsMiddleware:
    """
    Runs on every request, but only does real work about once a minute.
    The first visit after a discount ends clears it, so nobody has to remember to.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Skip static/media files: they are not pages
        if not request.path.startswith(('/static/', '/media/')):
            # cache.add only succeeds if the key is not there yet,
            # so the check below runs at most once every 60 seconds
            if cache.add('expired_discounts_checked', True, 60):
                try:
                    Product.clear_all_expired_discounts()
                except Exception:
                    # Cleaning up must never be able to break a page
                    logger.exception('Could not clear expired discounts')

        return self.get_response(request)

