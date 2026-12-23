import hashlib
import html as html_lib
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://support.optisigns.com/api/v2/help_center/en-us"
OPENAI_URL = "https://api.openai.com/v1"
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./articles"))
MANIFEST_FILE = OUTPUT_DIR / "manifest.json"

SCRAPE_LIMIT = 30

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("Khash-CloneOptibot")


def fetch_paginated(url: str, key: str) -> list[dict]:
    items = []
    while url:
        resp = requests.get(url, headers={"Accept": "application/json"}, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        items.extend(data.get(key) or [])
        url = data.get("next_page")
    return items


def fetch_articles(limit: int) -> list[dict]:
    articles, seen = [], set()
    for cata in fetch_paginated(f"{BASE_URL}/categories.json?sort_by=position&sort_order=asc&per_page=100", "categories"):
        for section in fetch_paginated(f"{BASE_URL}/categories/{cata['id']}/sections?sort_by=position&sort_order=desc&per_page=100", "sections"):
            for art in fetch_paginated(f"{BASE_URL}/sections/{section['id']}/articles.json?sort_by=position&sort_order=desc&per_page=100", "articles"):
                if art.get("draft") or not (art.get("body") or "").strip() or art["id"] in seen:
                    continue
                seen.add(art["id"])
                articles.append(art)
                if limit > 0 and len(articles) >= limit:
                    return articles
    return articles


def strip_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s)


def html_to_md(raw: str) -> str:
    if not raw.strip():
        return ""
    blocks = []

    def stash_code(m):
        lang = (m.group(1) or "").lower()
        code = html_lib.unescape(strip_tags(m.group(2))).rstrip()
        blocks.append(f"```{lang}\n{code}\n```")
        return f"__CODE_{len(blocks) - 1}__"

    def format_li(m):
        text = re.sub(r"\s+", " ", m.group(1)).strip()
        return f"\n- {text}"

    s = re.sub(r"<pre[^>]*>\s*(?:<code[^>]*class=[\"'][^\"']*language-([a-z0-9_+-]+)[^\"']*[\"'][^>]*>|<code[^>]*>)?([\s\S]*?)(?:</code>)?\s*</pre>", stash_code, raw, flags=re.I)
    s = re.sub(r"<!--[\s\S]*?-->|<(script|style|noscript|nav|header|footer|aside|svg)[^>]*>[\s\S]*?</\1>", "", s, flags=re.I)
    s = re.sub(r"<div[^>]*class=[\"'][^\"']*(?:advertisement|ad-banner|cookie-banner|breadcrumb|sidebar)[^\"']*[\"'][^>]*>[\s\S]*?</div>", "", s, flags=re.I)
    s = re.sub(r"<code[^>]*>([\s\S]*?)</code>", lambda m: f"`{html_lib.unescape(strip_tags(m.group(1))).strip()}`", s, flags=re.I)
    s = re.sub(r"<h([1-6])[^>]*>([\s\S]*?)</h\1>", lambda m: f"\n\n{'#' * int(m.group(1))} {strip_tags(m.group(2)).strip()}\n\n", s, flags=re.I)
    s = re.sub(r"<a[^>]*href=[\"']([^\"']+)[\"'][^>]*>([\s\S]*?)</a>", lambda m: strip_tags(m.group(2)).strip() if m.group(1).lower().startswith("javascript:") else f"[{strip_tags(m.group(2)).strip() or m.group(1)}]({m.group(1).strip()})", s, flags=re.I)
    s = re.sub(r"<(strong|b)[^>]*>([\s\S]*?)</\1>", lambda m: f"**{m.group(2).strip()}**" if m.group(2).strip() else "", s, flags=re.I)
    s = re.sub(r"<(em|i)[^>]*>([\s\S]*?)</\1>", lambda m: f"*{m.group(2).strip()}*" if m.group(2).strip() else "", s, flags=re.I)
    s = re.sub(r"<li[^>]*>([\s\S]*?)</li>", format_li, s, flags=re.I)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<hr\s*/?>", "\n\n---\n\n", s, flags=re.I)
    s = re.sub(r"</?(p|div|section|article|ul|ol|blockquote|table|tr)[^>]*>", "\n\n", s, flags=re.I)
    s = html_lib.unescape(strip_tags(s)).replace("\xa0", " ").replace("\r\n", "\n")
    s = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", s)).strip()
    for i, b in enumerate(blocks):
        s = s.replace(f"__CODE_{i}__", b)
    return s


