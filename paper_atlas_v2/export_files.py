"""Task-local PDF downloads, integrity checks and atomic ZIP publication.

Selection and snapshot freezing remain in workflow.Service; this component
only materializes the selected papers and the immutable final snapshot.
"""
import copy
import hashlib
from pathlib import Path

from .paper import Paper
from .exports import export_bundle, pdf_filenames


class ExportFiles:
    def __init__(self, store, client, directory):
        self.store, self.client = store, client
        self.directory = Path(directory)

    @staticmethod
    def pdf_matches(path, result, ctx):
        if not path.is_file() or path.stat().st_size != result.get('bytes'):
            return False
        digest = hashlib.sha256()
        with path.open('rb') as source:
            while chunk := source.read(64 * 1024):
                ctx.check()
                digest.update(chunk)
        return digest.hexdigest() == result.get('sha256')

    def download(self, ctx, papers, *, already_processed=()):
        names = pdf_filenames(papers)
        targets = [(paper, candidates) for paper in papers if (candidates := paper.pdf_candidates)]
        saved = {r['paperId']:r for r in self.store.get_task(ctx.task['id'])['results']
                 if r.get('kind') == 'pdfDownload'}
        directory = self.pdf_dir(ctx.task['id'])
        if targets:
            directory.mkdir(parents=True, exist_ok=True)
        pending = sum(paper.paper_id not in already_processed for paper, _ in targets)
        ctx.plan(ctx.task['progress']['done'] + pending + 1, '项')
        results = []
        # Rebuild PDF warnings from this pass, retaining unrelated graph warnings.
        ctx.task['warnings'] = [w for w in ctx.task['warnings'] if w['kind'] != 'pdf']
        index = 0
        for paper, candidates in targets:
            ctx.check()
            if paper.paper_id in already_processed:
                results.append(saved[paper.paper_id])
                continue
            index += 1
            filename = names[paper.paper_id]
            path = directory / filename
            result = saved.get(paper.paper_id)
            ctx.status(f'正在下载 PDF（{index}/{pending}）· {paper.label or paper.paper_id}')
            if not (result and result.get('status') == 'downloaded' and result.get('filename') == filename
                    and any(c['url'] == result.get('url') for c in candidates)
                    and self.pdf_matches(path, result, ctx)):
                errors = []
                for candidate in candidates:
                    ctx.check()
                    try:
                        info = self.client.download_pdf(candidate['url'], path, ctx)
                    except ValueError as exc:
                        errors.append(str(exc))
                        continue
                    result = {'kind':'pdfDownload', 'paperId':paper.paper_id, 'filename':filename,
                              'status':'downloaded', **candidate, **info}
                    break
                else:
                    result = {'kind':'pdfDownload', 'paperId':paper.paper_id, 'filename':filename,
                              'status':'failed', 'message':'；'.join(dict.fromkeys(errors))}
                self.store.save_result(ctx.task['id'], '__pdf__' + paper.paper_id, result)
            results.append(result)
            if result['status'] == 'failed':
                destination = 'ZIP 中未包含该论文的 PDF' if ctx.task['kind'] == 'export' else '无法抽取该论文'
                ctx.warning(paper.paper_id, f'PDF 下载失败（{paper.label or paper.paper_id}），已尝试全部候选，'
                            f'{destination}：{result["message"]}', 'pdf')
            ctx.step()
        downloaded = sum(r['status'] == 'downloaded' for r in results)
        ctx.task.setdefault('stats', {})['pdf'] = {'available':len(targets), 'downloaded':downloaded,
                                                 'failed':len(targets)-downloaded}
        return results

    def package(self, ctx, frozen):
        selected = [Paper.from_dict(p) for p in frozen['papers']]
        ctx.task['snapshot'] = {'sha256':frozen['sha256'], 'finalizedAt':frozen['finalizedAt'],
                                'paperCount':len(selected), 'refreshMetadata':frozen['params']['refreshMetadata']}
        ctx.task['stats'] = copy.deepcopy(frozen['stats'])
        ctx.task['warnings'] = copy.deepcopy(frozen['warnings'])
        pdf_files = {}
        for result in frozen.get('pdfDownloads', []):
            ctx.check()
            if result['status'] != 'downloaded':
                continue
            path = self.pdf_dir(ctx.task['id']) / result['filename']
            if not self.pdf_matches(path, result, ctx):
                raise ValueError('已冻结的 PDF 文件缺失或损坏，请重新创建导出任务。')
            pdf_files[result['filename']] = path
        ctx.status('正在打包论文清单、引用关系与 papers/ 中的 PDF…')
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.path(ctx.task['id'])
        temporary = target.with_suffix('.part')
        report = frozen.get('extraction')
        _, edges = export_bundle(selected, frozen['params'], pdf_files, output=temporary, extraction=report)
        ctx.check()
        temporary.replace(target)
        ctx.task['stats'].update(papers=len(selected), edges=edges, warnings=len(ctx.task['warnings']),
                                 excludedAfterRefresh=len(frozen['inputPapers'])-len(selected))
        ctx.step()
        extra = f'冻结范围中，{len(frozen["inputPapers"])-len(selected)} 篇未入选。' if len(selected) < len(frozen['inputPapers']) else ''
        failed = frozen['stats'].get('pdf', {}).get('failed', 0)
        pdf_message = f'已下载 {len(pdf_files)} 份 PDF' + (f'，{failed} 篇下载失败，详见数据缺失说明' if failed else '')
        review = '已附系统文献回顾汇总 JSON。' if report else ''
        ctx.status(f'已准备 {len(selected)} 篇论文、{edges} 条引用关系，{pdf_message}，已保存导出快照。'+review+extra)

    def pdf_dir(self, task_id):
        return self.path(task_id).with_suffix('.papers')

    def path(self, task_id):
        if not isinstance(task_id, str) or len(task_id) != 32 or any(c not in '0123456789abcdef' for c in task_id):
            raise ValueError('无效的任务 ID。')
        return self.directory / (task_id + '.zip')
