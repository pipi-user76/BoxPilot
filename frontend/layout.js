/* Shared, idempotent layout controls; no business data is stored here. */
(() => {
  if(window.BoxPilotLayout)return;
  const cleanups=[];
  const get=(key)=>{try{const raw=localStorage.getItem(key);if(raw===null)return null;const n=Number(raw);return Number.isFinite(n)&&n>=0&&n<10000?n:null;}catch{return null;}};
  const save=(key,value)=>{try{value===null?localStorage.removeItem(key):localStorage.setItem(key,String(value));}catch{}};
  let pending=false;
  const refresh=()=>{if(pending)return;pending=true;requestAnimationFrame(()=>{pending=false;cleanups.forEach(f=>f());});};
  const makeButton=(label,action)=>{const b=document.createElement('button');b.type='button';b.className='layout-close';b.textContent='×';b.title=label;b.setAttribute('aria-label',label);b.addEventListener('click',action);return b;};
  function split({id,left,right,host,active,apply,max,min=0,initial,finish}){
    const key=`boxpilot.layout.v2.${id}`;let stored=get(key),drag=false,origin=0,width=0;
    const bar=document.createElement('div');bar.className='layout-splitter';bar.tabIndex=0;bar.dataset.split=id;
    bar.setAttribute('role','separator');bar.setAttribute('aria-orientation','vertical');bar.setAttribute('aria-label',id==='tasks'?'调整任务列表与详情宽度':id==='kb-documents'?'调整知识库文档栏宽度':'调整列表与内容宽度');bar.title='拖动调整；双击或 Enter 恢复自动宽度';document.body.append(bar);
    const clamp=n=>Math.max(min,Math.min(Math.max(min,max()),n));
    function update(){
      const visible=active()&&innerWidth>860;if(bar.hidden===visible)bar.hidden=!visible;if(!visible)return;
      const value=clamp(stored===null?initial():stored);apply(value);
      const box=host.getBoundingClientRect();const rect=left.getBoundingClientRect();
      bar.style.left=Math.max(0,Math.min(innerWidth-10,rect.right-5))+'px';
      const top=id==='tasks'?Math.max(56,box.top):Math.max(0,box.top);bar.style.top=top+'px';bar.style.height=Math.max(0,Math.min(innerHeight,box.bottom)-top)+'px';
      bar.setAttribute('aria-valuemin',min);bar.setAttribute('aria-valuemax',Math.round(max()));bar.setAttribute('aria-valuenow',Math.round(value));
    }
    const reset=()=>{stored=null;save(key,null);update();};
    bar.addEventListener('dblclick',reset);
    bar.addEventListener('pointerdown',e=>{if(e.button!==0||!active())return;origin=e.clientX;width=left.getBoundingClientRect().width;drag=true;bar.setPointerCapture(e.pointerId);document.body.classList.add('layout-resizing');e.preventDefault();});
    bar.addEventListener('pointermove',e=>{if(drag){stored=clamp(width+e.clientX-origin);update();}});
    const end=()=>{if(!drag)return;drag=false;document.body.classList.remove('layout-resizing');if(finish&&finish(stored,max())){stored=null;save(key,null);}else save(key,stored);refresh();};
    ['pointerup','pointercancel','lostpointercapture'].forEach(e=>bar.addEventListener(e,end));
    bar.addEventListener('keydown',e=>{if(e.key==='Enter'){reset();e.preventDefault();return;}if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();stored=clamp(e.key==='Home'?min:e.key==='End'?max():left.getBoundingClientRect().width+(e.key==='ArrowLeft'?-20:20));if(finish&&finish(stored,max())){stored=null;save(key,null);}else save(key,stored);refresh();});
    cleanups.push(update);return {reset};
  }
  function boot(){
    if(document.body.dataset.layoutReady)return;document.body.dataset.layoutReady='1';
    const shell=document.querySelector('.app-shell'),main=shell?.querySelector(':scope > .main'),detail=document.getElementById('detail-panel');
    if(detail&&main){
      document.body.classList.add('task-layout');
      split({id:'tasks',left:main,right:detail,host:shell,active:()=>document.body.classList.contains('detail-open'),max:()=>innerWidth-72,initial:()=>innerWidth*.25,
        apply:v=>document.body.style.setProperty('--task-list-width',`${v}px`),finish:(v,max)=>{if(v>=max-12){document.dispatchEvent(new CustomEvent('boxpilot:close-task'));return true;}return false;}});
    }
    const kb=document.querySelector('.kb-layout');
    if(kb){
      kb.classList.add('layout-kb');const conv=kb.querySelector('.kb-conv-side'),chat=kb.querySelector('.kb-chat'),docs=kb.querySelector('.kb-drawer');
      chat.prepend(makeButton('关闭问答详情，返回会话列表',()=>{kb.classList.add('layout-kb-closed');if(!docs.hidden)document.getElementById('kb-docs-close').click();refresh();}));
      conv.querySelector('.kb-conv-head').append(Object.assign(makeButton('打开问答详情',()=>{kb.classList.remove('layout-kb-closed');refresh();}),{textContent:'›'}));
      document.getElementById('kb-docs-close').textContent='×';
      kb.addEventListener('click',e=>{if(e.target.closest('#kb-new-chat,.kb-conv-item')&&!e.target.closest('[data-act]')){kb.classList.remove('layout-kb-closed');refresh();}});
      split({id:'kb-conversations',left:conv,right:chat,host:kb,active:()=>!kb.classList.contains('layout-kb-closed'),max:()=>kb.clientWidth-60,initial:()=>220,apply:v=>kb.style.setProperty('--kb-list-width',`${v}px`),finish:(v,max)=>{if(v>=max-12){kb.classList.add('layout-kb-closed');return true;}return false;}});
      if(docs)split({id:'kb-documents',left:chat,right:docs,host:kb,active:()=>!docs.hidden&&!kb.classList.contains('layout-kb-closed'),max:()=>Math.max(80,kb.clientWidth-conv.getBoundingClientRect().width-40),min:80,initial:()=>Math.max(80,kb.clientWidth-conv.getBoundingClientRect().width-348),apply:v=>kb.style.setProperty('--kb-doc-width',`${Math.max(0,kb.clientWidth-conv.getBoundingClientRect().width-v-28)}px`)});
    }
    // Pages with a single management list retain their existing dialogs and close buttons.
    if(shell&&!detail&&!kb&&main){const nav=shell.querySelector(':scope > .sidebar');if(nav){document.body.classList.add('management-layout');split({id:location.pathname.split('/').pop(),left:nav,right:main,host:shell,active:()=>true,min:72,max:()=>innerWidth-320,initial:()=>240,apply:v=>shell.style.setProperty('--management-nav-width',`${v}px`)});}}
    new MutationObserver(refresh).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['class','hidden']});
    new ResizeObserver(refresh).observe(document.documentElement);
    refresh();
  }
  window.BoxPilotLayout={refresh,boot};
  window.addEventListener('pageshow',()=>{boot();refresh();});window.addEventListener('resize',refresh);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',boot,{once:true});else boot();
})();