def slugify(article: dict) -> str:
    m = re.search(r"/articles/(\d+)-([^/?#]+)", article.get("html_url", ""), flags=re.I)
    raw = f"{m.group(1)}-{m.group(2)}" if m else f"{article['id']}-{article.get('title', '')}"
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9\-_]+", "-", raw.lower())).strip("-")[:120] or "article"


def openai_headers(api_key: str) -> dict:
    return {"Authorization": f"Bearer {api_key}", "OpenAI-Beta": "assistants=v2"}


def ensure_vector_store(api_key: str, store_id: str | None) -> str:
    if store_id:
        return store_id
    resp = requests.post(
        f"{OPENAI_URL}/vector_stores",
        headers=openai_headers(api_key),
        json={"name": "optibot-support-docs"},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()["id"]


def upload_to_store(api_key: str, store_id: str, filename: str, content: bytes) -> str:
    upload_resp = requests.post(
        f"{OPENAI_URL}/files",
        headers={"Authorization": f"Bearer {api_key}"},
        data={"purpose": "assistants"},
        files={"file": (filename, content, "text/markdown")},
        timeout=60,
    )
    upload_resp.raise_for_status()
    file_id = upload_resp.json()["id"]

    attach_resp = requests.post(
        f"{OPENAI_URL}/vector_stores/{store_id}/files",
        headers=openai_headers(api_key),
        json={"file_id": file_id},
        timeout=60,
    )
    attach_resp.raise_for_status()
    return file_id


def delete_from_store(api_key: str, store_id: str, file_id: str) -> None:
    r1 = requests.delete(f"{OPENAI_URL}/vector_stores/{store_id}/files/{file_id}", headers=openai_headers(api_key), timeout=60)
    r1.raise_for_status()
    r2 = requests.delete(f"{OPENAI_URL}/files/{file_id}", headers={"Authorization": f"Bearer {api_key}"}, timeout=60)
    r2.raise_for_status()


def main() -> int:
    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY") or ""
    if not api_key:
        log.error("Missing OPENAI_API_KEY (or API_KEY).")
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST_FILE.read_text("utf-8")) if MANIFEST_FILE.exists() else {}
    prev_articles = manifest.get("articles", {})
    store_id = ensure_vector_store(api_key, os.getenv("OPENAI_VECTOR_STORE_ID") or manifest.get("storeId"))
    log.info(f"Using Vector Store: {store_id}")

    articles = fetch_articles(SCRAPE_LIMIT)
    new_articles, added, updated, skipped, failed = {}, 0, 0, 0, 0

    for art in articles:
        aid = str(art["id"])
        filename = f"{slugify(art)}.md"
        md = f"# {art['title'].strip()}\n\nArticle URL: {art['html_url'].strip()}\nLast Updated: {art.get('updated_at', '')}\n\n---\n\n{html_to_md(art.get('body') or '')}\n"
        content_hash = hashlib.sha256(md.encode("utf-8")).hexdigest()
        (OUTPUT_DIR / filename).write_text(md, "utf-8")

        prev = prev_articles.get(aid)
        if prev and prev.get("contentHash") == content_hash and prev.get("remoteFileId"):
            skipped += 1
            new_articles[aid] = prev
            continue

        try:
            if prev and prev.get("remoteFileId"):
                try:
                    delete_from_store(api_key, store_id, prev["remoteFileId"])
                except Exception as e:
                    log.warning(f"Delete old file failed ({prev['remoteFileId']}): {e}")

            file_id = upload_to_store(api_key, store_id, filename, md.encode("utf-8"))
            if prev and prev.get("remoteFileId"):
                updated += 1
                action = "UPDATED"
            else:
                added += 1
                action = "ADDED"
            log.info(f"[{action}] {filename} -> {file_id}")
            new_articles[aid] = {
                "filename": filename,
                "articleUrl": art["html_url"].strip(),
                "contentHash": content_hash,
                "remoteFileId": file_id,
                "updatedAt": art.get("updated_at", ""),
            }
        except Exception as e:
            failed += 1
            log.error(f"Failed {filename}: {e}")
            if prev:
                new_articles[aid] = prev

    MANIFEST_FILE.write_text(json.dumps({
        "lastSyncedAt": datetime.now(timezone.utc).isoformat(),
        "storeId": store_id,
        "articles": new_articles,
    }, indent=4), "utf-8")

    log.info(f"Done | added={added} updated={updated} skipped={skipped} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())