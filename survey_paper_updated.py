import json
import logging
import os
import random
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

import openai
from tqdm import tqdm

from semanticscholar import SemanticScholar
from semanticscholar.Paper import Paper

logger = logging.getLogger(__name__)


DEFAULT_S2_VENUES = [
    "Conference on Empirical Methods in Natural Language Processing",
    "Annual Meeting of the Association for Computational Linguistics",
    "AAAI Conference on Artificial Intelligence",
    "International Conference on Learning Representations",
    "International Conference on Machine Learning",
    "Neural Information Processing Systems",
    "North American Chapter of the Association for Computational Linguistics",
]

DEFAULT_S2_FIELDS = [
    "paperId",
    "title",
    "abstract",
    "year",
    "authors",
    "citationCount",
    "venue",
    "url",
    "externalIds",
]

TRANSIENT_S2_ERROR_NAMES = {
    "InternalServerErrorException",
    "ServiceUnavailableException",
    "GatewayTimeoutException",
    "TooManyRequestsException",
    "ConnectionError",
    "TimeoutError",
}

FATAL_S2_ERROR_NAMES = {
    "BadQueryParametersException",
    "ObjectNotFoundException",
    "BadRequestException",
}


def search_arxiv(query: str, start: int = 0, max_results: int = 50) -> str:
    """
    Takes a search query string and returns the arXiv API results in XML format.
    """
    query = query.replace('"', "%22")
    safe_query = "+AND+".join("all:" + urllib.parse.quote(word) for word in query.split())
    print(f"Searching arXiv for: {safe_query}")

    url = (
        "http://export.arxiv.org/api/query?"
        f"search_query={safe_query}&start={start}&max_results={max_results}"
        "&sortBy=submittedDate&sortOrder=descending"
    )

    with urllib.request.urlopen(url) as response:
        return response.read().decode("utf-8")


def extract_total_results(xml_file_path: str) -> int | None:
    tree = ET.parse(xml_file_path)
    root = tree.getroot()
    ns = {"opensearch": "http://a9.com/-/spec/opensearch/1.1/"}

    total_results_elem = root.find("opensearch:totalResults", ns)

    if total_results_elem is not None:
        total_results = int(total_results_elem.text)
        print(f"Total Results: {total_results}")
        return total_results

    print("Could not find the opensearch:totalResults field.")
    return None


def convert_arxiv_xml_to_json(xml_file_path: str) -> list[dict[str, Any]]:
    tree = ET.parse(xml_file_path)
    root = tree.getroot()
    ns = {"atom": "http://www.w3.org/2005/Atom"}

    papers = []

    for entry in root.findall("atom:entry", ns):
        title_elem = entry.find("atom:title", ns)
        title = title_elem.text.strip() if title_elem is not None and title_elem.text else ""

        summary_elem = entry.find("atom:summary", ns)
        summary = summary_elem.text.strip() if summary_elem is not None and summary_elem.text else ""

        published_elem = entry.find("atom:published", ns)
        published = published_elem.text if published_elem is not None and published_elem.text else ""

        authors = []
        for author in entry.findall("atom:author", ns):
            name_elem = author.find("atom:name", ns)
            if name_elem is not None and name_elem.text:
                authors.append(name_elem.text)

        link = ""
        for link_elem in entry.findall("atom:link", ns):
            if link_elem.get("type") == "text/html" or link_elem.get("rel") == "alternate":
                link = link_elem.get("href") or ""
                break

        papers.append(
            {
                "title": title,
                "authors": authors,
                "published": published,
                "summary": summary,
                "link": link,
            }
        )

    print(f"Successfully converted {len(papers)} entries to JSON format.")
    return papers


def comprehensive_search(query: str, batch_size: int = 50) -> list[dict[str, Any]]:
    start = 0
    papers = []
    total_results = 1

    while start < total_results:
        xml_data = search_arxiv(query, start=start, max_results=batch_size)

        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix="_arxiv_results.xml", delete=False
        ) as temp_file:
            temp_file.write(xml_data)
            temp_path = temp_file.name

        try:
            parsed_total = extract_total_results(temp_path)
            if parsed_total is None:
                break
            total_results = parsed_total
            papers.extend(convert_arxiv_xml_to_json(temp_path))
        finally:
            try:
                os.remove(temp_path)
            except OSError:
                pass

        start += batch_size

    return papers


