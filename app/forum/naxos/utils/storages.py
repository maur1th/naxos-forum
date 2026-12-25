from django.conf import settings
from storages.backends.s3boto3 import S3Boto3Storage


class StaticStorage(S3Boto3Storage):
    location = settings.STATICFILES_LOCATION

class MediaStorage(S3Boto3Storage):
    location = settings.MEDIAFILES_LOCATION


class BackupStorage(S3Boto3Storage):
    """Private, next to the database dumps (see the postgres role)."""
    location = "db-backup"
    default_acl = "private"  # AWS_DEFAULT_ACL is public-read
    file_overwrite = False
