"""Build portable paper filenames and consistent CSV/JSON/BibTeX exports in a ZIP."""
import csv
import io
import json
import re
import unicodedata
import zipfile

from .paper import Paper
from .links import download_links

HEADERS = ['简称', '论文标题', 'paperId', 'abstract']
META_HEADERS = ['简称', '论文标题', '论文链接', 'paperId', 'citation number', 'date', 'relevance']
BIBTEX_HEADER = re.compile(
    r'^@(?P<kind>[a-zA-Z][\w-]*|\[[^\]\r\n]*\])\s*[{(]\s*(?P<key>[^\s,{}()"#%=]+)\s*,')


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


def pdf_filenames(papers):
    """Allocate portable, unique basenames in the frozen paper order."""
    names, used = {}, set()
    for value in papers:
        paper = Paper.coerce(value)
        name = unicodedata.normalize('NFC', paper.label or paper.paper_id or 'paper')
        name = ''.join('_' if c in '<>:"/\\|?*' or unicodedata.category(c).startswith('C') else c
                       for c in name).strip(' .')
        name = re.sub(r'\.pdf$', '', name, flags=re.IGNORECASE).strip(' .')
        name = name.encode('utf-8')[:180].decode('utf-8', errors='ignore').rstrip(' .') or 'paper'
        if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', name.split('.')[0], re.IGNORECASE):
            name = '_' + name
        filename, suffix = name + '.pdf', 2
        while filename.casefold() in used:
            filename = f'{name} ({suffix}).pdf'
            suffix += 1
        used.add(filename.casefold())
        names[paper.paper_id] = filename
    return names


def bibtex_text(papers):
    """Combine upstream entries and resolve key collisions in the export only."""
    entries = []
    for paper in papers:
        bibtex = paper.bibtex
        if not isinstance(bibtex, str):
            continue
        entry = bibtex.strip()
        header = BIBTEX_HEADER.match(entry)
        if header and header['kind'].lower() not in ('comment', 'preamble', 'string'):
            entries.append((entry, header))

    reserved_keys = {header['key'].casefold() for _, header in entries}
    next_suffix, output = {}, []
    for entry, header in entries:
        key = header['key']
        folded_key = key.casefold()
        suffix = next_suffix.get(folded_key)
        if suffix is not None:
            while f'{key}-{suffix}'.casefold() in reserved_keys:
                suffix += 1
            key = f'{key}-{suffix}'
            reserved_keys.add(key.casefold())
            entry = entry[:header.start('key')] + key + entry[header.end('key'):]
        next_suffix[folded_key] = 2 if suffix is None else suffix + 1
        # Semantic Scholar can put a list of publication types in the entry header.
        if header['kind'].startswith('[') or header['kind'] == 'None':
            entry = entry[:header.start('kind')] + 'misc' + entry[header.end('kind'):]
        output.append(entry)
    return '\n\n'.join(output) + '\n' if output else ''


def export_bundle(papers, filters=None, pdf_files=None, output=None, *, extraction=None):
    papers = [Paper.coerce(p) for p in papers]
    if len({p.paper_id for p in papers}) != len(papers):
        raise ValueError('导出清单中存在重复 paperId。')
    edges = internal_edges(papers)
    filters = filters or {}
    score_fields = (['AI 筛选标题', 'AI 筛选任务 ID'] if filters.get('filterLevel') == 'ai' else [])
    rows, meta_rows, downloads = [HEADERS], [META_HEADERS + score_fields], []
    for paper in papers:
        rate = paper.export_relevance(filters)
        identity = {'简称':paper.label, '论文标题':paper.title}
        rows.append([*identity.values(), paper.paper_id, paper.abstract or ''])
        meta_rows.append([*identity.values(), paper.url, paper.paper_id,
                          paper.citation_count if paper.citation_count is not None else '',
                          paper.date or '', f'{100 * rate:.1f}'.rstrip('0').rstrip('.') + '%' if rate is not None else ''])
        if score_fields:
            meta_rows[-1].extend([filters['filterTitle'], filters['filterTaskId']])
        downloads.append({**identity, '论文链接':paper.url, 'paperId':paper.paper_id,
                          '其他链接':download_links(paper)})
    buffer = io.BytesIO() if output is None else None
    with zipfile.ZipFile(buffer if output is None else output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('papers.csv', csv_text(rows).encode('utf-8'))
        archive.writestr('papers_meta.csv', csv_text(meta_rows).encode('utf-8'))
        archive.writestr('papers_download.json', (json.dumps(downloads, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        archive.writestr('citations.csv', csv_text([['source', 'target'], *sorted(edges)]).encode('utf-8'))
        archive.writestr('papers.bib', bibtex_text(papers).encode('utf-8'))
        if extraction is not None:
            archive.writestr('paper-atlas-extraction.json', json.dumps(extraction, ensure_ascii=False, allow_nan=False).encode('utf-8'))
        for filename, path in (pdf_files or {}).items():
            archive.write(path, 'papers/' + filename)
    return buffer.getvalue() if buffer is not None else None, len(edges)
