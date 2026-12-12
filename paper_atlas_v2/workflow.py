"""Import, discovery, screening, inspection, export and extraction per workspace."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import copy
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

from .api import APIClient, Cancelled, EFFORTS, UpstreamError
from . import codex_agent
from .paper import Paper
from .export_files import ExportFiles
from .exports import internal_edges
from .filters import (DISCOVERY_SCOPE_KEYS, PREFILTER_SCOPE_KEYS, export_filters, prefilter_filters,
                      prefilter_groups, selection_filters, selection_key, without_author_filter)
from .papers import identifier_from_url, input_paper, parse_csv, title_key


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

    def status(self, text=None, **changes):
        with self.service.lock:
            if text is not None:
                self.task['message'] = text
            self.task['progress'].update(changes, updated=time.time())
            self.service.store.save_task(self.task)

    def plan(self, total, unit='篇'):
        self.status(total=total, unit=unit)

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
    def __init__(self, store, client=None, export_dir=None, agent=None):
        self.store, self.client = store, client or APIClient(store)
        self.export_dir = Path(export_dir or store.path.parent / 'exports_v3')
        self.export_files = ExportFiles(self.store, self.client, self.export_dir)
        self.agent = agent if agent is not None else codex_agent.CodexAgent()
        self.lock = threading.RLock()
        self.active = {}
        self.requests = threading.BoundedSemaphore(16)
        self.store.interrupt_tasks()

    def _idle(self, workspace_id):
        if workspace_id in self.active:
            raise ValueError('该工作区已有任务正在运行，请等待或取消后继续。')

    def stop_extractions(self):
        with self.lock:
            running = [runtime for runtime in self.active.values() if runtime['task']['kind'] == 'extract']
            for runtime in running:
                runtime['cancel'].set()
        for runtime in running:
            if runtime.get('thread'):
                runtime['thread'].join(2)

    def delete_workspace(self, workspace_id):
        with self.lock:
            self._idle(workspace_id)
            tasks = self.store.delete_workspace(workspace_id)
            warnings = []
            for task in tasks:
                if task['kind'] not in ('export', 'extract'):
                    continue
                try:
                    target = self.export_path(task['id'])
                    for path in (target, target.with_suffix('.part')):
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            warnings.append(f'导出文件未能删除：{path}')
                    pdf_dir = self.export_pdf_dir(task['id'])
                    try:
                        if pdf_dir.exists():
                            shutil.rmtree(pdf_dir)
                    except OSError:
                        warnings.append(f'PDF 导出目录未能删除：{pdf_dir}')
                except ValueError:
                    warnings.append(f'无效的导出任务 ID，未清理对应文件：{task["id"]}')
        return {'ok':True, 'workspaceId':workspace_id, 'warnings':warnings}

    @staticmethod
    def _ready(workspace):
        if not workspace['importedIds']:
            raise ValueError('请先导入至少一篇论文。')
        if any(row['status'] not in ('resolved', 'ignored') for row in workspace['imports']):
            raise ValueError('仍有未匹配的导入行，请先确认候选、继续导入或移除待匹配行。')

    @staticmethod
    def _validate_prefilter_source(workspace, criteria):
        source = criteria.get('sourceId', '')
        if source and source not in workspace['importedIds']:
            raise ValueError('筛选来源必须是已导入论文。')

    def _filter_criteria(self, workspace, params, *, legacy_task=False):
        saved = workspace.get('prefilter', {})
        # Older clients supplied the discovery scope with the AI request.
        if legacy_task or 'includeImported' in saved and not any(key in saved for key in DISCOVERY_SCOPE_KEYS):
            saved = {key:value for key,value in saved.items() if key not in DISCOVERY_SCOPE_KEYS}
            saved.update({key:params[key] for key in DISCOVERY_SCOPE_KEYS if key in params})
        criteria = prefilter_filters(saved)
        if 'includeImported' not in criteria:
            criteria.setdefault('screeningScope', 'imported')
        self._validate_prefilter_source(workspace, criteria)
        return criteria

    @staticmethod
    def candidates(workspace, criteria):
        return [p for p in workspace['papers'].values()
                if p.in_screening_scope(criteria) and p.matches_prefilter(criteria)]

    def save_prefilter(self, workspace_id, params):
        criteria = prefilter_filters(params)
        with self.lock:
            self._idle(workspace_id)
            def apply(workspace):
                self._validate_prefilter_source(workspace, criteria)
                previous = dict(workspace.get('prefilter', {}))
                if 'screeningScope' in criteria:
                    previous.pop('includeImported', None)
                if 'includeImported' in criteria:
                    previous.pop('screeningScope', None)
                if params and set(params).issubset(PREFILTER_SCOPE_KEYS):
                    workspace['prefilter'] = {**previous, **{key:criteria[key] for key in params}}
                else:
                    scope = {key:previous[key] for key in PREFILTER_SCOPE_KEYS if key in previous}
                    workspace['prefilter'] = {**scope, **criteria}
            self.store.mutate_workspace(workspace_id, apply)
        return self.store.get_workspace(workspace_id)

    def _filter_results(self, task_id, workspace_id):
        task = self.store.get_task(task_id)
        if task['kind'] != 'filter' or task['workspaceId'] != workspace_id:
            raise ValueError('请选择当前工作区的 AI 筛选任务。')
        title = task['params'].get('researchQuestion', {}).get('title')
        if not title or task['status'] in ('running', 'cancelling'):
            raise ValueError('请选择已结束且有标题的 AI 筛选任务。')
        assessments = {r['paper'].paper_id:r['assessment'] for r in task['results']
                       if r['assessment'].get('taskId') == task_id
                       and r['assessment'].get('researchQuestion', {}).get('title') == title}
        return title, assessments

    def filter_scores(self, task_id, workspace_id):
        """Return just the selected task's scores for the local count preview."""
        with self.lock:
            title, assessments = self._filter_results(task_id, workspace_id)
            return {'workspaceId':workspace_id, 'taskId':task_id, 'title':title,
                    'scores':{pid:Paper(assessment=value).ai_relevance for pid,value in assessments.items()}}

    def _selection(self, workspace, params, *, graph=False):
        """Resolve the list once from workspace data, without changing live assessments."""
        filters = selection_filters(params)
        assessments = {}
        if filters['filterLevel'] == 'prefilter':
            criteria = self._filter_criteria(workspace, {})
            criteria.pop('includeImported', None)
            criteria.setdefault('screeningScope', 'imported')
            filters.update(criteria)
        elif filters['filterLevel'] == 'ai':
            filters['filterTitle'], assessments = self._filter_results(filters['filterTaskId'], workspace['id'])

        # A graph task can resolve missing author metrics and refresh metadata before rechecking.
        initial = filters
        if graph and filters['filterLevel'] == 'prefilter':
            initial = ({**filters, 'groups':[prefilter_filters({})]} if params.get('refreshMetadata')
                       else without_author_filter(filters))
        papers = workspace['papers']
        ids = dict.fromkeys(workspace['importedIds'])
        if filters['includeDiscovered']:
            ids.update(dict.fromkeys(pid for pid,p in papers.items() if not p.imported and p.sources))
        selected = []
        for pid in ids:
            paper = papers[pid]  # A private workspace read, never written back as a whole
            paper.set_assessment(assessments.get(pid))
            if paper.matches_export(initial):
                selected.append(paper)
        return filters, selected

    @staticmethod
    def _legacy_export_selection(workspace, kind, params, refresh):
        scope = params.get('paperScope', 'screened') if kind == 'inspect' else 'screened'
        if scope not in ('imported', 'screened'):
            raise ValueError('请选择有效的引用图论文范围。')
        explicit_scope = kind == 'inspect' and 'paperScope' in params
        if scope == 'imported':
            export_papers = [workspace['papers'][pid] for pid in dict.fromkeys(workspace['importedIds'])]
            filters = {}
        else:
            saved = {key:value for key,value in workspace.get('prefilter', {}).items() if key != 'screeningScope'}
            if explicit_scope:
                criteria = {**saved, 'relevanceThreshold':params.get('relevanceThreshold', 0)}
            else:
                # Legacy requests can replace grouped criteria with explicit flat fields.
                if 'groups' not in params and any(key in params for key in prefilter_filters({})):
                    saved = {key:value for key,value in saved.items() if key != 'groups'}
                if 'includeImported' in params and type(params['includeImported']) is not bool:
                    raise ValueError('包括导入 paper 必须是布尔值。')
                criteria = {**saved, **{key:value for key,value in params.items()
                                        if key not in DISCOVERY_SCOPE_KEYS}}
            filters = export_filters({**criteria, 'includeImported':saved.get('includeImported', False)})
            # Resolve unknown author metrics inside the resumable task.
            initial_filters = without_author_filter(filters)
            if refresh:
                export_papers = [p for p in workspace['papers'].values() if
                                 p.matches_export_score(filters) and not p.prefilter_source_exclusions(filters)]
            else:
                export_papers = [p for p in workspace['papers'].values() if p.matches_export(initial_filters)]
        if explicit_scope:
            filters['paperScope'] = scope
        return filters, export_papers

    def start(self, workspace_id, kind, params=None, background=True, *, instruction_upload=None):
        params = copy.deepcopy(params or {})
        export_papers = None
        instruction_content = None
        extraction = None
        if kind not in ('import', 'refresh', 'discover', 'filter', 'inspect', 'export', 'extract'):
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
            elif kind == 'refresh':
                if not workspace['importedIds']:
                    raise ValueError('请先导入至少一篇论文。')
                params = {'paperIds':list(dict.fromkeys(workspace['importedIds']))}
            elif kind == 'extract':
                if 'inspectionId' in params:
                    source = self._inspection_snapshot(params['inspectionId'], workspace_id)
                    scope = {'inspectionId':source['taskId'], 'inspectionSha256':source['sha256']}
                    if 'filterLevel' in source['params']:
                        scope['selection'] = {k:v for k,v in source['params'].items() if k != 'paperIds'}
                    export_papers = [Paper.from_dict(p) for p in source['papers']]
                else:
                    self._ready(workspace)
                    if 'filterLevel' not in params:
                        raise ValueError('请选择查验结果或设置回顾范围。')
                    selection, export_papers = self._selection(workspace, params)
                    if not export_papers:
                        raise ValueError('当前回顾范围没有入选论文。')
                    scope = {'selection':selection}
                instruction_file = None
                if instruction_upload is not None:
                    filename, instruction_content = instruction_upload
                    instruction_file = codex_agent.instruction_metadata(filename, instruction_content)
                params = {**scope, **self._extraction_params(params, instruction_file)}
            else:
                self._ready(workspace)
                if kind == 'discover':
                    params = {}
                if kind == 'filter':
                    self._validate_filter(params)
                    criteria = self._filter_criteria(workspace, params)
                    candidates = self.candidates(workspace, criteria)
                    if not candidates:
                        raise ValueError('当前范围内没有通过预筛选的论文；请调整待筛选范围或预筛选条件。')
                    params['paperIds'] = [p.paper_id for p in candidates]
                    params['prefilter'] = criteria
                    for key, default in (('sourceId', ''), ('direction', 'all')):
                        if key in params:
                            params[key] = criteria.get(key, default)
                if kind == 'export' and 'inspectionId' in params:
                    inspection_id = params['inspectionId']
                    source = self._inspection_snapshot(inspection_id, workspace_id)
                    export_papers = [Paper.from_dict(p) for p in source['papers']]
                    extraction = self._matching_extraction(workspace_id, source['params'], export_papers)
                    # A linked export always uses exactly the graph the user inspected.
                    params = {**source['params'], 'inspectionId':inspection_id,
                              'paperIds':[p.paper_id for p in export_papers]}
                elif kind in ('inspect', 'export'):
                    strict = params.get('strictPagination', False)
                    refresh = params.get('refreshMetadata', False)
                    if type(strict) is not bool:
                        raise ValueError('严格分页补全必须是布尔值。')
                    if type(refresh) is not bool:
                        raise ValueError('刷新后导出必须是布尔值。')
                    if any(key in params for key in ('filterLevel', 'includeDiscovered', 'forceIncludeImported', 'filterTaskId')):
                        filters, export_papers = self._selection(workspace, params, graph=True)
                    else:
                        filters, export_papers = self._legacy_export_selection(workspace, kind, params, refresh)
                    params = {'paperIds':[p.paper_id for p in export_papers],
                              'strictPagination':strict, 'refreshMetadata':refresh, **filters}
            task = {'id':uuid.uuid4().hex, 'workspaceId':workspace_id, 'kind':kind, 'params':params,
                    'created':time.time(), 'status':'running', 'message':'正在准备…', 'error':'', 'warnings':[],
                    'progress':{'started':time.time(), 'updated':time.time(), 'done':0, 'total':0, 'unit':'篇'}}
            if kind == 'extract':
                task['selectionKey'] = selection_key(params.get('selection', {}), export_papers)
            if extraction is not None:
                task['extractionId'] = extraction['taskId']
            if export_papers is None:
                self.store.create_task(task)
            else:
                self.store.create_task(task, export_papers=export_papers, instruction_content=instruction_content,
                                       extraction=extraction)
            if kind == 'filter':
                self._activate_filter(task, [])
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
        question = params.get('researchQuestion')
        if not isinstance(question, dict):
            raise ValueError('请填写研究问题题目 / 标签和核心问题。')
        fields = (('title', '研究问题题目'), ('summary', 'Survey 核心问题（一句话）'),
                  ('inclusionCriteria', '核心准入条件'), ('nonCoreCriteria', '不作为核心纳入条件'),
                  ('boundaryPrinciples', '边界原则'))
        normalized = {}
        for key, label in fields:
            value = question.get(key, '')
            if not isinstance(value, str):
                raise ValueError(f'{label}必须是文本。')
            normalized[key] = value.strip()
        if not normalized['summary']:
            raise ValueError('请用一句话概述 Survey 的核心问题。')
        if not normalized['title']:
            raise ValueError('请填写研究问题题目 / 标签。')
        if len(normalized['title']) > 200:
            raise ValueError('研究问题题目最多 200 字。')
        if sum(len(normalized[key]) for key, _ in fields[1:]) > 20000:
            raise ValueError('研究问题的四项内容合计最多 20000 字。')
        # Only these four content fields enter the model context. The title
        # is a local label, and a client-supplied query cannot override them.
        params['researchQuestion'] = normalized
        params['query'] = '\n\n'.join(f'{label}：\n{normalized[key] or "（未设置）"}'
                                      for key, label in fields[1:]) + (
            '\n\n请围绕核心问题判断相关性，并遵守核心准入条件和边界原则。'
            '“不作为核心纳入条件”中列出的因素不得单独作为必须满足的门槛；'
            '未设置的部分不增加额外条件。')
        if not isinstance(params.get('model'), str) or not params['model'].strip():
            raise ValueError('请填写筛选模型。')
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
            task = self.task_details(task_id)
            self._idle(task['workspaceId'])
            if task['status'] not in ('failed', 'cancelled', 'interrupted', 'partial'):
                raise ValueError('此任务无需继续。')
            if task['kind'] == 'filter':
                self._validate_filter(task['params'])
                if 'prefilter' not in task['params']:
                    workspace = self.store.get_workspace(task['workspaceId'])
                    criteria = self._filter_criteria(workspace, task['params'], legacy_task=True)
                    allowed = {paper.paper_id for paper in self.candidates(workspace, criteria)}
                    selected = [pid for pid in task['params']['paperIds'] if pid in allowed]
                    if not selected:
                        raise ValueError('当前预筛选条件下没有需要继续 AI 筛选的论文。')
                    task['params'].update(paperIds=selected, prefilter=criteria)
                self._activate_filter(task, self.store.get_task(task_id)['results'])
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
            paper = Paper.from_sources(record, row['input'], old, imported=True)
            paper.provided = {**(old or {}).get('provided', {}), **row['input']}
            self.store.save_papers(workspace_id, [paper])
            def edit(workspace):
                if paper.paper_id not in workspace['importedIds']:
                    workspace['importedIds'].append(paper.paper_id)
                entry = next(r for r in workspace['imports'] if r['id'] == row['id'])
                entry.update(status='enriching', paperId=paper.paper_id, candidates=[],
                             error='正在查询首位、末位作者累计被引次数。')
            self.store.mutate_workspace(workspace_id, edit)
        return paper

    def _complete_import_enrichment(self, workspace_id, rows, ctx=None):
        """Finish imported rows after endpoint author metrics have been queried."""
        by_paper = {}
        for row in rows:
            by_paper.setdefault(row['paperId'], []).append(row)

        def finish(pid):
            for row in by_paper[pid]:
                self._import_row(workspace_id, row['id'], status='resolved', error='')
                if ctx:
                    ctx.step()

        self._enrich_papers(workspace_id, by_paper, ctx, finish)

    def _enrich_papers(self, workspace_id, paper_ids, ctx=None, on_complete=None):
        """Collect current endpoint author metrics for the stored paper identities."""
        by_author, remaining = {}, {}
        with self.lock:
            papers = self.store.get_papers(workspace_id, dict.fromkeys(paper_ids))
            for pid,paper in papers.items():
                paper.set_authors(paper.authors)
                remaining[pid] = set()
                for key in ('firstAuthor', 'lastAuthor'):
                    author_id = (paper.get(key) or {}).get('authorId')
                    if author_id:
                        by_author.setdefault(author_id, set()).add(pid)
                        remaining[pid].add(author_id)
            self.store.save_papers(workspace_id, papers.values())

        def finish(pid):
            if ctx:
                ctx.check()
                for key, label in (('firstAuthor', '首位'), ('lastAuthor', '末位')):
                    if (papers[pid].get(key) or {}).get('citationCount') is None:
                        ctx.warning(pid, f'{label}作者、authorId 或累计被引次数未知。', key)
            if on_complete:
                on_complete(pid)

        for pid,ids in remaining.items():
            if not ids:
                finish(pid)

        def save_metrics(author_id, record):
            if ctx:
                ctx.check()
            with self.lock:
                for pid in by_author[author_id]:
                    # A screening history may have been deleted during the API request.
                    paper = self.store.get_paper(workspace_id, pid)
                    if (paper.first_author or {}).get('authorId') == author_id:
                        paper.set_first_author_metrics(record)
                    else:
                        paper.set_last_author_metrics(record)
                    self.store.save_papers(workspace_id, [paper])
                    papers[pid] = paper
                    remaining[pid].discard(author_id)
                    if not remaining[pid]:
                        finish(pid)
        self.client.author_metrics(list(by_author), ctx, save_metrics)
        return papers

    def _run_import(self, ctx):
        workspace_id = ctx.task['workspaceId']
        workspace = self.store.get_workspace(workspace_id, include_papers=False)
        row_ids = set(ctx.task['params']['rowIds'])
        task_rows = [r for r in workspace['imports'] if r['id'] in row_ids]
        saved = {r['id'] for r in task_rows if r['status'] in ('enriching', 'resolved')}
        done = sum(r['status'] in ('resolved', 'ignored') for r in task_rows)
        rows = [r for r in task_rows if r['id'] not in saved and r['status'] != 'ignored']
        ctx.status(total=len(task_rows), done=done, saved=len(saved), phase='metadata' if rows else 'authors')
        by_identifier, supplied_records = {}, {}
        for row in rows:
            supplied = row['input']
            identifier = supplied.get('paperId') or identifier_from_url(supplied.get('url'))
            if identifier:
                by_identifier.setdefault(identifier, []).append(row)
            if re.fullmatch(r'[a-fA-F0-9]{40}', supplied.get('paperId', '')) and all(
                    supplied.get(key) is not None and supplied.get(key) != ''
                    for key in ('abstract', 'citationCount', 'date')):
                supplied_records[row['id']] = supplied
        def commit(row, record):
            ctx.check()
            if row['id'] in supplied_records:
                record = {**record, 'title':row['input']['title']}
            paper = self._commit_import(workspace_id, row, record)
            saved.add(row['id'])
            if paper.metadata_missing:
                ctx.warning(paper.paper_id, '数据源未提供部分字段：' + '、'.join(paper.metadata_missing))

        def save_batch(records):
            before = len(saved)
            try:
                for identifier, record in records.items():
                    for row in by_identifier[identifier]:
                        metadata = record or supplied_records.get(row['id'])
                        if metadata:
                            commit(row, metadata)
            finally:
                if len(saved) != before:
                    ctx.status(saved=len(saved))

        if by_identifier:
            self.client.metadata(list(by_identifier), ctx, on_batch=save_batch)
        for row in rows:
            if row['id'] in saved:
                continue
            ctx.check()
            ctx.status('正在导入 · ' + row['input']['title'])
            candidates = self.client.search_title(row['input']['title'], ctx)
            exact = [p for p in candidates if title_key(p.get('title') or '') == title_key(row['input']['title'])]
            if len(exact) == 1:
                commit(row, exact[0])
                ctx.status(saved=len(saved))
            else:
                normalized = [Paper.from_sources(p) for p in candidates]
                self._import_row(workspace_id, row['id'], status='review' if candidates else 'not_found', candidates=normalized,
                                 error='请选择正确的论文匹配。' if candidates else '未找到论文，可补充 paperId 后重试。')
                ctx.step()
        staged = [r for r in self.store.get_workspace(workspace_id, False)['imports']
                  if r['id'] in row_ids and r['status'] == 'enriching']
        if staged:
            ctx.check()
            ctx.status('正在查询首末作者累计被引量…', phase='authors')
            self._complete_import_enrichment(workspace_id, staged, ctx)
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
                paper = self._commit_import(workspace_id, row, record)
                self._complete_import_enrichment(workspace_id, [{'id':row_id, 'paperId':paper.paper_id}])
        return self.store.get_workspace(workspace_id)

    @staticmethod
    def _graph_paper(old, data):
        supplied = {key:old.provided[key] for key in ('label', 'url', 'abstract', 'venue') if old.provided.get(key)}
        supplied['date'] = old.date or ''
        paper = old.with_metadata(data['record'], supplied)
        for kind, graph in data['graphs'].items():
            paper.set_graph(kind, graph)
        return paper

    @staticmethod
    def _discovered_paper(pid, old, record, sources):
        metadata = Paper.merge_metadata(old, record, {'paperId':pid})
        paper = Paper.from_sources(metadata, (old or {}).get('provided'), old)
        paper.add_sources(sources)
        return paper

    def _run_refresh(self, ctx):
        task = ctx.task
        workspace_id = task['workspaceId']
        ids = task['params']['paperIds']
        imported = set(self.store.get_workspace(workspace_id, include_papers=False)['importedIds'])
        results = {r['paperId']:r['status'] for r in self.store.get_task(task['id'])['results']}
        ctx.status('正在重新查询导入论文的元数据和双向引用…', total=len(ids),
                   done=sum(status != 'graph' for status in results.values()))

        def save_status(pid, status):
            self.store.save_result(task['id'], pid, {'paperId':pid, 'status':status})
            results[pid] = status
            if status != 'graph':
                ctx.step()

        def unavailable(pid):
            ctx.check()
            ctx.warning(pid, 'Semantic Scholar 未返回此论文，已保留原数据。')
            save_status(pid, 'unavailable')

        def save_graph(pid, data):
            ctx.check()
            sources, related = {}, {}
            for direction, graph in data['graphs'].items():
                for neighbor in graph['ids']:
                    if neighbor not in imported:
                        sources.setdefault(neighbor, []).append({'paperId':pid, 'kind':direction})
                for neighbor, record in graph['records'].items():
                    if neighbor in sources:
                        related[neighbor] = Paper.merge_metadata(related.get(neighbor), record)

            with self.lock:
                old = self.store.get_papers(workspace_id, [pid, *sources])
                seed = old[pid]
                graphs = {}
                for direction, graph in data['graphs'].items():
                    if graph['status'] != 'complete':
                        known = seed.get(direction)
                        merged = list(dict.fromkeys(graph['ids'] + (known or [])))
                        if len(merged) > len(graph['ids']):
                            graph = {**graph, 'ids':merged,
                                     'warnings':[*graph['warnings'], '引用列表不完整，已保留此前取得的关系。']}
                        elif not merged and graph['status'] == 'unavailable':
                            graph = {**graph, 'ids':known}
                    graphs[direction] = graph
                paper = self._graph_paper(seed, {'record':Paper.merge_metadata(seed, data['record']), 'graphs':graphs})
                neighbors = [self._discovered_paper(key, old.get(key), related.get(key), provenance)
                             for key, provenance in sources.items()]
                self.store.save_papers(workspace_id, [paper, *neighbors])
                if paper.metadata_missing:
                    ctx.warning(pid, '数据源未提供部分字段：' + '、'.join(paper.metadata_missing))
                for direction, graph in graphs.items():
                    for message in graph['warnings']:
                        ctx.warning(pid, message, direction)
                save_status(pid, 'graph')

        pending = self.store.get_papers(workspace_id, [pid for pid in ids if pid not in results])
        self.client.graphs(list(pending.values()), True, ctx, save_graph, include_metadata=True, on_missing=unavailable)
        ctx.check()
        ctx.status('正在更新导入论文首末作者累计被引次数…')
        self._enrich_papers(workspace_id, [pid for pid in ids if results[pid] == 'graph'], ctx,
                            lambda pid:save_status(pid, 'updated'))
        ctx.check()
        updated = sum(status == 'updated' for status in results.values())
        unavailable_count = len(ids) - updated
        ctx.status(f'已更新 {updated}/{len(ids)} 篇导入论文。' +
                   (f'上游未返回 {unavailable_count} 篇，已保留原数据。' if unavailable_count else ''))

    def _merge_graph(self, workspace_id, paper_id, data, ctx):
        with self.lock:
            ctx.task['warnings'] = [w for w in ctx.task['warnings']
                                    if not (w['paperId']==paper_id and w['kind'] in data['graphs'])]
        old = (self.store.export_paper(ctx.task['id'], paper_id) if ctx.task['kind'] in ('inspect', 'export')
               else self.store.get_paper(workspace_id, paper_id))
        paper = self._graph_paper(old, data)
        if paper.metadata_missing:
            ctx.warning(paper_id, '数据源未提供部分字段：' + '、'.join(paper.metadata_missing))
        for kind, graph in data['graphs'].items():
            for message in graph['warnings']:
                ctx.warning(paper_id, message, kind)
        if ctx.task['kind'] in ('inspect', 'export'):
            self.store.save_export_paper(ctx.task['id'], paper)
            live = self.store.get_paper(workspace_id, paper_id)
            self.store.save_papers(workspace_id, [self._graph_paper(live, data)])
        else:
            self.store.save_papers(workspace_id, [paper])
        ctx.step()

    def _run_discover(self, ctx):
        workspace_id = ctx.task['workspaceId']
        workspace = self.store.get_workspace(workspace_id)
        self._ready(workspace)
        seeds = [workspace['papers'][pid] for pid in workspace['importedIds']]
        ctx.plan(len(seeds))
        ctx.status('正在搜索双向引用并收集论文信息…')
        related = {}
        def collect_graph(paper_id, data):
            self._merge_graph(workspace_id, paper_id, data, ctx)
            for graph in data['graphs'].values():
                for pid, record in graph.get('records', {}).items():
                    related[pid] = Paper.merge_metadata(related.get(pid), record)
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
                paper = self._discovered_paper(pid, workspace['papers'].get(pid), related.get(pid), provenance)
                # Newly discovered papers retain references/citations=None: no second hop.
                workspace['papers'][pid] = paper
                additions.append(paper)
                if len(additions) == 50:
                    self.store.save_papers(workspace_id, additions)
                    additions.clear()
            self.store.save_papers(workspace_id, additions)

        missing = sum(bool(workspace['papers'][pid].missing_metadata()) for pid in sources)
        ctx.task['stats'] = {'discovery':{'discovered':len(sources), 'missingMetadata':missing}}
        ctx.check()
        ctx.status('正在查询发现论文首末作者累计被引次数…')
        completed = 0
        def enriched(pid):
            nonlocal completed
            completed += 1
            ctx.status(f'正在查询发现论文首末作者累计被引次数 · {completed}/{len(sources)} 篇…')
        self._enrich_papers(workspace_id, sources, ctx, enriched)
        ctx.check()
        ctx.status(f'引用搜索完成，找到 {len(sources)} 篇新增论文，其中 {missing} 篇基础信息存在缺失。')

    @staticmethod
    def _combine(verdicts, requested):
        valid = [v for v in verdicts if type(v.get('relevant')) is bool and not v.get('error')]
        positives = [v for v in valid if v['relevant']]
        failures = [v for v in verdicts if v.get('error')]
        chosen = (positives or failures or valid or [{'reason':'已取消，未取得完整判断。'}])[0]
        return {'relevance':len(positives) / len(valid) if valid else None,
                'reason':chosen['reason'], 'error':not valid,
                'votes':{'relevant':len(positives), 'valid':len(valid), 'failed':len(failures)},
                'candidates':verdicts,
                'complete':len(valid) == requested}

    def _run_filter(self, ctx):
        task, workspace_id = ctx.task, ctx.task['workspaceId']
        params = task['params']
        include_imported = params['prefilter'].get('includeImported', True)
        judgments = params.get('judgmentsPerPaper', 1)
        old_results = self.store.get_task(task['id'])['results']
        done_ids = {r['paper'].paper_id for r in old_results
                    if r['assessment'].get('complete') and not r['assessment'].get('error')
                    and r['assessment'].get('votes', {}).get('valid', 0) >= judgments}
        targets = [self.store.get_paper(workspace_id, pid) for pid in params['paperIds'] if pid not in done_ids]
        targets = [p for p in targets if p and (include_imported or not p.imported)]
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
        def judge_paper(paper):
            acquired = False
            try:
                while not acquired:
                    ctx.check()
                    acquired = self.requests.acquire(timeout=.2)
                ctx.check()
                verdicts = self.client.judge(paper, params['query'], params['model'],
                                             params.get('effort', 'default'), ctx, n=judgments)
            except Cancelled:
                return None
            except Exception as exc:
                verdict = {'relevant':None, 'reason':str(exc), 'error':True}
                if isinstance(exc, UpstreamError):
                    verdict.update(httpStatus=exc.status, errorCode=exc.code)
                if isinstance(exc, UpstreamError) and exc.status in (400, 401, 403, 404, 429) or any(
                    token in str(exc) for token in ('HTTP 400', '未配置 OPENAI')):
                    fatal.set()
                    with self.lock:
                        task['error'] = task['error'] or str(exc)
                verdicts = [dict(verdict) for _ in range(judgments)]
            finally:
                if acquired:
                    self.requests.release()
            ctx.step(judgments)
            return verdicts

        def worker():
            while not ctx.cancel.is_set() and not fatal.is_set():
                with claim_lock:
                    if ctx.cancel.is_set() or fatal.is_set():
                        return
                    paper = next(remaining, None)
                if paper is None:
                    return
                verdicts = judge_paper(paper)
                if verdicts is None:
                    continue
                assessment = {**self._combine(verdicts, judgments), 'taskId':task['id'], 'query':params['query'],
                              'model':params['model'], 'updated':time.time()}
                assessment['researchQuestion'] = copy.deepcopy(params['researchQuestion'])
                if include_imported:
                    assessment['includeImported'] = True
                with self.lock:
                    if task.get('deleted'):
                        continue
                    def edit(current):
                        if not current.imported or include_imported:
                            current.set_assessment(assessment)
                    self.store.edit_paper(workspace_id, paper.paper_id, edit)
                    self.store.save_result(task['id'], paper.paper_id, {'paper':paper, 'assessment':assessment})
        count = min(params.get('concurrency', 1), len(targets))
        ctx.status(f'正在评分 {len(targets)} 篇论文 · 每篇一次请求、{judgments} 个候选判定…')
        workers = [threading.Thread(target=guard, args=(worker,), daemon=True) for _ in range(count)]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join()
        results = self.store.get_task(task['id'])['results'] if not task.get('deleted') else []
        failed = sum(not r['assessment'].get('complete') or r['assessment'].get('error', False) for r in results)
        scored = sum(Paper(assessment=r['assessment']).relevance is not None for r in results)
        task['stats'] = {'total':len(params['paperIds']), 'finished':len(results), 'failed':failed,
                         'scored':scored}
        ctx.status('AI 评分结束，已保存 relevance；导出时按阈值筛选。')
        return 'failed' if fatal.is_set() or failed and not scored else 'partial' if failed else 'completed'

    def _export_author_info(self, papers, ctx):
        workspace_id = ctx.task['workspaceId']
        missing = [p.paper_id for p in papers if p.authors is None]
        def save_metadata(pid, record):
            ctx.check()
            old = self.store.export_paper(ctx.task['id'], pid)
            # This lookup supplies author identities only; retain other export criteria.
            paper = old.with_metadata({'paperId':pid, 'authors':(record or {}).get('authors')})
            self.store.save_export_paper(ctx.task['id'], paper)
            live = self.store.get_paper(workspace_id, pid)
            self.store.save_papers(workspace_id, [live.with_metadata({'paperId':pid, 'authors':paper.authors})])
        self.client.metadata(missing, ctx, save_metadata)
        papers = [self.store.export_paper(ctx.task['id'], p.paper_id) for p in papers]
        by_author = {}
        for paper in papers:
            author_id = (paper.last_author or {}).get('authorId')
            if author_id:
                by_author.setdefault(author_id, []).append(paper)
        def save_author(author_id, record):
            ctx.check()
            for paper in by_author[author_id]:
                paper.set_last_author_metrics(record)
                self.store.save_export_paper(ctx.task['id'], paper)
                live = self.store.get_paper(workspace_id, paper.paper_id)
                if (live.last_author or {}).get('authorId') == author_id:
                    live.set_last_author_metrics(record)
                    self.store.save_papers(workspace_id, [live])
        self.client.author_metrics(list(by_author), ctx, save_author)
        for paper in papers:
            ctx.task['warnings'] = [w for w in ctx.task['warnings']
                                    if not (w['paperId'] == paper.paper_id and w['kind'] == 'lastAuthor')]
            if (paper.last_author or {}).get('citationCount') is None:
                ctx.warning(paper.paper_id, '末位作者、authorId 或累计引用量未知，已按末位作者筛选条件排除。', 'lastAuthor')
        return papers

    def _resolve_export_authors(self, papers, filters, ctx):
        groups = prefilter_groups(filters)
        pending = [p for p in papers if
                   not (p.imported and (filters.get('forceIncludeImported') or filters.get('includeImported') is False)) and
                   not any(group.get('minLastAuthorCitations') is None and p.matches_prefilter(group) for group in groups)
                   and any(group.get('minLastAuthorCitations') is not None and
                           p.matches_prefilter(without_author_filter(group)) for group in groups)]
        resolved = {p.paper_id:p for p in self._export_author_info(pending, ctx)} if pending else {}
        return [resolved.get(p.paper_id, p) for p in papers], list(resolved.values())

    def _run_inspect(self, ctx):
        self._run_export(ctx)

    def _run_export(self, ctx):
        workspace_id = ctx.task['workspaceId']
        frozen = self.store.export_snapshot(ctx.task['id'], final=True)
        if frozen:
            self._finish_inspection(ctx, frozen) if ctx.task['kind'] == 'inspect' else self._package_export(ctx, frozen)
            return
        if ctx.task['params'].get('inspectionId'):
            self._export_inspection(ctx)
            return
        task_id = ctx.task['id']
        strict = ctx.task['params'].get('strictPagination', False)
        imported_only = ctx.task['params'].get('paperScope') == 'imported'
        # Persist exclusions with the task so continuing it uses the same selection.
        excluded = {w['paperId']:w['message'] for w in ctx.task['warnings'] if w['kind'] == 'graphExcluded'}
        unavailable = {w['paperId'] for w in ctx.task['warnings'] if w['kind'] == 'graphUnavailable'}
        papers = self.store.export_papers(ctx.task['id'])
        options = ctx.task['params']
        filters = options if 'filterLevel' in options else export_filters({'includeImported':False} if imported_only else options)
        if ctx.task['params']['refreshMetadata']:
            pending = self.store.export_papers(ctx.task['id'], pending_refresh=True)
            ctx.plan(len(pending))
            def refreshed(pid, record):
                if record and record['paperId'] != pid:
                    raise ValueError('导出刷新返回的 paperId 与请求不匹配。')
                old = self.store.export_paper(ctx.task['id'], pid)
                paper = old.with_metadata(Paper.merge_metadata(old, record), old.provided)
                self.store.save_export_paper(ctx.task['id'], paper, refreshed=True)
                live = self.store.get_paper(workspace_id, pid)
                self.store.save_papers(workspace_id, [live.with_metadata(Paper.merge_metadata(live, record), live.provided)])
                ctx.step()
            self.client.metadata([p.paper_id for p in pending], ctx, refreshed)
            papers = self.store.export_papers(ctx.task['id'])
            # Refresh the whole scored scope BEFORE metadata criteria can exclude it.
            papers = [p for p in papers if p.matches_export(without_author_filter(filters))]
        papers = [p for p in papers if p.paper_id not in excluded]
        if any(group.get('minLastAuthorCitations') is not None for group in prefilter_groups(filters)):
            papers, checked = self._resolve_export_authors(papers, filters, ctx)
            unknown = sum((p.last_author or {}).get('citationCount') is None for p in checked)
            passed = sum(p.matches_export(filters) for p in checked)
            selected = [p for p in papers if p.matches_export(filters)]
            ctx.task.setdefault('stats', {})['authors'] = {'checkedPapers':len(checked),
                'unknownPapers':unknown, 'belowMinimumPapers':len(checked)-unknown-passed, 'passedPapers':passed}
            papers = selected
        graph_stats = ctx.task.setdefault('stats', {}).setdefault('graph', {
            'strict':strict, 'requests':0, 'elapsedSeconds':0, 'checkedPapers':0,
            'papersWithNewEdges':0, 'newInternalEdges':0, 'skippedDirections':0})
        graph_total = ctx.task['progress']['done']+len(papers)+len(excluded)+1
        ctx.plan(graph_total, '项')
        if excluded or unavailable:
            ctx.step(len(excluded) + len(unavailable))

        by_id = {p.paper_id:p for p in papers}
        def unavailable_graph(pid, reason):
            ctx.check()
            paper = by_id[pid]
            message = f'《{paper.title or paper.label or pid}》：{reason}'
            if imported_only or 'filterLevel' in filters:
                ctx.warning(pid, message + ' 已保留论文和此前已知的引用关系。', 'graphUnavailable')
            else:
                ctx.warning(pid, message, 'graphExcluded')
                excluded[pid] = message
            ctx.step()

        unavailable_handlers = {
            'on_missing':lambda pid:unavailable_graph(pid, 'Semantic Scholar 未返回该论文的引用数据。'),
            'on_mismatch':lambda pid:unavailable_graph(pid, 'Semantic Scholar 返回的 paperId 与请求不一致。'),
        } if imported_only or 'filterLevel' in filters or strict and ctx.task['kind'] == 'inspect' else {}
        # Collect the entire batch graph BEFORE pagination, so cross-paper duplicates
        # never inflate the measured benefit of later supplemental requests.
        batch = self.client.graphs([p for p in papers if p.paper_id not in unavailable], True, ctx,
            lambda pid,data:self._merge_graph(workspace_id, pid, data, ctx),
            strict_pagination=False, **unavailable_handlers)
        papers = [p for p in papers if p.paper_id not in excluded]
        results = self.store.get_task(task_id)['results']
        baseline = next((r for r in results if r.get('kind')=='graphBaseline'), None)
        if baseline is None:
            initial = [self.store.export_paper(ctx.task['id'], p.paper_id) for p in papers]
            baseline = {'kind':'graphBaseline', 'edges':[list(e) for e in sorted(internal_edges(initial))],
                        'paperIds':[pid for pid,data in batch.items() if any(not g.get('terminal') for g in data['graphs'].values())]}
            self.store.save_result(ctx.task['id'], '__batch_graph__', baseline)
        before = {tuple(e) for e in baseline['edges']}
        comparisons = {r['paperId']:r for r in results if r.get('kind')=='graphSupplement'}
        ids = {p.paper_id for p in papers}
        def update_yield():
            gains_by_paper = [{tuple(edge) for edge in r['newEdges'] if all(pid in ids for pid in edge)}
                              for r in comparisons.values()]
            gains = set().union(*gains_by_paper)
            graph_stats.update(checkedPapers=len(comparisons), papersWithNewEdges=sum(bool(edges) for edges in gains_by_paper),
                               newInternalEdges=len(gains))
        update_yield()
        graph_stats['skippedDirections'] = sum(not g.get('terminal') for data in batch.values() for g in data['graphs'].values())
        if strict:
            pending = [self.store.export_paper(task_id, pid) for pid in baseline['paperIds']
                       if pid in ids and pid not in comparisons]
            ctx.plan(graph_total+len(pending), '项')
            def collect_supplement(pid, data):
                self._merge_graph(workspace_id, pid, data, ctx)
                paper = self.store.export_paper(ctx.task['id'], pid)
                gained = internal_edges([paper], ids)-before
                result = {'kind':'graphSupplement', 'paperId':pid, 'newEdges':[list(e) for e in sorted(gained)]}
                self.store.save_result(ctx.task['id'], pid, result)
                comparisons[pid] = result
                update_yield()
                ctx.status(f'严格分页补全 · 已检查 {graph_stats["checkedPapers"]} 篇，新增 {graph_stats["newInternalEdges"]} 条清单内边')
            self.client.graphs(pending, True, ctx, collect_supplement, strict_pagination=True, metrics=graph_stats)
            graph_stats['skippedDirections'] = 0
        ctx.check()
        selected = [self.store.export_paper(ctx.task['id'], p.paper_id) for p in papers]
        if any(group.get('minLastAuthorCitations') is not None for group in prefilter_groups(filters)):
            # Graph metadata may have corrected author order or identity.
            selected, _ = self._resolve_export_authors(selected, filters, ctx)
        # Graph collection can update counts/dates; all final files must still match.
        selected = [p for p in selected if p.matches_export(filters)]
        ids = {p.paper_id for p in selected}
        update_yield()
        pdf_downloads = [] if ctx.task['kind'] == 'inspect' else self.export_files.download(ctx, selected)
        ctx.check()
        inputs = self.store.export_snapshot(ctx.task['id'])
        selected_ids = {p.paper_id for p in selected}
        decisions = [{'paperId':p.paper_id, 'selected':p.paper_id in selected_ids,
                      'reasons':[excluded[p.paper_id]] if p.paper_id in excluded else p.export_exclusions(filters),
                      'values':{'relevance':p.export_relevance(filters), 'citationCount':p.citation_count, 'date':p.date,
                                'abstractAvailable':bool((p.abstract or '').strip()), 'lastAuthor':p.last_author}}
                     for p in self.store.export_papers(ctx.task['id'])]
        stats = {**copy.deepcopy(ctx.task.get('stats', {})), 'papers':len(selected),
                 'edges':len(internal_edges(selected)), 'warnings':len(ctx.task['warnings']),
                 'excludedAfterRefresh':len(inputs['papers'])-len(selected)}
        snapshot = {
            'formatVersion':1, 'taskId':ctx.task['id'], 'workspaceId':workspace_id,
            'createdAt':inputs['createdAt'], 'finalizedAt':time.time(), 'params':inputs['params'],
            'inputPapers':inputs['papers'], 'papers':[{**p.to_dict(), 'relevance':p.export_relevance(filters)} for p in selected],
            'pdfDownloads':pdf_downloads,
            'decisions':decisions, 'warnings':copy.deepcopy(ctx.task['warnings']),
            'stats':stats}
        if ctx.task['kind'] == 'export':
            # Direct API exports only know their final membership after graph checks.
            report = self._matching_extraction(workspace_id, inputs['params'], snapshot['papers'], ctx.task['created'])
            if report is not None:
                snapshot['extraction'] = report
                ctx.task['extractionId'] = report['taskId']
        frozen = self.store.finalize_export(ctx.task['id'], snapshot)
        self._finish_inspection(ctx, frozen) if ctx.task['kind'] == 'inspect' else self._package_export(ctx, frozen)

    def _finish_inspection(self, ctx, frozen):
        ctx.task['snapshot'] = {'sha256':frozen['sha256'], 'finalizedAt':frozen['finalizedAt'],
                                'paperCount':len(frozen['papers']), 'refreshMetadata':frozen['params']['refreshMetadata']}
        ctx.task['stats'] = copy.deepcopy(frozen['stats'])
        ctx.task['warnings'] = copy.deepcopy(frozen['warnings'])
        ctx.step()
        skipped = sum(w['kind'] == 'graphExcluded' for w in frozen['warnings'])
        ctx.status(f'引用图已准备：{len(frozen["papers"])} 篇论文、{frozen["stats"]["edges"]} 条引用关系。'
                   + (f'已跳过 {skipped} 篇无法取得有效引用数据的论文。' if skipped else '') +
                   '可在下方查验，确认后点击“导出 ZIP”。')

    def _export_inspection(self, ctx):
        # The immutable source remains available even if its task is soft-deleted.
        source = self.store.export_snapshot(ctx.task['params']['inspectionId'], final=True)
        if source is None:
            raise ValueError('查验结果不存在，请重新补全引用图。')
        papers = self.store.export_papers(ctx.task['id'])
        ctx.task['stats'] = copy.deepcopy(source['stats'])
        ctx.task['warnings'] = copy.deepcopy(source['warnings'])
        pdf_downloads = self.export_files.download(ctx, papers)
        ctx.check()
        inputs = self.store.export_snapshot(ctx.task['id'])
        snapshot = {key:copy.deepcopy(value) for key,value in source.items() if key != 'sha256'}
        if 'extraction' in inputs:
            snapshot['extraction'] = inputs['extraction']
        snapshot.update(taskId=ctx.task['id'], createdAt=inputs['createdAt'], finalizedAt=time.time(),
                        params=ctx.task['params'], inspectionId=ctx.task['params']['inspectionId'],
                        inspectionSha256=source['sha256'], pdfDownloads=pdf_downloads,
                        warnings=copy.deepcopy(ctx.task['warnings']),
                        stats={**copy.deepcopy(ctx.task['stats']), 'warnings':len(ctx.task['warnings'])})
        self._package_export(ctx, self.store.finalize_export(ctx.task['id'], snapshot))

    def inspection_graph(self, task_id):
        snapshot = self._inspection_snapshot(task_id)
        fields = ('paperId', 'label', 'title', 'url', 'abstract', 'citationCount', 'date', 'venue',
                  'authors', 'firstAuthor', 'lastAuthor', 'imported', 'relevance')
        papers = [Paper.from_dict(p) for p in snapshot['papers']]
        return {'taskId':task_id, 'workspaceId':snapshot['workspaceId'], 'sha256':snapshot['sha256'],
                'finalizedAt':snapshot['finalizedAt'], 'params':snapshot['params'],
                'selectionKey':selection_key(snapshot['params'], papers),
                'papers':[{**{key:p.get(key) for key in fields}, 'pdfCandidates':p.pdf_candidates} for p in papers],
                'edges':[{'source':a, 'target':b} for a,b in sorted(internal_edges(papers))],
                'stats':snapshot['stats'], 'warnings':snapshot['warnings']}

    def _inspection_snapshot(self, task_id, workspace_id=None):
        if not isinstance(task_id, str) or not task_id:
            raise ValueError('请先补全引用图并选择查验结果。')
        task = self.store.get_task(task_id, include_results=False)
        if workspace_id is not None and task['workspaceId'] != workspace_id:
            raise ValueError('请选择当前工作区的查验结果。')
        snapshot = self.store.export_snapshot(task_id, final=True)
        if task['kind'] != 'inspect' or task['status'] != 'completed' or snapshot is None:
            raise ValueError('引用图尚未成功补全，暂不可查验。')
        return snapshot

    @staticmethod
    def _extraction_params(params, instruction_file=None):
        model = params.get('model', codex_agent.DEFAULT_MODEL)
        effort = params.get('effort', codex_agent.DEFAULT_EFFORT)
        concurrency = params.get('concurrency', codex_agent.DEFAULT_CONCURRENCY)
        if instruction_file is None:
            instructions = params.get('instructions')
            if not isinstance(instructions, str) or not instructions.strip() or len(instructions) > 20000:
                raise ValueError('请上传任务说明文件。')
            try:
                instructions.encode('utf-8')
            except UnicodeError:
                raise ValueError('抽取任务说明包含无效字符。') from None
            description = {'instructions':instructions.strip()}
        else:
            description = {'instructionFile':instruction_file}
        if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}', model.strip()):
            raise ValueError('请输入有效的 Codex 模型 ID。')
        if effort not in codex_agent.EFFORTS:
            raise ValueError('请选择有效的思考强度。')
        if type(concurrency) is not int or not 1 <= concurrency <= 16:
            raise ValueError('并行数量必须是 1–16 的整数。')
        return {**description, 'model':model.strip(), 'effort':effort, 'concurrency':concurrency}

    def _run_extract(self, ctx):
        task = ctx.task
        papers = self.store.export_papers(task['id'])
        completed = {result['paperId'] for result in self.store.get_task(task['id'])['results']
                     if result.get('kind') == 'extraction' and result['status'] == 'extracted'
                     and not codex_agent.extraction_error(result.get('extraction'))}
        with ExitStack() as resources:
            directory = None
            if any(p.paper_id not in completed and p.pdf_candidates for p in papers):
                status = self.agent.status()
                if not status['ready']:
                    raise ValueError(status['message'])
                metadata = task['params'].get('instructionFile')
                if metadata:
                    ctx.status('正在准备上传的任务说明…')
                    content = self.store.extraction_file(task['id'])
                    if content is None:
                        raise ValueError('找不到本任务的说明文件。请重新上传并开始新任务。')
                    directory = resources.enter_context(self.agent.prepare_instructions(metadata, content, ctx))
            return self._extract_papers(ctx, papers, completed, directory)

    def _extract_papers(self, ctx, papers, completed, instruction_directory):
        task = ctx.task
        downloads = self.export_files.download(ctx, papers, already_processed=completed)
        pdfs = {result['paperId']:result for result in downloads if result['status'] == 'downloaded'}
        pending = [paper for paper in papers if paper.paper_id in pdfs and paper.paper_id not in completed]
        total = len(pending)
        ctx.plan(ctx.task['progress']['done'] + total, '项')
        ctx.status(f'正在用 Codex 抽取 {total} 篇论文…')
        task['warnings'] = [warning for warning in task['warnings'] if warning['kind'] != 'extraction']

        def extract_one(paper):
            ctx.check()
            path = self.export_pdf_dir(task['id']) / pdfs[paper.paper_id]['filename']
            return self.agent.extract(path, paper, task['params'], ctx, instruction_directory=instruction_directory)

        failures = 0
        with ThreadPoolExecutor(max_workers=task['params']['concurrency']) as pool:
            futures = {pool.submit(extract_one, paper):paper for paper in pending}
            for future in as_completed(futures):
                paper = futures[future]
                result = {'kind':'extraction', 'paperId':paper.paper_id}
                try:
                    data = future.result()
                    if message := codex_agent.extraction_error(data):
                        raise ValueError(message)
                except Cancelled:
                    continue
                except (OSError, ValueError) as error:
                    message = str(error) if isinstance(error, ValueError) else '无法启动 Codex 或读取本地文件。'
                    result.update(status='extractionFailed', message=message)
                    ctx.warning(paper.paper_id, f'{paper.title} · {message}', 'extraction')
                    failures += 1
                else:
                    result.update(status='extracted', extraction=data)
                    completed.add(paper.paper_id)
                self.store.save_result(task['id'], '__extraction__' + paper.paper_id, result)
                ctx.step()
        ctx.check()
        skipped = len(papers) - len(downloads)
        failed = len(downloads) - len(pdfs) + failures
        task['stats'].update(papers=len(papers), extracted=len(completed), skipped=skipped, failed=failed)
        task['extractionResultVersion'] = 2
        ctx.status(self._extraction_summary(task['stats']))
        return 'partial' if failed else 'completed'

    @staticmethod
    def _extraction_summary(stats):
        return (f'已抽取 {stats["extracted"]}/{stats["papers"]} 篇 · 无 PDF 候选 {stats["skipped"]} 篇'
                f' · 失败 {stats["failed"]} 篇。')

    def _matching_extraction(self, workspace_id, params, papers, cutoff=None):
        key = selection_key(params, papers)
        if not key:
            return None
        def finished(task):
            return task['progress'].get('finished', task['created'])
        matches = (task for task in self.task_list(workspace_id)
                   if task['kind'] == 'extract' and task['status'] == 'completed'
                   and task.get('selectionKey') == key and (cutoff is None or finished(task) <= cutoff))
        latest = max(matches, key=finished, default=None)
        return self.extraction_result(latest['id']) if latest else None

    def _extraction_task_view(self, task):
        if task['kind'] == 'extract' and task['status'] == 'completed' and 'selectionKey' not in task:
            # Already completed v3 reviews predate the compact comparison key.
            task['selectionKey'] = selection_key(task['params'].get('selection', {}), self.store.export_papers(task['id']))
        if (task['kind'] != 'extract' or task['status'] not in ('completed', 'partial')
                or task.get('extractionResultVersion') == 2):
            return task
        results = task['results'] if 'results' in task else self.store.extraction_replies_with_error(task['id'])
        errors = {result['paperId']:message for result in results
                  if result.get('kind') == 'extraction' and result['status'] == 'extracted'
                  and (message := codex_agent.extraction_error(result.get('extraction')))}
        if not errors:
            return task
        stats = task['stats']
        correct_stats = {**stats, 'extracted':stats['extracted']-len(errors), 'failed':stats['failed']+len(errors)}
        warnings = [*task['warnings'], *({'paperId':pid, 'kind':'extraction', 'message':message}
                                         for pid, message in errors.items())]
        view = {**task, 'status':'partial', 'stats':correct_stats, 'warnings':warnings,
                'message':self._extraction_summary(correct_stats)}
        if 'results' in task:
            view['results'] = [
                {'kind':'extraction', 'paperId':result['paperId'], 'status':'extractionFailed',
                 'message':errors[result['paperId']]}
                if result.get('kind') == 'extraction' and result['paperId'] in errors else result
                for result in results]
        return view

    def task_details(self, task_id, include_results=False):
        with self.lock:
            return self._extraction_task_view(self.store.get_task(task_id, include_results))

    def task_list(self, workspace_id, filters_only=False):
        with self.lock:
            return [self._extraction_task_view(task) for task in self.store.list_tasks(workspace_id, filters_only)]

    def extraction_result(self, task_id):
        with self.lock:
            task = self.task_details(task_id, include_results=True)
            if task['kind'] != 'extract' or task['status'] not in ('completed', 'partial'):
                raise ValueError('文献抽取尚未完成，暂不可下载。')
            papers = self.store.export_papers(task_id)
        downloads = {result['paperId']:result for result in task['results'] if result.get('kind') == 'pdfDownload'}
        extracted = {result['paperId']:result for result in task['results'] if result.get('kind') == 'extraction'}
        rows = []
        for paper in papers:
            row = {'paperId':paper.paper_id, 'title':paper.title, 'label':paper.label}
            if task['params'].get('selection', {}).get('filterLevel') == 'ai':
                row['relevance'] = paper.stored_relevance
            pdf = downloads.get(paper.paper_id)
            if pdf is None:
                row.update(status='noPdf')
            elif pdf['status'] == 'failed':
                row.update(status='pdfDownloadFailed', message=pdf['message'])
            else:
                result = extracted[paper.paper_id]
                row.update(pdfUrl=pdf['url'], pdfSha256=pdf['sha256'],
                           **{key:value for key,value in result.items() if key not in ('kind', 'paperId')})
            rows.append(row)
        return {'formatVersion':1, 'taskId':task_id, 'params':task['params'], 'stats':task['stats'], 'papers':rows}

    def _package_export(self, ctx, frozen):
        self.export_files.package(ctx, frozen)

    def export_pdf_dir(self, task_id):
        return self.export_files.pdf_dir(task_id)

    def export_path(self, task_id):
        return self.export_files.path(task_id)

    def review(self, workspace_id, paper_id, value):
        # Keep a clear response for older clients without allowing score bypasses.
        raise ValueError('筛选通过与否由导出时的 relevance threshold 决定，请调整导出阈值。')

    def _activate_filter(self, task, results):
        """Display only this run's assessments, including completed papers on resume."""
        workspace_id = task['workspaceId']
        include_imported = task['params']['prefilter'].get('includeImported', True)
        assessments = {r['paper'].paper_id:r['assessment'] for r in results}
        papers = self.store.get_papers(workspace_id, task['params']['paperIds'])
        updated = []
        for pid, paper in papers.items():
            if include_imported or not paper.imported:
                paper.set_assessment(assessments.get(pid))
                updated.append(paper)
        self.store.save_papers(workspace_id, updated)
        self.store.mutate_workspace(workspace_id, lambda w:w.update(activeFilter=task['id']))

    def restore_filter(self, task_id):
        with self.lock:
            task = self.store.get_task(task_id)
            if task['kind'] != 'filter' or task['status'] in ('running', 'cancelling'):
                raise ValueError('请选择已经结束的筛选历史。')
            self._idle(task['workspaceId'])
            self._activate_filter(task, task['results'])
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
                if (paper.assessment or {}).get('taskId') == task_id:
                    paper.set_assessment(None)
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
            paper = old.with_metadata(supplied=supplied)
            paper.provided = {**old.provided, **supplied}
            self.store.save_papers(workspace_id, [paper])
        return paper
