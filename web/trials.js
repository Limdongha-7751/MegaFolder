"use strict";
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
const icon = n => `<svg aria-hidden="true" width="18" height="18"><use href="/icons.svg#${n}"></use></svg>`;
const providers = {codex:"GPT · Codex",claude:"Claude Code"};
const accounts = {codex:"https://chatgpt.com/settings/usage",claude:"https://claude.ai/settings/usage"};
const phases = {preparing:"보호 설정 점검 중",running:"응답 대기 중",validating:"인용·경로 검증 중",verified:"JSON 수신 · 검증 완료",failed:"실패"};
const active = r => r && ["preparing","running","validating"].includes(r.state);
const credit = {unchanged:"유료 차감 없음 · 사용자 확인",changed:"변동 신고 · 중지",unknown:"변동 미확인",unverified:"변동 미확인"};
const recovery = {
  usage_limit_reached:"한도가 갱신될 때까지 기다려 주세요. 자동 재시도하지 않습니다.",
  account_blocked:"공식 앱에서 같은 개인 계정인지 확인하세요. 조직 계정과 별도 API 환경은 사용할 수 없습니다.",
  not_logged_in:"공식 앱에서 개인 구독으로 로그인한 다음 다시 점검하세요.",
  executable_not_found:"공식 Windows 앱의 CLI 설치 여부를 확인한 다음 다시 점검하세요.",
  unsupported_cli:"공식 앱의 업데이트와 지원 옵션을 확인하세요.",
  signature_invalid:"공식 배포본과 서명을 확인하세요. 보호 옵션은 해제하지 마세요.",
  network_restricted:"정책을 변경하지 마세요. 이 환경에서는 로컬 분석만 사용할 수 있습니다.",
  billing_unverified:"개인 구독과 추가 비용 차단을 다시 확인하세요. 모르면 여기서 중지하세요.",
  evidence_validation_failed:"응답의 판정을 채택하지 않았습니다. 원문과 저장된 오류를 확인하세요.",
  interrupted:"중단된 실행을 다시 보내지 않습니다. 공식 사용량을 확인하세요.",
  timeout:"실제 처리 여부를 확인할 수 없습니다. 공식 사용량을 확인하세요.",
  invalid_json:"필수 JSON 형식을 읽지 못했습니다. 재시도 없이 기록을 남깁니다."
};
const toolState={tool:"codex",group:location.hash==="#E"?"E":"D"};
let snapshot, timer, busy=false, initialized=false, latestID="", generation=0;
const aiName = t=> t==="codex"?"GPT":"Claude";
const usage = t=>`<a class="out" href="${accounts[t]}" target="_blank" rel="noreferrer noopener">${aiName(t)} 사용량 열기 ${icon("external")}</a>`;
let nonce;
async function api(op,data={}) {
  if(!nonce) {
    const home=await (await fetch("/",{cache:"no-store"})).text();
    nonce=home.match(/<meta name="mf-token" content="([\w-]+)">/)?.[1];
    if(!nonce)throw Error("앱을 다시 열어 주세요.");
  }
  const response=await fetch("/api/"+op,{method:"POST",headers:{"Content-Type":"application/json","X-MegaFolder":nonce},body:JSON.stringify(data)});
  const out=await response.json();
  if(!response.ok) throw Error(out.message || "요청을 처리하지 못했습니다.");
  return out;
}
function notice(message="") {
  $("#alert").textContent=message;
  $("#alert").hidden=!message;
}
async function update() {
  const key=++generation;
  clearTimeout(timer);
  try {
    const data=await api("trials");
    if(key!==generation)return;
    snapshot=data;
    if(data.recording){
      $("#probe").hidden=true;
      $(".kicker").textContent="촬영 모드 · 저장된 독립 실험";
      $(".heading p").textContent="가상 자료의 기존 기록만 읽고 있습니다. 이 화면에서는 새 모델을 호출하지 않습니다.";
    }
    const checking=Object.values(data.ai.probes).some(p=>p.status==="checking");
    const pending=data.history.some(active);
    if(!initialized && !checking && Object.keys(data.ai.probes).length){
      const follow=data.history.find(x=>x.requests && ["unknown","unverified"].includes(x.balance));
      const canUse=t=>data.ai.probes[t]?.status==="preflight_only";
      if(follow) {toolState.tool=follow.tool;toolState.group=follow.scenario;}
      else if(!canUse("codex")&&canUse("claude"))toolState.tool="claude";
      initialized=true;
    }
    render();
    $("#probe").disabled=!!(busy||checking||pending);
    $("#probe").textContent=checking?"설치·로그인 확인 중…":Object.keys(data.ai.probes).length?"다시 점검":"설치·로그인 점검";
    if(checking||pending)timer=setTimeout(update,1600);
  } catch(e){notice("서버 연결을 확인하세요. "+e.message);}
}
async function submit(op,data) {
  if(busy)return;
  busy=true;notice();clearTimeout(timer);generation++;
  document.querySelectorAll("button").forEach(b=>b.disabled=true);
  try {
    const result=await api(op,data);
    if(result.id)latestID=result.id;
  }catch(e){notice(e.message);}
  finally{busy=false;await update();}
}
function providerCard(t){
  const p=snapshot.ai.probes[t],good=p?.status==="preflight_only",current=toolState.tool===t;
  let status=!p?"점검 전":good?t==="codex"?"ChatGPT 로그인 · 요금제 직접 확인":"개인 Pro · 인증 확인":
    p.status==="checking"?"점검 중":snapshot.errors[p.status]||"확인 필요";
  if(snapshot.recording)status=snapshot.history.some(r=>r.tool===t&&r.payload)?"저장된 실제 응답":"검증된 응답 없음";
  let total=snapshot.history.filter(r=>r.tool===t).reduce((n,r)=>n+r.requests,0);
  return `<button class="provider" data-tool="${t}" aria-pressed="${current}">
    <span class="line"><strong>${providers[t]}</strong><small>${total} / 2회</small></span>
    <span class="auth ${good?"good":""}">${icon(good?"safe":"info")}${esc(status)}</span>
    <small>${snapshot.recording?"읽기 전용":p?.signature?"공식 서명 확인 · v"+esc(p.version):"공식 설치본을 확인합니다"}</small>
    </button>`;
}
function sourceCard(g,s){
  return `<section class="source">
    <div class="line"><span class="eyebrow">분석 범위</span><small>가상 파일 4개</small></div>
    <h2>${esc(s.title)}</h2><p class="change">${esc(s.change)}</p>
    ${s.files.map(f=>`<details><summary>${icon("file")}${esc(f.name)}</summary><p class="pre">${esc(f.text)}</p></details>`).join("")}
    <div class="info">${icon("lock")}<span>선택한 사례만 원문 전체를 한 번에 보냅니다. 다른 모델의 답변과 채점 기준은 보내지 않습니다.</span></div>
  </section>`;
}
function pct(field,label){
  return `<label class="pct">${label}<span><input type="number" id="${field}" min="${field==="before"?1:0}" max="100" step="1" inputmode="numeric" required> %</span></label>`;
}
function preflight(t,p,block){
  const checks=[
    ["personal",t==="codex"?"CLI와 같은 개인 유료 ChatGPT 계정입니다.":"CLI와 같은 Claude 개인 Pro 계정입니다."],
    ["allowance","표시된 모든 구독 한도에 이번 분석을 진행할 여유가 있습니다."],
    ["noCredits","유료 크레딧 잔액이 0이고 유료 차감이 차단되어 있습니다."],
    ["noOverage","추가 사용과 종량제 결제가 꺼져 있습니다."],
    ["noReload","자동 충전이 꺼져 있습니다."],
    ["standard","구독에 포함되는 표준 모드이며 별도 API나 유료 모델을 쓰지 않습니다."],
    ["network","이 기기에서 공식 CLI의 네트워크 사용이 허용됩니다."],
    ["consent","선택한 사례의 가상 원문 4개와 변경 요청을 이 서비스에 한 번 전송합니다."]
  ];
  return `<div class="line"><h2>구독과 비용 확인</h2>${usage(t)}</div>
    <p class="sub">공식 화면을 새로고침한 뒤 확인한 항목만 선택하세요. 잔여량은 가장 적게 남은 한도를 기준으로 입력합니다. 사용량이 20%이면 잔여량은 80%입니다.</p>
    ${block?`<div class="warning">${esc(block)}</div>`:""}
    <fieldset ${block?"disabled":""}>
      ${checks.map(([k,v])=>`<label class="check"><input type="checkbox" data-key="${k}"><span>${v}</span></label>`).join("")}
      ${pct("before","현재 남은 포함량")}
      <button id="start" disabled>${aiName(t)}로 실제 분석 1회 ${icon("arrow")}</button>
    </fieldset>`;
}
function postflight(t,r){
  return `<section class="post"><div class="line"><h2>분석 후 잔액 확인</h2>${usage(t)}</div>
    <p>${esc(snapshot.cases[r.scenario].title)} · 실행 전 ${r.before_pct}% 남음</p>
    <p class="sub">공식 화면을 새로고침하고 실행 전과 같은 한도의 남은 비율을 적으세요. 포함량을 사용했어도 유료 잔액이 계속 0이면 ‘유료 차감 없음 확인’을 누르세요. 반영이 늦거나 불분명하면 미확인으로 남겨 주세요.</p>
    ${pct("after","분석 후 남은 포함량")}
    <div class="actions"><button data-confirm="unchanged" data-id="${esc(r.id)}" disabled>유료 차감 없음 확인</button>
    <button class="secondary" data-confirm="unknown" data-id="${esc(r.id)}">미확인</button>
    <button class="secondary" data-confirm="changed" data-id="${esc(r.id)}">유료 차감 발생 · 중지</button></div></section>`;
}
function receipt(r){
  const err=snapshot.errors[r.code]||r.code;
  const status=r.state==="verified"?(r.id===latestID?"이번 실행의 실제 응답":"저장된 실제 응답"):phases[r.state];
  return `<div class="receipt"><div class="line"><h2>${esc(status)}</h2><small>${r.requests}회 · ${r.elapsed?(r.elapsed/1000).toFixed(2)+"초":esc(r.started.slice(11,19))}</small></div>
    <p class="sub">${esc(providers[r.tool])} · ${esc(snapshot.cases[r.scenario].title)}<br>
    ${r.received?"JSON 수신":"JSON 수신 미확인"} · ${snapshot.recording?"촬영 모드":r.requests?esc(credit[r.balance]):"전송 전"} ${snapshot.recording||r.after_pct==null?"":` · 잔여 ${r.before_pct}% → ${r.after_pct}%`}</p>
    ${r.code?`<p class="warning">${esc(err)} ${esc(r.issue)} ${esc(recovery[r.code]||"공식 앱의 설치·로그인과 사용량을 확인하세요.")}</p>`:""}
    ${active(r)?`<p aria-live="polite">${esc(phases[r.state])} · 결과는 자동으로 저장됩니다. 터미널을 닫지 마세요.</p>`:""}
    ${!r.current?'<p class="warning">입력 또는 검증 형식이 달라진 과거 기록입니다. 자동 승인에 쓰지 않습니다.</p>':""}
    </div>`;
}
function renderOutput(r){
  const data=r.payload, files=JSON.parse(r.scope).files, name=id=>esc(files.find(f=>f.id===id)?.name);
  const reason=x=>`<p>${esc(x.reason)}</p><blockquote>${esc(x.quote)}</blockquote>${x.suggestion?`<p class="proposal">${esc(x.suggestion)}</p>`:""}${x.question?`<p>${esc(x.question)}</p>`:""}`;
  if(!data)return "";
  return `<div class="results">
    <h2>파일별 판단과 근거</h2><p class="sub">원문 인용과 검산은 프로그램이 확인합니다. 내용의 정확성은 검토가 필요합니다.</p>
    ${data.validated.map(row=>{
      const original=data.original.rows.find(x=>x.id===row.id);
      const calc=data.original.calculations.filter(c=>c.id===row.id);
      return `<article><div class="line"><h3>${name(row.id)}</h3><b>${aiName(r.tool)} ${esc(original.state)} → 검증 ${esc(row.state)}</b></div>
        ${reason(original)}
        ${row.verification?`<p class="warning">${esc(row.verification)}</p>`:""}
        ${calc.map(c=>`<div class="math">${esc(c.left)} ${esc(c.operator)} ${esc(c.right)} = ${esc(c.result)}</div>`).join("")}
        ${row.evidence.map(e=>`<p class="sub">${icon("branch")} ${name(e.id)} → ${name(row.id)} · “${esc(e.quote)}”</p>`).join("")}
      </article>`;
    }).join("")}
    <details><summary>파일 간 연결 ${data.original.relations.length}개</summary>
    ${data.original.relations.map(e=>`<p><b>${name(e.fromId)} → ${name(e.toId)}</b> · ${esc(e.type)}<br>${esc(e.reason)}</p><blockquote>${esc(e.fromQuote)} → ${esc(e.toQuote)}</blockquote>`).join("")}</details></div>`;
}
function compareTable(c){
  const r=c.comparison;
  if(!r)return "";
  const states={수정:"edit",검토:"review",유지:"keep"};
  const verdict=v=>v?`<b class="outcome ${states[v.state]}">${esc(v.state)}</b>`:'<span class="idle">미실행</span>';
  const value=(key,s)=>`<div class="insight"><h3>${key} ${verdict(s)}</h3>${s?`<blockquote>${esc(s.quote)}</blockquote>
    <p>${esc(s.reason)}</p>${s.suggestion?`<p class="proposal">${esc(s.suggestion)}</p>`:""}${s.question?`<p>${esc(s.question)}</p>`:""}`:""}</div>`;
  const both=r.measured.length===2;
  const note=both?"두 모델을 독립 실행한 자료입니다. 판단이나 수정안이 갈리면 검토로 분류합니다.":
    r.measured.length?"응답을 검증한 모델만 표시합니다. 다른 모델에 추가 요청하지 않습니다.":"모델 응답을 검증하기 전입니다. 로컬 판단만 표시합니다.";
  return `<section class="comparison"><h2>분석기별 판단 비교</h2>
    <p class="sub">${note} 행을 열면 인용을 대조할 수 있습니다.</p>
    <div class="scroll"><div class="matrix"><div class="labels"><span>자료</span><span>로컬</span><span>GPT</span><span>Claude</span><span>최종 검증</span></div>
    ${r.items.map(({name,opinions:o})=>`<details><summary><span>${esc(name)}</span>${["local","codex","claude","final"].map(k=>verdict(o[k])).join("")}</summary>
      <div class="paired">${value("GPT · Codex",o.codex)}${value("Claude",o.claude)}${value("로컬",o.local)}${value("최종 검증",o.final)}</div></details>`).join("")}
    </div></div>${both?`<p class="sub">일반 모드에서의 Claude 검토 조건 · ${r.needsSecond?"충족":"해당 없음"}<br>독립 비교에서는 두 모델에 각각 1회 요청했습니다.</p>`:""}
  </section>`;
}

