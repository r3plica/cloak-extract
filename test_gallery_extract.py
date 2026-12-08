import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import cloak_extract
import gallery_extract


URL = "https://www.thelifeerotic.com/model/example/gallery/20261104/EXAMPLE_1"
SITEMAP = (
    b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    b"<url><loc>" + URL.encode() + b"</loc></url></urlset>"
)


def response(status=200, payload=None, content=b"", headers=None):
    result = Mock(status_code=status, content=content, headers=headers or {})
    result.json.return_value = payload
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    return result


def session(*responses):
    result = Mock()
    result.get.side_effect = responses
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    return result


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"COOKIE": "session=test-secret"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.dotenv = patch.object(gallery_extract, "dotenv_values", return_value={})
        self.dotenv.start()
        self.addCleanup(self.dotenv.stop)
        self.gallery = {
            "UUID": "ABC123", "hasPermissions": True, "downloadsDisabled": False,
            "files": {"sizes": {"zips": [{"quality": "high"}]}},
        }
        self.permissions = {"downloadCounts": {"allowedToDownload": True}}

    def make_archive(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("photo.jpg", b"fixture image")
        return archive.getvalue()

    def api_session(self, *, gallery=None, permissions=None, prepared=None):
        return session(
            response(content=SITEMAP),
            response(payload=self.gallery if gallery is None else gallery),
            response(payload=self.permissions if permissions is None else permissions),
            prepared or response(payload={"url": "https://cdn.example.test/gallery.zip?signature=secret"}),
        )

    def test_downloads_high_zip_without_sending_cookie_to_download_host(self):
        api = self.api_session()
        archive = response()
        archive.iter_content.return_value = [self.make_archive()]
        download = session(archive)
        with patch.object(gallery_extract.requests, "Session", side_effect=[api, download]):
            result = gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertEqual(result, self.root / "EXAMPLE_1")
        self.assertFalse((result / "EXAMPLE_1.zip").exists())
        self.assertEqual((result / "photo.jpg").read_bytes(), b"fixture image")
        calls = api.get.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertNotIn("Cookie", calls[0].kwargs["headers"])
        for call in calls[1:]:
            self.assertEqual(call.kwargs["headers"]["Cookie"], "session=test-secret")
            self.assertFalse(call.kwargs["allow_redirects"])
        self.assertTrue(calls[3].args[0].endswith("/photos/high"))
        self.assertNotIn("Cookie", download.get.call_args.kwargs["headers"])

    def test_refuses_unpermitted_gallery_and_disabled_downloads(self):
        cases = [
            ({**self.gallery, "hasPermissions": False}, self.permissions),
            ({**self.gallery, "downloadsDisabled": True}, self.permissions),
            (self.gallery, {"downloadCounts": {"allowedToDownload": False}}),
        ]
        for gallery, permissions in cases:
            with self.subTest(gallery=gallery, permissions=permissions):
                api = self.api_session(gallery=gallery, permissions=permissions)
                with patch.object(gallery_extract.requests, "Session", return_value=api):
                    with self.assertRaises(gallery_extract.GalleryError):
                        gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
                self.assertLessEqual(api.get.call_count, 3)

    def test_reports_preparing_without_attempting_download(self):
        api = self.api_session(prepared=response(status=202))
        with patch.object(gallery_extract.requests, "Session", return_value=api) as make_session:
            with self.assertRaisesRegex(gallery_extract.GalleryError, "preparing"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertEqual(make_session.call_count, 1)

    def test_rejects_bad_url_before_sending_cookie(self):
        for url in [
            "https://www.thelifeerotic.com.evil.test/model/example/gallery/20261104/EXAMPLE_1",
            URL + "?token=secret",
            "http://www.thelifeerotic.com/model/example/gallery/20261104/EXAMPLE_1",
        ]:
            with self.subTest(url=url), patch.object(gallery_extract.requests, "Session") as make_session:
                with self.assertRaises(gallery_extract.GalleryError):
                    gallery_extract.download_gallery(url, str(self.root), False, lambda _: None)
                make_session.assert_not_called()

    def test_sitemap_requires_correct_host(self):
        other = SITEMAP.replace(b"www.thelifeerotic.com", b"other.example.com")
        api = session(response(content=other))
        with patch.object(gallery_extract.requests, "Session", return_value=api):
            with self.assertRaisesRegex(gallery_extract.GalleryError, "sitemap"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertEqual(api.get.call_count, 1)

    def test_cli_uses_gallery_mode_and_rejects_configured_site_mode(self):
        with patch.object(gallery_extract, "run_gallery", return_value=0) as run:
            self.assertEqual(cloak_extract.main([URL, "--no-config", "--authenticate"]), 0)
            run.assert_called_once()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cloak_extract.main([URL, "--no-config", "--authenticate", "--site"]), 2)
            self.assertEqual(cloak_extract.main([URL, "--no-config", "--authenticate",
                                                 "--skip-download"]), 2)
            with self.assertRaises(SystemExit) as error:
                cloak_extract.main([URL, "--no-config", "--gallery"])
            self.assertEqual(error.exception.code, 2)

    def test_expired_session_is_an_error_without_leaking_cookie(self):
        api = session(response(content=SITEMAP), response(status=403))
        stderr = io.StringIO()
        with patch.object(gallery_extract.requests, "Session", return_value=api), \
                contextlib.redirect_stderr(stderr):
            self.assertEqual(gallery_extract.run_gallery(URL, str(self.root), False, lambda _: None), 1)
        self.assertIn("HTTP 403", stderr.getvalue())
        self.assertNotIn("test-secret", stderr.getvalue())

    def test_invalid_archive_is_not_saved(self):
        api = self.api_session()
        invalid = response()
        invalid.iter_content.return_value = [b"not a zip"]
        download = session(invalid)
        with patch.object(gallery_extract.requests, "Session", side_effect=[api, download]):
            with self.assertRaisesRegex(gallery_extract.GalleryError, "valid ZIP"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertFalse((self.root / "EXAMPLE_1" / "EXAMPLE_1.zip").exists())
        self.assertEqual(list((self.root / "EXAMPLE_1").glob("*.part")), [])

    def test_archive_is_retained_when_extraction_fails(self):
        api = self.api_session()
        archive = response()
        archive.iter_content.return_value = [self.make_archive()]
        download = session(archive)
        with patch.object(gallery_extract.requests, "Session", side_effect=[api, download]), \
                patch.object(gallery_extract, "extract_images",
                             side_effect=gallery_extract.GalleryError("extraction failed")):
            with self.assertRaisesRegex(gallery_extract.GalleryError, "extraction failed"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertTrue((self.root / "EXAMPLE_1" / "EXAMPLE_1.zip").exists())

    def test_existing_gallery_is_not_downloaded_again(self):
        gallery = self.root / "EXAMPLE_1"
        gallery.mkdir()
        (gallery / "photo.jpg").write_bytes(b"existing")
        with patch.object(gallery_extract.requests, "Session") as make_session:
            with self.assertRaisesRegex(gallery_extract.GalleryError, "already contains"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        make_session.assert_not_called()

    def test_private_redirect_is_rejected_without_forwarding_cookie(self):
        api = self.api_session()
        redirect = response(status=302, headers={"Location": "https://127.0.0.1/private"})
        download = session(redirect)
        with patch.object(gallery_extract.requests, "Session", side_effect=[api, download]):
            with self.assertRaisesRegex(gallery_extract.GalleryError, "invalid ZIP host"):
                gallery_extract.download_gallery(URL, str(self.root), False, lambda _: None)
        self.assertEqual(download.get.call_count, 1)
        self.assertNotIn("Cookie", download.get.call_args.kwargs["headers"])

    def test_extract_refuses_unsafe_or_existing_image_paths(self):
        archive = self.root / "gallery.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("../outside.jpg", b"fixture")
        with self.assertRaisesRegex(gallery_extract.GalleryError, "unsafe"):
            gallery_extract.extract_images(archive, False)
        self.assertFalse((self.root.parent / "outside.jpg").exists())

        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("photo.jpg", b"new")
        (self.root / "photo.jpg").write_bytes(b"existing")
        with self.assertRaisesRegex(gallery_extract.GalleryError, "already exists"):
            gallery_extract.extract_images(archive, False)
        self.assertEqual((self.root / "photo.jpg").read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
