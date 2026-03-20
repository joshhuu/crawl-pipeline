import json
import time
import requests
import openpyxl
import os
import sys
from datetime import datetime
from typing import TypedDict, Optional
from langgraph.graph import StateGraph, END
from firecrawl import Firecrawl
from scrapling.fetchers import StealthyFetcher

# ── Config ────────────────────────────────────────────────────────────────────
FIRECRAWL_API_KEY = "local"
OLLAMA_URL = "http://localhost:11434/v1/chat/completions"
MODEL = "qwen2.5:14b"
MAX_PAGES = 10
EXCEL_FILE = "hybrid_results.xlsx"
JSON_FILE = "hybrid_results.json"
MIN_CONTENT_LENGTH = 500  # below this = blocked/empty, use Scrapling

firecrawl = Firecrawl(api_key=FIRECRAWL_API_KEY, api_url="http://localhost:3002")

# ── State ─────────────────────────────────────────────────────────────────────
class AgentState(TypedDict):
    domain: str
    all_urls: list
    priority_urls: list
    visited_urls: list
    current_url: str
    current_markdown: str
    fetch_method: str
    address: Optional[dict]
    pages_crawled: int
    start_time: float
    status: str

# ── LLM ───────────────────────────────────────────────────────────────────────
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

# ── Node 1: URL Strategist ────────────────────────────────────────────────────
def url_strategist(state: AgentState) -> AgentState:
    domain = state["domain"]
    base_url = f"https://{domain}"
    print(f"\n[strategist] Mapping {domain}...")

    try:
        res = firecrawl.map(url=base_url, limit=100)
        raw_links = res.links if hasattr(res, "links") else []
        all_urls = [link.url for link in raw_links if hasattr(link, "url")]

        if len(all_urls) <= 1:
            print(f"[strategist] Only {len(all_urls)} URL found, trying www...")
            www_url = f"https://www.{domain}"
            res2 = firecrawl.map(url=www_url, limit=100)
            raw_links2 = res2.links if hasattr(res2, "links") else []
            www_urls = [link.url for link in raw_links2 if hasattr(link, "url")]
            if len(www_urls) > len(all_urls):
                print(f"[strategist] www has {len(www_urls)} URLs, switching to www")
                base_url = www_url
                all_urls = www_urls

        # If still no URLs, scrape homepage and extract links directly
        if len(all_urls) <= 1:
            print(f"[strategist] Map failed, extracting links from homepage directly...")
            try:
                page = StealthyFetcher.fetch(
                    base_url,
                    headless=True,
                    network_idle=True,
                    block_images=True,
                )
                # Get all links from homepage
                links = page.css('a::attr(href)').getall()
                from urllib.parse import urljoin
                all_urls = []
                for link in links:
                    if link and not link.startswith('#') and not link.startswith('mailto') and not link.startswith('tel'):
                        full_url = urljoin(base_url, link)
                        if domain in full_url and full_url not in all_urls:
                            all_urls.append(full_url)
                print(f"[strategist] Extracted {len(all_urls)} links from homepage")
            except Exception as e:
                print(f"[strategist] Homepage extraction failed: {e}")
                all_urls = [base_url]

    except Exception as e:
        print(f"[strategist] Map failed: {e}")
        all_urls = []

    all_urls = [base_url] + [u for u in all_urls if u != base_url]
    all_urls = all_urls[:50]

    print(f"[strategist] Total {len(all_urls)} URLs. Asking LLM to prioritize...")

    url_list = "\n".join(all_urls[:50])
    prompt = f"""You are a web scraping agent looking for a company's physical address.

Given these URLs from the domain {domain}, rank the TOP 10 most likely to contain a physical address.
Return ONLY a JSON array of URLs in priority order, most likely first.
No explanation, only the JSON array.

URLs:
{url_list}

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
        print(f"[strategist] LLM prioritized {len(priority_urls)} URLs")
    except Exception as e:
        print(f"[strategist] LLM fallback to keywords: {e}")
        keywords = ["contact", "about", "privacy", "legal", "terms", "location", "office"]
        priority_urls = [base_url]
        for url in all_urls:
            if any(kw in url.lower() for kw in keywords):
                if url not in priority_urls:
                    priority_urls.append(url)
        priority_urls = priority_urls[:MAX_PAGES]

    return {
        **state,
        "all_urls": all_urls,
        "priority_urls": priority_urls,
        "visited_urls": [],
        "pages_crawled": 0,
        "address": None,
        "status": "crawling"
    }

# ── Node 2: Crawler (Firecrawl + Scrapling fallback) ─────────────────────────
def crawler(state: AgentState) -> AgentState:
    visited = state["visited_urls"]
    priority = state["priority_urls"]

    # Get next unvisited URL
    next_url = None
    for url in priority:
        if url not in visited:
            next_url = url
            break

    if not next_url:
        print("[crawler] No more URLs.")
        return {**state, "status": "done", "current_url": "", "current_markdown": "", "fetch_method": "none"}

    print(f"[crawler] Fetching: {next_url}")

    # ── Try Firecrawl first ──
    markdown = ""
    fetch_method = "firecrawl"
    t0 = time.time()

    try:
        result = firecrawl.scrape(next_url, formats=["markdown"], timeout=30000)
        markdown = result.markdown or ""
    except Exception as e:
        print(f"[crawler] Firecrawl error: {e}")
        markdown = ""

    scrape_time = round(time.time() - t0, 2)

    # ── Fallback to Scrapling if content too short ──
    if len(markdown) < MIN_CONTENT_LENGTH:
        print(f"[crawler] Firecrawl got {len(markdown)} chars (too short), trying Scrapling StealthyFetcher...")
        try:
            t1 = time.time()
            page = StealthyFetcher.fetch(
                next_url,
                headless=True,
                network_idle=True,
                block_images=True,
                disable_resources=True,
            )
            # Convert HTML to text
            markdown = page.get_all_text(ignore_tags=('script', 'style')) or ""
            fetch_method = "scrapling"
            scrapling_time = round(time.time() - t1, 2)
            print(f"[crawler] Scrapling got {len(markdown)} chars in {scrapling_time}s")
        except Exception as e:
            print(f"[crawler] Scrapling error: {e}")
            markdown = ""
            fetch_method = "failed"
    else:
        print(f"[crawler] Firecrawl got {len(markdown)} chars in {scrape_time}s")

    return {
        **state,
        "current_url": next_url,
        "current_markdown": markdown,
        "fetch_method": fetch_method,
        "visited_urls": visited + [next_url],
        "pages_crawled": state["pages_crawled"] + 1
    }

# ── Node 3: Extractor ─────────────────────────────────────────────────────────
def extractor(state: AgentState) -> AgentState:
    markdown = state["current_markdown"]
    fetch_method = state.get("fetch_method", "unknown")

    if not markdown:
        return {**state, "address": None}

    print(f"[extractor] Extracting from {state['current_url']} (via {fetch_method})...")
    t0 = time.time()

    prompt = f"""Extract ONE physical address from the following web page content.
