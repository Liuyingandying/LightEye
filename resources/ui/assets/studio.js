/* Local workspace preferences and optical review. All design actions run in Z Code. */
(() => {
  const q = s => document.querySelector(s);
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let requestId = 0;
  function call(action, args = {}) {
    return new Promise((resolve, reject) => {
      if (!window.odaDesktop?.studioCall) return reject(Error('等待桌面服务连接'));
      const ctx = window.ODA_CONTEXT || {};
      const bridge=window.odaDesktop;
      function done(raw) {
        try {
          const r=JSON.parse(raw);
          if(ctx.workspace?.path!==window.ODA_CONTEXT?.workspace?.path) throw Error('工作区已变更');
          if(r.ok) resolve(r.value); else reject(Error(r.error));
        } catch(e) { reject(e); }
      }
      if(action==='usage' && bridge.requestStudioUsage) {
        const key=String(++requestId);
        const receive=(id,raw)=>{
          if(key!==id) return;
          bridge.usageReady.disconnect(receive); done(raw);
        };
        bridge.usageReady.connect(receive);
        bridge.requestStudioUsage(key);
      } else bridge.studioCall(action, JSON.stringify({workspace:ctx.workspace?.path, project:ctx.project?.id,...args}),done);
    });
  }
  const label = {disabled:'关闭',none:'无',enabled:'开启',minimal:'最小',low:'低',medium:'中',high:'高',xhigh:'极高',max:'最大'};
  const fmt = n => n == null ? '未知' : n.toLocaleString('zh-CN',{maximumFractionDigits:5});
  const keys = ['inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens','reasoningTokens','totalTokens','modelRequestCount'];
  const amount = (t,k) => fmt(t[k])+(t[k]!=null && t.partial?.includes(k)?' *':'');
  const table = (head,rows) => `<div class="studio-table"><table><thead><tr>${head.map(k=>`<th>${esc(k)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
  function dialog(title,body,foot='') {
    return `<section class="modal studio-modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-head"><strong class="modal-title">${esc(title)}</strong><button data-close class="modal-close" aria-label="关闭">×</button></div>
      <div class="modal-body">${body}<p role="alert" id="studio-error"></p></div>${foot}</section>`;
  }
  function usage(data,task) {
    const row = (title,t) => `<tr><td>${esc(title)}</td>${keys.map(k=>`<td>${amount(t,k)}</td>`).join('')}</tr>`;
    const heading = ['范围','输入','输出','缓存读','缓存写','推理','总计','请求'];
    const rows = [row('工作区',data.total)];
    const details = [];
    for (const p of data.projects) {
      rows.push(row(p.name,p.total));
      const values=[];
      for (const t of p.tasks) {
        if (task===t.id) rows.splice(1,0,row('当前任务',t.total),...Object.values(t.sessions).map(u=>row('任务内会话',u)));
        values.push(row(t.id,t.total),...Object.entries(t.sessions).map(([id,u])=>row('会话 '+id.slice(0,12),u)));
      }
      details.push(`<details><summary>${esc(p.name)} · ${p.tasks.length} 项任务</summary>${table(heading,values.join(''))}</details>`);
    }
    return dialog('Token 使用明细',`<p class="small muted">按供应商返回口径统计。缓存、推理可能已包含在输入或输出内。* 表示仅有部分记录或估算。任务和会话是同一用量的不同视图。</p>${table(heading,rows.join(''))}${details.join('')}`);
  }
  async function meter() {
    const b=q('#studio-meter');
    if (!b || !window.odaDesktop?.studioCall) return;
    try {
      const d=await call('usage');
      const n=d.total.totalTokens;
      b.textContent=n==null?'Token 未知':`${Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:2}).format(n)}${d.total.partial.includes('totalTokens')?'*':''} Token`;
      b.title='工作区累计 '+amount(d.total,'totalTokens')+' · 查看使用明细';
    } catch (e) { b.title=e.message; }
  }
  async function bind(open,toast,currentTask) {
    const s=q('#studio-level'), button=q('#studio-meter');
    if (!s || !window.odaDesktop?.studioCall) return;
    button.onclick=()=>call('usage').then(d=>open(usage(d,currentTask()))).catch(e=>toast(e.message));
    meter();
    try {
      const d=await call('reasoning');
      s.replaceChildren(new Option('思考 · 默认',''),...d.available.map(k=>new Option('思考 · '+(label[k]||k),k)));
      s.value=d.available.includes(d.choice)?d.choice:'';
      s.disabled=!d.available.length;
      s.title=d.available.length?'下一轮生效 · 此工作区按模型保存':'此模型和协议未提供可调思考强度';
      s.onchange=()=>call('reasoning',{choice:s.value}).then(()=>toast('已保存，下轮请求生效')).catch(e=>{toast(e.message);s.value=d.choice;});
    } catch (e) { s.title=e.message; }
  }
  function comparison(v) {
    const c=v.comparison, eng=v.engineering;
    if (!c && !eng?.state) return '';
    const rows=(c?.rows||[]).map(r=>`<tr><td>${esc(r.name)}</td><td>${fmt(r.before)}</td><td>${fmt(r.after)}</td><td class="${r.regression?'studio-risk':''}">${r.delta>0?'+':''}${fmt(r.delta)}${r.regression?' · 留意':''}</td></tr>`);
    return `<details class="studio-review"><summary>${c?'优化前后对比 · '+rows.filter(x=>x.includes('留意')).length+' 项变化需留意　':''}工程审查 · ${esc(({blocked:'物理冲突',incomplete:'待补证',review:'需工艺复核',screened:'已初筛'})[eng?.state]||'未提供')}</summary>
      ${c?`<p class="small muted">基线 ${esc(c.base)} · ${c.comparable?'按原始版本比较。留意项表示指标向不利方向变化，是否超限由项目要求决定。':'视场、波段或孔径有变化，差值不可直接比较。'}</p>${table(['指标','原版本','当前候选','变化'],rows.join(''))}`:''}
      ${(eng?.findings||[]).map(f=>`<p class="small">${f.surface?'S'+esc(f.surface)+' · ':''}${esc(f.detail)} ${f.value==null?'':esc(fmt(f.value))}</p>`).join('')}</details>`;
  }
  function optimize(mode,v,open,close,onStarted) {
    const targeted=mode==='targeted';
    open(dialog(targeted?'专项性能优化':'综合检查与进一步优化',`<p>基于 ${esc(v.label||v.version_id)} 创建独立设计任务。原处方与分析保留。</p>
      <p class="small muted">${targeted?'描述改进目标及希望保持的性能。':'Z Code 将诊断主要像差、结构瓶颈和制造风险，自主选择改进方向。'}</p>
      <textarea rows="4" aria-label="优化目标" id="studio-goal" placeholder="${targeted?'例如，降低边缘视场畸变，保持焦距与相对照度':'可补充设计优先级或工艺约束'}"></textarea>`,
      '<div class="modal-foot"><button class="btn btn-secondary" data-close>取消</button><button class="btn btn-primary" id="studio-submit">交给 Z Code 优化</button></div>'));
    q('#studio-submit').onclick=async e=>{
      const b=e.currentTarget; b.disabled=true;
      try {
        const r=await call('optimize',{mode,version:v.version_id,sha256:v.sha256,goal:q('#studio-goal').value});
        close(); onStarted(r);
      } catch (e) { b.disabled=false; if(q('#studio-error'))q('#studio-error').textContent=e.message; }
    };
  }
  async function projects(ctx,openProject) {
    const host=q('#rail-projects');
    if (!host || !window.odaDesktop?.studioCall) return;
    const list=ctx.workspace_projects||ctx.recent_projects||[];
    const key=JSON.stringify([ctx.workspace?.path,ctx.project?.id,list]);
    if(host._key===key) return;
    host._key=key;
    const prefs=await call('projects',{workspace:ctx.workspace?.path});
    if(host._key!==key)return;
    const groups=new Map(Object.entries(prefs.groups||{}));
    const collapsed=new Set(prefs.collapsed||[]),archive=new Set(prefs.archive||[]);
    host.innerHTML=`<div class="project-controls"><input type="search" id="project-filter" placeholder="搜索项目" aria-label="搜索项目"><select id="project-sort" aria-label="项目排序"><option value="recent">最近</option><option value="name">名称</option><option value="type">类型</option></select></div><div id="project-scroll"></div><button type="button" id="project-archive"></button>`;
    const input=q('#project-filter'),sort=q('#project-sort'),scroll=q('#project-scroll'),arch=q('#project-archive');
    sort.value=prefs.sort||'recent';
    const limits=new Map();
    let archived=false;
    const save=()=>call('projects',{workspace:ctx.workspace?.path,settings:{groups:Object.fromEntries(groups),collapsed:[...collapsed],archive:[...archive],sort:sort.value}}).catch(e=>arch.textContent=e.message);
    function render() {
      const query=input.value.trim().toLowerCase(),byGroup=new Map();
      const filtered=list.filter(p=>archive.has(p.id)===archived && [p.id,p.name,p.kind,groups.get(p.id)].join(' ').toLowerCase().includes(query));
      if(sort.value!=='recent') filtered.sort((a,b)=>(sort.value==='type'?a.kind.localeCompare(b.kind,'zh'):0)||a.name.localeCompare(b.name,'zh'));
      for(const p of filtered) {
        const g=groups.get(p.id)||'未分组'; if(!byGroup.has(g))byGroup.set(g,[]); byGroup.get(g).push(p);
      }
      const pos=scroll.scrollTop;
      scroll.replaceChildren();
      arch.textContent=archived?'返回活动项目':`已归档 · ${archive.size}`;
      // Keep every group reachable even if an earlier group spans multiple pages.
      const ordered=[...byGroup].sort(([a],[b])=>Number(a==='未分组')-Number(b==='未分组'));
      for (const [g,items] of ordered) {
        const limit=limits.get(g)||60;
        const head=document.createElement('button'); head.className='project-group';
        const folded=collapsed.has(g)&&!query;
        head.textContent=`${folded?'▸':'▾'} ${g} · ${items.length}`;
        head.setAttribute('aria-expanded',String(!folded));
        head.onclick=()=>{if(folded)collapsed.delete(g);else collapsed.add(g);input.value='';render();save();};
        scroll.append(head); if(folded)continue;
        for (const p of items.slice(0,limit)) {
          const row=document.createElement('div');row.className='project-line';
          row.innerHTML=`<button class="nav-item nav-item-project ${ctx.project?.id===p.id?'active':''}" data-project-id="${esc(p.id)}" title="${esc(p.name)}"><span class="nav-text"><span class="nav-cn">${esc(p.name)}</span><span class="nav-sub">${esc(p.kind)} · ${esc(p.version_label||(p.ready?'已有分析':'待设计'))}</span></span></button><button class="project-edit" aria-label="管理 ${esc(p.name)}">···</button>`;
          row.firstElementChild.onclick=()=>openProject(p.id);
          row.lastElementChild.onclick=()=>{
            const box=document.createElement('div');box.className='project-editor';
            box.innerHTML=`<input aria-label="分组名" maxlength="40" placeholder="分组名" value="${esc(groups.get(p.id))}"><button>保存</button><button>${archived?'恢复':'归档'}</button>`;
            box.children[1].onclick=()=>{const s=box.firstChild.value.trim();if(s)groups.set(p.id,s);else groups.delete(p.id);render();save();};
            box.lastChild.onclick=()=>{if(archived)archive.delete(p.id);else archive.add(p.id);render();save();};
            box.onkeydown=e=>{if(e.key==='Escape')render();if(e.key==='Enter')box.children[1].click();};
            row.replaceWith(box);box.firstChild.focus();
          };
          scroll.append(row);
        }
        if(items.length>limit){
          const more=document.createElement('button');
          more.className='project-group'; more.textContent='加载更多 · '+(items.length-limit);
          more.onclick=()=>{limits.set(g,limit+60);render();};scroll.append(more);
        }
      }
      if(!filtered.length)scroll.textContent='没有匹配的项目';
      scroll.scrollTop=pos;
    }
    input.oninput=()=>{limits.clear();render();scroll.scrollTop=0;};
    sort.onchange=()=>{render();save();};arch.onclick=()=>{archived=!archived;render();};render();
  }
  window.ODAStudio={bind,call,comparison,optimize,projects};
  setInterval(meter,12000);
})();
