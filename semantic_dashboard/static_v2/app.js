const $ = id => document.getElementById(id);
const state = {workspace:null, tasks:[], active:null, starting:false, version:0, list:'passed', visible:100,
  pollTimer:null, autoDownload:null, editId:null, history:[], savingSettings:false, settingsEdited:false};
const statusNames = {running:'正在进行', cancelling:'正在取消', completed:'已完成', partial:'需要确认或存在失败', failed:'失败', cancelled:'已取消', interrupted:'已中断'};
const kindNames = {import:'导入论文', discover:'搜索引用', filter:'AI 筛选', export:'导出筛选结果'};
const fieldNames = {label:'简称', title:'标题', url:'链接', paperId:'paperId', abstract:'摘要', citationCount:'被引量', date:'论文日期'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function safeLink(value) { try { const url = new URL(value); return ['https:','http:'].includes(url.protocol) ? esc(url.href) : '#'; } catch { return '#'; } }
const busy = () => state.starting || !!state.active && ['running','cancelling'].includes(state.active.status);
const isAccepted = paper => paper.imported || !paper.assessment?.error && (paper.assessment?.reviewAccepted ?? paper.assessment?.relevant) === true;
function rate(paper) {
  if (paper.imported) return 1;
  const verdict = paper.assessment;
  if (verdict?.votes?.valid > 0) return verdict.votes.relevant / verdict.votes.valid;
  return typeof verdict?.relevant === 'boolean' && !verdict.error ? Number(verdict.relevant) : null;
}
const percent = value => value === null ? '—' : `${Number((100 * value).toFixed(1))}%`;
function lists() {
  const papers = Object.values(state.workspace?.papers || {});
  return {passed:papers.filter(isAccepted), rejected:papers.filter(p => !p.imported && p.assessment && !p.assessment.error && !isAccepted(p)),
    pending:papers.filter(p => !p.imported && !p.assessment), failed:papers.filter(p => !p.imported && p.assessment?.error), imported:papers.filter(p => p.imported)};
}
function filterCandidates() {
  const source = $('filter-source').value, kind = $('filter-direction').value || 'all';
  return Object.values(state.workspace?.papers || {}).filter(p => !p.imported && p.sources.some(s => (!source || s.paperId === source) && (kind === 'all' || s.kind === kind)));
}
function unresolved() { return (state.workspace?.imports || []).filter(row => !['resolved','ignored'].includes(row.status)); }
function notice(message) { $('notice').textContent = message; }
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const value = await response.json();
  if (!response.ok) throw Error(value.error || '请求失败。');
  return value;
}
function duration(value) {
  const seconds = Math.max(0, Math.ceil(value)), hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60);
  return hours ? `${hours}小时 ${minutes}分` : minutes ? `${minutes}分 ${seconds % 60}秒` : `${seconds}秒`;
}
function meterText(task, now = Date.now()/1000) {
  const p = task.progress, elapsed = Math.max(0, (p.finished || now)-p.started), done = p.done || 0, total = Math.max(done,p.total || 0);
  const running = ['running','cancelling'].includes(task.status), progress = total ? Math.min(running ? 99.9 : 100, 100 * done/total) : task.status==='completed' ? 100 : 0;
  const workDone = done-(p.phaseInitialDone || 0), phaseElapsed = Math.max(0,now-(p.phaseStarted || p.started));
  const eta = !running ? statusNames[task.status] : task.status === 'cancelling' ? '等待已发出的请求结束…' : p.retryUntil > now ?
    `限流等待 ${duration(p.retryUntil-now)}，随后重估` : workDone > 0 && total > done ? `预计剩余 ${duration(phaseElapsed/workDone*(total-done))}` : done && done >= total ? '正在收尾…' : '预计剩余：正在估算…';
  const phase = p.phase ? `阶段 ${p.phaseIndex}/${p.phaseCount} · ${p.phase} · ` : '';
  return {text:`${phase}${done}/${total} ${p.unit || '篇'} · ${Number(progress.toFixed(1))}% · 已用 ${duration(elapsed)} · ${eta}`, value:progress, max:100};
}
function metadataReport(task) {
  const s = task.stats?.metadata;
  if (!s) return '';
  const pending = s.candidates-s.checked;
  return `<section class="metadata-report" aria-label="元数据补查结果"><strong>元数据补查${task.status==='completed'?'结果':'当前结果'}</strong><p>发现 ${esc(s.discovered)} 篇新论文 · 信息已完整、无需补查 ${esc(s.skippedComplete)} 篇 · 需补查 ${esc(s.candidates)} 篇</p><p>已补查 ${esc(s.checked)} 篇：<b>${esc(s.improved)} 篇获得新数据</b> · ${esc(s.unchanged)} 篇未获得新数据${pending?` · 尚待补查 ${esc(pending)} 篇`:''}</p><p>补齐字段：${Object.entries(s.filledByField).map(([key,count])=>`${esc(fieldNames[key] || key)} ${esc(count)} 篇`).join(' · ')}<br>本轮补查记录中，仍有 ${esc(s.remainingMissing)} 篇新论文存在缺失。</p><small>只统计从缺失变为有值的字段；同篇补齐多个字段只计为一篇获得新数据。已有值的更新不计入，缺失信息仍会明确标注。</small></section>`;
}
function graphReport(task) {
  const s=task.stats?.graph;
  if(!s) return '';
  return `<section class="metadata-report" aria-label="引用图补查结果"><strong>引用图补查${task.status==='completed'?'结果':'当前结果'} · ${s.strict?'严格分页补全':'默认批量模式'}</strong><p>分页补查请求 <b>${esc(s.requests)} 次</b> · 累计耗时 ${esc(Number(s.elapsedSeconds.toFixed(2)))} 秒</p><p>获得新边的论文 <b>${esc(s.papersWithNewEdges)} 篇</b> · 新增清单内引用边 <b>${esc(s.newInternalEdges)} 条</b></p><p>${s.strict?`已检查 ${esc(s.checkedPapers)} 篇需要分页验证的论文`:`跳过自动分页 ${esc(s.skippedDirections)} 个引用方向；缺失或完整性不确定的列表详见下方说明。`}</p><small>新增边以全部批量结果合并后的图为基准，两端均须在导出名单中，边全局去重。一篇补查返回至少一条此前没有的清单内边即计一篇；同一条边可由多篇补查发现。请求数包含重试、不含缓存命中；耗时包含分页期间的限速与重试等待。</small></section>`;
}
function taskFor(kind) { return state.tasks.find(task => task.kind === kind); }
function renderTasks() {
  for (const kind of Object.keys(kindNames)) {
    const task = taskFor(kind), box = $(kind+'-task');
    box.hidden = !task;
    if (!task) continue;
    box.className = 'task' + (task.status === 'failed' ? ' error' : '');
    const running = ['running','cancelling'].includes(task.status);
    box.innerHTML = `<div class="task-title"><strong>${esc(statusNames[task.status] || task.status)}</strong><small>${esc(kindNames[kind])}</small></div><div class="task-message">${esc(task.message || task.error)}</div><progress id="${kind}-bar" max="100" value="0" aria-label="${kindNames[kind]}进度"></progress><div id="${kind}-meter" class="meter-stats"></div>${task.error ? `<div class="warning">${esc(task.error)}</div>` : ''}<div class="task-actions">${running ? `<button class="secondary" data-cancel-task="${esc(task.id)}" ${task.status==='cancelling'?'disabled':''}>取消任务</button>` : ['failed','cancelled','interrupted','partial'].includes(task.status) ? `<button class="secondary" data-resume-task="${esc(task.id)}" ${busy()?'disabled':''}>继续 / 重试未完成部分</button>` : ''}</div>${kind==='discover'?metadataReport(task):kind==='export'?graphReport(task):''}${task.warnings?.length ? `<details><summary>数据缺失说明（${task.warnings.length} 条，图可能缺边）</summary><ul>${task.warnings.slice(0,100).map(w => `<li>${esc(w.paperId)} · ${esc(w.message)}</li>`).join('')}</ul>${task.warnings.length>100?'<small>这里只展示前 100 条，完整记录保存在本地任务中。</small>':''}</details>`:''}`;
  }
  paintMeters();
}
function paintMeters() {
  for (const kind of Object.keys(kindNames)) {
    const task = taskFor(kind);
    if (!task) continue;
    const meter = meterText(task);
    $(kind+'-bar').value = meter.value;
    $(kind+'-meter').textContent = meter.text;
  }
}
function tick() { paintMeters(); setTimeout(tick,1000); }
setTimeout(tick,1000);
function replaceTask(task) {
  state.tasks = [task,...state.tasks.filter(old => old.id !== task.id)].sort((a,b)=>b.created-a.created);
  state.active = ['running','cancelling'].includes(task.status) ? task : state.active?.id === task.id ? null : state.active;
}
function renderImports() {
  const pending = unresolved();
  $('pending-imports').innerHTML = pending.map(row => `<article class="pending-row"><strong>${esc(row.input.title)}</strong><p>${esc(row.error || '等待补齐论文信息。')}</p>${row.candidates.map(p => `<div class="candidate"><span>${esc(p.title)}<br><small>${esc(p.date || '日期未提供')} · 被引 ${esc(p.citationCount ?? '—')} · ${esc(p.paperId)}</small></span><button class="secondary" data-match-row="${esc(row.id)}" data-paper-id="${esc(p.paperId)}" ${busy()?'disabled':''}>确认此论文</button></div>`).join('')}<form data-fix-row="${esc(row.id)}"><input name="title" aria-label="待匹配论文标题" value="${esc(row.input.title)}" required><input name="paperId" aria-label="待匹配论文 paperId" placeholder="补充 paperId（可选）" value="${esc(row.input.paperId || '')}"><button class="secondary" ${busy()?'disabled':''}>保存并重新匹配</button><button type="button" class="secondary danger" data-ignore-row="${esc(row.id)}" ${busy()?'disabled':''}>移除此待匹配行</button></form></article>`).join('');
  const imported = lists().imported;
  $('import-list').innerHTML = imported.length ? `<details class="import-summary"><summary>已导入 ${imported.length} 篇不同论文，均默认通过 · 查看清单</summary><ul>${imported.map(p => `<li><a href="${safeLink(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.label)}</a> · ${esc(p.paperId)}${p.metadataMissing.length ? `<span class="warning"> · 缺少 ${p.metadataMissing.map(k=>esc(fieldNames[k])).join('、')}</span>`:''} <button class="secondary" data-edit="${esc(p.paperId)}">补充信息</button></li>`).join('')}</ul></details>` : '<div class="meta">还没有导入论文。</div>';
}
function renderCoverage() {
  const workspace = state.workspace;
  $('coverage').innerHTML = (workspace?.importedIds || []).map(id => {
    const paper = workspace.papers[id];
    const directions = ['references','citations'].map(kind => `${kind==='references'?'参考文献':'引用本文'} ${paper[kind]===null?'未搜索':paper.coverage[kind]?.status==='unavailable'?'数据未提供':paper[kind].length+' 篇'}${paper.coverage[kind]?.status && paper.coverage[kind].status!=='complete'?'（存在缺失）':''}`);
    return `<div class="coverage-row"><span>${esc(paper.label)}</span><small>${directions.map(esc).join(' · ')}</small></div>`;
  }).join('');
}
function paperCard(paper) {
  const verdict = paper.assessment, score = rate(paper);
  let explanation = '';
  if (paper.imported) explanation = '<div class="verdict">用户导入 · 默认通过 · 相关率 100% · 无需调用 AI</div>';
  else if (verdict) {
    const votes = verdict.votes || {relevant:Number(verdict.relevant),valid:1,failed:0};
    const review = typeof verdict.reviewAccepted === 'boolean' ? `人工复核${verdict.reviewAccepted?'通过':'不通过'} · ` : '';
    explanation = `<div class="verdict ${verdict.error?'failed':''}">${review}${verdict.error?'判断失败':verdict.relevant?'AI 判为相关':'AI 判为不相关'} · 相关率 ${percent(score)}${votes.valid?`（${votes.relevant}/${votes.valid} 次有效判定）`:''}${votes.failed?` · ${votes.failed} 次请求失败`:''}<br>${esc(verdict.reason)}</div>`;
  }
  const sourceLabels = (paper.sources || []).map(s => `${state.workspace.papers[s.paperId]?.label || s.paperId} · ${s.kind==='references'?'参考文献':'引用本文'}`);
  return `<article class="paper"><div class="paper-top"><div><span class="tag ${!paper.imported&&!verdict?'pending':''}">${paper.imported?'用户导入 · 默认通过':verdict?isAccepted(paper)?'筛选通过':verdict.error?'判断失败':'不通过':'引用发现 · 待筛选'}</span><h3><a href="${safeLink(paper.url)}" target="_blank" rel="noopener noreferrer">${esc(paper.title || '题名未提供')} ↗</a></h3><div class="paper-id">${esc(paper.paperId)}</div><div class="meta">被引 ${esc(paper.citationCount ?? '—')} · 论文日期 ${esc(paper.date || '未提供')}${paper.label!==paper.title?' · 简称 '+esc(paper.label):''}</div>${paper.metadataMissing.length?`<div class="warning">数据源未提供：${paper.metadataMissing.map(k=>esc(fieldNames[k])).join('、')}</div>`:''}</div><div class="paper-actions"><button class="secondary" data-edit="${esc(paper.paperId)}" ${busy()?'disabled':''}>补充信息</button>${!paper.imported&&verdict&&!verdict.error?`<button class="secondary" data-review="${esc(paper.paperId)}" ${busy()?'disabled':''}>移到${isAccepted(paper)?'不通过':'通过'}</button>`:''}</div></div><details><summary>Abstract · ${paper.abstract?'查看摘要':'未提供'}</summary><div class="abstract">${esc(paper.abstract || 'Semantic Scholar 未提供摘要。可手动补充；AI 仅能基于已有标题谨慎判断。')}</div></details>${explanation}${sourceLabels.length?`<details class="provenance"><summary>来自 ${new Set(paper.sources.map(s=>s.paperId)).size} 篇导入论文</summary>${sourceLabels.map(esc).join('；')}</details>`:''}</article>`;
}
function renderLibrary() {
  const groups = lists();
  for (const name of ['passed','rejected','pending','failed','imported']) $('tab-'+name).textContent = groups[name].length;
  document.querySelectorAll('[data-list]').forEach(node => { node.classList.toggle('selected',node.dataset.list===state.list); node.setAttribute('aria-pressed',String(node.dataset.list===state.list)); });
  const query = $('title-search').value.trim().toLowerCase();
  const selected = groups[state.list].filter(p => (p.title || '').toLowerCase().includes(query));
  $('library-info').textContent = `当前列表 ${selected.length} 篇 · 显示 ${Math.min(state.visible,selected.length)} 篇；查找和显示数量不影响 AI 范围或导出名单。`;
  $('papers').innerHTML = selected.slice(0,state.visible).map(paperCard).join('') || '<div class="empty">当前列表暂无论文。</div>';
  $('show-more').hidden = selected.length <= state.visible;
}
function render() {
  const groups = lists(), ready = !!state.workspace?.importedIds.length && !unresolved().length;
  $('imported-count').textContent = groups.imported.length;
  $('discovered-count').textContent = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported).length;
  $('passed-count').textContent = groups.passed.length;
  $('export-count').textContent = `${groups.passed.length} 篇论文（含用户导入）`;
  for (const id of ['import-single','import-csv']) $(id).disabled = busy() || !state.workspace;
  $('discover').disabled = busy() || !ready;
  $('export').disabled = busy() || !ready;
  $('strict-pagination').disabled = busy();
  $('clear-cache').disabled = busy();
  const oldSource = $('filter-source').value;
  $('filter-source').innerHTML = '<option value="">全部导入论文</option>' + groups.imported.map(p => `<option value="${esc(p.paperId)}">${esc(p.label)}</option>`).join('');
  $('filter-source').value = groups.imported.some(p=>p.paperId===oldSource) ? oldSource : '';
  $('filter').disabled = busy() || !ready || !filterCandidates().length;
  renderImports(); renderCoverage(); renderLibrary(); renderTasks();
  const exported = taskFor('export');
  $('download-export').hidden = exported?.status !== 'completed';
  if (exported?.status === 'completed') $('download-export').href = '/api/exports/'+encodeURIComponent(exported.id);
}
async function refreshWorkspace(version = state.version) {
  const id = state.workspace?.id;
  if (!id) return;
  const workspace = await api('/api/workspaces/'+encodeURIComponent(id));
  if (version !== state.version || state.workspace?.id !== id) return;
  state.workspace = workspace; render();
}
async function loadWorkspaces() {
  const workspaces = await api('/api/workspaces');
  $('workspace-select').innerHTML = workspaces.map(w => `<option value="${esc(w.id)}">${esc(w.name)} · ${w.imported} 篇导入</option>`).join('');
  if (state.workspace) $('workspace-select').value = state.workspace.id;
  return workspaces;
}
async function openWorkspace(id) {
  const version = ++state.version;
  if (state.pollTimer) clearTimeout(state.pollTimer);
  const [workspace,tasks] = await Promise.all([api('/api/workspaces/'+encodeURIComponent(id)),api('/api/tasks?workspaceId='+encodeURIComponent(id))]);
  if (version !== state.version) return;
  state.workspace=workspace; state.tasks=tasks; state.active=tasks.find(t=>['running','cancelling'].includes(t.status)) || null;
  state.starting=false; state.autoDownload=null; state.visible=100; state.list='passed';
  $('strict-pagination').checked=!!tasks.find(t=>t.kind==='export')?.params?.strictPagination;
  $('workspace-select').value=id; $('history-panel').hidden=true;
  try { localStorage.setItem('paper-atlas-v2-workspace',id); } catch {}
  render();
  if (state.active) monitor(state.active.id,version);
}
async function monitor(id, version=state.version, previousDone=-1) {
  if (version !== state.version) return;
  try {
    const task = await api('/api/tasks/'+encodeURIComponent(id));
    if (version !== state.version) return;
    replaceTask(task); renderTasks();
    const running=['running','cancelling'].includes(task.status);
    if (task.progress.done !== previousDone || !running) await refreshWorkspace(version);
    if (version !== state.version) return;
    if (running) state.pollTimer=setTimeout(()=>monitor(id,version,task.progress.done),1200);
    else {
      render(); await loadWorkspaces();
      notice(`${kindNames[task.kind]}${statusNames[task.status]}${task.error?'：'+task.error:task.warnings.length?'；存在数据缺失，请查看说明。':'。'}`);
      if (task.kind==='export' && task.status==='completed' && state.autoDownload===id) {
        state.autoDownload=null;
        const anchor=document.createElement('a'); anchor.href='/api/exports/'+encodeURIComponent(id); anchor.download='paper-atlas-v2.zip'; anchor.click();
      }
    }
  } catch(error) {
    if(version!==state.version) return;
    notice('读取进度失败：'+error.message+'；稍后重试。');
    state.pollTimer=setTimeout(()=>monitor(id,version,previousDone),3000);
  }
}
async function runAction(kind, body={}) {
  if (busy() || !state.workspace) return;
  const version=state.version, id=state.workspace.id;
  state.starting=true; render();
  try {
    const task=await api(`/api/workspaces/${encodeURIComponent(id)}/${kind}`,body);
    if(version!==state.version) return;
    replaceTask(task); if(kind==='export') state.autoDownload=task.id;
    await refreshWorkspace(version); monitor(task.id,version);
  } catch(error) { if(version===state.version) notice(error.message); }
  finally { if(version===state.version) {state.starting=false;render();} }
}
function decodeCSV(buffer) {
  const bytes=new Uint8Array(buffer);
  if(bytes[0]===0xff&&bytes[1]===0xfe) return new TextDecoder('utf-16le').decode(bytes);
  if(bytes[0]===0xfe&&bytes[1]===0xff) return new TextDecoder('utf-16be').decode(bytes);
  try{return new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{return new TextDecoder('gb18030',{fatal:true}).decode(bytes);}
}
$('single-form').onsubmit=async event=>{
  event.preventDefault();
  const paper={title:$('paper-title').value};
  for(const [key,id] of Object.entries({label:'paper-label',paperId:'paper-id',url:'paper-url',abstract:'paper-abstract',citationCount:'paper-citation',date:'paper-date'})) if($(id).value!=='') paper[key]=$(id).value;
  await runAction('import',{papers:[paper]});
};
$('csv-form').onsubmit=async event=>{
  event.preventDefault(); const file=$('csv-file').files[0];
  if(!file) return notice('请选择 CSV 文件。');
  if(file.size>5_000_000) return notice('CSV 文件最大 5 MB。');
  try{await runAction('import',{csv:decodeCSV(await file.arrayBuffer())});}catch(error){notice(error.message);}
};
$('discover').onclick=()=>runAction('discover');
$('filter-form').onsubmit=event=>{
  event.preventDefault();
  const concurrency=Number($('concurrency').value),judgmentsPerPaper=Number($('judgments').value);
  if(!Number.isInteger(concurrency)||concurrency<1||concurrency>16||!Number.isInteger(judgmentsPerPaper)||judgmentsPerPaper<1||judgmentsPerPaper>16) return notice('并行论文数和每篇判定次数必须是 1–16 的整数。');
  return runAction('filter',{query:$('filter-query').value,model:$('model').value,effort:$('effort').value||'default',concurrency,judgmentsPerPaper,
    sourceId:$('filter-source').value,direction:$('filter-direction').value||'all'});
};
$('export').onclick=()=>runAction('export',{strictPagination:$('strict-pagination').checked});
$('filter-source').onchange=render;
$('filter-direction').onchange=render;
$('result-tabs').onclick=event=>{const button=event.target.closest('[data-list]');if(button){state.list=button.dataset.list;state.visible=100;renderLibrary();}};
$('title-search').oninput=()=>{state.visible=100;renderLibrary();};
$('show-more').onclick=()=>{state.visible+=100;renderLibrary();};
$('workspace-select').onchange=async()=>{try{await openWorkspace($('workspace-select').value);}catch(error){notice(error.message);}};
$('new-workspace').onclick=async()=>{
  try {const workspace=await api('/api/workspaces',{name:$('workspace-name').value||'论文工作区'});await loadWorkspaces();await openWorkspace(workspace.id);notice('已创建新的工作区。');}catch(error){notice(error.message);}
};
async function models(){try{const result=await api('/api/models');$('models').innerHTML=result.models.map(model=>`<option value="${esc(model)}">`).join('');notice('可用模型已更新。');}catch(error){notice(error.message);}}
$('refresh-models').onclick=models;
$('s2-interval').oninput=()=>{state.settingsEdited=true;};
$('settings-form').onsubmit=async event=>{
  event.preventDefault();if(state.savingSettings)return;
  const interval=Number($('s2-interval').value);
  if(!Number.isFinite(interval)||interval<1)return notice('等待时间必须是至少 1 秒的有限数值。');
  state.savingSettings=true;state.settingsEdited=true;$('save-settings').disabled=true;
  try{const result=await api('/api/settings',{semanticScholarInterval:interval});$('s2-interval').value=String(result.semanticScholarInterval);$('settings-status').textContent=`已保存：每次请求结束后等待 ${result.semanticScholarInterval} 秒，刷新和重启后保留。`;}catch(error){$('settings-status').textContent='保存失败：'+error.message;}finally{state.savingSettings=false;$('save-settings').disabled=false;}
};
$('clear-cache').onclick=async()=>{if(busy())return;try{const result=await api('/api/cache/clear',{});$('settings-status').textContent=`已清除 ${result.cleared} 条 v2 查询缓存，工作区和筛选历史保留。下次搜索引用或导出会重新查询。`;}catch(error){notice(error.message);}};
async function showHistory(){
  if(!state.workspace)return;
  state.history=await api('/api/tasks?workspaceId='+encodeURIComponent(state.workspace.id)+'&kind=filter');
  $('history-panel').hidden=false;
  $('history-list').innerHTML=state.history.slice(0,30).map(task=>`<article class="paper"><h3>${esc(task.params.query)}</h3><div class="meta">${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.params.model)} · ${esc(statusNames[task.status])}<br>thinking ${esc(task.params.effort||'default')} · 并行 ${task.params.concurrency||1} 篇 · 每篇 ${task.params.judgmentsPerPaper||1} 次${task.stats?`<br>完成 ${task.stats.finished}/${task.stats.total} 篇 · 通过 ${task.stats.passed} · 失败 ${task.stats.failed}`:''}</div><div class="task-actions"><button class="secondary" data-restore-task="${esc(task.id)}" ${busy()||['running','cancelling'].includes(task.status)?'disabled':''}>恢复此筛选结果</button>${['failed','cancelled','interrupted','partial'].includes(task.status)?`<button class="secondary" data-resume-task="${esc(task.id)}" ${busy()?'disabled':''}>继续 / 重试</button>`:''}<button class="secondary danger" data-delete-task="${esc(task.id)}">删除历史</button></div></article>`).join('')||'<p>暂无筛选历史。</p>';
  $('history-panel').scrollIntoView({behavior:'smooth'});
}
$('open-history').onclick=()=>showHistory().catch(error=>notice(error.message));
$('close-history').onclick=()=>{$('history-panel').hidden=true;};
function openMetadata(paperId){
  const paper=state.workspace?.papers[paperId];if(!paper||busy())return;
  state.editId=paperId;$('metadata-paper-id').textContent=paperId;
  for(const [id,key] of Object.entries({'edit-label':'label','edit-title':'title','edit-url':'url','edit-abstract':'abstract','edit-citation':'citationCount','edit-date':'date'})) $(id).value=paper[key]??'';
  $('metadata-dialog').showModal();
}
$('close-metadata').onclick=()=>{$('metadata-dialog').close();};
$('metadata-form').onsubmit=async event=>{
  event.preventDefault();const values={};
  for(const [id,key] of Object.entries({'edit-label':'label','edit-title':'title','edit-url':'url','edit-abstract':'abstract','edit-citation':'citationCount','edit-date':'date'}))values[key]=$(id).value;
  try{await api(`/api/workspaces/${encodeURIComponent(state.workspace.id)}/metadata`,{paperId:state.editId,values});$('metadata-dialog').close();await refreshWorkspace();notice('论文信息已保存。');}catch(error){notice(error.message);}
};
document.addEventListener('submit',async event=>{
  const form=event.target.closest('[data-fix-row]');if(!form)return;event.preventDefault();
  const row=state.workspace.imports.find(r=>r.id===form.dataset.fixRow);if(!row)return;
  const data=new FormData(form),replacement={...row.input,title:data.get('title'),paperId:data.get('paperId')};
  try{await api(`/api/workspaces/${encodeURIComponent(state.workspace.id)}/resolve`,{rowId:row.id,replacement});await refreshWorkspace();await runAction('import',{rowIds:[row.id]});}catch(error){notice(error.message);}
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('button');if(!button||button.disabled)return;
  const d=button.dataset;
  try{
    if(d.edit){openMetadata(d.edit);return;}
    if(d.review){const paper=state.workspace.papers[d.review];await api(`/api/workspaces/${encodeURIComponent(state.workspace.id)}/review`,{paperId:d.review,accepted:!isAccepted(paper)});await refreshWorkspace();notice('通过名单已更新，AI 原始相关率保留。');}
    if(d.matchRow||d.ignoreRow){await api(`/api/workspaces/${encodeURIComponent(state.workspace.id)}/resolve`,{rowId:d.matchRow||d.ignoreRow,paperId:d.paperId,ignore:!!d.ignoreRow});await refreshWorkspace();notice('导入匹配已更新。');}
    if(d.cancelTask){await api('/api/tasks/'+encodeURIComponent(d.cancelTask)+'/cancel',{});notice('已请求取消，已完成的数据会保留。');}
    if(d.resumeTask){if(busy())return;const task=await api('/api/tasks/'+encodeURIComponent(d.resumeTask)+'/resume',{});replaceTask(task);if(task.kind==='export')state.autoDownload=task.id;render();monitor(task.id);}
    if(d.restoreTask){state.workspace=await api('/api/tasks/'+encodeURIComponent(d.restoreTask)+'/restore',{});const task=state.history.find(t=>t.id===d.restoreTask);if(task){$('filter-query').value=task.params.query;$('model').value=task.params.model;$('effort').value=task.params.effort||'default';$('concurrency').value=task.params.concurrency||1;$('judgments').value=task.params.judgmentsPerPaper||1;}$('history-panel').hidden=true;state.list='passed';render();notice('已恢复筛选结果。');}
    if(d.deleteTask){
      await api('/api/tasks/'+encodeURIComponent(d.deleteTask)+'/delete',{});
      if(state.active?.id===d.deleteTask){if(state.pollTimer)clearTimeout(state.pollTimer);state.active=null;state.starting=false;}
      state.tasks=state.tasks.filter(task=>task.id!==d.deleteTask);
      await refreshWorkspace();await showHistory();notice('筛选历史及其当前判断已删除。论文保留，用户导入论文仍默认通过。');
    }
  }catch(error){notice(error.message);}
});
async function initialize(){
  try{
    const [config,workspaces]=await Promise.all([api('/api/config'),loadWorkspaces()]);
    $('config').textContent=`OpenAI ${config.openai?'已配置':'未配置'} · Semantic Scholar ${config.semanticScholar?'已配置':'公共接口'}`;
    if(!state.settingsEdited)$('s2-interval').value=String(config.semanticScholarInterval??1.1);
    let selected;try{selected=localStorage.getItem('paper-atlas-v2-workspace');}catch{}
    if(!workspaces.length){const workspace=await api('/api/workspaces',{name:'论文工作区'});await loadWorkspaces();await openWorkspace(workspace.id);}
    else await openWorkspace(workspaces.some(w=>w.id===selected)?selected:workspaces[0].id);
  }catch(error){notice('无法读取工作台：'+error.message);}
}
initialize();
