const $ = id => document.getElementById(id);
const state = {
  seed: null, search: [], searchNext: null, query: '', tab: 'references',
  references: [], citations: [], next: {references: 0, citations: 0},
  results: [], job: null, resultQuery: '', resultModel: '', resultContext: null, resultEffort:'default', resultConcurrency:1,
  resultStatus:'', resultError:'',
  searching: false, loading: false, stop: false, version: 0,
  batch: null, browse: 'source', sourceId: '', batchBusy: false, filterStarting: false, visible:100,
  exporting:false, exportController:null,
  relationWarnings:{},
};
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const unique = papers => [...new Map(papers.filter(p => p?.paperId).map(p => [p.paperId, p])).values()];
const statuses = {running:'正在加载', completed:'已完成', partial:'部分完成，存在未匹配或加载失败', paged:'首批加载完成', cancelled:'已停止', interrupted:'服务重启后中断', failed:'加载失败'};
const link = u => { try { const p = new URL(u); return ['https:', 'http:'].includes(p.protocol) ? esc(p.href) : '#'; } catch { return '#'; } };
async function api(path, body, options = {}) {
  const r = await fetch(path, {...(body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {}), ...options});
  const data = await r.json();
  if (!r.ok) throw Error(data.error || '请求失败');
  return data;
}
function notice(s) { $('notice').textContent = s; }
function selectedSource() { return state.batch?.sources.find(s => s.id === state.sourceId); }
function viewSources() {
  return state.batch ? (state.browse === 'merged' ? state.batch.sources : [selectedSource()].filter(Boolean)) : [];
}
function collection() {
  const sources = viewSources();
  const data = state.batch ? {seeds: unique(sources.map(s => s.paper)), references:unique(sources.flatMap(s => s.references)), citations:unique(sources.flatMap(s => s.citations))} :
    {seeds: state.seed ? [state.seed] : [], references:state.references, citations:state.citations};
  data.related = unique([...data.references, ...data.citations]);
  return data;
}
function scopePapers(scope = $('scope').value) {
  const data = collection();
  return unique(scope === 'seed' ? data.seeds : scope === 'all' ? [...data.seeds, ...data.references, ...data.citations] : data[scope] || []);
}
function currentContext() {
  return state.batch ? {batchId:state.batch.id, filename:state.batch.filename, browse:state.browse, sourceId:state.sourceId,
    label:state.browse === 'merged' ? '合并去重' : selectedSource()?.label || selectedSource()?.title || ''} : null;
}
function contextLabel(context) { return context ? `${context.filename} · ${context.browse === 'merged' ? '合并去重' : '原始论文：' + context.label}` : '单篇探索'; }
function settingsLabel(job) { return `thinking ${job.effort || 'default'} · 并行 ${job.concurrency || 1}`; }
function resultStats(results = state.results) {
  const matched = results.filter(r => !r.error && r.relevant === true).length;
  const unmatched = results.filter(r => !r.error && r.relevant === false).length;
  return {matched, unmatched, judged:matched + unmatched, failed:results.length - matched - unmatched};
}
function filterState(job) {
  const stats = resultStats(job.results || []);
  return job.status === 'completed' && stats.failed ? stats.judged ? 'partial' : 'failed' : job.status;
}
function taskSummary(job) {
  const stats = resultStats(job.results || []);
  const status = {running:'筛选中', completed:'已完成', partial:'部分失败', failed:'筛选失败', cancelled:'已取消', interrupted:'已中断'}[filterState(job)] || job.status;
  return `${status} · 有效判断 ${stats.judged}/${job.total ?? (job.results || []).length} 篇 · 相关 ${stats.matched} · 不相关 ${stats.unmatched} · 请求失败 ${stats.failed}`;
}
function viewResults() {
  if (!state.batch) return state.results;
  const ids = new Set(scopePapers('all').map(p => p.paperId));
  return state.results.filter(r => ids.has(r.paper.paperId));
}
function exportPapers(scope = $('export-scope').value) {
  return unique(scope === 'filtered' ? viewResults().filter(r => r.relevant === true).map(r => r.paper) : collection()[scope] || []);
}
function paperRows(papers) {
  const sources = [selectedSource(), ...(state.batch?.sources || [])].filter(Boolean);
  const rows = unique(papers).map(p => {
    const source = sources.find(s => s.paper?.paperId === p.paperId);
    const url = source?.url || p.url || p.openAccessPdf?.url ||
      (p.externalIds?.ArXiv ? 'https://arxiv.org/abs/' + p.externalIds.ArXiv :
        p.externalIds?.DOI ? 'https://doi.org/' + p.externalIds.DOI : 'https://www.semanticscholar.org/paper/' + p.paperId);
    return {id:p.paperId, label:source?.label || p.label || p.title || p.paperId, title:p.title || '', url};
  });
  const counts = new Map();
  for (const row of rows) counts.set(row.label, (counts.get(row.label) || 0) + 1);
  const reserved = new Set(rows.map(row => row.label)), used = new Set();
  for (const row of rows) {
    if (counts.get(row.label) > 1) {
      const base = `${row.label} [${row.id}]`;
      row.label = base;
      let suffix = 2;
      while (reserved.has(row.label) || used.has(row.label)) row.label = `${base} (${suffix++})`;
    }
    used.add(row.label);
  }
  return rows;
}
function rowsToCsv(rows) {
  return '\ufeff' + rows.map(row => row.map(cell => '"' + String(cell).replace(/"/g, '""') + '"').join(',')).join('\r\n') + '\r\n';
}
function csvText(papers) { return rowsToCsv([['简称', '论文标题', '论文链接'], ...paperRows(papers).map(p => [p.label, p.title, p.url])]); }
function graphSources() {
  const sources = state.batch ? state.batch.sources : state.seed ? [{paper:state.seed, references:state.references, citations:state.citations, next:state.next, unavailable:state.relationWarnings}] : [];
  return sources.filter(s => s.paper?.paperId).map(s => ({id:s.paper.paperId,
    references:s.references.map(p => p.paperId), citations:s.citations.map(p => p.paperId),
    next:s.next?.references, complete:s.next?.references === null && !s.unavailable?.references,
    unavailable:s.unavailable?.references || ''}));
}
function checkExport(signal) {
  if (signal?.aborted) throw Error('导出已取消。');
}
async function citationEdges(papers, sources, complete = true, signal, progress = () => {}, unavailable = () => {}) {
  const ids = new Set(papers.map(p => p.paperId)), edges = new Map(), known = new Map();
  const add = (source, target) => {
    if (source && target && source !== target && ids.has(source) && ids.has(target)) edges.set(JSON.stringify([source, target]), [source, target]);
  };
  for (const source of sources) {
    for (const target of source.references) add(source.id, target);
    for (const citing of source.citations) add(citing, source.id);
    const existing = known.get(source.id);
    if (!existing || source.complete || !existing.complete && Number.isInteger(source.next) && source.next > (existing.next || 0)) known.set(source.id, source);
  }
  if (complete && ids.size > 1) {
    let done = 0;
    for (const paper of papers) {
      checkExport(signal);
      const loaded = known.get(paper.paperId);
      if (loaded?.unavailable) {
        unavailable({paperId:paper.paperId, title:paper.title || '', reason:loaded.unavailable});
      } else if (!loaded?.complete) {
        let offset = Number.isInteger(loaded?.next) ? loaded.next : 0;
        do {
          checkExport(signal);
          progress(`正在补全引用图 ${done}/${papers.length} 篇 · ${paper.title || paper.paperId} · 偏移 ${offset}`);
          const page = await api('/api/reference-ids?' + new URLSearchParams({id:paper.paperId, offset}), undefined, {signal});
          checkExport(signal);
          if (!Array.isArray(page.data)) throw Error('引用图返回了无效数据。');
          for (const target of page.data) add(paper.paperId, target);
          if (page.unavailable) {
            unavailable({paperId:paper.paperId, title:paper.title || '', reason:page.warning || 'Semantic Scholar 未提供参考文献列表。'});
            break;
          }
          const next = page.next ?? null;
          if (next !== null && (!Number.isInteger(next) || next <= offset)) throw Error('引用图分页游标无效，请重试。');
          offset = next;
        } while (offset !== null);
      }
      done++;
      progress(`引用图已检查 ${done}/${papers.length} 篇 · ${edges.size} 条引用关系`);
    }
  }
  if (!complete) {
    for (const paper of papers) {
      const loaded = known.get(paper.paperId);
      if (loaded?.unavailable) unavailable({paperId:paper.paperId, title:paper.title || '', reason:loaded.unavailable});
    }
  }
  checkExport(signal);
  return [...edges.values()].sort((a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]));
}
function citationsCsv(edges, rows) {
  const labels = new Map(rows.map(p => [p.id, p.label]));
  return rowsToCsv([['source', 'target'], ...edges.map(([source, target]) => {
    if (!labels.has(source) || !labels.has(target)) throw Error('引用图包含论文清单之外的节点。');
    return [labels.get(source), labels.get(target)];
  })]);
}
let sourceIndex = new Map();
function indexSources() {
  sourceIndex = new Map();
  for (const s of viewSources()) {
    for (const [kind, papers] of [['原始论文', [s.paper].filter(Boolean)], ['参考文献', s.references], ['引用本文', s.citations]]) {
      for (const p of papers) {
        if (!sourceIndex.has(p.paperId)) sourceIndex.set(p.paperId, new Map());
        const entries = sourceIndex.get(p.paperId);
        if (!entries.has(s.id)) entries.set(s.id, {label:s.label || s.title, kinds:[]});
        entries.get(s.id).kinds.push(kind);
      }
    }
  }
}
function provenance(p) {
  const sources = [...(sourceIndex.get(p.paperId)?.values() || [])].map(s => `${esc(s.label)} · ${s.kinds.join(' / ')}`);
  if (sources.length > 4) return `<details class="provenance"><summary>来自 ${sources.length} 篇原始论文 · 查看引用方向</summary>${sources.join('；')}</details>`;
  return sources.length ? `<div class="provenance">来源：${sources.join('；')}</div>` : '';
}
function paper(p, action = '', verdict = null, showSource = false) {
  const authors = (p.authors || []).map(a => a.name).join(', ');
  return `<article class="paper"><div class="paper-head"><div><span class="tag">${esc(p.year || '年份未知')} · ${esc(p.venue || 'Paper')}</span><h3><a href="${link(p.url || 'https://www.semanticscholar.org/paper/' + p.paperId)}" target="_blank" rel="noopener noreferrer">${esc(p.title)} ↗</a></h3><div class="meta">${esc(authors)}<br>被引 ${esc(p.citationCount ?? '—')} · 参考文献 ${esc(p.referenceCount ?? '—')}${p.openAccessPdf?.url ? ` · <a href="${link(p.openAccessPdf.url)}" target="_blank" rel="noopener noreferrer">PDF ↗</a>` : ''}</div></div>${action}</div><details ${state.seed?.paperId === p.paperId ? 'open' : ''}><summary>Abstract · ${p.abstract ? '查看摘要' : '暂无摘要'}</summary><div class="abstract">${esc(p.abstract || 'Semantic Scholar 未提供该论文摘要。筛选只能依据标题，判断可能不充分。')}</div></details>${showSource ? provenance(p) : ''}${verdict ? `<div class="reason ${verdict.error ? 'error' : ''}">${verdict.relevant === true ? '✓ 相关' : verdict.relevant === false ? '○ 不相关' : '! 判断失败'} · ${esc(verdict.reason)}</div>` : ''}</article>`;
}
function renderBatch() {
  const batch = state.batch;
  $('batch-panel').hidden = !batch;
  if (!batch) return;
  const running = batch.status === 'running';
  const matched = batch.sources.filter(s => s.paper).length;
  const finished = batch.sources.filter(s => s.paper && Object.values(s.next).every(n => n === null) && !Object.keys(s.unavailable || {}).length).length;
  const current = batch.sources.find(s => s.id === batch.current);
  $('batch-title').textContent = batch.filename;
  $('batch-progress').textContent = `${statuses[batch.status] || batch.status} · 匹配 ${matched}/${batch.sources.length} 篇 · 两个方向均已加载全部 ${finished} 篇${current ? ' · 当前：' + (current.label || current.title) : ''}${batch.error ? ' · ' + batch.error : ''}`;
  $('batch-stop').hidden = !running;
  $('batch-stop').disabled = batch.cancel || state.batchBusy;
  const unfinished = batch.sources.some(s => s.paper && (s.next.references !== null || s.next.citations !== null) || s.match === 'pending' || s.match === 'error');
  $('batch-resume').hidden = running || !unfinished;
  $('batch-resume').disabled = state.batchBusy;
  $('batch-retry').hidden = running || matched === batch.sources.length;
  $('batch-retry').disabled = state.batchBusy;
  $('source-label').hidden = state.browse === 'merged';
  const options = batch.sources.map(s => `<option value="${esc(s.id)}">${s.id}. ${esc(s.label || s.title)}${s.paper ? '' : ' · ' + ({pending:'等待匹配', review:'待确认', not_found:'未找到', error:'匹配失败'}[s.match] || s.match)}</option>`).join('');
  if ($('source-select').innerHTML !== options) $('source-select').innerHTML = options;
  $('source-select').value = state.sourceId;
  document.querySelectorAll('[data-browse]').forEach(b => b.classList.toggle('selected', b.dataset.browse === state.browse));
  const source = selectedSource();
  if (state.browse === 'merged') {
    $('source-status').innerHTML = '<p>按 paperId 合并去重；每篇结果保留原始论文及引用方向。未匹配论文可切回逐篇模式检查。</p>';
  } else if (source) {
    const errors = Object.entries(source.errors).map(([kind, message]) => `${kind === 'references' ? '参考文献' : '引用本文'}：${message}`);
    const message = source.paper ? `CSV 第 ${source.row} 行 · ${source.title}${errors.length ? ' · ' + errors.join('；') : ''}` :
      ({pending:'等待自动匹配。', review:'未找到唯一的精确标题匹配，请确认下方候选论文。', not_found:'Semantic Scholar 未找到论文，可稍后重新匹配。', error:source.error}[source.match] || '');
    $('source-status').innerHTML = `<p>${esc(message)}${source.url ? ` · <a href="${link(source.url)}" target="_blank" rel="noopener noreferrer">原始链接 ↗</a>` : ''}</p>${!source.paper ? source.candidates.map(p => paper(p, `<button data-match="${esc(p.paperId)}" ${running || state.batchBusy ? 'disabled' : ''}>使用此匹配</button>`)).join('') : ''}${running && source.candidates.length ? '<small>停止批量加载或等待完成后即可选择候选。</small>' : ''}`;
  }
}
function render() {
  renderBatch();
  indexSources();
  const data = collection();
  if (state.batch) state.seed = state.browse === 'source' ? selectedSource()?.paper || null : null;
  $('seed-heading').textContent = state.batch && state.browse === 'merged' ? '清单中的原始论文' : '当前论文';
  $('seed-caption').textContent = state.batch && state.browse === 'merged' ? `${data.seeds.length} UNIQUE SEED PAPERS` : 'SEED PAPER';
  $('seed').innerHTML = state.batch && state.browse === 'merged' ? `<p>已匹配 ${data.seeds.length} 篇不同论文。使用“仅清单中的原始论文”可只筛选这些论文。</p>` : state.seed ? paper(state.seed) : '<p>请选择或确认原始论文。</p>';
  const scope = $('scope');
  if (scope.options) {
    scope.options[0].textContent = state.batch && state.browse === 'merged' ? '合并后的所有已加载论文（含原始论文）' : '当前原始论文及其已加载引用';
    scope.options[1].textContent = state.batch && state.browse === 'merged' ? '仅清单中的原始论文' : '仅当前论文';
  }
  $('filter-hint').textContent = `${state.batch ? (state.browse === 'merged' ? '筛选整个清单合并去重后的论文' : '仅筛选所选原始论文的结果') : '筛选当前论文的结果'}；当前范围 ${scopePapers().length} 篇，按 paperId 去重。仅含点击开始时已加载的数据，模型调用产生 API 费用。`;
  $('filter-context').textContent = state.resultQuery ? `当前判断：${contextLabel(state.resultContext)} · ${state.resultQuery} · ${settingsLabel({effort:state.resultEffort, concurrency:state.resultConcurrency})}` : '';
  $('export-hint').textContent = `当前${state.batch ? state.browse === 'merged' ? '合并视图' : '原始论文' : '论文'} · ${exportPapers().length} 篇；ZIP 包含 papers.csv 与 citations.csv。source 引用 target，节点对应“简称”列。`;
  for (const kind of ['related', 'references', 'citations']) $(kind + '-count').textContent = data[kind].length;
  const results = viewResults();
  const stats = resultStats(results), jobStats = resultStats();
  $('filtered-count').textContent = stats.matched;
  const filtered = state.tab === 'filtered';
  const showFailures = !stats.judged && stats.failed > 0;
  $('filter-status').hidden = !jobStats.failed && state.resultStatus !== 'failed';
  $('filter-status').textContent = `${jobStats.judged ? `本次任务有 ${jobStats.failed} 篇请求失败，已获得 ${jobStats.judged} 篇有效判断。` : '本次没有获得有效的 AI 判断，不能据此认定论文不相关。'}${state.resultError || state.results.find(r => r.error)?.reason || ''}${showFailures ? ' 当前视图已展示失败明细。' : ''}`;
  const rows = filtered ? results.filter(r => showFailures || !$('only-relevant').checked || r.relevant === true) : data[state.tab].map(p => ({paper:p}));
  const text = $('text-filter').value.toLowerCase();
  const visible = rows.filter(r => (r.paper.title || '').toLowerCase().includes(text));
  const emptyText = filtered ? stats.judged ? `当前视图暂无匹配项；有效判断 ${stats.judged} 篇，另有 ${stats.failed} 篇请求失败。` : '当前视图暂无有效筛选结果，请检查任务状态或等待判断完成。' : '暂无论文。加载引用列表，或运行筛选后查看结果。';
  $('papers').innerHTML = visible.slice(0, state.visible).map(r => paper(r.paper, '', filtered ? r : null, true)).join('') || `<div class="empty">${emptyText}</div>`;
  $('show-more').hidden = visible.length <= state.visible;
  $('show-more').textContent = `显示更多已加载结果（${Math.min(state.visible, visible.length)} / ${visible.length}）`;
  const batchRunning = state.batch?.status === 'running';
  const kinds = state.tab === 'related' ? ['references', 'citations'] : [state.tab];
  const next = state.batch ? viewSources().some(s => s.paper && kinds.some(k => s.next[k] !== null)) : state.seed && kinds.some(k => state.next[k] !== null);
  $('more').hidden = !!state.batch || filtered || state.tab === 'related' || !next;
  $('load-all').hidden = filtered || !next;
  $('more').disabled = state.loading;
  $('load-all').disabled = state.loading || batchRunning || state.batchBusy;
  $('load-all').textContent = state.batch ? '继续加载整个清单全部引用' : state.tab === 'related' ? '加载两个方向全部' : '加载该方向全部';
  $('coverage').textContent = filtered ? `当前视图有效判断 ${stats.judged} 篇 · 相关 ${stats.matched} · 不相关 ${stats.unmatched} · 请求失败 ${stats.failed}` : state.batch || state.tab === 'related' ? `当前视图已加载 ${data[state.tab].length} 篇（按 paperId 去重）` : `已加载 ${data[state.tab].length} / ${state.seed?.[state.tab === 'references' ? 'referenceCount' : 'citationCount'] ?? '未知'} 篇（无有效 paperId 的条目不展示）`;
  if (!state.batch && !filtered) {
    const warnings = state.tab === 'related' ? Object.values(state.relationWarnings) : [state.relationWarnings[state.tab]];
    const warning = warnings.filter(Boolean).join(' ');
    if (warning) $('coverage').textContent += ' · ' + warning;
  }
  document.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('selected', b.dataset.tab === state.tab));
}
function resetResults() {
  state.exportController?.abort();
  $('export-progress').textContent = '';
  state.relationWarnings = {};
  state.version++;
  state.visible = 100;
  state.job = null; state.results = []; state.resultQuery = ''; state.resultModel = ''; state.resultContext = null;
  state.resultEffort = 'default'; state.resultConcurrency = 1;
  state.resultStatus = ''; state.resultError = '';
  $('progress').textContent = ''; $('filter').disabled = false; $('cancel').hidden = true; $('text-filter').value = '';
}
async function search(more = false) {
  if (state.searching) return;
  const q = $('search').value.trim();
  if (!q) return;
  state.searching = true;
  const button = $('search-form').querySelector('button');
  button.disabled = true; notice('正在搜索 Semantic Scholar…');
  try {
    const data = await api('/api/search?' + new URLSearchParams({query:more ? state.query : q, offset:more ? state.searchNext : 0}));
    if (!more) { state.query = q; state.search = []; }
    state.search.push(...(data.data || [])); state.searchNext = data.next ?? null;
    $('search-section').hidden = false; $('empty').hidden = true; $('more-search').hidden = state.searchNext === null;
    $('search-results').innerHTML = state.search.map((p, i) => paper(p, `<button data-seed="${i}">探索引用 →</button>`)).join('') || '<p>未找到论文，请调整标题后重试。</p>';
    notice(`找到 ${data.total ?? state.search.length} 条结果，请选择目标论文。`);
  } catch (e) { notice(e.message); } finally { button.disabled = false; state.searching = false; }
}
$('search-form').onsubmit = e => { e.preventDefault(); search(); };
$('more-search').onclick = () => search(true);
$('search-results').onclick = async e => {
  const b = e.target.closest('[data-seed]');
  if (!b || state.loading || state.batchBusy || state.filterStarting) return;
  resetResults(); state.batch = null; state.seed = state.search[Number(b.dataset.seed)];
  state.references = []; state.citations = []; state.next = {references:0, citations:0}; state.tab = 'references';
  $('workspace').hidden = false; render();
  await load('references'); await load('citations');
  $('workspace').scrollIntoView({behavior:'smooth', block:'start'});
};
async function load(kind, all = false) {
  if (state.batch) return resumeBatch();
  if (kind === 'related') {
    await load('references', all);
    if (!state.stop) await load('citations', all);
    return;
  }
  if (state.loading || !state.seed || state.next[kind] === null) return;
  state.loading = true; state.stop = false;
  const version = state.version;
  $('stop-load').hidden = !all; render();
  try {
    do {
      notice(`正在加载${kind === 'references' ? '参考文献' : '引用本文'}…`);
      const data = await api('/api/relations?' + new URLSearchParams({id:state.seed.paperId, kind, offset:state.next[kind]}));
      if (state.version !== version) return;
      state[kind] = unique([...state[kind], ...data.data]); state.next[kind] = data.next ?? null;
      if (data.unavailable) state.relationWarnings[kind] = data.warning;
      else delete state.relationWarnings[kind];
      render();
    } while (all && !state.stop && state.next[kind] !== null);
    notice(state.relationWarnings[kind] || '引用列表已更新。可继续加载或输入条件进行筛选。');
  } catch (e) { notice(e.message); } finally { state.loading = false; $('stop-load').hidden = true; render(); }
}
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => { state.tab = b.dataset.tab; state.visible = 100; render(); });
document.querySelectorAll('[data-browse]').forEach(b => b.onclick = () => { state.browse = b.dataset.browse; state.visible = 100; render(); });
$('source-select').onchange = () => { state.sourceId = $('source-select').value; state.visible = 100; render(); };
$('scope').onchange = render;
$('export-scope').onchange = render;
$('more').onclick = () => load(state.tab);
$('load-all').onclick = () => load(state.tab, true);
$('stop-load').onclick = () => { state.stop = true; notice('将在当前页加载后停止。'); };
$('text-filter').oninput = () => { state.visible = 100; render(); }; $('only-relevant').onchange = render;
$('show-more').onclick = () => { state.visible += 100; render(); };

