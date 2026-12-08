"""Download one authorized gallery using an existing browser session."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from urllib.parse import urljoin, urlsplit
import xml.etree.ElementTree as ET
import zipfile

import requests
from dotenv import dotenv_values


SITE = "https://www.thelifeerotic.com"
HOST = "www.thelifeerotic.com"
GALLERY_PATH = re.compile(r"/model/[a-zA-Z0-9_-]+/gallery/(\d{8})/([a-zA-Z0-9_-]+)/?")
UUID = re.compile(r"[A-Za-z0-9-]+")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class GalleryError(Exception):
    pass


def parse_gallery_url(url: str) -> tuple[str, str, str]:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc.lower() != HOST
            or parsed.query or parsed.fragment):
        raise GalleryError("Use an HTTPS The Life Erotic gallery URL without query parameters.")
    match = GALLERY_PATH.fullmatch(parsed.path)
    if not match:
        raise GalleryError("Expected /model/<model>/gallery/<date>/<gallery>.")
    return parsed.path.rstrip("/"), match.group(1), match.group(2)


def _request(session, url, *, cookie=None, params=None, stream=False):
    headers = {"Accept": "application/json" if params else "*/*"}
    if cookie:
        headers["Cookie"] = cookie
    try:
        return session.get(url, params=params, headers=headers, timeout=60,
                           allow_redirects=False, stream=stream)
    except requests.RequestException as error:
        raise GalleryError(f"Network request failed ({type(error).__name__}).") from error


def _json(response, label):
    if response.status_code != 200:
        raise GalleryError(f"{label} failed (HTTP {response.status_code}).")
    try:
        value = response.json()
    except ValueError as error:
        raise GalleryError(f"{label} did not return JSON.") from error
    if not isinstance(value, dict):
        raise GalleryError(f"{label} returned an unexpected response.")
    return value


def _download_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise GalleryError("The site returned an invalid ZIP URL.")
    hostname = parsed.hostname.lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise GalleryError("The site returned an invalid ZIP host.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return url
    if not address.is_global:
        raise GalleryError("The site returned an invalid ZIP host.")
    return url


def _save_zip(session, url, destination: Path, overwrite: bool):
    if destination.exists() and not overwrite:
        raise GalleryError(f"Destination already exists: {destination}. Use --overwrite to replace it.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        current = _download_url(url)
        for _ in range(6):
            with _request(session, current, stream=True) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        raise GalleryError("ZIP redirect did not include a destination.")
                    current = _download_url(urljoin(current, location))
                    continue
                if response.status_code != 200:
                    raise GalleryError(f"ZIP download failed (HTTP {response.status_code}).")
                with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".part",
                                                 delete=False) as output:
                    temporary = Path(output.name)
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            output.write(chunk)
                break
        else:
            raise GalleryError("ZIP download exceeded the redirect limit.")
        if not zipfile.is_zipfile(temporary):
            raise GalleryError("The download is not a valid ZIP archive.")
        if destination.exists() and not overwrite:
            raise GalleryError(f"Destination already exists: {destination}. Use --overwrite to replace it.")
        os.replace(temporary, destination)
        temporary = None
    except (OSError, requests.RequestException) as error:
        raise GalleryError(f"Could not save ZIP ({type(error).__name__}).") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def extract_images(archive_path: Path, overwrite: bool) -> int:
    directory = archive_path.parent
    with zipfile.ZipFile(archive_path) as archive:
        images = [entry for entry in archive.infolist()
                  if not entry.is_dir() and Path(entry.filename).suffix.lower() in IMAGE_EXTENSIONS]
        if not images:
            raise GalleryError("The ZIP does not contain images.")
        destinations = []
        seen = set()
        for entry in images:
            name = entry.filename
            if (not name or name in (".", "..") or INVALID_FILENAME.search(name)
                    or name.rstrip(" .") != name or stat.S_ISLNK(entry.external_attr >> 16)):
                raise GalleryError("The ZIP contains an unsafe image filename.")
            key = name.casefold()
            if key in seen:
                raise GalleryError("The ZIP contains duplicate image filenames.")
            seen.add(key)
            target = directory / name
            if target.exists() and not overwrite:
                raise GalleryError(f"Image already exists: {target}. Use --overwrite to replace it.")
            destinations.append((entry, target))
        for entry, target in destinations:
            temporary = None
            try:
                with archive.open(entry) as source:
                    if overwrite:
                        with tempfile.NamedTemporaryFile(dir=directory, suffix=".part",
                                                         delete=False) as output:
                            temporary = Path(output.name)
                            shutil.copyfileobj(source, output)
                        os.replace(temporary, target)
                        temporary = None
                    else:
                        created = False
                        completed = False
                        try:
                            with target.open("xb") as output:
                                created = True
                                shutil.copyfileobj(source, output)
                            completed = True
                        finally:
                            if created and not completed:
                                target.unlink(missing_ok=True)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        return len(images)


def sitemap_gallery_urls(session) -> list[str]:
    sitemap = _request(session, SITE + "/sitemap.xml")
    if sitemap.status_code != 200:
        raise GalleryError(f"Sitemap failed (HTTP {sitemap.status_code}).")
    try:
        root = ET.fromstring(sitemap.content)
    except ET.ParseError as error:
        raise GalleryError("Sitemap is not valid XML.") from error
    urls = set()
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "loc" or not element.text:
            continue
        url = element.text.strip()
        try:
            path, _, _ = parse_gallery_url(url)
        except GalleryError:
            continue
        urls.add(SITE + path)
    return sorted(urls)


def download_gallery(url: str, out_dir: str | None, overwrite: bool, info, *,
                     sitemap_urls: set[str] | None = None,
                     folder_name: str | None = None) -> Path:
    path, date, name = parse_gallery_url(url)
    values = dotenv_values(".env")
    cookie = values.get("COOKIE") or os.environ.get("COOKIE")
    if not cookie or "\r" in cookie or "\n" in cookie:
        raise GalleryError("Set COOKIE in .env to the site's browser Cookie header.")
    parent = Path(out_dir) if out_dir else Path("downloads") / HOST
    destination = parent / (folder_name or name) / f"{name}.zip"
    if destination.parent.is_dir() and any(destination.parent.iterdir()) and not overwrite:
        raise GalleryError(f"Gallery directory already contains files: {destination.parent}. Use --overwrite to replace them.")

    with requests.Session() as session:
        if sitemap_urls is None:
            sitemap_urls = set(sitemap_gallery_urls(session))
        if SITE + path not in sitemap_urls:
            raise GalleryError("The requested gallery was not found in the sitemap.")

        gallery = _json(_request(session, SITE + "/api/gallery", cookie=cookie,
                                 params={"date": date, "name": name, "page": 1,
                                         "mediaFirst": 1}), "Gallery request")
        identifier = gallery.get("UUID")
        if not isinstance(identifier, str) or not UUID.fullmatch(identifier):
            raise GalleryError("Gallery response is missing a valid identifier.")
        if gallery.get("hasPermissions") is not True:
            raise GalleryError("The session is not authorized for this gallery.")
        if gallery.get("downloadsDisabled") is not False:
            raise GalleryError("Downloads are disabled or unavailable for this gallery.")
        files = gallery.get("files")
        sizes = files.get("sizes") if isinstance(files, dict) else None
        zips = sizes.get("zips") if isinstance(sizes, dict) else None
        if not isinstance(zips, list) or not any(
                isinstance(item, dict) and item.get("quality") == "high" for item in zips):
            raise GalleryError("A high-resolution ZIP is not available for this gallery.")

        permissions = _json(_request(session, SITE + "/api/gallery-permissions",
                                     cookie=cookie,
                                     params={"token": "", "galleryUUID": identifier}),
                            "Gallery permission request")
        counts = permissions.get("downloadCounts")
        if not isinstance(counts, dict) or counts.get("allowedToDownload") is not True:
            raise GalleryError("The session is not permitted to download this gallery.")

        response = _request(session, SITE + f"/api/download-media/{identifier}/photos/high",
                            cookie=cookie, params={"background": "true"})
        if response.status_code == 202:
            raise GalleryError("The site is preparing the ZIP; try again when it is ready.")
        result = _json(response, "ZIP preparation")
        zip_url = result.get("url")
        if not isinstance(zip_url, str):
            raise GalleryError("The site did not return a ZIP URL.")

        info("[*] Downloading the high-resolution gallery ZIP.")
        with requests.Session() as download_session:
            _save_zip(download_session, zip_url, destination, overwrite)
        count = extract_images(destination, overwrite)
        destination.unlink()
        info(f"[+] Extracted {count} image(s).")
        return destination.parent


def run_gallery(url: str, out_dir: str | None, overwrite: bool, info) -> int:
    try:
        destination = download_gallery(url, out_dir, overwrite, info)
    except (GalleryError, OSError, zipfile.BadZipFile) as error:
        sys.stderr.write(f"[!] {error}\n")
        return 1
    info(f"[+] Saved gallery images: {destination}")
    return 0


def run_gallery_site(url: str, out_dir: str | None, overwrite: bool,
                     skip_existing: bool, limit: int, url_filter: str | None, info) -> int:
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc.lower() != HOST or parsed.query or parsed.fragment:
            raise GalleryError("Use an HTTPS The Life Erotic URL without query parameters.")
        try:
            pattern = re.compile(url_filter) if url_filter else None
        except re.error as error:
            raise GalleryError(f"Invalid gallery filter: {error}") from error
        with requests.Session() as session:
            urls = sitemap_gallery_urls(session)
        sitemap_urls = set(urls)
        folders = {}
        for gallery_url in urls:
            path, _, name = parse_gallery_url(gallery_url)
            model = path.split("/")[2]
            folder = f"{model}_{name}"
            folders.setdefault(folder.casefold(), []).append(gallery_url)
        parent = Path(out_dir) if out_dir else Path("downloads") / HOST
        downloaded = 0
        skipped = 0
        for gallery_url in urls:
            if pattern and not pattern.search(gallery_url):
                continue
            if limit > 0 and downloaded >= limit:
                break
            path, _, name = parse_gallery_url(gallery_url)
            folder = f"{path.split('/')[2]}_{name}"
            if len(folders[folder.casefold()]) > 1:
                raise GalleryError(f"Multiple galleries map to {folder}; cannot safely process them.")
            destination = parent / folder
            if skip_existing and not overwrite and destination.is_dir():
                entries = list(destination.iterdir())
                images = [entry for entry in entries
                          if entry.is_file() and entry.suffix.lower() in IMAGE_EXTENSIONS]
                incomplete = any(entry.suffix.lower() in {".zip", ".part"} for entry in entries)
                if images and not incomplete:
                    info(f"[*] Skipping already extracted gallery: {gallery_url}")
                    skipped += 1
                    continue
            info(f"[*] Processing gallery: {gallery_url}")
            result = download_gallery(gallery_url, out_dir, overwrite, info,
                                      sitemap_urls=sitemap_urls, folder_name=folder)
            info(f"[+] Saved gallery images: {result}")
            downloaded += 1
        if not downloaded and not skipped:
            raise GalleryError("No matching galleries were found in the sitemap.")
        info(f"[+] Galleries downloaded: {downloaded}; skipped: {skipped}.")
        return 0
    except (GalleryError, OSError, zipfile.BadZipFile) as error:
        sys.stderr.write(f"[!] {error}\n")
        return 1
