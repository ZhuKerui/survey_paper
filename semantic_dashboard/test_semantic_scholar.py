#!/usr/bin/env python3
"""Test Semantic Scholar with Python's standard library, without the dashboard.

Examples:
    python3 semantic_dashboard/test_semantic_scholar.py
    python3 semantic_dashboard/test_semantic_scholar.py "Attention Is All You Need"
    zsh -ic 'python3 semantic_dashboard/test_semantic_scholar.py'
"""
import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from s2_rate_limit import LIMITER, retry_after_seconds


def main():
    parser = argparse.ArgumentParser(description='测试 Semantic Scholar 搜索 API（不输出 API key）')
    parser.add_argument('query', nargs='?', default='Attention Is All You Need', help='论文标题或关键词')
    parser.add_argument('--timeout', type=float, default=30, help='请求超时秒数（默认 30）')
    args = parser.parse_args()
    if not args.query.strip() or args.timeout <= 0:
        parser.error('查询不能为空，timeout 必须大于 0')

    key = os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip()
    print(f'API key: {"已配置" if key else "未配置，使用公共接口"}')
    print(f'搜索: {args.query}', flush=True)
    url = 'https://api.semanticscholar.org/graph/v1/paper/search?' + urlencode({
        'query': args.query, 'limit': 3,
        'fields': 'paperId,title,year,url,abstract,citationCount,referenceCount',
    })
    headers = {'User-Agent': 'SemanticScholarSmokeTest/1.0'}
    if key:
        headers['x-api-key'] = key
    request = Request(url, headers=headers)
    try:
        with LIMITER.request() as slot:
            try:
                with urlopen(request, timeout=args.timeout) as response:
                    data = json.load(response)
                    print(f'HTTP {response.status} — API 请求成功')
            except HTTPError as exc:
                if exc.code in (429, 503):
                    delay = retry_after_seconds(exc.headers.get('Retry-After') if exc.headers else None)
                    slot.defer(delay if delay is not None else 2)
                raise
        print(f'匹配总数: {data.get("total", "未知")}')
        papers = data.get('data', [])
        if not papers:
            print('没有匹配论文，但 API 连接正常。')
        for index, paper in enumerate(papers, 1):
            print(f'\n{index}. {paper.get("title")} ({paper.get("year") or "年份未知"})')
            print(f'链接: {paper.get("url") or "无"}')
            print(f'参考文献: {paper.get("referenceCount", "未知")} | 被引: {paper.get("citationCount", "未知")}')
            print(f'Abstract: {paper.get("abstract") or "Semantic Scholar 未提供摘要"}')
        return 0
    except HTTPError as exc:
        messages = {
            400: '请求参数无效。',
            401: '认证失败，请检查 SEMANTIC_SCHOLAR_API_KEY。',
            403: '访问被拒绝，请检查 key 权限。',
            429: '请求限流，请稍后重试；若持续发生，请检查账户 API 配额。',
        }
        print(f'HTTP {exc.code} — {messages.get(exc.code, "上游 API 返回错误。")}', file=sys.stderr)
        retry_after = exc.headers.get('Retry-After')
        if retry_after:
            print(f'Retry-After: {retry_after}', file=sys.stderr)
        # Avoid printing upstream response bodies that could echo credentials.
        return 1
    except (URLError, TimeoutError, OSError) as exc:
        print(f'连接失败（{type(exc).__name__}），请检查网络、代理或超时设置。', file=sys.stderr)
        return 1
    except (ValueError, UnicodeError):
        print('API 返回的内容不是有效 JSON。', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
