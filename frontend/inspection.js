/* Only WEB_ACCEPTANCE uses these components. Existing feature renderers stay intact. */
const inspectionGoals = {navigation:'页面状态与最终地址',content:'主体内容展示',images:'图片加载',console:'浏览器脚本异常',network:'关键资源与接口',responsive:'桌面与手机展示',performance:'加载耗时',title:'页面标题检查'};
const inspectionStatus = {PASS:'通过',FAIL:'未通过',WARN:'需关注',ERROR:'未完成',NA:'不适用'};
let inspectionTab='overview';
let inspectionMobilePanel='results';
function inspectionCreate(group, field, input, tagEditor) {
  elements.createDialog.classList.add('is-inspection');
  const url=input('https://example.com');url.id='create-url';
  const targets=document.createElement('textarea');targets.id='create-batch-targets';targets.rows=3;targets.placeholder='每行一个地址';
  const batch=document.createElement('details');batch.className='inspection-batch';batch.append(element('summary','', '展开多个地址'),field('批量地址',targets,'每行一个地址，使用相同检查配置，每个地址创建独立任务。'));
  const name=input('批次名称（可选）');name.id='create-batch-name';
  elements.createFields.append(group('01','网页地址',[field('地址',url)]),group('02','批量检查',[batch]),group('03','批次信息',[field('批次名称',name)]));
  const opts=element('div','inspection-options');
  const params=element('div','inspection-config');
  const count=element('p','detail-note');count.id='inspection-selected-count';
  const controls=element('div','inspection-preset');
  ['基础检查','全部检查','清空选择'].forEach((label,i)=>controls.append(actionButton(label,'secondary',()=>{
    opts.querySelectorAll('input').forEach(c=>{c.checked=i===0?['navigation','content','images'].includes(c.value):i===1&&c.value!=='title';});update();
  })));
  Object.entries(inspectionGoals).forEach(([id,label])=>{
    const row=element('label','inspection-choice');const cb=document.createElement('input');cb.type='checkbox';cb.value=id;cb.name='inspection-check';cb.checked=['navigation','content','images'].includes(id);cb.addEventListener('change',()=>update());row.append(cb,document.createTextNode(label));opts.append(row);
  });
  const panels={};
  function config(id,fields){const panel=element('section','inspection-config-group');panel.append(element('h4','',inspectionGoals[id]));fields.forEach(([key,label,hint,type])=>{
    let node;
    if(Array.isArray(type)){node=document.createElement('select');type.forEach(([v,t])=>{const o=element('option','',t);o.value=v;node.append(o);});}
    else if(type==='checkbox'){node=document.createElement('input');node.type='checkbox';node.checked=key==='require_request';}
    else if(type==='textarea'){node=document.createElement('textarea');node.rows=2;}
    else {node=input(hint||'可选');if(type==='number'){node.type='number';node.min='0';}}
    node.id='inspect-'+key;panel.append(field(label,node,hint));
  });panels[id]=panel;params.append(panel);}
  config('navigation',[['expected_domain','预期最终域名','例如 example.com'],['expected_path','最终地址应包含','可选'],['allow_cross_domain','允许跨域跳转','默认提示跨域跳转','checkbox']]);
  config('content',[['expected_text','应出现的文字','可选'],['forbidden_text','不应出现的文字','可选']]);
  config('images',[['first_screen_only','只检查首屏图片','未进入范围的懒加载图片单独标记','checkbox'],['ignore_images','忽略图片地址','每行一个包含文字','textarea']]);
  config('console',[['forbidden_errors','禁止出现的错误文字','每行一个，命中则未通过','textarea'],['ignore_errors','忽略错误文字','每行一个，原始采集有数量上限','textarea']]);
  config('network',[['critical_request','关键接口地址包含','例如 /api/products'],['require_request','要求关键请求必须出现','仅填写关键接口后生效','checkbox'],['ignore_requests','忽略请求地址','每行一个包含文字','textarea']]);
  config('responsive',[['layout_ignore','忽略溢出区域','CSS 选择器，例如 .carousel']]);
  panels.responsive.prepend(element('p','detail-note','桌面 1440 × 900；手机 390 × 844。保留两份截图供复核。'));
  config('performance',[['samples','测量次数','独立上下文冷缓存',[['1','单次测量'],['3','三次测量（中位数）']]],['metric','指标','按定义比较',[['dom_ms','DOM 就绪'],['response_ms','主文档首字节'],['load_ms','页面加载事件'],['ready_ms','约定主体就绪']]],['threshold_ms','阈值（毫秒）','0 或留空仅供观察','number']]);
  config('title',[['expected_title','预期标题','选择标题检查后必填'],['title_mode','匹配方式','忽略大小写并归一空白',[['exact','精确匹配'],['contains','包含指定文字']]]]);
  const advanced=document.createElement('details');advanced.append(element('summary','','高级设置'));
  [['selector','关键区域 CSS 定位','可选，影响内容等待与布局检查'],['status_codes','预期状态码','逗号分隔，留空按默认规则'],['wait_seconds','页面与内容等待（秒）','8'],['observe_seconds','异常观察（秒）','2'],['scroll_steps','最多滚动次数','3']].forEach(([key,label,hint])=>{const n=input(hint);n.id='inspect-'+key;advanced.append(field(label,n,hint));});
  function update(){const selected=[...opts.querySelectorAll('input:checked')].map(c=>c.value);Object.entries(panels).forEach(([id,p])=>p.hidden=!selected.includes(id));count.textContent=`已选择 ${selected.length} 类检查；未选项目不计入验收结论。`;const footer=document.getElementById('inspection-footer-count');if(footer)footer.textContent=`已选择 ${selected.length} 类检查`;}
  const goals=group('04','检查目标',[controls,opts,count]);goals.classList.add('inspection-wide');
  const setting=group('05','检查参数',[params,advanced],'只执行所选目标。自动识别的疑似问题保留人工复核。');setting.classList.add('inspection-wide');
  const description=input('任务说明，可选');description.id='inspect-description';
  elements.createFields.append(goals,setting,group('06','标签与任务说明',[tagEditor(),field('说明',description)]));
  const footer=element('span','detail-note');footer.id='inspection-footer-count';elements.createDialog.querySelector('.create-footer').prepend(footer);document.getElementById('create-submit').textContent='开始检查';update();
}
function readInspectionParams(){
  const checks=[...document.querySelectorAll('[name="inspection-check"]:checked')].map(x=>x.value);
  if(!checks.length)throw new Error('请至少选择一项检查目标。');
  const check_options={};document.querySelectorAll('[id^="inspect-"]').forEach(n=>{if(n.closest('.inspection-config-group[hidden]'))return;const k=n.id.slice(8);if(n.type==='checkbox')check_options[k]=n.checked;else if(n.value.trim())check_options[k]=n.value.trim();});
  const expected_title=check_options.expected_title||'';delete check_options.expected_title;
  if(checks.includes('title')&&!expected_title)throw new Error('请填写预期标题。');
  return {checks,check_options,expected_title};
}
function renderInspectionWorkspace(task){
  const report=task.result?.summary||{};
  const workspace=element('div','inspection-workspace');const main=element('div','inspection-main');const side=element('aside','inspection-side');
  workspace.dataset.mobilePanel=inspectionMobilePanel;
  const mobileTabs=element('div','inspection-mobile-tabs');[['results','检查结果'],['chat','AI 问答']].forEach(([id,label])=>mobileTabs.append(actionButton(label,'secondary',()=>{inspectionMobilePanel=id;workspace.dataset.mobilePanel=id;})));
  workspace.append(mobileTabs);
  const heading=element('section','inspection-card');
  heading.append(element('h3','',report.report_version===2?`所选检查：${inspectionStatus[report.overall]||'等待结果'}`:'旧版标题检查'));
  if(report.report_version===2){
    heading.dataset.result=report.overall;
    heading.append(element('p','',`所选 ${report.selected_checks?.length||0} 类 · 通过 ${report.counts?.PASS||0} · 未通过 ${report.counts?.FAIL||0} · 需关注 ${report.counts?.WARN||0} · 未完成 ${report.counts?.ERROR||0} · 不适用 ${report.counts?.NA||0}`),element('p','detail-note',report.coverage||''));
  }else heading.append(element('p','',report.message||'任务正在执行。旧任务仅验证标题，不代表七类检查通过。'));
  if(task.error_message)heading.append(element('p','error-text',task.error_message));
  const actions=element('div','inspection-preset');
  if(task.artifacts.length){const download=element('a','button secondary','下载全部产物');download.href=`/tasks/${task.id}/artifacts/archive`;actions.append(download);}
  actions.append(actionButton('按原配置重跑','secondary',async()=>{try{const p={...task.params};delete p._batch_id;delete p._batch_name;const t=await api('/tasks',{method:'POST',body:JSON.stringify({task_type:'WEB_ACCEPTANCE',params:p})});await selectTask(t.id);await refresh();}catch(e){alert(e.message);}}));
  heading.append(actions);main.append(heading);
  const tabs=element('div','detail-tabs');[['overview','总览'],['checks','检查项'],['screenshots','截图'],['artifacts','产物']].forEach(([id,label])=>{const b=actionButton(label,'secondary',()=>{inspectionTab=id;renderDetail(task);});b.classList.toggle('is-active',inspectionTab===id);tabs.append(b);});main.append(tabs);
  const panel=element('div','inspection-results');
  const focus=(id)=>{inspectionTab='checks';renderDetail(task);setTimeout(()=>document.getElementById('inspect-check-'+id)?.scrollIntoView({block:'nearest',behavior:'smooth'}),0);};
  const ask=(question)=>{const input=document.getElementById('task-chat-input');if(input){input.value=question;input.focus();}};
  if(inspectionTab==='overview'){
    panel.append(element('h3','','问题清单'));
    (report.issues||[]).forEach(i=>{const card=element('section','inspection-card');card.append(element('h4','',`[${i.id}] ${i.message}`),element('p','detail-note',`${i.level} · 证据 ${i.evidence}`),actionButton('查看检查证据','secondary',()=>focus(i.check)),actionButton('询问 AI','secondary',()=>ask(`请解释 [${i.id}]，区分证据和推测，并说明优先级。`)));panel.append(card);});
    if(!(report.issues||[]).length)panel.append(element('p','detail-note',report.report_version===2?'本次报告没有记录问题；请同时核对未完成项与检查范围。':'旧版任务请在产物中查看 acceptance.json。'));
    panel.append(element('h4','','检查环境'),element('pre','inspection-data',JSON.stringify(report.environment||{},null,2)));
  }else if(inspectionTab==='checks'){
    (report.checks||[]).forEach(c=>{
      const card=document.createElement('details');card.className='inspection-card';card.id='inspect-check-'+c.id;card.open=c.status!=='PASS';
      card.append(element('summary','',`${c.label} · ${inspectionStatus[c.status]}`),element('p','',c.reason));
      const pre=element('pre','inspection-data',JSON.stringify(c.data,null,2));
      const artifact=task.artifacts.find(a=>a.filename===c.evidence);
      if(artifact)card.append(actionButton('预览原始证据','secondary',()=>openPreview(artifact)));
      card.append(actionButton('就此问题询问 AI','secondary',()=>ask(`请解释检查项 ${c.id} ${c.label}，引用证据。`)),pre);panel.append(card);
    });
  }else if(inspectionTab==='screenshots'){
    task.artifacts.filter(a=>a.content_type?.startsWith('image/')).forEach(a=>{const card=element('section','inspection-card');const img=document.createElement('img');img.src=`/artifacts/${a.id}/download?inline=1`;img.alt=a.filename;img.className='inspection-screenshot';img.addEventListener('click',()=>openPreview(a));card.append(element('h4','',a.filename),img,actionButton('点击放大 / 下载','secondary',()=>openPreview(a)));panel.append(card);});
    if(!panel.children.length)panel.append(element('p','detail-note','没有可用截图；请查看任务报告中的证据缺失原因。'));
  }else{
    [['报告',['acceptance.json','inspection-report.md','issues.csv']],['截图',null],['详细记录',[]]].forEach(([label,names])=>{
      const files=task.artifacts.filter(a=>names===null?a.content_type?.startsWith('image/'):names.length?names.includes(a.filename):!a.content_type?.startsWith('image/')&&!['acceptance.json','inspection-report.md','issues.csv'].includes(a.filename));
      if(files.length){panel.append(element('h3','',label),artifactSection({...task,artifacts:files}));}
    });
  }
  main.append(panel);
  const steps=document.createElement('details');steps.append(element('summary','','执行步骤（点击展开）'));const list=element('ol','step-list');task.steps.forEach(s=>list.append(renderStep(s)));steps.append(list);main.append(steps);
  side.append(chatSection(task,{title:'AI 检查助手',placeholder:'针对本次检查结果提问'}));
  const suggestions=element('div','inspection-suggestions');['哪个问题应该优先处理？','当前有哪些没有检查到？','帮我整理开发问题清单。'].forEach(q=>suggestions.append(actionButton(q,'secondary',()=>ask(q))));side.querySelector('.section-header').after(suggestions);
  side.addEventListener('click',event=>{const target=event.target.closest('[data-inspection-citation]');if(target)focus(target.dataset.inspectionCitation);});
  workspace.append(main,side);return workspace;
}

