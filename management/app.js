'use strict';
const $ = id => document.getElementById(id);
const slots = ['head','body_start','body_end'];
let csrf = '', state, setupRequired = false, dirty = false, busy = false;
function notify(text, error=false) { $('message').textContent=text; $('message').className=error?'error':''; $('message').hidden=false; }
async function api(path, data) {
  const res=await fetch('/admin/api/'+path,{method:data?'POST':'GET',headers:data?{'Content-Type':'application/json','X-CSRF-Token':csrf}:{},body:data?JSON.stringify(data):undefined});
  const value=await res.json();
  if(!res.ok) throw new Error(value.error||'操作失敗');
  return value;
}
function editorValue() { return Object.fromEntries(slots.map(slot=>[slot,{enabled:$(slot+'_enabled').checked,code:$(slot).value}])); }
function markDirty() { dirty=true; $('dirty').textContent='有尚未儲存的變更'; }
function buttonsDisabled(value) { busy=value; for(const b of document.querySelectorAll('button')) b.disabled=value; }
async function action(fn) { if(busy)return;buttonsDisabled(true);try{await fn();}catch(e){notify(e.message,true);}finally{buttonsDisabled(false);} }
async function load() {
  state=await api('settings');
  for(const slot of slots){$(slot).value=state.draft[slot].code;$(slot+'_enabled').checked=state.draft[slot].enabled;}
  dirty=false; $('dirty').textContent=JSON.stringify(state.draft)===JSON.stringify(state.live)?'與發佈版本一致':'草稿尚未發佈';
  $('publishedAt').textContent=state.updated==='尚未發佈'?'尚未發佈':'發佈於 '+new Date(state.updated).toLocaleString('zh-TW');
  $('liveState').textContent='已啟用 '+slots.filter(s=>state.live[s].enabled).length+' 個代碼區塊';
  const url=new URL(state.publicSite); if(url.protocol==='https:') $('siteLink').href=url.href;
  $('history').replaceChildren();
  if(!state.history.length) $('history').textContent='尚無發佈紀錄';
  for(const item of state.history){const button=document.createElement('button');button.textContent=(item.created==='初始空白設定'?item.created:new Date(item.created).toLocaleString('zh-TW'))+' · 載入草稿';button.addEventListener('click',()=>action(async()=>{if(dirty&&!confirm('尚未儲存的變更將被取代，繼續？'))return;await api('rollback',{revision:state.revision,id:item.id});await load();notify('已載入歷史版本，發佈後才會生效。');}));$('history').append(button);}
}
async function boot() {
  const auth=await api('session');csrf=auth.csrf||'';setupRequired=auth.setupRequired;
  $('auth').hidden=auth.authenticated;$('dashboard').hidden=!auth.authenticated;$('logout').hidden=!auth.authenticated;
  if(auth.authenticated){await load();return;}
  $('tokenLabel').hidden=!setupRequired;$('confirmLabel').hidden=!setupRequired;
  $('password').autocomplete=setupRequired?'new-password':'current-password';
  $('authTitle').textContent=setupRequired?'啟用營運後台':'管理員登入';
  $('authHint').textContent=setupRequired?'輸入部署時提供的啟用碼，並設定你的管理員密碼。':'登入後管理網站的代碼設定。';
  $('loginButton').textContent=setupRequired?'建立管理員':'登入後台';
  if(setupRequired&&!auth.setupAvailable){$('loginButton').disabled=true;notify('尚未設定安全啟用碼，請在伺服器設定 SETUP_TOKEN。',true);}
}
$('authForm').addEventListener('submit',e=>{e.preventDefault();action(async()=>{if(setupRequired&&$('password').value!==$('confirm').value)throw new Error('兩次密碼不一致。');const result=await api(setupRequired?'setup':'login',{password:$('password').value,token:$('token').value});csrf=result.csrf;for(const id of ['password','token','confirm'])$(id).value='';await boot();notify('已登入後台。');});});
$('logout').addEventListener('click',()=>action(async()=>{if(dirty&&!confirm('尚未儲存的變更將會遺失，仍要登出？'))return;await api('logout',{});csrf='';dirty=false;await boot();notify('已安全登出。');}));
for(const slot of slots){$(slot).addEventListener('input',markDirty);$(slot+'_enabled').addEventListener('change',markDirty);}
$('save').addEventListener('click',()=>action(async()=>{await api('draft',{revision:state.revision,settings:editorValue()});await load();notify('草稿已儲存，公開網站尚未變更。');}));
$('publish').addEventListener('click',()=>$('publishDialog').showModal());
$('cancelPublish').addEventListener('click',()=>$('publishDialog').close());
$('confirmPublish').addEventListener('click',()=>action(async()=>{await api('publish',{revision:state.revision,settings:editorValue()});$('publishDialog').close();await load();notify('設定已發佈，訪客重新載入網站後生效。');}));
$('reload').addEventListener('click',()=>action(async()=>{if(dirty&&!confirm('重新載入會捨棄尚未儲存的變更，繼續？'))return;await load();notify('已重新載入設定。');}));
$('disable').addEventListener('click',()=>action(async()=>{if(!confirm('確定停用所有公開網站的自訂代碼？目前草稿也會以停用版本取代。'))return;const settings=JSON.parse(JSON.stringify(state.live));for(const slot of slots)settings[slot].enabled=false;await api('publish',{revision:state.revision,settings});await load();notify('已停用所有自訂代碼。');}));
$('preview').addEventListener('click',()=>{const s=editorValue();const val=slot=>s[slot].enabled?s[slot].code:'';const html='<!doctype html><html><head><meta charset="utf-8">'+val('head')+'</head><body>'+val('body_start')+'<main><h1>代碼預覽</h1><p>此區域代表原本網站內容。</p></main>'+val('body_end')+'</body></html>';const frame=$('previewFrame');frame.onload=()=>{frame.onload=null;frame.contentWindow.postMessage(html,'*');};frame.src='/preview';$('previewPanel').hidden=false;});
$('closePreview').addEventListener('click',()=>{$('previewPanel').hidden=true;$('previewFrame').src='about:blank';});
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
boot().catch(e=>notify('無法載入後台：'+e.message,true));
