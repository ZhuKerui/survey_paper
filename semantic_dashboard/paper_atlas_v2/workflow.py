"""Four resumable workflows over one canonical library per workspace."""
import copy
import os
from pathlib import Path
import re
import threading
import time
import uuid

from .api import APIClient, Cancelled, EFFORTS, UpstreamError
from .papers import (accepted, canonical_paper, export_bundle, identifier_from_url,
                     input_paper, internal_edges, merge_metadata, metadata_missing, METADATA_KEYS, parse_csv, relevance, title_key)


class TaskContext:
    def __init__(self, service, task, cancel):
        self.service, self.task, self.cancel = service, task, cancel

    def check(self):
        if self.cancel.is_set():
            raise Cancelled('任务已取消，已完成的数据会保留。')

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.cancel.wait(min(1, deadline-time.monotonic())):
                self.check()
        self.check()

    def status(self, text, **changes):
        with self.service.lock:
            self.task['message'] = text
            self.task['progress'].update(changes, updated=time.time())
            self.service.store.save_task(self.task)

    def plan(self, total, unit='篇'):
        self.status(self.task.get('message', ''), total=total, unit=unit)

    def phase(self, name, total, index, done=0):
        self.status(name + '…', phase=name, phaseIndex=index, phaseCount=2,
                    phaseStarted=time.time(), phaseInitialDone=done, done=done, total=total, unit='篇', retryUntil=0)

    def step(self, count=1):
        with self.service.lock:
            progress = self.task['progress']
            progress['done'] += count
            progress['total'] = max(progress['total'], progress['done'])
            progress['updated'] = time.time()
            self.service.store.save_task(self.task)

    def warning(self, paper_id, message, kind='metadata'):
        entry = {'paperId':paper_id, 'kind':kind, 'message':message}
        with self.service.lock:
            if entry not in self.task['warnings']:
                self.task['warnings'].append(entry)
                self.service.store.save_task(self.task)


