"""CSV import/export and compatibility functions for the Paper domain model."""
import csv
from datetime import date
import io
import json
import re
import unicodedata
import zipfile
from urllib.parse import urlparse

from .paper import Paper, DISPLAY_FIELDS, METADATA_KEYS
from .links import _other_link_key, other_links, download_links

HEADERS = ['简称', '论文标题', 'paperId', 'abstract']
META_HEADERS = ['简称', '论文标题', '论文链接', 'paperId', 'citation number', 'date', 'relevance']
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


def export_filters(params):
    """Validate and normalize export criteria, including defaults for old tasks."""
    threshold = params.get('relevanceThreshold', 0)
    if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
        raise ValueError('relevance threshold 必须是 0–1 之间的有限数值。')
    return {'relevanceThreshold':threshold, **prefilter_filters(params)}


def prefilter_filters(params):
    """Metadata-only criteria shared by prefiltering, AI candidate selection and export."""
    if not isinstance(params, dict):
        raise ValueError('预筛选条件必须是对象。')
    scope = {}
    if 'includeImported' in params:
        if type(params['includeImported']) is not bool:
            raise ValueError('包括导入 paper 必须是布尔值。')
        scope['includeImported'] = params['includeImported']
    if 'groups' in params:
        groups = params['groups']
        if not isinstance(groups, list) or not groups:
            raise ValueError('预筛选至少需要一个条件组。')
        result = []
        for index, group in enumerate(groups, 1):
            try:
                if not isinstance(group, dict) or 'groups' in group or 'includeImported' in group:
                    raise ValueError('条件组必须是对象，且不能嵌套条件组或包含全局选项。')
                result.append(prefilter_filters(group))
            except ValueError as exc:
                raise ValueError(f'条件组 {index}：{exc}') from None
        return {**scope, 'groups':result}
    # Retain the flat shape for legacy callers and frozen tasks.
    result = {}
    for key, label in (('minCitations', '最少引用量'), ('minLastAuthorCitations', '末位作者最少累计引用量')):
        minimum = params.get(key)
        if minimum is not None and (type(minimum) is not int or minimum < 0 or
                key == 'minLastAuthorCitations' and minimum > 2**53-1):
            raise ValueError(f'{label}必须是非负整数，或留空表示不限。')
        result[key] = minimum
    for key, label in (('dateFrom', '开始日期'), ('dateTo', '结束日期')):
        value = params.get(key, '')
        if not isinstance(value, str):
            raise ValueError(f'{label} 必须是 YYYY-MM-DD 或留空。')
        if value:
            try:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                    raise ValueError()
                date.fromisoformat(value)
            except ValueError:
                raise ValueError(f'{label} 必须是有效的 YYYY-MM-DD 日期。') from None
        result[key] = value
    if result['dateFrom'] and result['dateTo'] and result['dateFrom'] > result['dateTo']:
        raise ValueError('开始日期不能晚于结束日期。')
    for key, default, label in (('allowEmptyDate', True, '允许日期为空'), ('requireAbstract', False, '摘要非空'),
                                ('requirePdf', False, 'PDF provided')):
        value = params.get(key, default)
        if type(value) is not bool:
            raise ValueError(f'{label} 必须是布尔值。')
        result[key] = value
    venues = params.get('venues', [])
    if not isinstance(venues, list) or any(not isinstance(value, str) or not value.strip() for value in venues):
        raise ValueError('venue 必须是非空文本组成的列表；空列表表示不限。')
    result['venues'] = list(dict.fromkeys(value.strip() for value in venues))
    return {**scope, **result}


def prefilter_groups(filters):
    """Read normalized grouped criteria or a legacy single group."""
    return filters['groups'] if 'groups' in filters else [filters]


def without_author_filter(filters):
    """Defer author checks in every OR branch until metrics have been resolved."""
    if 'groups' in filters:
        return {**filters, 'groups':[{**group, 'minLastAuthorCitations':None}
                                     for group in filters['groups']]}
    return {**filters, 'minLastAuthorCitations':None}


def matches_export(paper, filters):
    """Compatibility wrapper for the model's combined export conditions."""
    return Paper.coerce(paper).matches_export(filters)


def csv_text(rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n', quoting=csv.QUOTE_ALL)
    writer.writerows(rows)
    return '\ufeff' + buffer.getvalue()


def internal_edges(papers, ids=None):
    papers = [Paper.coerce(p) for p in papers]
    ids = {p.paper_id for p in papers} if ids is None else set(ids)
    edges = set()
    for paper in papers:
        source = paper.paper_id
        for target in paper.references or []:
            if target in ids and target != source:
                edges.add((source, target))
        for citing in paper.citations or []:
            if citing in ids and citing != source:
                edges.add((citing, source))
    return edges


def export_bundle(papers, filters=None):
    papers = [Paper.coerce(p) for p in papers]
    if len({p.paper_id for p in papers}) != len(papers):
        raise ValueError('导出清单中存在重复 paperId。')
    edges = internal_edges(papers)
    rows, meta_rows, downloads = [HEADERS], [META_HEADERS], []
    for paper in papers:
        rate = paper.export_relevance(filters or {})
        identity = {'简称':paper.label, '论文标题':paper.title}
        rows.append([*identity.values(), paper.paper_id, paper.abstract or ''])
        meta_rows.append([*identity.values(), paper.url, paper.paper_id,
                          paper.citation_count if paper.citation_count is not None else '',
                          paper.date or '', f'{100 * rate:.1f}'.rstrip('0').rstrip('.') + '%' if rate is not None else ''])
        downloads.append({**identity, '论文链接':paper.url, 'paperId':paper.paper_id,
                          '其他链接':download_links(paper)})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('papers.csv', csv_text(rows).encode('utf-8'))
        archive.writestr('papers_meta.csv', csv_text(meta_rows).encode('utf-8'))
        archive.writestr('papers_download.json', (json.dumps(downloads, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        archive.writestr('citations.csv', csv_text([['source', 'target'], *sorted(edges)]).encode('utf-8'))
    return buffer.getvalue(), len(edges)