Return ONLY a JSON object with these fields: address, city, postcode, country.
Use null for any field not found.
If no physical address exists on this page return null.
No explanation, only JSON.

Content:
{markdown[:6000]}

JSON:"""

    try:
        content = call_ollama(prompt)
        if "```" in content:
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        content = content.strip()
        if content.lower() == "null":
            result = None
        else:
            result = json.loads(content)
            # Clean null strings
            result = {k: (None if v == "null" else v) for k, v in result.items()}
            if not any(result.values()):
                result = None
    except Exception as e:
        print(f"[extractor] Error: {e}")
        result = None

    extract_time = round(time.time() - t0, 2)
    status = "found" if result else "not found"
    print(f"[extractor] {status} in {extract_time}s")

    return {**state, "address": result}

# ── Node 4: Evaluator ─────────────────────────────────────────────────────────
def evaluator(state: AgentState) -> AgentState:
    address = state["address"]
    pages_crawled = state["pages_crawled"]

    if address:
        has_street = address.get("address") and address["address"] != "null"
        has_city = address.get("city") and address["city"] != "null"

        if has_street or has_city:
            print(f"[evaluator] ✅ Valid address found after {pages_crawled} pages")
            return {**state, "status": "done"}
        else:
            print(f"[evaluator] Low confidence, continuing...")
            return {**state, "address": None, "status": "crawling"}

    if pages_crawled >= MAX_PAGES:
        print(f"[evaluator] Max pages reached")
        return {**state, "status": "done"}

    remaining = len([u for u in state["priority_urls"] if u not in state["visited_urls"]])
    if remaining == 0:
        print(f"[evaluator] No more URLs")
        return {**state, "status": "done"}

    print(f"[evaluator] No address yet. Pages: {pages_crawled}/{MAX_PAGES}. Continuing...")
    return {**state, "status": "crawling"}

# ── Node 5: Output Formatter ──────────────────────────────────────────────────
def output_formatter(state: AgentState) -> AgentState:
    domain = state["domain"]
    address = state["address"]
    total_time = round(time.time() - state["start_time"], 2)
    pages = state["pages_crawled"]

    record = {
        "domain": domain,
        "address": address.get("address") if address else None,
        "city": address.get("city") if address else None,
        "postcode": address.get("postcode") if address else None,
        "country": address.get("country") if address else None,
        "pages_crawled": pages,
        "time_taken": f"{total_time}s",
        "status": "found" if address else "not_found",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    print(f"\n{'='*50}")
    print(f"Domain:  {domain}")
    print(f"Status:  {record['status']}")
    if address:
        print(f"Address: {record['address']}, {record['city']}, {record['postcode']}, {record['country']}")
    print(f"Pages:   {pages} | Time: {total_time}s")
    print(f"{'='*50}")

    save_to_json(record)
    save_to_excel(record)

    return {**state, "status": "done"}

# ── Router ────────────────────────────────────────────────────────────────────
def router(state: AgentState) -> str:
    if state["status"] == "done":
        return "output_formatter"
    return "crawler"

# ── Storage ───────────────────────────────────────────────────────────────────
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


def save_to_excel(record: dict):
    headers = ["domain", "address", "city", "postcode", "country", "pages_crawled", "time_taken", "status", "timestamp"]

    if os.path.exists(EXCEL_FILE):
        wb = openpyxl.load_workbook(EXCEL_FILE)
        ws = wb.active
    else:
        from openpyxl.styles import Font, PatternFill
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Results"
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1a1a2e")

    ws.append([record.get(h) for h in headers])
    wb.save(EXCEL_FILE)


def load_processed() -> set:
    if not os.path.exists(JSON_FILE):
        return set()
    with open(JSON_FILE, "r") as f:
        try:
            data = json.load(f)
            return {r["domain"] for r in data}
        except:
            return set()

# ── Build Graph ───────────────────────────────────────────────────────────────
def build_graph():
    graph = StateGraph(AgentState)

    graph.add_node("url_strategist", url_strategist)
    graph.add_node("crawler", crawler)
    graph.add_node("extractor", extractor)
    graph.add_node("evaluator", evaluator)
    graph.add_node("output_formatter", output_formatter)

    graph.set_entry_point("url_strategist")
    graph.add_edge("url_strategist", "crawler")
    graph.add_edge("crawler", "extractor")
    graph.add_edge("extractor", "evaluator")
    graph.add_conditional_edges("evaluator", router, {
        "crawler": "crawler",
        "output_formatter": "output_formatter"
    })
    graph.add_edge("output_formatter", END)

    return graph.compile()


# ── Run single domain ─────────────────────────────────────────────────────────
def run(domain: str):
    app = build_graph()
    initial_state = AgentState(
        domain=domain,
        all_urls=[],
        priority_urls=[],
        visited_urls=[],
        current_url="",
        current_markdown="",
        fetch_method="",
        address=None,
        pages_crawled=0,
        start_time=time.time(),
        status="crawling"
    )
    app.invoke(initial_state)


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python3 hybrid_pipeline.py infynd.com")
        print("  python3 hybrid_pipeline.py domains.txt")
        sys.exit(1)

    arg = sys.argv[1]

    if os.path.exists(arg):
        with open(arg, "r") as f:
            domains = [line.strip() for line in f if line.strip()]
        processed = load_processed()
        remaining = [d for d in domains if d not in processed]
        print(f"\n📋 {len(domains)} total | {len(processed)} done | {len(remaining)} remaining\n")
        for i, domain in enumerate(remaining, 1):
            print(f"\n[{i}/{len(remaining)}] {domain}")
            run(domain)
    else:
        run(arg)