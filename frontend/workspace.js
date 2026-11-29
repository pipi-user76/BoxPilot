(() => {
  const pages = new Set(['task_list.html','kb.html','schedules.html','users.html']);
  const frames = new Map(); let serial=0, active=null;
  const status=document.getElementById('workspace-status');
  function route(value){const u=new URL(value,location.origin+'/ui/');return u.origin===location.origin&&u.pathname.startsWith('/ui/')&&pages.has(u.pathname.split('/').pop())?u:null;}
  function signal(frame,on){try{frame.contentWindow.BoxPilotNavigationActive=on;frame.contentDocument.dispatchEvent(new CustomEvent('boxpilot:visibility',{detail:{active:on}}));}catch{}}
  function activate(frame,url,token,push){
    if(token!==serial)return;
    url=route(frame.contentWindow.location.href)||url;
    for(const f of frames.values()){f.hidden=f!==frame;signal(f,f===frame);}
    active=frame;status.textContent='';
    if(push)history.pushState({workspace:true},'',url.pathname+url.search+url.hash);
    document.title=frame.contentDocument.title || 'BoxPilot 工作台';
    frame.contentWindow.focus();
  }
  function logout(){frames.clear();document.querySelectorAll('iframe').forEach(f=>f.remove());location.replace('/ui/login.html');}
  function go(value,push=true){
    const url=route(value);if(!url)return;
    const key=url.pathname+url.search+url.hash;const token=++serial;
    let frame=frames.get(key);
    if(frame?.dataset.ready==='1'){activate(frame,url,token,push);return;}
    status.textContent='正在打开模块…';
    if(!frame){
      frame=document.createElement('iframe');frame.hidden=true;frame.title='BoxPilot 模块';frame.src=key;
      frame.addEventListener('load',()=>{
        try{
          if(frame.contentWindow.location.pathname==='/ui/login.html'){logout();return;}
          if(!frame.contentDocument.querySelector('.app-shell')){status.textContent='模块加载失败，请重试或刷新页面';frames.delete(key);frame.remove();return;}
          frame.dataset.ready='1';signal(frame,false);
          frame.dispatchEvent(new Event('workspace:ready'));
        }catch{status.textContent='模块加载失败，请重试';}
      });
      frames.set(key,frame);document.body.append(frame);
    }
    frame.addEventListener('workspace:ready',()=>activate(frame,url,token,push),{once:true});
  }
  function sync(win,value,method='replaceState'){
    const url=route(value);if(!url||!active||active.contentWindow!==win)return;
    const key=url.pathname+url.search+url.hash;
    for(const [old,f] of frames)if(f===active)frames.delete(old);
    const duplicate=frames.get(key);if(duplicate&&duplicate!==active)duplicate.remove();
    frames.set(key,active);
    history[method]({workspace:true},'',key);
  }
  window.BoxPilotWorkspace={go,sync};
  const initial=new URLSearchParams(location.search).get('view')||'/ui/task_list.html';
  const first=route(initial)||route('/ui/task_list.html');
  history.replaceState({workspace:true},'',first.pathname+first.search+first.hash);
  window.addEventListener('popstate',()=>go(location.pathname+location.search+location.hash,false));
  go(first.href,false);
})();
