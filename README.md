# cloak-extract

List every image embedded in a **cloaked Facebook-ad landing page**.

These pages serve a clean "wellness blog" article to desktop visitors and
an image-heavy page (often containing infringing content from MetArt,
FemJoy, Blogger image sets, etc.) to mobile users arriving from Facebook.

The cloaking trigger is a query parameter (commonly `?cs=vg04`), an iOS
mobile User-Agent, and a `facebook.com` referer. This tool sends that
combination and prints every `<img>` URL it finds, grouped by host.

## Install

Requires Python 3.9+.

The launcher (`cloak-extract.bat` on Windows, `cloak-extract` on
Linux/macOS) auto-installs dependencies on first run. Or do it manually:

```sh
pip install -r requirements.txt
```

Optional: add this folder to your `PATH` so you can invoke `cloak-extract`
from anywhere.

## Usage

### Single page

```sh
# Default: download Blogger-hosted images to ./downloads/<host>/<url-slug>/
cloak-extract https://example.com/some-post/

# Don't download, just list URLs
cloak-extract https://example.com/some-post/ --skip-download

# Include all image hosts (not just Blogger)
cloak-extract https://example.com/some-post/ --all-hosts

# Custom host filter (substring match, repeatable)
cloak-extract https://example.com/some-post/ --host blogger.googleusercontent.com

# Exclude a host (e.g. skip the site's own wp-content uploads)
cloak-extract https://example.com/some-post/ --all-hosts --exclude-host wp-content

# Save URLs to a text file (in addition to downloading)
cloak-extract https://example.com/some-post/ -o urls.txt

# Detailed CSV (parses Blogger GUID/size/filename when applicable)
cloak-extract https://example.com/some-post/ --csv out.csv

# Custom output folder + parallel workers
cloak-extract https://example.com/some-post/ --out-dir ./evidence --workers 12

# Or relocate the downloads root (keeps the <host>/<slug>/ layout)
cloak-extract https://example.com/some-post/ --downloads-dir D:\archive
```

### Whole site (sitemap walk)

```sh
# Discover sitemap, walk every cloaked-style post, download into per-page folders
cloak-extract https://example.com --site
# -> creates ./downloads/example.com/<slug-1>/, ./downloads/example.com/<slug-2>/, ... + _site_summary.csv

# Reuse a working article's query parameters for every sitemap page
cloak-extract "https://example.com/some-post/?cs=vg09&fbclid=example#google_vignette" --site

# Just list the discovered URLs (no fetch / download)
cloak-extract https://example.com --site --list-urls

# Process all sitemap URLs (don't filter to person-name slugs)
cloak-extract https://example.com --site --all-pages

# Limit and regex-filter
cloak-extract https://example.com --site --limit 10
cloak-extract https://example.com --site --filter "whitman|carter"

# Custom parent folder
cloak-extract https://example.com --site --out-dir ./evidence

# Download every sitemap page from thesuntrapp.com into Glimr's galleries folder
cloak-extract https://thesuntrapp.com --site --all-pages --out-dir "E:\GitHub\glimr\public\galleries"
```

By default `--site` only processes pages whose slug starts with what looks
like a person's name (e.g. `clara-whitman-...`, `coralie-finns-...`),
because cloaked posts on these sites always follow that pattern. Pass
`--all-pages` to process every URL in the sitemap.

In site mode, you can supply a full article URL or a site root with query
parameters. Sitemap discovery uses only the site's root; the article path
and fragment are ignored. Supplied query parameters are applied to every
discovered page, overriding matching sitemap parameters while retaining
other parameters. Missing `cs` and `fbclid` values still get the normal
defaults unless `--no-auto-params` is set; that flag does not remove
parameters you supplied. `--list-urls` includes the supplied parameters.
Single-page mode still fetches the supplied article only.

Pages whose output folder already exists (and contains files) are
**skipped automatically**, so re-running on a site is cheap — only new
posts are fetched. Pass `--overwrite` to force re-download of everything.

### Other options

```sh
# JSON output (single page)
cloak-extract https://example.com/post/ --json --skip-download

# Just per-host counts
cloak-extract https://example.com/post/ --summary --skip-download

# Also print URLs while downloading
cloak-extract https://example.com/post/ --print-urls

# Don't auto-add cs=vg04&fbclid=...
cloak-extract https://example.com/post/ --no-auto-params

# Quiet (suppress progress on stderr)
cloak-extract https://example.com/post/ -q
```

### Config file defaults

Save a `cloak-extract.json` file in your current working folder, or beside
`cloak_extract.py` to share defaults when invoking the launcher from anywhere:

