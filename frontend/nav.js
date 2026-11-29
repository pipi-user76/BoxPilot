/* Persistent same-origin workspace: each existing page keeps its own JS scope. */
(() => {
  const allowed = new Set(['task_list.html','kb.html','schedules.html','users.html']);
  const current = new URL(location.href);
  if (!allowed.has(current.pathname.split('/').pop())) return;
  if (window.parent === window) {
    location.replace('/ui/workspace.html?view=' + encodeURIComponent(current.pathname + current.search + current.hash));
    return;
  }
  for(const name of ['pushState','replaceState']){
    const original=history[name];
    history[name]=function(...args){const result=original.apply(this,args);window.parent.BoxPilotWorkspace?.sync(window,location.href,name);return result;};
  }
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const a = event.target.closest('a[href]');
    if (!a || a.target || a.hasAttribute('download')) return;
    const url = new URL(a.href,location.href);
    if (url.origin !== location.origin || !allowed.has(url.pathname.split('/').pop()) || !url.pathname.startsWith('/ui/')) return;
    if (window.parent.BoxPilotWorkspace) {
      event.preventDefault();
      window.parent.BoxPilotWorkspace.go(url.pathname+url.search+url.hash);
    }
  }, true);
})();
