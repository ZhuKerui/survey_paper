"""Canonical paper schema, optional CSV metadata, and paperId-based exports."""
import copy
import csv
from datetime import date
import io
import re
import unicodedata
import zipfile
from urllib.parse import urlparse

HEADERS = ['简称', '论文标题', '论文链接', 'paperId', 'abstract', 'citation number', 'date', 'relevance']
ALIASES = {
    'label': {'简称', '名称', 'label', 'name', 'alias'},
    'title': {'论文标题', '论文题目', '标题', 'title', 'paper title', 'paper_title'},
    'url': {'论文链接', '链接', 'url', 'link', 'paper url', 'paper_url'},
    'paperId': {'paperid', 'paper id', 'paper_id'},
    'abstract': {'abstract', '摘要'},
    'citationCount': {'citation number', 'citation_number', 'citationcount', 'citation', '被引量', '引用量'},
    'date': {'date', 'publicationdate', 'publication date', '发表日期', '日期'},
}
DISPLAY_FIELDS = {'label':'简称', 'title':'论文标题', 'url':'论文链接', 'paperId':'paperId',
                  'abstract':'摘要', 'citationCount':'被引量', 'date':'发表/修订日期'}
METADATA_KEYS = ('title', 'url', 'abstract', 'citationCount', 'date')


def metadata_missing(paper):
    return [key for key in METADATA_KEYS if paper.get(key) is None or
            isinstance(paper.get(key), str) and not paper[key].strip()]


def merge_metadata(*records):
    """Union partial API/canonical records without nulls erasing known values."""
    result = {}
    for record in records:
        for key in ('paperId', 'title', 'url', 'abstract', 'citationCount', 'referenceCount', 'publicationDate', 'externalIds'):
            value = (record or {}).get(key)
            if key == 'publicationDate':
                value = value or (record or {}).get('date')
                if value and result.get(key):
                    value = max(value, result[key])
            if value is not None and value != '' and not (isinstance(value, str) and not value.strip()):
                result[key] = value
    return result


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
        if key == 'citationCount':
            if type(raw) is bool or not re.fullmatch(r'\d+', str(raw).strip()):
                raise ValueError('citation number 必须是非负整数。')
            paper[key] = int(raw)
        else:
            if not isinstance(raw, str):
                raise ValueError(f'{DISPLAY_FIELDS[key]} 必须是文本。')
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
    """Never fabricate unavailable abstracts, dates, counts, or identities."""
    record, supplied = record or {}, supplied or {}
    old = copy.deepcopy(existing or {})
    paper_id = record.get('paperId') or supplied.get('paperId') or old.get('paperId')
    if not isinstance(paper_id, str) or not paper_id:
        raise ValueError('论文尚未取得 paperId，不能完成导入。')
    paper = {**old, 'paperId':paper_id}
    for key in ('label', 'title', 'url', 'abstract', 'citationCount', 'referenceCount', 'date'):
        api_value = record.get('publicationDate') if key == 'date' else record.get(key)
        if key == 'title' and api_value:
            paper[key] = api_value
        elif key in supplied and supplied[key] is not None and supplied[key] != '':
            paper[key] = supplied[key]
        elif api_value is not None and api_value != '':
            paper[key] = api_value
        else:
            paper.setdefault(key, None if key in ('citationCount', 'referenceCount') else '')
    # Retain a supplied later revision date; collection time is never a paper date.
    dates = [x for x in (paper.get('date'), record.get('publicationDate')) if isinstance(x, str) and x]
    paper['date'] = max(dates, default='')
    paper['label'] = paper.get('label') or paper.get('title') or paper_id
    paper['url'] = paper.get('url') or 'https://www.semanticscholar.org/paper/' + paper_id
    paper['imported'] = bool(imported or old.get('imported'))
    paper.setdefault('references', None)
    paper.setdefault('citations', None)
    paper.setdefault('coverage', {})
    paper.setdefault('sources', [])
    paper.setdefault('assessment', None)
    paper['metadataMissing'] = [key for key in DISPLAY_FIELDS if paper.get(key) is None or paper.get(key) == '']
    if paper['imported']:
        paper['relevance'] = 1.0
    else:
        paper['relevance'] = relevance(paper)
    return paper


def relevance(paper):
    if paper.get('imported'):
        return 1.0
    verdict = paper.get('assessment') or {}
    votes = verdict.get('votes')
    if votes and votes.get('valid', 0) > 0:
        return votes['relevant'] / votes['valid']
    if type(verdict.get('relevant')) is bool and not verdict.get('error'):
        return float(verdict['relevant'])
    return None


def accepted(paper):
    if paper.get('imported'):
        return True
    verdict = paper.get('assessment') or {}
    if verdict.get('error'):
        return False
    return verdict.get('reviewAccepted', verdict.get('relevant')) is True


def csv_text(rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n', quoting=csv.QUOTE_ALL)
    writer.writerows(rows)
    return '\ufeff' + buffer.getvalue()


def internal_edges(papers, ids=None):
    ids = {p['paperId'] for p in papers} if ids is None else set(ids)
    edges = set()
    for paper in papers:
        source = paper['paperId']
        for target in paper.get('references') or []:
            if target in ids and target != source:
                edges.add((source, target))
        for citing in paper.get('citations') or []:
            if citing in ids and citing != source:
                edges.add((citing, source))
    return edges


def export_bundle(papers):
    if len({p['paperId'] for p in papers}) != len(papers):
        raise ValueError('导出清单中存在重复 paperId。')
    edges = internal_edges(papers)
    rows = [HEADERS]
    for paper in papers:
        rate = relevance(paper)
        rows.append([paper.get('label', ''), paper.get('title', ''), paper.get('url', ''), paper['paperId'],
                     paper.get('abstract') or '', paper.get('citationCount') if paper.get('citationCount') is not None else '',
                     paper.get('date') or '', f'{100 * rate:.1f}'.rstrip('0').rstrip('.') + '%' if rate is not None else ''])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('papers.csv', csv_text(rows).encode('utf-8'))
        archive.writestr('citations.csv', csv_text([['source', 'target'], *sorted(edges)]).encode('utf-8'))
    return buffer.getvalue(), len(edges)
