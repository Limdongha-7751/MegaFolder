'use strict';
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const quoteAttr = value => esc(value).replace(/\r/g,'&#13;').replace(/\n/g,'&#10;');
const I = (key, cls='') => `<svg class="icon ${cls}" aria-hidden="true"><use href="/icons.svg#${key}"></use></svg>`;
const attr = obj => Object.entries(obj).map(([k,v]) => `data-${k}="${esc(v)}"`).join(' ');
const btn = (act,title,icon,cls='',data={},extra='') => `<button type="button" class="btn ${cls}" data-act="${act}" ${attr(data)} ${extra}>${icon ? I(icon):''}${esc(title)}</button>`;
const ico = (act,title,icon,data={}) => btn(act,'',icon,'square plain',data,`aria-label="${esc(title)}" title="${esc(title)}"`);
const opt = (value,text,checked) => `<option value="${esc(value)}" ${checked?'selected':''}>${esc(text)}</option>`;
const fmt = s => !s?'':new Date(s).toLocaleString('ko-KR',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
const apiKey = $('meta[name="mf-token"]').content;
const dlg = $('#dialog');
const statics = {'수정':['edit','edit'],'검토':['review','review'],'유지':['keep','keep'],'미검사':['idle','history']};
const marker = (key,txt=key) => `<span class="status ${statics[key][0]}">${I(statics[key][1])}${esc(txt)}</span>`;
const fileIcon = f => {
  const ext = f.name.split('.').pop().toLowerCase();
  return `<span class="fileicon ${esc(ext)}">${I(ext==='csv'?'grid':['py','json'].includes(ext)?'code':'file')}</span>`;
};
const tone = d => ({B:'blue',A:'plum',C:'mint',D:'plum',E:'mint',F:'blue',G:'plum',H:'mint'})[d?.[0]] || 'steel';
const emblem = d => I(({B:'tool',A:'film',C:'leaf',D:'film',E:'branch',F:'pin',G:'grid',H:'settings'})[d?.[0]] || 'folder');
const states = {waiting:'대기',queued:'요청 준비',running:'분석 중',validating:'검증 중',stale:'이전 버전',failed:'실패',review:'검토 필요',limit:'한도 대기',complete:'완료'};
const sources = {local:'로컬 검사',ai:'AI 분석',user:'직접 추가'};
const labelTool = tool => tool==='claude'?'Claude Code':'GPT · Codex';
const navStorage = 'mega-folder-view';
const safeSaved = () => {try{return JSON.parse(sessionStorage.getItem(navStorage))||{};}catch{return {};}};
const prev = safeSaved();
const ui = {pid:prev.pid||'inbox',home:prev.home??true,origin:prev.origin||'local',tab:'files',filter:'전체',search:'',selected:null,linkFilter:'전체',compact:false,editing:false,draft:null};
let S, timer, poll, requestNo=0, inFlight=false, pendingFiles=[], preview=null, handoffId=0, showVerified=false;
const current = () => S.files.filter(f=>f.current);
const getFile = id => current().find(f=>f.id===id);
const findV = vid => S.files.find(f=>f.versionId===vid);
const isInbox = () => S.project.id==='inbox';
const byVersion = f => `${esc(f.name)} <span class="version">v${f.version}</span>`;
const activeJob = () => S.jobs.find(j=>j.rev===S.project.rev);
const activeTasks = s => Object.values(s.ai.probes).some(p=>p.status==='checking') ||
  Object.values(s.ai.demos).some(d=>['running','validating'].includes(d.state)) ||
  ['queued','running','validating'].includes(s.jobs[0]?.state);
function notify(text, bad=false) {
  clearTimeout(timer);
  $('.modal-status',dlg)?.remove();
  if(dlg.open){
    const el=document.createElement('div');
    el.className=bad?'modal-error':'modal-status';
    el.setAttribute('role',bad?'alert':'status');
    el.textContent=text;
    $('.modal-body',dlg).after(el);
    timer=setTimeout(()=>el.remove(),bad?6200:3500);
    return;
  }
  const el=$('#toast');
  el.className='show'+(bad?' bad':'');
  el.textContent=text;
  timer=setTimeout(()=>el.className='',bad?6200:3200);
}

async function action(b) {
  const d=b.dataset, id=d.id, act=d.act;
  if(act!=='menu')$('#shell').classList.remove('navopen');
  const mutate=async(op,values,notice)=>{
    const result=await call(op,values);
    dlg.close();await refresh();
    if(notice)notify(notice);
    return result;
  };
  const checks=()=>Object.fromEntries($$('input[name=proof]').map(i=>[i.value,i.checked]));
  switch(act) {
    case 'menu':$('#shell').classList.toggle('navopen');break;
    case 'close':dlg.close();break;
    case 'home':dlg.close();ui.home=true;await refresh(true);break;
    case 'projects':projectPicker();break;
    case 'compare':opinionsForm(id);break;
    case 'resetDemo':
      modal('예제를 처음부터 볼까요?',`<p>${esc(S.project.name)}의 처음 원문으로 새 시연 프로젝트를 엽니다. 지금 작업하던 버전과 검토 이력은 보존됩니다.</p>`,
            btn('close','취소','','plain')+btn('newDemo','새 예제 열기','refresh','primary'));break;
    case 'newDemo':{
      const fresh=await call('reset_demo');
      dlg.close();ui.pid=fresh.pid;ui.home=false;ui.origin='local';await refresh(true);notify('처음 원문으로 다시 시작합니다.');break;
    }
    case 'sample':await loadSample(d.variant);break;
    case 'sampleRow':chooseSample(Number(d.i));break;
    case 'sampleQuote':sampleQuote(Number(d.i));break;
    case 'open':dlg.close();ui.home=false;ui.pid=id;ui.origin='local';await refresh(true);break;
    case 'examples':
      modal('예제 프로젝트 불러오기',`<p class="muted">조건마다 독립된 프로젝트가 생깁니다. 저장된 판정 없이 원문부터 검사합니다.</p>${examplesHTML(true)}<p class="muted">단서 삭제는 핵심 기록을 제외합니다. 단서 교체는 같은 파일명으로 다른 기록을 사용합니다. 이름 가림은 확장자까지 바꿉니다.</p>`,btn('close','닫기'),'large-modal');break;
    case 'demo':{
      busy('예제 원문에서 연결을 찾는 중…');
      const r=await call('demo',{group:d.group,variant:d.variant});
      dlg.close();ui.pid=r.pid;ui.home=false;ui.origin='local';await refresh(true);
      notify('가상 기준본을 저장했습니다. 변경 내용을 확인하고 승인하세요.');break;
    }
    case 'tab':ui.tab=d.tab;render();break;
    case 'origin':ui.origin=d.origin;ui.selected=null;ui.filter='전체';await refresh();break;
    case 'create':projectForm(false);break;
    case 'settings':projectForm(true);break;
    case 'newProject':{
      const r=await call('create',{name:$('#pname').value,goal:$('#goal').value});dlg.close();
      ui.pid=r.pid;ui.home=false;ui.origin='local';await refresh(true);break;
    }
    case 'editProject':await mutate('settings',{name:$('#pname').value,goal:$('#goal').value,next:$('#next').value,tool:$('#provider').value,cross:$('#cross').checked},'프로젝트 설정을 저장했습니다.');break;
    case 'save':saveForm();break;
    case 'pick':$('#picker').click();break;
    case 'removePick':pendingFiles.splice(+d.i,1);renderPicked();break;
    case 'store':busy('원문을 저장하고 연결을 검사하는 중…');await storeFiles();break;
    case 'assign':{
      const target=$('#target').value;
      if(!target)throw Error('대상 프로젝트를 선택하세요.');
      await call('assign',{target,doc:id});ui.pid=target;ui.origin='local';await refresh(true);
      ui.selected=current().find(f=>f.id===id)?.versionId;renderRows();notify('분류를 완료했습니다. AI 전송 권한은 초기화됩니다.');break;
    }
    case 'editChange':ui.editing=true;ui.draft=S.change;filesView();$('#change').focus();break;
    case 'cancelChange':ui.editing=false;ui.draft=null;filesView();break;
    case 'change':{
      const text=$('#change').value.trim();
      if(!text)throw Error('변경할 내용을 적어 주세요.');
      busy('승인 내용을 현재 버전과 대조하는 중…');
      const r=await call('change',{text});
      await refresh(true);
      if(ui.origin==='local'&&current().some(f=>!f.blocked&&!f.impact)){
        notify('변경은 저장했지만 로컬 검증이 보류됐습니다. 이력을 확인하세요.',true);
      }else notify(!r.changed?'같은 결정이 이미 승인되어 있습니다.':ui.origin==='local'?'로컬 검사를 마쳤습니다. 원본은 보존됩니다.':'변경을 승인했습니다. AI 상태를 확인하세요.');
      break;
    }
    case 'filter':ui.filter=d.filter;ui.selected=null;renderRows();break;
    case 'resetFilter':ui.filter='전체';ui.search='';$('#search').value='';renderRows();break;
    case 'select':
      ui.selected=id;
      $$('.frow').forEach(x=>{x.classList.toggle('on',x.dataset.id===id);x.setAttribute('aria-pressed',String(x.dataset.id===id));});
      renderDetail();
      if(matchMedia('(max-width: 920px)').matches)$('#detail').scrollIntoView({behavior:'smooth',block:'start'});
      break;
    case 'linkFilter':ui.linkFilter=id;linksView();break;
    case 'edge':modal('연결 근거',edgeBody(S.links.find(r=>r.key===d.key)),btn('close','닫기','','plain'),'medium');break;
    case 'vote':await mutate('vote',{edge:d.key,decision:d.decision},d.decision==='accepted'?'관계를 확인했습니다.':d.decision==='rejected'?'관계를 거절하고 현재 근거를 갱신했습니다.':'후보로 되돌렸습니다.');break;
    case 'manual':manualForm();break;
    case 'readQuote':{
      const v=getFile($('#m-'+d.key).value);
      const result=await call('body',{vid:v.versionId});
      const el=$('#r-'+d.key);el.textContent=result.body;el.hidden=false;break;
    }
    case 'addLink':{
      const edge={fromId:$('#m-from').value,toId:$('#m-to').value,type:$('#m-type').value,fromQuote:$('#q-from').value,
        toQuote:$('#q-to').value,reason:$('#m-reason').value,uncertain:false};
      ui.linkFilter='전체';await mutate('vote',{edge,decision:'accepted',manual:true},'인용을 확인하고 연결을 등록했습니다.');break;
    }
    case 'body':await showBody(id,d.quote);break;
    case 'versions':versionsView(id);break;
    case 'version':{
      if(d.action==='discard'&&!d.confirmed){
        modal('폐기 처리',`<p>선택한 버전(${byVersion(findV(id))})을 검사와 인계에서 제외합니다. 이전 버전이 있으면 그 버전이 현행이 됩니다. 원문은 남고 복원할 수 있습니다.</p>`,
          btn('close','취소','','plain')+btn('version','폐기 처리','','primary',{id,action:'discard',confirmed:'1'}));break;
      }
      await mutate('version',{vid:id,action:d.action},'버전 상태를 갱신했습니다.');break;
    }
    case 'approve':await noteForm(id,true);break;
    case 'resolve':await noteForm(id);break;
    case 'unresolve':await mutate('resolve',{vid:id,note:''},'검토 항목을 다시 열었습니다.');break;
    case 'commitResolve':case 'commitApprove':{
      const note=$('#note').value.trim();
      if(!note)throw Error('확인한 내용을 간단히 기록하세요.');
      await mutate(act==='commitApprove'?'version':'resolve',{vid:id,action:'approve',note},'확인 근거를 기록했습니다.');break;
    }
    case 'revise':{const v=await call('body',{vid:id});saveForm([],findV(id),v.body);break;}
    case 'handoff':await openHandoff();break;
    case 'md':
    case 'copy':{
      if(!preview)throw Error('미리보기가 갱신될 때까지 기다려 주세요.');
      const fresh=await call('handoff',handoffData());
      if(!preview||fresh.token!==preview.token)throw Error('인계 내용이 바뀌었습니다. 창을 다시 열어 확인하세요.');
      if(act==='md'){
        saveBlob(new Blob([fresh.text],{type:'text/markdown;charset=utf-8'}),'HANDOFF.md');
        break;
      }
      if(!document.hasFocus())throw Error('이 창을 선택한 뒤 다시 복사하세요.');
      try{await navigator.clipboard.writeText(preview.text);}
      catch{
        const selection=window.getSelection(), range=document.createRange();range.selectNodeContents($('#preview'));selection.removeAllRanges();selection.addRange(range);
        if(!document.execCommand('copy'))throw Error('브라우저가 자동 복사를 제한했습니다. 선택한 인계문을 Ctrl+C로 복사하세요.');
      }
      notify('인계문을 클립보드에 복사했습니다.');break;
    }
    case 'download':{
      if(!preview)throw Error('미리보기가 갱신될 때까지 기다려 주세요.');
      const blob=await call('zip',{...handoffData(),token:preview.token});
      saveBlob(blob,'MegaFolder_'+($('#mode').value==='review'?'검토용':'확정')+'_HANDOFF.zip');
      break;
    }
    case 'ai':aiDialog();break;
    case 'check':await call('check');await refresh();renderAIStatus();break;
    case 'resume':await call('resume');await refresh();renderAIStatus();break;
    case 'disable':await call('disable');await refresh();aiDialog();break;
    case 'toggleScope':{
      const items=$$('input[name=scope]:not(:disabled)');
      const state=items.some(x=>!x.checked);items.forEach(x=>x.checked=state);break;
    }
    case 'saveScope':await mutate('scope',{vids:$$('input[name=scope]:checked').map(x=>x.value)},'AI 전송 범위를 저장했습니다. 연결 전에는 보내지 않습니다.');break;
    case 'consent':consentDialog(d.tool);break;

    case 'enable':await call('enable',{tool:d.tool,checks:checks(),after:$('#after').checked?'unchanged':'unknown',
      vids:current().filter(f=>f.allowAI).map(f=>f.versionId),choices:$$('input[name=choice]:checked').map(n=>n.value),
      future:$('#future').checked});await refresh();aiDialog();break;
    case 'help':modal('처음 사용하는 분께',`<ol class="guide">
      <li><b>예제를 열거나 내 파일을 저장하세요.</b><p>미분류 자료는 분류 제안을 확인한 뒤 이동하세요. 같은 이름의 다른 내용은 새 버전이 됩니다.</p></li>
      <li><b>연결 탭에서 양쪽 원문을 확인하세요.</b><p>후보를 확인·거절하거나 근거가 있는 연결을 추가할 수 있습니다.</p></li>
      <li><b>변경을 승인하고 경로를 따라가세요.</b><p>수정은 현재 내용과의 충돌, 검토는 불확실한 대상, 유지는 이미 반영되었거나 영향이 없는 자료입니다. 미검사는 판단하지 않은 자료입니다.</p></li>
      <li><b>수정본을 저장하고 인계하세요.</b><p>버전을 승인한 뒤 검토를 마쳐야 확정 인계가 가능합니다. 과거 결정은 이력에서 확인합니다.</p></li>
      </ol><div class="notice">${I('info')}<p>로컬 검사는 어휘·구조·산식을 이용합니다. 구독형 AI는 별도 검증을 통과한 경우만 작동합니다. 어느 쪽이든 최종 판단은 사용자가 합니다.</p></div>`,
      btn('examples','예제 보기','grid')+btn('close','확인','','primary'));break;
    case 'retry':await refresh(true);break;
  }
}
function showError(err){
  const msg=err.message||'상태를 확인할 수 없습니다.';
  if(dlg.open){
    let node=$('.modal-error',dlg);
    if(!node){node=document.createElement('div');node.className='modal-error';node.setAttribute('role','alert');$('.modal-body',dlg).after(node);}
    node.textContent=msg;
  } else notify(msg,true);
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-act]');
  if(!b||inFlight||b.disabled)return;
  inFlight=true;
  $('.modal-error',dlg)?.remove();
  try{await action(b);}
  catch(err){if(err.code==='stale'){dlg.close();await refresh();}showError(err);}
  finally{busy('');inFlight=false;}
});
document.addEventListener('input',e=>{
  const el=e.target;
  if(el.id==='search'){ui.search=el.value;renderRows();}
  if(el.id==='change')ui.draft=el.value;
  if(el.id==='instruction')previewHandoff().catch(showError);
});
document.addEventListener('change',e=>{
  const el=e.target;
  if(el.id==='picker'){pendingFiles.push(...el.files);el.value='';renderPicked();}
  if(el.id==='private'){$('#transfer').disabled=el.checked;if(el.checked)$('#transfer').checked=false;}
  if(el.id==='mode'||el.name==='include')previewHandoff().catch(showError);
  if(el.id==='m-from'||el.id==='m-to'){$('#r-'+el.id.slice(2)).hidden=true;$('#q-'+el.id.slice(2)).value='';}
});
document.addEventListener('dragover',e=>{
  if(e.dataTransfer.types.includes('Files')){e.preventDefault();$('.drop')?.classList.add('drag');}
});
document.addEventListener('dragleave',()=>$('.drop')?.classList.remove('drag'));
document.addEventListener('drop',e=>{
  e.preventDefault();
  $('.drop')?.classList.remove('drag');
  if(!S||inFlight||!e.dataTransfer.files.length)return;
  if(dlg.open&&!$('#picker'))return showError(Error('열린 창을 닫은 뒤 자료를 끌어놓으세요.'));
  if(dlg.open){pendingFiles.push(...e.dataTransfer.files);renderPicked();}
  else saveForm([...e.dataTransfer.files]);
});
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#shell').classList.remove('navopen');});
dlg.addEventListener('close',()=>{
  if(dlg.open)return;
  pendingFiles=[];preview=null;handoffId++;
  if(showVerified&&!inFlight){showVerified=false;openVerified().catch(showError);}
});
refresh(true).then(()=>{if(location.hash==='#connect'){history.replaceState(null,'','/');aiDialog();}}).catch(e=>{$('#main').innerHTML=empty('작업실을 열지 못했습니다',e.message,btn('retry','다시 시도','refresh','primary'),'warn');});

