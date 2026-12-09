const $ = id => document.getElementById(id);
const state = {workspace:null, tasks:[], active:null, starting:false, version:0, list:'scored', visible:100,
  pollTimer:null, autoDownload:null, editId:null, history:[], savingSettings:false, settingsEdited:false,
  module:'import', discoveryVisible:100, deletingWorkspace:false, deleteWorkspaceId:null, workspaceRequest:false,
  prefilterList:'included', prefilterVisible:100, savingPrefilter:false, prefilterError:'', prefilterGroupIds:[], nextPrefilterGroupId:0,
  savingScope:false, scopeError:'', prefilterVenues:[], prefilterVenueCollection:null, prefilterVenueSelections:{},
  inspection:null, inspectionLoading:null, inspectionError:'', graphView:null,
  extractInspectionId:'', codexStatus:null, checkingCodex:false};
const statusNames = {running:'正在进行', cancelling:'正在取消', completed:'已完成', partial:'需要确认或存在失败', failed:'失败', cancelled:'已取消', interrupted:'已中断'};
const kindNames = {import:'导入论文', refresh:'更新论文数据', discover:'搜索引用', filter:'AI 筛选', inspect:'补全引用图', export:'导出 ZIP', extract:'文献抽取'};
const importPhaseNames = {metadata:'补齐论文信息', authors:'查询作者被引量'};
const modules = ['import','expand','export','extract'];
const expansionModules = ['discover','prefilter','filter'];
const taskModule = kind => ({refresh:'import', inspect:'export'})[kind] || kind;
const fieldNames = {label:'简称', title:'标题', url:'链接', paperId:'paperId', abstract:'摘要', citationCount:'被引量', date:'论文日期', authors:'作者', venue:'发表来源（venue）'};
const researchQuestionFields = [
  ['summary','filter-query','Survey 核心问题（一句话）'],
  ['inclusionCriteria','filter-inclusion','核心准入条件'],
  ['nonCoreCriteria','filter-non-core','不作为核心纳入条件'],
  ['boundaryPrinciples','filter-boundaries','边界原则']
];
function researchQuestionInputs() {
  const question = {title:$('filter-title').value.trim(),...Object.fromEntries(researchQuestionFields.map(([key,id])=>[key,$(id).value.trim()]))};
  if(!question.summary)throw Error('请用一句话概述 Survey 的核心问题。');
  if([...question.title].length>200)throw Error('研究问题题目最多 200 字。');
  if(researchQuestionFields.reduce((total,[key])=>total+[...question[key]].length,0)>20000)throw Error('研究问题的四项内容合计最多 20000 字。');
  return question;
}
function setResearchQuestionInputs(params={}) {
  const question=params.researchQuestion || {summary:params.query || ''};
  $('filter-title').value=question.title || '';
  for(const [key,id] of researchQuestionFields)$(id).value=question[key] || '';
}
function researchQuestionTitle(params) {
  return params.researchQuestion?.title || params.researchQuestion?.summary || params.query || '未命名研究问题';
}
function researchQuestionDetails(params) {
  const question=params.researchQuestion;
  const content=question?researchQuestionFields.map(([key,,label])=>`${label}：\n${question[key] || '（未设置）'}`).join('\n\n'):params.query || '';
  return `<details><summary>查看研究问题与筛选要求</summary><div class="research-question-details">${esc(content)}</div></details>`;
}
function moduleFromHash() {
  const kind = window.location.hash.slice(1).replace(/-module$/, '');
  return modules.includes(kind) || expansionModules.includes(kind) ? kind : 'import';
}
function selectModule(kind, {updateHash=true, focus=false}={}) {
  const child = expansionModules.includes(kind), page = child ? 'expand' : kind;
  if (!modules.includes(page)) return;
  const tabTop = $('module-workspace').offsetTop, resetScroll = window.scrollY > tabTop;
  state.module = page;
  for (const name of modules) {
    const selected = name === page, tab = $(name+'-tab');
    tab.setAttribute('aria-selected',String(selected));
    tab.tabIndex = selected ? 0 : -1;
    $(name+'-module').hidden = !selected;
  }
  if (updateHash && window.location.hash !== '#'+kind+'-module') window.history.pushState(null,'','#'+kind+'-module');
  if (child) {
    const details = $(kind+'-module');
    details.open = true;
    if (focus) $(kind+'-toggle').focus({preventScroll:true});
    details.scrollIntoView({block:'start',behavior:'instant'});
  } else {
    if (focus) $(page+'-tab').focus({preventScroll:true});
    if (resetScroll) window.scrollTo({top:tabTop,behavior:'instant'});
  }
  if(kind==='export')state.graphView?.resize();
  if(kind==='extract'&&!state.codexStatus)checkCodexStatus();
}
function renderModuleTabs() {
  const groups = lists(), criteria=appliedPrefilter();
  const discovered = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported).length;
  const labels = {
    import:`${groups.imported.length} 篇导入`,
    expand:`${discovered} 篇发现`,
    discover:`${discovered} 篇发现`,
    prefilter:`${prefilterScope(criteria).filter(p=>!prefilterReasons(p,criteria).length).length} 篇保留`,
    filter:`${groups.scored.length} 篇已评分`,
    export:taskFor('inspect')?.status === 'completed' ? `${taskFor('inspect').stats?.papers ?? 0} 篇可查验` : '尚未补全引用图',
    extract:taskFor('extract') ? `${taskFor('extract').stats?.extracted ?? 0} 篇已抽取` : '尚未抽取'
  };
  for (const [kind,label] of Object.entries(labels)) {
    const task = state.tasks.find(t=>kind==='expand' ? expansionModules.includes(taskModule(t.kind)) : taskModule(t.kind)===kind);
    const status = $(kind+(expansionModules.includes(kind)?'-summary-status':'-tab-status'));
    const taskLabel = kind==='expand' && task ? kindNames[task.kind]+' · ' : '';
    status.textContent = task && task.status!=='completed' ? taskLabel+(statusNames[task.status]||task.status) : label;
    status.classList.toggle('is-running',!!task && ['running','cancelling'].includes(task.status));
  }
}
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function safeLink(value) { try { const url = new URL(value); return ['https:','http:'].includes(url.protocol) ? esc(url.href) : '#'; } catch { return '#'; } }
function openAccessPdfLink(paper) {
  const value = paper.openAccessPdf?.url;
  return typeof value === 'string' && /^https?:\/\/[^/?#\\]+/i.test(value.trim()) && !/[\s\\]/.test(value.trim()) ? safeLink(value.trim()) : '#';
}
const pdfSourceNames = {semanticScholar:'Semantic Scholar',otherLinks:'已有链接',arxiv:'arXiv',arxivDoi:'DOI → arXiv',acl:'ACL',aclDoi:'DOI → ACL'};
function paperPdfCandidates(paper) {
  // The server computes inference once for both metadata filtering and presentation.
  const values = Array.isArray(paper.pdfCandidates) ? paper.pdfCandidates :
    openAccessPdfLink(paper) !== '#' ? [{url:paper.openAccessPdf.url.trim(),source:'semanticScholar',inferred:false}] : [];
  return values.filter(candidate=>candidate && typeof candidate.url==='string' && safeLink(candidate.url)!=='#');
}
function paperPdfCell(paper) {
  const candidates=paperPdfCandidates(paper);
  if(!candidates.length)return '<span class="meta">未提供</span>';
  const entry=candidate=>`<div class="pdf-candidate"><a href="${safeLink(candidate.url)}" target="_blank" rel="noopener noreferrer">查看 PDF ↗</a><span class="meta">${esc(pdfSourceNames[candidate.source] || '其他来源')} · ${candidate.inferred?'推导候选':'已记录'}</span></div>`;
  return entry(candidates[0])+(candidates.length>1?`<details><summary>其他 PDF（${candidates.length-1}）</summary>${candidates.slice(1).map(entry).join('')}</details>`:'');
}
const busy = () => state.deletingWorkspace || state.workspaceRequest || state.savingPrefilter || state.savingScope || state.starting || !!state.active && ['running','cancelling'].includes(state.active.status);
function rate(paper, includeImported=state.workspace?.prefilter?.includeImported??false) {
  if (paper.imported && !includeImported) return 1;
  const verdict = paper.assessment;
  if (verdict?.votes?.valid > 0) return verdict.votes.relevant / verdict.votes.valid;
  if (typeof verdict?.relevance === 'number') return verdict.relevance;
  return typeof verdict?.relevant === 'boolean' && !verdict.error ? Number(verdict.relevant) : null;
}
const percent = value => value === null ? '—' : `${Number((100 * value).toFixed(1))}%`;
function lists() {
  const papers = Object.values(state.workspace?.papers || {}), includeImported=appliedPrefilter().includeImported;
  const scope=papers.filter(p=>!p.imported||includeImported);
  return {scored:scope.filter(p => rate(p) !== null),
    pending:scope.filter(p => !p.assessment),
    failed:scope.filter(p => p.assessment && rate(p) === null), imported:papers.filter(p => p.imported)};
}
function exportThreshold() {
  const value = $('relevance-threshold').value.trim(), threshold = Number(value);
  return value !== '' && Number.isFinite(threshold) && threshold >= 0 && threshold <= 1 ? threshold : null;
}
function validISODate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false;
  const parsed = new Date(value+'T00:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0,10) === value;
}
const defaultPrefilter = () => ({minCitations:null,minLastAuthorCitations:null,dateFrom:'',dateTo:'',allowEmptyDate:true,requireAbstract:false,requirePdf:false,venues:[]});
const prefilterGroups = criteria => criteria?.groups || [criteria || {}];
const normalizeVenueSelection = values => [...new Set((values||[]).map(value=>value.trim()))].sort();
const normalizePrefilterGroup = group => ({...Object.fromEntries(Object.entries(defaultPrefilter()).map(([key,value])=>[key,group[key]??value])),venues:normalizeVenueSelection(group.venues)});
const appliedPrefilter = () => ({includeImported:state.workspace?.prefilter?.includeImported??false,groups:prefilterGroups(state.workspace?.prefilter).map(normalizePrefilterGroup)});
const prefilterScope = filters => Object.values(state.workspace?.papers || {}).filter(p=>!p.imported||filters?.includeImported);
const prefilterInputId = (name, id) => id===0 ? name : `${name}-${id}`;
function prefilterFilters() {
  return {includeImported:$('include-imported').checked,groups:state.prefilterGroupIds.map((id,index)=>{
    const input = name => $(prefilterInputId(name,id));
    try {
      const minimum = input('min-citations').value.trim(), minCitations = minimum === '' ? null : Number(minimum);
      if ((minCitations !== null && (!Number.isSafeInteger(minCitations) || minCitations < 0)) || input('min-citations').validity?.badInput) throw Error('最少引用量必须是非负整数，或留空表示不限。');
      const authorMinimum = input('min-last-author-citations').value.trim(), minLastAuthorCitations = authorMinimum === '' ? null : Number(authorMinimum);
      if ((minLastAuthorCitations !== null && (!Number.isSafeInteger(minLastAuthorCitations) || minLastAuthorCitations < 0)) || input('min-last-author-citations').validity?.badInput) throw Error('末位作者最少累计引用量必须是非负整数，或留空表示不限。');
      const dateFrom = input('date-from').value, dateTo = input('date-to').value;
      for (const [value, label, name] of [[dateFrom,'开始日期','date-from'],[dateTo,'结束日期','date-to']]) {
        if (value && !validISODate(value) || input(name).validity?.badInput) throw Error(`${label}必须是有效的 YYYY-MM-DD 日期。`);
      }
      if (dateFrom && dateTo && dateFrom > dateTo) throw Error('开始日期不能晚于结束日期。');
      return {minCitations,minLastAuthorCitations,dateFrom,dateTo,allowEmptyDate:input('allow-empty-date').checked,requireAbstract:input('require-abstract').checked,requirePdf:input('require-pdf').checked,venues:[...state.prefilterVenueSelections[id]]};
    } catch(error) { throw Error(`条件组 ${index+1}：${error.message}`); }
  })};
}
function setPrefilterInputs(criteria) {
  $('include-imported').checked=criteria.includeImported??false;
  $('prefilter-groups').innerHTML='';state.prefilterGroupIds=[];state.nextPrefilterGroupId=0;state.prefilterVenueSelections={};
  for(const group of prefilterGroups(criteria))appendPrefilterGroup(group);
}
function appendPrefilterGroup(criteria=defaultPrefilter()) {
  const id=state.nextPrefilterGroupId++, inputId=name=>prefilterInputId(name,id);
  state.prefilterGroupIds.push(id);
  state.prefilterVenueSelections[id]=normalizeVenueSelection(criteria.venues);
  $('prefilter-groups').insertAdjacentHTML('beforeend',`<div id="prefilter-group-${id}" class="prefilter-group">
    <p class="prefilter-or" aria-hidden="true">OR · 或</p>
    <fieldset class="export-filters"><legend id="prefilter-group-label-${id}"></legend>
    <div class="prefilter-group-actions"><button id="remove-prefilter-group-${id}" type="button" class="secondary">删除此组</button></div>
    <div class="export-fields"><label>论文最少引用量<input id="${inputId('min-citations')}" type="number" min="0" max="9007199254740991" step="1" placeholder="留空不限" aria-describedby="export-filters-help"></label>
    <label>末位作者最少累计引用量<input id="${inputId('min-last-author-citations')}" type="number" min="0" max="9007199254740991" step="1" placeholder="留空不限" aria-describedby="last-author-help"></label>
    <label>开始日期（含当天）<input id="${inputId('date-from')}" type="date"></label><label>结束日期（含当天）<input id="${inputId('date-to')}" type="date"></label></div>
    <details id="${inputId('venue-filter')}" class="venue-filter"><summary id="${inputId('venue-summary')}">venue（可多选）· 不限</summary>
    <fieldset id="${inputId('venue-controls')}" class="venue-controls" aria-label="venue 选项">
    <div class="venue-toolbar"><label>查找 venue<input id="${inputId('venue-search')}" type="search" placeholder="按 venue 名称查找…"></label><button id="${inputId('clear-venues')}" type="button" class="secondary">清空选择（不限）</button></div>
    <p id="${inputId('venue-selected')}" class="meta"></p><div id="${inputId('venue-options')}" class="venue-options"></div>
    </fieldset></details>
    <div class="export-checks"><label class="export-option"><input id="${inputId('allow-empty-date')}" type="checkbox">允许日期为空</label>
    <label class="export-option"><input id="${inputId('require-abstract')}" type="checkbox">abstract 不为空（摘要非空）</label>
    <label class="export-option"><input id="${inputId('require-pdf')}" type="checkbox">PDF provided</label></div></fieldset></div>`);
  for(const [key,name] of Object.entries({minCitations:'min-citations',minLastAuthorCitations:'min-last-author-citations',dateFrom:'date-from',dateTo:'date-to'})) {
    $(inputId(name)).value=String(criteria[key]??'');$(inputId(name)).oninput=prefilterChanged;
  }
  for(const [key,name] of Object.entries({allowEmptyDate:'allow-empty-date',requireAbstract:'require-abstract',requirePdf:'require-pdf'})) {
    $(inputId(name)).checked=criteria[key]??defaultPrefilter()[key];$(inputId(name)).onchange=prefilterChanged;
  }
  $(inputId('venue-filter')).open=false;
  $(inputId('venue-filter')).ontoggle=()=>renderVenueOptions(id);
  $(inputId('venue-search')).oninput=()=>renderVenueOptions(id);
  $(inputId('venue-search')).onkeydown=event=>{if(event.key==='Enter')event.preventDefault();};
  $(inputId('venue-options')).onchange=event=>{
    const venue=event.target.dataset.venue;
    if(venue===undefined)return;
    if(busy()){event.target.checked=state.prefilterVenueSelections[id].includes(venue);return;}
    const selected=new Set(state.prefilterVenueSelections[id]);
    if(event.target.checked)selected.add(venue);else selected.delete(venue);
    state.prefilterVenueSelections[id]=normalizeVenueSelection([...selected]);prefilterChanged();
  };
  $(inputId('clear-venues')).onclick=()=>{
    if(busy())return;
    state.prefilterVenueSelections[id]=[];renderVenueOptions(id);prefilterChanged();
  };
  $(`remove-prefilter-group-${id}`).onclick=()=>{
    if(busy()||state.prefilterGroupIds.length===1)return;
    state.prefilterGroupIds=state.prefilterGroupIds.filter(value=>value!==id);
    delete state.prefilterVenueSelections[id];
    $(`prefilter-group-${id}`).remove();prefilterChanged();
  };
}
function renderVenueOptions(id) {
  if(!state.prefilterGroupIds.includes(id))return;
  const inputId=name=>prefilterInputId(name,id);
  if(!$(inputId('venue-filter')).open)return;
  const selected=new Set(state.prefilterVenueSelections[id]), collected=new Set(state.prefilterVenues);
  const query=$(inputId('venue-search')).value.trim().toLowerCase();
  const options=normalizeVenueSelection([...collected,...selected]).filter(venue=>venue.toLowerCase().includes(query));
  $(inputId('venue-options')).innerHTML=options.map(venue=>`<label class="venue-option"><input type="checkbox" data-venue="${esc(venue)}" ${selected.has(venue)?'checked':''}><span>${esc(venue)}${selected.has(venue)&&!collected.has(venue)?'<small>已选 · 当前范围未收集到</small>':''}</span></label>`).join('') || `<p class="meta">${query?'没有匹配的 venue。':state.prefilterVenueCollection?'当前待筛选论文没有已知 venue。':'点击“收集 / 更新 venue 选项”以获取当前范围的选项。'}</p>`;
}
function collectPrefilterVenues() {
  const papers=prefilterScope(appliedPrefilter()), venues=papers.map(p=>(p.venue||'').trim());
  state.prefilterVenues=normalizeVenueSelection(venues.filter(Boolean));
  state.prefilterVenueCollection={papers:papers.length,missing:venues.filter(value=>!value).length};
  for(const id of state.prefilterGroupIds)renderVenueOptions(id);
}
function renderPrefilterControls() {
  $('add-prefilter-group').disabled=busy()||!state.workspace;
  $('collect-prefilter-venues').disabled=busy()||!state.workspace;
  const collected=state.prefilterVenueCollection;
  $('prefilter-venue-status').textContent=collected?`上次从 ${collected.papers} 篇待筛选论文收集到 ${state.prefilterVenues.length} 个 venue；${collected.missing} 篇未提供 venue。选项遵循全局“包括导入 paper”；可点击按钮更新。`:'从当前待筛选论文收集 venue，供每个条件组多选；不选表示不限。';
  state.prefilterGroupIds.forEach((id,index)=>{
    $(`prefilter-group-label-${id}`).textContent=`条件组 ${index+1} · 组内 AND`;
    const remove=$(`remove-prefilter-group-${id}`);
    remove.disabled=busy()||!state.workspace||state.prefilterGroupIds.length===1;
    remove.setAttribute('aria-label',`删除条件组 ${index+1}`);
    const selected=state.prefilterVenueSelections[id], inputId=name=>prefilterInputId(name,id);
    $(inputId('venue-summary')).textContent=`venue（可多选）· ${selected.length?`已选 ${selected.length} 项`:'不限'}`;
    $(inputId('venue-selected')).textContent=selected.length?`已选：${selected.join('、')}`:'不选表示不限；选择多个时，匹配其中任意一个。';
    $(inputId('venue-controls')).disabled=busy();
    for(const name of ['min-citations','min-last-author-citations','date-from','date-to','allow-empty-date','require-abstract','require-pdf'])$(prefilterInputId(name,id)).disabled=busy();
  });
}
function prefilterReasons(paper, filters) {
  const groups=prefilterGroups(filters), reasons=[];
  for(const [index,group] of groups.entries()) {
    const excluded=prefilterGroupReasons(paper,group);
    if(!excluded.length)return [];
    reasons.push(...(groups.length===1?excluded:[`条件组 ${index+1}：${excluded.join('；')}`]));
  }
  return reasons;
}
function prefilterGroupReasons(paper, filters) {
  const reasons=[], value=(paper.date || '').trim();
  if(filters.minCitations!=null && (!Number.isSafeInteger(paper.citationCount)||paper.citationCount<filters.minCitations))reasons.push('论文引用量未知或低于下限');
  if(filters.minLastAuthorCitations!=null && (!paper.lastAuthor?.authorId||!Number.isSafeInteger(paper.lastAuthor.citationCount)||paper.lastAuthor.citationCount<filters.minLastAuthorCitations))reasons.push('末位作者累计引用量未知或低于下限');
  if(!value){if(filters.allowEmptyDate===false)reasons.push('论文日期为空');}
  else if(filters.dateFrom||filters.dateTo){
    if(!validISODate(value))reasons.push('论文日期无效');
    else if(filters.dateFrom&&value<filters.dateFrom||filters.dateTo&&value>filters.dateTo)reasons.push('论文日期超出范围');
  }
  if(filters.requireAbstract&&!(paper.abstract||'').trim())reasons.push('论文摘要为空');
  if(filters.requirePdf&&!paperPdfCandidates(paper).length)reasons.push('未提供 PDF 链接或可推导的 PDF 候选');
  if(filters.venues?.length&&!filters.venues.includes((paper.venue||'').trim()))reasons.push('venue 未提供或不在所选范围');
  return reasons;
}
function exportFilters() {
  const relevanceThreshold=exportThreshold();
  if(relevanceThreshold===null)throw Error('relevance threshold 必须是 0–1 之间的有限数值。');
  return {relevanceThreshold,...prefilterFilters()};
}
function exportPapers(filters) {
  if (!filters) { try { filters = exportFilters(); } catch { return []; } }
  return Object.values(state.workspace?.papers || {}).filter(p => {
    if(p.imported&&filters.includeImported===false)return true;
    const score = rate(p,filters.includeImported);
    return score!==null && score>filters.relevanceThreshold && !prefilterReasons(p,filters).length;
  });
}
function exportFilterSummary(params) {
  if(params.paperScope==='imported')return '仅导入论文'+(params.refreshMetadata?' · 已刷新论文信息':'');
  const scope=params.includeImported===false?'导入论文直接加入；新发现论文':params.includeImported?'包括导入论文，所有论文':'';
  return `${scope} relevance > ${params.relevanceThreshold ?? 0}；${prefilterSummary(params)}；${params.refreshMetadata?'刷新论文信息后导出':'现有数据初筛'}`;
}
function prefilterSummary(params) {
  const groups=prefilterGroups(params);
  return groups.map((group,index)=>{
    const summary=`最少引用量 ${group.minCitations ?? '不限'}；末位作者最少累计引用量 ${group.minLastAuthorCitations ?? '不限'}；日期 ${group.dateFrom || '不限'} 至 ${group.dateTo || '不限'}；${group.allowEmptyDate===false?'排除空日期':'允许空日期'}；${group.requireAbstract?'摘要非空':'摘要不限'}；${group.requirePdf?'PDF provided':'PDF 不限'}；venue ${group.venues?.length?group.venues.join(' / '):'不限'}`;
    return groups.length===1?summary:`条件组 ${index+1}（${summary}）`;
  }).join(' OR（或） ');
}
function filterCandidates() {
  const source = $('filter-source').value, kind = $('filter-direction').value || 'all', criteria=appliedPrefilter();
  return prefilterScope(criteria).filter(p => !prefilterReasons(p,criteria).length &&
    (p.imported || p.sources.some(s => (!source || s.paperId === source) && (kind === 'all' || s.kind === kind))));
}
function unresolved() { return (state.workspace?.imports || []).filter(row => !['resolved','ignored'].includes(row.status)); }
function notice(message) { $('notice').textContent = message; }
async function api(path, body) {
  const options = body === undefined ? {} : {method:'POST',body};
  if(body !== undefined && !(body instanceof FormData)){
    options.headers={'Content-Type':'application/json'};
    options.body=JSON.stringify(body);
  }
  const response = await fetch(path, options);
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
  const running = ['running','cancelling'].includes(task.status);
  const cooldown = p.retryUntil > now ? `限流等待 ${duration(p.retryUntil-now)}` : '';
  if (task.kind === 'import' && Number.isInteger(p.saved)) {
    const progress = total ? 100 * p.saved/total : 0;
    const text = [`已保存 ${p.saved}/${total} 篇`, `${Number(progress.toFixed(1))}%`, `已用 ${duration(elapsed)}`];
    if (task.status === 'cancelling') text.push('等待已发出的请求结束…');
    else if (running && cooldown) text.push(cooldown);
    return {text:text.join(' · '), value:progress, max:100};
  }
  const progress = total ? Math.min(running ? 99.9 : 100, 100 * done/total) : task.status==='completed' ? 100 : 0;
  const eta = !running ? statusNames[task.status] : task.status === 'cancelling' ? '等待已发出的请求结束…' : cooldown ?
    `${cooldown}，随后重估` : done > 0 && total > done ? `预计剩余 ${duration(elapsed/done*(total-done))}` : done && done >= total ? '正在收尾…' : '预计剩余：正在估算…';
  return {text:`${done}/${total} ${p.unit || '篇'} · ${Number(progress.toFixed(1))}% · 已用 ${duration(elapsed)} · ${eta}`, value:progress, max:100};
}
function graphReport(task) {
  const s=task.stats?.graph;
  if(!s) return '';
  const skipped=(task.warnings||[]).filter(w=>w.kind==='graphExcluded');
  const skippedReport=skipped.length?`<details><summary>已跳过 ${skipped.length} 篇论文（查看标题、paperId 和原因）</summary><ul>${skipped.map(w=>`<li>${esc(w.message)}<br><span class="paper-id">${esc(w.paperId)}</span></li>`).join('')}</ul></details>`:'';
  return `<section class="metadata-report" aria-label="引用图补查结果"><strong>引用图补查${task.status==='completed'?'结果':'当前结果'} · ${s.strict?'严格分页补全':'默认批量模式'}</strong><p>分页补查请求 <b>${esc(s.requests)} 次</b> · 累计耗时 ${esc(Number(s.elapsedSeconds.toFixed(2)))} 秒</p><p>获得新边的论文 <b>${esc(s.papersWithNewEdges)} 篇</b> · 新增清单内引用边 <b>${esc(s.newInternalEdges)} 条</b></p><p>${s.strict?`已检查 ${esc(s.checkedPapers)} 篇需要分页验证的论文`:`跳过自动分页 ${esc(s.skippedDirections)} 个引用方向；缺失或完整性不确定的列表详见下方说明。`}</p>${skippedReport}<small>新增边以全部批量结果合并后的图为基准，两端均须在导出名单中，边全局去重。一篇补查返回至少一条此前没有的清单内边即计一篇；同一条边可由多篇补查发现。请求数包含重试；耗时包含分页期间的限速与重试等待。</small></section>`;
}
function authorReport(task) {
  const s = task.stats?.authors;
  return s ? `<section class="metadata-report" aria-label="末位作者筛选结果"><strong>末位作者累计引用量筛选</strong><p>检查 ${esc(s.checkedPapers)} 篇 · 初筛保留 ${esc(s.passedPapers)} 篇 · 引用量低于要求 ${esc(s.belowMinimumPapers)} 篇 · 作者信息或引用量未知 ${esc(s.unknownPapers)} 篇</p><small>未知数据不作为零引用处理；最终名单按补齐后的元数据核对全部条件。</small></section>` : '';
}
function taskFor(kind) { return state.tasks.find(task => task.kind === kind); }
const inspectionScope = () => $('inspection-scope').value || 'imported';
const snapshotScope = params => params.paperScope ?? 'screened';
const inspectionScopeLabel = params => snapshotScope(params)==='imported' ?
  '仅导入论文' : `筛选结果 · 阈值 ${params.relevanceThreshold??0}`;
function inspectionOption(task) {
  return `<option value="${esc(task.id)}">${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.stats?.papers??0)} 篇 · ${esc(inspectionScopeLabel(task.params))}</option>`;
}
function inspectionParams() {
  const paperScope=inspectionScope();
  return {paperScope,strictPagination:$('strict-pagination').checked,refreshMetadata:$('refresh-export-metadata').checked,
    ...(paperScope==='screened'?exportFilters():{})};
}
function inspectionSignature(params) {
  const paperScope=snapshotScope(params);
  return JSON.stringify({paperScope,strictPagination:!!params.strictPagination,refreshMetadata:!!params.refreshMetadata,
    ...(paperScope==='screened'?{relevanceThreshold:params.relevanceThreshold??0,includeImported:!!params.includeImported,
      groups:prefilterGroups(params).map(normalizePrefilterGroup)}:{})});
}
function inspectionMatches() {
  try{return !!state.inspection&&inspectionSignature(state.inspection.params)===inspectionSignature(inspectionParams());}catch{return false;}
}
async function loadInspection(id, version=state.version) {
  const workspaceId=state.workspace?.id;
  if(!id||!workspaceId)return;
  state.inspectionLoading=id;state.inspectionError='';render();
  try {
    const graph=await api('/api/inspections/'+encodeURIComponent(id));
    if(version!==state.version||state.workspace?.id!==workspaceId||state.inspectionLoading!==id)return;
    if(graph.workspaceId!==workspaceId||graph.taskId!==id)throw Error('引用图与当前工作区不匹配。');
    state.inspection=graph;
    if(!state.graphView&&window.PaperGraph)state.graphView=new window.PaperGraph($('citation-graph'),{safeLink,pdfCell:paperPdfCell});
    $('citation-graph').hidden=false;state.graphView?.setData(graph);
    state.inspectionLoading=null;
  } catch(error) {
    if(version!==state.version||state.workspace?.id!==workspaceId||state.inspectionLoading!==id)return;
    state.inspectionLoading=null;state.inspectionError=error.message;
  }
  if(version===state.version)render();
}
function renderInspection() {
  const completed=state.tasks.filter(task=>task.kind==='inspect'&&task.status==='completed');
  $('inspection-picker').hidden=!completed.length;
  $('inspection-select').innerHTML=completed.map(inspectionOption).join('');
  $('inspection-select').value=state.inspectionLoading||state.inspection?.taskId||completed[0]?.id||'';
  $('inspection-select').disabled=!!state.inspectionLoading;
  $('citation-graph').hidden=!state.inspection;
  $('inspection-error').textContent=state.inspectionError?`引用图载入失败：${state.inspectionError}`:'';
  $('retry-inspection').hidden=!state.inspectionError;
  $('inspection-summary').textContent=state.inspection?`固定于 ${new Date(state.inspection.finalizedAt*1000).toLocaleString()} · ${exportFilterSummary(state.inspection.params)}。导出 ZIP 与系统文献回顾可使用此名单。`:'';
  const running=taskFor('inspect')&&['running','cancelling'].includes(taskFor('inspect').status);
  $('inspection-status').textContent=running?'正在补全引用图；下方已有图仍为此前的查验结果。':state.inspectionLoading?'正在载入已保存的引用图…':state.inspectionError?'请重新载入引用图后导出。':!state.inspection?'先补全引用图，查验后再导出 ZIP。PDF 在导出 ZIP 时下载。':inspectionMatches()?'引用图已就绪。可查验论文与引用关系，再点击“导出 ZIP”下载清单和 PDF。':'当前条件与图中快照不同，请重新补全引用图后导出。';
}
async function checkCodexStatus() {
  if(state.checkingCodex)return;
  state.checkingCodex=true;
  renderExtraction();
  try { state.codexStatus=await api('/api/extractions/status'); }
  catch(error) { state.codexStatus={ready:false,message:error.message}; }
  finally { state.checkingCodex=false;renderExtraction(); }
}
function setExtractionInputs(params={}) {
  state.extractInspectionId='';
  $('extract-instruction-file').value='';
  $('extract-model').value=params.model??'gpt-6.1-terra';
  $('extract-effort').value=params.effort??'high';
  $('extract-concurrency').value=String(params.concurrency??4);
}
function renderExtraction() {
  const inspections=state.tasks.filter(task=>task.kind==='inspect'&&task.status==='completed');
  const select=$('extract-inspection');
  const sameScope=inspections.filter(task=>snapshotScope(task.params)===inspectionScope());
  const selected=(inspections.some(task=>task.id===state.extractInspectionId)?state.extractInspectionId:'') ||
    (sameScope.some(task=>task.id===state.inspection?.taskId)?state.inspection.taskId:sameScope[0]?.id);
  select.innerHTML=`<option value="" disabled>${inspections.length?'请选择查验结果':'请先在「引用图与导出」补全引用图'}</option>`+
    inspections.map(inspectionOption).join('');
  select.value=selected||'';

  const locked=busy()||!state.workspace;
  const upload=$('extract-instruction-file');
  for(const id of ['extract-instruction-file','extract-model','extract-effort','extract-concurrency'])$(id).disabled=locked;
  select.disabled=locked||!inspections.length;
  $('extract').disabled=locked||!selected||!upload.files.length||!state.codexStatus?.ready||state.checkingCodex;
  $('extract-login-status').textContent=state.checkingCodex?'正在检查 Codex 登录…':state.codexStatus?.message||'待检查 Codex 登录状态。';
  $('extract-check-login').disabled=state.checkingCodex;

  const task=taskFor('extract'), download=$('download-extraction');
  const savedName=task?.params?.instructionFile?.name;
  $('extract-saved-file').hidden=!savedName;
  $('extract-saved-file').textContent=savedName?`最近一次任务使用的说明文件为「${savedName}」。`:'';
  const downloadable=task=>['completed','partial'].includes(task?.status);
  const extractionUrl=id=>'/api/extractions/'+encodeURIComponent(id);
  $('extract-empty').hidden=!!task;
  download.hidden=!downloadable(task);
  if(downloadable(task))download.href=extractionUrl(task.id);
  else download.href='';
  const previous=state.tasks.filter(item=>item.kind==='extract'&&item.id!==task?.id&&downloadable(item));
  $('extraction-history').hidden=!previous.length;
  $('extraction-history-list').innerHTML=previous.map(item=>
    `<li><a href="${esc(extractionUrl(item.id))}">${esc(new Date(item.created*1000).toLocaleString())} · ${esc(item.stats?.extracted??0)} 篇已抽取 · 下载 JSON</a></li>`
  ).join('');
}
function renderTasks() {
  renderModuleTabs();
  for (const kind of Object.keys(kindNames)) {
    const task = taskFor(kind), box = $(kind+'-task');
    box.hidden = !task;
    if (!task) continue;
    box.className = 'task' + (task.status === 'failed' ? ' error' : '');
    const running = ['running','cancelling'].includes(task.status);
    const phase = kind === 'import' && task.status === 'running' && importPhaseNames[task.progress.phase];
    const progressLabel = kind === 'import' && Number.isInteger(task.progress.saved) ? '论文保存进度' : `${kindNames[kind]}进度`;
    const warnings = (task.warnings || []).filter(w=>w.kind!=='graphExcluded');
    box.innerHTML = `<div class="task-title"><strong>${esc(phase || statusNames[task.status] || task.status)}</strong><small>${esc(kindNames[kind])}</small></div><div class="task-message">${esc(task.message || task.error)}</div><progress id="${kind}-bar" max="100" value="0" aria-label="${progressLabel}"></progress><div id="${kind}-meter" class="meter-stats"></div>${task.error ? `<div class="warning">${esc(task.error)}</div>` : ''}<div class="task-actions">${running ? `<button class="secondary" data-cancel-task="${esc(task.id)}" ${task.status==='cancelling'?'disabled':''}>取消任务</button>` : ['failed','cancelled','interrupted','partial'].includes(task.status) ? `<button class="secondary" data-resume-task="${esc(task.id)}" ${busy()?'disabled':''}>继续 / 重试未完成部分</button>` : ''}</div>${['inspect','export'].includes(kind)?authorReport(task)+graphReport(task):''}${warnings.length ? `<details><summary>数据缺失说明（${warnings.length} 条）</summary><ul>${warnings.slice(0,100).map(w => `<li>${esc(w.paperId)} · ${esc(w.message)}</li>`).join('')}</ul>${warnings.length>100?'<small>这里只展示前 100 条，完整记录保存在本地任务中。</small>':''}</details>`:''}`;
  }
  $('export-empty').hidden = !!taskFor('export')||!!taskFor('inspect');
  paintMeters();
}
function paintMeters() {
  for (const kind of Object.keys(kindNames)) {
    const task = taskFor(kind), bar = $(kind+'-bar'), stats = $(kind+'-meter');
    if (!task || !bar || !stats) continue;
    const meter = meterText(task);
    bar.value = meter.value;
    stats.textContent = meter.text;
  }
}
function tick() { paintMeters(); setTimeout(tick,1000); }
setTimeout(tick,1000);
function replaceTask(task) {
  state.tasks = [task,...state.tasks.filter(old => old.id !== task.id)].sort((a,b)=>b.created-a.created);
  state.active = ['running','cancelling'].includes(task.status) ? task : state.active?.id === task.id ? null : state.active;
}
function paperAuthorCell(author) {
  if (!author) return '<span class="meta">未提供</span>';
  return `<span class="author-name">${esc(author.name || '姓名未提供')}</span><span class="meta">累计被引：${esc(author.citationCount ?? '未知')}</span><span class="paper-id">authorId：${esc(author.authorId || '未知')}</span>`;
}
function paperSourceLabels(paper) {
  return (paper.sources || []).map(s=>`${state.workspace.papers[s.paperId]?.label || s.paperId} · ${s.kind==='references'?'参考文献':'引用本文'}`);
}
function paperTableRow(paper, index, decisions=null) {
  const missing = paper.metadataMissing || [], abstract = (paper.abstract || '').trim();
  const link = safeLink(paper.url), title = esc(paper.title || '题名未提供');
  const authors = paper.authors?.length ? `<details><summary>全部作者（${paper.authors.length} 位）</summary><div class="meta">${paper.authors.map(a=>esc(a.name || a.authorId || '姓名未提供')).join('、')}</div></details>` : '';
  const sourceLabels = paperSourceLabels(paper);
  const sources = sourceLabels.length ? `<details><summary>来自 ${new Set(paper.sources.map(s=>s.paperId)).size} 篇导入论文</summary><div class="meta">${sourceLabels.map(esc).join('；')}</div></details>` : '';
  return `<tr>
    <td class="row-number">${index+1}</td>
    <th scope="row" class="import-paper-title">${link !== '#' ? `<a href="${link}" target="_blank" rel="noopener noreferrer">${title} ↗</a>` : title}${decisions!==null&&paper.imported?' <span class="tag">用户导入</span>':''}${paper.label && paper.label !== paper.title ? `<span class="meta">简称：${esc(paper.label)}</span>` : ''}${authors}${sources}</th>
    ${decisions===null?'':`<td class="prefilter-decision">${decisions.length?`<ul class="warning">${decisions.map(reason=>`<li>${esc(reason)}</li>`).join('')}</ul>`:'保留 · 符合预筛选条件'}</td>`}
    <td class="import-venue">${esc((paper.venue || '').trim() || '未提供')}</td>
    <td class="paper-id">${esc(paper.paperId)}</td>
    <td>${abstract ? `<details class="import-abstract"><summary>查看摘要</summary><div class="abstract">${esc(paper.abstract)}</div></details>` : '<span class="meta">未提供</span>'}</td>
    <td class="paper-pdf">${paperPdfCell(paper)}</td>
    <td class="numeric">${esc(paper.citationCount ?? '未知')}</td>
    <td>${esc(paper.date || '未提供')}</td>
    <td>${paperAuthorCell(paper.firstAuthor)}</td>
    <td>${paperAuthorCell(paper.lastAuthor)}</td>
    <td>${missing.length ? `<span class="warning">缺少 ${missing.map(k=>esc(fieldNames[k] || k)).join('、')}</span>` : '<span class="meta">基础信息齐全</span>'}</td>
    <td class="import-row-actions"><button type="button" class="secondary" data-edit="${esc(paper.paperId)}" ${busy()?'disabled':''}>补充信息</button></td>
  </tr>`;
}
function renderImports() {
  const pending = unresolved();
  $('pending-imports').innerHTML = pending.map(row => `<article class="pending-row"><strong>${esc(row.input.title)}</strong><p>${esc(row.error || '等待补齐论文信息。')}</p>${row.candidates.map(p => `<div class="candidate"><span>${esc(p.title)}<br><small>${esc(p.date || '日期未提供')} · 被引 ${esc(p.citationCount ?? '—')} · ${esc(p.paperId)}</small></span><button class="secondary" data-match-row="${esc(row.id)}" data-paper-id="${esc(p.paperId)}" ${busy()?'disabled':''}>确认此论文</button></div>`).join('')}<form data-fix-row="${esc(row.id)}"><input name="title" aria-label="待匹配论文标题" value="${esc(row.input.title)}" required><input name="paperId" aria-label="待匹配论文 paperId" placeholder="补充 paperId（可选）" value="${esc(row.input.paperId || '')}"><button class="secondary" ${busy()?'disabled':''}>保存并重新匹配</button><button type="button" class="secondary danger" data-ignore-row="${esc(row.id)}" ${busy()?'disabled':''}>移除此待匹配行</button></form></article>`).join('');
  const imported = lists().imported;
  $('import-table-container').hidden = !imported.length;
  $('import-empty').hidden = !!imported.length;
  $('import-table-summary').textContent = `已导入 ${imported.length} 篇不同论文，${appliedPrefilter().includeImported?'参与预筛选与 AI 评分，导出时须通过全部筛选。':'直接加入最终导出名单。'}`;
  $('import-table-body').innerHTML = imported.map((paper,index)=>paperTableRow(paper,index)).join('');
}
function paperCard(paper) {
  const verdict = paper.assessment, score = rate(paper);
  let explanation = '';
  if (paper.imported&&!appliedPrefilter().includeImported) explanation = '<div class="verdict">用户导入 · 直接加入最终导出名单</div>';
  else if(paper.imported&&!verdict) explanation = '<div class="verdict">用户导入 · 等待 AI 评分，未评分时不导出</div>';
  else if (verdict) {
    const votes = verdict.votes || {relevant:Number(verdict.relevant),valid:1,failed:0};
    explanation = `<div class="verdict ${score===null?'failed':''}">${score===null?'评分失败':`relevance ${Number(score.toFixed(4))} · 相关率 ${percent(score)}`}${votes.valid?`（${votes.relevant}/${votes.valid} 次有效判定）`:''}${votes.failed?` · ${votes.failed} 个候选失败`:''}${verdict.complete===false?' · 判定未全部完成，可继续 / 重试':''}<br>${esc(verdict.reason)}</div>`;
  }
  const sourceLabels = paperSourceLabels(paper);
  return `<article class="paper"><div class="paper-top"><div><span class="tag ${!paper.imported&&!verdict?'pending':''}">${paper.imported?'用户导入':score!==null?'已评分':verdict?'评分失败':'引用发现 · 待评分'}</span><h3><a href="${safeLink(paper.url)}" target="_blank" rel="noopener noreferrer">${esc(paper.title || '题名未提供')} ↗</a></h3><div class="paper-id">${esc(paper.paperId)}</div><div class="meta">被引 ${esc(paper.citationCount ?? '—')} · 论文日期 ${esc(paper.date || '未提供')}${paper.label!==paper.title?' · 简称 '+esc(paper.label):''}</div>${paper.metadataMissing.length?`<div class="warning">数据源未提供：${paper.metadataMissing.map(k=>esc(fieldNames[k])).join('、')}</div>`:''}</div><div class="paper-actions"><button class="secondary" data-edit="${esc(paper.paperId)}" ${busy()?'disabled':''}>补充信息</button></div></div><details><summary>Abstract · ${paper.abstract?'查看摘要':'未提供'}</summary><div class="abstract">${esc(paper.abstract || 'Semantic Scholar 未提供摘要。可手动补充；AI 仅能基于已有标题谨慎判断。')}</div></details>${explanation}${sourceLabels.length?`<details class="provenance"><summary>来自 ${new Set(paper.sources.map(s=>s.paperId)).size} 篇导入论文</summary>${sourceLabels.map(esc).join('；')}</details>`:''}</article>`;
}
function renderLibrary() {
  const groups = lists();
  for (const name of ['scored','pending','failed','imported']) $('tab-'+name).textContent = groups[name].length;
  document.querySelectorAll('[data-list]').forEach(node => { node.classList.toggle('selected',node.dataset.list===state.list); node.setAttribute('aria-pressed',String(node.dataset.list===state.list)); });
  const query = $('title-search').value.trim().toLowerCase();
  const selected = groups[state.list].filter(p => (p.title || '').toLowerCase().includes(query));
  $('library-info').textContent = `当前列表 ${selected.length} 篇 · 显示 ${Math.min(state.visible,selected.length)} 篇；查找和显示数量不影响 AI 范围或导出名单。`;
  $('papers').innerHTML = selected.slice(0,state.visible).map(paperCard).join('') || '<div class="empty">当前列表暂无论文。</div>';
  $('show-more').hidden = selected.length <= state.visible;
}
function renderDiscovery() {
  const papers = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported);
  const query = $('discovery-search').value.trim().toLowerCase();
  const selected = papers.filter(p=>(p.title || '').toLowerCase().includes(query));
  $('discovery-info').textContent = `共发现 ${papers.length} 篇不同论文 · 当前匹配 ${selected.length} 篇 · 显示 ${Math.min(state.discoveryVisible,selected.length)} 篇`;
  $('discovery-table-wrap').hidden = !selected.length;
  $('discovery-table-body').innerHTML = selected.slice(0,state.discoveryVisible).map((paper,index)=>paperTableRow(paper,index)).join('');
  $('discovery-empty').hidden = !!selected.length;
  $('discovery-empty').textContent = papers.length?'没有匹配的论文，请调整查找标题。':'搜索完成后，引用发现的新论文会显示在这里。';
  $('discovery-more').hidden = selected.length <= state.discoveryVisible;
}
function renderPrefilter(filters, error='', dirty=false) {
  const papers=prefilterScope(filters);
  const groups={included:[],excluded:[]};
  if(!error)for(const paper of papers)groups[prefilterReasons(paper,filters).length?'excluded':'included'].push(paper);
  $('prefilter-included').textContent=groups.included.length;$('prefilter-excluded').textContent=groups.excluded.length;
  $('prefilter-summary').textContent=error?'请修正预筛选条件。':`${filters.includeImported?'包括导入论文，共':'引用发现'} ${papers.length} 篇 → 保留 ${groups.included.length} 篇 · 排除 ${groups.excluded.length} 篇${dirty?'（草稿预览，应用后用于 AI 和导出）':'（当前已应用条件）'}。${filters.includeImported?'导入论文同样参与 AI，只有通过全部筛选的论文才会导出。':'导入论文直接加入最终导出名单。'}`;
  const query=$('prefilter-search').value.trim().toLowerCase();
  const selected=groups[state.prefilterList].filter(p=>(p.title||'').toLowerCase().includes(query));
  $('prefilter-info').textContent=`当前列表 ${selected.length} 篇 · 显示 ${Math.min(state.prefilterVisible,selected.length)} 篇`;
  $('prefilter-table-wrap').hidden=!selected.length;
  $('prefilter-table-body').innerHTML=selected.slice(0,state.prefilterVisible).map((paper,index)=>paperTableRow(paper,index,prefilterReasons(paper,filters))).join('');
  $('prefilter-empty').hidden=!!selected.length;$('prefilter-empty').textContent=error?'请先修正预筛选条件。':papers.length?'当前列表没有论文。':'导入或搜索引用后，在这里查看预筛选结果。';
  $('prefilter-more').hidden=selected.length<=state.prefilterVisible;
  document.querySelectorAll('[data-prefilter-list]').forEach(node=>{node.classList.toggle('selected',node.dataset.prefilterList===state.prefilterList);node.setAttribute('aria-pressed',String(node.dataset.prefilterList===state.prefilterList));});
}
function render() {
  const groups = lists(), ready = !!state.workspace?.importedIds.length && !unresolved().length;
  const screened=inspectionScope()==='screened';
  $('delete-workspace').disabled = !state.workspace || busy();
  for (const id of ['workspace-select','workspace-name','new-workspace']) $(id).disabled = state.deletingWorkspace || state.workspaceRequest || state.savingPrefilter || state.savingScope;
  const includeImported=appliedPrefilter().includeImported;
  $('include-imported').disabled=busy()||!state.workspace;
  $('scope-status').textContent=state.scopeError||(state.savingScope?'正在保存筛选范围…':(includeImported?'使用筛选结果时，导入论文也须满足预筛选条件和 relevance 阈值。':'使用筛选结果时，全部导入论文直接入选，只筛选新发现的论文。')+' 更改后自动保存到当前工作区。');
  $('scored-scope-label').textContent=includeImported?'AI 已评分的论文':'AI 已评分的新论文';
  $('filter-description').textContent='AI 对通过预筛选的论文记录实际 relevance 分数。来源与引用方向仅限制新发现论文；导入论文是否参与由全局选项控制。';
  $('inspection-screening').hidden=!screened;
  $('inspection-scope-help').textContent=screened?'使用已应用的预筛选条件和 AI relevance 阈值确定名单。':'将当前工作区的导入论文固定为本次查验名单，引用图只显示这些论文之间的关系。';
  $('threshold-help').textContent=`${includeImported?'所有论文':'新发现论文'}只在 relevance > threshold 时入选，等于阈值时不入选；阈值为 1 时${includeImported?'没有论文入选':'仅导出导入论文'}。调整阈值无需重新调用 AI。`;
  $('confirm-delete-workspace').disabled = busy();
  $('cancel-delete-workspace').disabled = state.deletingWorkspace;
  let exportOptions, exportError = '';
  if(screened)try { exportOptions = exportFilters(); } catch (error) { exportError = error.message; }
  let criteria, criteriaError='';
  try{criteria=prefilterFilters();}catch(error){criteriaError=error.message;}
  const dirty=!criteriaError&&JSON.stringify(criteria)!==JSON.stringify(appliedPrefilter());
  const prefilterMessage=criteriaError || (dirty?'预筛选条件尚未应用，请前往预筛选模块点击“应用预筛选条件”。':'');
  $('prefilter-status').textContent=criteriaError||state.prefilterError||(state.savingPrefilter?'正在应用预筛选条件…':dirty?'草稿预览：点击“应用预筛选条件”后用于 AI 和导出。':'已应用当前预筛选条件。');
  $('apply-prefilter').disabled=busy()||!state.workspace||!!criteriaError||!dirty;
  $('reset-prefilter').disabled=busy()||!state.workspace;
  $('filter-prefilter-summary').textContent=prefilterMessage||`已应用预筛选：当前来源与方向下 ${filterCandidates().length} 篇论文将交给 AI。`;
  $('export-prefilter-summary').textContent=criteriaError?'请先修正预筛选条件。':`${dirty?'预筛选草稿（尚未应用）':'已应用预筛选'}：${prefilterSummary(dirty?criteria:appliedPrefilter())}`;
  $('imported-count').textContent = groups.imported.length;
  $('discovered-count').textContent = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported).length;
  $('scored-count').textContent = groups.scored.length;
  $('export-count').textContent = !screened ? `${state.workspace?.importedIds.length ?? 0} 篇导入论文` : exportError ? '请检查筛选条件和阈值' : `${exportPapers(exportOptions).length} 篇论文（${exportOptions.includeImported?'':'新发现论文 '}relevance > ${exportOptions.relevanceThreshold}${exportOptions.includeImported?'':`；另含 ${groups.imported.length} 篇导入论文`}）`;
  if (exportOptions?.groups.some(group=>group.minLastAuthorCitations !== null)) {
    const pending = exportPapers({...exportOptions,groups:exportOptions.groups.map(group=>({...group,minLastAuthorCitations:null}))})
      .filter(p=>(!p.imported||exportOptions.includeImported)&&prefilterReasons(p,exportOptions).length&&(!p.lastAuthor?.authorId||!Number.isSafeInteger(p.lastAuthor.citationCount))).length;
    $('export-count').textContent = `当前已知符合 ${exportPapers(exportOptions).length} 篇 · ${pending} 篇末位作者引用量未知（补全引用图时查询并核对）`;
  }
  const inspectionError=screened && (exportError||prefilterMessage);
  $('export-filter-status').textContent = inspectionError||'';
  for (const id of ['import-single','import-csv']) $(id).disabled = busy() || !state.workspace;
  $('refresh-imported').disabled = busy() || !state.workspace?.importedIds.length;
  $('discover').disabled = busy() || !ready;
  $('complete-graph').disabled = busy() || !ready || !!inspectionError;
  $('export').disabled = busy() || !ready || !!inspectionError || !inspectionMatches() || !!state.inspectionLoading || !!state.inspectionError;
  for(const id of ['relevance-threshold','inspection-scope','inspect-screened','strict-pagination','refresh-export-metadata'])$(id).disabled=busy();
  renderPrefilterControls();
  if (exportOptions && $('refresh-export-metadata').checked) $('export-count').textContent += ' · 刷新前预估';
  const oldSource = $('filter-source').value;
  $('filter-source').innerHTML = '<option value="">全部导入论文</option>' + groups.imported.map(p => `<option value="${esc(p.paperId)}">${esc(p.label)}</option>`).join('');
  $('filter-source').value = groups.imported.some(p=>p.paperId===oldSource) ? oldSource : '';
  $('filter').disabled = busy() || !ready || !!prefilterMessage || !filterCandidates().length;
  for(const id of ['filter-title',...researchQuestionFields.map(([,id])=>id)])$(id).disabled=busy() || !state.workspace;
  renderImports(); renderDiscovery(); renderPrefilter(criteria,criteriaError,dirty); renderLibrary(); renderTasks();
  renderInspection(); renderExtraction();
  const exported = taskFor('export');
  $('download-export').hidden = exported?.status !== 'completed';
  $('download-snapshot').hidden = exported?.status !== 'completed' || !exported.snapshot;
  $('last-export-filters').hidden = exported?.status !== 'completed';
  if (exported?.status === 'completed') {
    $('download-export').href = '/api/exports/'+encodeURIComponent(exported.id);
    $('download-export').textContent = `下载上次导出（${inspectionScopeLabel(exported.params)}）`;
    $('last-export-filters').textContent = '上次导出条件：'+exportFilterSummary(exported.params);
    if (exported.snapshot) {
      $('download-snapshot').href = '/api/exports/'+encodeURIComponent(exported.id)+'/snapshot';
      $('last-export-filters').textContent += '；快照 '+exported.snapshot.sha256.slice(0,12);
    }
  }
}
async function refreshWorkspace(version = state.version) {
  const id = state.workspace?.id;
  if (!id) return;
  const workspace = await api('/api/workspaces/'+encodeURIComponent(id));
  if (version !== state.version || state.workspace?.id !== id) return;
  state.workspace = {...workspace,prefilter:workspace.prefilter||appliedPrefilter()}; render();
}
async function loadWorkspaces(version = state.version) {
  const workspaces = await api('/api/workspaces');
  if (version !== state.version) return workspaces;
  $('workspace-select').innerHTML = workspaces.map(w => `<option value="${esc(w.id)}">${esc(w.name)} · ${w.imported} 篇导入</option>`).join('');
  if (state.workspace) $('workspace-select').value = state.workspace.id;
  return workspaces;
}
async function openWorkspace(id) {
  const version = ++state.version;
  state.workspaceRequest=true;render();
  if (state.pollTimer) clearTimeout(state.pollTimer);
  try {
    const [workspace,tasks] = await Promise.all([api('/api/workspaces/'+encodeURIComponent(id)),api('/api/tasks?workspaceId='+encodeURIComponent(id))]);
    if (version !== state.version) return;
    const inspection=tasks.find(task=>task.kind==='inspect'&&task.status==='completed');
    const latest = tasks.find(t=>t.kind==='inspect')?.params;
    const screened = tasks.find(t=>['inspect','export'].includes(t.kind)&&snapshotScope(t.params)==='screened')?.params || {};
    const options=latest||screened;
    const criteria=workspace.prefilter||{groups:prefilterGroups(screened).map(normalizePrefilterGroup)};
    state.workspace={...workspace,prefilter:criteria}; state.tasks=tasks; state.active=tasks.find(t=>['running','cancelling'].includes(t.status)) || null;
    const filter=tasks.find(t=>t.id===workspace.activeFilter) || tasks.find(t=>t.kind==='filter');
    setResearchQuestionInputs(filter?.params);
    setExtractionInputs(tasks.find(t=>t.kind==='extract')?.params);
    state.starting=false; state.autoDownload=null; state.visible=100; state.list='scored'; state.discoveryVisible=100;
    $('discovery-search').value=''; $('title-search').value='';
    state.prefilterVisible=100;state.prefilterList='included';state.savingPrefilter=false;state.prefilterError='';$('prefilter-search').value='';
    state.savingScope=false;state.scopeError='';
    state.inspection=null;state.inspectionLoading=null;state.inspectionError='';
    state.prefilterVenues=[];state.prefilterVenueCollection=null;
    $('inspection-scope').value=latest?snapshotScope(latest):'imported';
    $('relevance-threshold').value=String(screened.relevanceThreshold ?? 0);
    setPrefilterInputs(criteria);
    collectPrefilterVenues();
    $('strict-pagination').checked=!!options.strictPagination;
    $('refresh-export-metadata').checked=!!options.refreshMetadata;
    $('workspace-select').value=id; $('history-panel').hidden=true;
    try { localStorage.setItem('paper-atlas-v2-workspace',id); } catch {}
    render();
    if(inspection)loadInspection(inspection.id,version);
    if (state.active) monitor(state.active.id,version);
  } finally {
    if(version===state.version){state.workspaceRequest=false;render();}
  }
}
async function monitor(id, version=state.version, previousProgress={}) {
  if (version !== state.version) return;
  try {
    const task = await api('/api/tasks/'+encodeURIComponent(id));
    if (version !== state.version || task.id !== id || task.workspaceId !== state.workspace?.id) return;
    replaceTask(task); renderTasks();
    const running=['running','cancelling'].includes(task.status);
    const {done, saved} = task.progress;
    if (done !== previousProgress.done || saved !== previousProgress.saved || !running) await refreshWorkspace(version);
    if (version !== state.version) return;
    if (running) state.pollTimer=setTimeout(()=>monitor(id,version,task.progress),1200);
    else {
      render(); await loadWorkspaces(version);
      if (version !== state.version) return;
      notice(`${kindNames[task.kind]}${statusNames[task.status]}${task.error?'：'+task.error:task.warnings.length?'；存在数据缺失，请查看说明。':'。'}`);
      if(task.kind==='inspect'&&task.status==='completed')await loadInspection(task.id,version);
      if(version!==state.version)return;
      if (task.kind==='export' && task.status==='completed' && state.autoDownload===id) {
        state.autoDownload=null;
        const anchor=document.createElement('a'); anchor.href='/api/exports/'+encodeURIComponent(id); anchor.download='paper-atlas-v2.zip'; anchor.click();
      }
    }
  } catch(error) {
    if(version!==state.version) return;
    notice('读取进度失败：'+error.message+'；稍后重试。');
    state.pollTimer=setTimeout(()=>monitor(id,version,previousProgress),3000);
  }
}
async function runAction(kind, body={}) {
  if (busy() || !state.workspace) return;
  const version=state.version, id=state.workspace.id;
  state.starting=true; render();
  try {
    const task=await api(`/api/workspaces/${encodeURIComponent(id)}/${kind}`,body);
    if(version!==state.version||task.kind!==kind||task.workspaceId!==id) return;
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
  for(const [key,id] of Object.entries({label:'paper-label',paperId:'paper-id',url:'paper-url',abstract:'paper-abstract',citationCount:'paper-citation',date:'paper-date',venue:'paper-venue'})) if($(id).value!=='') paper[key]=$(id).value;
  await runAction('import',{papers:[paper]});
};
$('csv-form').onsubmit=async event=>{
  event.preventDefault(); const file=$('csv-file').files[0];
  if(!file) return notice('请选择 CSV 文件。');
  if(file.size>5_000_000) return notice('CSV 文件最大 5 MB。');
  try{await runAction('import',{csv:decodeCSV(await file.arrayBuffer())});}catch(error){notice(error.message);}
};
$('discover').onclick=()=>runAction('discover');
$('refresh-imported').onclick=()=>runAction('refresh');
$('filter-form').onsubmit=event=>{
  event.preventDefault();
  try{if(JSON.stringify(prefilterFilters())!==JSON.stringify(appliedPrefilter()))return notice('请先应用预筛选条件。');}catch(error){return notice(error.message);}
  let researchQuestion;
  try{researchQuestion=researchQuestionInputs();}catch(error){return notice(error.message);}
  const concurrency=Number($('concurrency').value),judgmentsPerPaper=Number($('judgments').value);
  if(!Number.isInteger(concurrency)||concurrency<1||concurrency>16||!Number.isInteger(judgmentsPerPaper)||judgmentsPerPaper<1||judgmentsPerPaper>16) return notice('并行论文数和每篇判定次数必须是 1–16 的整数。');
  return runAction('filter',{researchQuestion,model:$('model').value,effort:$('effort').value||'default',concurrency,judgmentsPerPaper,
    sourceId:$('filter-source').value,direction:$('filter-direction').value||'all'});
};
$('complete-graph').onclick=()=>{
  try {
    const {paperScope,strictPagination,refreshMetadata,relevanceThreshold}=inspectionParams();
    if(paperScope==='screened'&&JSON.stringify(prefilterFilters())!==JSON.stringify(appliedPrefilter()))return notice('请先应用预筛选条件。');
    return runAction('inspect',{paperScope,strictPagination,refreshMetadata,relevanceThreshold});
  } catch(error) { return notice(error.message); }
};
$('export').onclick=()=>{
  if(busy()||!state.workspace)return;
  if(!inspectionMatches()||state.inspectionLoading||state.inspectionError)return notice('请先按当前条件补全引用图并载入查验结果。');
  if(inspectionScope()==='screened'&&JSON.stringify(prefilterFilters())!==JSON.stringify(appliedPrefilter()))return notice('请先应用预筛选条件。');
  return runAction('export',{inspectionId:state.inspection.taskId});
};
$('inspection-select').onchange=()=>loadInspection($('inspection-select').value);
$('retry-inspection').onclick=()=>loadInspection($('inspection-select').value);
$('extract-check-login').onclick=checkCodexStatus;
$('extract-inspection').onchange=()=>{state.extractInspectionId=$('extract-inspection').value;renderExtraction();};
$('extract-instruction-file').onchange=renderExtraction;
$('extract-form').onsubmit=event=>{
  event.preventDefault();
  const file=$('extract-instruction-file').files[0];
  if(!file)return notice('请上传任务说明文件。');
  if(!/\.(pdf|md|txt)$/i.test(file.name))return notice('任务说明文件仅支持 PDF、Markdown（.md）和纯文本（.txt）。');
  if(!file.size||file.size>20*1024*1024)return notice('任务说明文件不能为空或超过 20 MiB。');
  const upload=new FormData();
  upload.append('params',JSON.stringify({
    inspectionId:$('extract-inspection').value,
    model:$('extract-model').value.trim(),effort:$('extract-effort').value,concurrency:$('extract-concurrency').valueAsNumber
  }));
  upload.append('instructions',file);
  return runAction('extract',upload);
};
$('relevance-threshold').oninput=render;
$('inspection-scope').onchange=()=>{state.extractInspectionId='';render();};
$('inspect-screened').onclick=()=>{
  $('inspection-scope').value='screened';
  $('inspection-scope').onchange();
  selectModule('export',{focus:true});
};
$('export-edit-threshold').onclick=()=>{selectModule('filter');$('relevance-threshold').focus();};
const prefilterChanged=()=>{state.prefilterError='';state.prefilterVisible=100;render();};
setPrefilterInputs(defaultPrefilter());
$('add-prefilter-group').onclick=()=>{
  if(busy()||!state.workspace)return;
  appendPrefilterGroup();prefilterChanged();
  $(prefilterInputId('min-citations',state.prefilterGroupIds.at(-1))).focus();
};
$('collect-prefilter-venues').onclick=()=>{
  if(busy()||!state.workspace)return;
  collectPrefilterVenues();render();
};
$('prefilter-form').onsubmit=async event=>{
  event.preventDefault();if(busy()||!state.workspace)return;
  let criteria;try{criteria=prefilterFilters();}catch(error){state.prefilterError=error.message;render();return;}
  const id=state.workspace.id,version=state.version;
  state.savingPrefilter=true;state.prefilterError='';render();
  try{
    const workspace=await api('/api/workspaces/'+encodeURIComponent(id)+'/prefilter',criteria);
    if(version!==state.version||state.workspace?.id!==id)return;
    state.workspace=workspace;notice('预筛选条件已应用，AI 只处理当前范围内保留的论文。');
  }catch(error){if(version===state.version)state.prefilterError='应用失败：'+error.message;}
  finally{if(version===state.version){state.savingPrefilter=false;render();}}
};
$('reset-prefilter').onclick=()=>{if(busy())return;setPrefilterInputs({...defaultPrefilter(),includeImported:$('include-imported').checked});prefilterChanged();};
$('include-imported').onchange=async()=>{
  if(busy()||!state.workspace){$('include-imported').checked=appliedPrefilter().includeImported;return;}
  const id=state.workspace.id,version=state.version,includeImported=$('include-imported').checked;
  const criteria={includeImported};
  state.savingScope=true;state.scopeError='';state.prefilterVisible=100;render();
  try{
    const workspace=await api('/api/workspaces/'+encodeURIComponent(id)+'/prefilter',criteria);
    if(version!==state.version||state.workspace?.id!==id)return;
    state.workspace=workspace;
    $('include-imported').checked=workspace.prefilter?.includeImported??includeImported;
    collectPrefilterVenues();
  }catch(error){
    if(version===state.version){$('include-imported').checked=appliedPrefilter().includeImported;state.scopeError='保存筛选范围失败：'+error.message;}
  }finally{if(version===state.version){state.savingScope=false;render();}}
};
for(const id of ['filter-edit-prefilter','export-edit-prefilter'])$(id).onclick=()=>selectModule('prefilter',{focus:true});
$('prefilter-result-tabs').onclick=event=>{const button=event.target.closest('[data-prefilter-list]');if(button){state.prefilterList=button.dataset.prefilterList;state.prefilterVisible=100;render();}};
$('prefilter-search').oninput=()=>{state.prefilterVisible=100;render();};
$('prefilter-more').onclick=()=>{state.prefilterVisible+=100;render();};
for(const id of ['refresh-export-metadata','strict-pagination'])$(id).onchange=render;
$('filter-source').onchange=render;
$('filter-direction').onchange=render;
$('result-tabs').onclick=event=>{const button=event.target.closest('[data-list]');if(button){state.list=button.dataset.list;state.visible=100;renderLibrary();}};
$('title-search').oninput=()=>{state.visible=100;renderLibrary();};
$('show-more').onclick=()=>{state.visible+=100;renderLibrary();};
$('discovery-search').oninput=()=>{state.discoveryVisible=100;renderDiscovery();};
$('discovery-more').onclick=()=>{state.discoveryVisible+=100;renderDiscovery();};
$('module-tabs').onclick=event=>{
  const tab=event.target.closest('[data-module]');
  if(tab) selectModule(tab.dataset.module);
};
$('module-tabs').onkeydown=event=>{
  const tab=event.target.closest('[data-module]');
  if(!tab || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  event.preventDefault();
  const current=modules.indexOf(tab.dataset.module);
  const index=event.key==='Home'?0:event.key==='End'?modules.length-1:(current+(event.key==='ArrowRight'?1:-1)+modules.length)%modules.length;
  selectModule(modules[index],{focus:true});
};
window.addEventListener('hashchange',()=>selectModule(moduleFromHash(),{updateHash:false}));
$('workspace-select').onchange=async()=>{try{await openWorkspace($('workspace-select').value);}catch(error){notice(error.message);}};
$('new-workspace').onclick=async()=>{
  if(state.deletingWorkspace || state.workspaceRequest || state.savingPrefilter)return;
  state.workspaceRequest=true;render();
  try {const workspace=await api('/api/workspaces',{name:$('workspace-name').value||'论文工作区'});await loadWorkspaces();await openWorkspace(workspace.id);notice('已创建新的工作区。');}catch(error){notice(error.message);}finally{state.workspaceRequest=false;render();}
};
$('delete-workspace').onclick=()=>{
  if(!state.workspace || busy() || $('workspace-select').value!==state.workspace.id)return;
  state.deleteWorkspaceId=state.workspace.id;
  $('delete-workspace-name').textContent=state.workspace.name;
  $('delete-workspace-error').textContent='';
  $('delete-workspace-dialog').showModal();
};
$('cancel-delete-workspace').onclick=()=>{
  if(state.deletingWorkspace)return;
  state.deleteWorkspaceId=null;
  $('delete-workspace-dialog').close();
};
$('delete-workspace-dialog').oncancel=event=>{
  if(state.deletingWorkspace)event.preventDefault();
  else state.deleteWorkspaceId=null;
};
$('delete-workspace-form').onsubmit=async event=>{
  event.preventDefault();
  const id=state.deleteWorkspaceId, name=state.workspace?.name;
  if(!id || busy())return;
  if(state.workspace?.id!==id){$('delete-workspace-error').textContent='当前工作区已变化，请关闭后重新选择。';return;}
  state.deletingWorkspace=true;
  ++state.version;
  if(state.pollTimer)clearTimeout(state.pollTimer);
  state.autoDownload=null;
  $('delete-workspace-error').textContent='';render();
  let deleted=false;
  try{
    const result=await api('/api/workspaces/'+encodeURIComponent(id)+'/delete',{});
    deleted=true;
    $('delete-workspace-dialog').close();state.deleteWorkspaceId=null;
    state.workspace=null;state.tasks=[];state.active=null;state.history=[];state.editId=null;
    state.inspection=null;state.inspectionLoading=null;state.inspectionError='';
    setExtractionInputs();
    $('history-panel').hidden=true;$('history-list').innerHTML='';
    try{localStorage.removeItem('paper-atlas-v2-workspace');}catch{}
    render();
    let workspaces=await loadWorkspaces(), replacement=false;
    if(!workspaces.length){
      const workspace=await api('/api/workspaces',{name:'论文工作区'});
      workspaces=await loadWorkspaces();replacement=true;
      await openWorkspace(workspace.id);selectModule('import');
    }else await openWorkspace(workspaces[0].id);
    notice(`已删除工作区「${name}」。${replacement?'已创建空白工作区。':'已切换到「'+state.workspace.name+'」。'}${result.warnings?.length?' '+result.warnings.join('；'):''}`);
  }catch(error){
    if(deleted)notice('工作区已删除，但加载其它工作区失败：'+error.message+'。可刷新页面或创建新工作区。');
    else {
      $('delete-workspace-error').textContent='删除失败：'+error.message;
      try{await openWorkspace(id);}catch{}
    }
  }finally{state.deletingWorkspace=false;render();}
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
async function showHistory(){
  if(!state.workspace)return;
  const version=state.version, id=state.workspace.id;
  selectModule('filter');
  const history=await api('/api/tasks?workspaceId='+encodeURIComponent(id)+'&kind=filter');
  if(version!==state.version || state.workspace?.id!==id)return;
  state.history=history;
  $('history-panel').hidden=false;
  $('history-list').innerHTML=state.history.slice(0,30).map(task=>`<article class="paper"><h3>${esc(researchQuestionTitle(task.params))}</h3><div class="meta">${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.params.model)} · ${esc(statusNames[task.status])}<br>thinking ${esc(task.params.effort||'default')} · 并行 ${task.params.concurrency||1} 篇 · 每篇 ${task.params.judgmentsPerPaper||1} 次${task.stats?`<br>完成 ${task.stats.finished}/${task.stats.total} 篇 · 已评分 ${task.stats.scored ?? task.stats.finished-task.stats.failed} · 失败或未完成 ${task.stats.failed}`:''}</div>${researchQuestionDetails(task.params)}${task.params.prefilter?`<p class="meta">本次预筛选：${esc(prefilterSummary(task.params.prefilter))}</p>`:''}<div class="task-actions"><button class="secondary" data-restore-task="${esc(task.id)}" ${busy()||['running','cancelling'].includes(task.status)?'disabled':''}>恢复此筛选结果</button>${['failed','cancelled','interrupted','partial'].includes(task.status)?`<button class="secondary" data-resume-task="${esc(task.id)}" ${busy()?'disabled':''}>继续 / 重试</button>`:''}<button class="secondary danger" data-delete-task="${esc(task.id)}">删除历史</button></div></article>`).join('')||'<p>暂无筛选历史。</p>';
  $('history-panel').scrollIntoView({behavior:'smooth'});
}
$('open-history').onclick=()=>showHistory().catch(error=>notice(error.message));
$('close-history').onclick=()=>{$('history-panel').hidden=true;};
function openMetadata(paperId){
  const paper=state.workspace?.papers[paperId];if(!paper||busy())return;
  state.editId=paperId;$('metadata-paper-id').textContent=paperId;
  for(const [id,key] of Object.entries({'edit-label':'label','edit-title':'title','edit-url':'url','edit-abstract':'abstract','edit-citation':'citationCount','edit-date':'date','edit-venue':'venue'})) $(id).value=paper[key]??'';
  $('metadata-dialog').showModal();
}
$('close-metadata').onclick=()=>{$('metadata-dialog').close();};
$('metadata-form').onsubmit=async event=>{
  event.preventDefault();const values={};
  for(const [id,key] of Object.entries({'edit-label':'label','edit-title':'title','edit-url':'url','edit-abstract':'abstract','edit-citation':'citationCount','edit-date':'date','edit-venue':'venue'}))values[key]=$(id).value;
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
    if(d.matchRow||d.ignoreRow){await api(`/api/workspaces/${encodeURIComponent(state.workspace.id)}/resolve`,{rowId:d.matchRow||d.ignoreRow,paperId:d.paperId,ignore:!!d.ignoreRow});await refreshWorkspace();notice('导入匹配已更新。');}
    if(d.cancelTask){await api('/api/tasks/'+encodeURIComponent(d.cancelTask)+'/cancel',{});notice('已请求取消，已完成的数据会保留。');}
    if(d.resumeTask){
      if(busy())return;
      const version=state.version, workspaceId=state.workspace?.id;
      state.starting=true;render();
      try {
        const task=await api('/api/tasks/'+encodeURIComponent(d.resumeTask)+'/resume',{});
        if(version!==state.version||task.workspaceId!==workspaceId||task.id!==d.resumeTask)return;
        replaceTask(task);selectModule(taskModule(task.kind));
        if(task.kind==='export')state.autoDownload=task.id;
        monitor(task.id,version);
      } catch(error) { if(version===state.version)notice(error.message); }
      finally { if(version===state.version){state.starting=false;render();} }
    }
    if(d.restoreTask){const version=state.version;const workspace=await api('/api/tasks/'+encodeURIComponent(d.restoreTask)+'/restore',{});if(version!==state.version)return;state.workspace=workspace;const task=state.history.find(t=>t.id===d.restoreTask);if(task){setResearchQuestionInputs(task.params);$('model').value=task.params.model;$('effort').value=task.params.effort||'default';$('concurrency').value=task.params.concurrency||1;$('judgments').value=task.params.judgmentsPerPaper||1;}$('history-panel').hidden=true;state.list='scored';render();notice('已恢复筛选结果。');}
    if(d.deleteTask){
      await api('/api/tasks/'+encodeURIComponent(d.deleteTask)+'/delete',{});
      if(state.active?.id===d.deleteTask){if(state.pollTimer)clearTimeout(state.pollTimer);state.active=null;state.starting=false;}
      state.tasks=state.tasks.filter(task=>task.id!==d.deleteTask);
      await refreshWorkspace();await showHistory();notice('筛选历史及其当前评分已删除。论文保留，导入论文按当前全局选项处理。');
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
selectModule(moduleFromHash(),{updateHash:false});
initialize();
