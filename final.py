import json
import time
import requests
import openpyxl
import os
from datetime import datetime
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

PRIORITY_KEYWORDS = ["contact", "about", "company", "team", "info"]
EXCEL_FILE = "results.xlsx"
JSON_FILE = "results.json"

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


def save_to_excel(record: dict):
    headers = ["domain", "company_name", "description", "email", "phone", "address", "postcode", "time_taken", "timestamp"]

    if os.path.exists(EXCEL_FILE):
        wb = openpyxl.load_workbook(EXCEL_FILE)
        ws = wb.active
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Results"
        ws.append(headers)

        # Style header row
        from openpyxl.styles import Font, PatternFill
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1a1a2e")

    ws.append([record.get(h) for h in headers])
    wb.save(EXCEL_FILE)


def save_to_json(record: dict):
    data = []
    if os.path.exists(JSON_FILE):
        with open(JSON_FILE, "r") as f:
            try:
                data = json.load(f)
            except:
                data = []
    data.append(record)
    with open(JSON_FILE, "w") as f:
        json.dump(data, f, indent=2)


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
        t0 = time.time()
        markdown = scrape_page(url)
        scrape_time = time.time() - t0
        print(f"[scrape time] {scrape_time:.2f}s")

        if not markdown:
            continue

        print(f"[extracting] Running Ollama on {url}...")
        t1 = time.time()
        extracted = extract_with_ollama(markdown)
        extract_time = time.time() - t1
        print(f"[extract time] {extract_time:.2f}s")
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

    total_start = time.time()
    info = fetch_company_info(domain)
    total_time = round(time.time() - total_start, 2)

    print("\n✅ Result:")
    print(json.dumps(info, indent=2))
    print(f"\n⏱ Total time: {total_time}s")

    record = {
        "domain": domain,
        **info,
        "time_taken": f"{total_time}s",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    save_to_json(record)
    print(f"💾 Saved to {JSON_FILE}")

    save_to_excel(record)
    print(f"📊 Saved to {EXCEL_FILE}")
