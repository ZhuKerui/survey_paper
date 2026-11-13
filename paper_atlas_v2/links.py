"""Recorded paper links and stable external identifier URLs; no network access."""
import re
from urllib.parse import quote, unquote, urlparse


_ARXIV_ID = re.compile(r'(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z0-9.-]*/\d{7})(?:v\d+)?')
_ACL_ID = re.compile(r'(?:\d{4}\.[a-z0-9]+-[a-z0-9-]+\.\d+|[a-z]\d{2}-\d{4})', re.IGNORECASE)


def http_url(value):
    """Validate a recorded absolute HTTP(S) URL without requesting it."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if '\\' in value or re.search(r'\s', value):
        return None
    try:
        parsed = urlparse(value)
        if (parsed.scheme in ('http', 'https') and parsed.hostname and
                parsed.username is None and parsed.password is None and
                (parsed.port is None or 0 <= parsed.port <= 65535)):
            return value
    except ValueError:
        pass
    return None


def _arxiv_id(value):
    value = re.sub(r'^arxiv:', '', value, flags=re.IGNORECASE)
    return value if _ARXIV_ID.fullmatch(value) else None


def _pdf_key(url):
    """Deduplicate arXiv aliases and ordinary PDF URLs, retaining query strings."""
    parsed = urlparse(url)
    host = parsed.hostname.lower().rstrip('.').removeprefix('www.')
    path = parsed.path
    if host in ('arxiv.org', 'export.arxiv.org') and path.startswith('/pdf/'):
        identifier = re.sub(r'\.pdf$', '', unquote(path[5:]).rstrip('/'), flags=re.IGNORECASE)
        if _arxiv_id(identifier):
            return 'arxiv', identifier
    port = parsed.port if parsed.port not in (80, 443) else None
    return host, port, path or '/', parsed.params, parsed.query


def pdf_candidates(paper):
    """Derive PDF candidates from recorded data only; never change the paper."""
    candidates, seen = [], set()

    def add(url, source, inferred):
        url = http_url(url)
        if url is None:
            return
        key = _pdf_key(url)
        if key not in seen:
            seen.add(key)
            candidates.append({'url':url, 'source':source, 'inferred':inferred})

    original = paper.get('openAccessPdf')
    if isinstance(original, dict):
        add(original.get('url'), 'semanticScholar', False)
    links = paper.get('otherLinks') or []
    if isinstance(links, str):
        links = links.splitlines()
    elif not isinstance(links, list):
        links = []
    links = [url for value in [paper.get('url'), *links] if (url := http_url(value))]
    arxiv_links, doi_links, acl_links = [], [], []
    for url in links:
        parsed = urlparse(url)
        host = parsed.hostname.lower().rstrip('.').removeprefix('www.')
        path = unquote(parsed.path).rstrip('/')
        arxiv_match = re.fullmatch(r'/(abs|pdf)/(.+)', path) if host in ('arxiv.org', 'export.arxiv.org') else None
        arxiv_id = _arxiv_id(re.sub(r'\.pdf$', '', arxiv_match[2], flags=re.IGNORECASE)) if arxiv_match else None
        if parsed.path.lower().endswith('.pdf') or arxiv_id and arxiv_match[1] == 'pdf':
            add(url, 'otherLinks', False)
        if arxiv_id:
            arxiv_links.append(arxiv_id)
        if host in ('doi.org', 'dx.doi.org'):
            doi_links.append(path.lstrip('/'))
        if host == 'aclanthology.org':
            acl_links.append(re.sub(r'\.pdf$', '', path.lstrip('/'), flags=re.IGNORECASE))

    external_ids = paper.get('externalIds')
    identifiers = {}
    if isinstance(external_ids, dict):
        for kind, value in external_ids.items():
            if isinstance(value, str) and value.strip():
                identifiers.setdefault(str(kind).casefold(), []).append(value.strip())
    for identifier in [*identifiers.get('arxiv', []), *arxiv_links]:
        if identifier := _arxiv_id(identifier):
            add('https://arxiv.org/pdf/' + identifier, 'arxiv', True)
    for doi in [*identifiers.get('doi', []), *doi_links]:
        doi = re.sub(r'^doi:\s*', '', doi, flags=re.IGNORECASE)
        match = re.fullmatch(r'10\.48550/arxiv\.(.+)', doi, flags=re.IGNORECASE)
        if match and (identifier := _arxiv_id(match[1])):
            add('https://arxiv.org/pdf/' + identifier, 'arxivDoi', True)
        match = re.fullmatch(r'10\.18653/v1/(.+)', doi, flags=re.IGNORECASE)
        if match and _ACL_ID.fullmatch(match[1]):
            add('https://aclanthology.org/' + match[1] + '.pdf', 'aclDoi', True)
    for identifier in [*identifiers.get('acl', []), *acl_links]:
        if _ACL_ID.fullmatch(identifier):
            add('https://aclanthology.org/' + identifier + '.pdf', 'acl', True)
    return candidates


def _other_link_key(value):
    """Accept HTTP(S) URLs outside Semantic Scholar and deduplicate common variants."""
    if not isinstance(value, str) or not value.strip() or re.search(r'\s', value.strip()):
        return None
    try:
        parsed = urlparse(value.strip())
        host = (parsed.hostname or '').lower().rstrip('.')
        if (parsed.scheme not in ('http', 'https') or not host or parsed.username is not None or
                parsed.password is not None or host == 'semanticscholar.org' or host.endswith('.semanticscholar.org')):
            return None
        host = host.removeprefix('www.')
        host = 'doi.org' if host == 'dx.doi.org' else host
        path = parsed.path.rstrip('/')
        port = parsed.port if parsed.port not in (80, 443) else None
        return host, port, path.casefold() if host == 'doi.org' else path, parsed.query
    except ValueError:
        return None


def _identifier_links(external_ids):
    for kind, identifier in external_ids.items():
        if not isinstance(identifier, (str, int)) or isinstance(identifier, bool):
            continue
        value = str(identifier).strip()
        kind = str(kind).casefold()
        if kind == 'doi' and re.fullmatch(r'10\.\d{4,9}/\S+', value):
            yield 'https://doi.org/' + quote(value, safe='/():;.-_~')
        elif kind == 'arxiv' and _ARXIV_ID.fullmatch(value):
            yield 'https://arxiv.org/abs/' + value
        elif kind in ('pubmed', 'pmid') and re.fullmatch(r'[0-9]+', value):
            yield 'https://pubmed.ncbi.nlm.nih.gov/' + value + '/'
        elif kind in ('pubmedcentral', 'pmcid') and re.fullmatch(r'(?:PMC)?[0-9]+', value, re.IGNORECASE):
            yield 'https://pmc.ncbi.nlm.nih.gov/articles/PMC' + re.sub(r'^PMC', '', value, flags=re.IGNORECASE) + '/'
        elif kind == 'acl' and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', value):
            yield 'https://aclanthology.org/' + value + '/'
        elif kind == 'dblp' and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_./-]*/[a-zA-Z0-9_.-]+', value):
            yield 'https://dblp.org/rec/' + value


def other_links(*records):
    """Collect recorded URLs and stable identifier links, without network requests."""
    links, seen = [], set()
    for record in records:
        record = record or {}
        pdf = record.get('openAccessPdf')
        external_ids = record.get('externalIds')
        external_ids = dict(external_ids) if isinstance(external_ids, dict) else {}
        identifier = record.get('paperId', '')
        if isinstance(identifier, str) and ':' in identifier:
            kind, value = identifier.split(':', 1)
            external_ids.setdefault(kind, value)
        extra = record.get('otherLinks') or []
        if isinstance(extra, str):
            extra = extra.splitlines()
        candidates = [record.get('url'), pdf.get('url') if isinstance(pdf, dict) else None,
                      *_identifier_links(external_ids), *(extra if isinstance(extra, list) else [])]
        for value in candidates:
            key = _other_link_key(value)
            if key is not None and key not in seen:
                links.append(value.strip())
                seen.add(key)
    return links


def download_links(paper):
    """Group deduplicated URLs by source, retaining every URL in an array."""
    sources = {'doi.org':'DOI', 'arxiv.org':'arXiv', 'export.arxiv.org':'arXiv',
               'pubmed.ncbi.nlm.nih.gov':'PubMed', 'pmc.ncbi.nlm.nih.gov':'PMC',
               'aclanthology.org':'ACL', 'dblp.org':'DBLP'}
    pdf = paper.get('openAccessPdf')
    pdf_key = _other_link_key(pdf.get('url')) if isinstance(pdf, dict) else None
    grouped = {}
    for link in other_links(paper):
        key = _other_link_key(link)
        source = sources.get(key[0])
        if source is None:
            source = 'PDF' if key == pdf_key or urlparse(link).path.lower().endswith('.pdf') else key[0]
        grouped.setdefault(source, []).append(link)
    return grouped