```json
{
  "site": true,
  "all-pages": true,
  "limit": 5,
  "skip-existing": true,
  "out-dir": "E:\\images",
  "workers": 12
}
```

Then you only need the URL:

```sh
cloak-extract https://example.com
```

The current folder is checked first, followed by the script folder. Only the
first file found is used; files are not merged. If neither exists, the normal
CLI defaults apply. Relative paths (including `out-dir`) remain relative to
the current working folder, just as on the command line.

Keys use the long option names without `--`, including hyphens. All existing
extraction/download options are supported: use JSON booleans for flags,
integers for `limit` and `workers`, strings for other values, and arrays of
strings for `host` and `exclude-host`. The URL must still be supplied on the
command line; `url`, `config`, `no-config`, `help` and `version` are not config
keys. Unknown keys, incorrect types, unreadable files and invalid JSON cause
an error rather than silently using different defaults.

Explicit command-line values override config values. Repeated `--host` or
`--exclude-host` options replace the configured list. Boolean flags can be
turned off with their `--no-` counterpart (for example `--no-site`,
`--no-all-pages`, or `--no-skip-download`). Use `--auto-params` to override
`"no-auto-params": true`.

```sh
# Override selected defaults
cloak-extract https://example.com --out-dir ./other --workers 4

# Use a specific config instead (error if missing)
cloak-extract https://example.com --config my-defaults.json

# Ignore config entirely
cloak-extract https://example.com/post/ --no-config
```

### One authenticated The Life Erotic gallery

Sign in to the site in your browser and copy the `Cookie` request header from
an authenticated request to `www.thelifeerotic.com`. Put it in the ignored
`.env` file in the current folder, without sharing it:

```text
COOKIE='paste-the-cookie-header-here'
```

Then download one gallery's high-resolution ZIP. If your config enables site
mode, `--no-site` overrides it:

```sh
cloak-extract "https://www.thelifeerotic.com/model/example/gallery/20260101/EXAMPLE" --authenticate --no-site
```

For authenticated site mode, omit `--no-site` when site mode is configured,
or pass `--site`. Only gallery URLs from the sitemap are processed:

```sh
cloak-extract https://www.thelifeerotic.com --authenticate --site --limit 5
```

In this mode, `limit` counts newly downloaded galleries, not skipped ones;
`0` means unlimited. Configure `"limit": 5` and `"skip-existing": true`
in `cloak-extract.json`, or override them with `--limit`, `--skip-existing`
or `--no-skip-existing`. The limit also applies to ordinary site runs.
`--overwrite` re-downloads existing galleries. Site-mode folders use
`<model>_<gallery>` to distinguish galleries with the same name. If two
different galleries still map to the same folder, processing stops with an
error instead of overwriting or incorrectly skipping either gallery.

The gallery must appear in the site's sitemap and your session must be
authorized to download it. Images are extracted to
`downloads/www.thelifeerotic.com/<gallery>/`, or to `<out-dir>/<gallery>/`
when `--out-dir` is set, in single-gallery mode. The ZIP is removed after
successful extraction and retained if extraction fails. If the site is still
preparing the ZIP, retry later. Expired sessions must be refreshed in the
browser. The cookie is sent only to the site, not to the ZIP download host.

> **Windows tip:** always wrap URLs in double quotes — `&` in cmd.exe is a
> command separator and will break unquoted URLs.

## How it works

1. Adds `?cs=vg04&fbclid=IwY2xjaw` to the URL if those params are missing.
2. Sends the request with iOS Safari mobile User-Agent + `Referer:
   https://l.facebook.com/` + `sec-ch-ua-mobile: ?1`.
3. Parses the response HTML for `<img src=>`, `<img srcset=>`,
   `<source srcset=>`, plus any bare `https://...image-extension` URLs.
4. Deduplicates, groups by host, and prints them.

Progress and host counts go to **stderr**; image URLs go to **stdout**, so
you can pipe:

```sh
cloak-extract URL > urls.txt
cloak-extract URL | wc -l
cloak-extract URL | grep blogger
```

## Notes

- Sends one request only — does not follow links, does not crawl.
- Does not download image bytes — metadata only.
- Some servers IP-throttle aggressive use; throttle yourself if scripting
  many calls.
- `--no-auto-params` if you want to test whether the cloaking is actually
  param-triggered on a given site.

## Exit codes

- `0` — success
- `1` — HTTP request failed
- `2` — invalid arguments/config, or missing dependency

## License

For use in DMCA / abuse-reporting workflows.
