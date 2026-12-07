import re
from django.contrib.auth.models import User
from django import forms
from .models import *
from django.utils.translation import gettext_lazy as _
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory


class RegistrationForm(forms.ModelForm):
    password = forms.CharField(
        label='Password',
        widget=forms.PasswordInput(render_value=True),
        help_text="Password must be at least 8 characters long and contain at least one digit."
    )

    class Meta:
        model = Customer
        fields = ['username', 'first_name', 'last_name', 'number', 'email','password']

    def clean_password(self):
        password = self.cleaned_data.get('password')

        # Check if password meets the criteria
        if len(password) < 8:
            raise ValidationError("Password must be at least 8 characters long and must contain at least one digit.")
        if not any(char.isdigit() for char in password):
            raise ValidationError("Password must contain at least one digit.")

        return password
    
    def clean_username(self):
        username = self.cleaned_data['username']

        existing_user = User.objects.filter(username=username).exists()
        if existing_user:
            self.add_error('username', "A user with that name already exists")
        return username
    
    
    def clean_email(self):
        email = self.cleaned_data.get('email')
        if User.objects.filter(email=email).exists():
            raise ValidationError("A user with this email already exists.")
        return email




class CustomEmailForm(forms.Form):
    to_email = forms.EmailField(label='Your Email')





class ResetPasswordForm(forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput, label="New Password")
    confirm_password = forms.CharField(widget=forms.PasswordInput, label="Confirm Password")

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password')

        # Check if password meets the criteria
        if len(password) < 8:
            raise ValidationError("Password must be at least 8 characters long.")
        if not any(char.isdigit() for char in password):
            raise ValidationError("Password must contain at least one digit.")

        return password

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get('new_password')
        password2 = cleaned_data.get('confirm_password')

        if password1 and password2 and password1 != password2:
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


import os

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Product, ProductImage, ProductVideo

MAX_MEDIA_PER_PRODUCT = 5

IMAGE_EXTS = {'jpg', 'jpeg', 'png'}
VIDEO_EXTS = {'mp4', 'mov', 'webm'}
IMAGE_MIMES = {'image/jpeg', 'image/png'}
VIDEO_MIMES = {'video/mp4', 'video/quicktime', 'video/webm'}
MAX_IMAGE_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_VIDEO_BYTES = 50 * 1024 * 1024   # 50 MB

DISCOUNT_FIELDS = ('discounted_price', 'discount_starts_at', 'discount_ends_at')
DT_FORMAT = '%Y-%m-%dT%H:%M'


def _detect_media_kind(uploaded_file):
    """Return 'image', 'video', or None based on extension and MIME type."""
    ext = os.path.splitext(uploaded_file.name)[1].lower().lstrip('.')
    mime = (getattr(uploaded_file, 'content_type', '') or '').lower()
    if ext in IMAGE_EXTS and mime in IMAGE_MIMES:
        return 'image'
    if ext in VIDEO_EXTS and mime in VIDEO_MIMES:
        return 'video'
    return None


def _validate_media_file(uploaded_file, *, allowed_kinds=('image', 'video'), verify_image=True):
    """Validate extension, MIME type, size limit, and (optionally) Pillow image integrity."""
    kind = _detect_media_kind(uploaded_file)
    if kind is None or kind not in allowed_kinds:
        if allowed_kinds == ('image',):
            raise ValidationError("Only JPG or PNG images are allowed.")
        if allowed_kinds == ('video',):
            raise ValidationError("Only MP4, MOV, or WEBM videos are allowed.")
        raise ValidationError("Only JPG/PNG images or MP4/MOV/WEBM videos are allowed.")

    limit = MAX_IMAGE_BYTES if kind == 'image' else MAX_VIDEO_BYTES
    if uploaded_file.size > limit:
        raise ValidationError(
            f"File is too large (max {limit // 1024 // 1024} MB for a {kind})."
        )

    if kind == 'image' and verify_image:
        try:
            forms.ImageField().clean(uploaded_file)
        except ValidationError as exc:
            raise ValidationError(exc.messages) from exc

    return kind


class DiscountMixin:
    """Shared by the add and edit forms."""

    def clean(self):
        cleaned = super().clean()
        price = cleaned.get('price')
        sale = cleaned.get('discounted_price')
        start = cleaned.get('discount_starts_at')
        end = cleaned.get('discount_ends_at')

        if sale is None:
            if start or end:
                self.add_error('discounted_price', "Set a discounted price before scheduling it.")
            return cleaned

        if price is not None and sale > price:
            self.add_error(
                'discounted_price',
                "Discounted price cannot be higher than the actual price.",
            )
        if start and end and end <= start:
            self.add_error('discount_ends_at', "The discount must end after it starts.")
        elif end and end <= timezone.now():
            self.add_error('discount_ends_at', "The end date is already in the past.")
        return cleaned


