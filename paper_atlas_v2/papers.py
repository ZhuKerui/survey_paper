"""Parse paper inputs and retain legacy model, filter and export entry points."""
import csv
from datetime import date
import io
import re
import unicodedata
from urllib.parse import urlparse

from .paper import Paper, DISPLAY_FIELDS, METADATA_KEYS
from .links import _other_link_key, other_links, download_links

# Preserve existing imports while implementations live in focused modules.
from .filters import export_filters, prefilter_filters, prefilter_groups, without_author_filter
from .exports import HEADERS, META_HEADERS, csv_text, internal_edges, pdf_filenames, export_bundle

ALIASES = {
    'label': {'简称', '名称', 'label', 'name', 'alias'},
    'title': {'论文标题', '论文题目', '标题', 'title', 'paper title', 'paper_title'},
    'url': {'论文链接', '链接', 'url', 'link', 'paper url', 'paper_url'},
    'otherLinks': {'其他链接', '其它链接', 'otherlinks', 'other links', 'other_links'},
    'paperId': {'paperid', 'paper id', 'paper_id'},
    'abstract': {'abstract', '摘要'},
    'citationCount': {'citation number', 'citation_number', 'citationcount', 'citation', '被引量', '引用量'},
    'date': {'date', 'publicationdate', 'publication date', '发表日期', '日期'},
    'venue': {'venue', '发表来源', '发表场所', '会议', '期刊', '会议/期刊'},
}


def metadata_missing(paper):
    """Compatibility wrapper; new code uses Paper.missing_metadata()."""
    return Paper.coerce(paper).missing_metadata()


def merge_metadata(*records):
    """Compatibility wrapper for partial API record merging."""
    return Paper.merge_metadata(*records)


def title_key(title):
    return ''.join(c for c in unicodedata.normalize('NFKC', title).casefold() if c.isalnum())


def input_paper(value):
    if not isinstance(value, dict):
        raise ValueError('论文输入必须是对象。')
    paper = {}
    for key, aliases in ALIASES.items():
        raw = next((v for k, v in value.items() if str(k).strip().casefold() in aliases), None)
        if raw is None or raw == '':
            continue
        if key == 'otherLinks':
            values = raw.splitlines() if isinstance(raw, str) else raw
            if not isinstance(values, list) or any(not isinstance(link, str) or
                    link.strip() and _other_link_key(link) is None for link in values):
                raise ValueError('其他链接必须是非 Semantic Scholar 的 http 或 https 链接，每行一个。')
            paper[key] = other_links({'otherLinks':values})
        elif key == 'citationCount':
            if type(raw) is bool or not re.fullmatch(r'\d+', str(raw).strip()):
                raise ValueError('citation number 必须是非负整数。')
            paper[key] = int(raw)
        else:
            if not isinstance(raw, str):
                raise ValueError(f'{DISPLAY_FIELDS.get(key, key)} 必须是文本。')
            paper[key] = raw.strip()
    if not paper.get('title') or len(paper['title']) > 2000:
        raise ValueError('论文标题必填，最多 2000 字符。')
    if paper.get('date'):
        try:
            date.fromisoformat(paper['date'])
        except ValueError:
            raise ValueError('date 必须是有效的 YYYY-MM-DD 论文日期。') from None
    if re.fullmatch(r'[a-fA-F0-9]{40}', paper.get('paperId', '')):
        paper['paperId'] = paper['paperId'].lower()
    if paper.get('url') and urlparse(paper['url']).scheme not in ('http', 'https'):
        raise ValueError('论文链接必须使用 http 或 https。')
    if len(paper.get('paperId', '')) > 1000 or len(paper.get('abstract', '')) > 200000:
        raise ValueError('paperId 或摘要过长。')
    return paper


def parse_csv(text):
    if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 5_000_000:
        raise ValueError('CSV 必须非空且不超过 5 MB。')
    text = text.lstrip('\ufeff')
    try:
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text, newline=''), dialect, strict=True)
        headers = next(reader)
        if not any(h.strip().casefold() in ALIASES['title'] for h in headers):
            raise ValueError('CSV 缺少“论文标题”或 title 列。')
        rows = []
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            try:
                paper = input_paper(dict(zip(headers, cells)))
            except ValueError as exc:
                raise ValueError(f'CSV 第 {reader.line_num} 行：{exc}') from None
            rows.append(paper)
            if len(rows) > 1000:
                raise ValueError('一次最多导入 1000 篇论文。')
    except (csv.Error, StopIteration):
        raise ValueError('CSV 格式无效，请检查表头、引号和分隔符。') from None
    if not rows:
        raise ValueError('CSV 中没有论文。')
    return rows


def identifier_from_url(url):
    parsed = urlparse(url or '')
    host, path = (parsed.hostname or '').lower(), parsed.path
    if host in ('semanticscholar.org', 'www.semanticscholar.org'):
        match = re.search(r'/paper/(?:[^/]+/)?([a-fA-F0-9]{40})/?$', path)
        return match[1] if match else None
    if host in ('arxiv.org', 'www.arxiv.org', 'export.arxiv.org'):
        match = re.fullmatch(r'/(?:abs|pdf)/(.+?)(?:\.pdf)?/?', path)
        return 'ARXIV:' + re.sub(r'v\d+$', '', match[1]) if match else None
    if host in ('doi.org', 'dx.doi.org') and path.startswith('/10.'):
        return 'DOI:' + path[1:]
    return None


def canonical_paper(record, supplied=None, existing=None, imported=False):
    """Compatibility factory returning a dict-compatible Paper instance."""
    return Paper.from_sources(record, supplied, existing, imported)


def relevance(paper):
    """Compatibility wrapper; relevance is managed by the Paper model."""
    return Paper.coerce(paper).relevance


def accepted(paper, threshold=0):
    """Compatibility wrapper for the strict relevance threshold."""
    return Paper.coerce(paper).accepted(threshold)


def matches_export(paper, filters):
    """Compatibility wrapper for the model's combined export conditions."""
    return Paper.coerce(paper).matches_export(filters)