// 验收详情专属分隔线；自动宽度与用户拖动的宽度互相独立。
function installInspectionSplitter() {
  const main=document.querySelector('.app-shell > .main');
  if(!main)return;
  const key='boxpilot.inspection.list-width';
  let saved=null;
  try{const value=Number(localStorage.getItem(key));if(Number.isFinite(value)&&value>0)saved=value;}catch{}
  const handle=element('div','inspection-splitter');
  handle.setAttribute('role','separator');handle.setAttribute('aria-orientation','vertical');
  handle.setAttribute('aria-label','调整任务列表与任务详情宽度');handle.tabIndex=0;
  handle.title='拖动调整宽度；双击或按 Enter 恢复自动宽度';
  document.body.append(handle);
  let dragging=false,startX=0,startWidth=0;
  if(new URLSearchParams(location.search).get('type')==='WEB_ACCEPTANCE')document.body.classList.add('inspection-page');
  const limits=()=>({min:0,max:Math.max(0,innerWidth-72)});
  const clamp=value=>Math.max(limits().min,Math.min(limits().max,value));
  const active=()=>innerWidth>1080&&document.body.classList.contains('inspection-open')&&document.body.classList.contains('detail-open');
  const save=()=>{try{if(saved===null)localStorage.removeItem(key);else localStorage.setItem(key,String(saved));}catch{}};
  const refresh=()=>{
    handle.hidden=!active();
    if(handle.hidden)return;
    const value=clamp(saved===null?innerWidth*.25:saved);
    document.body.style.setProperty('--inspection-list-width',`${value}px`);
    requestAnimationFrame(()=>{if(!active())return;handle.style.left=`${Math.max(72,Math.min(innerWidth-10,main.getBoundingClientRect().right-5))}px`;});
    handle.setAttribute('aria-valuemin',limits().min);handle.setAttribute('aria-valuemax',limits().max);handle.setAttribute('aria-valuenow',Math.round(value));
    handle.setAttribute('aria-valuetext',`任务列表 ${Math.round(value)} 像素，${saved===null?'自动':'自定义'}宽度`);
  };
  const reset=()=>{saved=null;save();refresh();};
  handle.addEventListener('dblclick',reset);
  handle.addEventListener('pointerdown',e=>{
    if(e.button!==0||!active())return;
    dragging=true;startX=e.clientX;startWidth=main.getBoundingClientRect().width;
    handle.setPointerCapture(e.pointerId);document.body.classList.add('inspection-resizing');e.preventDefault();
  });
  handle.addEventListener('pointermove',e=>{if(dragging){saved=clamp(startWidth+e.clientX-startX);refresh();}});
  const end=()=>{if(!dragging)return;dragging=false;document.body.classList.remove('inspection-resizing');if(saved>=limits().max-12){saved=null;save();closeInspectionDetail();return;}save();refresh();};
  handle.addEventListener('pointerup',end);handle.addEventListener('pointercancel',end);handle.addEventListener('lostpointercapture',end);
  handle.addEventListener('keydown',e=>{
    if(e.key==='Enter'){e.preventDefault();reset();return;}
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    e.preventDefault();const current=main.getBoundingClientRect().width;
    saved=clamp(e.key==='Home'?limits().min:e.key==='End'?limits().max:current+(e.key==='ArrowLeft'?-20:20));if(saved>=limits().max){saved=null;save();closeInspectionDetail();return;}save();refresh();
  });
  new MutationObserver(refresh).observe(document.body,{attributes:true,attributeFilter:['class']});
  window.addEventListener('resize',refresh);refresh();
}
document.addEventListener('DOMContentLoaded',installInspectionSplitter);

function closeInspectionDetail(){
  selectedTaskId=null;currentTask=null;chatTaskId=null;lastDetailSignature='';
  document.body.classList.remove('detail-open','inspection-open','inspection-resizing','compare-open','csv-open');
  document.querySelectorAll('.task-row[aria-current="true"]').forEach(row=>row.setAttribute('aria-current','false'));
  const url=new URL(location.href);url.searchParams.delete('task');history.replaceState(null,'',url);
  document.getElementById('page-title')?.scrollIntoView({block:'nearest'});
}
