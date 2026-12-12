const $ = id => document.getElementById(id);
const state = {workspace:null, tasks:[], active:null, starting:false, version:0, list:'scored', visible:100,
  pollTimer:null, autoDownload:null, editId:null, history:[], savingSettings:false, settingsEdited:false,
  module:'import', discoveryVisible:100, deletingWorkspace:false, deleteWorkspaceId:null, workspaceRequest:false,
  prefilterList:'included', prefilterVisible:100, savingPrefilter:false, prefilterError:'', prefilterGroupIds:[], nextPrefilterGroupId:0,
  savingScope:false, scopeError:'', prefilterVenues:[], prefilterVenueCollection:null, prefilterVenueSelections:{},
  inspection:null, inspectionLoading:null, inspectionError:'', graphView:null,
  directReview:false, filterTaskId:'', scorePreview:null, scoreRequest:null, scoreError:'', codexStatus:null, checkingCodex:false};
const statusNames = {running:'正在进行', cancelling:'正在取消', completed:'已完成', partial:'需要确认或存在失败', failed:'失败', cancelled:'已取消', interrupted:'已中断'};
const kindNames = {import:'导入论文', refresh:'更新论文数据', discover:'搜索引用', filter:'AI 筛选', inspect:'补全引用图', export:'导出 ZIP', extract:'文献抽取'};
const importPhaseNames = {metadata:'补齐论文信息', authors:'查询作者被引量'};
const modules = ['import','expand','export'];
const stepPages = {add:'import',discover:'import',prefilter:'expand',filter:'expand',inspect:'export',extract:'export',package:'export'};
const expansionModules = Object.keys(stepPages);
const taskModule = kind => ({import:'add',refresh:'add',export:'package'})[kind] || kind;
const fieldNames = {label:'简称', title:'标题', url:'链接', paperId:'paperId', abstract:'摘要', citationCount:'被引量', date:'论文日期', authors:'作者', venue:'发表来源（venue）'};
const researchQuestionFields = [
  ['summary','filter-query','Survey 核心问题（一句话）'],
  ['inclusionCriteria','filter-inclusion','核心准入条件'],
  ['nonCoreCriteria','filter-non-core','不作为核心纳入条件'],
  ['boundaryPrinciples','filter-boundaries','边界原则']
];
function researchQuestionInputs() {
  const question = {title:$('filter-title').value.trim(),...Object.fromEntries(researchQuestionFields.map(([key,id])=>[key,$(id).value.trim()]))};
  if(!question.title)throw Error('请填写研究问题题目 / 标签。');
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
  const child = expansionModules.includes(kind), page = child ? stepPages[kind] : kind;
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
  if(page==='export'&&$('inspect-module').open)state.graphView?.resize();
}
function renderModuleTabs(groups) {
  const retained=groups.scored.length+groups.failed.length+groups.pending.length;
  const discovered = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported).length;
  const labels = {
    import:`${groups.imported.length} 篇导入 · ${discovered} 篇发现`,
    add:`${groups.imported.length} 篇导入`,
    expand:`${retained} 篇保留 · ${groups.scored.length} 篇已评分`,
    discover:`${discovered} 篇发现`,
    prefilter:`${retained} 篇保留`,
    filter:`${groups.scored.length} 篇已评分`,
    export:state.inspection ? `${state.inspection.papers.length} 篇已查验` : '选择论文范围',
    package:taskFor('export')?.status==='completed'?`上次导出 ${taskFor('export').stats?.papers??0} 篇`:'尚未导出',
    inspect:taskFor('inspect')?.status === 'completed' ? `${taskFor('inspect').stats?.papers ?? 0} 篇可查验` : '尚未补全引用图',
    extract:taskFor('extract') ? `上次抽取 ${taskFor('extract').stats?.extracted ?? 0} 篇` : '尚未抽取'
  };
  for (const [kind,label] of Object.entries(labels)) {
    const matches=t=>taskModule(t.kind)===kind||stepPages[taskModule(t.kind)]===kind;
    const task = state.active&&matches(state.active)?state.active:state.tasks.find(matches);
    const status = $(kind+(expansionModules.includes(kind)?'-summary-status':'-tab-status'));
    const taskLabel = modules.includes(kind) && task ? kindNames[task.kind]+' · ' : '';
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
function rate(paper) {
  const verdict = paper.assessment;
  if (typeof verdict?.relevance === 'number') return verdict.relevance;
  if (verdict?.votes?.valid > 0) return verdict.votes.relevant / verdict.votes.valid;
  return typeof verdict?.relevant === 'boolean' && !verdict.error ? Number(verdict.relevant) : null;
}
const percent = value => value === null ? '—' : `${Number((100 * value).toFixed(1))}%`;
function lists() {
  const papers = Object.values(state.workspace?.papers || {});
  const scope=filterCandidates().map(p=>p.assessment&&p.assessment.taskId!==(state.workspace.activeFilter||undefined)?
    {...p,assessment:null}:p);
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
const normalizePrefilter = (criteria={}) => ({screeningScope:criteria.screeningScope??'imported',sourceId:criteria.sourceId??'',
  direction:criteria.direction??'all',groups:prefilterGroups(criteria).map(normalizePrefilterGroup)});
const appliedPrefilter = () => normalizePrefilter(state.workspace?.prefilter);
const inScreeningScope = (paper,filters) => paper.imported || (filters?.screeningScope==='expanded' && paper.sources?.length);
const prefilterScope = filters => Object.values(state.workspace?.papers || {}).filter(p=>inScreeningScope(p,filters));
const prefilterInputId = (name, id) => id===0 ? name : `${name}-${id}`;
const prefilterScopeInputs = () => ({screeningScope:$('screening-scope').value,sourceId:$('prefilter-source').value,
  direction:$('prefilter-direction').value});
function prefilterFilters() {
  return {...prefilterScopeInputs(),groups:state.prefilterGroupIds.map((id,index)=>{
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
function renderPrefilterSources(sourceId=$('prefilter-source').value) {
  const ids=state.workspace?.importedIds || [], papers=state.workspace?.papers;
  $('prefilter-source').innerHTML='<option value="">全部导入论文</option>'+ids.map(id=>
    `<option value="${esc(id)}">${esc(papers?.[id]?.label || id)}</option>`).join('');
  $('prefilter-source').value=ids.includes(sourceId)?sourceId:'';
}
function setPrefilterInputs(criteria) {
  $('screening-scope').value=criteria.screeningScope??'imported';
  renderPrefilterSources(criteria.sourceId??'');
  $('prefilter-direction').value=criteria.direction??'all';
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
  const scope=prefilterScopeInputs();
  const papers=prefilterScope(scope).filter(p=>!prefilterSourceReasons(p,scope).length);
  const venues=papers.map(p=>(p.venue||'').trim());
  state.prefilterVenues=normalizeVenueSelection(venues.filter(Boolean));
  state.prefilterVenueCollection={papers:papers.length,missing:venues.filter(value=>!value).length};
  for(const id of state.prefilterGroupIds)renderVenueOptions(id);
}
function renderPrefilterControls() {
  $('add-prefilter-group').disabled=busy()||!state.workspace;
  $('collect-prefilter-venues').disabled=busy()||!state.workspace;
  const collected=state.prefilterVenueCollection;
  $('prefilter-venue-status').textContent=collected?`上次从当前全局范围的 ${collected.papers} 篇论文收集到 ${state.prefilterVenues.length} 个 venue；${collected.missing} 篇未提供 venue。`:'从当前全局范围收集 venue，供各条件组多选。';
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
function prefilterSourceReasons(paper, filters) {
  const {sourceId='',direction='all'}=filters;
  if(paper.imported||(!sourceId&&direction==='all'))return [];
  const sources=(paper.sources||[]).filter(item=>!sourceId||item.paperId===sourceId);
  if(sourceId&&!sources.length)return ['未由所选导入论文发现'];
  if(direction!=='all'&&!sources.some(item=>item.kind===direction))return ['没有所选引用方向的发现记录'];
  return [];
}
function prefilterReasons(paper, filters) {
  const sourceReasons=prefilterSourceReasons(paper,filters);
  if(sourceReasons.length)return sourceReasons;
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
  const filterLevel=$('filter-level').value||'none';
  const settings={filterLevel,includeDiscovered:$('include-discovered').checked,forceIncludeImported:$('force-include-imported').checked};
  if(filterLevel==='prefilter'){
    const criteria=prefilterFilters();
    if(JSON.stringify(criteria)!==JSON.stringify(appliedPrefilter()))throw Error('预筛选条件尚未应用，请先应用或重置草稿。');
  }
  if(filterLevel==='ai'){
    if(!state.filterTaskId)throw Error('请先完成 AI 筛选并选择筛选标题。');
    if(state.scoreError)throw Error(state.scoreError);
    if(state.scorePreview?.taskId!==state.filterTaskId)throw Error('正在载入所选任务的评分…');
    const relevanceThreshold=exportThreshold();
    if(relevanceThreshold===null)throw Error('relevance 阈值必须是 0–1 之间的有限数值。');
    Object.assign(settings,{filterTaskId:state.filterTaskId,relevanceThreshold});
  }
  return settings;
}
function exportPapers(filters, criteria=appliedPrefilter()) {
  if (!filters) { try { filters = exportFilters(); } catch { return []; } }
  return Object.values(state.workspace?.papers || {}).filter(p=>{
    if(p.imported&&filters.forceIncludeImported)return true;
    if(!p.imported&&(!filters.includeDiscovered||!p.sources?.length))return false;
    if(filters.filterLevel==='none')return true;
    if(filters.filterLevel==='prefilter')return inScreeningScope(p,criteria)&&!prefilterReasons(p,criteria).length;
    const score=state.scorePreview?.scores[p.paperId];
    return typeof score==='number'&&score>filters.relevanceThreshold;
  });
}
function inspectionScopeLabel(params) {
  const scope=params.includeDiscovered?'导入 + 引用发现':'仅导入论文';
  const level=params.filterLevel==='ai'?`AI「${params.filterTitle}」 · ${params.filterTaskId?.slice(0,8)} · relevance > ${params.relevanceThreshold}`:
    params.filterLevel==='prefilter'?'通过预筛选':'无筛选';
  return [scope,level,params.forceIncludeImported?'保留全部导入论文':''].filter(Boolean).join(' · ');
}
function exportFilterSummary(params) {
  return [inspectionScopeLabel(params),params.filterLevel==='prefilter'?prefilterSummary(params):'',
    params.refreshMetadata?'已刷新论文信息':''].filter(Boolean).join(' · ');
}
function prefilterSummary(params) {
  const groups=prefilterGroups(params);
  const source=params.sourceId?(state.workspace?.papers?.[params.sourceId]?.label||params.sourceId):'全部导入论文';
  const direction={references:'仅参考文献',citations:'仅引用本文'}[params.direction]||'两个引用方向';
  const conditions=groups.map((group,index)=>{
    const summary=`最少引用量 ${group.minCitations ?? '不限'}；末位作者最少累计引用量 ${group.minLastAuthorCitations ?? '不限'}；日期 ${group.dateFrom || '不限'} 至 ${group.dateTo || '不限'}；${group.allowEmptyDate===false?'排除空日期':'允许空日期'}；${group.requireAbstract?'摘要非空':'摘要不限'}；${group.requirePdf?'PDF provided':'PDF 不限'}；venue ${group.venues?.length?group.venues.join(' / '):'不限'}`;
    return groups.length===1?summary:`条件组 ${index+1}（${summary}）`;
  }).join(' OR（或） ');
  const scope=params.screeningScope==='expanded'?`导入 + 引用发现 · 来源 ${source} · ${direction}`:'仅导入论文';
  return `${scope}；${conditions}`;
}
function filterCandidates() {
  const criteria=appliedPrefilter();
  return prefilterScope(criteria).filter(p=>!prefilterReasons(p,criteria).length);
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
function taskFor(kind) { return state.active?.kind===kind ? state.active : state.tasks.find(task => task.kind === kind); }
function scoreTasks() {
  return state.tasks.filter(t=>t.kind==='filter'&&t.params.researchQuestion?.title&&!['running','cancelling'].includes(t.status));
}
async function loadScores() {
  const taskId=state.filterTaskId, version=state.version, workspaceId=state.workspace?.id;
  if(!taskId||!workspaceId)return;
  const request={taskId,workspaceId};
  state.scoreRequest=request;state.scorePreview=null;state.scoreError='';
  const current=()=>state.scoreRequest===request&&state.version===version&&state.workspace?.id===workspaceId&&state.filterTaskId===taskId;
  try{
    const result=await api('/api/filter-scores/'+encodeURIComponent(taskId)+'?workspaceId='+encodeURIComponent(workspaceId));
    if(!current())return;
    if(result.taskId!==taskId||result.workspaceId!==workspaceId)throw Error('评分与所选任务不匹配。');
    state.scorePreview=result;
  }catch(error){if(current())state.scoreError=error.message;}
  finally{if(current()){state.scoreRequest=null;render();}}
}
function selectScores(taskId) {
  state.filterTaskId=taskId;state.scorePreview=null;state.scoreRequest=null;state.scoreError='';
}
function renderSelection() {
  const level=$('filter-level').value||'none', tasks=scoreTasks();
  $('selection-ai').hidden=level!=='ai';
  $('selection-prefilter').hidden=level!=='prefilter';
  $('selection-help').textContent=({
    none:'直接选取范围内的全部论文，无需预筛选或 AI 评分。',
    prefilter:'按已应用的规则筛选。引用发现论文须在待筛选范围内。直接回顾使用当前元数据，补图后会复核规则。',
    ai:'只使用所选任务已生成的分数，不受后来修改的预筛选条件影响。'
  })[level]+(level!=='none'?' 强制包含会保留未通过筛选的导入论文。':'');
  if(!state.filterTaskId)state.filterTaskId=tasks.find(t=>t.id===state.workspace?.activeFilter)?.id||tasks[0]?.id||'';
  const select=$('filter-task-select');
  const missing=state.filterTaskId&&!tasks.some(task=>task.id===state.filterTaskId);
  select.innerHTML=(missing? `<option disabled value="${esc(state.filterTaskId)}">所选任务不可用，请重新选择</option>`:
    '<option disabled value="">请选择 AI 筛选标题</option>')+tasks.map(task=>
    `<option value="${esc(task.id)}">${esc(task.params.researchQuestion.title)} · ${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.id.slice(0,8))} · ${esc(statusNames[task.status])}</option>`).join('');
  select.value=state.filterTaskId;
  if(level==='ai'&&missing)state.scoreError='所选的 AI 筛选任务不存在或尚未结束，请重新选择。';
  if(level==='ai'&&state.filterTaskId&&!state.scorePreview&&!state.scoreRequest&&!state.scoreError)loadScores();
  $('retry-scores').hidden=missing||!state.scoreError;
  for(const id of ['filter-level','include-discovered','force-include-imported','filter-task-select','relevance-threshold','retry-scores'])$(id).disabled=busy()||!state.workspace;
  let settings, error='';
  try{settings=exportFilters();}catch(e){error=e.message;}
  const papers=settings?exportPapers(settings):[];
  const imports=papers.filter(p=>p.imported).length;
  let summary=`${papers.length} 篇论文 · 导入 ${imports} 篇 · 引用发现 ${papers.length-imports} 篇`;
  const criteria=appliedPrefilter();
  if(settings?.filterLevel==='prefilter'&&criteria.groups.some(group=>group.minLastAuthorCitations!==null)){
    const deferred={...criteria,groups:criteria.groups.map(group=>({...group,minLastAuthorCitations:null}))};
    const pending=exportPapers(settings,deferred).filter(p=>!(p.imported&&settings.forceIncludeImported)&&
      prefilterReasons(p,criteria).length&&(!p.lastAuthor?.authorId||!Number.isSafeInteger(p.lastAuthor.citationCount))).length;
    summary+=` · ${pending} 篇末位作者引用量未知（补图时查询）`;
  }
  if($('refresh-export-metadata').checked)summary+=' · 刷新前预估';
  $('export-count').textContent=error?'':summary;
  $('export-filter-status').textContent=error;
  return error;
}
function inspectionOption(task) {
  return `<option value="${esc(task.id)}">${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.stats?.papers??0)} 篇 · ${esc(inspectionScopeLabel(task.params))}</option>`;
}
function inspectionParams() {
  return {...exportFilters(),strictPagination:$('strict-pagination').checked,refreshMetadata:$('refresh-export-metadata').checked};
}
function inspectionSignature(params) {
  const {filterLevel,forceIncludeImported,includeDiscovered,filterTaskId,relevanceThreshold}=params;
  return JSON.stringify({filterLevel,forceIncludeImported,includeDiscovered,filterTaskId,relevanceThreshold,
    strictPagination:!!params.strictPagination,refreshMetadata:!!params.refreshMetadata,
    criteria:filterLevel==='prefilter'?normalizePrefilter(params):undefined});
}
function inspectionMatches() {
  try{return !!state.inspection&&inspectionSignature(state.inspection.params)===inspectionSignature({...inspectionParams(),...appliedPrefilter()});}catch{return false;}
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
  $('inspection-summary').textContent=state.inspection?`固定于 ${new Date(state.inspection.finalizedAt*1000).toLocaleString()} · ${exportFilterSummary(state.inspection.params)}。与全局设置匹配时，回顾和导出可使用这份名单。`:'';
  const running=taskFor('inspect')&&['running','cancelling'].includes(taskFor('inspect').status);
  $('inspection-status').textContent=running?'正在补全引用图；下方已有图仍为此前的查验结果。':state.inspectionLoading?'正在载入已保存的引用图…':state.inspectionError?'请重新载入引用图后导出。':!state.inspection?'先补全引用图，查验后再导出 ZIP。PDF 在导出 ZIP 时下载。':inspectionMatches()?'引用图已就绪。可查验论文与引用关系，再点击“导出 ZIP”下载清单和 PDF。':'当前条件与图中快照不同，请重新补全引用图后导出。';
}
function renderPackage() {
  const graph=state.inspection;
  const matches=inspectionMatches()&&!state.inspectionError&&!state.inspectionLoading;
  $('package-scope').textContent=matches?
    `将导出当前引用图中的 ${graph.papers.length} 篇论文 · ${inspectionScopeLabel(graph.params)}`:
    state.inspectionLoading?'正在读取引用图…':'请先在「引用图查看」中按全局设置补全引用图，或选择与当前设置一致的查验结果。';
  const finished=t=>t.progress?.finished??t.created;
  const review=matches&&graph.selectionKey&&state.tasks
    .filter(t=>t.kind==='extract'&&t.status==='completed'&&t.selectionKey===graph.selectionKey)
    .sort((a,b)=>finished(b)-finished(a))[0];
  $('package-review').textContent=!matches?'':review?
    `将附上系统文献回顾汇总 paper-atlas-extraction.json · ${new Date(finished(review)*1000).toLocaleString()} · 已抽取 ${review.stats.extracted} 篇${review.params.instructionFile?' · '+review.params.instructionFile.name:''}`:
    '当前设置和论文名单下没有已完成的系统文献回顾。ZIP 仅包含清单、引用关系、BibTeX 和可下载的 PDF。';
  $('go-to-graph').hidden=matches;
  if(matches&&!busy())$('package-summary-status').textContent=review?'可导出 · 含回顾汇总':'可导出 ZIP';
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
  state.directReview=false;
  $('extract-instruction-file').value='';
  $('extract-model').value=params.model??'gpt-6.1-terra';
  $('extract-effort').value=params.effort??'high';
  $('extract-concurrency').value=String(params.concurrency??4);
}
function renderExtraction() {
  const select=$('extract-inspection');
  const graph=inspectionMatches()&&!state.inspectionError?state.inspection:null;
  const snapshot=graph&&!state.directReview?graph:null;
  const papers=snapshot?.papers||exportPapers();
  const available=papers.filter(p=>paperPdfCandidates(p).length).length;
  $('extract-source').hidden=!graph;
  select.innerHTML='<option value="">按全局设置直接回顾（无需补图）</option>'+(graph?
    `<option value="${esc(graph.taskId)}">使用当前引用图的固定名单（${graph.papers.length} 篇）</option>`:'');
  select.value=snapshot?.taskId||'';
  $('extract-inspection-help').textContent=(snapshot?'使用当前引用图的固定名单':'按全局设置直接回顾，无需补图')+
    ` · ${papers.length} 篇论文 · 有 PDF 候选 ${available} 篇。只抽取成功下载的 PDF。`;
  const ready=papers.length>0&&!!state.workspace?.importedIds.length&&!unresolved().length;
  const locked=busy()||!state.workspace||!!state.inspectionLoading;
  const upload=$('extract-instruction-file');
  for(const id of ['extract-instruction-file','extract-model','extract-effort','extract-concurrency'])$(id).disabled=locked;
  select.disabled=locked;
  $('extract').disabled=locked||!ready||!upload.files.length||!state.codexStatus?.ready||state.checkingCodex;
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
function renderTasks(groups=lists()) {
  renderModuleTabs(groups);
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
  $('export-empty').hidden = !!taskFor('inspect');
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
function renderImports(imported=lists().imported) {
  const pending = unresolved();
  $('pending-imports').innerHTML = pending.map(row => `<article class="pending-row"><strong>${esc(row.input.title)}</strong><p>${esc(row.error || '等待补齐论文信息。')}</p>${row.candidates.map(p => `<div class="candidate"><span>${esc(p.title)}<br><small>${esc(p.date || '日期未提供')} · 被引 ${esc(p.citationCount ?? '—')} · ${esc(p.paperId)}</small></span><button class="secondary" data-match-row="${esc(row.id)}" data-paper-id="${esc(p.paperId)}" ${busy()?'disabled':''}>确认此论文</button></div>`).join('')}<form data-fix-row="${esc(row.id)}"><input name="title" aria-label="待匹配论文标题" value="${esc(row.input.title)}" required><input name="paperId" aria-label="待匹配论文 paperId" placeholder="补充 paperId（可选）" value="${esc(row.input.paperId || '')}"><button class="secondary" ${busy()?'disabled':''}>保存并重新匹配</button><button type="button" class="secondary danger" data-ignore-row="${esc(row.id)}" ${busy()?'disabled':''}>移除此待匹配行</button></form></article>`).join('');
  $('import-table-container').hidden = !imported.length;
  $('import-empty').hidden = !!imported.length;
  $('import-table-summary').textContent = `已导入 ${imported.length} 篇不同论文。`;
  $('import-table-body').innerHTML = imported.map((paper,index)=>paperTableRow(paper,index)).join('');
}
function paperCard(paper) {
  const verdict = paper.assessment, score = rate(paper);
  let explanation = '';
  if(paper.imported&&!verdict) explanation = '<div class="verdict">用户导入 · 尚未评分</div>';
  else if (verdict) {
    const votes = verdict.votes || {relevant:Number(verdict.relevant),valid:1,failed:0};
    explanation = `<div class="verdict ${score===null?'failed':''}">${score===null?'评分失败':`relevance ${Number(score.toFixed(4))} · 相关率 ${percent(score)}`}${votes.valid?`（${votes.relevant}/${votes.valid} 次有效判定）`:''}${votes.failed?` · ${votes.failed} 个候选失败`:''}${verdict.complete===false?' · 判定未全部完成，可继续 / 重试':''}<br>${esc(verdict.researchQuestion?.title)} · ${esc(verdict.reason)}</div>`;
  }
  const sourceLabels = paperSourceLabels(paper);
  return `<article class="paper"><div class="paper-top"><div><span class="tag ${!paper.imported&&!verdict?'pending':''}">${paper.imported?'用户导入':score!==null?'已评分':verdict?'评分失败':'引用发现 · 待评分'}</span><h3><a href="${safeLink(paper.url)}" target="_blank" rel="noopener noreferrer">${esc(paper.title || '题名未提供')} ↗</a></h3><div class="paper-id">${esc(paper.paperId)}</div><div class="meta">被引 ${esc(paper.citationCount ?? '—')} · 论文日期 ${esc(paper.date || '未提供')}${paper.label!==paper.title?' · 简称 '+esc(paper.label):''}</div>${paper.metadataMissing.length?`<div class="warning">数据源未提供：${paper.metadataMissing.map(k=>esc(fieldNames[k])).join('、')}</div>`:''}</div><div class="paper-actions"><button class="secondary" data-edit="${esc(paper.paperId)}" ${busy()?'disabled':''}>补充信息</button></div></div><details><summary>Abstract · ${paper.abstract?'查看摘要':'未提供'}</summary><div class="abstract">${esc(paper.abstract || 'Semantic Scholar 未提供摘要。可手动补充；AI 仅能基于已有标题谨慎判断。')}</div></details>${explanation}${sourceLabels.length?`<details class="provenance"><summary>来自 ${new Set(paper.sources.map(s=>s.paperId)).size} 篇导入论文</summary>${sourceLabels.map(esc).join('；')}</details>`:''}</article>`;
}
function renderLibrary(groups=lists()) {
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
  $('prefilter-summary').textContent=error?'请修正预筛选条件。':`${filters.screeningScope==='expanded'?'导入与引用发现':'仅导入论文'} ${papers.length} 篇 → 保留 ${groups.included.length} 篇 · 排除 ${groups.excluded.length} 篇${dirty?'（草稿预览）':'（当前已应用条件）'}。`;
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
  $('delete-workspace').disabled = !state.workspace || busy();
  for (const id of ['workspace-select','workspace-name','new-workspace']) $(id).disabled = state.deletingWorkspace || state.workspaceRequest || state.savingPrefilter || state.savingScope;
  renderPrefilterSources();
  const expanded=$('screening-scope').value==='expanded';
  $('screening-scope').disabled=busy()||!state.workspace;
  for(const id of ['prefilter-source','prefilter-direction'])$(id).disabled=busy()||!expanded||!state.workspace;
  $('scope-status').textContent=state.scopeError||(state.savingScope?'正在保存筛选范围…':
    `共 ${prefilterScope(prefilterScopeInputs()).length} 篇 · 切换后自动保存，预筛选与 AI 共用此范围。`);
  $('prefilter-source-help').textContent=expanded?'来源和引用方向仅限制引用发现论文，应用预筛选条件后保存。':'选择包含引用发现论文的待筛选范围后可用。';
  $('confirm-delete-workspace').disabled = busy();
  $('cancel-delete-workspace').disabled = state.deletingWorkspace;
  let criteria, criteriaError='';
  try{criteria=prefilterFilters();}catch(error){criteriaError=error.message;}
  const dirty=!criteriaError&&JSON.stringify(criteria)!==JSON.stringify(appliedPrefilter());
  const prefilterMessage=criteriaError || (dirty?'预筛选条件尚未应用，请前往预筛选模块点击“应用预筛选条件”。':'');
  $('prefilter-status').textContent=criteriaError||state.prefilterError||(state.savingPrefilter?'正在应用预筛选条件…':dirty?'草稿预览：点击“应用预筛选条件”后用于 AI 和导出。':'已应用当前预筛选条件。');
  $('apply-prefilter').disabled=busy()||!state.workspace||!!criteriaError||!dirty;
  $('reset-prefilter').disabled=busy()||!state.workspace;
  const candidateCount=groups.scored.length+groups.failed.length+groups.pending.length;
  $('filter-prefilter-summary').textContent=prefilterMessage||`已应用预筛选，保留的 ${candidateCount} 篇论文将交给 AI。`;
  $('export-prefilter-summary').textContent=criteriaError?'请先修正预筛选条件。':`${dirty?'预筛选草稿（尚未应用）':'已应用预筛选'}：${prefilterSummary(dirty?criteria:appliedPrefilter())}`;
  $('imported-count').textContent = groups.imported.length;
  $('discovered-count').textContent = Object.values(state.workspace?.papers || {}).filter(p=>!p.imported).length;
  $('scored-count').textContent = groups.scored.length;
  const inspectionError=renderSelection();
  for (const id of ['import-single','import-csv']) $(id).disabled = busy() || !state.workspace;
  $('refresh-imported').disabled = busy() || !state.workspace?.importedIds.length;
  $('discover').disabled = busy() || !ready;
  $('complete-graph').disabled = busy() || !ready || !!inspectionError;
  $('export').disabled = busy() || !ready || !!inspectionError || !inspectionMatches() || !!state.inspectionLoading || !!state.inspectionError;
  for(const id of ['strict-pagination','refresh-export-metadata'])$(id).disabled=busy();
  $('inspect-prefilter').disabled=busy()||!!prefilterMessage||!ready;
  $('inspect-screened').disabled=busy()||!scoreTasks().length;
  renderPrefilterControls();
  $('filter').disabled = busy() || !ready || !!prefilterMessage || !candidateCount;
  for(const id of ['filter-title',...researchQuestionFields.map(([,id])=>id)])$(id).disabled=busy() || !state.workspace;
  renderImports(groups.imported); renderDiscovery(); renderPrefilter(criteria,criteriaError,dirty); renderLibrary(groups); renderTasks(groups);
  renderInspection(); renderExtraction(); renderPackage();
  const exported = taskFor('export');
  $('download-export').hidden = exported?.status !== 'completed';
  $('download-snapshot').hidden = exported?.status !== 'completed' || !exported.snapshot;
  $('last-export-filters').hidden = exported?.status !== 'completed';
  if (exported?.status === 'completed') {
    $('download-export').href = '/api/exports/'+encodeURIComponent(exported.id);
    $('download-export').textContent = `下载上次导出（${inspectionScopeLabel(exported.params)}）`;
    $('last-export-filters').textContent = '上次导出条件：'+exportFilterSummary(exported.params)+(exported.extractionId?' · 已包含系统文献回顾汇总':'');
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
    const latest=tasks.find(t=>t.kind==='inspect');
    const extraction=tasks.find(t=>t.kind==='extract');
    const direct=extraction&&!extraction.params.inspectionId&&(!latest||extraction.created>latest.created);
    const options=(direct?extraction.params.selection:latest?.params)||{};
    const criteria=workspace.prefilter||defaultPrefilter();
    state.workspace={...workspace,prefilter:criteria}; state.tasks=tasks; state.active=tasks.find(t=>['running','cancelling'].includes(t.status)) || null;
    const filter=tasks.find(t=>t.id===workspace.activeFilter) || tasks.find(t=>t.kind==='filter');
    setResearchQuestionInputs(filter?.params);
    setExtractionInputs(extraction?.params);
    if(direct)state.directReview=true;
    state.starting=false; state.autoDownload=null; state.visible=100; state.list='scored'; state.discoveryVisible=100;
    $('discovery-search').value=''; $('title-search').value='';
    state.prefilterVisible=100;state.prefilterList='included';state.savingPrefilter=false;state.prefilterError='';$('prefilter-search').value='';
    state.savingScope=false;state.scopeError='';
    state.inspection=null;state.inspectionLoading=null;state.inspectionError='';
    state.prefilterVenues=[];state.prefilterVenueCollection=null;
    $('filter-level').value=options.filterLevel??'none';
    $('include-discovered').checked=!!options.includeDiscovered;
    $('force-include-imported').checked=!!options.forceIncludeImported;
    $('relevance-threshold').value=String(options.relevanceThreshold??0);
    selectScores(options.filterTaskId||'');
    setPrefilterInputs(criteria);
    collectPrefilterVenues();
    $('strict-pagination').checked=!!latest?.params.strictPagination;
    $('refresh-export-metadata').checked=!!latest?.params.refreshMetadata;
    $('workspace-select').value=id; $('history-panel').hidden=true;
    try { localStorage.setItem('paper-atlas-v3-workspace',id); } catch {}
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
    replaceTask(task);
    if(!['running','cancelling'].includes(task.status)){
      if(task.kind==='filter')selectScores(task.id);
      if(task.kind==='inspect'&&task.status==='completed')state.directReview=false;
    }
    renderTasks();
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
        const anchor=document.createElement('a'); anchor.href='/api/exports/'+encodeURIComponent(id); anchor.download='paper-atlas-v3.zip'; anchor.click();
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
  return runAction('filter',{researchQuestion,model:$('model').value,effort:$('effort').value||'default',concurrency,judgmentsPerPaper});
};
$('complete-graph').onclick=()=>{
  try {
    return runAction('inspect',inspectionParams());
  } catch(error) { return notice(error.message); }
};
$('export').onclick=()=>{
  if(busy()||!state.workspace)return;
  if(!inspectionMatches()||state.inspectionLoading||state.inspectionError)return notice('请先按当前条件补全引用图并载入查验结果。');
  return runAction('export',{inspectionId:state.inspection.taskId});
};
$('inspect-module').ontoggle=()=>{if($('inspect-module').open)state.graphView?.resize();};
$('extract-module').ontoggle=()=>{if($('extract-module').open&&!state.codexStatus)checkCodexStatus();};
$('go-to-graph').onclick=()=>selectModule('inspect',{focus:true});
$('inspection-select').onchange=()=>{state.directReview=false;loadInspection($('inspection-select').value);};
$('retry-inspection').onclick=()=>loadInspection($('inspection-select').value);
$('extract-check-login').onclick=checkCodexStatus;
$('extract-inspection').onchange=()=>{state.directReview=!$('extract-inspection').value;renderExtraction();};
$('extract-instruction-file').onchange=renderExtraction;
$('extract-form').onsubmit=event=>{
  event.preventDefault();
  const file=$('extract-instruction-file').files[0];
  if(!file)return notice('请上传任务说明文件。');
  if(!/\.(pdf|md|txt)$/i.test(file.name))return notice('任务说明文件仅支持 PDF、Markdown（.md）和纯文本（.txt）。');
  if(!file.size||file.size>20*1024*1024)return notice('任务说明文件不能为空或超过 20 MiB。');
  const inspectionId=$('extract-inspection').value;
  if(inspectionId&&(!inspectionMatches()||inspectionId!==state.inspection.taskId||state.inspectionError||state.inspectionLoading))
    return notice('请核对当前全局设置和查验名单。');
  let selection;
  try{selection=inspectionId?{inspectionId}:exportFilters();}catch(error){return notice(error.message);}
  const upload=new FormData();
  upload.append('params',JSON.stringify({
    ...selection,
    model:$('extract-model').value.trim(),effort:$('extract-effort').value,concurrency:$('extract-concurrency').valueAsNumber
  }));
  upload.append('instructions',file);
  return runAction('extract',upload);
};
$('relevance-threshold').oninput=render;
for(const id of ['filter-level','force-include-imported','include-discovered'])$(id).onchange=render;
$('filter-task-select').onchange=()=>{selectScores($('filter-task-select').value);render();};
$('retry-scores').onclick=()=>{selectScores(state.filterTaskId);render();};
function inspectResults(level) {
  $('filter-level').value=level;
  const task=scoreTasks().find(t=>t.id===state.workspace.activeFilter)||scoreTasks()[0];
  if(level==='ai')selectScores(task?.id||'');
  const criteria=level==='ai'?task?.params.prefilter:appliedPrefilter();
  $('include-discovered').checked=criteria?.screeningScope==='expanded';
  $('force-include-imported').checked=false;
  render();selectModule('inspect',{focus:true});
}
$('inspect-screened').onclick=()=>inspectResults('ai');
$('inspect-prefilter').onclick=()=>inspectResults('prefilter');
const prefilterChanged=()=>{state.prefilterError='';state.prefilterVisible=100;render();};
setPrefilterInputs(defaultPrefilter());
for(const id of ['prefilter-source','prefilter-direction'])$(id).onchange=()=>{
  collectPrefilterVenues();prefilterChanged();
};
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
$('reset-prefilter').onclick=()=>{
  if(busy())return;
  setPrefilterInputs({...defaultPrefilter(),screeningScope:$('screening-scope').value});
  collectPrefilterVenues();prefilterChanged();
};
$('screening-scope').onchange=async()=>{
  if(busy()||!state.workspace){$('screening-scope').value=appliedPrefilter().screeningScope;return;}
  const id=state.workspace.id,version=state.version,criteria={screeningScope:$('screening-scope').value};
  state.savingScope=true;state.scopeError='';state.prefilterVisible=100;render();
  try{
    const workspace=await api('/api/workspaces/'+encodeURIComponent(id)+'/prefilter',criteria);
    if(version!==state.version||state.workspace?.id!==id)return;
    state.workspace=workspace;
    $('screening-scope').value=appliedPrefilter().screeningScope;
    collectPrefilterVenues();
  }catch(error){
    if(version===state.version){$('screening-scope').value=appliedPrefilter().screeningScope;state.scopeError='保存筛选范围失败：'+error.message;}
  }finally{if(version===state.version){state.savingScope=false;render();}}
};
for(const id of ['filter-edit-prefilter','export-edit-prefilter'])$(id).onclick=()=>selectModule('prefilter',{focus:true});
$('prefilter-result-tabs').onclick=event=>{const button=event.target.closest('[data-prefilter-list]');if(button){state.prefilterList=button.dataset.prefilterList;state.prefilterVisible=100;render();}};
$('prefilter-search').oninput=()=>{state.prefilterVisible=100;render();};
$('prefilter-more').onclick=()=>{state.prefilterVisible+=100;render();};
for(const id of ['refresh-export-metadata','strict-pagination'])$(id).onchange=render;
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
    try{localStorage.removeItem('paper-atlas-v3-workspace');}catch{}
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
  $('history-list').innerHTML=state.history.slice(0,30).map(task=>`<article class="paper"><h3>${esc(researchQuestionTitle(task.params))}</h3><div class="meta">${esc(new Date(task.created*1000).toLocaleString())} · ${esc(task.params.model)} · ${esc(statusNames[task.status])}<br>thinking ${esc(task.params.effort||'default')} · 并行 ${task.params.concurrency||1} 篇 · 每篇 ${task.params.judgmentsPerPaper||1} 次${task.stats?`<br>完成 ${task.stats.finished}/${task.stats.total} 篇 · 已评分 ${task.stats.scored ?? task.stats.finished-task.stats.failed} · 失败或未完成 ${task.stats.failed}`:''}</div>${researchQuestionDetails(task.params)}${task.params.prefilter?`<p class="meta">本次预筛选：${esc(prefilterSummary({...task.params,...task.params.prefilter}))}</p>`:''}<div class="task-actions"><button class="secondary" data-restore-task="${esc(task.id)}" ${busy()||['running','cancelling'].includes(task.status)?'disabled':''}>恢复此筛选结果</button>${['failed','cancelled','interrupted','partial'].includes(task.status)?`<button class="secondary" data-resume-task="${esc(task.id)}" ${busy()?'disabled':''}>继续 / 重试</button>`:''}<button class="secondary danger" data-delete-task="${esc(task.id)}">删除历史</button></div></article>`).join('')||'<p>暂无筛选历史。</p>';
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
        if(task.kind==='filter')setResearchQuestionInputs(task.params);
        if(task.kind==='export')state.autoDownload=task.id;
        monitor(task.id,version);
      } catch(error) { if(version===state.version)notice(error.message); }
      finally { if(version===state.version){state.starting=false;render();} }
    }
    if(d.restoreTask){const version=state.version;const workspace=await api('/api/tasks/'+encodeURIComponent(d.restoreTask)+'/restore',{});if(version!==state.version||workspace.id!==state.workspace?.id)return;state.workspace=workspace;selectScores(d.restoreTask);const task=state.history.find(t=>t.id===d.restoreTask);if(task){setResearchQuestionInputs(task.params);$('model').value=task.params.model;$('effort').value=task.params.effort||'default';$('concurrency').value=task.params.concurrency||1;$('judgments').value=task.params.judgmentsPerPaper||1;}$('history-panel').hidden=true;state.list='scored';render();notice('已恢复筛选结果。');}
    if(d.deleteTask){
      const version=state.version;
      await api('/api/tasks/'+encodeURIComponent(d.deleteTask)+'/delete',{});
      if(version!==state.version)return;
      if(state.filterTaskId===d.deleteTask)selectScores(d.deleteTask);
      if(state.active?.id===d.deleteTask){if(state.pollTimer)clearTimeout(state.pollTimer);state.active=null;state.starting=false;}
      state.tasks=state.tasks.filter(task=>task.id!==d.deleteTask);
      await refreshWorkspace();await showHistory();notice('筛选历史及其当前评分已删除。论文和已冻结的名单保留。');
    }
  }catch(error){notice(error.message);}
});
async function initialize(){
  try{
    const [config,workspaces]=await Promise.all([api('/api/config'),loadWorkspaces()]);
    $('config').textContent=`OpenAI ${config.openai?'已配置':'未配置'} · Semantic Scholar ${config.semanticScholar?'已配置':'公共接口'}`;
    if(!state.settingsEdited)$('s2-interval').value=String(config.semanticScholarInterval??1.1);
    let selected;try{selected=localStorage.getItem('paper-atlas-v3-workspace');}catch{}
    if(!workspaces.length){const workspace=await api('/api/workspaces',{name:'论文工作区'});await loadWorkspaces();await openWorkspace(workspace.id);}
    else await openWorkspace(workspaces.some(w=>w.id===selected)?selected:workspaces[0].id);
  }catch(error){notice('无法读取工作台：'+error.message);}
}
selectModule(moduleFromHash(),{updateHash:false});
initialize();