function render(){
  const {tool:t,group:g}=toolState,{ai,history:rows,cases}=snapshot,p=ai.probes[t];
  const all=rows.filter(r=>r.tool===t),row=all.find(r=>r.scenario===g);
  const due=all.find(r=>r.requests&&["unknown","unverified"].includes(r.balance)&&!active(r));
  const block=ai.networkRestricted?"현재 실행 환경에서 외부 통신이 제한됩니다. 실제 요청을 차단했습니다.":
    all.some(r=>r.balance==="changed")?"유료 차감이 보고되어 이 서비스 사용을 중지했습니다.":
    rows.some(active)?"진행 중인 요청이 끝날 때까지 새 요청을 보내지 않습니다.":
    !p?"먼저 설치·로그인 점검을 실행하세요.":p.status==="checking"?"설치와 로그인을 확인하는 중입니다.":
    p.status!=="preflight_only"?(recovery[p.status]||"개인 계정 인증을 확인하세요."):"";
  const content=`<div class="providers">${Object.keys(providers).map(providerCard).join("")}</div>
   <div class="tabs" aria-label="검증 사례">${Object.keys(cases).map((k,i)=>`<button data-group="${k}" aria-pressed="${g===k}">${i?"B · 공연 음향":"A · 드라마 나이"}${all.some(r=>r.scenario===k&&r.requests)?" · 요청됨":""}</button>`).join("")}</div>
   <div class="grid"><div class="source-stack">${sourceCard(g,cases[g])}${compareTable(cases[g])}</div>
    <section class="panel">${row?receipt(row):""}
    ${snapshot.recording?(row?"":'<h2>검증 기록 없음</h2><p class="sub">이 사례와 서비스의 실제 응답이 아직 저장되지 않았습니다.</p>'):due?postflight(t,due):(!row?.requests&&!active(row)?preflight(t,p,block):"")}
    ${row?.payload?renderOutput(row):""}
    ${!snapshot.recording&&row?.requests&&row.balance==="unchanged"&&!active(row)?`<p class="sub">이 독립 실험은 다시 전송하지 않습니다. <a href="/#connect">프로젝트 연결 관리 →</a></p>`:""}</section>
   </div>
   ${rows.length?`<details class="history"><summary>전체 실행 기록 ${rows.length}건</summary>${rows.map(r=>`<div class="past"><small>${esc(r.started.replace("T"," ").slice(0,19))}</small>${receipt(r)}</div>`).join("")}</details>`:""}`;
  $("#workspace").innerHTML=content;
  $("#workspace").setAttribute("aria-busy","false");
  if(snapshot.recording)$("#workspace").querySelectorAll(".post,.out").forEach(n=>n.remove());
}
function pctValue(id){
  const i=$("#"+id);
  return i&&i.value&&i.validity.valid?i.valueAsNumber:null;
}
function checks(){
  return Object.fromEntries([...document.querySelectorAll("[data-key]")].map(i=>[i.dataset.key,i.checked]));
}
$("#workspace").addEventListener("input",()=>{
  if($("#start"))$("#start").disabled=busy||pctValue("before")===null||!Object.values(checks()).every(Boolean);
  const same=$('[data-confirm="unchanged"]');
  if(same)same.disabled=busy||pctValue("after")===null;
});
$("#workspace").addEventListener("click",async e=>{
  const b=e.target.closest("button");
  if(!b||b.disabled||busy)return;
  const d=b.dataset;
  if(d.tool||d.group){
    if(d.tool)toolState.tool=d.tool;
    if(d.group){toolState.group=d.group;history.replaceState(null,"","#"+d.group);}
    notice();render();return;
  }
  if(b.id==="start"){
    const {tool,group}=toolState;
    await submit("trial_start",{tool,scenario:group,checks:checks(),before:pctValue("before"),fingerprint:snapshot.cases[group].fingerprint});
  }
  if(d.confirm)await submit("trial_balance",{id:d.id,after:pctValue("after"),balance:d.confirm});
});
$("#probe").addEventListener("click",()=>submit("check"));
update();
