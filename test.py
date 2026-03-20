import json
import time
import requests
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
OLLAMA_URL = "http://localhost:11434/v1/chat/completions"
MODEL = "qwen2.5:14b"

firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

def call_ollama(prompt: str, timeout: int = 60) -> str:
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0
        },
        timeout=timeout
    )
    return response.json()["choices"][0]["message"]["content"].strip()


def get_priority_urls(domain: str, max_urls: int = 5) -> list:
    base_url = f"https://{domain}"

    try:
        res = firecrawl.map(url=base_url, limit=100)
        raw_links = res.links if hasattr(res, "links") else []
        all_urls = [link.url for link in raw_links if hasattr(link, "url")]

        # Try www if no URLs found
        if len(all_urls) <= 1:
            print(f"[map] Trying www...")
            www_url = f"https://www.{domain}"
            res2 = firecrawl.map(url=www_url, limit=100)
            raw_links2 = res2.links if hasattr(res2, "links") else []
            www_urls = [link.url for link in raw_links2 if hasattr(link, "url")]
            if len(www_urls) > len(all_urls):
                base_url = www_url
                all_urls = www_urls

    except Exception as e:
        print(f"[map] Failed: {e}")
        all_urls = []

    all_urls = [base_url] + [u for u in all_urls if u != base_url]
    all_urls = all_urls[:50]

    if len(all_urls) <= 1:
        print(f"[map] Only {len(all_urls)} URLs found, skipping LLM prioritization")
        return all_urls[:max_urls]

    print(f"[map] Found {len(all_urls)} URLs. Asking LLM to prioritize...")

    prompt = f"""You are a web scraping agent looking for company information: name, description, email, phone, address, postcode.

Given these URLs from the domain {domain}, rank the TOP {max_urls} most likely to contain this information.
Priority order: contact page first, then about us, then homepage, then others.
Return ONLY a JSON array of URLs in priority order, most likely first.
No explanation, only the JSON array.

URLs:
{chr(10).join(all_urls[:50])}

JSON array:"""

    try:
        content = call_ollama(prompt)
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        priority_urls = json.loads(content.strip())
        if not isinstance(priority_urls, list):
            raise ValueError("Not a list")
        # Make sure base_url is included
        if base_url not in priority_urls:
            priority_urls = [base_url] + priority_urls
        print(f"[map] LLM prioritized {len(priority_urls[:max_urls])} URLs")
        return priority_urls[:max_urls]
    except Exception as e:
        print(f"[map] LLM fallback to keywords: {e}")
        keywords = ["contact", "about", "company", "team", "info", "privacy", "legal"]
        priority = [base_url]
        for url in all_urls:
            if any(kw in url.lower() for kw in keywords):
                if url not in priority:
                    priority.append(url)
            if len(priority) >= max_urls:
                break
        return priority


def scrape_page(url: str) -> str:
    try:
        result = firecrawl.scrape(url, formats=["markdown"], timeout=30000)
        return result.markdown or ""
    except Exception as e:
        print(f"[scrape] Error on {url}: {e}")
        return ""


def extract_with_ollama(text: str) -> dict:
    prompt = f"""Extract company information from the following web page content.
Return ONLY a JSON object with these exact fields: company_name, description, email, phone, address, postcode.
Use null for any field not found. No explanation, only the JSON object.

Content:
{text[:6000]}

JSON:"""

    try:
        content = call_ollama(prompt)
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        result = json.loads(content.strip())
        # Clean null strings
        return {k: (None if v == "null" else v) for k, v in result.items()}
    except Exception as e:
        print(f"[ollama] Error: {e}")
        return {}


def merge_info(base: dict, new: dict) -> dict:
    for field, value in new.items():
        if not base.get(field) and value:
            base[field] = value
    return base


def fetch_company_info(domain: str) -> dict:
    urls = get_priority_urls(domain)
    combined = {
        "company_name": None,
        "description": None,
        "email": None,
        "phone": None,
        "address": None,
        "postcode": None
    }

    for url in urls:
        print(f"\n[scraping] {url}")
        t0 = time.time()
        markdown = scrape_page(url)
        scrape_time = time.time() - t0
        print(f"[scrape time] {scrape_time:.2f}s — {len(markdown)} chars")

        if not markdown:
            continue

        print(f"[extracting] Running Ollama...")
        t1 = time.time()
        extracted = extract_with_ollama(markdown)
        extract_time = time.time() - t1
        print(f"[extract time] {extract_time:.2f}s")
        print(f"[extracted] {extracted}")

        combined = merge_info(combined, extracted)

        if all(v for v in combined.values()):
            print("\n[done] All fields found.")
            break

    return combined


if __name__ == "__main__":
    import sys
    domain = sys.argv[1] if len(sys.argv) > 1 else "infynd.com"
    print(f"\n🔍 Fetching company info for: {domain}\n")
    total_start = time.time()
    info = fetch_company_info(domain)
    total_time = time.time() - total_start
    print("\n✅ Result:")
    print(json.dumps(info, indent=2))
    print(f"\n⏱ Total time: {total_time:.2f}s")