# For each paper in papers, we can use the OpenAI API to judge if the paper is relevant to our survey topic.
def is_paper_relevant(paper_title: str, paper_abstract: str | None, user_interest: str) -> tuple[bool, str]:
    client = openai.OpenAI()
    paper_abstract = paper_abstract or ""

    response = client.chat.completions.create(
        model="gpt-5-nano",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are an expert researcher in AI and machine learning. "
                    "Your task is to determine whether academic papers are relevant "
                    "to a specific user interest."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Given the following paper title and summary, determine whether it "
                    f"is relevant to the user interest: '{user_interest}'.\n\n"
                    f"Title: {paper_title}\n"
                    f"Abstract: {paper_abstract}\n\n"
                    "Is this paper relevant to the user interest? Answer with 'Yes' or 'No', "
                    "then give a brief explanation."
                ),
            },
        ],
    )

    answer = response.choices[0].message.content.strip()
    return "yes" in answer.lower(), answer


def collect_by_query_and_judge_relevance(
    queries: list[str], user_interest: str, batch_size: int = 50
) -> list[dict[str, Any]]:
    papers = []
    for query in queries:
        papers.extend(comprehensive_search(query, batch_size=batch_size))

    title2paper = {paper["title"]: paper for paper in papers if paper.get("title")}
    papers = list(title2paper.values())

    paper_collection = []
    for paper in tqdm(papers, desc="Processing papers"):
        is_relevant, relevance_reason = is_paper_relevant(
            paper.get("title", ""), paper.get("summary", ""), user_interest
        )
        paper_collection.append(
            {
                "paper": paper,
                "relevant": is_relevant,
                "explanation": relevance_reason,
            }
        )
    return paper_collection


def make_semantic_scholar_client(
    api_key: str | None = None,
    timeout: int = 60,
    retry: bool = True,
) -> SemanticScholar:
    """
    Create a Semantic Scholar client.

    Prefer setting the key outside the code:
        export SEMANTIC_SCHOLAR_API_KEY="..."
    """
    resolved_api_key = api_key or os.getenv("SEMANTIC_SCHOLAR_API_KEY")
    kwargs: dict[str, Any] = {"timeout": timeout, "retry": retry}
    if resolved_api_key:
        kwargs["api_key"] = resolved_api_key

    try:
        return SemanticScholar(**kwargs)
    except TypeError:
        # Fallback for older semanticscholar package versions that may not accept
        # timeout/retry keyword arguments.
        kwargs.pop("timeout", None)
        kwargs.pop("retry", None)
        return SemanticScholar(**kwargs)


def _is_transient_semantic_scholar_error(exc: Exception) -> bool:
    return exc.__class__.__name__ in TRANSIENT_S2_ERROR_NAMES or isinstance(
        exc, (TimeoutError, ConnectionError)
    )


def _is_fatal_semantic_scholar_error(exc: Exception) -> bool:
    return exc.__class__.__name__ in FATAL_S2_ERROR_NAMES


def _retry_sleep(attempt: int, sleep_base: float = 2.0, sleep_cap: float = 60.0) -> float:
    wait_seconds = min(sleep_cap, sleep_base * (2**attempt)) + random.uniform(0, 1.5)
    time.sleep(wait_seconds)
    return wait_seconds


def search_semantic_scholar_papers_safe(
    sch: SemanticScholar,
    query: str,
    *,
    year: str = "2024-",
    venue: list[str] | None = None,
    fields_of_study: list[str] | None = None,
    fields: list[str] | None = None,
    limit: int = 100,
    max_retries: int = 5,
) -> list[Paper]:
    """
    Search Semantic Scholar and return a concrete list of papers.

    The original crash happened while lazily iterating PaginatedResults. This helper
    materializes the result inside retry handling, so transient Semantic Scholar 500s
    and rate-limit errors do not kill the whole collection run.
    """
    venue = venue or DEFAULT_S2_VENUES
    fields_of_study = fields_of_study or ["Computer Science"]
    fields = fields or DEFAULT_S2_FIELDS

    for attempt in range(max_retries):
        try:
            page = sch.search_paper(
                query=query,
                year=year,
                venue=venue,
                fields_of_study=fields_of_study,
                fields=fields,
                limit=limit,
            )
            return list(page)

        except Exception as exc:
            if _is_fatal_semantic_scholar_error(exc):
                logger.warning("Skipping bad Semantic Scholar query %r: %s", query, exc)
                return []

            if _is_transient_semantic_scholar_error(exc):
                wait_seconds = _retry_sleep(attempt)
                logger.warning(
                    "Semantic Scholar transient error for query %r "
                    "on attempt %d/%d: %s. Retrying after %.1fs.",
                    query,
                    attempt + 1,
                    max_retries,
                    exc,
                    wait_seconds,
                )
                continue

            raise

    logger.error("Giving up on Semantic Scholar query after %d retries: %r", max_retries, query)
    return []