class BaseProductForm(DiscountMixin, forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            'name',
            'price',
            'limit',
            'description',
            'category',
            'discounted_price',
            'discount_starts_at',
            'discount_ends_at',
        ]
        widgets = {
            'discount_starts_at': forms.DateTimeInput(
                attrs={'type': 'datetime-local'}, format=DT_FORMAT
            ),
            'discount_ends_at': forms.DateTimeInput(
                attrs={'type': 'datetime-local'}, format=DT_FORMAT
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'description' in self.fields:
            self.fields['description'].required = False
        for name in DISCOUNT_FIELDS:
            if name in self.fields:
                self.fields[name].required = False
        for name in ('discount_starts_at', 'discount_ends_at'):
            if name in self.fields:
                self.fields[name].input_formats = [DT_FORMAT, '%Y-%m-%dT%H:%M:%S']

    @property
    def general_fields(self):
        """Everything except the discount fields (those get their own section)."""
        return [f for f in self if f.name not in DISCOUNT_FIELDS]


class ProductForm(BaseProductForm):
    """Form for creating a new product."""


class ProductEditForm(BaseProductForm):
    """Form for editing an existing product."""


class ProductMediaForm(forms.Form):
    media_1 = forms.ImageField(required=True)          # cover: image only
    media_2 = forms.FileField(required=False)          # image or video
    media_3 = forms.FileField(required=False)
    media_4 = forms.FileField(required=False)
    media_5 = forms.FileField(required=False)
    main_image = forms.ChoiceField(
        choices=[(str(i), f'Slot {i + 1}') for i in range(MAX_MEDIA_PER_PRODUCT)]
    )

    @staticmethod
    def _kind(f):
        return _detect_media_kind(f)

    def clean(self):
        cleaned = super().clean()
        images, videos = [], []  # lists of (slot_index, file)

        for n in range(1, MAX_MEDIA_PER_PRODUCT + 1):
            field = f'media_{n}'
            f = cleaned.get(field)
            if not f:
                continue

            allowed = ('image',) if n == 1 else ('image', 'video')
            try:
                kind = _validate_media_file(
                    f,
                    allowed_kinds=allowed,
                    verify_image=(n != 1),  # ImageField already verifies slot 1
                )
            except ValidationError as exc:
                self.add_error(field, exc)
                continue

            (images if kind == 'image' else videos).append((n - 1, f))

        try:
            main_slot = int(cleaned.get('main_image'))
        except (TypeError, ValueError):
            return cleaned  # field error already reported

        if images and main_slot not in {slot for slot, _ in images}:
            self.add_error(
                'main_image',
                "The main image must be one of the uploaded images, not a video.",
            )

        cleaned['images'] = images
        cleaned['videos'] = videos
        cleaned['main_slot'] = main_slot
        return cleaned


class ProductNewMediaForm(forms.Form):
    """Handles files uploaded into the empty boxes on edit_product.html."""

    new_media_1 = forms.FileField(required=False)
    new_media_2 = forms.FileField(required=False)
    new_media_3 = forms.FileField(required=False)
    new_media_4 = forms.FileField(required=False)
    new_media_5 = forms.FileField(required=False)

    def clean(self):
        cleaned = super().clean()
        images, videos = [], []  # lists of (box_number, file)

        for box in range(1, MAX_MEDIA_PER_PRODUCT + 1):
            field_name = f'new_media_{box}'
            uploaded = cleaned.get(field_name)
            if not uploaded:
                continue

            try:
                kind = _validate_media_file(
                    uploaded,
                    allowed_kinds=('image', 'video'),
                    verify_image=True,
                )
            except ValidationError as exc:
                self.add_error(field_name, exc)
                continue

            if kind == 'image':
                images.append((box, uploaded))
            else:
                videos.append((box, uploaded))

        cleaned['images'] = images
        cleaned['videos'] = videos
        return cleaned

from django.core.files.uploadedfile import UploadedFile


class ProductImageEditForm(forms.ModelForm):
    class Meta:
        model = ProductImage
        fields = ['image']

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if self.cleaned_data.get('DELETE'):
            return image
        # Only validate newly uploaded files, not already-saved files on the instance
        if isinstance(image, UploadedFile):
            _validate_media_file(image, allowed_kinds=('image',), verify_image=False)
        return image


class ProductVideoEditForm(forms.ModelForm):
    class Meta:
        model = ProductVideo
        fields = ['video']

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        # An unchanged, already-saved video must not be re-checked by the model's
        # FileExtensionValidator (its stored name has no real extension).
        if 'video' not in self.changed_data:
            if isinstance(exclude, set):
                exclude.add('video')
            else:
                exclude.append('video')
        return exclude

    def clean_video(self):
        video = self.cleaned_data.get('video')
        if self.cleaned_data.get('DELETE'):
            return video
        if isinstance(video, UploadedFile):
            _validate_media_file(video, allowed_kinds=('video',), verify_image=False)
        return video
# ---------------------------------------------------------------
# forms.py
# Put this block ABOVE class StoreInformationForm (right after the imports).
# Python reads the file top to bottom, so a class can only use a name that is
# defined before it. If any of these already exist further down the file,
# delete the lower copy.
# ---------------------------------------------------------------
import re
from datetime import datetime

# Everything is compulsory except Instagram, TikTok, X and Facebook
REQUIRED_STORE_FIELDS = [
    'store_name', 'address', 'gmail', 'number',
    'whatsapp_number', 'opens_at', 'closes_at', 'working_days',
]

# 234 followed by 10 digits, e.g. 2348012345678
WHATSAPP_PATTERN = re.compile(r'234[0-9]{10}')

DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def parse_time(text):
    """Turn saved text such as '9:00 AM' into a time for the time picker."""
    for fmt in ('%I:%M %p', '%I:%M%p', '%I %p', '%I%p', '%H:%M'):
        try:
            return datetime.strptime(str(text).strip().upper(), fmt).time()
        except ValueError:
            pass
    return None


def format_time(value):
    return value.strftime('%I:%M %p').lstrip('0')


def parse_days(text):
    """'Mon – Fri, Sun' -> ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sun']"""
    selected = set()
    for part in str(text or '').split(','):
        ends = [p.strip()[:3].title() for p in re.split(r'–|—|-|\bto\b', part) if p.strip()]
        if not ends or any(e not in DAYS for e in ends):
            continue
        start, end = DAYS.index(ends[0]), DAYS.index(ends[-1])
        for step in range((end - start) % 7 + 1):
            selected.add(DAYS[(start + step) % 7])
    return [d for d in DAYS if d in selected]


def format_days(days):
    """['Mon', 'Tue', 'Wed', 'Sat'] -> 'Mon – Wed, Sat'"""
    runs = []
    for index in sorted(DAYS.index(d) for d in days):
        if runs and index == runs[-1][-1] + 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    parts = []
    for run in runs:
        if len(run) >= 3:
            parts.append(f'{DAYS[run[0]]} – {DAYS[run[-1]]}')
        else:
            parts.extend(DAYS[i] for i in run)
    return ', '.join(parts)

class StoreInformationForm(forms.ModelForm):
    opens_at = forms.TimeField(label='Opens At', widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))
    closes_at = forms.TimeField(label='Closes At', widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))
    working_days = forms.MultipleChoiceField(
        label='Working Days',
        choices=[(d, d) for d in DAYS],
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'day-input'}),
        error_messages={'required': 'Select at least one working day.'},
    )

    class Meta:
        model = StoreInformation
        fields = REQUIRED_STORE_FIELDS + [
            'instagram_url', 'tiktok_url', 'x_url', 'facebook_url',
        ]
        labels = {
            'gmail': 'Gmail',
            'number': 'Contact Number',
            'whatsapp_number': 'WhatsApp Number',
            'instagram_url': 'Instagram URL',
            'tiktok_url': 'TikTok URL',
            'x_url': 'X URL',
            'facebook_url': 'Facebook URL',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Convert the saved text into picker values
        self.initial['opens_at'] = parse_time(self.initial.get('opens_at'))
        self.initial['closes_at'] = parse_time(self.initial.get('closes_at'))
        self.initial['working_days'] = parse_days(self.initial.get('working_days'))

        for name, field in self.fields.items():
            field.required = name in REQUIRED_STORE_FIELDS
            if name != 'working_days':
                field.widget.attrs['class'] = 'field'
            if field.help_text:
                field.widget.attrs['placeholder'] = field.help_text

    # Groups used by the template
    @property
    def detail_fields(self):
        return [self[n] for n in ('store_name', 'gmail', 'address')]

    @property
    def contact_fields(self):
        return [self[n] for n in ('number', 'whatsapp_number')]

    @property
    def social_fields(self):
        return [self[n] for n in ('instagram_url', 'tiktok_url', 'x_url', 'facebook_url')]

    def clean_whatsapp_number(self):
        # Allow the admin to type +234 801 234 5678, but store digits only
        value = re.sub(r'[\s+\-()]', '', self.cleaned_data['whatsapp_number'])
        if not WHATSAPP_PATTERN.fullmatch(value):
            raise forms.ValidationError(
                'WhatsApp number must start with 234 followed by 10 digits, e.g. 2348012345678.'
            )
        return value

    def clean_working_days(self):
        return format_days(self.cleaned_data['working_days'])

    def clean(self):
        cleaned = super().clean()
        opens, closes = cleaned.get('opens_at'), cleaned.get('closes_at')
        if opens and closes:
            if closes <= opens:
                self.add_error('closes_at', 'Closing time must be after opening time.')
            else:
                cleaned['opens_at'] = format_time(opens)
                cleaned['closes_at'] = format_time(closes)
        return cleaned


def missing_store_fields(store):
    """Return the labels of compulsory store fields that are empty or invalid."""
    missing = []
    for name in REQUIRED_STORE_FIELDS:
        value = str(getattr(store, name, '') or '').strip()
        invalid = name == 'whatsapp_number' and not WHATSAPP_PATTERN.fullmatch(value)
        if not value or invalid:
            label = StoreInformationForm.Meta.labels.get(name, name.replace('_', ' ').title())
            missing.append(label)
    return missing