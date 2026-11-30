import time
import requests
from bs4 import BeautifulSoup
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.documents import Document
from agents.rag import add_documents_to_db, vector_store

DOC_URLS = [
    "https://www.postgresql.org/docs/current/using-explain.html",
    "https://www.postgresql.org/docs/current/indexes-types.html",
    "https://www.postgresql.org/docs/current/indexes-multicolumn.html",
    "https://www.postgresql.org/docs/current/indexes-partial.html",
    "https://www.postgresql.org/docs/current/indexes-index-only-scans.html",
]

def scrape_postgres_docs():
    splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=100)
    all_docs = []

    for url in DOC_URLS:
        print(f"Fetching {url}...")
        resp = requests.get(url, timeout=15)
        if resp.status_code != 200:
            print(f"  Skipped (HTTP {resp.status_code})")
            continue

        soup = BeautifulSoup(resp.text, "html.parser")
        main = soup.find("div", id="docContent") or soup.find("div", class_="sect1") or soup.body
        text = main.get_text(separator="\n", strip=True)
        chunks = splitter.split_text(text)

        for chunk in chunks:
            all_docs.append(Document(page_content=chunk, metadata={"source": url}))
        print(f"  -> {len(chunks)} chunks")

    existing = vector_store._collection.count()
    print(f"\nExisting chunks in ChromaDB: {existing} / {len(all_docs)}")
    remaining = all_docs[existing:]

    if not remaining:
        print("All chunks are already embedded!")
        return

    batch_size = 20
    i = 0
    while i < len(remaining):
        batch = remaining[i : i + batch_size]
        try:
            add_documents_to_db(batch)
            i += len(batch)
            print(f"  Embedded {existing + i}/{len(all_docs)}")
            time.sleep(2)
        except Exception as e:
            if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                print("  Hit Gemini free-tier rate limit (100 req/min). Waiting 65s...")
                time.sleep(65)
            else:
                raise

    print(f"Done! Total chunks in ChromaDB: {vector_store._collection.count()}")

if __name__ == "__main__":
    scrape_postgres_docs()
