"""Paper domain model with lossless support for the existing JSON/dict schema.

Raw upstream metadata remains a dictionary until ``Paper.from_sources`` converts
it. Persisted papers use ``from_dict`` instead: loading a snapshot must not merge
API fields, recalculate historical scores, or discard extension fields.
"""
from __future__ import annotations

from collections.abc import Mapping
import copy
from datetime import date as calendar_date
from typing import Any, ClassVar, Generic, TypeVar, overload

from .links import http_url, other_links, pdf_candidates

DISPLAY_FIELDS = {'label':'简称', 'title':'论文标题', 'url':'论文链接', 'paperId':'paperId',
                  'abstract':'摘要', 'citationCount':'被引量', 'date':'发表/修订日期'}
METADATA_KEYS = ('title', 'url', 'abstract', 'citationCount', 'date')
T = TypeVar('T')


class _Field(Generic[T]):
    """One typed attribute and one JSON key share the same underlying value."""
    def __init__(self, key: str, default: T):
        self.key, self.default = key, default

    def __set_name__(self, owner, name):
        if '_fields' not in owner.__dict__:
            owner._fields = dict(owner._fields)
        owner._fields[name] = self

    @overload
    def __get__(self, instance: None, owner=None) -> _Field[T]: ...

    @overload
    def __get__(self, instance: Paper, owner=None) -> T: ...

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        # Materialize defaults only when accessed, preserving untouched old JSON.
        if self.key not in instance:
            instance[self.key] = copy.deepcopy(self.default)
        return instance[self.key]

    def __set__(self, instance, value: T):
        instance[self.key] = value


