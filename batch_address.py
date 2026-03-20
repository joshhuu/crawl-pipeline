import json
import time
import asyncio
import aiohttp
import requests
import openpyxl
import os
import sys
from datetime import datetime
from firecrawl import Firecrawl

FIRECRAWL_API_KEY = "local"
firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

CONCURRENCY = 10
EXCEL_FILE = "batch_results.xlsx"
JSON_FILE = "batch_results.json"

PRIORITY_KEYWORDS = [
    "contact", "about", "privacy", "legal", "terms",
    "find-us", "location", "office", "reach", "get-in-touch"
]

# ── Excel Setup ───────────────────────────────────────────────────────────────
def init_excel():
    if os.path.exists(EXCEL_FILE):
        wb = openpyxl.load_workbook(EXCEL_FILE)
        ws = wb.active
    else:
        from openpyxl.styles import Font, PatternFill
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Results"
        headers = ["domain", "address", "city", "postcode", "country", "time_taken", "status", "timestamp"]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1a1a2e")
        wb.save(EXCEL_FILE)
    return wb, ws


def save_to_excel(record: dict):
    wb, ws = init_excel()
    wb = openpyxl.load_workbook(EXCEL_FILE)
    ws = wb.active
    ws.append([
        record.get("domain"),
        record.get("address"),
        record.get("city"),
        record.get("postcode"),
        record.get("country"),
        record.get("time_taken"),
        record.get("status"),
        record.get("timestamp"),
    ])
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


def load_processed_domains() -> set:
    if not os.path.exists(JSON_FILE):
        return set()
    with open(JSON_FILE, "r") as f:
        try:
            data = json.load(f)
            return {r["domain"] for r in data}
        except:
            return set()


# ── Firecrawl ─────────────────────────────────────────────────────────────────
def get_priority_urls(domain: str, max_urls: int = 10) -> list:
    base_url = f"https://{domain}"
    try:
        res = firecrawl.map(url=base_url, limit=100)
        raw_links = res.links if hasattr(res, "links") else []
        all_urls = [link.url for link in raw_links if hasattr(link, "url")]
    except:
        all_urls = []

    priority = [base_url]
    normal = []
    for url in all_urls:
        if url == base_url:
            continue
        if any(kw in url.lower() for kw in PRIORITY_KEYWORDS):
            priority.append(url)
        else:
            normal.append(url)

    return (priority + normal)[:max_urls]


def scrape_page(url: str) -> str:
    try:
        result = firecrawl.scrape(url, formats=["markdown"], timeout=30000)
        return result.markdown or ""
    except:
        return ""


def extract_address(text: str) -> dict | None:
    prompt = f"""Extract ONE address from the following web page content.
Return ONLY a JSON object with these fields: address, city, postcode, country.
Use null for any field not found.
If no address exists on this page, return null.
No explanation, only JSON.

Content:
{text[:6000]}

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
        content = content.strip()
        if content.lower() == "null":
            return None
        result = json.loads(content)
        if not any(result.values()):
            return None
        return result
    except:
        return None


# ── Core domain processor ─────────────────────────────────────────────────────
def process_domain(domain: str) -> dict:
    start = time.time()
    urls = get_priority_urls(domain)
    found = None

    for url in urls:
        markdown = scrape_page(url)
        if not markdown:
            continue
        address = extract_address(markdown)
        if address:
            found = address
            break

    total_time = round(time.time() - start, 2)

    record = {
        "domain": domain,
        "address": found.get("address") if found else None,
        "city": found.get("city") if found else None,
        "postcode": found.get("postcode") if found else None,
        "country": found.get("country") if found else None,
        "time_taken": f"{total_time}s",
        "status": "found" if found else "not_found",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    return record


# ── Batch runner ──────────────────────────────────────────────────────────────
async def run_batch(domains: list):
    semaphore = asyncio.Semaphore(CONCURRENCY)
    processed = load_processed_domains()
    remaining = [d for d in domains if d not in processed]

    total = len(domains)
    skipped = len(domains) - len(remaining)
    print(f"\n📋 Total domains: {total}")
    print(f"✅ Already processed: {skipped}")
    print(f"🔄 Remaining: {len(remaining)}")
    print(f"⚡ Concurrency: {CONCURRENCY}\n")

    completed = 0
    batch_start = time.time()

    async def process_with_semaphore(domain: str, index: int):
        nonlocal completed
        async with semaphore:
            loop = asyncio.get_event_loop()
            record = await loop.run_in_executor(None, process_domain, domain)
            save_to_json(record)
            save_to_excel(record)
            completed += 1
            elapsed = time.time() - batch_start
            rate = completed / elapsed
            eta = (len(remaining) - completed) / rate if rate > 0 else 0
            status_icon = "✅" if record["status"] == "found" else "❌"
            print(f"[{completed}/{len(remaining)}] {status_icon} {domain} — {record['time_taken']} | ETA: {eta:.0f}s")

    tasks = [process_with_semaphore(d, i) for i, d in enumerate(remaining)]
    await asyncio.gather(*tasks)

    total_time = round(time.time() - batch_start, 2)
    found_count = sum(1 for d in remaining if True)
    print(f"\n🎉 Done! {len(remaining)} domains processed in {total_time}s")
    print(f"📊 Results saved to {EXCEL_FILE} and {JSON_FILE}")


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python3 batch_address.py domains.txt")
        print("  python3 batch_address.py infynd.com google.com microsoft.com")
        sys.exit(1)

    arg = sys.argv[1]

    # Check if it's a file
    if os.path.exists(arg):
        with open(arg, "r") as f:
            domains = [line.strip() for line in f if line.strip()]
    else:
        # Treat all args as domains
        domains = sys.argv[1:]

    asyncio.run(run_batch(domains))