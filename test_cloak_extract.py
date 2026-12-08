import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlparse

import cloak_extract


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = self.root / "working"
        self.script = self.root / "tool"
        self.cwd.mkdir()
        self.script.mkdir()
        old_cwd = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old_cwd)
        script_patch = patch.object(cloak_extract, "__file__", str(self.script / "cloak_extract.py"))
        script_patch.start()
        self.addCleanup(script_patch.stop)

    def write_config(self, folder, values):
        path = folder / "cloak-extract.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        return path

    def parse(self, *flags):
        return cloak_extract.parse_args(["https://example.com", *flags])

    def assert_config_error(self, text):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
            self.parse()
        self.assertEqual(error.exception.code, 2)
        self.assertIn(text, stderr.getvalue())

    def test_missing_config_preserves_defaults(self):
        args = self.parse()
        self.assertFalse(args.site)
        self.assertFalse(args.all_pages)
        self.assertFalse(args.no_auto_params)
        self.assertIsNone(args.out_dir)
        self.assertEqual(args.workers, 8)
        self.assertEqual(args.limit, 0)
        self.assertEqual(args.host, [])
        self.assertEqual(args.exclude_host, [])

    def test_url_only_call_uses_configured_site_options(self):
        self.write_config(self.cwd, {"site": True, "all-pages": True, "out-dir": "images"})
        with patch.object(cloak_extract, "run_site", return_value=0) as run:
            self.assertEqual(cloak_extract.main(["https://example.com"]), 0)
        args = run.call_args.args[0]
        self.assertEqual(args.url, "https://example.com")
        self.assertTrue(args.all_pages)
        self.assertEqual(args.out_dir, "images")

    def test_gallery_mode_can_override_configured_site_mode(self):
        self.write_config(self.cwd, {"site": True, "all-pages": True, "out-dir": "images"})
        with patch("gallery_extract.run_gallery", return_value=0) as run:
            self.assertEqual(cloak_extract.main([
                "https://example.com/gallery", "--authenticate", "--no-site",
            ]), 0)
        self.assertEqual(run.call_args.args[:3], ("https://example.com/gallery", "images", False))

    def test_authentication_config(self):
        self.write_config(self.cwd, {"authenticate": True})
        self.assertTrue(self.parse().gallery)
        self.assertFalse(self.parse("--no-authenticate").gallery)
        self.write_config(self.cwd, {"gallery": True})
        self.assert_config_error("Unknown config option")

    def test_limit_and_skip_existing_config_can_be_overridden(self):
        self.write_config(self.cwd, {"limit": 5, "skip-existing": True})
        args = self.parse()
        self.assertEqual(args.limit, 5)
        self.assertTrue(args.skip_existing)
        args = self.parse("--limit", "2", "--no-skip-existing")
        self.assertEqual(args.limit, 2)
        self.assertFalse(args.skip_existing)
        self.write_config(self.cwd, {"skip-existing": False})
        self.assertTrue(self.parse("--skip-existing").skip_existing)

    def test_script_fallback_and_current_folder_precedence(self):
        self.write_config(self.script, {"site": True, "workers": 3})
        self.assertTrue(self.parse().site)
        self.assertEqual(self.parse().workers, 3)
        self.write_config(self.cwd, {"workers": 5})
        args = self.parse()
        self.assertFalse(args.site)
        self.assertEqual(args.workers, 5)

    def test_cli_overrides_scalars_booleans_and_lists(self):
        self.write_config(self.cwd, {
            "site": True, "all-pages": True, "no-auto-params": True,
            "out-dir": "configured", "workers": 3, "filter": "configured",
            "host": ["configured"], "exclude-host": ["configured"],
            "out": "configured.txt", "quiet": True,
        })
        args = self.parse(
            "--no-site", "--no-all-pages", "--auto-params", "--out-dir", "cli",
            "--workers", "12", "--filter", "cli", "--host", "one", "--host", "two",
            "--exclude-host", "cli", "-o", "cli.txt", "--no-quiet",
        )
        self.assertFalse(args.site)
        self.assertFalse(args.all_pages)
        self.assertFalse(args.no_auto_params)
        self.assertFalse(args.quiet)
        self.assertEqual(args.out_dir, "cli")
        self.assertEqual(args.workers, 12)
        self.assertEqual(args.url_filter, "cli")
        self.assertEqual(args.host, ["one", "two"])
        self.assertEqual(args.exclude_host, ["cli"])
        self.assertEqual(args.out, "cli.txt")

    def test_explicit_config_and_opt_out(self):
        self.write_config(self.cwd, {"site": True})
        selected = self.write_config(self.root, {"workers": 2})
        args = self.parse("--config", str(selected))
        self.assertFalse(args.site)
        self.assertEqual(args.workers, 2)
        (self.cwd / "cloak-extract.json").write_text("invalid", encoding="utf-8")
        self.assertFalse(self.parse("--no-config").site)

    def test_missing_explicit_config_is_an_error(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
            self.parse("--config", "missing.json")
        self.assertEqual(error.exception.code, 2)
        self.assertIn("Cannot read config", stderr.getvalue())

    def test_invalid_config_fails_before_running(self):
        cases = [
            ("{", "Cannot read config"),
            ("[]", "must contain a JSON object"),
            ("null", "must contain a JSON object"),
            ('{"all_pages": true}', "Unknown config option"),
            ('{"url": "https://other.example"}', "Unknown config option"),
            ('{"site": "true"}', "must be bool"),
            ('{"workers": true}', "must be int"),
            ('{"workers": 1.5}', "must be int"),
            ('{"out-dir": null}', "must be str"),
            ('{"host": "example.com"}', "must be array of strings"),
            ('{"exclude-host": [1]}', "must be array of strings"),
        ]
        for content, error in cases:
            with self.subTest(content=content):
                (self.cwd / "cloak-extract.json").write_text(content, encoding="utf-8")
                self.assert_config_error(error)

    def test_unreadable_config_does_not_fall_back(self):
        (self.cwd / "cloak-extract.json").mkdir()
        self.write_config(self.script, {"site": True})
        self.assert_config_error("Cannot read config")

    def test_help_and_version_do_not_depend_on_valid_config(self):
        (self.cwd / "cloak-extract.json").write_text("invalid", encoding="utf-8")
        for flag in ("--help", "--version"):
            with self.subTest(flag=flag), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    cloak_extract.parse_args([flag])
                self.assertEqual(error.exception.code, 0)

    def test_utf8_bom_is_supported(self):
        (self.cwd / "cloak-extract.json").write_text('{"site": true}', encoding="utf-8-sig")
        self.assertTrue(self.parse().site)


class SiteQueryTests(unittest.TestCase):
    def test_supplied_parameters_reach_every_page_request(self):
        pages = [
            "http://example.com/first-post/?cs=old&keep=yes",
            "https://example.com/second-post/",
        ]
        cases = [
            ("https://example.com/article/?cs=vg09&fbclid=custom#google_vignette",
             [], [("cs", "vg09"), ("fbclid", "custom")]),
            ("https://example.com/article/?cs=vg09",
             [], [("cs", "vg09"), ("fbclid", "IwY2xjaw")]),
            ("https://example.com/?cs=vg09&tag=a&tag=b&empty=",
             ["--no-auto-params"],
             [("cs", "vg09"), ("tag", "a"), ("tag", "b"), ("empty", "")]),
            ("example.com/article/", [], [("cs", "vg04"), ("fbclid", "IwY2xjaw")]),
        ]
        for supplied, flags, expected in cases:
            with self.subTest(supplied=supplied), tempfile.TemporaryDirectory() as dest:
                response = Mock(status_code=200, text=(
                    '<img src="https://blogger.googleusercontent.com/test.jpg">'
                ), headers={})
                with patch.object(cloak_extract, "discover_sitemap_urls",
                                  return_value=pages) as discover, \
                        patch.object(cloak_extract, "fetch", return_value=response) as fetch, \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    result = cloak_extract.main([
                        supplied, "--no-config", "--site", "--all-pages",
                        "--skip-download", "--out-dir", dest, *flags,
                    ])
                self.assertEqual(result, 0)
                self.assertEqual(discover.call_args.args[0], "https://example.com/")
                self.assertEqual(fetch.call_count, 2)
                for index, call in enumerate(fetch.call_args_list):
                    parsed = urlparse(call.args[0])
                    self.assertEqual(parsed.path, urlparse(pages[index]).path)
                    self.assertEqual(parsed.fragment, "")
                    params = parse_qsl(parsed.query, keep_blank_values=True)
                    for pair in expected:
                        if pair[0] == "cs" and index == 0 and "?" not in supplied:
                            self.assertIn(("cs", "old"), params)
                        else:
                            self.assertIn(pair, params)
                    if index == 0:
                        self.assertIn(("keep", "yes"), params)
                    if "cs=vg09" in supplied:
                        self.assertNotIn(("cs", "old"), params)
                summary = (Path(dest) / "_site_summary.csv").read_text()
                self.assertIn(",True,1,", summary)

    def test_list_urls_includes_supplied_parameters(self):
        stdout = io.StringIO()
        with patch.object(cloak_extract, "discover_sitemap_urls", return_value=[
            "https://example.com/first-post/?cs=old&keep=yes",
        ]), patch.object(cloak_extract, "fetch") as fetch, \
                contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(io.StringIO()):
            result = cloak_extract.main([
                "https://example.com/article/?cs=vg09#ignored",
                "--no-config", "--site", "--all-pages", "--list-urls",
            ])
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue().strip(),
                         "https://example.com/first-post/?keep=yes&cs=vg09")
        fetch.assert_not_called()

    def test_single_page_retains_article_and_supplied_parameters(self):
        response = Mock(status_code=200, text="", headers={})
        with patch.object(cloak_extract, "fetch", return_value=response) as fetch, \
                contextlib.redirect_stderr(io.StringIO()):
            result = cloak_extract.main([
                "https://example.com/article/?cs=vg09&fbclid=custom",
                "--no-config", "--skip-download",
            ])
        self.assertEqual(result, 0)
        fetch.assert_called_once_with(
            "https://example.com/article/?cs=vg09&fbclid=custom")


if __name__ == "__main__":
    unittest.main()
