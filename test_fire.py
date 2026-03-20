import json
import requests
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

PRIORITY_KEYWORDS = ["contact", "about", "company", "team", "info"]

def get_priority_urls(domain: str, max_urls: int = 5) -> list:
    base_url = f"https://{domain}"
    try:
        res = firecrawl.map(url=base_url, limit=50)
        raw_links = res.links if hasattr(res, "links") else []
        all_urls = [link.url for link in raw_links if hasattr(link, "url")]
    except Exception as e:
        print(f"[map] Failed: {e}")
        all_urls = []

    priority = [base_url]
    for url in all_urls:
        if url and any(kw in url.lower() for kw in PRIORITY_KEYWORDS):
            if url not in priority:
                priority.append(url)
        if len(priority) >= max_urls:
            break

    print(f"[urls] Scraping {len(priority)} pages: {priority}")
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
{text[:3000]}

JSON:"""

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
        return json.loads(content.strip())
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
        print(f"[scraping] {url}")
        markdown = scrape_page(url)
        if not markdown:
            continue
        print(f"[extracting] Running Ollama on {url}...")
        extracted = extract_with_ollama(markdown)
        print(f"[extracted] {extracted}")
        combined = merge_info(combined, extracted)

        if all(v for v in combined.values()):
            print("[done] All fields found.")
            break

    return combined


if __name__ == "__main__":
    import sys
    domain = sys.argv[1] if len(sys.argv) > 1 else "infynd.com"
    print(f"\n🔍 Fetching company info for: {domain}\n")
    info = fetch_company_info(domain)
    print("\n✅ Result:")
    print(json.dumps(info, indent=2))
