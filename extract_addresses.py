import json
import time
import requests
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

def get_all_urls(domain: str, max_urls: int = 20) -> list:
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


def scrape_page(url: str) -> str:
    try:
        result = firecrawl.scrape(url, formats=["markdown"], timeout=30000)
        return result.markdown or ""
    except Exception as e:
        print(f"[scrape] Error on {url}: {e}")
        return ""


def extract_addresses(text: str, url: str) -> list:
    prompt = f"""Extract ALL addresses mentioned in the following web page content.
Return ONLY a JSON array of objects. Each object must have these fields:
- address: full street address
- city: city name
- postcode: postcode or zip code
- country: country name

If a field is not found, use null.
If no addresses found, return an empty array [].
No explanation, only the JSON array.

Page URL: {url}

Content:
{text[:4000]}

JSON array:"""

    try:
        response = requests.post(
            "http://localhost:11434/v1/chat/completions",
            json={
                "model": "qwen2.5:14b",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0
            },
            timeout=30
        )
        content = response.json()["choices"][0]["message"]["content"].strip()
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        result = json.loads(content.strip())
        return result if isinstance(result, list) else []
    except Exception as e:
        print(f"[ollama] Error: {e}")
        return []


if __name__ == "__main__":
    import sys

    # Usage:
    # python3 extract_addresses.py infynd.com          -> stops at first address found
    # python3 extract_addresses.py infynd.com --all    -> scans all pages

    domain = sys.argv[1] if len(sys.argv) > 1 else "infynd.com"
    mode_all = "--all" in sys.argv

    if mode_all:
        print(f"\n🔍 Extracting ALL addresses from: {domain} (full scan)\n")
    else:
        print(f"\n🔍 Extracting first address from: {domain} (stops on first find)\n")

    total_start = time.time()
    urls = get_all_urls(domain)
    print(f"[urls] Found {len(urls)} pages to scan\n")

    all_addresses = []
    seen = set()

    for url in urls:
        print(f"[scraping] {url}")
        t0 = time.time()
        markdown = scrape_page(url)
        scrape_time = time.time() - t0
        print(f"[scrape time] {scrape_time:.2f}s")

        if not markdown:
            continue

        print(f"[extracting] Looking for addresses...")
        t1 = time.time()
        addresses = extract_addresses(markdown, url)
        extract_time = time.time() - t1
        print(f"[extract time] {extract_time:.2f}s")

        for addr in addresses:
            key = str(addr)
            if key not in seen:
                seen.add(key)
                addr["found_on"] = url
                all_addresses.append(addr)
                print(f"[found] {addr}")

        # Stop after first address found if not in --all mode
        if not mode_all and len(all_addresses) > 0:
            print("\n[stopped] First address found, stopping early.")
            break

    total_time = round(time.time() - total_start, 2)

    print(f"\n✅ Found {len(all_addresses)} unique addresses in {total_time}s\n")
    print(json.dumps(all_addresses, indent=2))

    filename = "addresses_all.json" if mode_all else "addresses_first.json"
    with open(filename, "w") as f:
        json.dump(all_addresses, f, indent=2)
    print(f"\n💾 Saved to {filename}")