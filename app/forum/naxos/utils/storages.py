from django.conf import settings
from storages.backends.s3boto3 import S3Boto3Storage

UPLOAD_FOLDER = "upload/"  # see forum.models.UploadedImage


class StaticStorage(S3Boto3Storage):
    location = settings.STATICFILES_LOCATION

class MediaStorage(S3Boto3Storage):
    location = settings.MEDIAFILES_LOCATION

    def get_object_parameters(self, name):
        params = super().get_object_parameters(name)
        # Pasted images never change: let browsers keep them, S3 bills traffic
        if name.startswith(self.location + "/" + UPLOAD_FOLDER):
            params["CacheControl"] = "public, max-age=31536000, immutable"
        return params


class BackupStorage(S3Boto3Storage):
    """Private. Not in db-backup/, where files expire after 3 days."""
    location = "member-backup"
    default_acl = "private"  # AWS_DEFAULT_ACL is public-read
    file_overwrite = False
