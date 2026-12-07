/* Local citation explorer. Layout is visual only; every edge comes from the server. */
(() => {
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  function model(data) {
    const papers = new Map();
    for (const paper of data.papers || []) if (paper?.paperId && !papers.has(paper.paperId)) papers.set(paper.paperId, paper);
    const nodes = [...papers.values()].map((paper, index) => {
      const angle = index * 2.3999632297, radius = Math.sqrt(index) * 43;
      return {id:paper.paperId, paper, x:Math.cos(angle)*radius, y:Math.sin(angle)*radius, vx:0, vy:0,
        incoming:new Set(), outgoing:new Set(), neighbors:new Set()};
    });
    const byId = new Map(nodes.map(node => [node.id, node])), seen = new Set(), edges = [];
    for (const edge of data.edges || []) {
      const source = byId.get(edge.source), target = byId.get(edge.target), key = JSON.stringify([edge.source, edge.target]);
      if (!source || !target || source === target || seen.has(key)) continue;
      seen.add(key); edges.push({source, target});
      source.outgoing.add(target.id); target.incoming.add(source.id);
      source.neighbors.add(target.id); target.neighbors.add(source.id);
    }
    const years = nodes.map(node => Number((node.paper.date || '').slice(0,4))).filter(year => year > 0);
    const minYear = years.length ? Math.min(...years) : null, maxYear = years.length ? Math.max(...years) : null;
    const maxCitations = Math.max(1, ...nodes.map(node => Math.max(0, Number(node.paper.citationCount) || 0)));
    for (const node of nodes) {
      const year = Number((node.paper.date || '').slice(0,4));
      const t = year > 0 ? (maxYear === minYear ? 1 : (year-minYear)/(maxYear-minYear)) : null;
      node.color = t === null ? '#889b98' : `rgb(${Math.round(182-156*t)},${Math.round(211-109*t)},${Math.round(208-108*t)})`;
      node.radius = 6 + 12 * Math.sqrt(Math.log1p(Math.max(0, Number(node.paper.citationCount) || 0)) / Math.log1p(maxCitations));
      const author = node.paper.firstAuthor?.name || node.paper.authors?.[0]?.name || '';
      node.label = author ? `${author.trim().split(/\s+/).at(-1)}${year > 0 ? ', '+year : ''}` : node.paper.label || node.paper.title || node.id;
    }
    return {nodes, byId, edges, minYear, maxYear};
  }
  function layoutStep(graph, heat) {
    const cells = new Map(), cellSize = 100;
    for (const node of graph.nodes) {
      const key = Math.floor(node.x/cellSize)+','+Math.floor(node.y/cellSize);
      if (!cells.has(key)) cells.set(key, []);
      cells.get(key).push(node);
      node.vx -= node.x * .0008 * heat; node.vy -= node.y * .0008 * heat;
    }
    for (const node of graph.nodes) {
      const cx = Math.floor(node.x/cellSize), cy = Math.floor(node.y/cellSize);
      for (let dx=-1; dx<=1; dx++) for (let dy=-1; dy<=1; dy++) for (const other of cells.get((cx+dx)+','+(cy+dy)) || []) {
        if (node === other) continue;
        let x = node.x-other.x, y = node.y-other.y;
        if (Math.abs(x)+Math.abs(y) < .001) {x=.1; y=.1;}
        const distance = Math.max(25, x*x+y*y), force = Math.min(3, 1400/distance)*heat;
        node.vx += x/Math.sqrt(distance)*force; node.vy += y/Math.sqrt(distance)*force;
      }
    }
    for (const {source, target} of graph.edges) {
      const x=target.x-source.x, y=target.y-source.y, distance=Math.hypot(x,y) || 1;
      const force=(distance-100)*.012*heat/Math.sqrt(Math.max(source.neighbors.size,target.neighbors.size,1));
      source.vx += x/distance*force; source.vy += y/distance*force;
      target.vx -= x/distance*force; target.vy -= y/distance*force;
    }
    for (const node of graph.nodes) {
      node.vx=clamp(node.vx*.72,-12,12); node.vy=clamp(node.vy*.72,-12,12);
      if (!node.pinned) {node.x+=node.vx; node.y+=node.vy;}
    }
  }
  class PaperGraph {
    static model = model;
    static layoutStep = layoutStep;
    constructor(host, options={}) {
      this.host=host; this.options=options; this.graph=model({}); this.selected=null; this.query=''; this.visible=80;
      this.view={x:0,y:0,scale:1}; this.width=800; this.height=560; this.autoFit=true; this.focused=false;
      host.innerHTML=`<div class="graph-heading"><div><h3>引用关系图</h3><p id="graph-count" class="meta"></p></div><span class="tag">本次查验快照</span></div>
        <p class="meta graph-explanation">连线表示真实引用，箭头从引用方指向被引方。布局距离仅用于阅读；孤立节点也保留在名单中。</p>
        <div class="graph-workbench">
          <aside class="graph-list-pane" aria-label="图中论文列表"><label>查找论文<input id="graph-search" type="search" placeholder="标题、简称或作者…"></label>
            <p id="graph-list-count" class="meta"></p><div id="graph-paper-list" class="graph-paper-list"></div><button id="graph-more" class="secondary" hidden>显示更多论文</button></aside>
          <section class="graph-map-pane" aria-label="引用图交互区"><div class="graph-toolbar" role="group" aria-label="引用图操作">
            <button type="button" id="graph-zoom-in" class="secondary" aria-label="放大引用图">＋</button><button type="button" id="graph-zoom-out" class="secondary" aria-label="缩小引用图">−</button>
            <button type="button" id="graph-fit" class="secondary">适应画布</button><button type="button" id="graph-clear" class="secondary">全图</button>
            <label><input id="graph-labels" type="checkbox" checked>标签</label><label><input id="graph-neighbors" type="checkbox">仅看相邻</label></div>
            <div id="graph-plot" class="graph-plot"><canvas id="citation-canvas" tabindex="0" role="img" aria-label="论文引用关系图。可通过左侧列表用键盘选择论文；方向键平移，加减键缩放，Home 适应画布，Escape 取消选择。"></canvas>
              <div id="graph-tooltip" class="graph-tooltip" hidden></div><div id="graph-no-nodes" class="graph-no-nodes" hidden>本次条件下没有入选论文。可调整条件后重新补全引用图。</div></div>
            <div class="graph-legend"><span><i class="graph-origin-dot"></i>导入论文</span><span>节点大小：论文被引量</span><span id="graph-years"></span><span>选中节点：橙色为引用了，蓝色为被引用</span></div>
            <p class="meta graph-help">滚轮或按钮缩放 · 拖动画布平移 · 拖动节点调整位置 · 点击论文查看详情</p>
          </section>
          <aside id="graph-detail" class="graph-detail" aria-label="选中论文详情"></aside>
        </div><p id="graph-selection-status" class="meta" role="status" aria-live="polite"></p>`;
      this.find=id=>host.querySelector('#'+id); this.canvas=this.find('citation-canvas'); this.ctx=this.canvas.getContext('2d');
      this.find('graph-search').oninput=()=>{this.query=this.find('graph-search').value;this.visible=80;this.renderList();};
      this.find('graph-more').onclick=()=>{this.visible+=80;this.renderList();};
      this.find('graph-zoom-in').onclick=()=>this.zoom(1.35);
      this.find('graph-zoom-out').onclick=()=>this.zoom(1/1.35);
      this.find('graph-fit').onclick=()=>{this.autoFit=true;this.fit();this.draw();};
      this.find('graph-clear').onclick=()=>{this.select(null);this.autoFit=true;this.fit();this.draw();};
      this.find('graph-labels').onchange=()=>this.draw();
      this.find('graph-neighbors').onchange=()=>{this.focused=this.find('graph-neighbors').checked;this.renderList();this.fit();this.draw();};
      host.addEventListener('click',event=>{const button=event.target.closest('[data-graph-paper]');if(button)this.select(button.dataset.graphPaper,true);});
      this.canvas.addEventListener('wheel',event=>{event.preventDefault();const point=this.point(event);this.zoom(Math.exp(-clamp(event.deltaY,-200,200)*.005),point.x,point.y);},{passive:false});
      this.canvas.addEventListener('pointerdown',event=>this.pointerDown(event));
      this.canvas.addEventListener('pointermove',event=>this.pointerMove(event));
      this.canvas.addEventListener('pointerup',event=>this.pointerUp(event));
      this.canvas.addEventListener('pointercancel',event=>this.pointerUp(event,true));
      this.canvas.addEventListener('pointerleave',()=>{this.find('graph-tooltip').hidden=true;});
      this.canvas.addEventListener('keydown',event=>{
        const pan={ArrowLeft:[40,0],ArrowRight:[-40,0],ArrowUp:[0,40],ArrowDown:[0,-40]}[event.key];
        if(pan){this.autoFit=false;this.view.x+=pan[0];this.view.y+=pan[1];this.draw();}
        else if(['+','=','-'].includes(event.key))this.zoom(event.key==='-'?1/1.25:1.25);
        else if(event.key==='Home'){this.fit();this.draw();}else if(event.key==='Escape')this.select(null);else return;
        event.preventDefault();
      });
      this.resizeObserver=new ResizeObserver(()=>this.resize());this.resizeObserver.observe(this.find('graph-plot'));
      this.themeObserver=new MutationObserver(()=>this.draw());this.themeObserver.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
    }
    setData(data) {
      cancelAnimationFrame(this.frame);this.data=data;this.graph=model(data);this.query='';this.visible=80;this.focused=false;this.autoFit=true;
      this.find('graph-search').value='';this.find('graph-neighbors').checked=false;
      this.find('graph-count').textContent=`${this.graph.nodes.length} 篇论文 · ${this.graph.edges.length} 条清单内引用 · ${data.stats?.graph?.skippedDirections ? '部分引用可能缺失，请查看任务说明' : '使用本次已收集的引用关系'}`;
      this.find('graph-no-nodes').hidden=!!this.graph.nodes.length;
      const {minYear,maxYear}=this.graph;
      this.find('graph-years').textContent=minYear?`颜色：${minYear} → ${maxYear}（由浅到深）；灰色为日期未知`:'颜色：日期未知';
      this.select(this.graph.nodes.find(node=>node.paper.imported)?.id || this.graph.nodes[0]?.id || null);
      this.resize();this.iteration=0;this.animate();
    }
    animate() {
      for(let i=0;i<3;i++)layoutStep(this.graph,Math.max(.08,1-this.iteration/180));
      this.iteration+=3;
      if(this.autoFit)this.fit();this.draw();
      if(this.iteration<180&&this.graph.nodes.length)this.frame=requestAnimationFrame(()=>this.animate());
    }
    ids() {return this.focused&&this.selected?new Set([this.selected,...this.graph.byId.get(this.selected).neighbors]):null;}
    renderList() {
      const query=this.query.trim().toLocaleLowerCase(), ids=this.ids();
      const matches=this.graph.nodes.filter(node=>(!ids||ids.has(node.id))&&
        [node.paper.title,node.paper.label,...(node.paper.authors||[]).map(author=>author.name)].some(text=>String(text||'').toLocaleLowerCase().includes(query)));
      this.find('graph-list-count').textContent=`${matches.length} / ${this.graph.nodes.length} 篇论文`;
      this.find('graph-paper-list').innerHTML=matches.slice(0,this.visible).map(node=>`<button type="button" class="graph-paper${node.id===this.selected?' selected':''}" data-graph-paper="${escape(node.id)}" aria-pressed="${node.id===this.selected}">
        <span class="graph-paper-title">${escape(node.paper.title||node.paper.label||node.id)}</span><span class="meta">${escape(node.paper.label)}${node.paper.imported?' · 导入论文':''}</span><span class="meta">${escape(node.label)} · 被引 ${escape(node.paper.citationCount??'未知')}</span></button>`).join('')||'<p class="empty">没有匹配的论文。</p>';
      this.find('graph-more').hidden=matches.length<=this.visible;
    }
    select(id, center=false) {
      this.selected=this.graph.byId.has(id)?id:null;
      if(!this.selected){this.focused=false;this.find('graph-neighbors').checked=false;}
      this.find('graph-neighbors').disabled=!this.selected;
      this.renderList();this.renderDetail();
      if(center&&this.selected){const node=this.graph.byId.get(id);this.autoFit=false;this.view.x=this.width/2-node.x*this.view.scale;this.view.y=this.height/2-node.y*this.view.scale;}
      this.draw();
    }
    renderDetail() {
      const node=this.graph.byId.get(this.selected);
      if(!node){this.find('graph-detail').innerHTML='<h3>论文详情</h3><p class="meta">在图中或左侧列表选择论文，查看摘要、PDF 及清单内的引用关系。</p>';this.find('graph-selection-status').textContent='当前显示完整引用图。';return;}
      const paper=node.paper, link=this.options.safeLink||(()=> '#');
      const relations=(ids,title)=>`<section class="graph-relations"><h4>${title}（${ids.size}）</h4>${[...ids].slice(0,25).map(id=>`<button type="button" class="graph-relation" data-graph-paper="${escape(id)}">${escape(this.graph.byId.get(id).paper.title||id)}</button>`).join('')||'<p class="meta">当前名单内无已收集的关系。</p>'}${ids.size>25?'<small>此处显示前 25 篇，可在图中继续查看。</small>':''}</section>`;
      this.find('graph-detail').innerHTML=`<span class="tag">${paper.imported?'导入论文':'新发现论文'}</span><h3>${escape(paper.title||paper.label)}</h3>
        <p class="meta">${escape((paper.authors||[]).map(author=>author.name).filter(Boolean).join('、')||'作者未知')}</p>
        <p class="meta">${escape(paper.date||'日期未知')} · ${escape(paper.venue||'Venue 未知')}</p>
        <div class="graph-paper-metrics"><span>论文被引 <strong>${escape(paper.citationCount??'未知')}</strong></span><span>relevance <strong>${typeof paper.relevance==='number'?escape(Number((paper.relevance*100).toFixed(1)))+'%':'未知'}</strong></span></div>
        <p class="graph-paper-id">${escape(paper.paperId)}</p><div class="graph-detail-links">${link(paper.url)!=='#'?`<a href="${link(paper.url)}" target="_blank" rel="noopener noreferrer">论文来源 ↗</a>`:''}${this.options.pdfCell?this.options.pdfCell(paper):''}</div>
        <h4>摘要</h4><div class="abstract">${escape(paper.abstract||'数据源未提供摘要。')}</div>
        ${relations(node.outgoing,'引用了')}${relations(node.incoming,'被引用')}`;
      this.find('graph-selection-status').textContent=`已选中：${paper.title||paper.label}。清单内引用 ${node.outgoing.size} 篇，被 ${node.incoming.size} 篇引用。`;
    }
    resize() {
      const rect=this.find('graph-plot').getBoundingClientRect();if(!rect.width)return;
      const changed=Math.abs(rect.width-this.width)>1||Math.abs(rect.height-this.height)>1;
      this.width=rect.width;this.height=rect.height;const ratio=window.devicePixelRatio||1;
      this.canvas.width=Math.round(this.width*ratio);this.canvas.height=Math.round(this.height*ratio);
      if(this.autoFit||changed)this.fit();this.draw();
    }
    fit() {
      const ids=this.ids(), nodes=this.graph.nodes.filter(node=>!ids||ids.has(node.id));
      if(!nodes.length){this.view={x:this.width/2,y:this.height/2,scale:1};return;}
      let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity;
      for(const node of nodes){x0=Math.min(x0,node.x-45);x1=Math.max(x1,node.x+45);y0=Math.min(y0,node.y-45);y1=Math.max(y1,node.y+45);}
      const scale=clamp(Math.min((this.width-55)/Math.max(1,x1-x0),(this.height-65)/Math.max(1,y1-y0)),.02,2);
      this.view={x:this.width/2-(x0+x1)/2*scale,y:this.height/2-(y0+y1)/2*scale,scale};
    }
    zoom(factor, x=this.width/2, y=this.height/2) {
      this.autoFit=false;const scale=clamp(this.view.scale*factor,.02,8), change=scale/this.view.scale;
      this.view={x:x-(x-this.view.x)*change,y:y-(y-this.view.y)*change,scale};this.draw();
    }
    point(event) {const rect=this.canvas.getBoundingClientRect();return {x:event.clientX-rect.left,y:event.clientY-rect.top};}
    hit(point) {
      const x=(point.x-this.view.x)/this.view.scale,y=(point.y-this.view.y)/this.view.scale, ids=this.ids();
      return [...this.graph.nodes].reverse().find(node=>(!ids||ids.has(node.id))&&Math.hypot(node.x-x,node.y-y)<node.radius+5/this.view.scale);
    }
    pointerDown(event) {
      if(event.button!==0)return;event.preventDefault();this.canvas.focus({preventScroll:true});this.canvas.setPointerCapture(event.pointerId);
      const point=this.point(event), node=this.hit(point);this.autoFit=false;
      this.drag={pointer:event.pointerId,x:point.x,y:point.y,node,moved:false};
      if(node){node.pinned=true;this.select(node.id);}this.find('graph-tooltip').hidden=true;
    }
    pointerMove(event) {
      const point=this.point(event);
      if(this.drag&&this.drag.pointer===event.pointerId){
        const dx=point.x-this.drag.x,dy=point.y-this.drag.y;this.drag.moved=this.drag.moved||Math.abs(dx)+Math.abs(dy)>2;
        if(this.drag.node){this.drag.node.x+=dx/this.view.scale;this.drag.node.y+=dy/this.view.scale;}
        else{this.view.x+=dx;this.view.y+=dy;}
        this.drag.x=point.x;this.drag.y=point.y;this.draw();return;
      }
      const node=this.hit(point), tooltip=this.find('graph-tooltip');this.canvas.style.cursor=node?'grab':'move';
      tooltip.hidden=!node;if(node){tooltip.textContent=node.paper.title||node.paper.label;tooltip.style.left=clamp(point.x+12,6,Math.max(6,this.width-225))+'px';tooltip.style.top=clamp(point.y+12,6,this.height-75)+'px';}
    }
    pointerUp(event, cancelled=false) {
      if(!this.drag||this.drag.pointer!==event.pointerId)return;
      if(!cancelled&&!this.drag.node&&!this.drag.moved)this.select(null);
      this.drag=null;if(this.canvas.hasPointerCapture(event.pointerId))this.canvas.releasePointerCapture(event.pointerId);this.draw();
    }
    draw() {
      if(!this.ctx)return;
      const ctx=this.ctx, ratio=window.devicePixelRatio||1, {x,y,scale}=this.view;
      const style=getComputedStyle(document.documentElement), ink=style.getPropertyValue('--ink').trim()||'#19392f', line=style.getPropertyValue('--muted').trim()||'#607367';
      ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,this.width,this.height);ctx.translate(x,y);ctx.scale(scale,scale);
      const selected=this.graph.byId.get(this.selected), ids=this.ids();
      for(const {source,target} of this.graph.edges){
        if(ids&&(!ids.has(source.id)||!ids.has(target.id)))continue;
        const highlighted=selected&&(source===selected||target===selected);
        ctx.globalAlpha=highlighted ? .85 : selected ? .10 : .24;ctx.strokeStyle=highlighted?(source===selected?'#bd8b46':'#528ca8'):line;ctx.lineWidth=(highlighted?1.6:.7)/scale;
        ctx.beginPath();ctx.moveTo(source.x,source.y);ctx.lineTo(target.x,target.y);ctx.stroke();
        if(highlighted){const angle=Math.atan2(target.y-source.y,target.x-source.x), radius=target.radius+3/scale;
          const ax=target.x-Math.cos(angle)*radius,ay=target.y-Math.sin(angle)*radius;
          ctx.fillStyle=ctx.strokeStyle;ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(ax-Math.cos(angle-.5)*8/scale,ay-Math.sin(angle-.5)*8/scale);ctx.lineTo(ax-Math.cos(angle+.5)*8/scale,ay-Math.sin(angle+.5)*8/scale);ctx.closePath();ctx.fill();}
      }
      for(const node of this.graph.nodes){
        if(ids&&!ids.has(node.id))continue;
        const related=!selected||node===selected||selected.neighbors.has(node.id);ctx.globalAlpha=related?1:.23;
        if(node.paper.imported){ctx.strokeStyle='#ae76b1';ctx.lineWidth=2.5/scale;ctx.beginPath();ctx.arc(node.x,node.y,node.radius+4/scale,0,Math.PI*2);ctx.stroke();}
        ctx.fillStyle=node.color;ctx.beginPath();ctx.arc(node.x,node.y,node.radius,0,Math.PI*2);ctx.fill();
        if(node===selected){ctx.strokeStyle=ink;ctx.lineWidth=2.5/scale;ctx.beginPath();ctx.arc(node.x,node.y,node.radius+8/scale,0,Math.PI*2);ctx.stroke();}
      }
      // Give the selected label priority and omit overlapping labels on dense or narrow views.
      if(this.find('graph-labels').checked){
        const placed=[], labels=this.graph.nodes.filter(node=>(!ids||ids.has(node.id))&&(node===selected||this.graph.nodes.length<120||scale>1.3))
          .sort((a,b)=>Number(b===selected)-Number(a===selected)||b.radius-a.radius);
        ctx.textAlign='center';ctx.textBaseline='bottom';
        for(const node of labels){
          const label=node.label.length>28?node.label.slice(0,27)+'…':node.label;
          ctx.font=`${node===selected?'600 ':''}${12/scale}px -apple-system, sans-serif`;
          const width=ctx.measureText(label).width, ly=node.y-node.radius-5/scale;
          const box={left:node.x-width/2-3/scale,right:node.x+width/2+3/scale,top:ly-14/scale,bottom:ly+2/scale};
          if(node!==selected&&(box.left*scale+x<2||box.right*scale+x>this.width-2||box.top*scale+y<2||box.bottom*scale+y>this.height-2||
            placed.some(other=>box.left<other.right&&box.right>other.left&&box.top<other.bottom&&box.bottom>other.top)))continue;
          placed.push(box);ctx.globalAlpha=!selected||node===selected||selected.neighbors.has(node.id)?1:.23;
          ctx.lineWidth=3/scale;ctx.strokeStyle=style.getPropertyValue('--surface').trim()||'#fff';ctx.strokeText(label,node.x,ly);ctx.fillStyle=ink;ctx.fillText(label,node.x,ly);
        }
      }
      ctx.globalAlpha=1;
    }
  }
  window.PaperGraph=PaperGraph;
})();