function difference(text,open=false){
  if(!text)return '';
  let changes;
  if(!text.startsWith('--- 이전\n+++ 현재\n'))changes=`<p class="muted">${esc(text)}</p>`;
  else{
    const rows=text.split('\n').slice(2);
    changes=`<div class="revision-diff" tabindex="0" aria-label="버전 간 차이">${rows.map((line,i)=>{
      if(line.startsWith('@@ '))return i?'<hr>':'';
      const [tone,label]=line[0]==='-'?['del','이전']:line[0]==='+'?['ins','현재']:['context','동일'];
      return `<div class="${tone}"><small>${label}</small><span>${esc(line.slice(1))||' '}</span></div>`;
    }).join('')}</div>`;
  }
  return `<details ${open?'open':''}><summary>이전 버전과 다른 부분</summary>${changes}</details>`;
}
async function showBody(id,q=''){
  const f=findV(id);
  if(!f)throw Error('현재 프로젝트의 버전을 선택하세요.');
  const b=await call('body',{vid:id});
  const index=q?b.body.indexOf(q):-1;
  const text=index<0?esc(b.body):esc(b.body.slice(0,index))+'<mark>'+esc(q)+'</mark>'+esc(b.body.slice(index+q.length));
  modal(f.name+' · v'+f.version,
    `<div class="across"><span class="muted">${esc(f.source)} · ${fmt(f.created)}</span><span class="pill">${f.discarded?'폐기본':f.approved?'승인본':'승인 대기'}</span></div>
    <pre class="raw">${text}</pre>
    ${f.approved?`<p class="muted">승인 ${fmt(f.approved)} · ${esc(f.memo)}</p>`:''}
    ${difference(b.diff)}
    <details><summary>원문 해시 · SHA-256</summary><code>${esc(b.sha)}</code></details>`,
    btn('versions','버전 관리','history','plain',{id})+(!f.discarded&&!f.blocked?btn('revise','수정본 만들기','edit','primary',{id}):'')+btn('close','닫기'),'medium');
  $('mark',dlg)?.scrollIntoView({block:'nearest'});
}
function versionsView(vid){
  const doc=findV(vid);
  modal('버전 관리',`<h3>${esc(doc.name)}</h3><p class="muted">최신 미폐기 버전이 검사 대상입니다. 과거 승인 기록과 원문은 보존됩니다.</p>
    ${S.files.filter(f=>f.id===doc.id).map(f=>{
      const data={id:f.versionId};
      return `<div class="version-card"><div class="across"><b>v${f.version} · ${f.current?'현재 버전':f.discarded?'폐기됨':'이전 버전'}</b>
      <span class="muted">${fmt(f.created)} · ${esc(f.source)}</span></div><p>${esc(f.blocked||'')} ${f.approved?'승인 '+fmt(f.approved)+' · '+esc(f.memo):'미승인'}</p>
      <div class="actions wrap">${btn('body','원문','eye','small',data)}
      ${f.current&&!f.approved&&!f.blocked?btn('approve','이 버전 승인','keep','small',data):''}
      ${!f.discarded&&!f.risk?btn('version',f.private?'비공개 해제':'비공개','lock','small',{...data,action:f.private?'public':'private'}):''}
      ${btn('version',f.discarded?'복원':'폐기 처리','','plain small',{...data,action:f.discarded?'restore':'discard'})}</div></div>`;
    }).join('')}`,btn('close','닫기','','primary'),'medium');
}
async function noteForm(vid,approve=false){
  const f=findV(vid);
  const body=approve?await call('body',{vid}):null;
  modal(approve?'버전 승인':'검토 기록',`<h3>${byVersion(f)}</h3>
    <p class="muted">${approve?'원문을 직접 확인한 뒤 현재 버전을 승인하세요. 승인해도 해결되지 않은 변경 항목은 인계에서 제외됩니다.':
    '수정이 필요하다면 수정본을 먼저 저장하세요. 현재 버전을 그대로 사용해도 되는 경우에만 근거를 남기세요.'}</p>
    ${approve?`<p class="muted">승인할 원문</p><pre class="raw sample">${esc(body.body)}</pre>
      ${difference(body.diff,true)}`:citation(vid,f.impact.quote,f.impact.suggestion)}
    <label class="field">${approve?'승인 근거':'현재 버전을 유지하는 근거'}<textarea autofocus maxlength="300" id="note" placeholder="확인한 내용을 적어 주세요."></textarea></label>`,
    btn('close','취소','','plain')+btn(approve?'commitApprove':'commitResolve',approve?'버전 승인':'확인 완료','keep','primary',{id:vid}),approve?'medium':'');
}
function manualForm(){
  const options=current().filter(f=>!f.blocked&&(ui.origin==='local'||f.allowAI));
  if(options.length<2)throw Error('현재 검사 범위에 자료가 두 개 이상 필요합니다.');
  const side=(key,index)=>`<div><label class="field">${index?'영향을 받는 자료':'근거 자료'}<select id="m-${key}">${options.map((f,i)=>opt(f.id,f.name+' · v'+f.version,i===index)).join('')}</select></label>
    <label class="field">원문 인용<textarea id="q-${key}" maxlength="240" placeholder="해당 버전의 연속된 구절을 입력하세요."></textarea></label>
    ${btn('readQuote','원문 펼치기','eye','small',{key})}<pre class="raw sample" id="r-${key}" hidden></pre></div>`;
  modal('직접 연결 추가',`<div class="fields2">${side('from',0)}${side('to',1)}</div>
    <label class="field">관계<select id="m-type">${S.types.map(s=>opt(s,s,false)).join('')}</select></label>
    <label class="field">연결 이유<input id="m-reason" maxlength="350" placeholder="두 자료가 어떻게 연결되나요?"></label>`,
    btn('close','취소','','plain')+btn('addLink','검증 후 추가','plus','primary'),'medium');
}
function saveBlob(blob,name){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);link.download=name;
  dlg.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(link.href),20000);
  notify(name+' 파일을 준비했습니다.');
}
function handoffData(){
  return {mode:$('#mode').value,selected:$$('input[name=include]:checked').map(el=>el.value),instruction:$('#instruction').value};
}
async function previewHandoff(){
  const n=++handoffId;
  const input=handoffData();
  preview=null;
  if(!input.selected.length&&input.mode==='final'){input.mode='review';$('#mode').value='review';}
  const r=await call('handoff',input);
  if(n!==handoffId||!dlg.open)return;
  preview=r;
  $('#preview').textContent=r.text;
  $('#mode option[value=final]').disabled=!r.finalOK;
  $('#handoff-state').textContent=`포함 ${r.included.length}개 · 제외 ${r.excluded}개 · 미해결 ${r.remaining}개`;
}
async function openHandoff(){
  const r=await call('handoff');
  const eligible=S.files.filter(f=>r.eligible.includes(f.versionId));
  modal('다음 AI에 넘기기',`<div class="handoff-grid"><section>
    <label class="field">인계 종류<select id="mode"><option value="review">검토용 인계</option><option value="final" ${!r.finalOK?'disabled':''}>확정 인계</option></select></label>
    <p class="muted">${r.finalOK?'선택한 승인본으로 확정 인계가 가능합니다.':'미해결 항목이 없고 선택한 승인본이 있을 때 확정할 수 있습니다.'}</p>
    <label class="field">다음 작업 지시<textarea id="instruction" maxlength="900" placeholder="비워 두면 기본 지시를 사용합니다.">${esc(S.project.next)}</textarea></label>
    <h3>포함할 승인본</h3><div class="checklist">${eligible.map(f=>`<label class="check"><input name="include" type="checkbox" value="${f.versionId}" checked>${byVersion(f)}</label>`).join('')||'<p class="muted">지금은 인계문만 내려받을 수 있습니다.</p>'}</div>
    <p class="muted">미승인·폐기·민감 자료와 충돌 버전은 제외합니다. ZIP은 이 기기에 다운로드됩니다.</p></section>
    <section><div class="across"><b>HANDOFF.md</b><span class="muted" id="handoff-state"></span></div><pre id="preview" class="raw"></pre></section></div>`,
    btn('copy','인계문 복사','copy')+btn('md','HANDOFF.md 다운로드','download')+btn('download','ZIP 다운로드','download','primary'),'large-modal','handoff');
  await previewHandoff();
}
function renderAIStatus(){
  const node=$('#aistatus');
  if(!node)return;
  const j=activeJob();
  node.innerHTML=`<div class="notice ${S.ai.networkRestricted?'warning':''}">${I('safe')}<div><b>${S.ai.networkRestricted?'네트워크 제한 · 모델 호출 보류':'추가 지출 허용액 0원'}</b>
    <p>${S.ai.networkRestricted?'이 환경에서는 CLI로 자료를 전송하지 않습니다. 로컬 검사는 계속 사용할 수 있습니다.':'서명, 인증, 잔여 포함량과 유료 사용 차단을 모두 확인해야 분석을 시작합니다.'}</p></div></div>
    <div class="providers">${['codex','claude'].map(t=>{
      const p=S.ai.probes[t], proof=S.ai.demos[t]||(S.ai.availableProof?.[t]?{state:'confirmed',cached:true,requests:0}:null),ok=p?.status==='preflight_only';
      return `<div><div class="across"><b>${labelTool(t)}</b><span class="pill">${S.ai.enabled.includes(t)?'범위 승인됨':ok?'로그인 확인':p?.status==='checking'?'확인 중':'연결 대기'}</span></div>
      <p>${ok?`공식 서명 확인 · ${esc(p.version)}<br>${t==='codex'?'ChatGPT 로그인 · 구독 유형 미확인':'claude.ai · firstParty · 개인 Pro'}`:
        esc(S.errors[p?.status]||'모델을 부르지 않고 인증부터 확인합니다.')}</p>
      ${proof?`<small>${proof.cached?'저장된 연결 검증':'가상 검증'} ${esc(proof.state==='verified'?'성공':proof.state==='confirmed'?'확인됨':states[proof.state])} · ${proof.requests}회 ${esc(S.errors[proof.code]||'')}</small>`:''}
      ${ok&&!S.ai.networkRestricted&&!S.ai.enabled.includes(t)&&['verified','confirmed'].includes(proof?.state)?
      btn('consent','전후 잔액 확인 및 연결','safe','small',{tool:t}):''}</div>`;
    }).join('')}</div>
    <div class="actions wrap">${btn('check','서명·로그인 검사','refresh','small',{},activeTasks(S)?'disabled':'')}
    ${S.ai.enabled.length?btn('disable','전송 승인 해제','lock','small'):''}
    ${j?btn('resume','대기 상태 다시 확인','history','small'):''}</div>
    ${j?`<div class="jobline"><b>${esc(labelTool(j.provider))} · ${esc(states[j.state])} · 모델 요청 ${j.requests}회</b>
      <p>${j.validation==='primary_only'?'기본 결과만 검증됨 · 보조 분석 중단 · ':''}${esc(S.errors[j.code]||'')} ${j.secondary?'보조 요청 '+j.secondary+'회':''}</p></div>`:''}`;
}
function aiDialog(){
  if(S.studio){
    modal('촬영용 작업실',`<p>개인 작업실과 분리된 로컬 시연 환경입니다. 실제 모델 요청은 보내지 않습니다.</p><a href="/verify" class="verify-link">${I('branch')} 저장된 독립 실험 기록 보기 ${I('arrow')}</a><p class="muted">일반 실행의 가상 실험 기록만 읽습니다. 새 촬영을 시작하려면 촬영용 실행 파일을 다시 여세요.</p>`,btn('close','닫기'));
    return;
  }
  const fs=current();
  modal('AI 연결 관리',`<a href="/verify" class="verify-link">${I("spark")} 독립 분석 · 드라마와 공연으로 실제 연결 확인 ${I("arrow")}</a><div id="aistatus"></div>
    <p class="muted">공식 화면에서 현재 계정의 포함량을 확인하세요. 계정 설정은 변경하지 않습니다.</p>
    <div class="actions wrap"><a class="btn small" href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer">ChatGPT 사용량 ${I('external')}</a>
    <a class="btn small" href="https://claude.ai/settings/usage" target="_blank" rel="noreferrer">Claude 사용량 ${I('external')}</a></div>
    ${fs.length?`<hr><div class="across"><h3>전송 범위 · ${esc(S.project.name)}</h3>${btn('toggleScope','전체 선택·해제','','plain small')}</div>
    <p class="muted">아래 버전의 파일명과 본문, 승인한 변경 및 근거만 전송합니다. 체크하지 않은 버전은 미검사입니다.</p>
    <div class="checklist">${fs.map(f=>`<label class="check"><input type="checkbox" name="scope" value="${f.versionId}" ${f.allowAI?'checked':''} ${f.blocked?'disabled':''}>${byVersion(f)} ${esc(f.blocked)}</label>`).join('')}</div>`:''}
    <details><summary>분석 기록</summary>${S.jobs.map(j=>`<p class="muted">${fmt(j.updated)} · ${esc(labelTool(j.provider))} · ${states[j.state]} · 요청 ${j.requests}회 · 캐시 ${j.receipts?.filter(x=>x.cache).length||0}건 · ${j.elapsed} ms · ${esc(j.code||j.validation||'대기')}</p>`).join('')||'아직 분석 기록이 없습니다.'}</details>`,
    btn('close','닫기','','plain')+(fs.length?btn('saveScope','범위 저장','keep','primary'):''),'medium','ai');
  renderAIStatus();
}
function consentDialog(tool){
  const confirm=['verified','confirmed'].includes(S.ai.demos[tool]?.state)||!!S.ai.availableProof?.[tool];
  if(!confirm)throw Error('독립 검증과 유료 잔액 확인을 먼저 완료하세요.');
  const files=current().filter(f=>f.allowAI);
  const checks={personal:'웹 화면과 CLI가 같은 개인 계정입니다. 조직 계정이 아닙니다.',allowance:'공식 화면의 모든 관련 한도에 포함량이 충분히 남았습니다.',
    noCredits:'유료 크레딧 잔액이 0이고 자동 차감되지 않습니다.',noOverage:'추가 사용, 초과 과금, 유료 전환이 모두 차단됐습니다.',noReload:'자동 충전이 꺼져 있습니다.',
    standard:'구독 포함 일반 모드이며 추가 요금이 발생하는 옵션이 없습니다.',network:'이 환경은 외부 네트워크 사용이 허용됩니다.',
    consent:confirm?'이 프로젝트에서 5분간 자동 분석을 허용합니다. 변경 건당 이 서비스에 최대 2회 요청합니다.':'가상 문서 4개만 이 제공자에 한 번 보내는 데 동의합니다.'};
  modal(labelTool(tool)+(confirm?' · 전송 승인':' · 가상 검증'),`<p class="notice">하나라도 확인할 수 없으면 닫으세요. 로그인만으로 비용을 보장할 수 없습니다.</p>
    ${Object.entries(checks).map(([k,t])=>`<label class="check"><input type="checkbox" name="proof" value="${k}">${t}</label>`).join('')}
    ${confirm?`<label class="check"><input type="checkbox" id="after">검증 후 공식 사용량 화면을 새로 확인했고 유료 차감이 없습니다.</label>
       <h3>${esc(S.project.name)} · ${files.length}개 버전</h3>
       <p>${files.map(f=>byVersion(f)).join(' · ')}</p>
       ${isInbox()?'<p>분류 후보로 제공할 프로젝트 이름</p>'+S.projects.filter(p=>p.id!=='inbox').map(p=>`<label class="check"><input name="choice" type="checkbox" value="${p.id}">${esc(p.name)}</label>`).join(''):''}
       <label class="check"><input id="future" type="checkbox">승인 시간 안에 직접 전송 허용을 표시한 새 자료도 자동 검사</label>`:''}`,
    btn('close','취소','','plain')+btn('enable','승인하고 재개','safe','primary',{tool}),'medium');
}

