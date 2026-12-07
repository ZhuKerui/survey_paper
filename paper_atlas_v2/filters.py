"""Normalize metadata and relevance criteria for current and legacy tasks."""
from datetime import date
import re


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