function decodeCSV(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder('utf-16be').decode(bytes);
  try { return new TextDecoder('utf-8', {fatal:true}).decode(bytes); }
  catch { return new TextDecoder('gb18030', {fatal:true}).decode(bytes); }
}
async function attachBatch(id, clear = true) {
  const batch = await api('/api/batches/' + id);
  if (clear) resetResults();
  state.batch = batch; state.browse = 'source'; state.sourceId = batch.sources[0]?.id || ''; state.tab = 'related';
  $('workspace').hidden = false; $('empty').hidden = true; $('search-section').hidden = true;
  render();
  if (batch.status === 'running') pollBatch(id, state.version);
}
$('batch-form').onsubmit = async e => {
  e.preventDefault();
  if (state.batchBusy || state.loading || state.filterStarting) return;
  const file = $('csv-file').files[0];
  if (!file) return notice('请选择 CSV 文件。');
  if (file.size > 5_000_000) return notice('CSV 文件最大 5 MB。');
  state.batchBusy = true; $('batch-import').disabled = true;
  try {
    notice('正在导入清单并启动批量探索…');
    const csv = decodeCSV(await file.arrayBuffer());
    const d = await api('/api/batches/import', {csv, filename:file.name, loadAll:$('batch-depth').value === 'all'});
    await attachBatch(d.id);
    notice('已启动批量加载。可以切换原始论文或合并视图查看进度。');
  } catch (e) { notice(e.message); } finally { state.batchBusy = false; $('batch-import').disabled = false; render(); }
};
async function pollBatch(id, version) {
  if (state.batch?.id !== id || state.version !== version) return;
  try {
    const batch = await api('/api/batches/' + id);
    if (state.batch?.id !== id || state.version !== version) return;
    state.batch = batch; render();
    if (batch.status === 'running') setTimeout(() => pollBatch(id, version), 1400);
    else notice(`批量探索${statuses[batch.status] || batch.status}，数据已保存到本地。`);
  } catch (e) {
    if (state.batch?.id !== id || state.version !== version) return;
    notice(e.message + '；正在重试读取批量任务进度。');
    setTimeout(() => pollBatch(id, version), 3000);
  }
}
async function resumeBatch(extra = {}, action = 'resume') {
  if (!state.batch || state.batchBusy || state.batch.status === 'running') return;
  state.batchBusy = true; render();
  const id = state.batch.id, version = state.version;
  try {
    await api(`/api/batches/${id}/${action}`, {loadAll:true, ...extra});
    if (state.batch?.id !== id || state.version !== version) return;
    state.batch = await api('/api/batches/' + id); render();
    if (state.batch.status === 'running') pollBatch(id, version);
    notice('批量加载已更新；已加载的引用将被保留。');
  } catch (e) { notice(e.message); } finally { state.batchBusy = false; render(); }
}
$('batch-resume').onclick = () => resumeBatch();
$('batch-retry').onclick = () => resumeBatch({retryUnmatched:true});
$('batch-stop').onclick = async () => {
  try {
    await api(`/api/batches/${state.batch.id}/cancel`, {});
    state.batch.cancel = true; render(); notice('已请求停止批量加载；当前请求结束后保留已取得的结果。');
  } catch (e) { notice(e.message); }
};
$('source-status').onclick = e => {
  const b = e.target.closest('[data-match]');
  if (b && !b.disabled) resumeBatch({sourceId:state.sourceId, paperId:b.dataset.match}, 'match');
};
$('batch-history').onclick = async () => {
  try {
    const batches = await api('/api/batches');
    $('batch-history-panel').hidden = false;
    $('batch-history-list').innerHTML = batches.map(b => `<article class="paper"><h3>${esc(b.filename)}</h3><p>${esc(new Date(b.created * 1000).toLocaleString())} · ${b.total} 篇 · ${esc(statuses[b.status] || b.status)}</p><button data-batch="${esc(b.id)}">打开清单</button></article>`).join('') || '<p>暂无导入清单。</p>';
  } catch (e) { notice(e.message); }
};
$('close-batches').onclick = () => { $('batch-history-panel').hidden = true; };
$('batch-history-list').onclick = async e => {
  const b = e.target.closest('[data-batch]');
  if (!b || state.loading || state.batchBusy || state.filterStarting) return;
  try { await attachBatch(b.dataset.batch); $('batch-history-panel').hidden = true; } catch (e) { notice(e.message); }
};

