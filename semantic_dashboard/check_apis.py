"""Live smoke test; prints no credentials. One LLM call incurs normal API usage."""
import app


def main():
    try:
        models = app.openai('/models')
        ids = {m['id'] for m in models.get('data', [])}
        print(f'OpenAI models: OK; gpt-6-luna listed: {"gpt-6-luna" in ids}', flush=True)
    except Exception as exc:
        print(f'OpenAI models: {exc}', flush=True)
    paper = None
    try:
        result = app.s2('/paper/search', {'query': 'Attention Is All You Need', 'fields': app.FIELDS, 'limit': 1})
        paper = next(iter(result.get('data', [])), None)
        print(f'Semantic Scholar search: OK; paper found: {paper is not None}', flush=True)
        if paper:
            for kind in ('references', 'citations'):
                result = app.s2('/paper/' + paper['paperId'] + '/' + kind, {'fields': app.FIELDS, 'limit': 1})
                print(f'{kind}: OK; returned {len(result.get("data", []))}', flush=True)
    except Exception as exc:
        print(f'Semantic Scholar: {exc}', flush=True)
    try:
        verdict = app.judge(paper or {'title': 'Attention Is All You Need', 'abstract': 'We propose a new simple network architecture, the Transformer, based solely on attention mechanisms.'}, 'Does this paper introduce the Transformer architecture?', 'gpt-6-luna')
        print(f'LLM filtering: OK; relevant={verdict["relevant"]}; reason={verdict["reason"]}', flush=True)
    except Exception as exc:
        print(f'LLM filtering: {exc}', flush=True)


if __name__ == '__main__':
    main()