class Paper(dict[str, Any]):
    """Canonical paper, compatible with dict access and standard JSON encoding.

    Attributes use snake_case while stored keys retain their original spelling.
    Unknown fields and explicit nulls survive loading/saving. Add a ``_Field``
    here to extend the schema; each paper gets its own mutable defaults.
    """
    _fields: ClassVar[dict[str, _Field]] = {}

    paper_id = _Field[str]('paperId', '')
    label = _Field[str]('label', '')
    title = _Field[str]('title', '')
    url = _Field[str]('url', '')
    abstract = _Field[str | None]('abstract', '')
    bibtex = _Field[str | None]('bibtex', None)
    citation_count = _Field[int | None]('citationCount', None)
    reference_count = _Field[int | None]('referenceCount', None)
    date = _Field[str | None]('date', '')
    venue = _Field[str | None]('venue', None)
    external_ids = _Field[dict[str, Any]]('externalIds', {})
    open_access_pdf = _Field[dict[str, Any] | None]('openAccessPdf', None)
    other_links = _Field[list[str]]('otherLinks', [])
    authors = _Field[list[dict[str, Any]] | None]('authors', None)
    first_author = _Field[dict[str, Any] | None]('firstAuthor', None)
    last_author = _Field[dict[str, Any] | None]('lastAuthor', None)
    imported = _Field[bool]('imported', False)
    references = _Field[list[str] | None]('references', None)
    citations = _Field[list[str] | None]('citations', None)
    coverage = _Field[dict[str, Any]]('coverage', {})
    sources = _Field[list[dict[str, str]]]('sources', [])
    assessment = _Field[dict[str, Any] | None]('assessment', None)
    provided = _Field[dict[str, Any]]('provided', {})
    metadata_missing = _Field[list[str]]('metadataMissing', [])
    stored_relevance = _Field[float | None]('relevance', None)

    def __init__(self, value: Mapping[str, Any] | None = None, **fields):
        super().__init__({} if value is None else value)
        for name, value in fields.items():
            key = self._fields[name].key if name in self._fields else name
            self[key] = value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> Paper:
        """Load an independent stored snapshot without normalizing its contents."""
        fields = copy.deepcopy(dict(value))
        fields.pop('fieldQueries', None)
        return cls(fields)

    def to_dict(self) -> dict[str, Any]:
        """Return an independent snapshot with the existing JSON field names."""
        return copy.deepcopy(dict(self))

    @classmethod
    def coerce(cls, value: Mapping[str, Any]) -> Paper:
        """Accept older dict callers without copying an existing Paper."""
        return value if isinstance(value, cls) else cls.from_dict(value)

    @staticmethod
    def merge_metadata(*records: Mapping[str, Any] | None) -> dict[str, Any]:
        """Merge partial API records, preserving known values and link sources."""
        result = {}
        for record in records:
            record = record or {}
            if 'authors' in record and (record['authors'] is not None or 'authors' not in result):
                result['authors'] = copy.deepcopy(record['authors'])
            for key in ('paperId', 'title', 'url', 'abstract', 'citationCount', 'referenceCount', 'publicationDate', 'venue'):
                value = record.get(key)
                if key == 'publicationDate':
                    value = value or record.get('date')
                    if value and result.get(key):
                        value = max(value, result[key])
                if value is not None and value != '' and not (isinstance(value, str) and not value.strip()):
                    result[key] = value
            styles = record.get('citationStyles')
            upstream_bibtex = styles.get('bibtex') if isinstance(styles, Mapping) else None
            for bibtex in (upstream_bibtex, record.get('bibtex')):
                if isinstance(bibtex, str) and bibtex.strip():
                    result['bibtex'] = bibtex
                    break
            for key in ('externalIds', 'openAccessPdf'):
                value = record.get(key)
                if isinstance(value, dict):
                    result[key] = {**result.get(key, {}), **{k:v for k,v in value.items() if v is not None and v != ''
                        and not (isinstance(v, str) and not v.strip())}}
        result['otherLinks'] = other_links(*records)
        return result

    @classmethod
    def from_sources(cls, record=None, supplied=None, existing=None, imported=False) -> Paper:
        """Normalize API/user metadata while retaining the existing merge rules."""
        record, supplied = record or {}, supplied or {}
        old = copy.deepcopy(existing or {})
        paper_id = record.get('paperId') or supplied.get('paperId') or old.get('paperId')
        if not isinstance(paper_id, str) or not paper_id:
            raise ValueError('论文尚未取得 paperId，不能完成导入。')
        paper = cls(old)
        paper.pop('fieldQueries', None)
        paper.paper_id = paper_id
        for key in ('label', 'title', 'url', 'abstract', 'citationCount', 'referenceCount', 'date', 'venue'):
            api_value = record.get('publicationDate') if key == 'date' else record.get(key)
            if key == 'venue' and isinstance(api_value, str):
                api_value = api_value.strip()
            if key == 'title' and api_value:
                paper[key] = api_value
            elif key in supplied and supplied[key] is not None and supplied[key] != '':
                paper[key] = supplied[key]
            elif api_value is not None and api_value != '':
                paper[key] = api_value
            else:
                paper.setdefault(key, None if key in ('citationCount', 'referenceCount', 'venue') else '')
        # Collection time is never substituted for a missing paper date.
        dates = [x for x in (paper.date, record.get('publicationDate')) if isinstance(x, str) and x]
        paper.date = max(dates, default='')
        paper.label = paper.label or paper.title or paper_id
        paper.url = paper.url or 'https://www.semanticscholar.org/paper/' + paper_id
        metadata = cls.merge_metadata(old, record, supplied)
        paper.bibtex = metadata.get('bibtex')
        paper.external_ids = metadata.get('externalIds', {})
        paper.open_access_pdf = metadata.get('openAccessPdf')
        paper.other_links = metadata['otherLinks']
        paper.set_authors(record.get('authors', old.get('authors')))
        paper.imported = bool(imported or old.get('imported'))
        paper.setdefault('references', None)
        paper.setdefault('citations', None)
        paper.setdefault('coverage', {})
        paper.setdefault('sources', [])
        paper.setdefault('assessment', None)
        paper.metadata_missing = [key for key in DISPLAY_FIELDS if paper.get(key) is None or paper.get(key) == '']
        paper.stored_relevance = paper.relevance
        return paper

    def with_metadata(self, record=None, supplied=None, imported=False) -> Paper:
        """Return an updated paper without modifying this snapshot."""
        return type(self).from_sources(record, supplied, self, imported)

    def missing_metadata(self) -> list[str]:
        """Fields eligible for the discovery workflow's supplemental lookup."""
        return [key for key in METADATA_KEYS if self.get(key) is None or
                isinstance(self.get(key), str) and not self[key].strip()]

    @property
    def open_access_pdf_url(self) -> str | None:
        """The original Semantic Scholar PDF URL, independent of inferred links."""
        pdf = self.get('openAccessPdf')
        return http_url(pdf.get('url')) if isinstance(pdf, dict) else None

    @property
    def pdf_candidates(self) -> list[dict[str, Any]]:
        """Compute candidates on access, without storing derived data or querying APIs."""
        return pdf_candidates(self)

    @property
    def relevance(self) -> float | None:
        return self.ai_relevance

    @property
    def ai_relevance(self) -> float | None:
        """The actual AI score, including for papers originally imported by the user."""
        verdict = self.get('assessment') or {}
        if type(verdict.get('relevance')) in (int, float):
            return verdict['relevance']
        votes = verdict.get('votes')
        if votes and votes.get('valid', 0) > 0:
            return votes['relevant'] / votes['valid']
        if type(verdict.get('relevant')) is bool and not verdict.get('error'):
            return float(verdict['relevant'])
        return None

    def set_assessment(self, assessment: dict[str, Any] | None):
        self.assessment = copy.deepcopy(assessment)
        self.stored_relevance = self.relevance

    def set_authors(self, authors: list[dict[str, Any]] | None):
        counts = {author['authorId']:author['citationCount']
                  for key in ('firstAuthor', 'lastAuthor')
                  if (author := self.get(key)) and author.get('authorId') and author.get('citationCount') is not None}
        self.authors = copy.deepcopy(authors)
        for key, index in (('firstAuthor', 0), ('lastAuthor', -1)):
            author = (self.authors or [None])[index]
            self[key] = ({'authorId':author.get('authorId'), 'name':author.get('name'),
                          'citationCount':counts.get(author.get('authorId'))} if author else None)

    def set_first_author_metrics(self, record: Mapping[str, Any]):
        self._set_author_metrics('firstAuthor', record)

    def set_last_author_metrics(self, record: Mapping[str, Any]):
        self._set_author_metrics('lastAuthor', record)

    def _set_author_metrics(self, key: str, record: Mapping[str, Any]):
        author = self.get(key)
        if not author or not author.get('authorId') or record.get('authorId') != author['authorId']:
            label = '首位' if key == 'firstAuthor' else '末位'
            raise ValueError(f'作者引用量与当前{label}作者的 authorId 不匹配。')
        count = record.get('citationCount')
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError('作者累计引用量必须是非负整数或未知值。')
        for role in ('firstAuthor', 'lastAuthor'):
            related = self.get(role)
            if related and related.get('authorId') == record['authorId']:
                related['citationCount'] = count

    def set_graph(self, kind: str, graph: Mapping[str, Any]):
        if kind not in ('references', 'citations'):
            raise ValueError('无效的引用方向。')
        self[kind] = copy.deepcopy(graph['ids'])
        self.coverage[kind] = {key:copy.deepcopy(value) for key, value in graph.items()
                              if key not in ('ids', 'records', 'metadataIncluded', 'metadataFields')}

    def add_sources(self, sources: list[dict[str, str]]):
        self.sources = [dict(items) for items in {tuple(sorted(item.items())) for item in self.sources + sources}]

    def accepted(self, threshold=0) -> bool:
        score = self.relevance
        return score is not None and score > threshold

    def matches_export(self, filters: Mapping[str, Any]) -> bool:
        return not self.export_exclusions(filters)

    def export_relevance(self, filters: Mapping[str, Any]) -> float | None:
        if 'filterLevel' in filters:
            if filters['filterLevel'] == 'ai' and (self.assessment or {}).get('taskId') == filters['filterTaskId']:
                return self.ai_relevance
            return None
        if self.imported:
            return self.ai_relevance if filters.get('includeImported') else 1.0
        return self.relevance

    def matches_export_score(self, filters: Mapping[str, Any]) -> bool:
        if self.imported and filters.get('includeImported') is False:
            return True
        score = self.export_relevance(filters)
        return score is not None and score > filters['relevanceThreshold']

    def export_exclusions(self, filters: Mapping[str, Any]) -> list[str]:
        """Stable reasons stored with an export's frozen decision record."""
        if 'filterLevel' in filters:
            if self.imported and filters['forceIncludeImported']:
                return []
            if not self.imported and (not filters['includeDiscovered'] or not self.sources):
                return ['不在所选论文范围内']
            if filters['filterLevel'] == 'none':
                return []
            if filters['filterLevel'] == 'ai':
                return [] if self.matches_export_score(filters) else ['本次 AI 筛选未评分或 relevance 未严格超过阈值']
            if not self.in_screening_scope(filters):
                return ['不在预筛选范围内']
            return self.prefilter_exclusions(filters)
        if self.imported and filters.get('includeImported') is False:
            return []
        reasons = []
        if not self.matches_export_score(filters):
            reasons.append('relevance 未严格超过阈值或未评分')
        return reasons + self.prefilter_exclusions(filters)

    def matches_prefilter(self, filters: Mapping[str, Any]) -> bool:
        return not self.prefilter_exclusions(filters)

    def in_screening_scope(self, filters: Mapping[str, Any]) -> bool:
        if 'includeImported' in filters:  # Existing discovery-only tasks
            return filters['includeImported'] if self.imported else bool(self.sources)
        return self.imported or (filters.get('screeningScope') == 'expanded' and bool(self.sources))

    def prefilter_source_exclusions(self, filters: Mapping[str, Any]) -> list[str]:
        """Match the source and direction on the same discovery record."""
        source, direction = filters.get('sourceId', ''), filters.get('direction', 'all')
        if self.imported or not source and direction == 'all':
            return []
        sources = [item for item in self.sources if not source or item['paperId'] == source]
        if source and not sources:
            return ['未由所选导入论文发现']
        if direction != 'all' and not any(item['kind'] == direction for item in sources):
            return ['没有所选引用方向的发现记录']
        return []

    def prefilter_exclusions(self, filters: Mapping[str, Any]) -> list[str]:
        """Apply the discovery scope before checking the metadata groups."""
        source_exclusions = self.prefilter_source_exclusions(filters)
        if source_exclusions:
            return source_exclusions
        groups = filters['groups'] if 'groups' in filters else [filters]
        exclusions = []
        for index, group in enumerate(groups, 1):
            reasons = self._prefilter_group_exclusions(group)
            if not reasons:
                return []
            exclusions.append(reasons if len(groups) == 1 else [f'条件组 {index}：' + '；'.join(reasons)])
        return [reason for reasons in exclusions for reason in reasons]

    def _prefilter_group_exclusions(self, filters: Mapping[str, Any]) -> list[str]:
        """Every metadata condition within a group must hold."""
        reasons = []
        minimum = filters['minCitations']
        count = self.citation_count
        if minimum is not None and (type(count) is not int or count < minimum):
            reasons.append('论文引用量未知或低于下限')
        minimum = filters.get('minLastAuthorCitations')
        author = self.last_author or {}
        count = author.get('citationCount')
        if minimum is not None and (not author.get('authorId') or type(count) is not int or count < minimum):
            reasons.append('末位作者累计引用量未知或低于下限')
        value = (self.date or '').strip()
        if not value:
            if not filters['allowEmptyDate']:
                reasons.append('论文日期为空')
        elif filters['dateFrom'] or filters['dateTo']:
            try:
                if calendar_date.fromisoformat(value).isoformat() != value:
                    raise ValueError()
            except ValueError:
                reasons.append('论文日期无效')
            else:
                if filters['dateFrom'] and value < filters['dateFrom'] or filters['dateTo'] and value > filters['dateTo']:
                    reasons.append('论文日期超出范围')
        if filters['requireAbstract'] and not (self.abstract or '').strip():
            reasons.append('论文摘要为空')
        if filters.get('requirePdf') and not self.pdf_candidates:
            reasons.append('未提供 PDF 链接或可推导的 PDF 候选')
        if filters.get('venues') and (self.venue or '').strip() not in filters['venues']:
            reasons.append('venue 未提供或不在所选范围')
        return reasons

    @staticmethod
    def validate_api_record(paper):
        if not isinstance(paper, dict) or not isinstance(paper.get('paperId'), str) or not paper['paperId']:
            raise ValueError('Semantic Scholar 论文元数据缺少有效 paperId。')
        for key in ('title', 'url', 'abstract', 'publicationDate', 'venue'):
            if paper.get(key) is not None and not isinstance(paper[key], str):
                raise ValueError(f'Semantic Scholar 元数据 {key} 格式无效。')
        for key in ('referenceCount', 'citationCount'):
            if paper.get(key) is not None and (type(paper[key]) is not int or paper[key] < 0):
                raise ValueError(f'Semantic Scholar 元数据 {key} 格式无效。')
        for kind in ('references', 'citations'):
            if paper.get(kind) is not None and not isinstance(paper[kind], list):
                raise ValueError(f'Semantic Scholar {kind} 列表格式无效。')
        authors = paper.get('authors')
        if authors is not None and (not isinstance(authors, list) or any(
                not isinstance(author, dict) or
                author.get('authorId') is not None and (not isinstance(author['authorId'], str) or not author['authorId']) or
                author.get('name') is not None and not isinstance(author['name'], str) for author in authors)):
            raise ValueError('Semantic Scholar 作者列表格式无效。')

