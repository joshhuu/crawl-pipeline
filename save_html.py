import os
import sys
import requests
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

def get_all_urls(domain: str, max_urls: int = 50) -> list:
    base_url = f"https://{domain}"
    try:
        res = firecrawl.map(url=base_url, limit=100)
        raw_links = res.links if hasattr(res, "links") else []
        all_urls = [link.url for link in raw_links if hasattr(link, "url")]
    except Exception as e:
        print(f"[map] Failed: {e}")
        all_urls = []

    urls = [base_url] + [u for u in all_urls if u != base_url]
    return urls[:max_urls]


def url_to_filename(url: str) -> str:
    url = url.replace("https://", "").replace("http://", "")
    url = url.replace("/", "_").replace("?", "_").replace("&", "_")
    url = url.replace(":", "_").replace(".", "_")
    if not url.endswith(".html"):
        url += ".html"
    return url


def scrape_and_save(url: str, folder: str):
    try:
        result = firecrawl.scrape(url, formats=["html"], timeout=30000)
        html = result.html or ""
        if not html:
            print(f"[skip] No HTML returned for {url}")
            return

        filename = url_to_filename(url)
        filepath = os.path.join(folder, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"[saved] {filepath}")
    except Exception as e:
        print(f"[error] {url}: {e}")


if __name__ == "__main__":
    domain = sys.argv[1] if len(sys.argv) > 1 else "infynd.com"
    folder = domain.replace(".", "_")

    os.makedirs(folder, exist_ok=True)
    print(f"\n🔍 Scraping HTML from: {domain}")
    print(f"📁 Saving to folder: {folder}\n")

    urls = get_all_urls(domain)
    print(f"[urls] Found {len(urls)} pages\n")

    for i, url in enumerate(urls, 1):
        print(f"[{i}/{len(urls)}] Scraping {url}")
        scrape_and_save(url, folder)

    print(f"\n✅ Done. All HTML files saved to ./{folder}/")