function citation(vid,quote,suggestion=''){
  return `<button class="quote" data-act="body" data-id="${vid}" data-quote="${quoteAttr(quote)}"><div class="across"><b>${I('quote')} 원문 인용</b>${I('external')}</div><span>${evidenceHTML(quote,suggestion)}</span></button>`;
}
function shortPath(f){
  const node=$('#trail'),row=f?.impact;
  if(!node)return;
  if(!row?.evidence.length){node.replaceChildren();node.hidden=true;return;}
  const steps=[...row.evidence,{versionId:f.versionId,quote:row.quote}];
  node.hidden=false;
  node.innerHTML=`<strong>${I('branch')} 근거 경로</strong><div class="trailway">${steps.map((s,i)=>{
    const file=findV(s.versionId);
    const heading=file.name+' · v'+file.version+' 원문';
    return `${i?I('chev'):''}<button type="button" data-act="body" data-id="${file.versionId}"
      data-quote="${quoteAttr(s.quote)}" title="${esc(heading)}" aria-label="${esc(heading)}">${esc(file.name.replace(/\.[^.]+$/,''))}</button>`;
  }).join('')}</div>`;
}
function pathView(row,f){
  if(!row.evidence.length)return '';
  const path=[...row.evidence,{id:f.id,versionId:f.versionId,quote:row.quote}];
  return `<section class="path-sec"><h3>영향 전파 경로 <span>${path.length}개 자료</span></h3>
    <ol class="path">${path.map((p,i)=>{
      const other=findV(p.versionId);
      return `<li><button data-act="body" data-id="${p.versionId}" data-quote="${quoteAttr(p.quote)}">
        <span class="number">${i+1}</span><div><b>${byVersion(other)}</b><p>${esc(p.quote)}</p></div>${I('chev')}</button></li>`;
    }).join('')}</ol></section>`;
}
function proposedPair(suggestion){
  const parts=(suggestion||'').split(/→|->|⇒/);
  if(parts.length!==2||!parts.every(x=>x.trim()))return null;
  const before=parts[0].trim(),after=parts[1].trim().replace(/(?:으로|로)\s*(?:변경|수정|교체)하세요[.!]?$/,'').trim();
  const first=before.match(/[‘“'"]([^’”'"]{1,180})[’”'"]$/);
  const second=after.match(/^[‘“'"]([^’”'"]{1,180})[’”'"]$/);
  if(first&&second)return [first[1],second[1]];
  const amount=before.match(/(?:^|\s)([-+]?\d[\d.,:]*(?:\s*(?:초|분|시간|살|세|점|원|도|회|명|kg|g|%|℃))?)$/);
  if(amount&&/^[-+]?\d[\d.,:]*(?:\s*(?:초|분|시간|살|세|점|원|도|회|명|kg|g|%|℃))?$/.test(after))return [amount[1],after];
  return after?[before,after]:null;
}
function evidenceHTML(quote,suggestion=''){
  const old=proposedPair(suggestion)?.[0]||suggestion?.match(/[‘“'"]([^’”'"]+)[’”'"](?:을|를)\s*[‘“'"]/)?.[1];
  if(!old)return `<mark>${esc(quote)}</mark>`;
  // Match the whole original expression once. Shared numbers can refer to different settings.
  const start=quote.indexOf(old),end=start+old.length;
  if(start<0||quote.indexOf(old,start+1)>=0)return esc(quote);
  if((/^\d/.test(old)&&/\d/.test(quote[start-1]||''))||(/\d$/.test(old)&&/\d/.test(quote[end]||'')))return esc(quote);
  return esc(quote.slice(0,start))+'<mark>'+esc(old)+'</mark>'+esc(quote.slice(end));
}
function pointOfView(f){
  const o={...f.opinions,...f.trialOpinions},sources=[['local','로컬 분석'],['codex','GPT'],['claude','Claude'],['ai','최종 검증']];
  const hasAI=!!(o.codex||o.claude);
  if(!o.local&&!hasAI)return '';
  const decision=f.review?'검토 기록 있음':f.approved?(f.memo?.includes('가상')?'예제 승인본':'버전 승인됨'):'승인 대기';
  return `<section class="opinions">
    <div class="across"><h3>분석 비교</h3>${btn('compare','근거 대조','branch','small plain',{id:f.versionId})}</div>
    <div class="compare-steps">${sources.map(([k,t])=>{
       const v=o[k];
       return `<div><small>${t}</small>${v?marker(v.state):'<span class="undone">미실행</span>'}</div>`;
    }).join('')}</div>
    <div class="decision">${I('safe')}<span>사용자 결정 · ${esc(decision)}</span><small>${f.trialOpinions?'저장된 독립 실험':hasAI?'인용 검증':'로컬 결과만'}</small></div>
  </section>`;
}
function opinionsForm(vid){
  const f=findV(vid),o={...f.opinions,...f.trialOpinions};
  const panel=(name,row,missing)=>`<section class="column-op"><div class="across"><h3>${name}</h3>${row?marker(row.state):'<span class="undone">미실행</span>'}</div>
     ${row?`<p>${esc(row.reason)}</p>
        <blockquote>${evidenceHTML(row.quote,row.suggestion)}</blockquote>
        ${row.suggestion?`<p class="proposal">${esc(row.suggestion)}</p>`:''}
        ${row.question?`<p>${esc(row.question)}</p>`:''}
        ${row.evidence.map(e=>`<p class="muted">${esc(findV(e.versionId)?.name)} · ${esc(e.quote)}</p>`).join('')}`:`<p class="muted">${missing}</p>`}</section>`;
  const conflict=!!(o.codex&&o.claude&&o.ai?.state==='검토');
  modal('판단과 원문 · '+f.name,`<p class="muted">v${f.version} · ${esc(f.review||'버전 승인과 변경에 대한 동의는 따로 기록합니다.')}</p>
    ${f.trialOpinions?`<div class="notice">${I('history')}<div><b>저장된 독립 실험 · ${S.experiment.providers.map(labelTool).join(' · ')}</b><p>원문과 변경 요청이 일치해 검증된 응답을 다시 표시합니다. 이 작업에서는 요청을 보내지 않았습니다. 사용자 결정과 인계는 선택한 검사 결과를 따릅니다.</p></div></div>`:''}
    ${conflict?'<div class="notice warning">두 분석기의 판단 또는 근거를 대조하세요. 자동으로 수정하지 않습니다.</div>':''}
    <div class="opinions-grid">${panel('GPT · Codex',o.codex,'이 버전의 검증된 GPT 응답이 없습니다.')}
       ${panel('Claude',o.claude,'독립 검토를 실행하지 않았거나 검증된 응답이 없습니다.')}
       ${panel('로컬 분석',o.local,'근거를 확인할 수 없습니다.')}
       ${panel('최종 검증',o.ai,'검증할 모델 응답이 없습니다. 현재는 로컬 판단만 확인할 수 있습니다.')}</div>
    <div class="notice">${I('safe')}<div><b>사용자 결정 · ${f.approved?'버전 승인됨':'승인 대기'}</b>
    <p>${esc(f.review||f.memo||'이 변경에 대한 검토 기록이 없습니다.')}</p></div></div>`,
    btn('close','닫기','','plain')+btn('body','원문 보기','eye','primary',{id:vid}),'large-modal');
}
function changePreview(suggestion){
  const parts=proposedPair(suggestion);
  if(!parts)return `<div class="action-note"><strong>수정 제안</strong>${esc(suggestion)}</div>`;
  return `<div class="delta"><div><small>변경 전</small><strong>${esc(parts[0].trim())}</strong></div>${I('arrow')}<div><small>변경 제안</small><strong>${esc(parts[1].trim())}</strong></div></div>`;
}
function runStatus(){
  if(isInbox())return '';
  const job=activeJob(),tool=S.project.primary_tool;
  const fromCache=job?.receipts?.filter(r=>r.cache).length||0;
  const extra=job?.secondary?' · Claude '+job.secondary+'회':'';
  const allowed=S.ai.enabled.includes(tool);
  const label=ui.origin==='local'?'로컬 분석':job?.validation==='passed'||job?.validation==='primary_only'?labelTool(tool)+' · 검증 결과':'AI 분석 대기';
  const status=activeTasks(S)?states[job?.state]||'연결 점검':allowed?'자동 분석 허용 중':S.studio?'시연 전용':S.ai.networkRestricted?'외부 통신 차단':'자동 전송 꺼짐';
  const trial=S.project.demo?.split('/')[0];
  return `<div class="run-status"><div class="run-identity">${I(ui.origin==='local'?'db':'spark')}<b>${esc(label)}</b><span>${esc(status)}</span></div>
    <div class="run-tools"><span>${S.experiment?'실험 기록 있음 · ':''}${fromCache?'검증 캐시 '+fromCache+'건 · ':''}이 작업 요청 ${job?.requests||0}회${extra}</span>
     ${['D','E'].includes(trial)?`<a href="/verify#${trial}">독립 실험 보기 ${I('chev')}</a>`:btn('ai','연결 관리','chev','plain small')}</div></div>`;
}

function compareBox(r){
  if(!r.opinions)return '';
  return `<details class="opinion"><summary>두 분석기의 원문과 의견</summary>
    ${Object.entries(r.opinions).map(([t,v])=>`<div><b>${labelTool(t)} · ${esc(v?.state||v?.type||'근거 없음')}</b>
    ${v?`<blockquote>${esc(v.quote||v.fromQuote)} ${esc(v.toQuote)}</blockquote><p>${esc(v.reason)} ${esc(v.suggestion)}</p>`:''}</div>`).join('')}</details>`;
}
function renderDetail(){
  const f=findV(ui.selected);
  shortPath(f);
  $('#detail').scrollTop=0;
  if(!f){$('#detail').innerHTML=empty('자료를 선택하세요','오른쪽에서 원문과 버전을 확인합니다.','','file');return;}
  const r=f.impact;
  const versions=S.files.filter(t=>t.id===f.id);
  const confirmed=versions.find(t=>t.approved&&!t.discarded);
  const rels=S.links.filter(t=>t.decision!=='rejected'&&[t.fromId,t.toId].includes(f.id));
  const noMatch=ui.origin==='ai'&&S.change&&!r;
  let content='';
  if(f.discarded||f.blocked)content=`<div class="notice">${I('lock')}<div><strong>${esc(f.blocked||'폐기된 버전')}</strong><p>분석·전송과 인계에서 제외합니다.</p></div></div>`;
  else if(isInbox()){
    const rec=S.recommendations.find(t=>t.id===f.id);
    const projects=S.projects.filter(p=>p.id!=='inbox');
    content=`<div class="block"><h3>분류 추천</h3><p>${esc(rec?.reason||'유사한 프로젝트를 찾지 못했습니다. 직접 지정할 수 있습니다.')}</p>
      ${rec?citation(f.versionId,rec.quote):''}
      ${projects.length?`<label class="field">프로젝트<select id="target">${opt('','프로젝트 선택',!rec?.targetId)}${projects.map(p=>opt(p.id,p.name,p.id===rec?.targetId)).join('')}</select></label>
        ${btn('assign','이 프로젝트로 이동','arrow','primary wide',{id:f.id})}`:''}
      ${btn('create','새 프로젝트 만들기','plus','plain wide')}</div>`;
  }else if(r){
    content=`<section class="verdict ${statics[f.state][0]}">
      <div class="across">${marker(f.state)}<span>${ui.origin==='local'?'로컬 검사 · 제안':'AI · 인용 검증됨'}</span></div>
      <p>${esc(r.reason)}</p>
      ${r.suggestion?changePreview(r.suggestion):''}
      ${r.question?`<div class="action-note"><strong>확인 질문</strong>${esc(r.question)}</div>`:''}</section>
      ${citation(f.versionId,r.quote,r.suggestion)}${pointOfView(f)}${pathView(r,f)}
      ${f.review?`<div class="notice"><div><b>검토 완료</b><p>${esc(f.review)}</p></div>${btn('unresolve','다시 열기','','small',{id:f.versionId})}</div>`:
      f.state!=='유지'?`<div class="review-actions">${btn('revise','수정본 만들기','edit','secondary small',{id:f.versionId})}
       ${f.approved?btn('resolve','검토 기록','keep','plain small',{id:f.versionId}):''}</div>`:''}`;
  }else if(noMatch){
    content=f.trialOpinions?pointOfView(f)+`<p class="muted">이 자료의 독립 실험은 이미 저장되었습니다. ‘근거 대조’에서 확인하세요. 프로젝트에 새 요청을 보내지 않습니다.</p>`:empty('미검사',f.allowAI?'현재 버전에 대한 AI 검증 결과를 기다리고 있습니다.':'전송 범위에서 제외된 버전입니다.',btn('ai','전송 범위 확인','settings','small'),'history');
  }else if(S.change&&ui.origin==='local'){
    content=empty('미검사','현재 변경의 근거를 검증하지 못했습니다. 이력을 확인하세요.',btn('tab','이력 확인','history','small',{tab:'history'}),'warn');
  }else{
    content=`<div class="helptext">${I('info')}<span>변경을 승인하면 이곳에 판단 근거와 수정할 내용을 표시합니다.</span></div>
      <h3>연결된 자료 <span>${rels.length}</span></h3>
      ${rels.slice(0,4).map(t=>{
        const left=t.fromId===f.id,o=getFile(left?t.toId:t.fromId);
        return `<button class="relpeek" data-act="edge" data-key="${t.key}"><b>${byVersion(o)}</b><span>${esc(t.type)} · ${esc(t.decision==='accepted'?'확인됨':'후보')}</span>
          <p>${esc(left?t.fromQuote:t.toQuote)}</p></button>`;
      }).join('')||'<p class="muted">지금 확인할 연결이 없습니다.</p>'}${rels.length?btn('tab','전체 연결 보기','branch','plain small',{tab:'links'}):''}`;
  }
  $('#detail').innerHTML=`<div class="across panehead"><h2>${isInbox()?'프로젝트 분류':r?'판단 근거':'자료 상세'}</h2>
    ${btn('versions','버전 '+versions.length,'history','small plain',{id:f.versionId})}</div>
    <div class="detailname">${fileIcon(f)}<div><strong>${byVersion(f)}</strong><span>${esc(f.source)} · ${fmt(f.created)}</span></div></div>
    <div class="filebuttons">${btn('body','원문 보기','eye','small',{id:f.versionId})}
       ${f.discarded?btn('version','복원','refresh','small',{id:f.versionId,action:'restore'}):
         !f.approved&&!f.blocked?btn('approve','버전 승인','keep','small',{id:f.versionId}):btn('versions','버전 관리','settings','small',{id:f.versionId})}</div>
    ${confirmed&&confirmed.versionId!==f.versionId?`<div class="helptext">이전 승인본은 v${confirmed.version}입니다. 새 버전은 별도 승인해야 합니다.</div>`:''}
    ${content}`;
}
function edgeBody(r,buttons=true){
  const a=getFile(r.fromId),b=getFile(r.toId);
  const state={accepted:'확인됨',rejected:'거절됨',candidate:r.uncertain?'확인 필요':'후보'}[r.decision];
  const side=(f,q)=>`<button class="edge-quote" data-act="body" data-id="${f.versionId}" data-quote="${quoteAttr(q)}"><b>${byVersion(f)} ${I('external')}</b><p>${esc(q)}</p></button>`;
  return `<article class="edge"><div class="across"><span class="pill">${I('link')} ${esc(r.type)}</span>
    <span class="muted">${sources[r.origin]} · ${state}</span></div>
    <div class="edge-pair">${side(a,r.fromQuote)}${I('arrow')}${side(b,r.toQuote)}</div>
    <p>${esc(r.reason)}</p>${compareBox(r)}
    ${buttons?`<div class="edge-actions">${r.decision!=='candidate'?btn('vote','후보로 복원','refresh','plain small',{key:r.key,decision:'candidate'}):''}
      ${r.decision!=='rejected'?btn('vote','거절','close','small',{key:r.key,decision:'rejected'}):''}
      ${r.decision!=='accepted'?btn('vote','관계 확인','keep','small primary',{key:r.key,decision:'accepted'}):''}</div>`:''}</article>`;
}
function linksView(){
  const group=t=>S.links.filter(r=>t==='전체'?r.decision!=='rejected':r.decision===t);
  const links=group(ui.linkFilter);
  $('#work').innerHTML=`<div class="subview">${originInfo()}<div class="across"><div><h2>자료 사이의 연결</h2>
    <p class="muted">양쪽 원문을 확인하세요. 거절한 연결은 다음 판단에서 제외합니다.</p></div>${btn('manual','연결 추가','plus','small secondary')}</div>
    <div class="filterline">${Object.entries({'전체':'활성',candidate:'후보',accepted:'확인됨',rejected:'거절됨'}).map(([k,t])=>`<button class="filter ${ui.linkFilter===k?'on':''}" data-act="linkFilter" data-id="${k}">${t} <b>${group(k).length}</b></button>`).join('')}</div>
    <div class="edgelist">${links.map(r=>edgeBody(r)).join('')||empty('이 범위에 연결이 없습니다','두 파일의 원문을 직접 확인해 연결을 추가할 수 있습니다.','','branch')}</div></div>`;
}
function historyView(){
  $('#work').innerHTML=`<div class="subview history"><h2>프로젝트 이력</h2><p class="muted">최신 승인 변경을 기준으로 검사합니다. 이전 결정과 승인 메모는 이력에 남습니다.</p>
   ${S.history.map(h=>{
     const f=findV(h.vid);
     return `<article class="event"><i></i><div><div class="row"><b>${esc(h.kind)}</b><small>${fmt(h.at)}</small></div>
        ${f?btn('body',f.name+' · v'+f.version,'file','plain small',{id:f.versionId}):''}
        ${h.note?`<p>${esc(h.note)}</p>`:''}</div></article>`;
   }).join('')||empty('아직 이력이 없습니다','자료를 저장하면 여기에 표시합니다.','','history')}</div>`;
}
function projectForm(edit){
  const p=S.project;
  modal(edit?'프로젝트 설정':'새 프로젝트',`
    <label class="field">프로젝트 이름<input id="pname" autofocus maxlength="60" placeholder="예) 리뉴얼 캠페인" value="${edit?esc(p.name):''}"></label>
    <label class="field">프로젝트 목표<textarea id="goal" maxlength="900" placeholder="무엇을 만들고 있나요?">${edit?esc(p.goal):''}</textarea></label>
    ${edit?`<label class="field">다음 AI에게 요청할 작업<textarea id="next" maxlength="900">${esc(p.next)}</textarea></label>
      <label class="field">기본 분석기<select id="provider">${opt('codex','GPT · Codex (기본)',p.primary_tool==='codex')}${opt('claude','Claude Code · 개인 Pro',p.primary_tool==='claude')}</select></label>
      <label class="check"><input id="cross" type="checkbox" ${p.cross_check?'checked':''}>Codex 판단이 모호하거나 충돌할 때만 별도 승인한 Claude로 교차 검사</label>
      <p class="muted">저장하면 기존 AI 전송 승인이 해제됩니다.</p>`:''}`,
      btn('close','취소','','plain')+btn(edit?'editProject':'newProject',edit?'저장':'만들기','','primary'));
}
function saveForm(initial=[], revision=null, old=''){
  pendingFiles=initial;
  const projectOptions=S.projects.map(p=>opt(p.id,p.name,p.id===(ui.home?'inbox':ui.pid))).join('');
  modal(revision?'수정본 만들기':'자료 저장',`<div class="fields2"><label class="field">저장할 프로젝트<select id="save-pid" ${revision?'disabled':''}>${projectOptions}</select></label>
    <label class="field">생성 AI 출처<select id="source">${S.sources.map(s=>opt(s,s,s===(revision?.source||'미상'))).join('')}</select></label></div>
    ${revision?`<div class="notice">${I('history')}<div>원본을 보존하고 <strong>v${Math.max(...S.files.filter(t=>t.id===revision.id).map(t=>t.version))+1}</strong>로 새로 저장합니다. 다시 승인해야 합니다.</div></div>`:
       `<input hidden type="file" id="picker" multiple accept=".txt,.md,.csv,.json,.py,.spec">
       <button class="drop" type="button" data-act="pick">${I('upload')}<b>파일을 끌어놓거나 직접 선택하세요</b>
          <span>TXT · MD · CSV · JSON · PY · SPEC &nbsp; / &nbsp; UTF-8 · 파일당 256 KiB</span></button>
       <div id="picked"></div><div class="divider">또는 텍스트 붙여넣기</div>`}
    <label class="field">파일명<input id="save-name" maxlength="120" placeholder="예) 작업 기록.md" value="${esc(revision?.name)}" ${revision?'readonly':''}></label>
    <label class="field">본문<textarea id="save-text" class="${revision?'tall':''}" placeholder="저장할 텍스트를 입력하세요. 인증정보나 비밀번호는 넣지 마세요."></textarea></label>
    <label class="check"><input type="checkbox" id="private">비공개 자료로 보관하고 검사·인계에서 제외</label>
    <label class="check"><input type="checkbox" id="transfer">이번에 저장한 버전을 AI 전송 범위에 포함</label>
    <p class="muted">${S.ai.enabled.length?'자동 분석을 허용한 경우 선택한 자료가 개인 구독 CLI로 전송됩니다.':'기본은 로컬 저장입니다. AI 연결 관리에서 범위와 구독을 확인한 뒤에만 보냅니다.'}</p>`,
    btn('close','취소','','plain')+btn('store','저장하기','keep','primary'),'medium','save');
  if(!revision)renderPicked();
  else{
    $('#save-text').value=old;
    $('#save-text').dataset.newline=old.includes('\r\n')?'crlf':old.includes('\r')?'cr':'lf';
  }
}
function renderPicked(){
  $('#picked').innerHTML=pendingFiles.map((f,i)=>`<div class="picked"><span class="cut">${esc(f.name)}</span><small>${Math.ceil(f.size/1024)} KiB</small>${ico('removePick','목록에서 빼기','close',{i})}</div>`).join('');
}
async function storeFiles(){
  const privateFile=$('#private').checked;
  const flags={source:$('#source').value,private:privateFile,allowAI:!privateFile&&$('#transfer').checked};
  const files=[];
  const name=$('#save-name').value.trim(),field=$('#save-text');
  const text=field.value.replace(/\n/g,({crlf:'\r\n',cr:'\r'})[field.dataset.newline]||'\n');
  if(!pendingFiles.length&&!text.trim())throw Error('파일을 선택하거나 본문을 입력하세요.');
  if(name&&!text.trim())throw Error('파일명에 해당하는 본문을 입력하세요.');
  if(pendingFiles.some(f=>f.size>262144)||pendingFiles.reduce((a,b)=>a+b.size,0)>4194304)throw Error('파일당 256 KiB, 한 번에 4 MiB까지 저장할 수 있습니다.');
  for(const file of pendingFiles){
    let value;
    try{value=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());}
    catch{throw Error(file.name+' 파일을 UTF-8로 읽지 못했습니다.');}
    files.push({name:file.name,text:value,...flags});
  }
  if(text.trim())files.push({name:name||'메모.txt',text,...flags});
  const pid=$('#save-pid').value,rev=S.projects.find(p=>p.id===pid).rev;
  const r=await call('save',{pid,rev,files});
  dlg.close();
  ui.pid=pid;ui.home=false;ui.origin='local';
  await refresh(true);
  const f=r.added[0]||r.duplicates[0];
  if(f){ui.selected=f.versionId;renderRows();}
  notify(`자료 ${r.added.length}개 저장${r.duplicates.length?' · 동일 내용 '+r.duplicates.length+'개 건너뜀':''}${r.added.some(f=>f.blocked)?' · 보호 자료 포함':''}`);
}
function busy(text) {
  const el=$('#busy');
  el.hidden=!text;
  el.textContent=text||'';
}
async function call(op, values={}) {
  const body={pid:ui.pid,rev:S?.project?.rev,origin:ui.origin,...values};
  let res;
  try {res=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-MegaFolder':apiKey},body:JSON.stringify(body)});}
  catch {throw Error('로컬 서버에 연결하지 못했습니다. 실행 창이 열려 있는지 확인하세요.');}
  if (op==='zip' && res.ok) return res.blob();
  const data=await res.json();
  if(!res.ok) throw Object.assign(Error(data.message||'작업을 처리하지 못했습니다.'),{code:data.code});
  return data;
}
async function refresh(reset=false) {
  const n=++requestNo;
  clearTimeout(poll);
  let data;
  try {data=await call('state');}
  catch(e) {
    if(e.code==='not_found'&&ui.pid!=='inbox'){ui.pid='inbox';ui.home=true;return refresh(true);}
    throw e;
  }
  if(n!==requestNo)return;
  S=data;
  if(reset){$("#main").scrollTop=0;$("#stage").scrollTop=0;Object.assign(ui,{selected:null,tab:'files',filter:'전체',search:'',editing:false,draft:null,linkFilter:'전체'});}
  try{sessionStorage.setItem(navStorage,JSON.stringify({pid:ui.pid,home:ui.home,origin:ui.origin}));}catch{}
  render();
  schedulePoll();
}
function schedulePoll(){
  clearTimeout(poll);
  if(activeTasks(S))poll=setTimeout(pollJobs,950);
  else if(S.ai.enabled.length||Object.keys(S.ai.demos).length)poll=setTimeout(pollJobs,15000);
}
async function openVerified(){
  if(ui.home||ui.editing||ui.draft!==null||!['passed','primary_only'].includes(activeJob()?.validation))return;
  ui.origin='ai';ui.selected=null;ui.filter='전체';
  await refresh();
}
async function pollJobs(){
  if(inFlight){poll=setTimeout(pollJobs,900);return;}
  const n=requestNo;
  try{
    const next=await call('state');
    if(n!==requestNo)return;
    const before=activeTasks(S),prevJob=activeJob();
    if(next.project.rev!==S.project.rev){
      notify('다른 창에서 자료가 바뀌었습니다. 새로고침한 뒤 계속하세요.',true);
      return;
    }
    S=next;
    topbar();
    if(dlg.open&&dlg.dataset.mode==='ai')renderAIStatus();
    schedulePoll();
    if(!activeTasks(S)&&before){
      const completed=prevJob?.validation!==activeJob()?.validation&&['passed','primary_only'].includes(activeJob()?.validation);
      if(completed&&dlg.open)showVerified=true;
      else if(completed)await openVerified();
      else if(!dlg.open&&!ui.editing&&ui.draft===null)render();
      notify(completed?'AI 인용 검증 완료 · AI 분석에서 결과를 확인하세요.':'연결 또는 검사 상태가 갱신됐습니다.');
    }
  }catch(e){notify(e.message,true);}
}
function modal(title,contents,footer='',cls='',mode='') {
  dlg.className=cls;
  dlg.dataset.mode=mode;
  dlg.innerHTML=`<div class="modal-head"><h2 id="dialog-title">${esc(title)}</h2>${ico('close','닫기','close')}</div>
   <div class="modal-body">${contents}</div>${footer?`<div class="modal-foot">${footer}</div>`:''}`;
  if(!dlg.open)dlg.showModal();
  $('.modal-body',dlg).scrollTop=0;
  $('[autofocus]',dlg)?.focus();
}
const brand = () => `<button class="brand" data-act="home" aria-label="MegaFolder AI"><img src="/brand.svg" alt="">MegaFolder<span>AI</span></button>`;
function topbar(){
  const enabled=S.ai.enabled.length>0, busy=activeTasks(S);
  const checked=Object.values(S.ai.probes).some(p=>p.status==='preflight_only');
  const label=S.studio?'촬영 모드':busy?'확인 중':enabled?'전송 승인 중':S.ai.networkRestricted?'AI 연결 대기':checked?'AI 연결 관리':'AI 연결하기';
  const connect=S.studio?`<a class="connection" href="/verify">${I('film')} 촬영 모드 · 실험 기록</a>`:`<button class="connection ${enabled?'online':busy?'checking':''}" data-act="ai"><i></i>${label} ${I('down')}</button>`;
  if(ui.home){
    const inbox=S.projects.find(p=>p.id==='inbox')?.count||0;
    $('#top').innerHTML=`<div class="home-bar">
      <div class="row">${ico('menu','메뉴 열기','menu')}${brand()}</div>
      <nav aria-label="빠른 메뉴"><button data-act="projects">내 프로젝트</button>
        <button data-act="open" data-id="inbox">미분류${inbox?'<small>'+inbox+'</small>':''}</button>
        <button data-act="help">사용 안내</button></nav>
      <div class="row">${btn('create','새 프로젝트','plus','plain small new-at-home')}${connect}</div>
    </div>`;
    return;
  }
  $('#top').innerHTML=`<div class="crumb">${ico('menu','메뉴 열기','menu')}${I(isInbox()?'inbox':'folder')}
    <span>${isInbox()?'미분류':'프로젝트'}</span>${!isInbox()?I('chev')+'<b>'+esc(S.project.name)+'</b>':'<b class="compact-brand">MegaFolder AI</b>'}</div>
    <div class="row">${connect}${ico('help','사용 안내','review')}</div>`;
}
function sidebar(){
  const projects=S.projects.filter(p=>p.id!=='inbox');
  $('#nav').innerHTML=`${brand()}
    ${btn('create','새 프로젝트','plus','wide secondary')}
    <div class="navmain">
    <button class="navrow ${ui.home?'on':''}" data-act="home">${I('home')}홈</button>
    <button class="navrow ${!ui.home&&isInbox()?'on':''}" data-act="open" data-id="inbox">${I('inbox')}미분류<small>${S.projects.find(p=>p.id==='inbox').count}</small></button>
    </div><div class="navlabel">프로젝트<span>${projects.length}</span></div>
    <div class="projectlist">${projects.map(p=>`<button class="navrow ${!ui.home&&p.id===ui.pid?'on':''}" data-act="open" data-id="${p.id}" title="${esc(p.name)}">
    <span class="symbol ${tone(p.demo)}">${emblem(p.demo)}</span><span class="cut">${esc(p.name)}</span><small>${p.count}</small></button>`).join('')||'<p class="no-project">새 프로젝트를 만들거나<br>예제를 불러와 보세요.</p>'}</div>
    <div class="navfoot"><button class="navrow" data-act="examples">${I('grid')}예제 불러오기</button>
    <button class="navrow" data-act="ai">${I('settings')}AI 연결 관리</button>
    <div class="localinfo">${I('safe')}<div><strong>내 기기에 저장</strong><span>SQLite · 로컬 전용</span></div></div></div>`;
}
function render(){
  $('#shell').classList.toggle('at-home', ui.home);
  sidebar();topbar();
  document.title=(ui.home?'홈':S.project.name)+' · MegaFolder AI';
  $('#main').className=ui.home?'home-view':'project-view';
  if(ui.home){landing();return;}
  ++demoSerial;
  const p=S.project;
  const files=current();
  $('#main').innerHTML=`<section class="projecthead"><div class="titlewrap"><div class="row"><h1 title="${esc(p.name)}">${esc(p.name)}</h1>
    ${p.demo?'<span class="example">가상 예제</span>'+ico('resetDemo','예제 처음부터','refresh'):''}${!isInbox()?ico('settings','목표와 프로젝트 설정','settings'):''}</div>
    <p class="cut" title="${esc(p.goal)}">${esc(p.goal||'프로젝트 설정에서 목표를 추가하세요.')}</p></div>
    <div class="actions">${btn('save','자료 저장','plus','secondary')}
    ${!isInbox()?btn('handoff','다음 AI에 넘기기','send',S.change?'primary':'secondary',{},files.length?'':'disabled'):''}</div></section>
    <div class="tabsbar"><div class="tabs">${[['files','자료',files.length],...(!isInbox()?[['links','연결',S.links.filter(r=>r.decision!=='rejected').length]]:[]),['history','이력','']].map(([k,t,n])=>
     `<button data-act="tab" data-tab="${k}" class="tab ${ui.tab===k?'on':''}">${t} ${n!==''?'<span>'+n+'</span>':''}</button>`).join('')}</div>
    <div class="seg" aria-label="분석 출처">${[['local','로컬 검사'],['ai','AI 분석']].map(([k,t])=>`<button class="${ui.origin===k?'on':''}" data-act="origin" data-origin="${k}">${t}</button>`).join('')}</div></div>
    <div id="work"></div>`;
  if(ui.tab==='history')return historyView();
  if(ui.tab==='links')return linksView();
  filesView();
}
function examplesHTML(details=false){
  return `<div class="examples">${(details?Object.entries(S.catalog):['D','E','B'].map(k=>[k,S.catalog[k]])).map(([key,d])=>`<div class="demo ${tone(key)}">
    <button class="demo-btn" data-act="demo" data-group="${key}" data-variant="base">
      <div class="across"><span class="demoicon">${emblem(key)}</span>${key==='B'?'<span class="recommend">추천 시연</span>':I('arrow','side-arrow')}</div>
      <strong>${esc(d.name)}</strong><span>${esc(d.description)}</span>
    </button>${details&&['A','B'].includes(key)?`<div class="variants">${Object.entries(S.variants).filter(([k])=>k!=='base').map(([k,v])=>btn('demo',v,'','tiny',{group:key,variant:k})).join('')}</div>`:''}
    </div>`).join('')}</div>`;
}
function recentList(items){
  return `<div class="recent">${items.map(p=>`<button class="recentrow" data-act="open" data-id="${esc(p.id)}">
    <span class="symbol ${tone(p.demo)}">${emblem(p.demo)}</span><b>${esc(p.name)}</b><small>자료 ${p.count}개</small>${I('chev')}</button>`).join('')}</div>`;
}
function projectPicker(){
  const list=S.projects.filter(p=>p.id!=='inbox');
  modal('내 프로젝트',list.length?recentList(list):empty('첫 프로젝트를 만들어 보세요','한 작업에 쓰는 자료와 결정을 모아 둘 수 있어요.'),
    btn('close','닫기','','plain')+btn('create','새 프로젝트','plus','primary'),'medium');
}
let demoView=null, demoVariant='base', demoSerial=0;
function landing(){
  const list=S.projects.filter(p=>p.id!=='inbox');
  $('#main').innerHTML=`<div class="landing">
    <section class="hero" aria-labelledby="mast-title">
      <div class="intro">
        <span class="eyebrow">${I('branch')} 변경 영향 분석</span>
        <h1 id="mast-title">결정이 바뀌면,<br>어떤 파일을 고칠까요?</h1>
        <p>여러 AI와 만든 자료를 한곳에 모으세요.<br>한 번의 변경이 어디까지 이어지는지 원문에서 확인하세요.</p>
        <div class="actions"><button data-act="demo" data-group="B" data-variant="base" class="btn primary large">예제 불러오기 ${I('arrow')}</button>
          ${btn('save','내 파일 저장','upload','secondary large')}</div>
      </div>
      <section class="showcase" aria-label="가상 자료의 로컬 검사 미리보기">
        <div class="console-head">
          <div class="console-name">${I('folder')}<strong>${esc(S.catalog.B.name)}</strong><span>로컬 예시</span></div>
          <div class="preview-options" aria-label="예시 조건">
            ${['base','swapped','missing'].map(k=>`<button data-act="sample" data-variant="${k}" aria-pressed="${k===demoVariant}">${esc(S.variants[k])}</button>`).join('')}
          </div>
        </div>
        <div id="sample" aria-live="polite"></div>
      </section>
    </section>
    ${list.length?`<section class="project-strip"><div class="sectionhead"><h2>내 프로젝트</h2>${btn('projects','전체 보기','chev','text-link plain small')}</div>${recentList(list.slice(0,3))}</section>`:''}
    <section class="browse">
      <div class="sectionhead"><div><h2>예제로 시작하기</h2><p>가상 자료로 파일과 파일이 연결되는 과정을 살펴보세요.</p></div>
      ${btn('examples','다른 조건 보기','settings','text-link plain small')}</div>
      ${examplesHTML()}
    </section>
    <footer class="home-foot"><div>${I('safe')}<span>내 기기에 저장 · 승인한 자료만 AI에 전송</span></div>
       ${btn('ai','AI 연결 관리','chev','text-link plain small')}</footer>
  </div>`;
  loadSample(demoVariant);
}
async function loadSample(variant){
  const target=$('#sample'), n=++demoSerial;
  if(!target)return;
  demoVariant=variant;
  $$('.preview-options button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.variant===variant)));
  target.setAttribute('aria-busy','true');
  target.innerHTML='<p class="sample-wait">가상 원문을 대조하고 있습니다…</p>';
  try{
    const data=await call('preview',{group:'B',variant});
    if(n!==demoSerial||!target.isConnected)return;
    const keys=['수정','검토','유지'];
    const ordered=[...data.rows].sort((a,b)=>b.path.length-a.path.length);
    const pick=keys.map(k=>ordered.find(r=>r.state===k)).filter(Boolean);
    demoView={data,pick};
    target.innerHTML=`<div class="sample-counts">${keys.map(k=>`<div><span class="mini ${statics[k][0]}"></span>${k} <b>${data.rows.filter(r=>r.state===k).length}</b></div>`).join('')}</div>
      <div class="sample-table">${pick.map((r,i)=>`<button data-act="sampleRow" data-i="${i}" aria-label="${esc(r.name)} · ${r.state} 근거 보기">
        ${fileIcon(r)}<span class="cut">${esc(r.name)}</span>${marker(r.state)}${I('chev')}</button>`).join('')}</div>
      <div class="sample-card"></div>`;
    chooseSample(0);
  } catch {
    if(n===demoSerial&&target.isConnected)target.innerHTML=`<div class="sample-wait">미리보기를 열 수 없습니다.${btn('sample','다시 확인','refresh','small',{variant})}</div>`;
  } finally {if(n===demoSerial)target.removeAttribute('aria-busy');}
}
function chooseSample(index){
  const file=demoView?.pick[index];
  if(!file||!$('.sample-card'))return;
  $$('.sample-table button').forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
  $('.sample-card').innerHTML=`<div class="across"><span class="sample-source">${I('branch')} ${esc(file.name)}</span>
    <button data-act="sampleQuote" data-i="${index}">원문 보기 ${I('external')}</button></div>
    <strong>${esc(file.suggestion||file.question||file.state)}</strong>
    <p>${esc(file.reason)}</p>`;
}
function sampleQuote(index){
  const file=demoView?.pick[index];
  if(!file)return;
  modal('예시 근거 · '+file.name,`<p class="muted">${esc(S.catalog.B.name)} · ${esc(S.variants[demoVariant])} · 가상 원문 로컬 검사</p>
    <h3>변경 가정</h3><p>${esc(demoView.data.change)}</p>
    <h3>현재 원문</h3><pre class="raw sample">${esc(file.quote)}</pre>
    <h3>${marker(file.state)} ${esc(file.suggestion||file.question)}</h3>
    <p>${esc(file.reason)}</p>
    ${file.path.length?`<hr><p>${[...file.path,file.name].map(esc).join(' → ')}</p>`:''}
    <p class="sample-note">예제를 불러오면 원문부터 다시 검사합니다. 변경을 승인한 뒤 결과를 확인하세요.</p>`,
    btn('close','닫기','','plain')+btn('demo','이 조건으로 불러오기','arrow','primary',{group:'B',variant:demoVariant}),'medium');
}
function empty(text,sub,action='',icon='folder'){
  return `<div class="empty"><span class="emptyicon">${I(icon)}</span><h3>${esc(text)}</h3><p>${esc(sub)}</p>${action}</div>`;
}
function originInfo(){
  if(ui.origin==='local')return '';
  const job=activeJob();
  if(S.experiment)return `<div class="notice">${I('history')}<div><b>저장된 독립 실험 · ${S.experiment.providers.map(labelTool).join(' · ')}</b><p>‘근거 대조’에서 같은 원문의 응답을 볼 수 있습니다. 별도 프로젝트 분석을 하지 않은 파일은 미검사로 남습니다.</p></div><a class="btn small" href="/verify#${S.experiment.group}">결과 열기</a></div>`;
  const why=S.ai.networkRestricted?S.errors.network_restricted:(job?.validation==='primary_only'?'기본 결과만 검증됨 · 보조 중단 · ':'')+(S.errors[job?.code]||'허용한 버전의 검증된 응답만 표시합니다.');
  return `<div class="notice">${I('info')}<div><b>${labelTool(S.project.primary_tool)} · ${states[job?.state]||'대기'}</b><p>${esc(why)} ${job?.requests||0}회 요청</p></div>${btn('ai','연결 관리','','small')}</div>`;
}
function changeBox(){
  if(isInbox())return `<div class="notice">${I('inbox')}<div><b>자료가 속할 프로젝트를 선택하세요.</b><p>${ui.origin==='local'?'이 기기에서 표현의 유사도를 계산해 추천합니다.':'선택한 후보 이름과 전송 허용 자료만 사용합니다.'}</p></div></div>`;
  if(S.change&&!ui.editing)return `<div class="approved"><div class="across"><strong>${I('keep')} 승인한 변경</strong>
    ${btn('editChange','다시 입력','edit','plain small')}</div><p>${esc(S.change)}</p></div>`;
  return `<div class="changebox"><div class="across"><label for="change">${I('branch')}변경 영향 검사</label>
    ${S.change?btn('cancelChange','취소','','plain small'):''}</div>
    <textarea id="change" maxlength="1200" rows="3" placeholder="예) 참가비를 2만원에서 3만원으로 바꾼다.">${esc(ui.draft??S.change??'')||esc(ui.draft===null?S.project.draft:'')}</textarea>
    <div class="across"><small>${ui.origin==='local'?'원본은 그대로 두고 전체 자료를 검사합니다.':'전송을 허용한 자료만 검사합니다.'}</small>
    ${btn('change','변경 승인 및 검사','keep','primary small')}</div></div>`;
}
function displayOrder(fs){
  const rank={수정:0,검토:1,유지:2,미검사:3};
  return [...fs].sort((a,b)=>(rank[a.state]-rank[b.state])||
    ((b.impact?.evidence?.length||0)-(a.impact?.evidence?.length||0))||b.links-a.links||a.name.localeCompare(b.name,'ko'));
}
function filesView(){
  const fs=current();
  if(!fs.length&&!S.files.length){
    $('#work').innerHTML=empty('아직 저장된 자료가 없습니다','파일을 이곳에 끌어놓거나 텍스트를 붙여넣으세요.',btn('save','내 파일 저장','upload','primary'));
    return;
  }
  $('#work').innerHTML=`<div class="split"><section class="filearea">${runStatus()}${originInfo()}${fs.length?changeBox():''}
      <div id="trail" hidden aria-label="영향 전파 경로"></div>
      <div class="filters"><div id="filters"></div><div class="search">${I('search')}<input aria-label="파일명 검색" id="search" placeholder="파일 검색" value="${esc(ui.search)}"></div></div>
      <div id="list"></div></section><aside id="detail" aria-label="근거와 버전"></aside></div>`;
  renderRows();
}
function renderRows(){
  const fs=displayOrder(current()), archived=S.files.filter(f=>f.discarded);
  const tags=['전체',...(S.change?['수정','검토','유지','미검사']:[]),...(archived.length?['폐기']:[])];
  if(!tags.includes(ui.filter))ui.filter='전체';
  const group=key=>key==='전체'?fs:key==='폐기'?archived:fs.filter(f=>f.state===key);
  $('#filters').innerHTML=tags.map(t=>`<button class="filter ${statics[t]?.[0]||''} ${ui.filter===t?'on':''}" data-act="filter" data-filter="${t}">${t} <b>${group(t).length}</b></button>`).join('');
  const rows=group(ui.filter).filter(f=>f.name.toLocaleLowerCase().includes(ui.search.trim().toLocaleLowerCase()));
  if(!rows.some(f=>f.versionId===ui.selected))ui.selected=rows[0]?.versionId;
  $('#list').innerHTML=rows.length?`<div class="table-head"><span>자료명 / 버전</span><span class="summary">${S.change?'판단 요약':isInbox()?'분류 추천':'연결 단서'}</span><span>출처</span><span>${S.change?'판단':'상태'}</span></div>
   ${rows.map(f=>{
     const rec=S.recommendations.find(r=>r.id===f.id);
     const rel=S.links.find(r=>r.decision!=='rejected'&&[r.fromId,r.toId].includes(f.id));
     const hint=f.impact?.suggestion||f.impact?.question||f.impact?.reason||rec?.reason||
      (!f.blocked&&!f.discarded&&!S.change&&rel?rel.type+' · '+getFile(rel.fromId===f.id?rel.toId:rel.fromId)?.name:'');
     const line=f.blocked|| (f.discarded?'폐기됨':f.review?'검토 완료':f.approved?'승인본':'승인 대기');
     const state=f.discarded?'폐기':f.blocked?'보호':isInbox()?rec?.targetId?'추천 있음':'미분류':S.change?'':f.links?'연결 '+f.links:'미연결';
     return `<button data-act="select" data-id="${f.versionId}" aria-pressed="${ui.selected===f.versionId}" class="frow ${ui.selected===f.versionId?'on':''}">
       <span class="fname">${fileIcon(f)}<span class="fname-text"><span class="row"><b class="cut">${esc(f.name)}</b><span class="version">v${f.version}</span></span>
       <small>${esc(line)}${f.allowAI?' · 전송 허용':''}</small></span></span><span class="summary cut" title="${esc(hint)}">${esc(hint||'—')}</span><span class="origin cut">${esc(f.source)}</span>
       <span>${state?`<span class="neutral">${esc(state)}</span>`:marker(f.state)}</span></button>`;
   }).join('')}`:empty('표시할 자료가 없습니다','검색어나 필터를 바꿔 보세요.',btn('resetFilter','전체 보기','','small'),'search');
  renderDetail();
}
