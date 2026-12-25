import tempfile
from io import BytesIO
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from user.models import ForumUser
from .models import UploadedImage


def encode(image, format, **params):
    out = BytesIO()
    image.save(out, format, **params)
    return out.getvalue()


class UploadImageTests(TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings_ = override_settings(STORAGES={
            **settings.STORAGES, 'default': {
                'BACKEND': 'django.core.files.storage.FileSystemStorage',
                'OPTIONS': {'location': folder.name}}})
        settings_.enable()
        self.addCleanup(settings_.disable)
        self.alice = ForumUser.objects.create_user(
            'alice', 'alice@example.org', 'pw')
        self.client.force_login(self.alice)

    def upload(self, content):
        return self.client.post(
            reverse('forum:upload_image'),
            {'image': SimpleUploadedFile('image.png', content, 'image/png')})

    def stored(self, content):
        response = self.upload(content)
        self.assertEqual(response.status_code, 200, response.content)
        image = UploadedImage.objects.latest('pk')
        self.assertEqual(response.json()['url'],
                         'http://testserver' + image.file.url)
        return image.file

    def assertRefused(self, content, error, status=400):
        response = self.upload(content)
        self.assertEqual(response.status_code, status)
        self.assertIn(error, response.json()['error'])
        self.assertFalse(UploadedImage.objects.exists())

    def test_anonymous_visitor_is_refused(self):
        self.client.logout()
        self.assertEqual(self.upload(b'').status_code, 302)

    def test_screenshot_is_shrunk_to_webp(self):
        file = self.stored(encode(Image.new('RGB', (3840, 2160)), 'PNG'))
        self.assertRegex(file.name, r'^upload/\d{4}/\d\d/[\w-]{36}\.webp$')
        with Image.open(file) as image:
            self.assertEqual((image.format, image.size),
                             ('WEBP', (1920, 1080)))

    def test_small_transparent_image_keeps_size_and_transparency(self):
        image = Image.new('RGBA', (40, 20), (255, 0, 0, 0))
        for name, content in (
                ('rgba', encode(image, 'PNG')),
                ('palette', encode(image.convert('P'), 'PNG',
                                   transparency=0))):
            with self.subTest(name), Image.open(self.stored(content)) as im:
                self.assertEqual((im.mode, im.size), ('RGBA', (40, 20)))

    def test_photo_is_turned_upright_and_loses_its_metadata(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # Orientation: rotated by 90 degrees
        exif[0x010F] = 'Camera maker'
        with Image.open(self.stored(encode(
                Image.new('RGB', (4000, 3000)), 'JPEG', exif=exif))) as image:
            self.assertEqual(image.size, (1440, 1920))
            self.assertFalse(image.getexif())

    def test_cmyk_photo(self):
        self.stored(encode(Image.new('CMYK', (10, 10)), 'JPEG'))

    def test_animation_is_kept(self):
        frames = [Image.new('RGB', (10, 10), color)
                  for color in ('red', 'blue')]
        content = encode(frames[0], 'GIF', save_all=True,
                         append_images=frames[1:])
        file = self.stored(content)
        self.assertTrue(file.name.endswith('.gif'))
        self.assertEqual(file.read(), content)
        UploadedImage.objects.all().delete()
        with mock.patch('forum.images.MAX_ANIMATED_SIZE', 10):
            self.assertRefused(content, 'animée')

    def test_bad_files_are_refused(self):
        png = encode(Image.effect_noise((50, 50), 50), 'PNG')
        self.assertRefused(b'<svg onload="alert(1)"/>', 'invalide')
        self.assertRefused(png[:len(png) // 2], 'invalide')
        self.assertRefused(
            encode(Image.new('RGB', (10, 10)), 'BMP'), 'invalide')
        with mock.patch('forum.images.MAX_UPLOAD_SIZE', 100):
            self.assertRefused(png, 'volumineuse')
        with mock.patch('forum.images.MAX_PIXELS', 100):
            self.assertRefused(png, 'grande')
        self.assertEqual(self.client.post(
            reverse('forum:upload_image')).status_code, 400)

    def test_daily_limit(self):
        png = encode(Image.new('RGB', (10, 10)), 'PNG')
        with mock.patch('forum.views.DAILY_IMAGES', 1):
            self.stored(png)
            self.assertEqual(self.upload(png).status_code, 429)
            image = UploadedImage.objects.get()
            image.created = image.created.replace(year=2020)
            image.save()
            self.stored(png)
