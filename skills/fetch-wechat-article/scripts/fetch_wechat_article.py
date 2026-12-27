#!/usr/bin/env python3
"""Fetch and parse a public WeChat Official Account (mp.weixin.qq.com) article.

Returns structured JSON. If WeChat responds with its anti-bot verification page
("环境异常" / CAPTCHA), returns status="captcha_required" so the caller can fall
back to web_browser_agent for user verification.
"""

import argparse
import codecs
from datetime import datetime, timezone
import gzip
from html import unescape
from html.parser import HTMLParser
import http.client
import json
import re
import sys
import urllib.error
import urllib.request

DEFAULT_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)

CAPTCHA_MARKERS = (
    "当前环境异常",
    "完成验证后即可继续访问",
    "wappoc_appmsgcaptcha",
    "secitptpage/verify",
)


class _TextExtractor(HTMLParser):
    """Lightweight HTML-to-text extractor that avoids external dependencies."""

    def __init__(self):
        super().__init__()
        self._skip = 0
        self._parts = []
        self._links = []
        self._image_count = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attr_map = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "tr", "blockquote"):
            self._parts.append("\n")
        elif tag == "img":
            self._image_count += 1
        elif tag == "a":
            href = attr_map.get("href", "").strip()
            if href.startswith(("http://", "https://")) and href not in self._links:
                self._links.append(href)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1
        elif tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr"):
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip == 0:
            self._parts.append(data)

    def get_result(self):
        raw = unescape("".join(self._parts))
        lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in raw.splitlines()]
        cleaned = []
        blank = False
        for line in lines:
            if not line:
                if not blank:
                    cleaned.append("")
                blank = True
            else:
                cleaned.append(line)
                blank = False
        return "\n".join(cleaned).strip(), self._image_count, self._links


def _extract_regex(pattern, text):
    match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
    return unescape(match.group(1).strip()) if match else None


def _extract_div_inner(html, element_id):
    """Extract inner HTML of a div/section by id using balanced tag scanning."""
    marker = re.search(
        rf'<(?P<tag>div|section)\b[^>]*\bid=["\']{re.escape(element_id)}["\'][^>]*>',
        html,
        re.IGNORECASE,
    )
    if not marker:
        return None
    tag = marker.group("tag").lower()
    start = marker.end()
    pattern = re.compile(rf"<(/?){tag}\b[^>]*>", re.IGNORECASE)
    depth = 1
    for m in pattern.finditer(html, start):
        if m.group(1) == "/":
            depth -= 1
            if depth == 0:
                return html[start : m.start()]
        else:
            depth += 1
    return html[start:]


def _decode_js_string(value):
    if not value:
        return None
    value = value.replace("\\x26amp;", "&").replace("\\x26", "&").replace("\\/", "/")
    return unescape(value).strip()


def _parse_publish_time(html):
    ts = _extract_regex(r'\bvar\s+ct\s*=\s*["\'](\d{9,11})["\']', html)
    if not ts:
        ts = _extract_regex(r'\bcreate_time\s*[:=]\s*["\'](\d{9,11})["\']', html)
    if ts:
        try:
            dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
            return dt.isoformat()
        except ValueError:
            pass
    pub = _extract_regex(r'id=["\']publish_time["\'][^>]*>(.*?)</', html)
    return re.sub(r"<[^>]+>", "", pub).strip() if pub else None


def _resolve_charset(headers):
    """Normalize malformed WeChat Content-Type charsets (e.g. 'utf-8,text/html')."""
    raw_charset = headers.get_content_charset() or "utf-8"
    candidate = raw_charset.split(",")[0].strip()
    try:
        codecs.lookup(candidate)
        return candidate
    except LookupError:
        return "utf-8"


def fetch_html(url, timeout=20):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        try:
            raw = resp.read()
        except http.client.IncompleteRead as exc:
            raw = exc.partial
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        charset = _resolve_charset(resp.headers)
        return resp.geturl(), raw.decode(charset, errors="replace")


def parse_article(url, final_url, html):
    if any(marker in html for marker in CAPTCHA_MARKERS):
        return {
            "status": "captcha_required",
            "url": url,
            "final_url": final_url,
            "message": "WeChat returned an anti-bot verification page. Use web_browser_agent to open the URL and let the user complete human verification.",
        }

    title = (
        _decode_js_string(_extract_regex(r'\bvar\s+msg_title\s*=\s*["\'](.*?)["\']', html))
        or _extract_regex(r'<meta\s+property=["\']og:title["\']\s+content=["\'](.*?)["\']', html)
        or _extract_regex(r'<h1[^>]*id=["\']activity-name["\'][^>]*>(.*?)</h1>', html)
    )
    if title:
        title = re.sub(r"<[^>]+>", "", title).strip()

    account_name = (
        _decode_js_string(_extract_regex(r'\bvar\s+nickname\s*=\s*htmlDecode\(["\'](.*?)["\']\)', html))
        or _decode_js_string(_extract_regex(r'\bvar\s+nickname\s*=\s*["\'](.*?)["\']', html))
        or _extract_regex(r'id=["\']js_name["\'][^>]*>(.*?)</a>', html)
    )
    if account_name:
        account_name = re.sub(r"<[^>]+>", "", account_name).strip()

    author = _extract_regex(r'\bvar\s+author\s*=\s*["\'](.*?)["\']', html) or _extract_regex(
        r'id=["\']js_author_name["\'][^>]*>(.*?)</span>', html
    )
    if author:
        author = re.sub(r"<[^>]+>", "", author).strip()

    publish_time = _parse_publish_time(html)
    content_html = _extract_div_inner(html, "js_content")

    if not content_html:
        return {
            "status": "parse_incomplete",
            "url": url,
            "final_url": final_url,
            "title": title,
            "account_name": account_name,
            "author": author,
            "publish_time": publish_time,
            "message": "Could not locate #js_content in HTML. Fall back to web_browser_agent to render and read the article.",
        }

    extractor = _TextExtractor()
    extractor.feed(content_html)
    content_text, image_count, links = extractor.get_result()

    return {
        "status": "ok",
        "url": url,
        "final_url": final_url,
        "title": title,
        "account_name": account_name,
        "author": author,
        "publish_time": publish_time,
        "image_count": image_count,
        "links": links,
        "content": content_text,
    }


def main():
    parser = argparse.ArgumentParser(description="Fetch a public WeChat Official Account article as JSON.")
    parser.add_argument("url", help="Target mp.weixin.qq.com article URL")
    parser.add_argument("--timeout", type=int, default=20, help="HTTP timeout in seconds (default: 20)")
    args = parser.parse_args()

    if "mp.weixin.qq.com" not in args.url:
        print(
            json.dumps(
                {
                    "status": "invalid_url",
                    "url": args.url,
                    "message": "Expected a WeChat Official Account URL containing mp.weixin.qq.com.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        sys.exit(2)

    try:
        final_url, html = fetch_html(args.url, timeout=args.timeout)
        result = parse_article(args.url, final_url, html)
    except urllib.error.HTTPError as exc:
        result = {
            "status": "http_error",
            "url": args.url,
            "code": exc.code,
            "message": str(exc),
        }
    except Exception as exc:
        result = {
            "status": "network_error",
            "url": args.url,
            "message": str(exc),
        }

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()