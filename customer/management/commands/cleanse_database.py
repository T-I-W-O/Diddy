"""
Backup:     python -X utf8 manage.py dumpdata --output backup.json
Preview:    python manage.py cleanse_database
Erase:      python manage.py cleanse_database --confirm
Erase + Cloudinary images:
            python manage.py cleanse_database --confirm --delete-images
"""
from django.apps import apps
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import FileField, Q

ADMIN_GROUP = 'admin'

# Any image whose saved name contains one of these is NEVER deleted from Cloudinary
PROTECTED_IMAGE_IDS = ['profilepic_ymctto']  # the default profile picture


def is_protected(name):
    return any(protected in name for protected in PROTECTED_IMAGE_IDS)


class Command(BaseCommand):
    help = "Erase all store data. Keeps admin-group users, their customer profiles and all groups."

    def add_arguments(self, parser):
        parser.add_argument('--confirm', action='store_true',
                            help='Actually delete. Without this, only a preview is shown.')
        parser.add_argument('--delete-images', action='store_true',
                            help='Also delete uploaded image files from Cloudinary (the default profile picture is protected).')
        parser.add_argument('--delete-superusers', action='store_true',
                            help='Also delete superusers who are not in the admin group.')

    def handle(self, *args, **options):
        User = get_user_model()
        app_config = apps.get_containing_app_config(__name__)
        Customer = app_config.get_model('Customer')

        # Who survives
        if not User.objects.filter(groups__name=ADMIN_GROUP).exists():
            raise CommandError(f"No user is in the '{ADMIN_GROUP}' group. Nothing was deleted.")

        keep_filter = Q(groups__name=ADMIN_GROUP)
        if not options['delete_superusers']:
            keep_filter |= Q(is_superuser=True)
        keep_ids = list(User.objects.filter(keep_filter).values_list('pk', flat=True).distinct())

        # What gets erased: every model in this app, so nothing is missed
        targets = []
        for model in app_config.get_models():
            if model is Customer:
                continue
            targets.append((model.__name__, model._default_manager.all()))
        targets += [
            ('Customer (non-admin)', Customer.objects.exclude(user_id__in=keep_ids)),
            ('User (non-admin)', User.objects.exclude(pk__in=keep_ids)),
            ('Admin log entries', LogEntry.objects.all()),
            ('Sessions', Session.objects.all()),
        ]

        # Work out which image files would go, and which are protected
        to_delete, protected = {}, set()
        if options['delete_images']:
            # Files still used by records that survive are always kept
            surviving = set()
            for model in app_config.get_models():
                for field in model._meta.fields:
                    if isinstance(field, FileField):
                        base = model._default_manager.all()
                        if model is Customer:
                            base = base.filter(user_id__in=keep_ids)
                        else:
                            base = base.none()
                        surviving.update(n for n in base.values_list(field.name, flat=True) if n)

            for label, queryset in targets:
                for field in queryset.model._meta.fields:
                    if not isinstance(field, FileField):
                        continue
                    default = field.default if isinstance(field.default, str) else ''
                    for name in queryset.values_list(field.name, flat=True):
                        if not name:
                            continue
                        if is_protected(name) or name == default or name in surviving:
                            protected.add(name)
                        else:
                            to_delete[name] = field.storage

        self.stdout.write('\nUsers that will be KEPT:')
        for user in User.objects.filter(pk__in=keep_ids):
            self.stdout.write(f'  - {user.get_username()}')

        self.stdout.write('\nRecords that will be ERASED:')
        for label, queryset in targets:
            self.stdout.write(f'  {label}: {queryset.count()}')

        if options['delete_images']:
            self.stdout.write(f'\nCloudinary images to delete: {len(to_delete)}')
            self.stdout.write(f'Cloudinary images protected: {len(protected)}')
            for name in sorted(protected):
                self.stdout.write(f'  protected: {name}')

        if not options['confirm']:
            self.stdout.write(self.style.WARNING('\nPreview only. Nothing was deleted. Add --confirm to erase.'))
            return

        database = transaction.get_connection().settings_dict
        self.stdout.write(f"\nDatabase: {database.get('NAME')} on {database.get('HOST') or 'this machine'}")
        if input('This cannot be undone. Type DELETE to continue: ').strip() != 'DELETE':
            self.stdout.write('Cancelled. Nothing was deleted.')
            return

        # All or nothing
        with transaction.atomic():
            for label, queryset in targets:
                queryset.delete()

        # Only touch Cloudinary after the database delete has succeeded
        failed = 0
        for name, storage in to_delete.items():
            try:
                storage.delete(name)
            except Exception as error:
                failed += 1
                self.stderr.write(f'Could not delete image {name}: {error}')
        if to_delete:
            self.stdout.write(f'Images removed: {len(to_delete) - failed}, failed: {failed}')

        self.stdout.write(self.style.SUCCESS('\nDone. Admins and groups were kept; everything else was erased.'))