async function models() {
  try {
    notice('正在获取当前 API key 可用的模型…');
    const d = await api('/api/models'); $('models').innerHTML = d.models.map(m => `<option value="${esc(m)}">`).join('');
    notice('模型列表已更新。请选择支持 Responses API 和结构化输出的文本模型，也可手动输入模型 ID。');
  } catch (e) { notice(e.message); }
}
$('refresh-models').onclick = models;
$('filter').onclick = async () => {
  if ($('filter').disabled || state.filterStarting || state.batchBusy) return;
  const papers = scopePapers();
  if (!papers.length) return notice('当前范围没有可筛选论文，请先加载引用或确认匹配。');
  const context = currentContext(), version = state.version, query = $('query').value, model = $('model').value;
  const effort = $('effort').value || 'default', concurrency = Number($('concurrency').value || 1);
  if (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 16) return notice('并行数量必须是 1–16 的整数。');
  state.filterStarting = true; $('filter').disabled = true;
  try {
    const d = await api('/api/filter', {papers, query, model, effort, concurrency, seed:state.seed, scope:$('scope').value, context});
    if (state.version !== version) return;
    state.job = d.id; state.resultQuery = query; state.resultModel = model; state.resultContext = context; state.results = []; state.tab = 'filtered';
    state.resultEffort = effort; state.resultConcurrency = concurrency;
    state.resultStatus = 'running'; state.resultError = '';
    $('cancel').hidden = false; render(); poll(d.id);
  } catch (e) { $('filter').disabled = false; notice(e.message); } finally { state.filterStarting = false; }
};
async function poll(id) {
  if (state.job !== id) return;
  try {
    const j = await api('/api/jobs/' + id);
    if (state.job !== id) return;
    state.results = j.results;
    state.resultStatus = filterState(j); state.resultError = j.error || j.results.find(r => r.error)?.reason || '';
    $('progress').textContent = `${taskSummary(j)} · ${j.model} · ${settingsLabel(j)}`; render();
    if (j.status === 'running') setTimeout(() => poll(id), 1200);
    else {
      $('filter').disabled = false; $('cancel').hidden = true;
      notice(state.resultStatus === 'failed' ? `筛选失败，本次未得到完整有效结果。${state.resultError}` :
        state.resultStatus === 'partial' ? '筛选部分失败；已保留有效判断，请查看失败提示。' : '筛选任务已结束，结果已保存到本地。');
    }
  } catch (e) { if (state.job !== id) return; notice(e.message); $('filter').disabled = false; $('cancel').hidden = true; }
}
$('cancel').onclick = async () => {
  try { await api('/api/cancel/' + state.job, {}); notice('取消已请求；正在处理的论文结束后停止，不再领取新论文。'); } catch (e) { notice(e.message); }
};
$('export').onclick = async () => {
  if (state.exporting) return;
  const scope = $('export-scope').value, papers = exportPapers(scope);
  if (!papers.length) return notice('所选导出范围暂无论文。');
  const rows = paperRows(papers), sources = graphSources(), version = state.version;
  const complete = $('complete-graph').checked;
  const controller = new AbortController();
  state.exporting = true; state.exportController = controller;
  $('export').disabled = true; $('export-scope').disabled = true; $('complete-graph').disabled = true; $('cancel-export').hidden = false;
  $('export-progress').textContent = '正在整理引用图…';
  try {
    const warnings = [];
    const edges = await citationEdges(papers, sources, complete, controller.signal, text => { $('export-progress').textContent = text; }, warning => warnings.push(warning));
    checkExport(controller.signal);
    const labels = new Map(rows.map(p => [p.id, p.label]));
    const warningsCsv = warnings.length ? rowsToCsv([['paperId', '简称', '论文标题', '原因'], ...warnings.map(w => [w.paperId, labels.get(w.paperId), w.title, w.reason])]) : undefined;
    const r = await fetch('/api/export', {method:'POST', headers:{'Content-Type':'application/json'}, signal:controller.signal,
      body:JSON.stringify({papersCsv:rowsToCsv([['简称', '论文标题', '论文链接'], ...rows.map(p => [p.label, p.title, p.url])]), citationsCsv:citationsCsv(edges, rows), warningsCsv})});
    if (!r.ok) { const error = await r.json(); throw Error(error.error || '导出打包失败。'); }
    const blob = await r.blob();
    checkExport(controller.signal);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = `paper-atlas-${scope}.zip`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    $('export-progress').textContent = `已导出 ${papers.length} 篇论文、${edges.length} 条引用关系${complete ? '（已检查清单内论文的参考文献可用性）' : '（仅含已加载关系）'}。${warnings.length ? `有 ${warnings.length} 篇参考文献不可用，图可能缺边；详情见 citation_graph_warnings.csv。` : ''}`;
    notice(warnings.length ? '导出完成，但有参考文献数据未提供；缺失说明已随 ZIP 导出。' : '导出完成：papers.csv 和 citations.csv 已打包为 ZIP。');
  } catch (e) {
    if (state.version === version) {
      $('export-progress').textContent = controller.signal.aborted ? '导出已取消，未生成文件。' : `导出失败，未生成文件：${e.message} 可重试，或关闭补全后仅导出已有关系。`;
      notice($('export-progress').textContent);
    }
  } finally {
    state.exporting = false; state.exportController = null;
    $('export').disabled = false; $('export-scope').disabled = false; $('complete-graph').disabled = false; $('cancel-export').hidden = true;
  }
};
$('cancel-export').onclick = () => { state.exportController?.abort(); };
let history = [];
let historyVersion = 0;
function renderHistory() {
  $('history-list').innerHTML = history.map((j, i) => `<article class="paper"><h3>${esc(j.query)}</h3><p>${esc(new Date(j.created * 1000).toLocaleString())} · ${esc(j.model)}<br>${esc(taskSummary(j))}<br>${esc(contextLabel(j.context))} · ${esc(settingsLabel(j))}</p><div class="history-actions"><button data-run="${i}">查看 / 恢复跟踪</button><button class="secondary danger" data-delete-run="${esc(j.id)}">删除历史</button></div></article>`).join('') || '<p>暂无筛选历史。</p>';
}
$('history-side').onclick = () => $('history').click();
$('history').onclick = async () => {
  if (state.loading) return notice('请等待当前引用页加载完成后再查看历史。');
  const version = ++historyVersion;
  try {
    const runs = await api('/api/jobs');
    if (version !== historyVersion) return;
    history = runs; $('history-panel').hidden = false; renderHistory();
    $('history-panel').scrollIntoView({behavior:'smooth'});
  } catch (e) { notice(e.message); }
};
$('close-history').onclick = () => { $('history-panel').hidden = true; };
$('history-list').onclick = async e => {
  const remove = e.target.closest('[data-delete-run]');
  if (remove?.dataset.deleteRun) {
    if (remove.disabled) return;
    remove.disabled = true;
    const id = remove.dataset.deleteRun;
    try {
      const result = await api(`/api/jobs/${encodeURIComponent(id)}/delete`, {});
      historyVersion++;
      history = history.filter(j => j.id !== id);
      if (state.job === id) {
        state.job = null; state.results = []; state.resultQuery = ''; state.resultModel = ''; state.resultContext = null;
        state.resultEffort = 'default'; state.resultConcurrency = 1;
        state.resultStatus = ''; state.resultError = '';
        $('progress').textContent = ''; $('filter').disabled = false; $('cancel').hidden = true; render();
      }
      renderHistory();
      notice(result.cancelling ? '已删除历史并请求取消任务；正在处理的请求结束后即可开始新筛选。' : '已删除该筛选历史。');
    } catch (e) { remove.disabled = false; notice(e.message); }
    return;
  }
  const b = e.target.closest('[data-run]');
  if (!b || state.loading || state.batchBusy || state.filterStarting) return;
  const j = history[Number(b.dataset.run)];
  if (!j) return;
  try {
    if (j.context?.batchId) {
      await attachBatch(j.context.batchId);
      if (!history.some(run => run.id === j.id)) return;
      state.browse = j.context.browse; state.sourceId = j.context.sourceId;
    } else {
      resetResults(); state.batch = null; state.seed = j.seed || null; state.references = []; state.citations = [];
      state.next = {references:state.seed ? 0 : null, citations:state.seed ? 0 : null};
    }
    state.job = j.id; state.resultQuery = j.query; state.resultModel = j.model; state.resultContext = j.context || null;
    state.resultEffort = j.effort || 'default'; state.resultConcurrency = j.concurrency || 1;
    state.resultStatus = filterState(j); state.resultError = j.error || j.results.find(r => r.error)?.reason || '';
    state.results = j.results; state.tab = 'filtered'; $('empty').hidden = true; $('workspace').hidden = false;
    $('query').value = j.query; $('model').value = j.model; $('scope').value = j.scope || 'all';
    $('effort').value = state.resultEffort; $('concurrency').value = state.resultConcurrency;
    $('progress').textContent = `${taskSummary(j)} · ${settingsLabel(j)}`;
    if (j.status === 'running') { $('filter').disabled = true; $('cancel').hidden = false; poll(j.id); }
    render(); notice('已恢复本地筛选记录。'); $('workspace').scrollIntoView({behavior:'smooth'});
  } catch (e) { notice(e.message); }
};
api('/api/config').then(c => { $('config').textContent = `OpenAI ${c.openai ? '已配置' : '未配置'} · S2 ${c.semanticScholar ? '已配置' : '公共接口'}`; }).catch(e => notice(e.message));