def get_semantic_scholar_paper_safe(
    sch: SemanticScholar,
    paper_id: str,
    *,
    fields: list[str] | None = None,
    max_retries: int = 5,
) -> Paper | None:
    fields = fields or [
        "paperId",
        "title",
        "abstract",
        "citationCount",
        "citations.paperId",
        "citations.title",
        "citations.abstract",
        "citations.year",
        "citations.authors",
        "citations.citationCount",
        "citations.venue",
        "citations.url",
    ]

    for attempt in range(max_retries):
        try:
            return sch.get_paper(paper_id, fields=fields)

        except Exception as exc:
            if _is_fatal_semantic_scholar_error(exc):
                logger.warning("Skipping Semantic Scholar paper %r: %s", paper_id, exc)
                return None

            if _is_transient_semantic_scholar_error(exc):
                wait_seconds = _retry_sleep(attempt)
                logger.warning(
                    "Semantic Scholar transient error for paper %r "
                    "on attempt %d/%d: %s. Retrying after %.1fs.",
                    paper_id,
                    attempt + 1,
                    max_retries,
                    exc,
                    wait_seconds,
                )
                continue

            raise

    logger.error("Giving up on Semantic Scholar paper after %d retries: %r", max_retries, paper_id)
    return None


def collect_citations_and_judge_relevance(
    paper_ids: list[str],
    user_interest: str,
    *,
    api_key: str | None = None,
    sleep_between_requests: float = 1.1,
) -> list[dict[str, Any]]:
    sch = make_semantic_scholar_client(api_key=api_key)
    citations: list[Paper] = []

    for paper_id in paper_ids:
        paper = get_semantic_scholar_paper_safe(sch, paper_id)
        if paper is None:
            continue

        print(getattr(paper, "title", ""))
        print(getattr(paper, "citationCount", ""))
        citations.extend(getattr(paper, "citations", []) or [])

        if sleep_between_requests > 0:
            time.sleep(sleep_between_requests)

    title2citation = {
        citation.title: citation
        for citation in citations
        if getattr(citation, "title", None)
    }
    citations = list(title2citation.values())

    paper_collection = []
    for citation in tqdm(citations, desc="Processing citations"):
        is_relevant, relevance_reason = is_paper_relevant(
            getattr(citation, "title", "") or "",
            getattr(citation, "abstract", "") or "",
            user_interest,
        )
        paper_collection.append(
            {
                "paper": citation,
                "relevant": is_relevant,
                "explanation": relevance_reason,
            }
        )
    return paper_collection


def collect_by_query_and_judge_relevance_via_semanticscholar(
    queries: list[str],
    user_interest: str,
    year: str = "2024-",
    nlp_specific: bool = True,
    *,
    api_key: str | None = None,
    limit: int = 100,
    max_retries: int = 5,
    sleep_between_queries: float = 1.1,
) -> list[dict[str, Any]]:
    sch = make_semantic_scholar_client(api_key=api_key)

    venue = list(DEFAULT_S2_VENUES)
    if not nlp_specific:
        venue.append("arXiv.org")

    papers: list[Paper] = []
    for query in queries:
        query_papers = search_semantic_scholar_papers_safe(
            sch,
            query,
            year=year,
            venue=venue,
            fields_of_study=["Computer Science"],
            limit=limit,
            max_retries=max_retries,
        )
        papers.extend(query_papers)

        if sleep_between_queries > 0:
            time.sleep(sleep_between_queries)

    title2paper = {
        paper.title: paper
        for paper in papers
        if getattr(paper, "title", None)
    }
    papers = list(title2paper.values())

    paper_collection = []
    for paper in tqdm(papers, desc="Processing papers"):
        is_relevant, relevance_reason = is_paper_relevant(
            getattr(paper, "title", "") or "",
            getattr(paper, "abstract", "") or "",
            user_interest,
        )
        paper_collection.append(
            {
                "paper": paper,
                "relevant": is_relevant,
                "explanation": relevance_reason,
            }
        )
    return paper_collection


def get_original_url(doi: str) -> str:
    doi_url = f"https://doi.org/{doi}"

    try:
        req = urllib.request.Request(doi_url)
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)")

        with urllib.request.urlopen(req) as response:
            return response.geturl()
    except Exception as e:
        return f"查询失败: {e}"
