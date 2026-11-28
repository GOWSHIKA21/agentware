"""
Safe, rate-limited, domain-restricted arXiv API Client for PaperPilot.
Parses Atom XML feeds with strict timeouts and error handling.
"""
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Tuple
import requests

from paperpilot.models import CandidatePaper

class ArxivClient:
    BASE_URL = "https://export.arxiv.org/api/query"
    USER_AGENT = "PaperPilot-ResearchAgent/1.0 (mailto:agentware2026@example.org)"
    ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

    def __init__(self, timeout: int = 15, max_retries: int = 3, backoff_factor: float = 1.5):
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.last_request_time = 0.0
        self.min_interval = 3.0  # Arxiv requests at least 3 seconds between calls

    def _wait_for_rate_limit(self) -> None:
        elapsed = time.time() - self.last_request_time
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)

    def search_papers(self, topic: str, max_results: int = 10) -> Tuple[List[CandidatePaper], List[str]]:
        """
        Executes search against arXiv API.
        Returns (valid_candidates, list_of_errors_or_skipped).
        """
        self._wait_for_rate_limit()

        # Sanitize and construct query
        clean_topic = topic.strip()
        encoded_topic = urllib.parse.quote_plus(clean_topic)
        query_url = f"{self.BASE_URL}?search_query=all:{encoded_topic}&start=0&max_results={max_results}&sortBy=relevance&sortOrder=descending"

        headers = {
            "User-Agent": self.USER_AGENT,
            "Accept": "application/atom+xml,application/xml"
        }

        retries = 0
        response = None
        last_error = None

        while retries <= self.max_retries:
            try:
                self.last_request_time = time.time()
                resp = requests.get(query_url, headers=headers, timeout=self.timeout)
                if resp.status_code == 200:
                    response = resp
                    break
                elif resp.status_code == 429 or 500 <= resp.status_code < 600:
                    retry_after = resp.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else (self.backoff_factor ** retries)
                    time.sleep(delay)
                    retries += 1
                else:
                    raise RuntimeError(f"arXiv API returned HTTP status {resp.status_code}")
            except (requests.Timeout, requests.ConnectionError) as e:
                last_error = e
                retries += 1
                if retries > self.max_retries:
                    break
                time.sleep(self.backoff_factor ** retries)

        if response is None:
            raise RuntimeError(f"Failed to query arXiv API after {self.max_retries} retries. Last error: {last_error}")

        return self.parse_feed(response.text)

    def parse_feed(self, xml_content: str) -> Tuple[List[CandidatePaper], List[str]]:
        candidates = []
        errors = []

        try:
            root = ET.fromstring(xml_content)
        except ET.ParseError as e:
            return [], [f"Malformed XML from arXiv: {e}"]

        entries = root.findall("atom:entry", self.ATOM_NS)
        for entry in entries:
            try:
                id_elem = entry.find("atom:id", self.ATOM_NS)
                title_elem = entry.find("atom:title", self.ATOM_NS)
                summary_elem = entry.find("atom:summary", self.ATOM_NS)
                published_elem = entry.find("atom:published", self.ATOM_NS)
                updated_elem = entry.find("atom:updated", self.ATOM_NS)

                if id_elem is None or not id_elem.text:
                    errors.append("Skipping entry without ID")
                    continue
                if title_elem is None or not title_elem.text:
                    errors.append("Skipping entry without title")
                    continue

                raw_id_url = id_elem.text.strip()
                # e.g. http://arxiv.org/abs/2301.12345v1
                base_id, version = CandidatePaper.canonicalize_id(raw_id_url)

                title = " ".join(title_elem.text.split())
                summary = " ".join(summary_elem.text.split()) if summary_elem is not None and summary_elem.text else ""
                published = published_elem.text.strip() if published_elem is not None and published_elem.text else ""
                updated = updated_elem.text.strip() if updated_elem is not None and updated_elem.text else None

                # Extract authors
                author_elems = entry.findall("atom:author", self.ATOM_NS)
                authors = []
                for a in author_elems:
                    name_elem = a.find("atom:name", self.ATOM_NS)
                    if name_elem is not None and name_elem.text:
                        authors.append(name_elem.text.strip())

                # Find canonical link and PDF link
                abs_url = f"https://arxiv.org/abs/{base_id}"
                pdf_url = f"https://arxiv.org/pdf/{base_id}.pdf"
                for link in entry.findall("atom:link", self.ATOM_NS):
                    rel = link.get("rel")
                    href = link.get("href")
                    if rel == "alternate" and href:
                        abs_url = href
                    elif rel == "related" and link.get("title") == "pdf" and href:
                        pdf_url = href

                candidates.append(CandidatePaper(
                    paper_id=base_id,
                    raw_id=raw_id_url,
                    title=title,
                    authors=authors,
                    published=published,
                    updated=updated,
                    summary=summary,
                    url=abs_url,
                    pdf_url=pdf_url,
                    version=version
                ))
            except Exception as e:
                errors.append(f"Error parsing entry: {e}")

        return candidates, errors