class Service:
    def __init__(self, store, client=None, export_dir=None):
        self.store, self.client = store, client or APIClient(store)
        self.export_dir = Path(export_dir or store.path.parent / 'exports_v2')
        self.lock = threading.RLock()
        self.active = {}
        self.requests = threading.BoundedSemaphore(16)
        self.store.interrupt_tasks()

    def _idle(self, workspace_id):
        if workspace_id in self.active:
            raise ValueError('该工作区已有任务正在运行，请等待或取消后继续。')

    @staticmethod
    def _ready(workspace):
        if not workspace['importedIds']:
            raise ValueError('请先导入至少一篇论文。')
        if any(row['status'] not in ('resolved', 'ignored') for row in workspace['imports']):
            raise ValueError('仍有未匹配的导入行，请先确认候选、继续导入或移除待匹配行。')

    def candidates(self, workspace, params):
        source = params.get('sourceId', '')
        kind = params.get('direction', 'all')
        if source and source not in workspace['importedIds']:
            raise ValueError('筛选来源必须是已导入论文。')
        if kind not in ('all', 'references', 'citations'):
            raise ValueError('无效的筛选方向。')
        return [p for p in workspace['papers'].values() if not p['imported'] and any(
            (not source or item['paperId'] == source) and (kind == 'all' or item['kind'] == kind)
            for item in p['sources'])]

    def start(self, workspace_id, kind, params=None, background=True):
        params = copy.deepcopy(params or {})
        if kind not in ('import', 'discover', 'filter', 'export'):
            raise ValueError('无效的模块。')
        with self.lock:
            self._idle(workspace_id)
            workspace = self.store.get_workspace(workspace_id)
            if kind == 'import':
                if 'rowIds' in params:
                    ids = params['rowIds']
                    allowed = {r['id'] for r in workspace['imports'] if r['status'] not in ('resolved', 'ignored')}
                    if not isinstance(ids, list) or not ids or any(not isinstance(item, str) or item not in allowed for item in ids):
                        raise ValueError('请选择本工作区尚未匹配的导入行。')
                    params = {'rowIds':list(dict.fromkeys(ids))}
                else:
                    rows = parse_csv(params['csv']) if 'csv' in params else [input_paper(p) for p in params.get('papers', [])]
                    if not 0 < len(rows) <= 1000:
                        raise ValueError('一次需要导入 1–1000 篇论文。')
                    entries = [{'id':uuid.uuid4().hex, 'input':row, 'status':'pending', 'paperId':None,
                                'candidates':[], 'error':''} for row in rows]
                    self.store.mutate_workspace(workspace_id, lambda w:w['imports'].extend(entries))
                    params = {'rowIds':[row['id'] for row in entries]}
            else:
                self._ready(workspace)
                if kind == 'filter':
                    self._validate_filter(params)
                    candidates = self.candidates(workspace, params)
                    if not candidates:
                        raise ValueError('当前范围没有引用检索发现的新论文；用户导入论文已默认通过，无需 AI 筛选。')
                    params['paperIds'] = [p['paperId'] for p in candidates]
                if kind == 'export':
                    strict = params.get('strictPagination', False)
                    if type(strict) is not bool:
                        raise ValueError('严格分页补全必须是布尔值。')
                    params = {'paperIds':[p['paperId'] for p in workspace['papers'].values() if accepted(p)],
                              'strictPagination':strict}
            task = {'id':uuid.uuid4().hex, 'workspaceId':workspace_id, 'kind':kind, 'params':params,
                    'created':time.time(), 'status':'running', 'message':'正在准备…', 'error':'', 'warnings':[],
                    'progress':{'started':time.time(), 'updated':time.time(), 'done':0, 'total':0, 'unit':'篇'}}
            self.store.create_task(task)
            if kind == 'filter':
                for paper_id in params['paperIds']:
                    self.store.edit_paper(workspace_id, paper_id, lambda p:p.update(assessment=None, relevance=None))
                self.store.mutate_workspace(workspace_id, lambda w:w.update(activeFilter=task['id']))
            runtime = {'task':task, 'cancel':threading.Event()}
            self.active[workspace_id] = runtime
            if background:
                thread = threading.Thread(target=self._run, args=(runtime,), daemon=True)
                runtime['thread'] = thread
                thread.start()
        if not background:
            self._run(runtime)
        return self.store.get_task(task['id'], include_results=False)

    @staticmethod
    def _validate_filter(params):
        query, model = params.get('query'), params.get('model')
        if not isinstance(query, str) or not query.strip() or len(query) > 20000 or not isinstance(model, str) or not model.strip():
            raise ValueError('请填写筛选要求和模型。')
        if not os.getenv('OPENAI_API_KEY', '').strip():
            raise ValueError('服务器未配置 OPENAI_API_KEY。')
        if params.get('effort', 'default') not in EFFORTS:
            raise ValueError('无效的 Thinking effort。')
        for key in ('concurrency', 'judgmentsPerPaper'):
            value = params.get(key, 1)
            if type(value) is not int or not 1 <= value <= 16:
                raise ValueError(f'{key} 必须是 1–16 的整数。')

    def _run(self, runtime):
        task = runtime['task']
        ctx = TaskContext(self, task, runtime['cancel'])
        try:
            status = getattr(self, '_run_' + task['kind'])(ctx)
            task['status'] = 'cancelled' if ctx.cancel.is_set() else status or 'completed'
        except Cancelled:
            task.update(status='cancelled', message='已取消，已完成的数据保留。')
        except Exception as exc:
            task.update(status='failed', error=str(exc), message=str(exc))
        finally:
            with self.lock:
                task['progress'].update(finished=time.time(), updated=time.time(), retryUntil=0)
                self.store.save_task(task)
                self.active.pop(task['workspaceId'], None)
                self.store.mutate_workspace(task['workspaceId'], lambda workspace:None)
                if task['kind'] == 'export' and task['status'] != 'completed':
                    self.export_path(task['id']).unlink(missing_ok=True)
                    self.export_path(task['id']).with_suffix('.part').unlink(missing_ok=True)

    def cancel(self, task_id):
        with self.lock:
            task = self.store.get_task(task_id, include_results=False)
            runtime = self.active.get(task['workspaceId'])
            if not runtime or runtime['task']['id'] != task_id:
                raise ValueError('该任务未在运行。')
            runtime['cancel'].set()
            runtime['task']['status'] = 'cancelling'
            runtime['task']['message'] = '正在取消，等待已发出的请求结束…'
            self.store.save_task(runtime['task'])
        return {'ok':True}

    def resume(self, task_id, background=True):
        with self.lock:
            task = self.store.get_task(task_id, include_results=False)
            self._idle(task['workspaceId'])
            if task['status'] not in ('failed', 'cancelled', 'interrupted', 'partial'):
                raise ValueError('此任务无需继续。')
            if task['kind'] == 'filter':
                self._validate_filter(task['params'])
            task.update(status='running', error='', message='正在从已保存的数据继续…')
            task['progress'] = {'started':time.time(), 'updated':time.time(), 'done':0, 'total':0, 'unit':'篇'}
            self.store.save_task(task)
            runtime = {'task':task, 'cancel':threading.Event()}
            self.active[task['workspaceId']] = runtime
            if background:
                thread = threading.Thread(target=self._run, args=(runtime,), daemon=True)
                runtime['thread'] = thread
                thread.start()
        if not background:
            self._run(runtime)
        return self.store.get_task(task_id, include_results=False)

    def _import_row(self, workspace_id, row_id, **changes):
        def edit(workspace):
            row = next(r for r in workspace['imports'] if r['id'] == row_id)
            row.update(changes)
        self.store.mutate_workspace(workspace_id, edit)

    def _commit_import(self, workspace_id, row, record):
        with self.store.lock:
            old = self.store.get_paper(workspace_id, record['paperId'])
            paper = canonical_paper(record, row['input'], old, imported=True)
            paper['provided'] = {**(old or {}).get('provided', {}), **row['input']}
            self.store.save_papers(workspace_id, [paper])
            def edit(workspace):
                if paper['paperId'] not in workspace['importedIds']:
                    workspace['importedIds'].append(paper['paperId'])
                entry = next(r for r in workspace['imports'] if r['id'] == row['id'])
                entry.update(status='resolved', paperId=paper['paperId'], candidates=[], error='')
            self.store.mutate_workspace(workspace_id, edit)
        return paper

    def _run_import(self, ctx):
        workspace_id = ctx.task['workspaceId']
        workspace = self.store.get_workspace(workspace_id, include_papers=False)
        rows = [r for r in workspace['imports'] if r['id'] in ctx.task['params']['rowIds'] and r['status'] not in ('resolved', 'ignored')]
        ctx.plan(len(rows))
        identifiers, ready = {}, {}
        for row in rows:
            supplied = row['input']
            identifier = supplied.get('paperId') or identifier_from_url(supplied.get('url'))
            if identifier:
                required = ('paperId', 'abstract', 'citationCount', 'date')
                if re.fullmatch(r'[a-fA-F0-9]{40}', supplied.get('paperId', '')) and all(
                    supplied.get(k) is not None and supplied.get(k) != '' for k in required):
                    ready[row['id']] = supplied
                else:
                    identifiers[row['id']] = identifier
        completed = set()
        def commit(row, record):
            ctx.check()
            paper = self._commit_import(workspace_id, row, record)
            if paper['metadataMissing']:
                ctx.warning(paper['paperId'], '数据源未提供部分字段：' + '、'.join(paper['metadataMissing']))
            completed.add(row['id'])
            ctx.step()
        def collected(identifier, record):
            if record:
                for row in rows:
                    if identifiers.get(row['id']) == identifier:
                        commit(row, record)
        for row in rows:
            if row['id'] in ready:
                commit(row, ready[row['id']])
        # Publish each completed batch immediately, including progress and resumable rows.
        fetched = self.client.metadata(list(identifiers.values()), ctx, collected) if identifiers else {}
        for row in rows:
            if row['id'] in completed:
                continue
            ctx.check()
            ctx.status('正在导入 · ' + row['input']['title'])
            record = ready.get(row['id']) or fetched.get(identifiers.get(row['id']))
            if not record:
                candidates = self.client.search_title(row['input']['title'], ctx)
                exact = [p for p in candidates if title_key(p.get('title') or '') == title_key(row['input']['title'])]
                if len(exact) == 1:
                    record = exact[0]
                else:
                    normalized = [canonical_paper(p) for p in candidates]
                    self._import_row(workspace_id, row['id'], status='review' if candidates else 'not_found', candidates=normalized,
                                     error='请选择正确的论文匹配。' if candidates else '未找到论文，可补充 paperId 后重试。')
                    ctx.step()
                    continue
            commit(row, record)
        unresolved = [r for r in self.store.get_workspace(workspace_id, False)['imports'] if r['status'] not in ('resolved', 'ignored')]
        ctx.status('导入完成。' if not unresolved else f'导入结束，{len(unresolved)} 行需要确认。')
        return 'partial' if unresolved else 'completed'

    def resolve_import(self, workspace_id, row_id, paper_id=None, replacement=None, ignore=False):
        with self.lock:
            self._idle(workspace_id)
            workspace = self.store.get_workspace(workspace_id, False)
            row = next((r for r in workspace['imports'] if r['id'] == row_id), None)
            if not row or row['status'] in ('resolved', 'ignored'):
                raise ValueError('找不到待匹配的导入行。')
            if ignore:
                self._import_row(workspace_id, row_id, status='ignored', error='已移除待匹配行。')
            elif replacement is not None:
                self._import_row(workspace_id, row_id, input=input_paper(replacement), status='pending', candidates=[], error='')
            else:
                record = next((p for p in row['candidates'] if p['paperId'] == paper_id), None)
                if not record:
                    raise ValueError('请选择此导入行中的有效候选论文。')
                record = {**record, 'publicationDate':record.get('date')}
                self._commit_import(workspace_id, row, record)
        return self.store.get_workspace(workspace_id)

    def _merge_graph(self, workspace_id, paper_id, data, ctx):
        with self.lock:
            ctx.task['warnings'] = [w for w in ctx.task['warnings']
                                    if not (w['paperId']==paper_id and w['kind'] in data['graphs'])]
        old = self.store.get_paper(workspace_id, paper_id)
        supplied = {key:old['provided'][key] for key in ('label', 'url', 'abstract') if old.get('provided', {}).get(key)}
        supplied['date'] = old.get('date') or ''
        paper = canonical_paper(data['record'], supplied, old, imported=old['imported'])
        if paper['metadataMissing']:
            ctx.warning(paper_id, '数据源未提供部分字段：' + '、'.join(paper['metadataMissing']))
        for kind, graph in data['graphs'].items():
            paper[kind] = graph['ids']
            paper['coverage'][kind] = {key:value for key,value in graph.items()
                                      if key not in ('ids', 'records', 'metadataIncluded')}
            for message in graph['warnings']:
                ctx.warning(paper_id, message, kind)
        self.store.save_papers(workspace_id, [paper])
        ctx.step()

    def _run_discover(self, ctx):
        workspace_id = ctx.task['workspaceId']
        workspace = self.store.get_workspace(workspace_id)
        self._ready(workspace)
        seeds = [workspace['papers'][pid] for pid in workspace['importedIds']]
        ctx.phase('搜索引用', len(seeds), 1)
        related = {}
        def collect_graph(paper_id, data):
            self._merge_graph(workspace_id, paper_id, data, ctx)
            for graph in data['graphs'].values():
                for pid, record in graph.get('records', {}).items():
                    related[pid] = merge_metadata(related.get(pid), record)
        try:
            self.client.graphs(seeds, len(seeds) > 1, ctx, collect_graph, include_metadata=True)
        finally:
            # Also retain metadata from completed graph requests after cancellation/failure.
            workspace = self.store.get_workspace(workspace_id)
            sources = {}
            for seed_id in workspace['importedIds']:
                for kind in ('references', 'citations'):
                    for pid in workspace['papers'][seed_id][kind] or []:
                        if pid not in workspace['importedIds']:
                            sources.setdefault(pid, []).append({'paperId':seed_id, 'kind':kind})
            additions = []
            for pid, provenance in sources.items():
                old = workspace['papers'].get(pid)
                record = merge_metadata(old, related.get(pid), {'paperId':pid})
                paper = canonical_paper(record, (old or {}).get('provided'), old)
                paper['sources'] = [dict(items) for items in {tuple(sorted(item.items())) for item in paper['sources'] + provenance}]
                # Newly discovered papers retain references/citations=None: no second hop.
                workspace['papers'][pid] = paper
                additions.append(paper)
                if len(additions) == 50:
                    self.store.save_papers(workspace_id, additions)
                    additions.clear()
            self.store.save_papers(workspace_id, additions)

        completed = {r['paperId']:r for r in self.store.get_task(ctx.task['id'])['results']
                     if r.get('paperId') in sources and 'missingBefore' in r}
        missing = {pid:metadata_missing(workspace['papers'][pid]) for pid in sources}
        candidates = [pid for pid in sources if missing[pid] or pid in completed]
        stats = {'discovered':len(sources), 'skippedComplete':len(sources)-len(candidates),
                 'candidates':len(candidates), 'checked':len(completed),
                 'improved':sum(bool(r['filledFields']) for r in completed.values()),
                 'unchanged':sum(not r['filledFields'] for r in completed.values()),
                 'remainingMissing':sum(bool(keys) for keys in missing.values()),
                 'filledByField':{key:sum(key in r['filledFields'] for r in completed.values()) for key in METADATA_KEYS}}
        ctx.task['stats'] = {'metadata':stats}
        ctx.phase('补齐元数据', len(candidates), 2, len(completed))

        def collect_metadata(pid, record):
            if record and record['paperId'] != pid:
                raise ValueError('元数据补查返回的 paperId 与请求不匹配。')
            old = workspace['papers'][pid]
            paper = canonical_paper(merge_metadata(old, record), old.get('provided'), old)
            after = metadata_missing(paper)
            filled = [key for key in missing[pid] if key not in after]
            result = {'paperId':pid, 'missingBefore':missing[pid], 'missingAfter':after, 'filledFields':filled}
            self.store.save_papers(workspace_id, [paper])
            self.store.save_result(ctx.task['id'], pid, result)
            workspace['papers'][pid] = paper
            stats['checked'] += 1
            stats['improved' if filled else 'unchanged'] += 1
            stats['remainingMissing'] += int(bool(after))-int(bool(missing[pid]))
            for key in filled:
                stats['filledByField'][key] += 1
            ctx.step()

        # A real supplemental lookup, not a replay of partial metadata/request caches.
        pending = [pid for pid in candidates if pid not in completed]
        self.client.metadata(pending, ctx, collect_metadata, refresh=True)
        ctx.status(f'引用搜索完成，找到 {len(sources)} 篇新增论文；元数据补查 {stats["checked"]} 篇，'
                   f'{stats["improved"]} 篇获得新数据。')

    @staticmethod
    def _combine(verdicts, requested):
        valid = [v for v in verdicts if type(v.get('relevant')) is bool and not v.get('error')]
        positives = [v for v in valid if v['relevant']]
        failures = [v for v in verdicts if v.get('error')]
        complete_negative = len(valid) == requested and not positives
        relevant = True if positives else False if complete_negative else None
        chosen = (positives or failures or valid or [{'reason':'已取消，未取得完整判断。'}])[0]
        return {'relevant':relevant, 'reason':chosen['reason'], 'error':relevant is None,
                'votes':{'relevant':len(positives), 'valid':len(valid), 'failed':len(failures)},
                'complete':bool(positives or len(verdicts) == requested)}

    def _run_filter(self, ctx):
        task, workspace_id = ctx.task, ctx.task['workspaceId']
        params = task['params']
        old_results = self.store.get_task(task['id'])['results']
        done_ids = {r['paper']['paperId'] for r in old_results if r['assessment'].get('complete') and not r['assessment'].get('error')}
        targets = [self.store.get_paper(workspace_id, pid) for pid in params['paperIds'] if pid not in done_ids]
        targets = [p for p in targets if p and not p['imported'] and p['sources']]
        judgments = params.get('judgmentsPerPaper', 1)
        ctx.plan(len(targets) * judgments, '次判定')
        fatal, claim_lock = threading.Event(), threading.Lock()
        remaining = iter(targets)
        def guard(function, *args):
            try:
                function(*args)
            except Exception as exc:
                fatal.set()
                with self.lock:
                    task['error'] = task['error'] or str(exc)
        def attempt(paper, slots, index):
            acquired = False
            try:
                while not acquired:
                    ctx.check()
                    acquired = self.requests.acquire(timeout=.2)
                ctx.check()
                verdict = self.client.judge(paper, params['query'], params['model'], params.get('effort', 'default'), ctx)
            except Cancelled:
                return
            except Exception as exc:
                verdict = {'relevant':None, 'reason':str(exc), 'error':True}
                if isinstance(exc, UpstreamError):
                    verdict.update(httpStatus=exc.status, errorCode=exc.code)
                if isinstance(exc, UpstreamError) and exc.status in (400, 401, 403, 404, 429) or any(
                    token in str(exc) for token in ('HTTP 400', '未配置 OPENAI')):
                    fatal.set()
                    with self.lock:
                        task['error'] = task['error'] or str(exc)
            finally:
                if acquired:
                    self.requests.release()
            slots[index] = verdict
            ctx.step()

        def worker():
            while not ctx.cancel.is_set() and not fatal.is_set():
                with claim_lock:
                    if ctx.cancel.is_set() or fatal.is_set():
                        return
                    paper = next(remaining, None)
                if paper is None:
                    return
                slots = [None] * judgments
                threads = [threading.Thread(target=guard, args=(attempt, paper, slots, index), daemon=True) for index in range(1, judgments)]
                for thread in threads:
                    thread.start()
                attempt(paper, slots, 0)
                for thread in threads:
                    thread.join()
                verdicts = [v for v in slots if v is not None]
                if not verdicts:
                    continue
                assessment = {**self._combine(verdicts, judgments), 'taskId':task['id'], 'query':params['query'],
                              'model':params['model'], 'updated':time.time()}
                with self.lock:
                    if task.get('deleted'):
                        continue
                    def edit(current):
                        if not current['imported']:
                            current['assessment'] = assessment
                            current['relevance'] = relevance(current)
                    self.store.edit_paper(workspace_id, paper['paperId'], edit)
                    self.store.save_result(task['id'], paper['paperId'], {'paper':paper, 'assessment':assessment})
        count = min(params.get('concurrency', 1), len(targets), 16 // judgments)
        ctx.status(f'正在筛选 {len(targets)} 篇新增论文 · 每篇 {judgments} 次判定…')
        workers = [threading.Thread(target=guard, args=(worker,), daemon=True) for _ in range(count)]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join()
        results = self.store.get_task(task['id'])['results'] if not task.get('deleted') else []
        failed = sum(r['assessment'].get('error', False) for r in results)
        task['stats'] = {'total':len(params['paperIds']), 'finished':len(results), 'failed':failed,
                         'passed':sum(r['assessment'].get('reviewAccepted', r['assessment'].get('relevant')) is True and not r['assessment'].get('error') for r in results)}
        ctx.status('筛选结束，已保留结果。')
        return 'failed' if fatal.is_set() or failed and failed == len(results) else 'partial' if failed else 'completed'

    def _run_export(self, ctx):
        workspace_id = ctx.task['workspaceId']
        workspace = self.store.get_workspace(workspace_id)
        self._ready(workspace)
        papers = [workspace['papers'][pid] for pid in ctx.task['params']['paperIds']]
        strict = ctx.task['params'].get('strictPagination', False)
        graph_stats = ctx.task.setdefault('stats', {}).setdefault('graph', {
            'strict':strict, 'requests':0, 'elapsedSeconds':0, 'checkedPapers':0,
            'papersWithNewEdges':0, 'newInternalEdges':0, 'skippedDirections':0})
        ctx.plan(len(papers)+1, '项')
        # Collect the entire batch graph BEFORE pagination, so cross-paper duplicates
        # never inflate the measured benefit of later supplemental requests.
        batch = self.client.graphs(papers, True, ctx,
            lambda pid,data:self._merge_graph(workspace_id, pid, data, ctx), strict_pagination=False)
        results = self.store.get_task(ctx.task['id'])['results']
        baseline = next((r for r in results if r.get('kind')=='graphBaseline'), None)
        if baseline is None:
            initial = [self.store.get_paper(workspace_id, p['paperId']) for p in papers]
            baseline = {'kind':'graphBaseline', 'edges':[list(e) for e in sorted(internal_edges(initial))],
                        'paperIds':[pid for pid,data in batch.items() if any(not g.get('terminal') for g in data['graphs'].values())]}
            self.store.save_result(ctx.task['id'], '__batch_graph__', baseline)
        before = {tuple(e) for e in baseline['edges']}
        comparisons = {r['paperId']:r for r in results if r.get('kind')=='graphSupplement'}
        ids = {p['paperId'] for p in papers}
        def update_yield():
            gains = {tuple(edge) for r in comparisons.values() for edge in r['newEdges']}
            graph_stats.update(checkedPapers=len(comparisons), papersWithNewEdges=sum(bool(r['newEdges']) for r in comparisons.values()),
                               newInternalEdges=len(gains))
        update_yield()
        graph_stats['skippedDirections'] = sum(not g.get('terminal') for data in batch.values() for g in data['graphs'].values())
        if strict:
            pending = [self.store.get_paper(workspace_id, pid) for pid in baseline['paperIds'] if pid not in comparisons]
            ctx.plan(len(papers)+len(pending)+1, '项')
            def collect_supplement(pid, data):
                self._merge_graph(workspace_id, pid, data, ctx)
                paper = self.store.get_paper(workspace_id, pid)
                gained = internal_edges([paper], ids)-before
                result = {'kind':'graphSupplement', 'paperId':pid, 'newEdges':[list(e) for e in sorted(gained)]}
                self.store.save_result(ctx.task['id'], pid, result)
                comparisons[pid] = result
                update_yield()
                ctx.status(f'严格分页补全 · 已检查 {graph_stats["checkedPapers"]} 篇，新增 {graph_stats["newInternalEdges"]} 条清单内边')
            self.client.graphs(pending, True, ctx, collect_supplement, strict_pagination=True, metrics=graph_stats)
            graph_stats['skippedDirections'] = 0
        ctx.check()
        selected = [self.store.get_paper(workspace_id, p['paperId']) for p in papers]
        bundle, edges = export_bundle(selected)
        ctx.status('正在打包 papers.csv 与 citations.csv…')
        self.export_dir.mkdir(parents=True, exist_ok=True)
        target = self.export_path(ctx.task['id'])
        temporary = target.with_suffix('.part')
        temporary.write_bytes(bundle)
        ctx.check()
        temporary.replace(target)
        ctx.task['stats'].update(papers=len(selected), edges=edges, warnings=len(ctx.task['warnings']))
        ctx.step()
        ctx.status(f'已准备 {len(selected)} 篇论文、{edges} 条引用关系。')

    def export_path(self, task_id):
        if not isinstance(task_id, str) or len(task_id) != 32 or any(c not in '0123456789abcdef' for c in task_id):
            raise ValueError('无效的任务 ID。')
        return self.export_dir / (task_id + '.zip')

    def review(self, workspace_id, paper_id, value):
        if type(value) is not bool:
            raise ValueError('复核结果必须是布尔值。')
        with self.lock:
            self._idle(workspace_id)
            paper = self.store.get_paper(workspace_id, paper_id)
            if not paper or paper['imported']:
                raise ValueError('用户导入论文固定通过，无需调整。')
            verdict = copy.deepcopy(paper.get('assessment') or {})
            if verdict.get('error') or type(verdict.get('relevant')) is not bool:
                raise ValueError('该论文没有有效的 AI 判断，请先完成筛选。')
            if value == verdict['relevant']:
                verdict.pop('reviewAccepted', None)
            else:
                verdict['reviewAccepted'] = value
            paper['assessment'] = verdict
            self.store.save_papers(workspace_id, [paper])
            try:
                record = self.store.get_task(verdict['taskId'])
            except ValueError:
                record = {'results':[]}
            result = next((r for r in record['results'] if r['paper']['paperId'] == paper_id), None)
            if result:
                result['assessment'] = verdict
                self.store.save_result(verdict['taskId'], paper_id, result)
        return paper

    def restore_filter(self, task_id):
        task = self.store.get_task(task_id)
        if task['kind'] != 'filter' or task['status'] in ('running', 'cancelling'):
            raise ValueError('请选择已经结束的筛选历史。')
        with self.lock:
            self._idle(task['workspaceId'])
            for result in task['results']:
                paper = self.store.get_paper(task['workspaceId'], result['paper']['paperId'])
                if paper and not paper['imported']:
                    paper['assessment'] = result['assessment']
                    paper['relevance'] = relevance(paper)
                    self.store.save_papers(task['workspaceId'], [paper])
            self.store.mutate_workspace(task['workspaceId'], lambda w:w.update(activeFilter=task_id))
        return self.store.get_workspace(task['workspaceId'])

    def delete_history(self, task_id):
        with self.lock:
            task = self.store.get_task(task_id, False)
            runtime = self.active.get(task['workspaceId'])
            if runtime and runtime['task']['id'] == task_id:
                runtime['task']['deleted'] = True
                runtime['cancel'].set()
            workspace = self.store.get_workspace(task['workspaceId'])
            reset = []
            for paper in workspace['papers'].values():
                if not paper['imported'] and (paper.get('assessment') or {}).get('taskId') == task_id:
                    paper.update(assessment=None, relevance=None)
                    reset.append(paper)
            self.store.save_papers(task['workspaceId'], reset)
            if workspace.get('activeFilter') == task_id:
                self.store.mutate_workspace(task['workspaceId'], lambda w:w.update(activeFilter=None))
            self.store.delete_task(task_id)
        return {'ok':True}

    def edit_metadata(self, workspace_id, paper_id, values):
        with self.lock:
            self._idle(workspace_id)
            old = self.store.get_paper(workspace_id, paper_id)
            if not old:
                raise ValueError('找不到论文。')
            supplied = input_paper({**old, **values, 'paperId':paper_id})
            paper = canonical_paper({}, supplied, old, old['imported'])
            paper['provided'] = {**old.get('provided', {}), **supplied}
            self.store.save_papers(workspace_id, [paper])
        return paper
