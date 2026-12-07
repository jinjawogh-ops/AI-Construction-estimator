'use strict';
const $ = id => document.getElementById(id);
const token=document.querySelector('meta[name="local-token"]').content;
const esc=v=>String(v??'').replace(/[&<>"']/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]));
function reviewTime(value){
 const date=new Date(value);
 if(!value||Number.isNaN(date.getTime()))return value||'';
 return new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',dateStyle:'medium',timeStyle:'short'}).format(date)+' (KST)';
}
function focusInput(field){
 if(!field?.isConnected)return false;
 for(let parent=field.parentElement;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
 if(!field.getClientRects().length||field.disabled)return false;
 field.closest('label')?.classList.add('field-issue');
 field.focus({preventScroll:true});field.scrollIntoView({block:'center'});
 return document.activeElement===field;
}
function focusScheduleField(row,key){
 const index=draft.items.indexOf(row),prefix=`items.${index}.`,quantity=['quantity','quantity_m','rule_qty','install_qty','remove_qty','quantity_conflict'].includes(key);
 if(row.phase_group){
  if(key==='part')return focusInput([...$('content').querySelectorAll('[data-insulation-target]')].find(el=>el.dataset.insulationTarget===row.id));
  return focusInput(locateDesignField(prefix+(quantity?'quantity':'answers.'+insulationKey(row,key))));
 }
 const field=quantity?'quantity':key==='size_mm'&&row.answers.valve_size!=='25이하'?'valve_size':key;
 return focusInput([...$('content').querySelectorAll('[data-valve-id]')].find(el=>el.dataset.valveId===row.id&&el.dataset.valveKey===field));
}
function ruleProvenance(values){
 const initial=values?.[0];
 if(!initial)return '';
 const match=initial.match(/^(.+?) \| (개정 \d+) \| (검토자 .+) \| 검토 (.+)$/);
 return `<details><summary>${esc(match?`${match[2]} · ${match[3]} · ${reviewTime(match[4])}`:'적용 규칙 근거')}</summary><p class="hint">${values.map(esc).join('<br>')}</p></details>`;
}
const attr=esc;
const clone=v=>JSON.parse(JSON.stringify(v));
const money=v=>v===null||v===undefined?'미확정':Number(v).toLocaleString('ko-KR')+'원';
const fmt=v=>v===null||v===undefined?'—':Number(v).toLocaleString('ko-KR',{maximumFractionDigits:6});
const id=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
const steps=['공사 기본정보','작업과 조건','재료비·경비','검토·Excel'];
const dict={dimensions:'치수 산출 (여러 행)',manual:'인력 중심 (2-7-2)',lifting:'양중장비 사용 (2-7-3)',install:'설치만',remove:'해체만',both:'설치 및 해체',true:'예',false:'아니오',unknown:'확인 필요',none:'해당 없음',entered:'별도 내역 입력',purchase:'구매자재',provided:'발주처 지급자재',quoted:'단가 입력',no_charge:'무상 제공',rental:'임대',disposal:'폐기물 처리',transport:'운반',testing:'검사·시험',other_direct:'기타 직접경비',fixed_quote:'견적 총액',unit_price:'수량 × 단가',general:'공통 재료할증',specific:'개별 근거 적용',included:'수량에 이미 포함',exact:'필요량 그대로',increment:'구매단위 올림',indoor:'옥내',outdoor:'옥외',quantity:'수량당 가격',pack:'구매단위당 가격',mass:'중량당 가격',rectangle:'직사각형 면적',length:'길이 × 개수',direct:'직접 입력'};
let info,draft,draftId=null,step=0,selected=0,preview=null,dirty=false,analysis={},sourceBlobs=[];
let actionInProgress=null,draftRevision=0,analysisRevision=0,previewRequest=null,itemEdit=null;
const analyzedInputs=new WeakMap(), analysisRequests=new WeakMap(), answerTimers=new WeakMap();
const itemsToRestore=new WeakSet();
const timedReads=new Set(['info','drafts','load','analyze','preview','rules','standard-search','source',
 'wages','price-overview','equipment-profile-list','runs','ai-settings','source-docs','plant-table-list','approve-full-cost',
 'plant-table-candidate','plant-continuation-history','price-search','wage-detail','wage-page','ai-records']);
// A section the user opened stays open when an answer re-renders the page (it used to collapse mid-edit).
const openSections=new Set(['wizard-work-list']);
const REQUIRED_FIELDS={name:'이름',role:'직종',title:'제목',code:'코드',unit:'단위',spec:'규격',material:'재질 / 모델',basis:'근거',reason:'사유',source:'출처',effective_date:'적용일'};
function plainError(message){
 const m=/^required: (\w+)/.exec(String(message||''));
 return m?`${REQUIRED_FIELDS[m[1]]||m[1]} 항목을 입력하세요.`:message;
}
async function api(path,data={},responseType='json'){
  const controller=new AbortController();
  const deadline=timedReads.has(path)?setTimeout(()=>controller.abort(),15000):null;
  try{
   const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Local-Token':token},body:JSON.stringify(data),signal:controller.signal});
   if(!r.ok){let e;try{e=await r.json()}catch{}throw new Error(plainError(e?.error)||'로컬 처리 실패 ('+r.status+')')}
   if(responseType==='blob')return {blob:await r.blob(),name:(r.headers.get('content-disposition')||'').match(/filename="([^"\n]+)"/)?.[1]};
   return await r.json();
  }catch(e){
   if(controller.signal.aborted)throw new Error('로컬 응답 대기 시간을 초과했습니다. 잠시 후 다시 눌러주세요.');
   if(e instanceof TypeError)throw new Error('로컬 서버에 연결할 수 없습니다. 실행 상태를 확인한 후 다시 눌러주세요.');
   if(e instanceof SyntaxError)throw new Error('로컬 서버 응답을 읽을 수 없습니다. 다시 눌러주세요.');
   throw e;
  }finally{clearTimeout(deadline);}
}
function note(msg='',type='error'){
 const box=$('alert');box.dataset.state=msg?type:'';
 box.innerHTML=msg?`<div class="${{ok:'success-note',pending:'notice',hold:'warning'}[type]||'error'}">${esc(msg)}</div>`:'';
}
function markDirty(resetApproval=true){
 dirty=true;preview=null;draftRevision++;
 const insulationStatus=$('content').querySelector('[data-insulation-save]');
 if(insulationStatus)insulationStatus.textContent='저장되지 않은 변경 있음';
 const summary=$('content').querySelector('.cost-overview');
 if(summary)summary.classList.add('result-stale');
 const estimate=$('wiz-estimate');if(estimate)estimate.innerHTML='';
 scheduleEstimate();
 for(const button of $('content').querySelectorAll('[data-action="approve-full-cost"],[data-action="export-full"]'))button.remove();
 if(resetApproval&&draft?.final_cost?.confirmed){
  draft.final_cost.confirmed=false;
  const control=$('content').querySelector('[data-path="final_cost.confirmed"]');if(control)control.checked=false;
 }
}
function get(path){return path.split('.').reduce((v,k)=>v?.[k],draft)}
function updateWageAvailability(){const el=$('wage-availability');if(el){el.innerHTML=wageAvailabilityText();const first=$('content').querySelector('[data-path="wage_version_id"] option');if(first)first.textContent=wageAvailability()[0]==='적용 가능한 노임 있음'?'자동 (저장할 때 버전 고정)':wageAvailability()[0];}}
function set(path,v){const a=path.split('.');let t=draft;for(const k of a.slice(0,-1)){if(!Object.hasOwn(t,k)||t[k]===null)t[k]={};t=t[k]}const changed=t[a.at(-1)]!==v;t[a.at(-1)]=v;if(changed){
 if(a[0]==='items'&&a[2]==='answers'){
  if(a.length===4)for(const shared of ['valve_shared','insulation_shared']){
   const values=draft.items[a[1]][shared];if(values)delete values[a[3]];
  }
  if(a[3]==='small_quantity'){delete t.small_quantity_basis;delete t.small_quantity_basis_choice;}
  if(a[3]==='small_quantity_basis')t.small_quantity_basis_choice=t.small_quantity;
  if(['general_guided','general_conditions'].includes(a[3])&&a.includes('entries')){
   const key=a.at(-1);
   if(key==='percent'&&t.kind==='environment'){
    t.adjustment_reason='';t.rate_difference_reason='';t.partial_basis='';
   }
   if(key==='percent'&&a.includes('condition_reviews')){
    const entry=get(a.slice(0,-3).join('.'));
    entry.rate_difference_reason='';entry.rate_basis_percent='';
    entry.rate_basis_confirmed=false;
   }
   if(t.kind==='environment'&&['percent','adjustment_reason','rate_difference_reason','partial_basis','mode','extent','reason'].includes(key)){
    t.rate_basis_percent='';t.rate_basis_confirmed=false;
    const confirm=$('content').querySelector(`[data-path="${path.slice(0,path.lastIndexOf('.'))}.rate_basis_confirmed"]`);
    if(confirm)confirm.checked=false;
   }
   if(key==='rate_basis_confirmed')t.rate_basis_percent=v?t.percent:'';
  }
 }
 const facts=draft.final_cost?.facts;
 const paidChanged=a[0]==='materials'&&['supply','allocations','unit','spec','contract_value'].includes(a[2]);
 const contractChanged=(/^final_cost\.facts\.(contract_|safety_contract_kind)/.test(path)&&path!=='final_cost.facts.contract_amount_confirmed')||paidChanged;
 if(facts&&contractChanged){
  const confirmed=facts.contract_amount_confirmed;
  uncheck('final_cost.facts.contract_amount_confirmed');
  for(const key of ['employment','safety']){
   if(draft.final_cost.rows?.[key])uncheck(`final_cost.rows.${key}.scope_reviewed`);
  }
  if(confirmed)note('계약 금액 또는 자재 공급 내역이 바뀌어 계약 구성과 관련 비목의 확인을 해제했습니다.','pending');
 }
 if(['design_date','standard_application_mode'].includes(path)){
  analysis={};analysisRevision++;fullGuideCache=null;
  draft.items.forEach(it=>{analyzedInputs.delete(it);itemsToRestore.add(it);});
  if(draft.final_cost)draft.final_cost.pps_scope_confirmed=false;
 }
 if(path==='final_cost.stage'){
  fullGuideCache=null;
  for(const key of ['pps_scope_confirmed','confirmed','band_confirmed','facts.contract_amount_confirmed','facts.unit_total_confirmed'])uncheck('final_cost.'+key);
  for(const key of ['employment','safety','environment'])if(draft.final_cost.rows?.[key])uncheck(`final_cost.rows.${key}.scope_reviewed`);
  note('업무 단계를 바꿔 이전 검토 확인을 해제했습니다. 발주 전 설계의 계획값은 공고·계약정보로 자동 전환하지 않습니다.','pending');
 }
 if(path==='final_cost.band_basis')uncheck('final_cost.band_confirmed');
 if(/^final_cost\.facts\.(unit_scope|unit_total_(kind|basis)|safety_(total|contract_kind))$/.test(path))uncheck('final_cost.facts.unit_total_confirmed');
 if(/^final_cost\.rows\.[^.]+\.plan_evidence$/.test(path))uncheck(path.replace(/plan_evidence$/,'scope_reviewed'));
 if(facts&&/^final_cost\.(estimated_|facts\.estimate_)/.test(path)){
  uncheck('final_cost.pps_scope_confirmed');
  if(draft.final_cost.rows?.employment)uncheck('final_cost.rows.employment.scope_reviewed');
 }
 markDirty(path!=='final_cost.confirmed');
}}
const action=(a,label,cls='secondary',data='')=>`<button type="button" data-action="${attr(a)}" class="${cls}" ${data}>${esc(label)}</button>`;
const field=(label,path,opts={})=>{
  let v=opts.value!==undefined?opts.value:get(path);const extra=`data-path="${attr(path)}" ${opts.q?'data-question="1"':''} ${opts.redraw?'data-redraw="1"':''} ${opts.hold?'data-hold="1"':''}`;
  let ctrl='';if(opts.options){ctrl=`<select ${extra} ${opts.json?'data-json="1"':''}><option value="">${esc(opts.placeholder||'선택해주세요')}</option>`+opts.options.map(o=>{let pair=Array.isArray(o)?o:[o,dict[String(o)]||String(o)];let value=opts.json?JSON.stringify(pair[0]):String(pair[0]);return `<option value="${attr(value)}" ${v===pair[0]?'selected':''}>${esc(pair[1])}</option>`}).join('')+'</select>'}
  else if(opts.area)ctrl=`<textarea ${extra} placeholder="${attr(opts.placeholder||'')}">${esc(v??'')}</textarea>`;
  else ctrl=`<input ${extra} type="${opts.type||'text'}" ${opts.type==='number'?'step="any" inputmode="decimal"':''} value="${attr(v??'')}" placeholder="${attr(opts.placeholder||'')}" ${opts.maxlength?`maxlength="${opts.maxlength}"`:''}>`;
  if(opts.issue)ctrl=ctrl.replace(' data-path=', ' aria-invalid="true" data-path=');
  return `<label class="field ${opts.wide?'wide':''} ${opts.issue?'field-issue':''}"><span>${esc(label)}</span>${ctrl}${opts.issue||opts.hint?`<small>${esc(opts.issue||opts.hint)}</small>`:''}</label>`;
};
const check=(label,path,opts={})=>`<label class="check"><input type="checkbox" data-path="${attr(path)}" ${opts.question?'data-question="1"':''} ${opts.redraw?'data-redraw="1"':''} ${opts.kind?`data-kind="${attr(opts.kind)}"`:''} ${opts.value!==undefined?`data-value="${attr(opts.value)}"`:''} ${opts.checked!==undefined?opts.checked?'checked':'':get(path)===true?'checked':''}>${esc(label)}</label>`;
const panel=(title,body,extra='')=>`<section class="panel"><div class="row"><h2>${esc(title)}</h2>${extra}</div>${body}</section>`;
const warn=s=>`<div class="warning">${esc(s)}</div>`;
const notice=s=>`<div class="notice">${esc(s)}</div>`;
const title=(n,t,desc)=>`<div class="step-title">STEP ${String(n+1).padStart(2,'0')} / 04</div><h1>${esc(t)}</h1><p class="intro">${esc(desc)}</p>`;
function nav(){
 const guided=wizardVisible(),menuMode=guided?'labor':'detail';
 if($('steps').dataset.mode!==menuMode){
  const entries=guided?[[0,steps[0]],[1,steps[1]],[3,'직접노무비·Excel']]:steps.map((label,index)=>[index,label]);
  $('steps').innerHTML=entries.map(([index,label],position)=>`<button data-action="step" data-step="${index}"><b>${position+1}</b>${esc(label)}</button>`).join('');
  $('steps').dataset.mode=menuMode;
 }
 if(!$('manage-nav').children.length)manageNav();
 const currentStep=wizardVisible()?({info:0,cost:2,labor:3,direct:3,full:3}[wiz.stage]??1):step;
 for(const b of $('steps').children){
  const active=!page&&+b.dataset.step===currentStep;
  b.classList.toggle('active',active);
  if(active)b.setAttribute('aria-current','step');else b.removeAttribute('aria-current');
 }
 const menu=$('manage-menu');
 if(page){menu.open=true;menu.dataset.managing='1';}
 else if(menu.dataset.managing){menu.open=false;delete menu.dataset.managing;}
 for(const b of $('manage-nav').children)b.classList.toggle('active',b.dataset.view===page);
}
function bottom(nextText='다음 단계') {return `<div class="toolbar">${step? action('back','이전 단계'):'<span></span>'}${step<3?action('next',nextText,''):''}</div>`}
function enhanceDates(root){
 for(const native of root.querySelectorAll('input[type="date"]:not([data-date-ready])')){
  native.dataset.dateReady='1';
  const group=document.createElement('span');
  group.className='date-entry';
  const label=native.closest('label')?.querySelector('span')?.textContent||'날짜';
  native.setAttribute('aria-label',label+' 달력');
  const parts=['연도','월','일'].map((part,i)=>{
   const input=document.createElement('input');
   input.type='text';input.inputMode='numeric';input.maxLength=i?2:4;
   input.placeholder=['YYYY','MM','DD'][i];input.setAttribute('aria-label',label+' '+part);
   group.append(input);return input;
  });
  const message=document.createElement('small');
  message.className='date-feedback';message.setAttribute('aria-live','polite');
  native.before(group);native.after(message);
  let syncing=false;
  function hydrate(){
   if(syncing)return;
   const values=native.value.split('-');
   parts.forEach((input,i)=>input.value=values[i]||'');message.textContent='';group.removeAttribute('data-invalid');
  }
  function update(){
   const [year,month,day]=parts.map(x=>x.value),complete=year.length===4&&month.length===2&&day.length===2;
   const iso=complete?`${year}-${month}-${day}`:'';
   const previous=native.value;
   native.value=iso;
   message.textContent=iso&&!native.value?'달력에 있는 날짜를 입력하세요.':
     !complete&&parts.some(x=>x.value)?'연도·월·일을 모두 입력하세요.':'';
   group.toggleAttribute('data-invalid',Boolean(message.textContent));
   syncing=true;
   native.dispatchEvent(new Event('input',{bubbles:true}));
   if(native.value!==previous)native.dispatchEvent(new Event('change',{bubbles:true}));
   syncing=false;
  }
  native.addEventListener('input',hydrate);native.addEventListener('change',hydrate);
  for(const [i,input] of parts.entries()){
   input.addEventListener('input',e=>{
    input.value=input.value.replace(/\D/g,'').slice(0,input.maxLength);update();
    if(e.inputType?.startsWith('insert')&&input.value.length===input.maxLength){parts[i+1]?.focus();parts[i+1]?.select();}
   });
   input.addEventListener('keydown',e=>{
    if(i&&e.key==='Backspace'&&!input.value){e.preventDefault();parts[i-1].focus();parts[i-1].selectionStart=parts[i-1].value.length;}
   });
   input.addEventListener('paste',e=>{
    const raw=e.clipboardData.getData('text').trim();
    if(!/^\d{8}$|^\d{4}-\d{2}-\d{2}$/.test(raw))return;
    e.preventDefault();
    const digits=raw.replace(/-/g,'');
    [parts[0].value,parts[1].value,parts[2].value]=[digits.slice(0,4),digits.slice(4,6),digits.slice(6)];
    parts[2].focus();update();
   });
  }
  hydrate();
 }
}
function rememberOpenSections(root){
 for(const section of root.querySelectorAll('details[data-keep]')){
  if(section.open)openSections.add(section.dataset.keep);
  else openSections.delete(section.dataset.keep);
 }
}
function render(){
 if(!draft)return;
 if(M.designTarget?.inline&&!inlineReviewActive(M.designTarget))clearInlineReview();
 const content=$('content');
 rememberOpenSections(content);
 nav();
 const resume=wiz?.paused?panel('질문형 설계 이어서 진행',action('wiz-start','이전 질문으로 돌아가기','')):'';
 const active=document.activeElement;
 const valveContext=wizardVisible()&&['valve-table','valve-common','phase-group','insulation-common'].includes(wiz.stage);
 const bulk=content.querySelector('[data-bulk-work]');
 const bulkValues=bulk&&Array.from(bulk.querySelectorAll('input[id],select[id]'),el=>[el.id,el.value]);
 const bulkFocus=bulk?.contains(active)&&active.id;
 const position=valveContext?[window.scrollX,window.scrollY]:null;
 const valveButton=valveContext&&active.dataset.action;
 const keepControl=content.contains(active)&&(valveButton||active.dataset.valveId||active.dataset.path&&(
  valveContext||active.dataset.path.includes('.general_guided.')||['gcimpact','gcenv','site-fact','site-empty','guided-kind'].includes(active.dataset.kind)));
 const selection=keepControl&&active.selectionStart!==null&&active.selectionStart!==undefined?[active.selectionStart,active.selectionEnd]:null;
 content.innerHTML=(itemEdit?editToolbar():'')+(page?managePage():standardApplicationBanner()+
  (itemEdit?editItemView():wizardVisible()?wizardItemBar()+wizard():resume+[basic,work,costs,result][step]()));
 const updatedBulk=content.querySelector('[data-bulk-work]');
 if(updatedBulk&&updatedBulk.dataset.bulkWork===bulk?.dataset.bulkWork){
  for(const [key,value] of bulkValues){
   const control=$(key);
   if(control&&(!control.options||[...control.options].some(option=>option.value===value)))control.value=value;
  }
  if(bulkFocus)$(bulkFocus)?.focus({preventScroll:true});
 }
 for(const key of ['save','load','new-design','steps','manage-menu'])$(key).inert=!!itemEdit;
 if(keepControl){
  const target=[...content.querySelectorAll('[data-path],[data-valve-id],button[data-action]')].find(el=>active.dataset.valveId?
   el.dataset.valveId===active.dataset.valveId&&el.dataset.valveKey===active.dataset.valveKey:valveButton?
   ['action','index','key','value','phase'].every(key=>el.dataset[key]===active.dataset[key]):
   el.dataset.path===active.dataset.path&&el.dataset.value===active.dataset.value);
  target?.focus({preventScroll:true});
  if(selection&&target?.setSelectionRange)target.setSelectionRange(...selection);
 }
 restoreAuthorFields();enhanceDates(content);
 if(position)window.scrollTo(...position);
 if(page==='rules'||M.designTarget?.inline)void reviewSourceBoxes();
 scheduleEstimate();
}
const standardModes=[['design','일반 설계'],['comparison','과거 설계 · 현재 판본 비교 검토']];
function standardContext(){
 return {design_date:draft.design_date,document_hash:draft.document_hash||info.source.sha256,
  standard_application_mode:draft.standard_application_mode??'design'};
}
function legacyStandardHint(query=''){
 const hit=query.match(/(?:^|[^\d])(2\s*-\s*6\s*-\s*1|2\s*-\s*8\s*-\s*7|14\s*-\s*\d+(?:\s*-\s*\d+)?)(?![\d-])/);
 if(!hit)return '';
 const key=hit[1].replace(/\s/g,'');
 const edition=standardContext().document_hash===info.source.application.document_hash;
 const titles={'2-6-1':'2026년 강관비계 설치·해체는 공통 2-7-1에서 제목을 확인하세요.',
  '2-8-7':'2026년 비계주위 보호망은 공통 2-8-8에서 제목을 확인하세요.'};
 return '이전 판본의 번호는 같은 번호라도 다른 작업을 뜻할 수 있습니다. 부문·제목·적용 범위를 원문에서 확인하세요.'+
  (edition&&titles[key]?' '+titles[key]:'');
}
function standardApplication(){
 const ctx=standardContext(),source=info.source.application;
 const day=ctx.design_date,base=ctx.document_hash===source.document_hash;
 const mode=ctx.standard_application_mode;
 const compare=base&&mode==='comparison'&&day&&day<source.effective_from;
 if(compare)return {comparison:true,message:'현재 판본 비교 검토 · '+source.edition+' 공량 재산정 · 화면 검토용'};
 if(base&&mode==='design'&&day>=source.effective_from&&day<=source.verified_through)return {};
 return {hold:true,message:'현재 등록된 품셈으로 해당 기준일의 적정성을 확인할 수 없습니다.'};
}
function standardApplicationBanner(){
 const {hold,comparison,message}=standardApplication(),source=info.source.application;
 const selected=[info.source,...info.source_versions].find(v=>v.sha256===standardContext().document_hash);
 const label=selected?.sha256===source.document_hash?source.edition+' · '+source.errata:
  [selected?.title,selected?.version].filter(Boolean).join(' · ')||'확인되지 않은 원문';
 return `<div id="standard-application" role="status">${hold||comparison?warn(`${message} 기준일 ${draft.design_date||'미입력'} · ${label}`):''}</div>`;
}
function updateStandardApplication(){
 const banner=$('standard-application');
 if(banner)banner.outerHTML=standardApplicationBanner();
}
function standardPurpose(){
 const source=info.source.application;
 return field('품셈 적용 목적','standard_application_mode',{value:standardContext().standard_application_mode,
  options:standardModes,hint:`신규 공사는 일반 설계를 선택하고 설계기준일·등록 원문·노임을 확인하세요. 과거 설계 비교는 과거 기준일과 당시 설계의 물량·현장 조건을 준비해 현재 품셈으로 화면 재산정하는 기능입니다. 과거 원문이나 설계서를 불러와 차이를 자동 비교하거나 확정 Excel을 출력하는 기능은 지원하지 않습니다. ${source.edition} · ${source.errata} · 적용 시작 ${source.effective_from}`,wide:true});
}
let setupDeferred=false;
function wageAvailability(){
 const day=draft.design_date, chosen=info.wages.find(w=>w.version_id===draft.wage_version_id);
 const applicable=info.wages.filter(w=>w.effective_date<=day);
 if(!info.wages.length)return ['노임 미등록','공량 검토와 초안 저장은 가능합니다. 노무비와 확정 공사비는 공식 노임 등록 후 산정할 수 있습니다.'];
 if(!day)return ['기준일 입력 필요','노임 적용 여부는 설계기준일로 판단합니다.'];
 if(!applicable.length)return ['적용 가능한 노임 없음',`설계기준일 ${day} 이전에 적용되는 등록 노임이 없습니다. 최초 적용일은 ${info.wages.at(-1).effective_date}입니다.`];
 if(draft.wage_version_id&&(!chosen||chosen.effective_date>day))return ['선택 버전 확인 필요','선택한 버전이 등록돼 있지 않거나 설계기준일 이후에 적용됩니다.'];
 if(!chosen&&applicable.filter(w=>w.effective_date===applicable[0].effective_date).length>1)return ['버전 선택 필요','같은 적용일의 등록 버전이 여러 개입니다. 적용할 버전을 직접 선택하세요.'];
 if(chosen&&chosen.effective_date!==applicable[0].effective_date&&!draft.wage_override_reason?.trim())return ['선택 사유 필요','최신 적용일보다 오래된 노임을 선택한 이유를 입력하세요.'];
 return ['적용 가능한 노임 있음','직종별 미조사와 표본 제한 여부는 계산할 때 확인합니다.'];
}
function wageAvailabilityText(){const [label,reason]=wageAvailability();return `<strong>${esc(label)}</strong> · ${esc(reason)}`;}
function setupPanel(){
 return panel('처음 실행 · 기준자료 준비',notice(`표준품셈 등록 완료 · ${info.source.title} · ${info.source.page_count}쪽`)
  +'<h3>노임단가 등록 필요</h3><p>대한건설협회 발표분의 PDF를 준비하세요. 같은 발표분의 HWPX는 선택이며 교차 검증에 권장합니다. 직종·단가·적용일을 확인한 뒤 검토자 이름으로 승인합니다.</p>'
  +`<div class="btns">${action('setup-wages','공식 노임 등록','')}${action('setup-later','공량 검토·초안부터 시작')}</div><p class="hint">재료 단가, 장비 자료, AI는 필요할 때 준비합니다. AI 없이 설계할 수 있습니다.</p>`);
}
function basic(){return title(0,'어떤 공사를 설계하시나요?','공사명과 설계기준일을 먼저 등록하세요. 공종은 여러 개 선택할 수 있으며, 다른 부문의 품셈도 검색할 수 있습니다.')+
 (!info.wages.length&&!setupDeferred?setupPanel():'')+
 panel('공사 기본정보',`<div class="grid">${field('공사명','title',{placeholder:'예: 설비 보수공사',maxlength:300,wide:true})}${field('설계기준일','design_date',{type:'date',hint:'등록 품셈 및 노임의 적용 여부를 이 날짜로 확인합니다.'})}${standardPurpose()}${field('검토 감독자 (선택)','general_reviewer',{maxlength:100,hint:'품별 할증 검토에서 이름을 재사용합니다. 확인은 품마다 직접 진행합니다.'})}${field('적용 노임 버전','wage_version_id',{placeholder:wageAvailability()[0]==='적용 가능한 노임 있음'?'자동 (저장할 때 버전 고정)':wageAvailability()[0],options:info.wages.map(w=>[w.version_id,`${w.effective_date} · ${w.jobs}직종 · ${w.title} · ${w.version_id.slice(0,12)}`]),hint:'저장한 설계는 선택된 버전을 유지합니다. 같은 적용일의 버전이 여러 개이면 직접 선택해야 계산합니다.',wide:true,redraw:true})}${draft.wage_version_id?field('최신이 아닌 버전을 고른 경우의 사유','wage_override_reason',{maxlength:300,wide:true}):''}<p id="wage-availability" class="hint wide" role="status">${wageAvailabilityText()}</p>${!info.wages.length?action('setup-wages','노임 자료 등록'):''}</div><hr><h3>공종 선택</h3><div class="checks">${info.trades.map(t=>check(t,'trades',{kind:'trades',value:t,checked:draft.trades.includes(t)})).join('')}</div>`)+
 panel('기준자료',`<div class="row"><span class="tag">원문 버전 고정</span></div>${field('계산 원문','document_hash',{value:draft.document_hash||info.source.sha256,options:[info.source,...(info.source_versions||[])].map(v=>[v.sha256,`${v.title} · ${v.version}`]),redraw:true,wide:true})}${freshness()}${notice('자료는 자동으로 바꾸지 않습니다. 등록된 원문과 확인된 노임자료만 사용합니다. 직접공사비를 먼저 검토하고, 별도 승인 근거가 있으면 전체 공사비도 작성할 수 있습니다.')}`)+bottom('품 추가로 이동');}
function freshness(){const rows=info.freshness||[],opt=(list)=>list.map(([v,t])=>`<option value="${attr(v)}">${esc(t)}</option>`).join('');
 const routes={standard_pdf:'sources',wage:'wages',material:'prices',equipment:'equipment'};
 return `<div class="ref-list">${rows.map(f=>`<div class="ref source-status"><div>${esc(f.label)}<small><span class="tag">${esc(f.state==='no_change'&&!f.needs_refresh?'확인 범위에서 변경 없음':f.state_label)}</span> 마지막 성공 확인 ${esc(f.last_success_on||'없음')} · ${f.needs_refresh?'<b>갱신 확인 필요 (90일 기준)</b>':'90일 이내'}</small><small>${esc(f.note)}</small>${f.check_scope?`<small>${esc(f.check_scope)}</small>`:''}<small>단계: ${(f.stages||[]).map(g=>(g.done?'✔ ':'– ')+esc(g.label)+(g.count?' '+g.count:'')).join(' · ')}</small>${f.same_year_revision==='unverified'?'<small>동일 연도 개정 여부는 공식 게시처에서 확인하세요.</small>':''}${f.state==='new_found'?'<small>공식 파일 다운로드 또는 사용자 등록과 검토가 필요합니다.</small>':''}</div><div class="btns"><a href="${attr(f.url)}" target="_blank" rel="noreferrer">공식 게시처</a>${f.errata_url?`<a href="${attr(f.errata_url)}" target="_blank" rel="noreferrer">2026 정오표 1차</a>`:''}${action('check-public','공개 목록 확인','secondary small',`data-source="${attr(f.source)}"`)}${routes[f.source]?action('manage-source-status','등록·승인 보기','secondary small',`data-view="${routes[f.source]}"`):''}</div></div>`).join('')}</div><details><summary>자료 최신 여부를 직접 확인하고 기록</summary><div class="grid"><label class="field"><span>확인한 자료</span><select id="fresh-source">${opt(rows.map(f=>[f.source,f.label]))}</select></label><label class="field"><span>확인 결과</span><select id="fresh-result">${opt([['unverified','미확인'],['no_change','변경 없음'],['new_found','신규 자료 발견'],['failed','확인 실패']])}</select></label><label class="field"><span>확인자</span><input id="fresh-checker" maxlength="100"></label><label class="field"><span>확인 근거 (본 공고·게시물 등)</span><input id="fresh-note" maxlength="1000"></label><label class="field"><span>새 자료의 발표일 (신규 자료 발견일 때)</span><input id="fresh-published" type="date"><small>자재 단가 자료는 기준일을 입력해야 이전 자료를 구분할 수 있습니다.</small></label></div>${action('record-check','확인 결과 기록')}</details>`}
// TASK-007: dimension rows; the server computes and checks them (quantity_calc.py), the screen only edits.
const DIMT={length:'길이 × 개수 (m)',area:'평면 면적: 가로 × 세로 × 개소수 (㎡)',scaffold:'직사각형 비계 측면 면적 (㎡)',plate_weight:'철판 중량: 면적 × 두께 × 원문 단위중량 (kg/t)',grating_weight:'그레이팅 중량: 면적 × ㎡당 중량(근거 입력) (kg/t)',insulation_volume:'원통 보온재 부피: π/4(d1² − d0²) × 길이 (㎥)'};
const DIMF={length:[['length','길이']],area:[['width','가로'],['length','세로']],scaffold:[['length','설치 길이'],['bottom','하단 높이'],['top','상단 높이']],plate_weight:[['width','가로'],['length','세로']],grating_weight:[['width','가로'],['length','세로']],insulation_volume:[['length','배관 길이']]};
const DIMN={length:'길이',width:'가로',bottom:'하단',top:'상단',count:'개수'},DENS=['강·주강·단철','스테인리스 STS304','스테인리스 STS430','주철'];
const SCAFFOLD_SIDES=[['front','전면','length'],['back','후면','length'],['left','좌측','width'],['right','우측','width']];
function scaffoldLayout(it){
 const layout=it.scaffold_layout||{}, sides=layout.sides||[];
 return `<details class="wide" data-keep="scaffold-layout-${attr(it.id)}" ${openSections.has('scaffold-layout-'+it.id)?'open':''}><summary>폭·길이·높이로 측면 행 만들기</summary><p class="hint">실제 비계 설치선 기준의 W·L과 비계 자체 높이 H를 입력하세요. 전·후면은 L × H, 좌·우측은 W × H입니다.</p><div class="grid">${[['width','폭 W(m)'],['length','길이 L(m)'],['height','높이 H(m)'],['count','같은 규격 개소수']].map(([key,label])=>`<label class="field"><span>${label}</span><input id="scaffold-${key}" type="number" step="${key==='count'?'1':'any'}" value="${attr(layout[key]??(key==='count'?'1':''))}"></label>`).join('')}</div><div class="checks">${SCAFFOLD_SIDES.map(([key,label])=>`<label><input type="checkbox" id="scaffold-${key}" ${sides.includes(key)?'checked':''}> ${label}</label>`).join('')}</div>${action('scaffold-layout','선택한 면의 치수 행 적용','secondary small',`data-index="${selected}"`)}</details>`;
}
function dimEditor(it,p,scaffoldOnly=false){const t=it.dimension_type,rows=it.dimension_rows||[];
 let h=scaffoldOnly?'<p class="hint wide">직사각형 비계 측면 면적</p>':
  field('산출 유형',p+'.dimension_type',{options:Object.entries(DIMT),redraw:true,hold:true,wide:true});
 if(t&&t.endsWith('weight'))h+=field('중량 단위',p+'.dimension_output_unit',{options:[['kg','kg'],['t','t']],hold:true});
 if(!t)return h;
 if(t==='scaffold')h+=scaffoldLayout(it)+'<p class="hint wide">설치 길이(m) × [상단 높이(m) − 하단 높이(m)] × 개소수. 예: 5 m × (6 m − 0 m) × 1개소 = 30 ㎡. 같은 바닥 기준으로 높이를 잽니다. 발판 폭·수평 면적은 별도로 검토하세요. 하단이 0이 아니거나 첫 높이 구간을 넘으면 검토된 측면 면적을 직접 입력하세요.</p>';
 h+='<div class="wide">'+rows.map((r,j)=>{const rp=`${p}.dimension_rows.${j}`,n=(k,l,hint)=>field(l,rp+'.'+k,{type:'number',hold:true,hint});
  return `<div class="subpanel"><div class="row"><strong>산출 ${j+1}행</strong>${action('dim-remove','행 삭제','danger small',`data-index="${selected}" data-sub="${j}"`)}</div><div class="grid three">${field('행 이름',rp+'.label',{hold:true,maxlength:100})}${field('치수 단위',rp+'.dim_unit',{options:[['m','m'],['mm','mm']],hold:true})}${DIMF[t].map(([k,l])=>n(k,l)).join('')}${t==='plate_weight'?n('thickness_mm','두께(mm)')+field('재질 (원문 단위중량 표)',rp+'.material',{options:DENS,hold:true}):''}${t==='grating_weight'?n('unit_weight_kg_m2','㎡당 중량(kg/㎡)','제조사 규격·도면 값. 철판 두께×밀도 아님')+field('㎡당 중량 근거',rp+'.unit_weight_source',{hold:true,maxlength:300}):''}${t==='insulation_volume'?n('outer_diameter_mm','배관 외경(mm)','호칭경(100A 등)이 아니라 실제 외경')+field('외경 근거 (실측·규격)',rp+'.outer_diameter_source',{hold:true,maxlength:300})+n('thickness_mm','보온 두께(mm)'):''}${n('count','개수','정수')}</div></div>`}).join('')+'</div>';
 return h+`<div class="btns wide">${action('dim-add','+ 산출 행 추가','secondary small',`data-index="${selected}"`)}<span class="hint">품셈마다 물량 기준이 달라 품셈에 맞는 유형만 계산합니다. 직접 입력 물량과 합산하지 않습니다. 구매 물량은 재료비 단계에서 따로 입력합니다.</span></div>`;}
function dimResult(a){const d=a.input_answers?.quantity_rows;if(!d)return '';const show=o=>Object.entries(o).map(([k,v])=>`${DIMN[k]||k} ${v}`).join(', ');
 return `<div class="table-wrap"><table><thead><tr><th>산출 행</th><th>입력 치수</th><th>m 환산</th><th>행 물량</th></tr></thead><tbody>${d.rows.map((x,k)=>`<tr><td>${k+1} ${esc(x.label)}</td><td>${esc(show(x.entered))} (${esc(x.dim_unit)})</td><td>${esc(show(x.metres))}</td><td class="num">${esc(fmt(x.quantity))} ${esc(d.unit)}</td></tr>`).join('')}</tbody></table></div><p class="hint">${esc(d.formula)}${d.sources.length?' · '+esc(d.sources.join(' / ')):''}</p>`}
function newItem(){return {id:id(),work_name:'',quantity_mode:'direct',quantity:'',unit:'',dimensions:{},answers:{},expense:{other_status:'unknown',review_reason:'',lines:[]},material:{status:'unknown',reason:''}}}
function workUnit(unit){const s=String(unit||'').normalize('NFKC').trim().toLowerCase();return ({ea:'개','m^2':'m2','m^3':'m3','킬로그램':'kg','톤':'t'})[s]||s;}
function compatibleWorkUnit(left,right){const a=workUnit(left),b=workUnit(right);return a&&b&&(a===b||[a,b].every(u=>['kg','t'].includes(u)));}
function appliedQuantity(result){
 const phases=new Map((result?.resources||[]).map(r=>[r.phase,`${fmt(r.small_quantity?.applied??r.quantity)} ${r.quantity_unit}`]));
 const quantities=[...new Set(phases.values())];
 return quantities.length>1?[...phases].map(([phase,qty])=>`${phaseLabel(phase)} ${qty}`).join(' / '):quantities[0]||'';
}
function quantityReview(a,i){
 const conflicts=a.result.quantity_conflicts||[];
 if(!conflicts.length)return '';
 const invalid=conflicts.filter(x=>x.invalid);
 const p=`items.${i}.`;
 const fields=invalid.filter(x=>x.field!=='quantity'||wizardVisible()).map(x=>field(x.field==='quantity'?'기본 물량 수정':'품셈 '+(a.questions.find(q=>q.key===x.field)?.label||'적용 물량 수정'),p+(x.field==='quantity'?x.field:'answers.'+x.field),{type:'number',q:true,issue:`이전 입력 ${x.entered} · ${x.message}`})).join('');
 const values=[...new Set(conflicts.map(x=>x.value))];
 const choose=values.length===1&&values[0]!=null?`${action('resolve-work-quantity','품셈 물량으로 기본값 수정','secondary small',`data-index="${i}" data-value="rule"`)}`:'';
 return `<div class="subpanel warning" role="alert" data-path="${p}quantity_conflict" tabindex="-1"><h3>기본 물량과 적용 물량을 확인하세요</h3>${conflicts.map(x=>`<p>${esc(x.message)}</p>`).join('')}${fields?`<div class="grid">${fields}</div>${action('analyze','수정한 물량 확인','primary small')}`:`<div class="btns">${a.linked_quantity?.value?action('resolve-work-quantity','기본 물량 사용','secondary small',`data-index="${i}" data-value="base"`):''}${choose}</div>`}</div>`;
}
function reviewedQuestions(a){return a.answered.filter(q=>!(a.linked_quantity?.value&&a.linked_quantity.keys.includes(q.key)));}
function itemSummary(it,i){
 const key=analyzedInputs.get(it),a=key&&key===analysisInput(it)?analysis[it.id]:null;
 const result=preview?.items?.[i]?.quantity_result||a?.result;
 const status=!it.work_name.trim()?'작성 대기':result?.status==='resource_quantity_calculated'?'공량 계산 완료':result?.blockers?.length||it.review_standard?'검토 필요':'작성 중';
 const qty=appliedQuantity(result);
 return `<small>품 ${i+1} · ${status}</small><strong>${esc(it.work_name||'작업명 미입력')}</strong><small>${qty?'적용 '+esc(qty):result?.quantity_conflicts?.length?'적용 물량 미확정':esc([it.quantity||'—',it.unit].filter(Boolean).join(' '))}</small>`;
}
function scopeActions(it,i){
 const index=`data-index="${i}"`;
 const selected=it.answers.rule_key||it.answers.pilot_standard||it.review_standard;
 return action('label-work','표시 작업명 수정','secondary small',index)+
  (selected?action('release-standard','품셈 적용 해제','secondary small',index):'')+
  action('toggle-exclusion',it.exclusion_reason?'산출에 다시 포함':'산출에서 제외','secondary small',index);
}
function exclusionStatus(it){
 return it.exclusion_reason?`산출 제외 · ${it.exclusion_reason}`:it.standard_released?'품셈 적용 해제 · 미확정':'';
}
function draftIndex(r,index){return r.draft_item_indices?.[index]??index;}
function excludedResults(r){
 return r.excluded_items?.length?panel('산출에서 제외한 항목',table(['작업','입력 물량','감독자 확인 사유'],
  r.excluded_items.map(row=>tr([row.name,[row.quantity,row.unit].filter(Boolean).join(' '),row.reason].map(esc))))):'';
}
function valveRows(item){
 return item.valve_group?draft.items.filter(it=>it.valve_group?.id===item.valve_group.id):[];
}
const VALVE_COMMON_KEYS=['target_confirm','specific_removal_standard','equipment_category','special_equipment',
 'valve_independent','relocation','removal_reuse','special'];
const PARTS_REMOVAL_KEY='유지관리:4-1-7@기계설비:13-3-1:parts';
function partsRemovalRow(row){return row?.phase_group?.phase==='remove'&&insulationParts(row)&&row.standard_mode!=='direct_quote'&&!row.exclusion_reason;}
function partsWrongRule(row){return partsRemovalRow(row)&&!!ruleIdentity(row)&&row.answers.rule_key!==PARTS_REMOVAL_KEY;}
function partsRemovalActions(row,i){return `<div class="btns">${action('parts-removal-review','해체 품셈 선택 · 원문 검토','primary',`data-index="${i}"`)}${action('parts-other-search','다른 품셈 검색·규칙 작성','secondary',`data-index="${i}"`)}${action('group-direct-basis','별도 직접비 검토','secondary',`data-index="${i}"`)}</div>`;}
function replacePartsInstallRule(row,rule){
 // Explicit user selection only. Do not carry installation-only answers to a removal rule.
 if(partsWrongRule(row)){
  for(const key of INSULATION_COMMON_KEYS)if(key!=='special')delete row.answers[key];
  delete row.insulation_shared;delete row.insulation_common;
 }
 if(row.insulation_detail&&INSULATION_TARGETS[row.insulation_detail])row.answers.part=INSULATION_TARGETS[row.insulation_detail];
 pinScheduleRule(row,rule,null,'insulation');
}

const INSULATION_COMMON_KEYS=['specific_removal_standard','equipment_category','special_equipment','relocation','removal_reuse','insulation_equivalence','target_confirm','basic_spec','single_layer','hot','prefab_lagging','raw_lagging','reuse','cut_removal','special'];
function bulkSchedule(prefix, fields, phases, index, extra=''){
 return panel('일괄 입력',`<div data-bulk-work="${attr(workGroup(draft.items[index]).id)}">`+
  choice(prefix+'-bulk-phase','적용 범위',[['all','전체'],...phases.map(phase=>[phase,phase==='remove'?'철거':'설치'])],'all')+
  extra+'<div class="grid">'+fields.map(([key,label,options,settings])=>`<div>${options?choice(prefix+'-bulk-'+key,label,options.map(value=>[value,value])):
   input(prefix+'-bulk-'+key,label,settings)}${action(prefix+'-bulk-apply',label+' 적용','secondary small',`data-index="${index}" data-value="${key}"`)}</div>`).join('')+'</div></div>');
}
function valvePeers(row){
 return row.answers.rule_id?valveRows(row).filter(other=>!other.exclusion_reason&&other.standard_mode!=='direct_quote'&&
  other.valve_group.phase===row.valve_group.phase&&other.answers.rule_id===row.answers.rule_id):[];
}
function valveAnchor(row){
 return [...valvePeers(row)].sort((a,b)=>Number(valveCommonConfirmed(b))-Number(valveCommonConfirmed(a))||
  VALVE_COMMON_KEYS.filter(k=>b.answers[k]!=null).length-VALVE_COMMON_KEYS.filter(k=>a.answers[k]!=null).length)[0]||row;
}
function valveCommonConfirmed(row){
 return commonConfirmed(row,row.valve_common);
}
function ruleIdentity(row){
 return row.answers.rule_id||(row.answers.pilot_standard!=='hold'?row.answers.pilot_standard:null);
}
function scheduleRuleNeeded(row,rule,pilot){
 const {rule_id,rule_key,rule_revision,pilot_standard}=row.answers;
 if(rule&&rule_key&&rule_key!==rule.rule_key)return false;
 if(pilot&&rule_key)return false;
 if(!ruleIdentity(row))return true;
 return rule?rule_id!==rule.rule_id||rule_revision!==rule.revision:
  pilot_standard===pilot&&!sameAnswer(row.standard_selection,standardSelection(row));
}
function pinScheduleRule(row,rule,pilot,kind){
 const shared=kind+'_shared',common=kind+'_common',a=row.answers;
 for(const [key,value] of Object.entries(row[shared]||{}))if(sameAnswer(a[key],value))delete a[key];
 delete row[shared];delete row[common];delete a.pilot_standard;
 if(rule)Object.assign(a,{rule_key:rule.rule_key,rule_id:rule.rule_id,rule_revision:rule.revision});
 else a.pilot_standard=pilot;
 delete row.standard_released;delete row.released_rule;delete row.review_standard;
 row.standard_selection=standardSelection(row);
 invalidateItem(draft.items.indexOf(row),false,[]);
}
function scheduleRows(rows,phase){
 return rows.filter(row=>!row.exclusion_reason&&row.standard_mode!=='direct_quote'&&
  (phase==='all'||workGroup(row).phase===phase));
}
function commonConfirmed(row,common){
 return !!common&&common.rule===ruleIdentity(row)&&common.hash===standardContext().document_hash&&
  Object.entries(common.values).every(([key,value])=>sameAnswer(row.answers[key],value));
}
function checkedCommonValues(row,a,keys){
 const current=a&&analyzedInputs.get(row)===analysisInput(row);
 if(!current)return {};
 return Object.fromEntries((a.answered||[]).filter(q=>keys.includes(q.key)&&!q.inferred&&q.value!=null&&
  (q.key!=='special'||sameAnswer(q.value,['해당 없음']))).map(q=>[q.key,q.value]));
}
function propagateConditions(row,peers,values,sharedKey){
 for(const other of peers.filter(other=>other!==row)){
  const updates=Object.entries(values).filter(([key,value])=>!sameAnswer(other.answers[key],value)&&
   (other.answers[key]==null||other.answers[key]===''||sameAnswer(other.answers[key],other[sharedKey]?.[key]))&&
   (key!=='special'||!other.special_review_pending&&!other.answers.general_conditions&&!other.answers.general_guided));
  if(!updates.length)continue;
  other[sharedKey]||={};
  for(const [k,v] of updates)other.answers[k]=other[sharedKey][k]=clone(v);
  invalidateItem(draft.items.indexOf(other),false,[]);
 }
}
function shareCurrentAnswer(row,key,value){
 const valve=!!row?.valve_group,kind=valve?'valve':'insulation';
 if(wiz.stage!==(valve?'valve-common':'insulation-common')||!ruleIdentity(row)||!(valve?VALVE_COMMON_KEYS:INSULATION_COMMON_KEYS).includes(key)||key==='special'||value==null||value==='')return;
 propagateConditions(row,valve?valvePeers(row):insulationRulePeers(row),{[key]:value},kind+'_shared');
}
function shareNoSpecial(row){
 if(!row||!sameAnswer(row.answers.special,['해당 없음'])||!ruleIdentity(row))return;
 const valve=!!row.valve_group,kind=valve?'valve':'insulation';
 if(wiz.stage!==(valve?'valve-common':'insulation-common'))return;
 delete row.special_review_pending;
 propagateConditions(row,valve?valvePeers(row):insulationRulePeers(row),{special:['해당 없음']},kind+'_shared');
 markDirty();
}
function sameAnswer(a,b){return JSON.stringify(a)===JSON.stringify(b);}
function valveMissing(row,questions){
 return questions.some(q=>row.answers[q.key]==null||row.answers[q.key]===''||Array.isArray(row.answers[q.key])&&!row.answers[q.key].length);
}
function valveCommonPanel(row,a){
 return groupCommonPanel(row,a,valvePeers(row),VALVE_COMMON_KEYS,'valve');
}
function groupCommonPanel(row,a,peers,keys,kind){
 const group=workGroup(row),i=draft.items.indexOf(row),valve=kind==='valve';
 const questions=[...(a.questions||[]),...(a.answered||[])].filter(q=>keys.includes(q.key));
 const waiting=peers.filter(other=>valveMissing(other,questions));
 return wizHeader(valve?'밸브 공통 조건':'보온 공통 조건')+`<h1>${group.phase==='remove'?'철거':'설치'} 공통 조건</h1>
  <p>${esc(group.title)} · ${esc(a.result.standard_title||'품셈 검토')}</p>`+
  notice(`같은 단계·승인 규칙 ${peers.length}행 · 공통 입력이 비어 있는 행 ${waiting.length}개. 선택하는 즉시 호환 행에 반영합니다. 별도로 답한 값과 개별 특수환경·할증은 유지합니다.`)+
  (questions.length?panel('검토할 조건',questions.map(q=>`<div class="question">${questionField({...q,value:row.answers[q.key]??null},`items.${i}.answers.${q.key}`,a)}</div>`).join('')):
   warn('공통 질문을 표시하려면 이 단계의 승인 품셈과 적용 범위를 먼저 확인하세요.'))+
  (row.special_review_pending?action('wiz-special-apply','선택한 작업환경 확인','secondary',`data-index="${i}"`):'')+
  `<div class="btns">${action(valve?'wiz-valve-table':'wiz-phase-group','규격표로 돌아가기')}${action(valve?'wiz-valve-share':'insulation-share','확인한 공통 조건 적용','primary',`data-index="${i}"`)}</div>`;
}
function valvePair(item, allowLegacy=false){
 if(item.valve_group.mode!=='reinstall')return [item];
 const rows=valveRows(item),phase=item.valve_group.phase;
 if(item.valve_pair_id){
  const other=rows.find(row=>row.valve_group.phase!==phase&&row.valve_pair_id===item.valve_pair_id);
  return other?[item,other]:[item];
 }
 if(!allowLegacy)return [item];
 const index=rows.filter(row=>row.valve_group.phase===phase).indexOf(item);
 const other=rows.filter(row=>row.valve_group.phase!==phase)[index];
 return other?[item,other]:[item];
}
function workGroup(item){return item?.phase_group||item?.valve_group;}
function phaseRows(item){return draft.items.filter(row=>row.phase_group?.id===item.phase_group.id);}
function orderedWorkItems(){
 const groups=new Set();
 return draft.items.flatMap((it,i)=>{
  const group=workGroup(it)?.id;
  if(group&&groups.has(group))return [];
  if(group)groups.add(group);
  return [[it,i]];
 });
}
function valveWorkSummary(it,i){
 if(it.phase_group)return `<small>보온 · ${phaseRows(it).length}개 산출 행</small><strong>${esc(it.phase_group.title)}</strong>`;
 if(!it.valve_group)return itemSummary(it,i);
 const rows=valveRows(it);
 const done=rows.filter(row=>!row.exclusion_reason).every(row=>analyzedInputs.get(row)===analysisInput(row)&&analysis[row.id]?.result.status==='resource_quantity_calculated');
 return `<small>밸브 작업 · ${done?'공량 계산 완료':'규격과 산출 확인'}</small><strong>${esc(it.valve_group.title)}</strong><small>${rows.length}개 산출 행</small>`;
}
function wizardItemBar(){
 if(!draft.items.length)return '';
 const current=draft.items[selected];
 const items=orderedWorkItems().map(([it,i])=>{const active=i===selected||workGroup(it)&&workGroup(it).id===workGroup(current)?.id;
  return `<button type="button" class="item-button ${active?'active':''}" data-action="wiz-next-item" data-index="${i}" aria-current="${!!active}">${valveWorkSummary(it,i)}</button>`;});
 return `<section class="wizard-items" aria-label="설계 작업 목록"><div class="work-strip">
  <div class="current-work">${current?valveWorkSummary(current,selected):''}</div><div class="btns">${current?.phase_group?action('wiz-phase-group','보온 단계·물량 확인','secondary'):current?.valve_group?action('wiz-valve-table','규격·물량표','secondary'):current?action('open-item-edit','현재 작업 수정','secondary',`data-index="${selected}"`):''}${wiz.reviewReturn&&step===1?action('return-review','계산 결과로 돌아가기','secondary'):''}${action('wiz-add-item','+ 작업 추가','secondary')}</div>
  </div><details class="work-list" data-keep="wizard-work-list" ${openSections.has('wizard-work-list')?'open':''}><summary>작업 목록 (${items.length})</summary>
  <div class="item-list">${items.join('')}</div><div class="btns">${current&&!workGroup(current)?action('remove-item','현재 작업 삭제','danger small'):''}</div></details></section>`;
}
function beginPhaseGroup(it,mode){
 if(workGroup(it)||draft.items.length>=100||!['install','replace','reinstall'].includes(mode))return;
 const index=draft.items.indexOf(it), approved=it.answers.rule_key?.startsWith('기계설비:13-3-1:');
 if(mode==='install'){
  it.phase_group={id:id(),title:it.work_name,mode,phase:'install'};
  it.insulation_target=it.answers.rule_key?.endsWith(':parts')?'parts':'pipe';
  markDirty();return wizStage('phase-group');
 }
 const keep=approved||it.answers.pilot_standard==='insulation';
 const remove=approved?newItem():it, install=approved?it:newItem();
 const group={id:id(),title:it.work_name,mode};
 const sizes=[...group.title.matchAll(/(?<!\d)(\d+)\s*[aA](?![a-zA-Z0-9])/g)];
 for(const [phase,row] of [['remove',remove],['install',install]]){
  const preserve=row===it&&keep;
  const selectedAnswers=preserve?{...row.answers}:{};
  row.phase_group={...group,phase};
  delete row.scope_work_name;
  if(it.answers.rule_key?.endsWith(':parts')||it.insulation_target==='parts')row.insulation_target='parts';
  const parts=row.insulation_target==='parts';
  row.work_name=phase==='remove'?(parts?'플랜트 부속품 보온재 해체':'배관 보온재 해체'):
   '플랜트 '+(parts?'부속품':'배관')+' 보온 '+(mode==='replace'?'신규 설치':'재설치');
  if(!row.unit)row.unit=parts?'개':'m';
  if(row===it){
   invalidateItem(index,!preserve,[]);
   if(preserve){
    delete selectedAnswers.work_scope;
    Object.assign(row.answers,selectedAnswers);
    row.standard_selection=standardSelection(row);
   }
   const key=phase==='remove'?'diameter_mm':'size_mm';
   if(!row.answers[key]&&sizes.length===1)row.answers[key]=sizes[0][1];
  }
  delete row.answers.work_scope;
 }
 if(mode==='reinstall')remove.answers.reuse=true;
 draft.items.splice(index,1,remove,install);
 selected=draft.items.indexOf(it);
 markDirty();wizStage('phase-group');
}
function insulationParts(row){
 return row.insulation_target==='parts'||row.answers.rule_key==='기계설비:13-3-1:parts';
}
const INSULATION_MATERIALS=['고무발포보온재','발포폴리에틸렌보온재','유리면보온재(글라스울)'];
function insulationPeers(row){
 const group=row.phase_group;
 return scheduleRows(phaseRows(row),group.phase).filter(other=>insulationParts(other)===insulationParts(row));
}
function insulationRulePeers(row){return insulationPeers(row).filter(other=>ruleIdentity(other)===ruleIdentity(row));}
function insulationAnchor(row){
 const peers=insulationRulePeers(row);
 return peers.find(other=>commonConfirmed(other,other.insulation_common))||
  [...peers].sort((a,b)=>INSULATION_COMMON_KEYS.filter(key=>b.answers[key]!=null).length-
   INSULATION_COMMON_KEYS.filter(key=>a.answers[key]!=null).length)[0]||row;
}
function insulationKey(row,key){
 return key==='size_mm'&&row.phase_group.phase==='remove'&&!insulationParts(row)?'diameter_mm':key;
}
function insulationSavedQuantities(row){
 return row.insulation_prior_quantity ?
  {[row.insulation_prior_quantity.unit]:row.insulation_prior_quantity.quantity,...row.insulation_saved_quantities} :
  {...row.insulation_saved_quantities};
}
function insulationQuantityHint(row){
 const stored=Object.entries(insulationSavedQuantities(row)).map(([unit,quantity])=>`${quantity} ${unit||'(단위 미확정)'}`);
 return stored.length?`보관 물량 ${stored.join(' · ')}`:'';
}
function changeInsulationTarget(row,target,bulk=false){
 if(!Object.hasOwn(INSULATION_TARGETS,target)||row.insulation_detail===target)return;
 const parts=!!INSULATION_TARGETS[target],changedUnit=parts!==insulationParts(row),oldUnit=row.unit;
 const i=draft.items.indexOf(row),size=row.answers[insulationKey(row,'size_mm')]??row.answers.size_mm??row.answers.diameter_mm;
 const thickness=row.answers.thickness_mm;
 if(changedUnit){
  if(row.quantity_mode!=='direct')return note('치수 산출 행은 개별 검토에서 단위와 물량을 확인하세요.','hold');
  if(row.quantity!=null&&row.quantity!==''){
   if(!bulk&&!confirm(`기존 물량 ${row.quantity} ${oldUnit}을 보관하고 새 단위의 물량을 입력할까요?`))return;
   row.insulation_saved_quantities={...insulationSavedQuantities(row),[oldUnit||'']:row.quantity};
   delete row.insulation_prior_quantity;
  }
  row.quantity='';
  for(const [key,value] of Object.entries(row.insulation_shared||{}))
   if(sameAnswer(row.answers[key],value))delete row.answers[key];
  delete row.insulation_common;delete row.insulation_shared;
  releaseStandard(row,i);
  for(const key of ['diameter_mm','size_mm','material','rule_qty','quantity_m','install_qty','remove_qty','work_scope'])delete row.answers[key];
 }
 row.insulation_target=parts?'parts':'pipe';row.insulation_detail=target;row.unit=parts?'개':'m';
 if(parts)row.answers.part=INSULATION_TARGETS[target];else delete row.answers.part;
 if(size!=null)row.answers[insulationKey(row,'size_mm')]=size;
 if(thickness!=null)row.answers.thickness_mm=thickness;
 const phase=row.phase_group.phase==='remove'?'해체':'설치';
 row.scope_work_name=`플랜트 ${parts?target:'배관 직관'} 보온재 ${phase}`;
 row.standard_selection=standardSelection(row);
 invalidateItem(i,false,[]);
 return changedUnit;
}
function insulationSaveStatus(){
 return `<p class="hint" role="status" data-insulation-save>${dirty?'저장되지 않은 변경 있음':draftId?'이 PC에 저장된 초안':'아직 저장하지 않은 초안'}</p>`;
}
function insulationReturn(){
 return insulationSaveStatus()+action('insulation-finish','입력 완료 · 규격표로 돌아가기','primary');
}
function insulationRowStatus(row){
 const remove=row.phase_group.phase==='remove',parts=insulationParts(row);
 const checked=analyzedInputs.get(row)===analysisInput(row)?analysis[row.id]:null,result=checked?.result;
 return exclusionStatus(row)||(row.standard_mode==='direct_quote'?'별도 직접비 검토':partsWrongRule(row)?'설치 규칙 연결됨 · 해체 품셈 선택 필요':remove&&parts&&!ruleIdentity(row)?'부속품 철거 품셈 확인 필요':
  !ruleIdentity(row)?'공통 품셈 선택 필요':row.quantity_mode==='direct'&&!row.quantity||
  !row.answers[insulationKey(row,'size_mm')]||!row.answers.thickness_mm?'구경·두께·물량 확인 필요':
  checked?.questions.length?checked.questions.map(q=>q.label).join(' · '):result?.resources.length?'공량 계산 완료':result?.blockers[0]||'규격별 공량 확인 필요');
}
// Review state follows current analysis, never merely a previous button click.
function scheduleReviewState(row){
 if(row.exclusion_reason)return {key:'excluded',label:'산출 제외',button:'조건 보기'};
 if(row.standard_mode==='direct_quote')return {key:'pending',label:'별도 직접비 검토',button:'조건 검토'};
 const current=analyzedInputs.get(row)===analysisInput(row)?analysis[row.id]:null;
 const result=current?.result;
 const duplicate=row.valve_group&&valveDuplicate(row,valveRows(row));
 if(!duplicate&&!row.special_review_pending&&result?.status==='resource_quantity_calculated'&&result.resources?.length&&!result.blockers?.length&&!current.questions?.length)
  return {key:'done',label:'검토 완료',button:'검토 완료 · 다시 보기'};
 return {key:'pending',label:'검토 필요',button:'조건 검토'};
}
function scheduleStatus(row,status){
 const state=scheduleReviewState(row);
 return `<div class="schedule-review-state" data-review-state="${state.key}" data-schedule-status="${attr(row.id)}"><strong class="schedule-review-label">${esc(state.label)}</strong><span class="schedule-review-detail">${esc(status)}</span></div>`;
}
function scheduleReviewAction(row,act,index){
 const state=scheduleReviewState(row);
 const label=act==='wiz-phase-row'?(state.key==='done'?'검토 완료 · 다시 보기':'개별 예외·원문 검토'):state.button;
 return action(act,label,`secondary small schedule-review-button review-${state.key}`,`data-index="${index}"`);
}
function showScheduleStatus(row,status){
 const control=[...$('content').querySelectorAll('[data-schedule-status]')].find(node=>node.dataset.scheduleStatus===row.id);
 if(!control)return;
 const state=scheduleReviewState(row);
 control.dataset.reviewState=state.key;
 control.querySelector('.schedule-review-label').textContent=state.label;
 control.querySelector('.schedule-review-detail').textContent=status;
 const button=control.parentElement.querySelector('.schedule-review-button');
 if(button){
  button.classList.remove('review-done','review-pending','review-excluded');
  button.classList.add('review-'+state.key);
  button.textContent=button.dataset.action==='wiz-phase-row'?(state.key==='done'?'검토 완료 · 다시 보기':'개별 예외·원문 검토'):state.button;
 }
}
function phaseGroupPanel(it,a){
 const group=it.phase_group;
 const members=phaseRows(it), phases=[...new Set(members.map(row=>row.phase_group.phase))];
 const editable=scheduleRows(members,'all'), units=[...new Set(editable.map(row=>insulationParts(row)?'개':'m'))];
 const selectedUnit=insulationParts(it)?'개':'m';
 const rows=members.map(row=>{
  const i=draft.items.indexOf(row),remove=row.phase_group.phase==='remove',parts=insulationParts(row);
  const target=row.insulation_detail||(parts?Object.keys(INSULATION_TARGETS).find(target=>INSULATION_TARGETS[target]===row.answers.part):'직관');
  const expected=partsWrongRule(row)?'설치품 연결 오류 · 해체 선택':row.answers.rule_key===PARTS_REMOVAL_KEY?'13-3-1 × 4-1-7 · 개당':remove?(parts?'해체 품셈 미연결':'4-1-4 · m당'):(parts?'13-3-1 · 개당':'13-3-1 · m당');
  const sameKind=insulationCounterparts(row);
  const path=`items.${i}`, unit=parts?'개':'m', locked=row.standard_mode==='direct_quote'||row.exclusion_reason;
  const sizeKey=insulationKey(row,'size_mm');
  const targetCell=locked?esc(target):`<select data-insulation-target="${attr(row.id)}" aria-label="보온 대상">
   ${!target?'<option value="">대상 선택</option>':''}${Object.keys(INSULATION_TARGETS).map(value=>`<option ${value===target?'selected':''}>${esc(value)}</option>`).join('')}</select>`;
  return tr([remove?'해체':group.mode==='reinstall'?'재설치':'신규 설치',targetCell,esc(expected),
   locked?esc(row.answers[sizeKey]):field('구경 (mm)',`${path}.answers.${sizeKey}`,{type:'number'}),
   locked?esc(row.answers.thickness_mm):field('보온 두께 (mm)',path+'.answers.thickness_mm',{type:'number'}),
   locked||row.quantity_mode!=='direct'?esc(`${row.quantity||'치수 산출'} ${row.unit}`):
    field(`물량 (${unit})`,path+'.quantity',{type:'number',hint:insulationQuantityHint(row)}),
   locked?esc(row.insulation_material):(!parts&&remove?field('4-1-4 재질',path+'.answers.material',{options:INSULATION_MATERIALS}):'')+
    field('보온재 사양',path+'.insulation_material',{maxlength:160}),
   scheduleStatus(row,insulationRowStatus(row))+`<div class="btns">${(partsRemovalRow(row)&&(!ruleIdentity(row)||partsWrongRule(row))?action('parts-removal-review','해체 품셈 선택','primary small',`data-index="${i}"`):scheduleReviewAction(row,'wiz-phase-row',i))}
   ${sameKind.length?action('wiz-phase-share',parts?'부속 종류·개수·구경을 다른 단계에 사용':'길이·구경을 다른 단계에 사용','secondary small',`data-index="${i}"`):''}
   ${remove&&parts||group.mode==='reinstall'?action('group-direct-basis','승인된 별도 직접비 검토','secondary small',`data-index="${i}"`):''}
   ${action('insulation-add','행 복제','secondary small',`data-index="${i}" data-value="copy"`)}
   ${phaseRows(it).filter(other=>other.phase_group.phase===row.phase_group.phase).length>1?action('insulation-remove','행 삭제','danger small',`data-index="${i}"`):''}
   ${scopeActions(row,i)}</div>`]);
 });
 const settings=phases.map(phase=>[false,true].map(parts=>{
  const first=members.find(row=>!row.exclusion_reason&&row.standard_mode!=='direct_quote'&&row.phase_group.phase===phase&&insulationParts(row)===parts);
  if(!first)return '';
  const peers=insulationPeers(first), index=draft.items.indexOf(first);
  const anchors=[...new Set(peers.filter(row=>ruleIdentity(row)&&!partsWrongRule(row)).map(insulationAnchor))];
  const allowed=phase==='install'?'기계설비:13-3-1:'+(parts?'parts':'pipe'):parts?PARTS_REMOVAL_KEY:'insulation';
  const rule=a?.rule_options?.find(rule=>rule.rule_key===allowed&&!rule.stale_base&&!rule.stale_excerpt);
  const missing=peers.filter(row=>!ruleIdentity(row)||partsWrongRule(row)).length;
  return `<div class="subpanel"><strong>${phase==='remove'?'해체':'설치'} · ${parts?'부속품(개)':'직관(m)'}</strong>
   <p class="hint">품셈 미연결 ${missing}행 · 공통 조건 확인 ${anchors.filter(row=>commonConfirmed(row,row.insulation_common)).length}/${anchors.length}</p>
   <div class="btns">${group.mode!=='reinstall'&&(rule||phase==='remove'&&!parts)?action('insulation-rule',phase==='remove'?(parts?'13-3-1 × 4-1-7 부속품 해체 적용':'4-1-4 직관 해체 적용'):`13-3-1 ${parts?'부속품':'관'} 승인 규칙 적용`,
    'secondary small',`data-index="${index}" data-key="${attr(allowed)}"`):''}
   ${anchors.map(row=>action('insulation-common',`공통 조건 검토 · ${insulationRulePeers(row).length}행`,'secondary small',`data-index="${draft.items.indexOf(row)}"`)).join('')}
   ${phase==='remove'&&parts&&!rule?action('parts-removal-review','13-3-1 × 4-1-7 원문 검토·등록','primary small',`data-index="${index}"`):''}
   ${phase==='remove'&&parts?action('parts-other-search','다른 품셈 검색·규칙 작성','secondary small',`data-index="${index}"`):''}
   ${phase==='install'&&!rule?action('wiz-phase-row','승인 규칙·원문 검토','secondary small',`data-index="${index}"`):''}
   ${pageButtons(phase==='remove'?(parts?[813,825,979,980]:[978]):[813])}</div></div>`;
 }).join('')).join('');
 const add=phases.map(phase=>Object.keys(INSULATION_TARGETS).map(target=>action('insulation-add',
  `${phase==='remove'?'해체':'설치'} · ${target} 추가`,'secondary',`data-phase="${phase}" data-value="${target}"`)).join('')).join('');
 return wizHeader('배관 보온 작업')+`<h1>${esc(group.title)}</h1>`+insulationSaveStatus()+
  panel('1. 적용 대상과 공통 품셈',settings)+
  panel('2. 보온 규격과 물량',(units.length?bulkSchedule('insulation',[
   ['target','보온 대상',Object.keys(INSULATION_TARGETS)],['size_mm','구경 (mm)',null,{type:'number'}],['thickness_mm','보온 두께 (mm)',null,{type:'number'}],
   ['material','4-1-4 해체 재질',INSULATION_MATERIALS],
   ['quantity','행당 물량',null,{type:'number'}],['insulation_material','보온재 사양',null,{max:160}]],phases,selected,
   choice('insulation-bulk-unit','적용 대상',[...(units.length>1?[['all','직관·부속품']]:[]),
    ...units.map(unit=>[unit,unit==='m'?'직관(m)':'부속품(개)'])],units.includes(selectedUnit)?selectedUnit:units[0])+
    '<p class="hint">적용 대상은 변경 전 행을 가리킵니다. 보온 대상 변경으로 단위가 달라지면 기존 물량을 보관하고 새 물량은 비웁니다. 행당 물량은 단위별로 적용합니다.</p>'):'')+
   table(['단계','대상','검토할 품셈','구경','보온 두께','물량','재질·사양','진행 상태'],rows,'insulation-schedule'))+
  `<div class="btns">${add}${group.mode==='remove'?action('insulation-install-phase','대응하는 설치 단계 추가','secondary'):''}${action('wiz-valve-preview','규격별 공량 확인','secondary')}${action('wiz-labor','직접노무비 확인','primary')}${action('remove-item','이 보온 작업 삭제','danger small')}</div>`;
}
const INSULATION_TARGETS={'직관':null,'Fitting':'Fitting(개당)','Hanger':'Hanger(개당)','밸브':'Valve및Flange(개당)','플랜지':'Valve및Flange(개당)'};
function insulationCounterparts(row){
 return phaseRows(row).filter(other=>other.phase_group.phase!==row.phase_group.phase&&insulationParts(other)===insulationParts(row)&&
  (!row.insulation_detail||!other.insulation_detail||other.insulation_detail===row.insulation_detail)&&!other.exclusion_reason);
}
function valveRowStatus(row,rows,specs){
 const valid=analyzedInputs.get(row)===analysisInput(row)?analysis[row.id]?.result:null;
 return exclusionStatus(row)||(valveDuplicate(row,rows)?'같은 단계에 동일 규격이 있습니다.':row.standard_mode==='direct_quote'?'별도 직접비 검토':
  valveSpecConflict(row,specs)?'연결 방식·구경·사용압력 조합 재검토':!row.answers.rule_id?'승인 품셈 연결 필요':
  !row.answers.valve_type||!row.answers.size_mm||!row.answers.pressure||!(Number.isInteger(Number(row.quantity))&&Number(row.quantity)>0)?
   '규격·행당 수량 확인 필요':valid?.resources.length?valid.resources.map(r=>`${r.name} ${r.amount} ${r.unit}`).join(' · '):
   valid?.blockers[0]||'개별 조건 또는 규격별 공량 확인 필요');
}
function valveCounts(rows){
 return ['remove','install'].filter(phase=>rows.some(row=>row.valve_group.phase===phase)).map(phase=>
  `${phase==='remove'?'철거':'설치'} ${rows.filter(row=>row.valve_group.phase===phase&&!row.exclusion_reason)
   .reduce((sum,row)=>sum+(Number(row.quantity)||0),0)}개`).join(' · ');
}
function valveTable(it,a){
 const group=it.valve_group, rows=valveRows(it), specs=a.valve_specs||[];
 const rules=(a.rule_options||[]).filter(r=>!r.stale_base&&!r.stale_excerpt&&(r.code==='13-1-3'||r.base_code==='13-1-3'));
 const phases=['remove','install'].filter(phase=>rows.some(row=>row.valve_group.phase===phase));
 const unique=(matches,key)=>[...new Set(matches.map(row=>row[key]))];
 const cell=(row,key,values,caption)=>{
  const current=String(row.answers[key]??'');
  const invalid=current&&!values.includes(current)?`<option value="${attr(current)}" selected>${esc(current)} · 재검토</option>`:'';
  return `<select data-valve-id="${attr(row.id)}" data-valve-key="${key}" aria-label="${caption}"><option value="">선택</option>${invalid}${values.map(v=>`<option value="${attr(v)}" ${current===v?'selected':''}>${esc(v==='25이하'?'25 이하':v)}</option>`).join('')}</select>`;
 };
 const body=rows.map((row,k)=>{
  const phase=row.valve_group.phase,index=draft.items.indexOf(row),match=specs.filter(spec=>spec.valve_type===row.answers.valve_type);
  const currentSize=row.answers.valve_size||unique(match,'size_mm').find(size=>size===String(row.answers.size_mm)||
   size==='25이하'&&Number(row.answers.size_mm)>0&&Number(row.answers.size_mm)<=25)||row.answers.size_mm;
  const shown={...row,answers:{...row.answers,valve_size:currentSize}};
  return tr([esc(`${k+1} · ${phase==='remove'?'취외·철거':group.mode==='reinstall'?'재취부':'설치'}`),
   cell(row,'valve_type',unique(specs,'valve_type'),'연결 방식'),
   cell(shown,'valve_size',unique(match,'size_mm'),'원문 구경')+(currentSize==='25이하'?
    `<label class="field"><span>실제 구경(mm)</span><input type="number" min="1" max="25" data-valve-id="${attr(row.id)}" data-valve-key="size_mm" value="${attr(row.answers.size_mm||'')}"></label>`:''),
   cell(row,'pressure',unique(match.filter(x=>x.size_mm===currentSize),'pressure').sort((x,y)=>parseFloat(x)-parseFloat(y)),'원문 사용압력'),
   `<input type="number" min="1" step="1" data-valve-id="${attr(row.id)}" data-valve-key="quantity" aria-label="수량" value="${attr(row.quantity)}">`,
   scheduleStatus(row,valveRowStatus(row,rows,specs))+`<div class="btns">${scheduleReviewAction(row,'wiz-valve-row',index)}
    ${group.mode==='reinstall'?action('restore-valve-pair','같은 밸브 규격 확인·복사','secondary small',`data-index="${index}"`)+action('group-direct-basis','승인된 별도 직접비 검토','secondary small',`data-index="${index}"`):''}
    ${phase==='remove'&&!/밸브|valve/i.test(row.scope_work_name||row.work_name)?action('confirm-valve-target','플랜트 밸브 범위 확인','secondary small',`data-index="${index}"`):''}
    ${action('wiz-valve-add','복제','secondary small',`data-index="${index}" data-value="copy"`)}
    ${rows.filter(r=>r.valve_group.phase===phase).length>1?action('wiz-valve-remove','행 삭제','danger small',`data-index="${index}"`):''}
    ${scopeActions(row,index)}</div>`]);
 });
 const settings=(!specs.length&&group.mode==='reinstall'?action('wiz-valve-base','13-1-3 규격표 원문 검토','secondary'):'')+phases.map(phase=>{
  const first=rows.find(row=>row.valve_group.phase===phase), options=rules.filter(rule=>rule.phases.includes(phase));
  const phaseRows=scheduleRows(rows,phase);
  const anchors=[...new Set(phaseRows.filter(row=>row.answers.rule_id&&row.standard_mode!=='direct_quote').map(valveAnchor))];
  const unlinked=phaseRows.filter(row=>!row.answers.rule_id).length;
  return `<div class="subpanel"><strong>${phase==='remove'?'철거':'설치'}</strong>
   <p class="hint">승인 품셈 미연결 ${unlinked}행 · 공통 조건 확인 ${anchors.filter(valveCommonConfirmed).length}/${anchors.length}</p>
   <div class="btns">${options.map(rule=>({rule,count:phaseRows.filter(row=>scheduleRuleNeeded(row,rule)).length}))
    .filter(({rule,count})=>count||phaseRows.some(row=>row.answers.rule_id===rule.rule_id)).map(({rule,count})=>action('wiz-valve-rule',
    (rule.removal_label||'13-1-3 설치 규칙')+(count?` · ${count}행 연결`:' · 조건 확인'),'secondary small',`data-key="${attr(rule.rule_key)}" data-value="${phase}"`)).join('')}
   ${action('wiz-valve-row','품셈·원문 검토','secondary small',`data-index="${draft.items.indexOf(first)}"`)}
   ${anchors.map(row=>action('wiz-valve-common',`공통 조건 ${valveCommonConfirmed(row)?'확인됨 · 다시 검토':'확인 필요'} · ${valvePeers(row).length}행`,'secondary small',`data-index="${draft.items.indexOf(row)}"`)).join('')}</div></div>`;
 }).join('');
 return wizHeader('밸브 규격·물량')+`<h1>${esc(group.title)}</h1>`+
  `<div class="btns">${action('wiz-valve-previous','이전 · 현재 품셈 검토','secondary')}${action('valve-title','상위 작업 표시명 수정','secondary')}</div>`+
  notice('사용압력은 규격서에서 확인하고 원문 열을 선택하세요. Class나 PSI를 환산하지 않습니다. 같은 단계의 동일 규격은 한 행으로 합쳐 입력합니다.')+
  (group.mode==='reinstall'?warn('같은 장소 취외·재취부는 동일구내 인접장소 이설과 구분합니다. 취외·재취부 전체의 근거를 별도 검토할 때까지 확정 출력을 보류합니다.'): '')+
  (a.valve_intent_pending&&!it.valve_intent_confirmed&&group.mode==='replace'?panel('밸브 단계의 실제 범위 확인',
   notice('저장된 단계의 규격과 수량을 유지합니다. 신규품을 설치하는지, 기존 밸브를 같은 장소에 다시 취부하는지 확인하세요.')+
   `<div class="btns">${action('valve-confirm-mode','철거 후 신규품 설치','secondary','data-value="replace"')}
   ${action('valve-confirm-mode','같은 밸브를 같은 장소에 재취부','secondary','data-value="reinstall"')}</div>`):'')+
  (!specs.length?notice('먼저 13-1-3 설치 원문을 검토해 승인하세요. 규격표는 승인된 원문 행과 열을 사용합니다.'):'')+
  panel('1. 승인 품셈과 공통 조건',settings)+
  panel('2. 규격과 행당 수량',(specs.length?bulkSchedule('valve',[
   ['valve_type','연결 방식',unique(specs,'valve_type')],['size_mm','구경 (mm)',null,{type:'number',min:1}],
   ['pressure','사용압력',unique(specs,'pressure').sort((x,y)=>parseFloat(x)-parseFloat(y))],
   ['quantity','행당 수량 (개)',null,{type:'number',min:1,step:1}]],phases,selected):'')+
   table(['산출 단계','연결 방식','구경(mm)','사용압력','수량(개)','규격별 검토'],body))+
  `<p class="hint" role="status" id="valve-counts">${esc(valveCounts(rows))}</p><div class="btns">${phases.map(phase=>action('wiz-valve-add',phase==='remove'?'철거 규격 추가':'설치 규격 추가','secondary',`data-index="${draft.items.indexOf(rows.find(row=>row.valve_group.phase===phase))}"`)).join('')}${action('wiz-valve-preview','규격별 공량 확인','secondary')}${action('wiz-labor','직접노무비 확인','primary')}</div>`;
}
function valveDuplicate(row,rows){
 const a=row.answers;
 if(row.exclusion_reason||!a.valve_type||!a.size_mm||!a.pressure)return false;
 const groupSize=x=>['Screwed Type','Welder-Back Screwed Type'].includes(x.valve_type)&&
  Number(x.size_mm)>0&&Number(x.size_mm)<=25?'25이하':String(Number(x.size_mm));
 return rows.some(other=>other!==row&&!other.exclusion_reason&&other.valve_group.phase===row.valve_group.phase&&
  other.answers.valve_type===a.valve_type&&groupSize(other.answers)===groupSize(a)&&other.answers.pressure===a.pressure);
}
function valveSizeMatches(spec,size){
 return spec.size_mm==='25이하'?Number(size)>0&&Number(size)<=25:Number(spec.size_mm)===Number(size);
}
function valveSpecConflict(row,specs){
 const {valve_type,size_mm,pressure}=row.answers;
 return specs.length&&valve_type&&size_mm&&!specs.some(spec=>spec.valve_type===valve_type&&
  valveSizeMatches(spec,size_mm)&&(!pressure||spec.pressure===pressure));
}
function editValveSpec(row,key,value,specs){
 const a=row.answers;
 if(key==='quantity')row.quantity=value;
 else{
  a[key]=value;
  if(key==='valve_size')a.size_mm=value==='25이하'?(Number(a.size_mm)>0&&Number(a.size_mm)<=25?a.size_mm:''):value;
  if(['valve_type','valve_size','size_mm'].includes(key)){
   const match=specs.find(spec=>spec.valve_type===a.valve_type&&valveSizeMatches(spec,a.size_mm));
   if(match)a.valve_size=match.size_mm;
   else if(key!=='valve_size'&&a.size_mm)a.valve_size=String(a.size_mm);
  }
 }
 const catalog=analysis[row.id];
 invalidateItem(draft.items.indexOf(row),false,['rule_qty','remove_qty','install_qty']);
 if(catalog&&wiz.stage==='valve-table')analysis[row.id]=catalog;
}
function beginValveGroup(it,mode){
 const group={id:id(),title:it.work_name,mode}, both=['replace','reinstall'].includes(mode);
 if(it.valve_group||it.standard_mode==='direct_quote'||both&&draft.items.length>=100)return;
 const index=draft.items.indexOf(it), first=both||mode==='remove'?'remove':'install';
 const lines=both?[it,newItem()]:[it];
 const pair=mode==='reinstall'?id():null;
 for(const [at,row] of lines.entries()){
  const phase=at?'install':first;
  row.valve_group={...group,phase};
  if(mode==='replace')row.valve_intent_confirmed='replace';
  if(pair)row.valve_pair_id=pair;
  if(both){
   row.work_name=phase==='remove'?'플랜트 밸브 기존품 철거':mode==='reinstall'?'플랜트 밸브 기존품 재취부':'플랜트 밸브 신규 설치';
   delete row.answers.work_scope;
  }
  if(!row.unit)row.unit='개';
  if(at&&mode==='reinstall')row.quantity=it.quantity;
 }
 if(both)draft.items.splice(index+1,0,lines[1]);
 const specs=Object.fromEntries(['valve_type','valve_size','size_mm','pressure'].filter(key=>it.answers[key]!=null).map(key=>[key,it.answers[key]]));
 const size=Number(specs.size_mm), catalog=analysis[it.id]?.valve_specs||[];
 if(!specs.valve_size&&size>0){
  const match=catalog.find(row=>row.valve_type===specs.valve_type&&
   (row.size_mm==='25이하'?size<=25:Number(row.size_mm)===size));
  if(match)specs.valve_size=match.size_mm;
 }
 invalidateItem(index,both);
 Object.assign(it.answers,specs);
 if(mode==='reinstall')Object.assign(lines[1].answers,specs);
 if(!both&&it.answers.rule_key)it.standard_selection=standardSelection(it);
 wizStage('valve-table');
}
function itemList(){return `<div class="item-list">${draft.items.map((it,i)=>`<button data-action="item" data-index="${i}" class="item-button ${i===selected?'active':''}">${itemSummary(it,i)}</button>`).join('')}${action('add-item','+ 품 추가','')}</div>`}
function questionField(q,path,a){
 if(q.key==='small_quantity_basis'){
  const answer=get(path.slice(0,path.lastIndexOf('.')));
  return field('이 적용 방법을 선택한 현장 근거',path,{q:true,maxlength:1000,
   value:answer.small_quantity_basis_choice===answer.small_quantity?answer.small_quantity_basis||'':'',
   hint:'도면·실측 자료와 같은 작업의 범위, 단일 규격 또는 예외에 해당하는 이유를 5~1,000자로 적으세요.'});
 }
 if(a){
  const label=questionLabel(q,a),helpId=`help-${path}`;
  const help=action('wiz-unsure','잘 모르겠어요','secondary small',`data-help="${attr(helpId)}"`)+questionHelp(q,a,helpId);
  const options=q.kind==='select'?q.options?.map(value=>[value,questionOption(q,a,value)]):q.options;
  if(q.kind==='multi')return questionField({...q,label},path)+help;
  return field(label,path,{value:q.value,options:options||undefined,json:q.kind==='select',q:true,type:q.kind==='number'?'number':'text'})+help;
 }
 if(q.kind==='multi')return specialPicker(path,q.label,q.options);
 return field(q.label,path,{value:q.value,options:q.options||undefined,json:q.kind==='select',q:true,type:q.kind==='number'?'number':'text',placeholder:q.kind==='number'?'수치 입력':'확인 필요 시 비워두세요'});
}
// TASK-004B: common-part general surcharges, per item and per install/removal phase (1-4-2: basic × (1 + Σ)).
const GC=[['security','통제보안지역 (1-4-3, 20%)'],['height','고소작업 (1-4-5)'],['time','작업시간 제한 (1-4-6)'],['special','중요기기 특수작업 (1-4-7, 5~10%)'],['environment','기타 작업환경 (1-4-7)']],GCENV=['협소','작업간섭','동시작업','소음·진동','위험'];
const GCIMPACT=['작업자 이동 제한','자재 운반 제한','공구 사용 제한','동시 작업 간섭','기타'];
const GCIMPACT_QUESTION='추가 설명(별도 할증 없음)';
const gcImpacts=value=>Array.isArray(value)?value:typeof value==='string'&&value?[value]:[];
const gcNeedsComposite=e=>e.conditions?.length>1||gcImpacts(e.impact).length>1;
function gcImpactPicker(e,ep,guided=false){
 const impacts=gcImpacts(e.impact);
 const detail=field(impacts.includes('기타')?'공통 현장 설명 (기타 영향 포함)':'공통 현장 설명 (선택)',ep+'.reason',{q:true,maxlength:1000,wide:true});
 return `<div class="field"><span>${GCIMPACT_QUESTION}</span><small>선택한 작업환경이 실제 작업에 미치는 영향을 기록합니다. 아래 항목을 선택해도 할증률이 추가되지는 않습니다. 복수 선택이 가능합니다.</small><div class="checks" role="group" aria-label="${GCIMPACT_QUESTION}">${GCIMPACT.map(value=>check(value,ep+'.impact',{kind:'gcimpact',value,checked:impacts.includes(value),question:true})).join('')}</div></div>`+
  (impacts.includes('기타')?detail:guided?`<details data-keep="${attr(ep+'-basis')}" ${openSections.has(ep+'-basis')?'open':''}><summary>공통 현장 설명 및 특이사항</summary>${detail}</details>`:'');
}
const GCEXTENT=[['whole','이 작업단계의 전체 물량'],['part_adjusted','일부 영향 · 이 작업단계 전체에 사용할 조정률 검토'],['part_separate','일부 영향 · 해당 구간 물량을 별도 품으로 분리']];
const gcBlank=(facts=[])=>({confirmed:false,reviewer:draft.general_reviewer||'',independent:false,entries:siteEntries(facts)});
const gcGuidedBlank=()=>({confirmed:false,others_none:false,independent:false,entries:[]});
const SITE_FACTS=[
 ['height','고소작업','이미 설치된 비계나 고소작업차에서 작업'],
 ['security','출입통제','출입 허가나 작업 통제 때문에 작업시간이 줄어듦'],
 ['time','설비 사용 중단','휴전·단수 등 설비 사용 제한 중에만 작업 가능'],
 ['special','중요기기 작업','중요기기를 다루거나 특수 공법에 별도 기술·안전관리 필요'],
 ...GCENV.map(x=>['environment',x==='협소'?'협소작업':x,({협소:'좁은 공간에서 작업',작업간섭:'다른 작업이 이 작업을 방해함',동시작업:'다른 작업과 동시에 진행',위험:'작업장 위험으로 작업에 제약'})[x]||x]),
 ['','출입·작업시간 통제','기존 답변 · 출입·작업시간 통제'],
 ['','야간작업','야간에 작업'],['','중량물 취급','무거운 부재나 장비를 취급']
];
function siteEntries(facts){
 const entries=new Map();
 for(const [kind,key] of SITE_FACTS){
  if(!kind||!facts.includes(key))continue;
  if(!entries.has(kind))entries.set(kind,{kind,applies:'yes',reason:'',...(kind==='environment'?{structured:true,conditions:[],condition_reviews:{}}:{})});
  if(kind==='environment')entries.get(kind).conditions.push(key==='협소작업'?'협소':key);
 }
 return [...entries.values()];
}
const selectedSiteFacts=it=>(it.answers.special||[]).filter(f=>!['해당 없음','확인 필요'].includes(f));
const environmentFacts=facts=>siteEntries(facts).find(e=>e.kind==='environment')?.conditions||[];
function siteFactPicker(facts,scope,path){
 const chosen=scope.site_facts;
 const options=[...new Set([...facts,...(chosen||[])])];
 return `<div class="checks">${options.map(f=>check(SITE_FACTS.find(([,key])=>key===f)?.[2]||f,path,{kind:'site-fact',value:f,checked:chosen?.includes(f),question:true})).join('')}${check('이 단계에는 선택한 현장조건이 없습니다',path,{kind:'site-empty',checked:Array.isArray(chosen)&&!chosen.length,question:true})}</div>`;
}
function environmentPicker(e,ep,expected){
 const options=[...new Set([...expected,...(e.conditions||[]),...(e.excluded_conditions||[])])];
 const picks=(key,label)=>`<div class="field"><span>${label}</span><div class="checks">${options.map(o=>check(o,ep+'.'+key,{kind:'gcenv',value:o,checked:e[key]?.includes(o),question:true})).join('')}</div></div>`;
 return picks('conditions',e.applies==='no'?'미적용한 실제 환경':'적용을 검토하는 실제 환경')+(e.applies==='yes'&&options.length>1||e.excluded_conditions?.length?picks('excluded_conditions','별도로 미적용한 실제 환경'):'')+
  (e.excluded_conditions?.length?field('별도로 미적용한 환경의 판단 근거',ep+'.exclusion_reason',{q:true,maxlength:1000,wide:true}):'');
}
const environmentDecisions=[['apply','적용 검토'],['exclude','미적용'],['separate','별도 검토 · 보류']];
const environmentOverlap=[['combined','다른 할증과 같은 이유가 겹침'],['independent','서로 다른 이유로 작업이 어려움'],['included','기본 공량에 이미 반영됨'],['none','추가 할증 불필요']];
const environmentReasons={
 '협소':['작업 공간 부족','주변 구조물로 인한 이동 제한','공구 사용 공간 부족'],
 '작업간섭':['주변 작업이 이 작업의 진행을 방해함'],
 '동시작업':['동시에 진행하는 작업으로 작업 위치 또는 동선이 제한됨'],
 '소음·진동':['소음으로 인한 의사소통 제한','진동으로 인한 작업 수행 제약']
};
function environmentBasis(e,ep,p,condition,review,guided){
 const direct=field(review.decision==='exclude'?'할증을 적용하지 않는 이유':'할증을 적용하는 이유',p+'.basis',{q:true,maxlength:1000});
 if(!guided||review.decision!=='apply')return direct;
 if(condition==='위험')return `<div class="wide">${direct}<p class="hint">별도 위험요인과 작업 제약을 구체적으로 적으세요. 비계 작업 자체의 일반적인 위험은 별도 할증의 근거로 사용하지 않습니다.</p></div>`;
 const choices=environmentReasons[condition]||[];
 const reasons=choices.map(reason=>action('gc-use-answer',reason,'secondary small',`data-path="${attr(p+'.basis')}" data-value="${attr(reason)}" aria-pressed="${review.basis===reason}"`)).join('');
 const common=e.conditions?.length>1?action('gc-use-answer','공통 현장 설명을 이 환경에 사용','secondary small',`data-path="${attr(p+'.basis')}" data-source="${attr(ep+'.reason')}"`):'';
 return `<div class="wide field"><span>현장에서 확인한 사유</span>
  <div class="btns">${reasons}${common}</div>
  <small>사유를 선택하면 이 환경에 기록됩니다. 적용 여부와 비율은 원문과 대조해 확인하세요.</small>
  ${review.basis?`<p class="hint">기록된 사유 · ${esc(review.basis)}</p>`:''}
  <details data-keep="${attr(p+'-basis')}" ${openSections.has(p+'-basis')||review.basis&&!choices.includes(review.basis)&&review.basis!==e.reason?'open':''}>
   <summary>기타 · 사유 직접 입력 또는 보충</summary>${direct}
  </details></div>`;
}
function environmentReviews(e,ep,{single=false,wholeScope="",guided=false}={}){
 if(!e.condition_reviews)return action('condition-review-start','조건별 검토 기록 추가','secondary small',`data-path="${attr(ep)}"`);
 const conditions=[...new Set([...(e.conditions||[]),...(e.excluded_conditions||[])])];
 return conditions.map(condition=>{
  const p=ep+'.condition_reviews.'+condition,review=e.condition_reviews[condition]||{};
  const scope=field('할증을 적용할 작업 범위',p+'.scope',{q:true,maxlength:1000,hint:'영향받는 작업, 물량 및 단위를 기록하세요.'});
  const overlap=single?[
   ['independent','아니오 · 기본 공량에 별도 반영되지 않음'],...environmentOverlap.filter(([k])=>k==='included'||k==='none'||k===review.overlap)
  ].filter(([k],i,options)=>options.findIndex(([key])=>key===k)===i):environmentOverlap;
  const useWhole=wholeScope&&review.scope!==wholeScope?action('gc-use-answer','이 단계 전체 물량 사용','secondary small',`data-path="${attr(p+'.scope')}" data-value="${attr(wholeScope)}"`):'';
  return `<fieldset><legend>${esc(condition==='협소'?'협소작업':condition)}</legend><div class="grid">${field('이 환경의 할증 판단',p+'.decision',{options:environmentDecisions,q:true})}
  ${review.decision==='apply'?field('검토할 할증률 (%)',p+'.percent',{type:'number',q:true}):''}
  ${environmentBasis(e,ep,p,condition,review,guided)}
  ${field(single?'기본 공량에 이미 반영됐나요?':'같은 이유가 겹치거나 기본 공량에 포함되나요?',p+'.overlap',{options:overlap,q:true})}
  ${review.overlap==='combined'?'<p class="wide hint">같은 이유가 겹치면 단순 합계를 적용하지 않습니다. 이 환경에 적용할 비율 하나를 정하고 근거를 적으세요.</p>':''}
  ${review.overlap==='included'&&review.decision==='apply'?'<p class="wide warning">기본 공량에 포함된 환경은 미적용으로 바꾸고 적용하지 않는 이유를 적으세요. 여러 환경을 검토한다면 해당 환경을 미적용 목록에 넣으세요.</p>':''}
  ${wholeScope?`<div class="wide"><p class="hint">확인할 범위 · ${esc(review.scope||wholeScope)}</p>${useWhole}${review.scope&&review.scope!==wholeScope?scope:''}</div>`:scope}</div></fieldset>`;
 }).join('');
}
function environmentReviewTotal(e){
 const applied=(e.conditions||[]).map(name=>e.condition_reviews?.[name]).filter(review=>review?.decision==='apply');
 const entered=applied.map(review=>Number(review.percent)).filter(rate=>Number.isFinite(rate)&&rate>0);
 return entered.length?`${fmt(entered.reduce((sum,rate)=>sum+rate,0))}%${entered.length<applied.length?' (미입력 제외)':''}`:'미입력';
}
function environmentTimeLoss(e,ep,compare=true){
 return e.condition_reviews&&e.mode==='composite'?field(compare?'출입통제나 설비 중단과 같은 이유로 작업시간이 줄었나요?':'작업할 수 있는 시간이 실제로 줄었나요?',ep+'.time_loss',{options:[[true,'예 · 작업 가능시간이 줄어듦'],[false,'아니오 · 작업능력 저하에 별도 근거가 있음']],json:true,q:true}):'';
}
function surchargeRateBasis(e,ep){
 const reviews=Object.entries(e.condition_reviews||{}).filter(([name,r])=>
  e.conditions?.includes(name)&&r.decision==='apply'&&Number(r.percent)>0);
 const independent=reviews.length>1&&reviews.length===e.conditions?.length&&reviews.every(([,r])=>r.overlap==='independent'&&typeof r.scope==='string'&&r.scope.trim().length>0&&r.scope.length<=1000)&&new Set(reviews.map(([,r])=>r.scope.trim())).size===1;
 const total=reviews.reduce((sum,[,r])=>sum+Number(r.percent),0);
 const different=Number(e.percent)>0&&(independent?Math.abs(total-Number(e.percent))>1e-9:(reviews.length>1||reviews.some(([,r])=>Number(r.percent)!==Number(e.percent))));
 if(e.mode!=='composite'||!Number(e.percent))return '';
 return (different?notice(`환경별 검토율 ${reviews.map(([name,r])=>name+' '+r.percent+'%').join(' · ')} / 최종 환경 할증률 ${e.percent}%`)+
  field('합계와 최종 할증률의 차이 또는 중복 영향 검토 이유',ep+'.rate_difference_reason',{q:true,maxlength:1000}):'')+
  (e.adjustment_reason||e.partial_basis||different?check(`조정 근거와 검토율 차이 설명이 현재 적용률 ${e.percent}%에 맞습니다.`,ep+'.rate_basis_confirmed',
   {question:true,checked:e.rate_basis_confirmed===true&&Number(e.rate_basis_percent)===Number(e.percent)}):'');
}
function siteEntryPicker(scoped,c,path){
 const required=siteEntries(scoped).map(e=>e.kind);
 if(scoped.includes('출입·작업시간 통제'))required.push('time','security');
 const choices=GC.filter(([kind])=>required.includes(kind)||c.entries.some(e=>e.kind===kind));
 if(!choices.some(([kind])=>!required.includes(kind)||!c.entries.some(e=>e.kind===kind)))return '';
 return `<div class="checks">${choices.map(([kind,name])=>check(name,path+'.entries',{kind:'guided-kind',value:kind,checked:c.entries.some(e=>e.kind===kind),question:true})).join('')}</div>`;
}
const phaseLabel=ph=>({install:'설치',remove:'해체',install_remove:'설치·해체'})[ph]||ph;
function generalFields(e,ep){
 const flag=(key,label)=>[key,label,check(label,ep+'.'+key,{question:true})];
 const value=(key,label,opts)=>[key,label,field(label,ep+'.'+key,{q:true,...opts})];
 const hours=value('hours','실제로 몇 시간 작업할 수 있나요? (시간)',{type:'number',hint:'준비·대기를 뺀 시간. 지원 범위는 0시간 초과 6시간 이하입니다.'});
 const wait=flag('excludes_preparation_wait','입력한 시간은 준비와 대기를 제외한 실제 작업 가능시간인가요?');
 if(e.kind==='security')return [flag('actual_restriction','출입이나 작업 통제 때문에 실제 작업할 수 있는 시간이 줄어드나요?')];
 if(e.kind==='height')return [value('method','어디에 서서 작업하나요?',{options:[['scaffold','이미 설치된 비계 위'],['lift','고소작업차에 탑승']]}),
  value('height_m','작업자가 서서 일을 하는 위치의 높이는 몇 m인가요?',{type:'number'}),
  flag('working_position_confirmed','선택한 작업 위치와 그 위치의 실제 높이를 확인했나요?')];
 if(e.kind==='time')return [flag('qualifying_restriction','설비 운전 중단이나 사용 제한 때문에 실제 작업할 수 있는 시간이 줄어드나요?'),hours,wait];
 if(e.kind==='special')return [flag('important_equipment','중요기기를 다루거나 특별한 공법으로 작업해 특수 기술과 안전관리가 필요한가요?'),
  value('percent','감독자가 근거를 검토한 적용률은 얼마인가요? (%)',{type:'number'})];
 return e.mode==='time'?[hours,wait]:[];
}
function gcEntry(e,ep,expected,single=false,compare=true){if(e.applies!=='yes')return '';const n=(l,k,h)=>field(l,ep+'.'+k,{type:'number',q:true,hint:h}),c=(l,k)=>check(l,ep+'.'+k,{question:true});
 if(e.kind!=='environment')return generalFields(e,ep).map(([, ,html])=>html).join('');
 const sel=Array.isArray(e.conditions)?e.conditions:[];
 const ids=environmentPicker(e,ep,expected);
 const mode=field('할증률 결정 방식',ep+'.mode',{options:[['composite','작업능력 저하를 종합 판단'],['time','실제 시공 가능시간으로 1-4-6 표 참조']],q:true});
 if(e.structured){
  const choose=(label,key,options)=>field(label,ep+'.'+key,{options,q:true});
  const rate=e.mode==='composite'?n('감독자가 검토한 적용률 (%)','percent','기본값 없음. 1-4-7 표 50% 이내'):'';
  const adjustment=e.mode==='composite'&&e.extent==='part_adjusted'?
   choose('조정률 검토 근거','partial_basis',[['reviewed_stage_rate','영향 구간을 반영한 단계 전체 조정률을 확인함']]):
   e.mode==='composite'&&e.extent==='whole'?field('50% 미만 조정 사유 (해당 시)',ep+'.adjustment_reason',{q:true,hint:'예: 원문 조건과 다른 실제 생산성의 차이 및 발주기관·계약 당사자의 판단 근거',maxlength:1000}):'';
  const reason=field('판단 근거 보충 (선택)',ep+'.reason',{q:true,maxlength:1000,wide:true,hint:'예: 자재 통로와 작업 위치가 겹쳐 운반이 제한됨'});
  const separate=e.extent==='part_separate';
  return ids+environmentReviews(e,ep,{single})+gcImpactPicker(e,ep)+`<div class="grid">${field('작업능력 저하가 있나요?',ep+'.reduced_ability',{options:[[true,'있음'],[false,'없음']],json:true,q:true})}${choose('영향받는 물량','extent',GCEXTENT)}${separate?'':mode+rate+adjustment+environmentTimeLoss(e,ep,compare)+(e.mode==='time'?n('준비·대기를 뺀 작업가능시간','hours'):'')}</div>
   ${separate?warn('해당 작업을 영향 구간과 나머지로 나누고 영향 구간에서만 검토하세요.'):''}
   ${!separate&&e.mode==='time'?c('준비·대기를 제외한 실제 시공 위치 점유 가능시간을 입력했습니다.','excludes_preparation_wait'):''}
   ${!separate?surchargeRateBasis(e,ep):''}
   ${!separate&&e.mode==='composite'&&gcNeedsComposite(e)?c('복수 작업환경 또는 실제 영향을 종합 검토했습니다.','composite_reviewed'):''}
   ${gcImpacts(e.impact).includes('기타')?'':`<details data-keep="${attr(ep+'-basis')}" ${openSections.has(ep+'-basis')?'open':''}><summary>판단 근거 보충</summary>${reason}</details>`}
   <p class="hint" data-gc-basis="${attr(ep)}">${esc(gcBasis(e))}</p>`;
 }
 return ids+`<div class="grid">${mode}${e.mode==='time'?n('실질 작업가능시간(시간)','hours'):e.mode==='composite'?n('적용 할증률(%)','percent','기본값 없음')+field('적용 범위 (영향받는 작업)',ep+'.scope',{q:true,maxlength:1000})+field('50% 미만 조정 사유',ep+'.adjustment_reason',{q:true,maxlength:1000}):''}</div><div class="checks">${c('작업능력 저하 발생 ([주]①)','reduced_ability')}${e.mode==='time'?c('준비·대기 시간 제외','excludes_preparation_wait'):e.mode==='composite'?c(sel.length>1?'복수 조건을 각각 가산하지 않고 종합 검토함':'실제 작업능력 저하를 반영해 적용률을 검토했습니다.','composite_reviewed'):''}</div>`+surchargeRateBasis(e,ep);
}
function gcBasis(e){
 return ['판단 근거',...(e.conditions||[]),...gcImpacts(e.impact),GCEXTENT.find(([x])=>x===e.extent)?.[1],e.reason].filter(Boolean).join(' · ');
}
function gcSummary(c,phase,a){
 const r=a.result,rates=r.general_rate_review?.[phase]||[],issues=r.general_issues||[];
 const method={security:'출입통제 기준',height:'작업 위치와 높이 표',time:'실제 점유 가능시간 표',special:'감독자가 원문 범위에서 결정',environment:'환경 영향 종합 검토'};
 return list(c.entries.map((e,index)=>{
  if(e.applies==='no'&&!e.reason)return '';
  const rate=rates.find(x=>x.index===index);
  const pending=issues.filter(x=>x.phase===phase&&x.index===index).map(x=>x.message);
  const facts=[...(e.conditions||[]),...gcImpacts(e.impact),e.method==='scaffold'?'기설치 비계 위':e.method==='lift'?'고소작업차':null,
   e.height_m!==undefined?e.height_m+'m':null,e.hours!==undefined?e.hours+'시간':null].filter(Boolean).join(' · ');
  return [GC.find(([kind])=>kind===e.kind)?.[1],facts,e.excluded_conditions?.length?`미적용 환경: ${e.excluded_conditions.join(' / ')} · ${e.exclusion_reason||'판단 근거 미확정'}`:'',e.scope||GCEXTENT.find(([k])=>k===e.extent)?.[1]||'표시된 작업 단계',
   e.mode==='time'?'실제 점유 가능시간 표':method[e.kind],e.reason,e.adjustment_reason,rate?.source,
   ...Object.entries(e.condition_reviews||{}).map(([k,v])=>`${k}: ${environmentDecisions.find(([id])=>id===v.decision)?.[1]||'미확인'} ${v.percent?`검토율 ${v.percent}%`:''} ${v.scope||''} ${v.basis||''}`),
   rate?(e.applies==='no'?'미적용 판단 · 0%':`단계 검토 적용률 ${rate.percent}%`):'미확정',...pending].filter(Boolean).join(' · ');
 }).filter(Boolean));
}
function guidedEnvironment(it,a,e,ep,label,single,compare){
 const opts={q:true,maxlength:1000},choose=(title,key,options)=>field(title,ep+'.'+key,{options,q:true});
 const number=(title,key)=>field(title,ep+'.'+key,{type:'number',q:true});
 const flag=(title,key)=>check(title,ep+'.'+key,{question:true});
 const scopeText=e.extent==='whole'&&a.quantity&&a.unit&&it.quantity_mode==='direct'?`${it.work_name} · ${label} 전체 ${a.quantity} ${a.unit}`:'';
 const phaseScope=scopeText.length<=1000?scopeText:'';
 const reviews=environmentReviews(e,ep,{single,wholeScope:phaseScope,guided:true});
 if(e.applies!=='yes')return reviews;
 const amount=choose('할증을 적용할 작업 범위','extent',GCEXTENT);
 const mode=choose('할증률을 어떻게 정하나요?','mode',[['composite','작업이 얼마나 어려워졌는지 검토'],['time','실제 작업 가능시간을 원문 표와 대조']]);
 const missingWhole=(e.conditions||[]).filter(name=>e.condition_reviews?.[name]?.decision==='apply'&&!e.condition_reviews[name].scope);
 const useWhole=phaseScope&&missingWhole.length>1?action('gc-use-answer','범위가 비어 있는 적용 환경에 이 단계 전체 물량 사용','secondary small',
  `data-path="${attr(ep)}" data-whole-scope="${attr(phaseScope)}"`):'';
 const candidate=e.conditions?.length===1?e.condition_reviews?.[e.conditions[0]]?.percent:'';
 const useRate=Number(candidate)>0&&String(candidate)!==String(e.percent??'')?action('gc-use-answer',`검토율 ${candidate}% 사용`,'secondary small',`data-path="${attr(ep+'.percent')}" data-value="${attr(candidate)}"`):'';
 const adjustment=e.extent==='part_adjusted'?choose('일부 물량의 영향을 반영했나요?','partial_basis',[['reviewed_stage_rate','일부 영향까지 고려해 단계 전체 할증률을 검토함']]):
  e.extent==='whole'&&(String(e.percent??'').trim()||e.adjustment_reason)?field('원문 기준보다 낮게 정한 이유',ep+'.adjustment_reason',{...opts,hint:'원문 기준과 다른 비율을 정했다면 그 이유를 적으세요.'}):'';
 const rate=e.mode==='composite'?`<div class="question"><div class="grid">${number('최종 환경 할증률 (%)','percent')}${environmentTimeLoss(e,ep,compare)}${adjustment}</div>${useRate}${surchargeRateBasis(e,ep)}</div>`:'';
 return `<div class="grid">${field('이 환경 때문에 작업이 어려워졌나요?',ep+'.reduced_ability',{options:[[true,'예'],[false,'아니오']],json:true,q:true})}${amount}</div>`+
  (e.reduced_ability===false?warn('작업이 어려워지지 않았다면 미적용으로 판단하고 이유를 기록하세요.'):'')+
  (e.extent==='part_separate'?warn('영향 구간을 별도 품으로 나누고 그 구간에서 할증을 검토하세요.'):'')+reviews+
  useWhole+`<p class="notice">조건별 검토율 단순 합계 <strong aria-live="polite" data-gc-total="${attr(ep)}">${esc(environmentReviewTotal(e))}</strong> · 참고값입니다. 적용률은 원문과 중복 여부를 확인해 따로 정하세요.</p>`+
  gcImpactPicker(e,ep,true)+
  (e.reduced_ability===false||e.extent==='part_separate'?'':`<div class="grid">${mode}</div>`+rate+
   (e.mode==='time'?`<div class="grid">${generalFields(e,ep).map(([, ,html])=>html).join('')}</div>`:'')+
   (e.mode==='composite'&&gcNeedsComposite(e)?flag('선택한 환경과 영향을 함께 검토해 이 비율을 정했습니다.','composite_reviewed'):''));
}
function surchargeRates(a,phase,c,fresh){
 const result=a.result,confirmed=fresh?result.general_conditions?.phases?.[phase]:null;
 const sources=fresh?result.general_rate_review?.[phase]||[]:[];
 const rows=c.entries.flatMap((e,index)=>{
  const computed=sources.find(x=>x.index===index)?.percent;
  if(e.applies==='no')return [[e.kind==='environment'?(e.conditions||[]).map(x=>x==='협소'?'협소작업':x).join('·'):GC.find(([k])=>k===e.kind)?.[1],computed===undefined?'미확정':'미적용',null]];
  const reviews=Object.entries(e.condition_reviews||{}).filter(([name,review])=>e.conditions?.includes(name)&&review.decision==='apply');
  if(reviews.length)return reviews.map(([name,review])=>[
   name==='협소'?'협소작업':name,Number(review.percent)>0?review.percent+'%':'미확정',Number(review.percent)>0?review.percent:null
  ]);
  const label=e.kind==='environment'?(e.conditions||[]).join('·')||'기타 작업환경':GC.find(([k])=>k===e.kind)?.[1];
  return [[label,computed===undefined?'미확정':computed+'%',computed]];
 });
 const knownRate=rate=>rate!=null&&rate!==''&&Number.isFinite(Number(rate));
 const sum=rows.some(([, ,rate])=>knownRate(rate))&&rows.every(([,shown,rate])=>shown==='미적용'||knownRate(rate))?
  fmt(rows.reduce((total,[, ,rate])=>total+Number(rate||0),0))+'%':confirmed?.percent==='0'?'0%':'미확정';
 const labor=confirmed?result.resources.filter(x=>x.phase===phase&&x.kind==='labor'):[];
 return `<div class="subpanel" data-gc-values data-phase="${attr(phase)}"><h4>${esc(phaseLabel(phase))} 할증률과 공량</h4>
  ${rows.length?list(rows.map(([label,shown])=>`${label} · 검토율 ${shown}`)):''}
  <p>단순 합계 <b>${esc(sum)}</b> <small>· 비교용</small></p>
  <p>감독자가 확정한 최종 할증률 <strong data-gc-confirmed>${confirmed?esc(confirmed.percent)+'%':'미확정'}</strong></p>
  ${labor.length?`<div data-gc-amounts>${table(['직종','기본 공량','할증 적용 후 공량'],labor.map(x=>tr([x.name,`${fmt(x.before_general_amount??x.amount)} ${x.unit}`,
   `${fmt(x.before_general_amount??x.amount)} × ${(1+Number(confirmed.percent)/100).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:12})} = ${fmt(x.amount)} ${x.unit}`].map(esc))))}</div>`:''}</div>`;
}
function surchargeHelp(a,entries,key){
 const sources=new Set(['basis','overlap']);
 for(const e of entries){
  sources.add(e.kind);
  if(e.mode==='time')sources.add('time');
 }
 const docs=a.general_sources||{};
 return evidenceHelp([...sources].map(name=>docs[name]).filter(Boolean),
  '기본 공량의 보정, 적용 조건, 작업 범위와 원문 상한을 대조하세요. 고소작업은 작업 위치와 높이에 따라 원문 표에서 할증률을 확인합니다.')
  .replace('<details ',`<details data-keep="${attr(key)}" ${openSections.has(key)?'open':''} `);
}
function guidedConditions(it,i,a){
 const g=it.answers.general_guided,p=`items.${i}.answers.general_guided`,facts=selectedSiteFacts(it);
 const fresh=analyzedInputs.get(it)===analysisInput(it),guidance=fresh?generalIssues(it,i,a.result.general_issues):[];
 const attempted=wiz.gcAttempt.has(it);
 const flag=(label,path)=>check(label,path,{question:true});
 const mode=a.phases.length===2?field('설치와 해체의 작업환경과 적용 범위가 같나요?',p+'.mode',{options:[['shared','같음'],['separate','다름'],['unknown','확인 필요']],q:true}):'';
 const scopes=g.mode==='shared'?[[p+'.shared','설치·해체 공통',g.shared,a.phases]]:
  g.mode==='separate'?a.phases.map(ph=>[p+'.phases.'+ph,phaseLabel(ph),g.phases[ph]||gcGuidedBlank(),[ph]]):[];
 const body=scopes.map(([path,label,c,phases])=>{
  const separate=g.mode==='separate'&&a.phases.length>1;
  const scoped=separate?c.site_facts||[]:facts;
  const applies=c.entries.filter(e=>e.applies==='yes');
  const multiple=applies.length>1;
  const cards=c.entries.map((e,k)=>{
   const ep=`${path}.entries.${k}`,expected=environmentFacts(scoped);
   const title=e.kind==='environment'&&expected.length?expected.map(x=>x==='협소'?'협소작업':x).join('·'):GC.find(([key])=>key===e.kind)?.[1]||label;
   const actual=[...(e.conditions||[]),...(e.excluded_conditions||[])];
   const compare=applies.some(x=>['security','time'].includes(x.kind));
   const choose=field('이 작업에 할증을 적용할까요?',ep+'.applies',{options:[['yes','적용 검토'],['no','현장 조건은 있으나 기준상 미적용'],['unknown','확인 필요']],q:true});
   const existing=e.kind==='environment'&&(expected.length>1||actual.length!==expected.length||actual.some(x=>!expected.includes(x))||new Set(actual).size!==actual.length);
   const singleDecision=e.kind==='environment'&&e.structured&&e.condition_reviews&&!existing&&actual.length===1&&!e.excluded_conditions?.length;
   const reason=e.applies==='unknown'?'':field(e.applies==='no'?'할증을 적용하지 않는 이유':'할증을 적용하는 이유',ep+'.reason',{q:true,maxlength:1000});
   const input=e.kind==='environment'&&e.structured?guidedEnvironment(it,a,e,ep,label,!multiple&&actual.length<=1,compare):
    e.applies==='yes'?`<div class="grid">${e.kind==='environment'?gcEntry(e,ep,expected):generalFields(e,ep).map(([, ,html])=>html).join('')}${reason}</div>`:reason;
   return `<section class="question"><h4>${esc(title)}</h4>${singleDecision?'':`<div class="grid">${choose}</div>`}${existing?environmentPicker(e,ep,expected):''}${['yes','no'].includes(e.applies)?input:singleDecision?environmentReviews(e,ep,{single:!multiple,guided:true}):''}${e.kind==='environment'&&e.structured&&e.applies==='no'?reason:''}</section>`;
  }).join('');
  return `<section class="spaced" data-gc-scope><h3>${esc(label)}</h3>
   ${separate&&facts.length?siteFactPicker(facts,c,path+'.site_facts'):''}${siteEntryPicker(scoped,c,path)}${cards}
   ${multiple?'<p class="hint">예: 협소한 통로로 자재 운반이 어렵고, 높은 작업 위치에서 자세도 불편하다면 이유가 다릅니다. 같은 작업시간 손실을 두 조건에 기록했다면 한 번만 적용하세요.</p>':''}
   <div class="checks">${flag('선택한 작업환경 외에 해당 사항이 없습니다.',path+'.others_none')}
   ${multiple?flag('각 할증의 이유가 다르며, 같은 영향을 두 번 적용하지 않았습니다.',path+'.independent'):''}
   ${g.source_review?flag('품셈 원문과 대조했고, 기본 공량에 이미 반영된 할증을 다시 적용하지 않았습니다.',path+'.source_confirmed'):''}
   ${flag(g.source_review?'위 적용 이유와 할증률을 최종 확인했습니다.':'원문, 적용 범위 및 기본 공량에 이미 반영된 할증을 확인했습니다.',path+'.confirmed')}</div>
   ${phases.map(ph=>surchargeRates(a,ph,c,fresh)).join('')}</section>`;
 }).join('');
 const reviewerInput=field('검토 감독자 이름',p+'.reviewer',{q:true,maxlength:100,hint:'공사 기본정보에 입력한 이름은 다음 품에서도 사용합니다.'});
 const reviewer=g.reviewer?`<details data-keep="${attr(p+'-reviewer')}" ${openSections.has(p+'-reviewer')?'open':''}>
  <summary>검토 감독자 · ${esc(g.reviewer)}</summary>${reviewerInput}</details>`:reviewerInput;
 const shared=g.mode==='shared'?(g.compact?flag('같은 조건과 적용 범위를 설치와 해체에 적용합니다.',p+'.checks.both'):
  a.phases.map(ph=>flag(`이 조건이 ${phaseLabel(ph)}에 적용됨을 확인했습니다.`,p+'.checks.'+ph)).join('')):'';
 const help=surchargeHelp(a,scopes.flatMap(([, ,c])=>c.entries),p+'-sources');
 const issues=guidance.length?`<details class="warning" ${attempted?'open':''}><summary>확인할 항목 ${guidance.length}개</summary><ul>${guidance.map(x=>`<li>${esc(x.message)} ${inputJump(x.path)}</li>`).join('')}</ul></details>`:'';
 return `<div class="subpanel" id="guided-conditions"><div class="row"><h3>할증 설정 및 검토</h3>${action('gc-stop','할증 검토 취소','secondary small',`data-index="${i}"`)}</div>${mode}${help}${body}
  ${scopes.length?reviewer+`<div class="checks">${shared}</div>`:''}${issues}
  <div class="btns spaced">${action('gc-step','할증 확인 및 공량 계산','primary','data-value="apply"')}</div></div>`;
}
function generalIssues(it,i,issues){
 const guide=it?.answers.general_guided,p=`items.${i}.answers.`;
 const unique=new Map();
 for(const issue of issues||[]){
  const {phase,index,field,message}=issue;
  const group=guide?.mode==='shared'?'설치·해체 공통':phase?phaseLabel(phase):'';
  const base=guide?(guide.mode==='shared'?'general_guided.shared':`general_guided.phases.${phase}`):`general_conditions.${phase}`;
  let path=phase?p+base+(index==null?'':`.entries.${index}`)+'.'+field:guide?p+'general_guided.mode':'';
  if(guide&&field==='reviewer')path=p+'general_guided.reviewer';
  if(guide&&field==='scope_confirmed')path=p+'general_guided.checks.'+(guide.compact?'both':phase);
  if(guide&&field==='applies'&&index!=null){
   const scope=guide.mode==='shared'?guide.shared:guide.phases[phase];
   const entry=scope?.entries[index];
   if(entry?.structured&&entry.condition_reviews&&entry.conditions?.length===1&&!entry.excluded_conditions?.length)
    path=path.replace(/\.applies$/,'.condition_reviews.'+entry.conditions[0]+'.decision');
  }
  if(field==='special')path=p+'special';
  unique.set(path+'|'+message,{path,message,label:group?group+' · '+message:message});
 }
 return [...unique.values()];
}
function inputJump(path){
 return path?action('focus-answer','입력란으로 이동','secondary small',`data-focus-path="${attr(path)}"`):'';
}
function generalSection(it,i,a){const g=it.answers.general_conditions,gp=`items.${i}.answers.general_conditions`,others=draft.items.map((x,k)=>[x,k]).filter(([x,k])=>k!==i&&x.answers?.general_conditions);
 if(!a.phases?.length)return '';
 if(it.answers.general_guided)return guidedConditions(it,i,a);
 const copy=others.length?`<div class="btns"><span class="hint">공통 조건 재사용 (복사 후 이 품에서 다시 확인):</span>${others.map(([x,k])=>action('gc-copy',`품 ${k+1}에서 복사`,'secondary small',`data-index="${i}" data-sub="${k}"`)).join('')}</div>`:'';
 if(!g)return (a.result.resources?.length&&analyzedInputs.get(it)===analysisInput(it)&&it.answers.special?.includes('해당 없음')?notice('할증 없음 · 최종 할증률 0%'):'')+`<div class="btns spaced">${action('gc-guided','작업환경·일반 할증 검토','secondary',`data-index="${i}"`)}</div><details><summary>일반 할증 (공통부문 1-4) · 항목별 상세 입력</summary><p class="hint">통제보안지역·고소작업·작업시간 제한·중요기기 특수작업·기타 작업환경을 설치/철거별로 확인합니다. 인력 공량에만 적용하고, 장비·재료비에는 적용하지 않습니다.</p><div class="btns">${action('gc-start','항목별 상세 검토 시작','secondary small',`data-index="${i}"`)}</div>${copy}</details>`;
 const facts=selectedSiteFacts(it),separate=a.phases.length>1,fresh=analyzedInputs.get(it)===analysisInput(it);
 const entries=a.phases.flatMap(ph=>g[ph]?.entries||[]);
 let h=`<div class="subpanel"><div class="row"><h3>일반 할증 · 상세 입력</h3>${action('gc-stop','일반 할증 사용 안 함','danger small',`data-index="${i}"`)}</div>
  ${copy}${surchargeHelp(a,entries,gp+'-sources')}`;
 for(const ph of a.phases){
  const pp=`${gp}.${ph}`,c=g[ph],label=phaseLabel(ph);
  if(!c){h+=warn(`${label} 조건이 없습니다.`)+action('gc-phase',`${label} 조건 추가`,'secondary small',`data-index="${i}" data-phase="${attr(ph)}"`);continue}
  const scoped=separate?c.site_facts||[]:facts,expected=environmentFacts(scoped),applies=c.entries.filter(e=>e.applies==='yes');
  const reviewer=field('검토 감독자 이름',pp+'.reviewer',{q:true,maxlength:100});
  h+=`<h3 class="spaced">${esc(label)} 조건</h3>`+(separate&&(facts.length||c.site_facts?.length)?siteFactPicker(facts,c,pp+'.site_facts'):'')+
   siteEntryPicker(scoped,c,pp)+c.entries.map((e,k)=>{
    const ep=`${pp}.entries.${k}`,single=applies.length<=1&&expected.length<=1;
    const appliesField=field((GC.find(x=>x[0]===e.kind)||[,e.kind])[1],ep+'.applies',
     {options:[['unknown','확인 필요'],['yes','적용 검토'],['no','현장 조건은 있으나 미적용']],q:true});
    const reason=e.kind==='environment'&&e.structured&&e.applies==='yes'||e.applies==='unknown'?'':field(e.applies==='no'?'할증을 적용하지 않는 이유':'할증을 적용하는 이유',ep+'.reason',{q:true,maxlength:1000});
    const input=e.kind==='environment'&&e.applies==='no'?environmentPicker(e,ep,expected)+environmentReviews(e,ep,{single}):
     gcEntry(e,ep,expected,single,applies.some(x=>['security','time'].includes(x.kind)));
    return `<div class="question"><div class="grid">${appliesField}${reason}</div>${input}</div>`;
   }).join('')+
   (c.reviewer?`<details data-keep="${attr(pp+'-reviewer')}" ${openSections.has(pp+'-reviewer')?'open':''}><summary>검토 감독자 · ${esc(c.reviewer)}</summary>${reviewer}</details>`:reviewer)+
   `<div class="checks spaced">${applies.length>1?check('각 할증의 이유가 다르며, 같은 영향을 두 번 적용하지 않았습니다.',pp+'.independent',{question:true}):''}
   ${check('원문과 적용 조건을 대조하고 기본 공량에 이미 반영된 할증을 확인했습니다.',pp+'.confirmed',{question:true})}</div>`+
   surchargeRates(a,ph,c,fresh);
 }
 if(fresh&&a.result.general_rate_review)h+=`<details><summary>저장한 현장 근거와 원문 출처</summary>${a.phases.filter(ph=>g[ph]).map(ph=>`<h4>${esc(phaseLabel(ph))}</h4>${gcSummary(g[ph],ph,a)}`).join('')}</details>`;
 return h+`<div class="btns spaced">${action('analyze','할증 확인 및 공량 계산','primary','data-result="1"')}</div></div>`;
}
function resourceFormula(x){
 const u=x.quantity_unit, base=x.daily_output??x.base_quantity, before=x.before_general_amount??x.amount;
 const factor=x.before_general_factor??x.factor;
 const unit=x.daily_output?(x.kind==='equipment'?'대':'인'):x.unit;
 const formula=u&&base!==undefined
  ?`${fmt(x.quantity)}${u} ÷ ${fmt(base)}${u}${x.daily_output?'/일':''} × ${fmt(factor)}${unit} = ${fmt(before)}${x.unit}`
  :`${fmt(before)}${x.unit}`;
 const surcharge=x.general_percent===undefined?'':` · ${fmt(before)} × (1 + ${x.general_percent}/100) = ${fmt(x.amount)}${x.unit}`;
 const detail=[x.output_cell,x.source_cell||x.cell].filter(Boolean).join(' · ');
 return esc(formula+surcharge)+(x.derivation?`<small class="block">${esc(x.derivation)}</small>`:'')+
  (detail?`<details><summary>원문 셀</summary><small>${esc(detail)}</small></details>`:'');
}
function work(){
 if(!draft.items.length)return title(1,'작업을 추가하세요.','품명은 자유롭게 작성하세요. 프로그램은 원문에서 관련 품셈을 찾고 필요한 조건을 확인합니다.')+`<div class="empty"><p>아직 등록한 작업이 없습니다.</p>${action('add-item','+ 첫 번째 품 추가','')}</div>`+bottom();
 selected=Math.min(selected,draft.items.length-1);const it=draft.items[selected],p=`items.${selected}`,qmode=it.quantity_mode||'direct',quote=it.standard_mode==='direct_quote';
 let inner=`<div class="row"><h2>품 ${selected+1} · 작업정보</h2>${action('remove-item','품 삭제','danger small')}</div><div class="grid">${field('작업명 (자유 입력)',p+'.work_name',{wide:true,placeholder:'예: 100A 배관 보온재 철거',maxlength:300,hold:true})}${field('적용 방식',p+'.standard_mode',{value:it.standard_mode||'standard',options:[['standard','표준품셈 적용'],['direct_quote','직접견적 (품셈 없음·직접 적용 곤란)']],redraw:true,hold:true})}`;
 if(!quote){
 inner+=field('물량 입력 방식',p+'.quantity_mode',{options:[...new Set(['direct','dimensions',qmode])],redraw:true,hold:true});
 if(qmode==='direct')inner+=field('단위',p+'.unit',{options:['㎡','m','EA','kg','t','식','m³','개','개소','대'],hold:true})+field('기본 작업물량',p+'.quantity',{type:'number',hold:true,placeholder:'실제 시공물량'});
 else if(qmode==='dimensions')inner+=dimEditor(it,p);
 else inner+=field('길이(m)',p+'.dimensions.length',{type:'number',hold:true})+(qmode==='rectangle'?field('높이 또는 폭(m)',p+'.dimensions.width',{type:'number',hold:true}):'')+field('개수 또는 구간 수',p+'.dimensions.count',{type:'number',hold:true})+`<p class="hint wide">감독이 확인한 단순 기하 산식입니다. 실제 품셈의 물량 기준, 비계 측정면적, 보온 면적 등을 대신 판단하지 않습니다.</p>`;
 }
 if(quote)inner+='</div>'+directQuoteForm(it,p)+action('quote-switch','이전 · 설계 방법 변경','secondary');
 else inner+=`</div><div class="toolbar"><span class="muted">작업명·기본물량 변경 시 품셈과 검토내용을 다시 확인합니다.</span>${action('analyze','품셈 자동 검색','')}</div>`;
 if(!quote)inner+=`<div id="work-analysis">${workAnalysis(it,selected)}</div>`;
 return title(1,'작업명과 물량을 입력하세요.','품셈번호를 알 필요는 없습니다. 실제 작업조건에 따라 필요한 질문만 나타납니다.')+`<div class="split"><div>${itemList()}${action('open-item-edit','현재 작업 수정','secondary',`data-index="${selected}"`)}</div><section class="panel">${inner}</section></div>`+bottom('재료비·경비 확인');
}
function standardCandidate(c,a,it){
 const reviewed=it.review_standard?.code===c.code&&it.review_standard?.page===c.page;
 const rules=(a.rule_options||[]).filter(o=>c.registered_rules?.includes(o.rule_key));
 const definitions=c.definitions||[];
 const states=[];
 const inline=wizardVisible()&&!page;
 if(c.pilot)states.push(c.pilot_selectable?'내장 검증 규칙 · 설계 가능':'내장 검증 규칙');
 if(rules.length)states.push(rules.some(r=>!r.stale_base&&!r.stale_excerpt)?'승인 규칙 · 설계 가능':'승인 규칙 · 재검토 필요');
 if(definitions.length)states.push('규칙 정의 포함 · 원문 검토·승인 필요');
 if(!states.length)states.push('원문 검색만 가능');
 const choices=rules.filter(o=>o.rule_id!==it.answers.rule_id).map(o=>
  action('use-candidate-rule',o.removal_label||(o.stale_base||o.stale_excerpt?'등록 규칙 검토':rules.length>1?o.title+' 선택':'이 품셈 선택'),'secondary small',`data-key="${attr(o.rule_key)}"`));
 if(c.pilot_selectable)choices.push(action('review-candidate','이 내장 품셈으로 설계','primary small',`data-code="${attr(c.code)}" data-page="${c.page}"`));
 if(c.pilot&&!c.pilot_selectable)states.push('현재 작업명 적용 보류');
 for(const d of definitions){
  if(inline)choices.push(action('wiz-review-spec',d.removal_label||(d.blocked?'규격 제한 확인':'원문 검토 후 설계'),'secondary small',
   `data-name="${attr(d.name)}" data-code="${attr(c.code)}" data-page="${c.page}" title="${attr(d.scope.join(' · '))}"`));
  if(inline&&d.scope.length)states.push(d.scope.join(' · '));
  if(d.base)states.push('선행 설치 규칙 필요: '+d.base);
  if(d.plant_mapping)states.push('플랜트 배관 원문 매핑 승인 필요');
  if(d.prerequisite&&!wizardVisible())choices.push(action('guided-spec','선행 설치 규칙 검토','secondary small',`data-name="${attr(d.prerequisite)}"`));
 }
 if(reviewed){
  states.push('검토 대상으로 선택됨 · 계산 보류');
  choices.push(action('clear-rule','검토 대상 선택 해제','secondary small'));
 }
 if(!rules.length&&!c.pilot_selectable&&!reviewed&&(!inline||!definitions.length))choices.push(action('review-candidate','검토 대상으로 기록','secondary small',`data-code="${attr(c.code)}" data-page="${c.page}"`));
 const removal=a.removal_design?.source_code===c.code?a.removal_design:null;
 const mismatch=rules.length>0&&rules.every(o=>phaseRuleBlocked(o,it))&&!c.pilot_selectable&&!removal;
 if(mismatch)states.unshift('작업 구분 불일치 · 설치/철거 원문 확인 필요');
 if(inline)choices.splice(0,choices.length,
  action('method-open',removal?`${removal.code} 철거 기준 검토`:mismatch?'원문·다른 품셈 검토':'이 품셈으로 설계','primary small',`data-code="${attr(c.code)}" data-page="${c.page}"`),
  ...(reviewed?[action('clear-rule','검토 대상 선택 해제','secondary small')]:[]));
 return `<div class="ref work-candidate" data-code="${attr(c.code)}" data-page="${c.page}"><div><strong>${esc(c.title)}</strong><small>${esc(c.division||'')} ${esc(c.chapter||'')} · PDF ${c.page}쪽</small><small>${esc(states[0]||'')}${reviewed?' · 현재 검토 대상으로 선택됨':''}</small>${states.length>1||c.review?.length?`<details><summary>상세 적용조건</summary>${list([...states.slice(1),...(c.review||[])])}</details>`:''}${c.quantity_fit?`<small>${esc(c.quantity_fit)}</small>`:''}</div><div class="btns">${action('source','원문 보기','secondary small',`data-page="${c.page}"`)}${choices.join('')}</div></div>`;
}
function workAnalysis(it,i){
 const a=analysis[it.id],p=`items.${i}`;
 let inner=splitNotice(it);
 if(a){let r=a.result;inner+='<hr><h2>품셈 선택 및 적용 검토</h2>'+recommendationPanel(it);
  if(a.quantity)inner+=`<p class="muted">기본 물량 ${esc(fmt(a.quantity))} ${esc(a.unit)} · ${esc(a.quantity_basis)}</p>`;
  else if(it.quantity_mode==='dimensions')inner+=warn(a.quantity_basis||'치수 산출 미확정');
  const qty=appliedQuantity(r);
  if(qty)inner+=notice(`품셈 적용 물량 ${qty}`);
  inner+=quantityReview(a,i);
  inner+=dimResult(a);
  if(r.code)inner+=notice(`${r.division}부문 ${r.standard_title} · 적용 후보 / PDF ${r.source_pdf_pages.join(', ')}쪽`);
  else if(a.family==='scaffold')inner+=notice('시스템비계 인력(2-7-2) 또는 양중장비(2-7-3) 작업 중 현장조건에 맞는 항목을 결정합니다.');
  for(const w of a.warnings)inner+=warn(w);
  if(a.work_guidance?.target_options)inner+=targetQuestion(a,it);
  if(a.work_guidance?.facility_options&&a.family==='hold')inner+=it.facility_scope==='maintenance'&&!it.component_of?wizCompose(it):facilityQuestion(a,it);
  else if(a.work_guidance){
   const g=a.work_guidance;
   inner+=`<div class="subpanel"><h3>${esc(g.label||'도장 공법 구분')}</h3>${g.coating_options?field('도장 목적 및 공법',p+'.coating_kind',{options:g.coating_options}):''}<p>${esc(g.note)}</p>`
    +(g.proposed?action('coating-confirm','작업명에서 확인한 내열도장으로 검토','secondary'):'')
    +(g.components?`<ul class="compact">${g.components.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'')
    +(g.references||[]).map(([pg,code])=>action('source',`${code} 원문 ${pg}쪽`,'secondary small',`data-page="${pg}"`)).join(' ')
    +(g.coating_options?action('analyze','선택한 도장 공법 검토','secondary small'):'')+'</div>';
  }
  inner+=ruleSection(a,it);
  if(a.scaffold_type_required)inner+=panel('어떤 종류의 비계인가요?',`<p>원문을 확인해 현장 비계 종류를 선택하세요. 강관비계·강관틀비계·수평비계는 아래 후보별 계산 지원 상태를 확인하세요.</p>${action('use-pilot','시스템비계 선택','primary','data-key="scaffold"')}`);
  if(it.answers.pilot_standard)inner+=`<div class="row"><span class="tag">${esc({scaffold:'선택한 내장 규칙: 시스템비계',insulation:'선택한 내장 규칙: 배관보온 해체',hold:'품셈 적용 보류'}[it.answers.pilot_standard]||'품셈 선택 검토 필요')}</span>${action('clear-rule','품셈 선택 해제','secondary small')}</div>`;
  if(a.candidates.length)inner+=`<details data-keep="standards-${attr(it.id)}" ${a.family==='hold'||openSections.has('standards-'+it.id)?'open':''}><summary>등록 원문 검색 후보 ${a.candidates.length}개 (적합성 별도 확인)</summary><p class="hint">현장에서 작업하는 대상과 재질·공법 및 설치·해체 범위를 원문과 대조한 뒤 후보를 선택하세요.</p><div class="ref-list">${a.candidates.map(c=>standardCandidate(c,a,it)).join('')}</div></details>`;
  else inner+=searchNarrowing(i);
  if(it.review_standard)inner+=notice(`검토 대상 · ${it.review_standard.title} · PDF ${it.review_standard.page}쪽. 원문과 실제 작업 범위를 대조하세요. 지원 규칙을 선택·확인하기 전에는 공량을 계산하지 않습니다.`);
  const questionsForWork=a.questions.filter(q=>!r.quantity_conflicts?.some(issue=>issue.invalid&&issue.field===q.key));
  if(questionsForWork.length)inner+=`<h3>추가로 확인할 사항 ${questionsForWork.length}개</h3><div class="question-list">${questionsForWork.map(q=>`<div class="question">${questionField(q,p+'.answers.'+q.key,a)}</div>`).join('')}</div>`;
  if(reviewedQuestions(a).length)inner+=`<details data-keep="answered-${attr(it.id)}" ${openSections.has('answered-'+it.id)?'open':''}><summary>이미 확인한 조건 ${reviewedQuestions(a).length}개 · 답변 수정</summary><div class="question-list">${reviewedQuestions(a).map(q=>questionField(q,p+'.answers.'+q.key,a)).join('')}</div></details>`;
  inner+=generalSection(it,i,a);
  if(r.blockers.length||a.questions.length){
   const issues=generalIssues(it,i,r.general_issues),questions=r.question_issues||[];
   const other=r.blockers.filter(b=>![...issues,...questions].some(x=>b.includes(x.message)));
   inner+=`<div id="work-blockers" class="spaced">${issues.map(x=>`<div class="warning">${esc(x.label)} ${inputJump(x.path)}</div>`).join('')}${questions.map(x=>`<div class="warning">${esc(x.message)} ${inputJump(p+'.answers.'+x.field)}</div>`).join('')}${questions.length?conditionAlternatives():''}${other.map(warn).join('')}${a.questions.length?`<p>추가 확인 ${a.questions.length}개 ${inputJump(p+'.answers.'+a.questions[0].key)}</p>`:''}</div>`;
  }
  inner+=localReview(a);if(a.local_review)inner+=action('author-work','이 작업의 품셈 검색·규칙 작성','secondary');
  if(r.resources.length&&analyzedInputs.get(it)===analysisInput(it))inner+=`<div class="subpanel" data-calculated="1"><h3>산출 공량 (표준품셈 기준)</h3><div class="table-wrap"><table><thead><tr><th>작업</th><th>직종 / 장비</th><th>일반 할증 전</th><th>일반 할증</th><th>공량</th><th>단위</th><th>산출 근거</th></tr></thead><tbody>${r.resources.map(x=>`<tr><td>${esc(dict[x.phase]||x.phase)}</td><td>${esc(x.name)}</td><td class="num">${esc(fmt(x.before_general_amount??x.amount))}</td><td class="num">${x.general_percent!==undefined?esc(x.general_percent)+'%':'—'}</td><td class="num">${esc(fmt(x.amount))}</td><td>${esc(x.unit)}</td><td>${resourceFormula(x)}</td></tr>`).join('')}</tbody></table></div></div>`;
  if((r.material_quantities||[]).length)inner+=`<p class="hint">원문 정미 자재(할증·구매단위 전, 재료비 단계에서 별도 입력): ${esc(r.material_quantities.map(m=>`${m.name} ${fmt(m.quantity)}`).join(' · '))}</p>`;
  if(r.includes.length)inner+=`<p class="hint">포함작업: ${esc(r.includes.join(' / '))}</p>`;
  if(r.separate_review.length)inner+=`<p class="hint">별도 검토: ${esc(r.separate_review.join(' / '))}</p>`;
  if(r.resources.length)inner+=ruleProvenance(r.rule_provenance);
  if(r.source_pdf_pages.length)inner+=`<div class="btns">${r.source_pdf_pages.map(pg=>action('source',`원문 ${pg}쪽`,'secondary small',`data-page="${pg}"`)).join('')}</div>`;
  if((a.questions.length||a.answered.length)&&!it.answers.general_guided)inner+=`<div class="toolbar"><span class="hint">수치·문자 답변을 변경했으면 아래 버튼으로 반영하세요.</span>${action('analyze','답변 적용 및 공량 확인','','data-result="1"')}</div>`;
 }else inner+=notice('작업명을 입력한 후 품셈 자동 검색을 누르세요. 원문에서 검색된 후보를 보여주고 검증된 규칙만 적용합니다.');
 return inner;
}
function evidence(p){return `<div class="grid">${field('단가 출처 / 견적 근거',p+'.source',{wide:true,placeholder:'실제 견적번호 또는 가격자료명'})}${field('자료 기준일',p+'.source_date',{type:'date'})}${field('포함 비용 및 거래조건',p+'.inclusions',{placeholder:'운반, 조작원, 연료 등 포함 여부',wide:true})}</div><div class="checks spaced">${check('자료·단가 확인',p+'.confirmed')}${check('포함비용·중복 계상 확인',p+'.no_overlap')}</div>`}
function machineOwnership(p,x){const yes=(label,k,redraw=false)=>field(label,p+'.'+k,{options:[[true,'예'],[false,'아니오']],json:true,redraw});return `<p class="hint wide">공통 8-1-5와 8-1-6 (PDF 223쪽), 8-1-7 (PDF 224쪽). 공식 기계 자료의 가격·계수를 그대로 입력하세요. 8시간 한도는 관리비에만 적용합니다.</p>`
 +`<div class="wide">${action('machine-profile-pick','승인 장비 프로필 선택','secondary',`data-path="${attr(p)}"`)}${x.equipment_profile?` <strong>${esc(x.equipment_profile.key)} · 개정 ${esc(x.equipment_profile.revision)}</strong> ${action('machine-profile-clear','프로필 해제','secondary small',`data-path="${attr(p)}"`)}`:''}</div>`
 +field('자료 구분',p+'.data_kind',{options:[['official','공식 원문 승인 프로필'],['manual','별도 수기 근거'],['test','시험용 합성 자료']],hint:'공식 산출표는 적용 기간과 원문이 승인된 장비 프로필을 선택하세요.'})+field('장비 규격',p+'.equipment_spec')+field('장비 대수',p+'.quantity',{type:'number'})+field('운전시간(대당, 시간)',p+'.hours',{type:'number'})
 +field('취득가격(부가세 제외)',p+'.acquisition_value',{type:'number'})+field('취득가격 입력 단위',p+'.acquisition_unit',{options:[['천원','천원 (공식 건설기계 가격 표기)'],['원','원']]})+yes('가격이 부가세 제외 값인가요?','vat_excluded')
 +field('손료계수 표기 단위',p+'.coefficient_exponent',{options:[-9,-8,-7,-6,-5,-4,-3,-2,-1].map(n=>[n,'×10^'+n]),json:true})
 +field('상각비 계수',p+'.depreciation_coefficient',{type:'number'})+field('정비비 계수',p+'.maintenance_coefficient',{type:'number'})+field('관리비 계수',p+'.management_coefficient',{type:'number'})
 +yes('모든 작업일의 운전이 1일 8시간 이하인가요?','within_8h_per_day',true)+(x.within_8h_per_day===false?field('대당 일별 운전시간 (쉼표 구분)',p+'.daily_hours'):'')
 +yes('가혹 작업 손료 보정이 필요한가요?','harsh_work',true)+(x.harsh_work===true?field('확인한 기종',p+'.harsh_machine',{options:['굴착기(무한궤도)','로더(무한궤도)']})+field('원문 작업 조건',p+'.harsh_ground',{options:['암석작업','전석섞인토사'],redraw:true})+(x.harsh_ground==='전석섞인토사'?field('전석 크기 (㎥)',p+'.boulder_size',{type:'number'})+field('전석 혼입율 (%)',p+'.boulder_ratio',{type:'number'}):'')+field('기종·작업 조건 근거',p+'.harsh_basis')+yes('기종과 조건 원문 대조','harsh_confirmed'):'')
 +yes('운전 노무를 운전경비로 처리하고 별도 노무비에 중복 입력하지 않았나요?','operator_in_operating_cost')
 +field('운전경비 처리',p+'.operating_mode',{value:x.operating_mode||'separate',options:[['separate','별도 검토 기록'],['calculated','기계경비에 계산']],redraw:true})
 +(x.operating_mode==='calculated'?machineOperations(p,x,yes):field('운전경비 처리 근거',p+'.operating_review')+field('수송비 처리 근거',p+'.transport_review'));}
function machineOperations(p,x,yes){return field('연료 종류',p+'.fuel_type')+field('연료 단위',p+'.fuel_unit',{options:['L']})
 +field('시간당 주연료량 (L/h)',p+'.litres_per_hour',{type:'number'})+field('지역 연료 단가 (원/L)',p+'.fuel_krw_per_litre',{type:'number'})
 +field('연료 단가 출처',p+'.fuel_source')+field('연료 단가 적용일',p+'.fuel_date',{type:'date'})
 +field('주연료비 기준 잡재료율 (%)',p+'.misc_percent',{type:'number'})+field('잡재료율·주연료비 적용 근거',p+'.misc_basis')+yes('주연료비 비율임을 확인','misc_on_fuel')
 +field('운전원 직종 (등록 노임의 정확한 직종명)',p+'.operator_role')+field('대당 운전원 수',p+'.operator_count',{type:'number'})+field('운전원 실작업시간 (대당 시간)',p+'.operator_hours',{type:'number'})
 +[['other_operation','기타 운전 노무비'],['transport','수송비']].map(([key,label])=>field(label,p+'.'+key+'_mode',{options:[['none','근거 있는 미발생'],['quoted','검토 금액']],redraw:true})+(x[key+'_mode']==='quoted'?field(label+' (원, 이 경비의 합계)',p+'.'+key+'_krw',{type:'number'}):'')+field(label+' 근거',p+'.'+key+'_review')).join('')
 +yes('사용량·출처·비목·적용 범위를 검토했나요?','operating_confirmed');}
function equipmentRental(p,x){return field('장비 규격',p+'.equipment_spec')+field('단가 기준',p+'.cost_basis',{options:[['direct_rental','직접 임대 견적'],['ownership_cost','장비 손료 (계산 방식 「장비 손료」를 선택)']]})+field('장비 대수',p+'.quantity',{type:'number'})+field('사용량',p+'.usage',{type:'number'})+field('사용 단위',p+'.usage_unit',{options:['시간','일','월']})+field('임대단가 (원/대·사용 단위)',p+'.krw_per_usage',{type:'number'})
 +[['operator','운전원'],['fuel','연료'],['transport','운반']].map(([k,label])=>field(label+' 포함 여부',p+'.includes_'+k,{options:[[true,'견적에 포함'],[false,'미포함']],json:true,redraw:true})+(x['includes_'+k]===false?field(label+' 별도 처리 근거',p+'.'+k+'_review'):'')).join('');}
const machineModes=['equipment_rental','machine_ownership'];
function expenseLine(p,x,i,j){const mode=x.kind||'';
 return `<div class="subpanel"><div class="row"><strong>별도 경비 ${j+1}</strong>${action('remove-expense','삭제','danger small',`data-index="${i}" data-sub="${j}"`)}</div><div class="grid">${field('경비 명칭',p+'.name')}${field('경비 분류',p+'.category',{options:['rental','disposal','transport','testing','other_direct']})}${field('계산 방식',p+'.kind',{options:['rental','unit_price','fixed_quote',['equipment_rental','장비 임대 (대수 × 사용량 × 단가)'],['machine_ownership','장비 손료(공식 자료 입력)']],redraw:true})}${mode==='fixed_quote'?field('견적금액(원)',p+'.amount_krw',{type:'number'}):mode==='equipment_rental'?equipmentRental(p,x):mode==='machine_ownership'?machineOwnership(p,x):mode?field('물량',p+'.quantity',{type:'number'})+field('물량 단위',p+'.quantity_unit',{placeholder:'예: m, ㎡, 대'}):''}${mode==='rental'?field('기본료(원/단위)',p+'.base_krw_per_unit',{type:'number'})+field('일일사용료(원/단위·일)',p+'.daily_krw_per_unit',{type:'number'})+field('사용일수',p+'.days',{type:'number'}):mode==='unit_price'?field('적용단가(원/단위)',p+'.krw_per_unit',{type:'number'}):''}</div><hr>${evidence(p)}</div>`}
function resetMachineProfile(line){
 if(line.equipment_profile){
  for(const k of ['equipment_profile','equipment_spec','data_kind','acquisition_value','acquisition_unit','coefficient_exponent',
   'depreciation_coefficient','maintenance_coefficient','management_coefficient','fuel_unit','fuel_type','litres_per_hour',
   'misc_percent','misc_on_fuel','operator_role','operator_count','source_date','source','misc_basis'])delete line[k];
 }
 Object.assign(line,{confirmed:false,no_overlap:false,operating_confirmed:false,vat_excluded:null});
}
function machinePairs(exp){
 const lines=(exp.lines||[]).filter(x=>machineModes.includes(x.kind)&&x.equipment_spec?.trim());
 return lines.flatMap((a,i)=>lines.slice(i+1).filter(b=>a.kind==='machine_ownership'||b.kind==='machine_ownership').map(b=>{
  const members=[a,b].map(x=>({id:x.id,kind:x.kind,spec:x.equipment_spec,profile:x.equipment_profile?.key??null})).sort((x,y)=>x.id<y.id?-1:1);
  return {members,key:members.map(x=>encodeURIComponent(x.id).replaceAll('.','%2E')).join('|')};
 }));
}
function resetDistinctMachines(exp,id){
 for(const [k,review] of Object.entries(exp.machine_pair_reviews||{})){
  if(review.members?.some(m=>m.id===id)||!review.members)delete exp.machine_pair_reviews[k];
 }
}
function distinctMachineFields(exp,path){
 const pairs=machinePairs(exp);
 if(!pairs.length)return '';
 return `<div class="subpanel"><h3>별개 장비 확인</h3><p class="hint">분류번호만으로 구분되지 않는 장비의 쌍마다 확인과 근거가 필요합니다. 이전 초안의 줄별 확인은 이곳에서 다시 입력하세요.</p>
 ${pairs.map(({members,key})=>{
  const p=path+'.machine_pair_reviews.'+key;
  const label=members.map(x=>x.spec+' ('+(x.kind==='machine_ownership'?'손료':'임대')+')').join(' / ');
  return `<div class="grid"><b class="wide">${esc(label)}</b>${check('이 두 항목의 장비는 서로 다름',p+'.confirmed')}${field('별개 장비 근거 (장비번호·규격 등)',p+'.reason',{maxlength:500})}</div>`;
 }).join('')}</div>`;
}
function automaticExpenses(a){
 const rules=(a?.result.pending_cost_rules||[]).filter(r=>['labor_cost_percentage','material_labor_percentage'].includes(r.kind)&&r.rate!=null);
 return rules.length?`<div class="notice"><b>품셈에서 자동으로 계산하는 비용</b><ul class="compact">${rules.map(r=>
  `<li>${r.kind==='material_labor_percentage'?'잡재료비':'공구손료 및 경장비 기계경비'} = 해당 노무비 × ${esc(fmt(Number(r.rate)*100))}%${r.phases?.length?` (${esc(r.phases.map(p=>dict[p]||p).join(', '))})`:''}<details><summary>원문 기준</summary>${esc(r.evidence)}</details></li>`).join('')}</ul>${rules.some(r=>r.kind==='material_labor_percentage')?'<p>신규 구매·지급 자재가 없어도 품셈 잡재료비는 적용됩니다.</p>':''}</div>`:'';
}
const MATERIAL_SUPPLY=[['purchase','시공업체 구매'],['provided','발주처 지급'],['reused','기존 자재 재사용'],['mixed','구매·지급·재사용 혼합'],['none','별도 자재가 필요 없는 작업'],['unknown','확인 필요']];
const MATERIAL_ROLES=[['body','설치 본체'],['fitting','부속·연결 자재'],['consumable','시공 소모 자재'],['separate','별도 계상 자재'],['other','기타 검토 자재']];
const MATERIAL_UNITS=['m','㎡','EA','kg','t','개','L','m³','본','장','SET','대'];
function inheritedSupply(m){
 const choices=m.allocations.map(a=>draft.items.find(it=>it.id===a.item_id)?.material?.supply_review);
 return ['purchase','provided','reused'].includes(choices[0])&&choices.every(s=>s===choices[0])?choices[0]:'';
}
function materialDemandFields(it,a,path){
 const scope=a?.material_scope, rows=draft.materials.flatMap(m=>m.allocations.filter(x=>x.item_id===it.id&&x.role===(scope?.role||'body')).map(()=>m));
 const manual=!scope?.unit||rows.some(m=>!compatibleWorkUnit(workUnit(m.unit),workUnit(scope.unit)));
 return (scope?.mode==='review'?field('이 작업의 설치 본체 필요 여부',path+'.body_need',{options:[['required','필요'],['not_required','본체 없이 부속·소모 자재만 사용']],redraw:true}):'')+
  (rows.length&&manual?field('본체 또는 소비 자재 정미 기준량',path+'.body_quantity',{type:'number'})+field('정미 기준 단위',path+'.body_unit',{options:MATERIAL_UNITS}):'')+
  (rows.length?field('별도 정미량 또는 규격별 설치 범위 근거',path+'.body_basis',{wide:true,placeholder:'도면 번호와 구간별 산출 내역'}):'');
}
function specNominal(spec){
 // 20A and DN20 are nominal sizes, not outside diameters. The value is only a suggestion until the supervisor applies it.
 const m=/^\s*(\d{1,4})\s*A\s*$/i.exec(spec||'')||/^\s*DN\s*(\d{1,4})\s*$/i.exec(spec||'')||/(?:^|\s)(\d{1,4})\s*mm\s*$/i.exec(spec||'');
 return m?Number(m[1]):null;
}
function materialNominalField(m,path){
 const suggest=specNominal(m.spec);
 const index=Number(/materials\.(\d+)/.exec(path)[1]);
 const offer=suggest&&String(m.nominal_mm??'')!==String(suggest)?`<p class="hint">규격 "${esc(m.spec)}"에서 호칭 ${suggest} mm를 읽었습니다. 호칭경이며 실제 외경이 아닙니다. ${action('apply-nominal',`호칭 ${suggest} mm 적용`,'secondary small',`data-index="${index}" data-value="${suggest}"`)}</p>`:'';
 const sizes=[...new Set(m.allocations.filter(a=>a.role==='body')
  .map(a=>draft.items.find(it=>it.id===a.item_id)?.answers?.size_mm).filter(Boolean))];
 return (sizes.length||m.nominal_mm||suggest?field('명세의 호칭 규격 (mm)',path+'.nominal_mm',{type:'number',
  hint:sizes.length?`품셈에 적용된 호칭 규격 ${sizes.join(', ')} mm와 대조합니다.`:''}):'')+offer;
}
function materialAllocation(m,i,a,j){
 const it=draft.items.find(it=>it.id===a.item_id),scope=analysis[it?.id]?.material_scope,p=`materials.${i}.allocations.${j}.`;
 const canApply=scope?.quantity&&a.role==='body'&&compatibleWorkUnit(workUnit(m.unit),workUnit(scope.unit));
 return `<div class="subpanel"><div class="row"><strong>소요량 ${j+1}</strong>${action('remove-allocation','삭제','danger small',`data-index="${i}" data-sub="${j}"`)}</div><div class="grid">
 ${field('사용 작업',p+'item_id',{options:draft.items.map((it,k)=>[it.id,`품 ${k+1} ${it.work_name}`]).filter(([id])=>!itemEdit||id===draft.items[selected].id),redraw:true})}
 ${field('작업에서의 자재 역할',p+'role',{options:MATERIAL_ROLES,redraw:true})}
 ${field(`소요량 (${m.unit||'단위'})`,p+'quantity',{type:'number',hint:canApply?`품셈 설치 물량 ${scope.quantity} ${scope.unit}. 혼합 공급은 해당 구간의 정미량을 입력하세요.`:''})}
 ${m.loss?.mode==='included'?field('할증 전 정미량',p+'net_quantity',{type:'number'}):''}
 ${field('범위와 수량 산출 근거',p+'basis',{wide:true,placeholder:'규격별 설치 길이·개수·도면 또는 별도 공사 범위'})}</div>
 ${canApply?action('use-body-quantity','품셈 설치 물량 가져오기','secondary small',`data-index="${i}" data-sub="${j}"`):''}</div>`;
}
function materialScopeHelp(a){
 if(!a)return '';
 const r=a.result,includes=r.includes||[];
 const text=`${a.material_scope?.label||'본체와 부속·소모 자재'}를 확인하세요. 품셈에 포함된 시공 범위와 본체 구매 단가를 구분합니다.`;
 const materialQty=(r.material_quantities||[]).map(m=>`원문 산출 자재 · ${m.name} ${fmt(m.quantity)} ${m.unit||''}`);
 const evidence=[...includes,...(r.separate_review||[]),...materialQty];
 return `<p class="hint">${esc(text)}</p><details><summary>원문과 확인할 내역</summary>${evidence.length?`<ul class="compact">${evidence.map(item=>`<li>${esc(item)}</li>`).join('')}</ul>`:''}<p>도면의 자재 일람표, 시방서와 발주처 지급 목록을 대조하세요.</p>${pageButtons(r.source_pdf_pages||[])}</details>`;
}
function costItem(it,i){let p=`items.${i}`,ep=p+'.expense',mp=p+'.material',e=it.expense||{},m=it.material||{},a=analysis[it.id];let equipment=it.answers?.method==='lifting'||a?.result.code==='2-7-3'||!!a?.result.resources.some(x=>x.kind==='equipment')||!!e.equipment;
 if(it.standard_mode==='direct_quote')return `<div class="review-item"><h3>품 ${i+1} · ${esc(it.work_name||'미입력')}</h3><p class="hint">직접견적에 입력한 재료비·노무비·직접경비를 사용합니다. 이 품에 자재를 따로 배분하면 계산이 보류됩니다.</p>${action('edit-quote','직접견적 편집','secondary small',`data-index="${i}"`)}</div>`;
 const materialConflict=m.status==='none'&&draft.materials.some(line=>line.allocations?.some(x=>x.item_id===it.id));
 const expenseConflict=e.other_status==='none'&&e.lines?.length;
 const required=(v,confirmed,note,reason)=>v==='entered'||v==='none'&&(confirmed||note?.trim())?'':reason;
 const scope=m.status==='entered'||m.status==='none'&&a?.material_scope?.mode!=='optional';
 const mainNone=m.status==='none'&&a?.material_scope?.mode==='required';
 const needsReason=scope&&m.status==='entered';
 const materialReady=['entered','none'].includes(m.status)&&(!scope||(!needsReason||m.reason?.trim())&&m.scope_confirmed)&&!mainNone&&!materialConflict;
 return `<div class="review-item"><div class="row"><h3>품 ${i+1} · ${esc(it.work_name||'미입력')}</h3></div>${automaticExpenses(a)}${a?.result.separate_review?.length?`<p class="hint">별도 검토: ${esc(a.result.separate_review.join(' / '))}</p>${pageButtons(a.result.source_pdf_pages||[])}`:''}
 <details data-keep="material-cost-${attr(it.id)}" ${!materialReady||openSections.has('material-cost-'+it.id)?'open':''}><summary>재료비 · ${esc(MATERIAL_SUPPLY.find(([key])=>key===m.supply_review)?.[1]||(m.status==='entered'?'자재 내역 입력':m.status==='none'?'별도 자재 없음 검토':'확인 필요'))} · 수정</summary>${materialScopeHelp(a)}<div class="grid">
 ${field('실제 자재 공급 방식',mp+'.supply_review',{options:MATERIAL_SUPPLY,redraw:true,issue:mainNone?'이 품은 자재 명세가 필요합니다. 구매·지급·재사용 중 실제 공급 방식을 선택하세요.':materialConflict?'이 품에 배분된 자재를 확인하세요.':''})}
 ${field(`자재 검토 사유 (${needsReason?'필수':'선택'})`,mp+'.reason',{placeholder:'자재 일람표, 발주처 지급 목록 또는 추가 기록',issue:needsReason&&!m.reason?.trim()?'자재 적용 범위의 근거가 필요합니다.':''})}
 ${scope&&!mainNone?check(m.status==='none'?'원문·도면에서 본체·부속·소모 자재와 별도 구매 범위를 확인했습니다.':'본체·부속·소모 자재와 별도 구매 범위를 확인했고 모든 필요 자재를 배분했습니다.',mp+'.scope_confirmed'):''}
 ${m.status==='entered'?materialDemandFields(it,a,mp):''}
 ${m.supply_review==='mixed'?check('공급 방식별 소요량을 구분했고 구매·지급·재사용 사이에 중복이 없습니다.',mp+'.mix_confirmed'):''}</div></details>
 <details data-keep="expense-cost-${attr(it.id)}" ${e.other_status!=='none'||equipment||a?.result.pending_cost_rules?.some(r=>r.kind==='separate_cost_decision')||openSections.has('expense-cost-'+it.id)?'open':''}><summary>별도 직접경비 · ${e.other_status==='entered'?'내역 입력':e.other_status==='none'?'별도 비용 없음 검토':'확인 필요'} · 수정</summary><p class="hint">작업계획서에서 임대·운반·폐기물·시험을 확인합니다. 원문에 포함된 장비와 공구손료를 아래 별도 비용에 중복 입력하지 마세요.</p><div class="grid">
 ${field('별도 직접경비 및 별도 계상 작업',ep+'.other_status',{options:[['none','없음 (확인)'],['entered','별도 경비 입력'],['unknown','확인 필요']],redraw:true,issue:expenseConflict?'입력된 별도 경비를 확인하세요.':required(e.other_status,e.none_confirmed,e.review_reason,'별도 경비나 별도 계상 작업이 있는지 선택하세요.')})}
 ${field(`경비·별도 작업 검토 사유 (${e.other_status==='entered'?'필수':'선택'})`,ep+'.review_reason',{placeholder:'임대·폐기물·별도 작업 포함 여부',issue:e.other_status==='entered'&&!e.review_reason?.trim()?'별도 비용 검토 사유가 필요합니다.':''})}</div>`+
 standardCosts(it,i,a)+generalTool(it,i,a)+(equipment&&e.equipment?.selection_id?storedEquipment(it,i,e):equipment?`<div class="subpanel"><h3>품셈에 포함된 양중장비 경비</h3><p class="hint">공량의 장비량에 연결됩니다. 장비 규격은 품 추가 단계에서 확인하세요.</p>${action('equip-find','장비 가격 자료에서 검색·선정','secondary small',`data-index="${i}"`)}<div class="grid">${field('장비 가격 상태',ep+'.equipment.status',{options:['quoted','no_charge','unknown'],redraw:true})}${field('견적의 장비 규격',ep+'.equipment.spec',{placeholder:'품셈 조건에서 선택한 장비와 일치'})}${e.equipment?.status==='quoted'?field('장비 단가 (원/대·일)',ep+'.equipment.krw_per_day',{type:'number'}):e.equipment?.status==='no_charge'?field('무상 제공 사유',ep+'.equipment.reason'):''}</div>${e.equipment?.status==='quoted'||e.equipment?.status==='no_charge'?evidence(ep+'.equipment'):''}</div>`:'')+
 ((e.lines||[]).map((x,j)=>expenseLine(ep+'.lines.'+j,x,i,j)).join(''))+(e.other_status==='entered'?action('add-expense','+ 별도 경비 추가','secondary small',`data-index="${i}"`):'')+distinctMachineFields(e,ep)+'</details></div>';
}
function newMaterial(){return {id:id(),name:'',material:'',spec:'',unit:'',scope_confirmed:false,allocations:[],loss:{mode:'',confirmed:false},rounding:{mode:'',confirmed:false},supply:'',price_candidates:[],selected_price_id:null}}
function newCandidate(m){return {id:id(),name:m.name,material:m.material,spec:m.spec,unit:m.unit,basis:'',confirmed:false,no_overlap:false,vat_excluded:false}}
function priceCandidate(m,p,x,i,j){if(x.selection_id)return storedPrice(m,p,x,i,j);const u=m.unit||'단위';return `<div class="subpanel ${m.selected_price_id===x.id?'price-picked':''}"><div class="row"><strong>가격 후보 ${j+1} ${m.selected_price_id===x.id?'· 적용 선택':''}</strong><div class="btns">${action('pick-price','이 단가 적용','secondary small',`data-index="${i}" data-sub="${j}"`)}${action('remove-price','삭제','danger small',`data-index="${i}" data-sub="${j}"`)}</div></div><p class="hint">확인한 규격: ${esc(x.name||'—')} / ${esc(x.material||'—')} / ${esc(x.spec||'—')} / ${esc(x.unit||'—')}</p><div class="grid">${field('가격 적용 기준',p+'.basis',{options:['quantity','pack','mass'],redraw:true})}${field('확인한 단가(원)',p+'.krw_per_unit',{type:'number',hint:x.basis==='pack'?'원/구매단위':x.basis==='quantity'?`원/${u}`:x.basis==='mass'?'선택한 중량단위당 원':'가격 적용 기준 먼저 선택'})}${x.basis==='pack'?field(`실제 가격자료의 구매단위(${u})`,p+'.pack_size',{type:'number'}):''}${x.basis==='mass'?field('가격 중량단위',p+'.price_unit',{options:['원/kg','원/t']}):''}${field('가격 유효기한 (선택)',p+'.valid_until',{type:'date'})}${field('운반비 포함 여부',p+'.includes_transport',{options:[[true,'포함'],[false,'미포함']],json:true,redraw:true})}${x.includes_transport===false?field('미포함 운반비 처리 근거',p+'.transport_review'):''}</div>${evidence(p)}<div class="checks">${check('부가세 제외 단가 확인',p+'.vat_excluded')}${action('match-price','현재 자재 규격으로 재확인','secondary small',`data-index="${i}" data-sub="${j}"`)}</div></div>`}
function materialLine(m,i){const p=`materials.${i}`,l=m.loss||{},r=m.rounding||{}, inherited=inheritedSupply(m),supply=m.supply||inherited;return `<section class="panel"><div class="row"><h2>자재 ${i+1} · ${esc(m.name||'신규 자재')}</h2>${action('remove-material','삭제','danger small',`data-index="${i}"`)}</div><div class="grid">${field('자재명',p+'.name',{hold:true})}${field('재질 / 모델',p+'.material',{hold:true})}${field('규격',p+'.spec',{hold:true})}${materialNominalField(m,p)}${field('소요량 단위',p+'.unit',{options:MATERIAL_UNITS,hold:true,redraw:true})}</div><div class="checks spaced">${check('규격, 포함범위 및 중복 자재 확인',p+'.scope_confirmed')}</div><h3>품목별 소요량</h3><p class="hint">같은 규격은 한 자재 내역에서 합산한 다음 할증과 구매단위 올림을 적용합니다. 본체 정미량은 품셈 설치 범위와 대조합니다.</p>${m.allocations.map((a,j)=>materialAllocation(m,i,a,j)).join('')}${action('add-allocation','+ 소요량 추가','secondary small',`data-index="${i}"`)}<hr><h3>재료할증 및 구매단위</h3><div class="grid">${field('재료할증 방식',p+'.loss.mode',{options:[['none','할증 없음'],['general','공통부문 기준'],['specific','개별 품셈 / 검토한 근거'],['included','수량에 이미 포함']],redraw:true})}${l.mode==='general'?field('공통 자재 종류',p+'.loss.category',{options:info.material_categories.map(x=>[x.key,x.label]),redraw:true}):''}${l.mode==='general'&&['steel_pipe','stainless_pipe','pvc_pe_pipe'].includes(l.category)?field('설치 환경',p+'.loss.location',{options:['indoor','outdoor']}):''}${['general','specific'].includes(l.mode)?field('적용할 재료할증률(%)',p+'.loss.rate_percent',{type:'number',hint:l.mode==='general'&&l.category?`공통부문 1-3-1 PDF 76~79쪽 · 기본 원문 상한 ${l.location==='indoor'&&['steel_pipe','stainless_pipe','pvc_pe_pipe'].includes(l.category)?10:Number(info.material_categories.find(x=>x.key===l.category)?.cap)*100}%. 개별 규정과 장소를 확인하여 적용률을 입력하세요.`:'개별 품셈과 적용 조건을 대조하세요.'}):''}${['included','specific'].includes(l.mode)?field('개별 품셈 및 원문 근거',p+'.loss.source',{wide:true}):''}${field('할증 검토 사유',p+'.loss.reason',{wide:true})}${field('구매 수량 방식',p+'.rounding.mode',{options:['exact','increment'],redraw:true})}${r.mode==='increment'?field(`구매 단위 크기(${m.unit||'단위'})`,p+'.rounding.increment',{type:'number'}):''}</div><div class="checks spaced">${l.mode==='general'?check('개별 품셈에 별도 할증 규정 없음 확인',p+'.loss.no_specific_rule_confirmed'):''}${check('할증 적용근거 확인',p+'.loss.confirmed')}${check('구매규격 확인',p+'.rounding.confirmed')}</div><hr><div class="grid">${inherited&&supply===inherited?`<p class="hint">품에서 확인한 공급 방식 · ${esc(MATERIAL_SUPPLY.find(([k])=>k===inherited)?.[1])}</p>`:field('자재 공급 방식',p+'.supply',{options:MATERIAL_SUPPLY.filter(([key])=>['purchase','provided','reused','unknown'].includes(key)),redraw:true})}${['provided','reused'].includes(supply)?field('지급·재사용 확인 자료',p+'.supply_source')+field('구매비가 없는 사유 및 별도 처리',p+'.supply_reason',{wide:true}):''}${supply==='reused'?check('기존 자재 재사용과 추가 구매 여부, 정비·가공·운반비의 별도 검토를 확인했습니다.',p+'.reuse_confirmed'):''}</div>${supply==='purchase'?`<h3 class="spaced">적용 가격 후보</h3><p class="hint">등록한 가격 자료에서 검색해 선정하거나, 확인한 견적·가격자료를 직접 입력하세요. 최저가를 자동으로 고르지 않습니다.</p><div class="btns">${action('price-find','가격 자료에서 검색·선정','',`data-index="${i}"`)}</div>${m.price_candidates.some(c=>c.basis==='mass')&&!['kg','t'].includes(m.unit)?`<div class="grid">${field('단위당 중량(kg)',p+'.unit_mass_kg',{type:'number'})}${field('단중 근거',p+'.unit_mass_source')}</div><div class="checks spaced">${check('단중 확인',p+'.unit_mass_confirmed')}</div>`:''}${m.price_candidates.map((x,j)=>priceCandidate(m,p+'.price_candidates.'+j,x,i,j)).join('')}${action('add-price','+ 가격 후보 직접 입력','secondary small',`data-index="${i}"`)}`:''}</section>`}
function materialEntries(){return `<div class="row"><h2>자재 내역</h2>${action('add-material','+ 자재 추가','')}</div><p class="intro">여러 품에서 동일 규격 자재를 사용하는 경우 소요량을 한 자재에 배분하세요.</p>${draft.materials.map(materialLine).join('')||'<div class="empty">등록한 자재 내역 없음</div>'}`;}
function costs(){return title(2,'자재와 직접경비를 확인하세요.','필요 없는 항목도 명시적으로 확인해야 합니다. 단가와 비용 근거가 없으면 미확정으로 유지합니다.')+panel('품목별 확인',draft.items.length?draft.items.map(costItem).join(''):'<p>먼저 품을 추가하세요.</p>')+materialEntries()+bottom('계산 결과 확인');}
function blockers(r){
 const issues=new Map();
 const quantityItems=new Set();
 for(const it of r.items||[]){
  const q=it.quantity_result;if(!q||q.status==='resource_quantity_calculated'||it.direct_quote)continue;
  const index=draftIndex(r,it.item-1),prefix=`items.${index}.`,questions=q.questions||[],reasons=q.blockers||[];
  for(const question of questions){
   const label=`품 ${it.item} · 필수 작업조건: ${question.label}`;
   issues.set(label,{label,item:it.item,step:1,target:prefix+'answers.'+question.key,next:'작업조건 입력'});
  }
  const general=generalIssues(draft.items[index],index,q.general_issues);
  for(const issue of general){
   const label=`품 ${it.item} · ${issue.label}`;
   issues.set(label+'|'+issue.path,{label,item:it.item,step:1,target:issue.path,next:'할증 입력 확인'});
  }
  for(const issue of q.question_issues||[]){
   const label=`품 ${it.item} · ${issue.message}`;
   issues.set(label,{label,item:it.item,step:1,target:prefix+'answers.'+issue.field,next:'작업조건 입력'});
  }
  for(const issue of q.quantity_conflicts||[]){
   const label=`품 ${it.item} · ${issue.message}`;
   issues.set(label,{label,item:it.item,step:1,target:prefix+(issue.invalid?issue.field==='quantity'?'quantity':'answers.'+issue.field:'quantity_conflict'),next:'적용 물량 확인'});
  }
  for(const reason of reasons){
   if(general.some(issue=>reason.includes(issue.message))||q.quantity_conflicts?.some(issue=>issue.message===reason)||
      q.question_issues?.some(issue=>issue.message===reason))continue;
   const label=`품 ${it.item} · ${reason}`;
   issues.set(label,{label,item:it.item,step:1,target:prefix+'work_name',next:/범위|규격|구간/.test(reason)?'규격·적용 범위 확인':'원문·품셈 검토',
    basis:Boolean(draft.items[index]?.phase_group?.phase==='remove'&&insulationParts(draft.items[index])&&/해체|직접비/.test(reason))});
  }
  if(questions.length||reasons.length||general.length)quantityItems.add(it.item);
 }
 for(const k of ['blockers','missing_wages','expense_blockers','material_blockers','quote_blockers'])for(const x of (r[k]||[])){
  const item=typeof x==='string'?Number(/^품 (\d+)/.exec(x)?.[1]):x.item;
  if(quantityItems.has(item)&&(k==='blockers'&&/공량 미확정/.test(x)||k==='expense_blockers'&&x.kind==='quantity'))continue;
  if(k==='expense_blockers'&&x.kind==='quantity'&&(r.blockers||[]).some(y=>y.startsWith(`품 ${item}: `)))continue;
  const label=typeof x==='string'?x:`${item?'품 '+item+' · ':''}${x.role?x.role+' · ':''}${x.material_id?'자재 · ':''}${x.reason||'검토 필요'}`;
  const draftItem=item?draftIndex(r,item-1):null;
  const path=item?`items.${draftItem}.`:'';
  let target=path+'work_name',step=1,next='작업·품셈 확인',view='';
  if(k==='missing_wages'){step=0;target='wage_version_id';next='노임 자료 확인';view='wages'}
  if(k==='blockers'&&r.wage_blockers?.includes(x)){
   step=0;target=x.includes('사유')?'wage_override_reason':'wage_version_id';next='기준일·노임 버전 확인';
   if(!info.wages.length){next='공식 노임 등록';view='wages'}
  }
  if(k==='expense_blockers'&&x.kind!=='quantity'){
   step=2;
   const exp=draft.items[draftItem]?.expense;
   const field=x.kind==='equipment'?'equipment.status':x.kind==='general_tool'?'general_tool.status':
    x.kind==='other'&&exp?.other_status==='entered'&&!exp.review_reason?.trim()?'review_reason':
    x.kind==='manual'&&exp?.lines?.length?`lines.${x.line_index??0}.${x.field||'name'}`:'other_status';
   target=path+'expense.'+field;
   next='별도 경비 확인';
   if(/공식 첨부|산출표.*보류|프로필 개정/.test(x.reason)){view='equipment';next='장비 첨부·개정 확인'}
   else if(/중복|다시 계상/.test(x.reason))next='중복 장비 경비 확인';
  }
  if(k==='material_blockers'){
   step=2;
   const index=draft.materials.findIndex(m=>m.id===x.material_id);
   const material=draft.items[draftItem]?.material;
   target=index>=0?`materials.${index}.${x.reason.includes('규격, 포함')?'scope_confirmed':x.reason.includes('개별 품셈')?'loss.no_specific_rule_confirmed':x.reason.includes('할증 적용 근거')?'loss.confirmed':x.reason.includes('공급 근거')?'supply_source':'name'}`:path+'material.'+(material?.supply_review==='mixed'&&!material?.mix_confirmed?'mix_confirmed':material?.status==='entered'&&!material.reason?.trim()||material?.supply_review==='none'?'reason':material?.status==='entered'&&!material.scope_confirmed?'scope_confirmed':'supply_review');
   if(x.field==='body_quantity'&&item){
    const it=draft.items[draftItem],scope=analysis[it.id]?.material_scope;
    const lines=draft.materials.flatMap((m,i)=>m.allocations.flatMap((a,j)=>a.item_id===it.id?[{a,path:`materials.${i}.allocations.${j}.`}]:[]));
    const line=lines.find(x=>!x.a.role)||lines.find(x=>x.a.role===(scope?.role||'body'))||lines[0];
    if(/기준량|정미 수량·단위/.test(x.reason))target=path+'material.body_quantity';
    else if(x.reason.includes('본체가 필요한지'))target=path+'material.body_need';
    else if(x.reason.includes('여러 가지'))target=path+'material.body_basis';
    else if(line&&x.reason.includes('호칭 규격'))target=line.path.replace(/allocations\.\d+\.$/,'nominal_mm');
    else if(line)target=line.path+(/부족|초과/.test(x.reason)?'quantity':x.reason.includes('할증 전')?'net_quantity':'role');
   }
   next=index>=0?'자재 규격·단가 확인':'자재 필요 여부 확인';
  }
  if(k==='quote_blockers'){target=path+'direct_quote.scope';next='견적 근거·포함 범위 확인'}
  if(!issues.has(label))issues.set(label,{label,item,step,target,next,view,technical:x?.technical});
 }
 return [...issues.values()];
}
function issueList(r,issues){
 const groups=new Map(),other=[];
 const link=(x,i,common='')=>action('focus-issue',x.next,'secondary small',
  `data-index="${i}" data-step="${x.step}" data-path="${attr(x.target)}" data-view="${attr(x.view||'')}" data-common="${common}" ${x.basis?'data-basis="1"':''}`);
 for(const issue of issues){
  const index=issue.item?draftIndex(r,issue.item-1):0,item=issue.item&&draft.items[index];
  const g=workGroup(item);
  if(!g||issue.step!==1){
   other.push(`<li>${esc(issue.label)} ${link(issue,index)}${issue.technical?`<details><summary>기술 정보</summary><small>${esc(issue.technical)}</small></details>`:''}</li>`);
   continue;
  }
  if(!groups.has(g.id))groups.set(g.id,{title:g.title,common:new Map(),individual:[]});
  const group=groups.get(g.id),key=issue.target.split('.').at(-1),valve=Boolean(item.valve_group);
  const label=issue.label.replace(/^품 \d+ · /,'');
  const keys=valve?VALVE_COMMON_KEYS:INSULATION_COMMON_KEYS;
  const kind=valve?'valve':'insulation';
  const value=item.answers[key], inherited=item[kind+'_shared']?.[key];
  if(ruleIdentity(item)&&keys.includes(key)&&(value==null||value===''||sameAnswer(value,inherited))){
   const id=JSON.stringify([g.phase,ruleIdentity(item),key]);
   if(!group.common.has(id)){
    const anchor=draft.items.indexOf(valve?valveAnchor(item):insulationAnchor(item));
    group.common.set(id,{issue:{...issue,target:`items.${anchor}.answers.${key}`},label,index:anchor,phase:g.phase,kind,rows:new Set()});
   }
   group.common.get(id).rows.add(index+1);
  }else{
   group.individual.push(`<li>품 ${index+1} · ${esc(label)} ${link(issue,index)}</li>`);
  }
 }
 return [...groups.values()].map(({title,common,individual})=>
  `<details open><summary>${esc(title)}</summary>${['remove','install'].map(phase=>{
   const entries=[...common.values()].filter(entry=>entry.phase===phase);
   return entries.length?`<h4>${phase==='remove'?'철거':'설치'} 공통 조건</h4><ul>${entries.map(({issue,label,index,rows,kind})=>
    `<li>${esc(label)} · 품 ${[...rows].join(', ')} ${link(issue,index,kind)}</li>`).join('')}</ul>`:'';
  }).join('')}${individual.length?`<h4>규격별 개별 확인</h4><ul>${individual.join('')}</ul>`:''}</details>`).join('')+
  (other.length?`<ul class="compact">${other.join('')}</ul>`:'');
}
function wageFixes(r){
 const missing=(r.missing_wages||[]),maps=draft.role_mappings||[];if(!missing.length&&!maps.length)return '';
 const rows=missing.map(x=>{const w=(r.labor_by_role||[]).find(y=>y.role===x.role)?.wage;
  if(String(x.reason).includes('5개 미만')&&w)return `<li>${esc(`${x.role}(${w.code}) · 표본 부족 노임 ${money(w.krw_per_day)}/일`)} ${action('accept-limited','표본 부족 상태를 확인하고 적용','secondary small',`data-code="${attr(w.code)}"`)}</li>`;
  if(String(x.reason).includes('동일 직종 단가 없음')&&!maps.some(m=>m.source_role===x.role))return `<li>${esc(`${x.role} · 같은 이름의 공표 노임 없음 (자동 대체 안 함)`)} ${action('add-role-map','적용 직종 또는 별도 노임을 근거와 함께 연결','secondary small',`data-role="${attr(x.role)}"`)}</li>`;
  return `<li>${esc(`${x.role} · ${x.reason}`)}</li>`;}).join('');
 const forms=maps.map((m,k)=>`<div class="subpanel"><h3>원문 직종 '${esc(m.source_role)}' 수동 연결</h3><div class="grid">${field('적용 직종 (노임 자료의 직종명 그대로)',`role_mappings.${k}.applied_role`)}${field('또는 별도 노임 (원/일)',`role_mappings.${k}.krw_per_day`,{type:'number'})}${field('연결 근거',`role_mappings.${k}.basis`,{wide:true})}</div><div class="checks">${check('근거를 확인하고 이 연결을 적용',`role_mappings.${k}.confirmed`)}</div>${action('remove-role-map','연결 삭제','danger small',`data-index="${k}"`)}</div>`).join('');
 return panel('노임 미확정 직종 처리',`<ul class="compact">${rows}</ul>${forms}<p class="hint">바꾼 뒤 '다시 계산'을 누르세요. 같은 이름의 공표 노임이 있는 직종은 연결할 수 없습니다.</p>`);
}
function materialPriceReview(rows){
 const prices=rows.filter(x=>x.selected_price||x.price_comparison?.length);
 return prices.length?`<h3>재료 단가 비교</h3>${prices.map(x=>`<p><b>${esc(x.name+' '+x.spec)}</b> · ${x.selected_price?esc(`선택 ${fmt(x.krw_per_unit)} ${x.price_unit} · ${x.price_source_date} · ${x.price_source} · ${x.price_inclusions}`):'적용 단가 미확정'}</p><ul class="compact">${(x.price_comparison||[]).map(c=>`<li>${esc(`${c.source||'출처 미확인'} · ${c.source_date||'기준일 미확인'} · ${fmt(c.krw_per_unit)} ${c.price_unit||''} · ${c.comparable?`선택가 − 후보 ${money(c.applied_minus_this_krw)} (${c.applied_vs_this_percent}%)`:c.reason}`)}</li>`).join('')}</ul>`).join('')}`:'';
}
function excelOutputMode(){
 return '<label class="field"><span>Excel 출력 방식</span><select id="excel-mode"><option value="editable">실무 편집용</option><option value="protected">검증 보존용</option></select></label>';
}
function companyCostInputs(p){
 const m=p+'indirect_material.',a=p+'adjustment.';
 return '<div class="subpanel"><h3>회사 기준 별도 비목</h3><div class="checks">'+check('간접재료비 검토',m+'enabled')+
  check('VAT 전 단수조정 검토',a+'enabled')+'</div>'
  +(get(m+'enabled')?`<h4>간접재료비</h4><div class="grid">${field('요율 적용 대상액',m+'basis',{options:[['material','직접재료비'],['direct','직접공사비 합계']]})}
  ${field('간접재료비 요율 (%)',m+'rate',{type:'number'})}${field('회사 근거와 요율 적용 범위',m+'reason',{wide:true,maxlength:500})}</div>
  <div class="checks">${check('직접재료비와 중복하지 않음을 확인했습니다.',m+'no_overlap')}${check('회사 기준상 기타경비·산안비·일반관리비의 재료비 산정 기초에 포함합니다.',m+'company_material_base')}</div>`:'')
  +(get(a+'enabled')?`<h4>단수조정</h4><div class="grid">${field('감액할 금액 (원, 양수)',a+'reduction',{type:'number'})}
  ${field('단수조정 근거',a+'reason',{maxlength:500})}</div><div class="checks">${check('일반관리비·이윤 산정 후, VAT 계산 전에 공급가액을 감액하는 기준을 확인했습니다.',a+'confirmed')}</div>`:'')+'</div>';
}
const COST_STATUS={automatic:'공식 기준 자동 산정',excluded:'적용 제외',reviewed:'근거 확인',contract:'계약·현장조건 확인',quote:'실비·견적 확인',department:'담당 부서 확인',waiting:'선행 비용 산정 대기',source_hold:'검증 자료 확인 필요',basis:'적용 기준 확인'};
let fullGuideStep=0,fullGuideCache=null;
function publicCostHelp(text,link,label){
 return `<details class="question-help"><summary>원문과 확인할 서류</summary><div class="question-excerpt"><p>${esc(text)}</p><a href="${attr(link)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a></div></details>`;
}
function reviewedTaxFields(path,prefix,label){
 const tax=get(path+prefix+'tax');
 return field(label+' 과세 구분',path+prefix+'tax',{options:[['taxable','전액 과세 10%'],['exempt','면세·비과세'],['mixed','과세·면세 혼합']],redraw:true})+
  field(label+' VAT (원)',path+prefix+'vat',{type:'number',hint:'실제로 면세·비과세이면 0을 입력합니다.'})+
  (tax==='mixed'?field('과세되는 부분의 공급가액 (원)',path+prefix+'taxable_net',{type:'number'}):'')+
  (tax&&tax!=='taxable'||prefix==='contract_'&&get('final_cost.tax')&&get('final_cost.tax')!==tax?
   field('과세 범위와 세액 확인 근거',path+prefix+'tax_basis',{wide:true,maxlength:500}):'');
}
function contractFields(review,planned=false){
 const p='final_cost.facts.',amounts=review?.contract_amounts,pps=info.pps_review;
 const unit=get(p+'safety_contract_kind')==='unit';
 const unitFields=unit?field('현재 설계 범위',p+'unit_scope',{options:[['whole','단가계약 전체'],['work','단가계약 내 개별 작업']],redraw:true})+
  (planned||get(p+'unit_scope')==='work'||get(p+'unit_total_kind')||get(p+'safety_total')?field('단가계약 총계약금액 (VAT 포함·원)',p+'safety_total',{type:'number',hint:'전체 계약에 대해 확인한 계획금액 또는 계약금액을 입력하세요.'})+
   field('총계약금액 출처 구분',p+'unit_total_kind',{options:[['plan','확인한 발주 계획금액'],['contract','확인한 계약금액']]})+
   field('총계약금액 확인 문서·항목과 계약 범위',p+'unit_total_basis',{wide:true,maxlength:500,hint:'계획과 설계에서 포함하는 작업·비목·VAT를 대조하고 금액 차이의 근거를 적으세요.'})+
   check('총계약금액의 문서 근거, 계약 범위, 포함 비목과 VAT를 대조했습니다.',p+'unit_total_confirmed'):''):'';
 const kindField=field(planned?'산안비 계약 방식(계획)':'산안비 계약 방식',p+'safety_contract_kind',{options:[['lump_sum','총액계약'],['unit','단가계약']],redraw:true});
 const lines=draft.materials.map((m,i)=>{
  if((m.supply||inheritedSupply(m))!=='provided')return '';
  const path=`materials.${i}.contract_value.`;
  const quantity=m.allocations.map(a=>`품 ${draft.items.findIndex(it=>it.id===a.item_id)+1} · ${a.quantity} ${m.unit}`).join(' / ');
  return `<div class="subpanel"><h4>${esc(m.name||'지급자재')} · ${esc(m.spec)} · ${esc(quantity)}</h4><p class="hint">${esc(m.supply_source||'')}</p><div class="grid">
  ${field('설치 주체',path+'installer',{options:[['contractor','이 계약의 도급자'],['separate','발주처 또는 별도 업체가 분리 계약으로 직접 설치']],redraw:true})}
  ${field('이 명세 지급 가액 (VAT 제외·원)',path+'net',{type:'number'})}${reviewedTaxFields(path,'','지급 명세')}
  ${get(path+'installer')==='separate'?field('별도 발주 계약과 현재 도급에서 제외한 설치 범위',path+'separate_scope',{wide:true,maxlength:500}):''}
  ${field('지급 가액·설치 주체 확인 문서와 항목',path+'basis',{wide:true,maxlength:500,hint:m.supply_source?'지급 내역에 입력한 문서를 참고하세요.':''})}</div></div>`;
 }).join('');
 if(planned)return `<section class="subpanel"><h3>관급·지급자재 계획과 산안비 계약 방식</h3>
 <p class="hint">현재 설계의 공급가액과 VAT는 직접공사비에서 계산합니다. 단가계약의 산안비 적용 판단에는 전체 계약금액과 범위 근거가 필요합니다. 도급자가 설치할 지급자재는 계획 가액을 입력하세요.</p>
 <div class="grid">${kindField}${unitFields}</div>
 ${lines||'<p class="hint">현재 설계에 배분된 지급자재가 없습니다.</p>'}</section>`;
 return `<section class="subpanel"><h3>산안비·고용보험 계약금액 구성</h3>
 ${publicCostHelp('고용노동부 고시 제2025-11호 제2~4조 및 해설집 3~8쪽, 22쪽, 81~82쪽. 산안비 적용 판단은 도급 공급가액과 부가세, 같은 계약에 공급되는 지급자재 가액과 부가세를 합산합니다. 고용보험 대상 검토는 같은 범위의 부가세 제외 금액을 사용합니다. 실제 산안비는 재료비·직접노무비 기준으로 계산하고 지급재료가 있으면 포함 산정액과 미포함 산정액의 1.2배를 비교합니다.',pps.safety_guide,'고용노동부 해설 및 질의회시집')}
 ${review?.contract_amount_issue?warn(review.contract_amount_issue):''}
 <div class="grid">${field('지급자재를 뺀 도급 공급가액 (원)',p+'contract_net',{type:'number'})}
 ${reviewedTaxFields(p,'contract_','도급 계약')}
 ${field('도급가액·부가세·공사 범위 확인 문서와 항목',p+'contract_amount_basis',{wide:true,maxlength:500})}
 ${kindField}${unitFields}</div>
 ${lines||'<p class="hint">현재 설계에 배분된 지급자재가 없습니다.</p>'}
 ${check('같은 공사 범위의 도급 금액과 지급자재 전체 명세를 대조했고, 지급 가액은 도급 공급가액과 중복되지 않습니다.',p+'contract_amount_confirmed')}
 ${amounts?`<p>현재 범위 총공사금액 ${money(amounts.safety_total)} · 현재 범위 VAT 제외 금액 ${money(amounts.employment_total)}</p>`:''}
 </section>`;
}
function ppsFactFields(key,review){
 const p='final_cost.facts.',choose=(label,k,options)=>field(label,p+k,{options,redraw:true});
 const amount=(label,k)=>field(label,p+k,{type:'number',redraw:k==='safety_total'});
 const docs=(label,k)=>field(label,p+k,{wide:true,maxlength:500});
 if(key==='employment')return choose('시공자의 건설업 등록 여부','employment_contractor',[['registered','등록 건설업자'],['unregistered','건설업자가 아님']])+
  (get(p+'employment_total')?amount('보존된 고용보험 총공사금액 (VAT 제외, 합계와 대조 또는 비우기)','employment_total'):'')+docs('시공자 등록 또는 배정 근거','employment_basis');
 if(key==='environment')return choose('환경보전비 원문 공사 종류','environment_class',[...Object.entries(info.pps_review.environment),['electrical','전기공사 · 표에서 제외'],['telecom','정보통신공사 · 표에서 제외'],['fire','소방시설공사 · 표에서 제외'],['heritage','국가유산 수리 · 표에서 제외'],['reviewed_other','기준표 외 계약조건 · 별도 근거 검토']])+
  docs('환경관리계획 또는 계약상 분류 근거','environment_basis')+check('기존 직접공사비 및 별도 환경 비용과 중복을 확인했습니다.',p+'environment_separate');
 if(key==='subcontract_guarantee')return check('실제 하도급 내역에 지급보증서 발급이 필요함을 확인했습니다.',p+'subcontract_required')+docs('하도급 계약과 보증 근거','subcontract_basis');
 if(key==='rental_guarantee')return choose('발급금액 기준표의 해당 업종','rental_class',[...Object.entries(info.pps_review.rental),['electrical','전기공사 · 표에서 제외'],['telecom','정보통신공사 · 표에서 제외'],['fire','소방시설공사 · 표에서 제외'],['heritage','국가유산 수리 · 표에서 제외']])+
  docs('대여 계약과 공사 업종 확인 문서','rental_basis')+check('실제 건설기계 대여로 지급보증서 발급이 필요합니다.',p+'rental_required');
 if(key==='safety'){
  const safety=review?.safety_applicability;
  const total=safety?.total_krw;
  const bands=info.pps_review.safety_bands[get(p+'safety_class')];
  const basisHelp=bands?publicCostHelp(bands.map(([rate,fixed],i)=>
   `${['5억 원 미만','5억 원 이상 50억 원 미만','50억 원 이상·보건관리자 비대상','50억 원 이상·보건관리자 대상'][i]} ${rate}%${fixed?` + ${money(fixed)}`:''}`).join(' / '),info.pps_review.safety_source,'고용노동부 고시 제2025-11호 별표 1'):'';
  return choose('고시 적용 범위','safety_scope',[['construction','고시 제3조의 건설공사']])+
   (get(p+'safety_contract_kind')!=='unit'&&get(p+'safety_total')?amount('보존된 산안비 총공사금액 (합계와 대조 또는 비우기)','safety_total'):'')+
   docs('고시 적용 범위 확인 문서','safety_basis')+
   choose('완제품 제작·납품 후 설치 포함 여부','safety_finished',[['none','별도 판단할 완제품 없음'],['present','완제품 포함 · 개별 산정 검토']])+
   (total==null||total>=20000000?choose('산안비 별표 5 공사종류','safety_class',Object.entries(info.pps_review.safety))+
    (total>=5000000000?choose('고시별 보건관리자 선임 대상 여부','safety_health',[['not_required','해당 없음 확인'],['required','선임 대상 확인']]):'')+
    check('별도 간접재료비가 없으며, 직접경비와 별도 안전관리비 중복을 확인했습니다.',p+'safety_no_overlap')+basisHelp:'');
 }
 return '';
}
function guidedCostRow(key,row,review){
 const [group,question,documents]=info.pps_review.facts[key];
 const p=`final_cost.rows.${key}.`,kind=get(p+'kind')||'default';
 const needs=row?.amount_krw==null;
 const link=key==='safety'?info.pps_review.safety_source:key==='employment'?info.pps_review.employment_source:key==='site_safety'?info.pps_review.site_safety_source:info.pps_review.notice;
 const label=key==='safety'?'산업안전보건관리비 고시':key==='employment'?'고용·산재보험료징수법 시행령 제2조':key==='site_safety'?'건설공사 안전관리 업무수행 지침':'조달청 원문 기준표';
 const facts=ppsFactFields(key,review);
 const planned=['design','provisional'].includes(get('final_cost.stage'));
 const evidence=planned||get(p+'plan_evidence')!==undefined?field('입력 근거 상태',p+'plan_evidence',{options:[['documented','문서에서 확인'],['assumption','가정값 · 잠정 검토용']]}):'';
 const body=`<p>${esc(question)}</p>${row?.issue?warn(row.issue):''}${publicCostHelp(documents,link,label)}
 ${facts?`<div class="grid">${facts}</div>`:''}${needs||kind!=='default'?`<div class="grid">${field(group==='quote'?'견적·실비 검토 결과':'공식 기준 또는 별도 검토 결과',p+'kind',{value:kind,options:[['default',facts?'위 계약조건으로 공식 기준 확인':'계약조건 확인 중'],['amount','확인한 견적·실비 계상'],['exclude','계약상 적용 제외 근거 확인'],...group==='quote'?[]:[['rate','별도 확인한 공식 요율 적용']]],redraw:true})}
 ${kind==='rate'?field('근거 요율 (%)',p+'rate',{type:'number'}):kind==='amount'?field('별도 계상 금액 (원)',p+'amount',{type:'number'}):''}${kind!=='default'?evidence+field('확인한 문서·해당 조항·판단 사유',p+'reason',{wide:true,maxlength:500})+check('입력값의 적용 범위와 직접비 등과의 중복 여부를 확인했습니다.',p+'scope_reviewed'):''}</div>`:''}`;
 const title=esc(info.final_cost_rows[key]);
 if(needs)return `<section class="subpanel"><h3>${title}</h3>${body}</section>`;
 const summary=[title,COST_STATUS[row.review_status],row.rate?`${row.rate}%`:'',money(row.amount_krw)].filter(Boolean).join(' · ');
 return `<details class="subpanel" data-keep="pps-${key}" ${openSections.has('pps-'+key)?'open':''}><summary>${summary}</summary><p>${esc([row.basis_label,row.source,row.reason].filter(Boolean).join(' · '))}</p>${body}</details>`;
}
const ASSUMPTION_LABELS={employment_contractor:'시공자의 건설업 등록 여부',safety_class:'산안비 공사종류',safety_finished:'완제품 포함 여부',environment_class:'환경보전비 공사 종류',rental_required:'건설기계 대여 지급보증 필요',subcontract_required:'하도급 지급보증 필요'};
const DERIVATION_STATUS={unique:'구간 일치 확인',multiple:'구간 후보 둘 이상 · 확정 불가',none:'일치하는 구간 없음 · 확정 불가',incomplete:'입력 미완료 · 구간 판정 대기',unstable:'재계산 불일치 · 확정 불가'};
function stageResult(last,review){
 const stage=last.stage||'contract',d=last.derivation,pv=last.provisional;
 const candidateStates={consistent:'일치',outside:'계산 결과가 구간 밖',inapplicable:'공식 자동 요율로 대조해 구간 밖',incomplete:'정보 부족·검토 대기'};
 const derived=d?`<p class="hint">프로그램 구간 비교 · ${esc(DERIVATION_STATUS[d.status]||d.status)} · 계획 적용 근거 ${d.basis_confirmed?'확인 입력됨':'미확인'}. ${esc(d.note)}</p><details><summary>구간 후보 ${d.candidates.length}개 보기</summary><ul class="compact">${d.candidates.map(c=>`<li>${esc(money(c.from))} 이상${c.to==null?'':` ~ ${esc(money(c.to))} 미만`} · ${esc(candidateStates[c.outcome]||'검토 대기')} · 공급가액 ${esc(money(c.subtotal_krw))}</li>`).join('')}</ul></details>`:'';
 const a=last.safety_applicability;
 const u=last.unit_total_comparison;
 const comparison=u?`<p>단가계약 전체 금액 대조 (VAT 포함) · 근거 총액 ${esc(money(u.planned_krw))} · 설계 비교액 ${esc(money(u.design_krw))}</p>${u.conflict?warn(a.issue):''}`:'';
 const safety=a?`<p>산안비 적용 여부 ${a.applies===true?'대상':a.applies===false?'2천만 원 기준 미달':'미확정'} · 적용 판단 금액 ${esc(money(a.total_krw))}${a.applies===true?` · 계상 대상액(지급자재 제외 기초) ${esc(money(last.rows.find(r=>r.key==='safety')?.fixed_base_krw))}`:''}</p>`:'';
 if(stage==='provisional'&&pv){
  const range=pv.range_krw?`<p>구간별 비교 범위 ${esc(money(pv.range_krw[0]))} ~ ${esc(money(pv.range_krw[1]))}</p>`:'';
  const list=(items,render)=>items.length?`<ul class="compact">${items.map(render).join('')}</ul>`:'';
  return derived+comparison+safety+`<div class="total"><b>잠정 총액 (확정 아님)</b><strong id="full-total">${esc(money(pv.total_krw))}</strong></div>${range}<p>계산된 부분 합계(VAT 제외·가정 포함 가능) ${esc(money(pv.known_amount_krw))} · 미확정 ${pv.unresolved.length}개 비목</p>`+
   (pv.assumptions.length?`<p><b>가정값</b></p>${list(pv.assumptions,a=>`<li>${esc(ASSUMPTION_LABELS[a.key]||a.key)} · ${esc(String(a.value))} · ${esc(a.reason)}</li>`)}`:'')+warn(pv.note);
 }
 return derived+comparison+safety+`<div class="total"><b>${stage==='design'?'발주 전 설계 전체 공사비':'전체 공사비'}</b><strong id="full-total">${esc(money(review?.total_krw))}</strong></div>`+(stage==='design'&&review?.total_krw!=null?notice('발주 전 설계용 검토 결과입니다. 입찰공고·계약정보를 확인한 결과나 법적 승인이 아닙니다.'):'');
}
function guidedFullCost(review){
 const p='final_cost.',labels=['적용 기준과 계약정보','계약·현장조건','실비·견적','전체 공사비 확인'];
 if(review)fullGuideCache={id:draft.design_id,review};
 const last=review||((fullGuideCache?.id===draft.design_id)?fullGuideCache.review:null);
 const rows=new Map((last?.rows||[]).map(row=>[row.key,row]));
 const group=fullGuideStep;
 const choose=(label,key,options)=>field(label,p+key,{options,redraw:true});
 let body='';
 const stage=get(p+'stage')||'contract',planned=stage!=='contract';
 const stageHelp={design:'발주 전 설계의 공급가액을 구하고 조달청 요율 구간과 비교합니다. 검토 완료에는 적용할 구간 산정 방법의 공식 또는 회사 기준을 확인해야 합니다.',
  provisional:'확정되지 않은 조건을 가정해 예상 공사비를 검토합니다. 가정값과 미확정 사유가 표시되며 승인과 확정 Excel 출력은 할 수 없습니다.',contract:'입찰공고와 계약정보가 확인된 뒤 산정합니다. 공고 추정금액과 계약금액 구성을 검증합니다.'}[stage];
 const stageSelect=field('업무 단계',p+'stage',{options:Object.entries(info.stages),redraw:true,value:stage});
 if(group===0)body=`<p>${esc(draft.title)} · ${esc(draft.trades.join(', '))} · 설계기준일 ${esc(draft.design_date)}</p>${stageSelect}${notice(stageHelp)}`+(planned?`
  <div class="grid">${choose('선택한 조달청 기준표','trade',Object.entries(info.final_cost_trades))}${choose('계획 계약상 공사 구분','contract_type',Object.entries(info.contract_types))}${field('계획 공사기간 (일)',p+'days',{type:'number'})}${choose('원 단위 처리','rounding',[['floor','절사'],['half_up','반올림']])}${field('적용한 계획 조건과 기준 (내부 방침·설계 기준)',p+'pps_basis',{wide:true,maxlength:500,hint:'아직 없는 입찰공고 문서명이나 계약 번호를 쓰지 않습니다.'})}</div>${check(`설계기준일 ${draft.design_date}에 적용할 조달청 요율표와 계획 조건을 확인했습니다.`,p+'pps_scope_confirmed')}${contractFields(review,true)}`:`${publicCostHelp('기계설비 공사는 발주기관의 입찰공고·원가계산서에서 적용한 건축·토목·조경 기준표를 확인합니다. 공고의 추정금액은 추정가격·추정 VAT·도급자 설치 관급 예정액의 합계입니다. 아직 근거가 없는 금액은 빈칸으로 두고 초안을 저장할 수 있습니다.',info.pps_review.notice,'조달청 2026-04-13 공고와 첨부')}
  ${get(p+'workflow')!=='guided-v1'?notice('이전 초안의 값을 불러왔습니다. 새 전체 공사비 승인에는 공고·계약금액 구성과 비목을 다시 확인해야 합니다.'):''}
  ${review?.estimate_issue?warn(review.estimate_issue):''}
  <div class="grid">${choose('선택한 조달청 기준표','trade',Object.entries(info.final_cost_trades))}${choose('계약상 공사 구분','contract_type',Object.entries(info.contract_types))}${field('입찰공고일',p+'notice_date',{type:'date'})}${field('공사기간 (일)',p+'days',{type:'number'})}${field('추정가격 (VAT 제외·원)',p+'estimated_price',{type:'number'})}
  ${reviewedTaxFields(p+'facts.','estimate_','입찰공고 추정가격')}${field('공고의 도급자 설치 관급 예정액 (원)',p+'facts.estimate_furnished',{type:'number'})}
  ${field('공고에 기재된 추정금액 (원)',p+'estimated_amount',{type:'number'})}${choose('원 단위 처리','rounding',[['floor','절사'],['half_up','반올림']])}${field('요율표 적용 문서와 분류 근거',p+'pps_basis',{wide:true,maxlength:500})}</div>${check('입찰공고·계약자료의 기준표, 구분과 계약 금액을 대조했습니다.',p+'pps_scope_confirmed')}${contractFields(review)}`);
 if(group===1||group===2){
  const keys=Object.entries(info.pps_review.facts).filter(([,fact])=>group===1?fact[0]!=='quote':fact[0]==='quote').map(([key])=>key);
  body=keys.sort((a,b)=>Number(rows.get(a)?.amount_krw!=null)-Number(rows.get(b)?.amount_krw!=null))
   .map(key=>guidedCostRow(key,rows.get(key),last)).join('');
 }
 if(group===3){
  const assumable=Object.entries(ASSUMPTION_LABELS).filter(([key])=>{const v=get(p+'facts.'+key);return v!==undefined&&v!==null&&v!==''});
  const savedAssumptions=Object.entries(get(p+'assumptions')||{}).filter(([,reason])=>reason);
  const assumptions=stage==='provisional'||savedAssumptions.length?`<section class="subpanel"><h3>가정값 표시</h3><p class="hint">다음 단계에서 검토를 완료하려면 실제 근거를 확인해 입력한 뒤 해당 가정 사유를 비우세요.</p><div class="grid">${(stage==='provisional'?assumable:savedAssumptions.map(([key])=>[key,ASSUMPTION_LABELS[key]||key])).map(([key,label])=>field(label+' · 가정 사유',p+'assumptions.'+key,{wide:true,maxlength:300})).join('')||'<p class="hint">앞 단계에서 답한 항목이 아직 없습니다.</p>'}</div></section>`:'';
  const bandBasis=planned?field('구간 산정 방법을 확인한 공식·회사 문서명, 버전 및 조항',p+'band_basis',{wide:true,maxlength:500})+check('이 설계에 적용할 구간 산정 방법과 근거를 확인했습니다.',p+'band_confirmed'):'';
  body=`<div class="grid">${choose('부가가치세 구분','tax',[['taxable','표준 과세 10%'],['exempt','면세·비과세']])}${get(p+'tax')==='exempt'?field('면세·비과세 근거',p+'tax_reason',{wide:true,maxlength:500}):''}${field(stage==='provisional'?'검토 감독자 (선택)':'검토 감독자',p+'reviewer',{maxlength:100})}${bandBasis}</div>${assumptions}${stage==='provisional'?'':check(stage==='design'?'계획 조건·요율 근거와 직접비·별도비용 중복 여부를 확인했습니다. 이 결과는 공고·계약 전 설계용 검토입니다.':'계약조건·요율 근거와 직접비·별도비용 중복 여부를 확인했습니다.',p+'confirmed')}`;
 }
 const fields=last?.rows?.length?`<div class="table-wrap"><table><thead><tr><th>비목</th><th>검토 상태</th><th>요율</th><th>금액</th><th>확인 사항</th></tr></thead><tbody>${last.rows.map(r=>`<tr><td>${esc(r.label)}</td><td>${esc(COST_STATUS[r.review_status]||'검토 필요')}</td><td>${esc(r.original_rate?`${r.original_rate}%`:r.rate?`${r.rate}%`:'—')}</td><td>${esc(money(r.amount_krw))}</td><td>${r.issue?esc(r.issue)+' '+action('pps-focus','입력란으로 이동','secondary small',`data-value="${attr(r.key)}"`):''}<details><summary>산식과 적용 근거</summary>${esc([r.basis_label,r.source,r.reason].filter(Boolean).join(' · '))}</details></td></tr>`).join('')}</tbody></table></div>`:'';
 const overview=last?`<p>${review?'계산 결과':'이전 계산 결과 · 현재 입력으로 다시 계산하세요.'} · 공급가액 ${esc(money(last.subtotal_krw))} · VAT ${esc(money(last.vat_krw))}</p>${stageResult(last,review)}${last.blockers.filter(message=>!last.rows.some(row=>row.issue===message)).map(warn).join('')}${fields}`:'';
 return panel('조달청 기준 전체 공사비',`<nav class="btns">${labels.map((label,i)=>action('pps-step',label,i===group?'primary':'secondary',`data-value="${i}" aria-current="${i===group?'step':'false'}"`)).join('')}</nav><h3>${labels[group]}</h3>${body}<div class="btns spaced">${group===3?action('preview','현재 조건으로 전체 공사비 계산','primary'):action('pps-step','검토하고 다음','primary',`data-value="${group+1}"`)}${action('preview','현재 조건 미리 계산')}${choose('공사비 산정 범위','mode',[['pps','조달청 기준'],['company','회사 기준'],['direct','직접공사비만']])}</div>${overview}`);
}
function fullCostPanel(review){
 const p='final_cost.',mode=get(p+'mode');
 const selector=field('공사비 산정 범위',p+'mode',{options:[['direct','직접공사비만'],...(mode==='pps'?[['pps','저장된 조달청 비목 검토']]:[]),['company','회사 기준으로 전체 공사비 검토']],value:mode||'direct',redraw:true});
 if(mode==='pps')return guidedFullCost(review);
 if(!mode||mode==='direct')return panel('전체 공사비 검토',action('pps-start','조달청 기준 질문 시작','primary')+selector);
 const fixedRows=mode==='pps'?info.pps_fixed_rows:[];
 const options=Object.entries(info.final_cost_rows).filter(([key])=>key!=='vat'&&!fixedRows.includes(key)).map(([key,label])=>{
  const q=p+'rows.'+key+'.', kind=get(q+'kind')||'default';
  const original=review?.rows.find(r=>r.key===key)?.original_rate;
  return `<div class="grid full-cost-row">${field(label+(original?` (기준 ${original}%)`:''),q+'kind',{value:kind,options:[['default','기준 적용'],['rate','근거 요율 입력'],['amount','근거 금액 입력'],['exclude','적용 제외 확인']],redraw:true})}${kind==='rate'?field('적용 요율 (%)',q+'rate',{type:'number'}):kind==='amount'?field('적용 금액 (원)',q+'amount',{type:'number'}):''}${kind==='default'?'':field('출처와 변경·제외 사유',q+'reason',{maxlength:500})}</div>`;
 }).join('');
 const oldVat=get(p+'rows.vat');
 const vatOverride=oldVat!==undefined&&(!oldVat||typeof oldVat!=='object'||Array.isArray(oldVat)||
  (Object.hasOwn(oldVat,'kind')&&oldVat.kind!=='default'));
 const vatNotice=vatOverride?warn('이 초안의 이전 부가가치세 변경 기록을 초기화한 뒤 과세 구분을 확인하세요.')+
  action('clear-vat-override','이전 부가가치세 변경 기록 초기화'):'';
 const fixedAmounts=Object.entries(get(p+'rows')||{}).filter(([key,row])=>key!=='vat'&&row?.kind==='amount'&&!fixedRows.includes(key));
 const amountNotice=fixedAmounts.length?warn('직접공사비가 바뀌면 다음 고정 금액의 근거와 중복 여부를 다시 확인한 뒤 승인하세요. '+fixedAmounts.map(([key])=>info.final_cost_rows[key]).join(' · ')):'';
 const ppsNotice=mode==='pps'?notice('지원 공종은 건축·토목·조경입니다. 통신·소방공사는 적용 근거를 확인한 건축·토목 표를 선택하세요. 일반관리비와 이윤은 공식 요율로 계산하며 회사 기준 간접재료비 설정은 적용하지 않습니다.')
  +(fixedRows.some(key=>{const kind=get(p+'rows.'+key+'.kind');return kind!==undefined&&kind!=='default'})?
    warn('이전 일반관리비·이윤의 수동 변경 기록을 초기화하세요.')+action('clear-pps-rates','이전 일반관리비·이윤 변경 기록 초기화'):''):'';
 const checks=mode==='pps'?`<div class="grid">${field('적용 공종',p+'trade',{options:Object.entries(info.final_cost_trades),redraw:true})}${field('계약상 공사 구분',p+'contract_type',{options:Object.entries(info.contract_types),placeholder:'확인 필요',redraw:true})}${field('입찰공고일',p+'notice_date',{type:'date'})}${field('공사기간 (일)',p+'days',{type:'number'})}${field('추정가격 (VAT 제외·원)',p+'estimated_price',{type:'number'})}${field('추정금액 (원)',p+'estimated_amount',{type:'number'})}</div><div class="checks">${check('입찰공고·계약서에서 조달청 적용 근거와 공종·공사 구분·기간·금액을 확인했습니다.',p+'pps_scope_confirmed')}</div>`:`<div class="grid">${field('회사 기준 문서명·버전·근거',p+'company_basis',{wide:true,maxlength:500})}</div>`;
 const outcome=review?`<p class="hint">${esc(review.version)} · 공종 ${esc(review.trade||'회사 기준')}${review.contract_type?' · '+esc(review.contract_type):''} · 검토자 ${esc(review.reviewer||'미확인')}</p>${review.blockers.length?`<ul class="compact">${review.blockers.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}<p>${Object.hasOwn(review,'subtotal_before_adjustment_krw')?'단수조정 전 '+esc(money(review.subtotal_before_adjustment_krw))+' · ':''}공급가액 ${esc(money(review.subtotal_krw))} · VAT ${esc(money(review.vat_krw))}</p><div class="total"><b>전체 공사비 합계</b><strong id="full-total">${esc(money(review.total_krw))}</strong></div><details data-keep="full-cost-breakdown" ${openSections.has('full-cost-breakdown')?'open':''}><summary>비목별 산정 내역과 검토 근거</summary><div class="table-wrap"><table><thead><tr><th>비목</th><th>산정 기준</th><th>대상액</th><th>원요율</th><th>적용 요율</th><th>금액</th><th>근거와 검토 사유</th></tr></thead><tbody>${review.rows.map(x=>`<tr><td>${esc(x.label)}</td><td>${esc(x.basis_label||'별도 확인')}</td><td>${esc(money(x.base_krw))}</td><td>${esc(x.original_rate?x.original_rate+'%':'—')}</td><td>${esc(x.rate?x.rate+'%':x.kind==='exclude'?'제외':'—')}</td><td>${esc(money(x.amount_krw))}</td><td>${esc([x.source,x.reason].filter(Boolean).join(' · '))}</td></tr>`).join('')}</tbody></table></div>${review.attachment_sha256?`<p class="hint source-fingerprint">기준 첨부 SHA-256 ${esc(review.attachment_sha256)}</p>`:''}</details>`:'';
 return panel('전체 공사비 검토',outcome+selector+`<p class="hint">2026-04-13 입찰공고분부터 확인한 조달청 건축·토목 표입니다. 회사 공사에는 적용 근거를 확인하세요. 직접공사비에 들어간 비용은 다시 계상하지 마세요.</p>`+checks+ppsNotice+(mode==='company'?companyCostInputs(p):'')+`<div class="grid">${field('원 단위 처리',p+'rounding',{options:[['floor','절사'],['half_up','반올림']]})}${field('부가가치세 구분',p+'tax',{options:[['taxable','표준세율 과세 (10%)'],['exempt','면세·비과세 (근거 필요)']],redraw:true})}${get(p+'tax')==='exempt'?field('면세·비과세 근거',p+'tax_reason',{wide:true,maxlength:500}):''}${field('검토 감독자',p+'reviewer',{maxlength:100})}</div>${vatNotice}${amountNotice}<details data-keep="full-cost-rows" ${openSections.has('full-cost-rows')?'open':''}><summary>일반 비목별 요율·금액·적용 제외 검토</summary>${options}</details><div class="checks">${check('근거, 적용 조건, 직접비와의 중복 및 원 단위 처리를 확인했습니다.',p+'confirmed')}</div><div class="btns">${action('preview','전체 공사비 다시 계산')}</div>`);
}
function itemAmounts(r,index){
 const row=r.item_costs[index];
 const display=(kind,amount)=>row.missing.includes(kind)?amount?`${money(amount)} 확인됨 · 일부 미확정`:'미확정':money(amount);
 return [display('labor',row.labor),display('material',row.purchase+row.misc+row.quote_material),display('expense',row.tool+row.other_expense),row.reasons.length?row.known?`${money(row.known)} 확인됨 · 소계 미확정`:'미확정':money(row.known)];
}
function itemCostDetails(r,index){
 const n=index+1,row=r.item_costs[index];
 const costs=[...(r.misc_material_rows||[]).filter(x=>x.item===n).map(x=>['잡재료비',x,x]),...r.expense_rows.filter(x=>x.item===n&&x.kind==='standard_labor_percentage').map(x=>[x.name,x.basis,x])];
 const names=['별도 신규 구매 자재비','별도 직접경비'];
 const labels=names.map((name,i)=>[name,null,{amount_krw:[row.purchase,row.other_expense][i]}]);
 const amounts=[...labels,...costs];
 return `<ul class="compact">${amounts.map(([name,basis,x])=>`<li>${esc(name)} · ${basis?`해당 노무비 ${esc(fmt(Number(basis.labor_base_krw)))}원 × ${esc(fmt(Number(basis.rate)*100))}% = `:''}${esc(!basis&&!x.amount_krw&&row.missing.includes(name===names[0]?'material':'expense')?'미확정':money(x.amount_krw))}${x.source?`<details><summary>원문 근거</summary>${esc(x.source)}${pageButtons(x.source_pdf_pages||[])}</details>`:''}</li>`).join('')}</ul>${row.reasons.length?warn(row.reasons.join(' / ')):''}`;
}
const ITEM_MONEY_HEADERS=['노무비','재료비','경비','직접공사비 소계'];
function itemCostTable(r){
 return table(['작업·적용 품셈','적용 물량',...ITEM_MONEY_HEADERS],r.items.map((it,i)=>{
  const q=it.quantity_result;
  const title=q.code?`${q.division} ${q.standard_title}`:it.direct_quote?'직접견적':'미확정';
  const details=q.resources?.length?workAnalysisSummary({result:q}):'';
  const shown=appliedQuantity(q);
  return tr([`<strong>${esc(it.work_name)}</strong><small class="block">${esc(title)}</small><details><summary>공량·비용 근거</summary>${details}${ruleProvenance(q.rule_provenance)}${itemCostDetails(r,i)}${action('edit-result-item','물량·조건 보기','secondary small',`data-index="${draftIndex(r,i)}"`)}${pageButtons(q.source_pdf_pages||[])}</details>`,esc(shown||'—'),...itemAmounts(r,i).map(esc)]);
 }));
}
let estimateTimer,estimateState;
function scheduleEstimate(){
 clearTimeout(estimateTimer);
 if(!$('wiz-estimate')||page||!wizardVisible())return;
 estimateTimer=setTimeout(async()=>{
  const slot=$('wiz-estimate'),it=draft.items[selected],revision=draftRevision,index=selected,sourceDraft=draft;
  const scope=wiz.stage==='cost'?'direct':'labor';
  if(!slot||!it||it.exclusion_reason||!draft.items.every(item=>item.exclusion_reason||item.work_name.trim())||!analysis[it.id]?.result.resources.length||analyzedInputs.get(it)!==analysisInput(it))return;
  const renderEstimate=state=>{
   const el=$('wiz-estimate');if(!el||draft!==sourceDraft||draftRevision!==revision||selected!==index||page)return;
   if(state.error){el.innerHTML=notice(`비용 미리보기 · ${state.error}`);return;}
   const r=state.result,k=r.draft_item_indices?r.draft_item_indices.indexOf(index):index;
   el.innerHTML=scope==='labor'?
    panel('직접노무비 미리보기',table(['이 품의 직접노무비'],[tr([esc(itemAmounts(r,k)[0])])])+
      (r.item_costs[k]?.missing.includes('labor')?warn(r.items[k].quantity_result.blockers.join(' / ')||'직접노무비 미확정'):'')):
    panel('비용 미리보기',table(ITEM_MONEY_HEADERS,[tr(itemAmounts(r,k).map(esc))])+itemCostDetails(r,k));
  };
  if(estimateState?.draft===draft&&estimateState.revision===revision&&estimateState.scope===scope){renderEstimate(estimateState);return;}
  const {final_cost,...prepared}=draft;
  try{
   const result=await api('preview',{draft:prepared,scope});
   if(draft!==sourceDraft||draftRevision!==revision)return;
   estimateState={draft,revision,result,scope};renderEstimate(estimateState);
  }catch(error){renderEstimate({error:error.message});}
 },350);
}
function result(directOnly=false){let base=wizardVisible()?'':title(3,'설계 결과를 검토하세요.','원문 기준 공량과 확인된 단가로 계산합니다. 모든 항목이 확인되어야 직접공사비가 표시됩니다.');if(!preview)return base+panel('계산 실행',`<p>품 ${draft.items.length}개 · 자재 ${draft.materials.length}개</p>${action('preview',directOnly?'직접공사비 계산':'다시 계산','')}`)+(directOnly?'':fullCostPanel())+(wizardVisible()?'':bottom());
 const r=preview,issues=blockers(r),full=directOnly?null:r.final_cost;
 const fullStatus=full?.stage==='provisional'?'잠정 검토':r.approval_receipt?'감독자 검토 승인 기록 있음':r.review_receipt?'Excel 출력 승인 필요':'산정 근거 검토 필요';
 const summary=`<section class="cost-overview" aria-label="공사비 요약"><p class="warning stale-result-note" role="status">입력이 변경되었습니다. 현재 금액을 보려면 다시 계산하세요.</p><div class="summary-totals"><div class="summary-amount"><span>직접공사비</span><strong id="grand-total">${esc(money(r.direct_construction_total_krw))}</strong><small>간접공사비·VAT 제외 · 기술 검증용</small></div>
 <div class="summary-amount"><span>${full?.stage==='provisional'?'잠정 총공사비':'총공사비'}</span><strong>${full?esc(money(full.stage==='provisional'?full.provisional?.total_krw:full.total_krw)):'검토 전'}</strong><small>${full?esc(fullStatus):'직접공사비 검토 후 산정'}</small>${full?`<small>공급가액 ${esc(money(full.subtotal_krw))} · VAT ${esc(money(full.vat_krw))}</small>`:''}</div></div>
 <div class="totals">${[['직접재료비',r.material_cost_krw],['직접노무비',r.direct_labor_krw],['직접경비',r.direct_expense_krw]].map(([k,v])=>`<div class="metric"><small>${k}</small><b>${esc(money(v))}</b></div>`).join('')}</div></section>`;
 const controls=r.standard_application?.status==='comparison'?notice('현재 판본 비교 검토 결과입니다. 화면에서 공량과 확인된 비용을 검토할 수 있습니다.'):`<div class="toolbar result-actions">${action(wizardVisible()?(directOnly?'wiz-cost':'wiz-direct'):'back','이전 단계')}<div class="btns">${excelOutputMode()}${action('preview','다시 계산')}${action('export',r.direct_construction_total_krw===null?'미확정 검토용 Excel 출력':'직접공사비 Excel 출력','primary')}${directOnly?(r.direct_construction_total_krw===null?'':action('wiz-full','다음 · 전체 공사비 검토','secondary')):r.final_cost?.stage==='provisional'?action('export-provisional','잠정 검토용 Excel 출력',''):r.approval_receipt?action('export-full',r.final_cost?.stage==='design'?'발주 전 설계 Excel 출력':'전체 공사비 Excel 출력',''):r.review_receipt?action('approve-full-cost',r.final_cost?.stage==='design'?'설계 검토 확인 및 발주 전 설계 Excel 승인':'현재 결과 확인 및 전체 Excel 승인',''):''}</div></div>`;
 return base+summary+controls+`<div class="btns">${action('wiz-labor','직접노무비 확인·Excel 출력')}</div>`+mixedScaffold(r)+duplicateReview(r)+
 (issues.length?panel(`미확정 · 확인할 사항 ${issues.length}건`,issueList(r,issues)+`${warn('제시된 조건과 단가를 확인한 뒤 다시 계산하세요. 검토용 Excel에는 미확정 사유가 표시됩니다.')}`):notice('검증된 품셈과 입력 범위에서 사용한 시험용 산출 결과입니다. 공식 설계 승인 및 최신 자료 검증은 별도로 진행합니다.'))+
 excludedResults(r)+(directOnly?'':fullCostPanel(full))+`<details class="result-breakdown" data-keep="direct-cost-breakdown" ${openSections.has('direct-cost-breakdown')?'open':''}><summary>직접공사비 세부 내역</summary>`+panel('품목별 직접공사비',itemCostTable(r)+`<p class="hint">공유 자재비는 검토한 품별 소요량에 따라 배분합니다. 공통 직종의 원 단위 금액 차이는 품 순서에 따라 반영합니다.</p>`)+
 panel('직종별 노무비',`<div class="table-wrap"><table><thead><tr><th>직종</th><th>공량(인·일)</th><th>단가(원/일)</th><th>금액</th></tr></thead><tbody>${r.labor_by_role.map(x=>`<tr><td>${esc(x.role)}</td><td class="num">${esc(fmt(x.days))}</td><td class="num">${esc(money(x.wage?.krw_per_day))}</td><td class="num">${esc(money(x.amount_krw))}</td></tr>`).join('')}</tbody></table></div><p class="hint">${esc(r.wage_source?.title||'노임단가 미확정')} · 적용일 ${esc(r.wage_source?.effective_date||'미확정')} · 버전 ${esc(String(r.wage_version_id||'미확정').slice(0,12))}</p>`)+wageFixes(r)+
 panel('재료비 상세',r.material_rows.length?`<div class="table-wrap"><table><thead><tr><th>자재</th><th>공급 방식</th><th>소요량</th><th>구매량</th><th>금액</th></tr></thead><tbody>${r.material_rows.map(x=>`<tr><td>${esc(x.name+' '+x.spec)}</td><td>${esc(MATERIAL_SUPPLY.find(([key])=>key===x.supply)?.[1]||'확인 필요')}</td><td class="num">${esc(fmt(x.input_quantity)+' '+x.unit)}</td><td class="num">${x.supply==='purchase'?esc(fmt(x.procurement_quantity)+' '+x.unit):'—'}</td><td class="num">${esc(money(x.amount_krw))}</td></tr>`).join('')}</tbody></table></div>`:`<p class="muted">${r.material_cost_krw===null?'자재 검토 미확정':r.material_cost_krw===0?'신규 구매·지급 자재 없음 · 0원 확정':'별도 등록한 구매·지급 자재 없음'}</p>`)+materialPriceReview(r.material_rows)+((r.misc_material_rows||[]).length?`<p><b>잡재료비 (원문 인력품 요율, 재료비)</b></p><ul class="compact">${r.misc_material_rows.map(x=>`<li>${esc(`${x.item}번 품 · 인력품 ${money(Math.round(Number(x.labor_base_krw)))} × ${x.rate} = ${money(x.amount_krw)}`)}</li>`).join('')}</ul>`:'')+
 panel('직접경비 상세',r.expense_rows.length?`<div class="table-wrap"><table><thead><tr><th>경비 항목</th><th>근거</th><th>금액</th></tr></thead><tbody>${r.expense_rows.map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(x.source||'')}</td><td class="num">${esc(money(x.amount_krw))}</td></tr>`).join('')}</tbody></table></div>`:`<p class="muted">${r.direct_expense_krw===null?'직접경비 검토 미확정':'별도 등록한 직접경비 없음'}</p>`)+
 `</details><details class="result-breakdown" data-keep="excel-output-help" ${openSections.has('excel-output-help')?'open':''}><summary>Excel 출력 방식 안내</summary><p>실무 편집용은 수식·문구·서식을 바꿀 수 있습니다. 검증 보존용은 파란 입력셀만 편집할 수 있고 Excel의 검토 메뉴에서 시트 보호를 해제할 수 있습니다. Excel에서 바꾼 내용은 원본 DB에 반영되지 않으며 재검토가 필요합니다.</p></details>`;}
function invalidateCosts(it){
 it.expense.other_status='unknown';it.material.status='unknown';delete it.expense.general_tool;
 delete it.expense.none_confirmed;delete it.material.none_confirmed;
 delete it.material.scope_confirmed;delete it.material.mix_confirmed;delete it.material.supply_review;
 for(const c of [...(it.expense.lines||[]),...Object.values(it.expense.standard_costs||{}),it.expense.equipment].filter(Boolean)){
  c.confirmed=false;c.no_overlap=false;
 }
 for(const m of draft.materials)if(m.allocations.some(a=>a.item_id===it.id))m.scope_confirmed=false;
}
function standardSelection(it){
 const facts=['work_name','work_target','scaffold_kind','coating_kind','coating_method','facility_scope'].map(k=>it[k]??null);
 const choice=['rule_key','rule_id','rule_revision','pilot_standard'].map(k=>it.answers[k]??null);
 if(!choice.some(x=>x!==null)&&!it.review_standard)return null;
 if(it.answers.pilot_standard==='scaffold')choice.push(it.answers.method??null);
 return [draft.document_hash||info.source.sha256,facts,choice,it.review_standard??null];
}
function invalidateItem(i,clear=false,quantityKeys=null){
 const it=draft.items[i];if(!it)return;
 delete analysis[it.id];analyzedInputs.delete(it);itemsToRestore.delete(it);clearTimeout(answerTimers.get(it));
 if(clear){
  delete it.valve_common;delete it.valve_shared;
  delete it.insulation_common;delete it.insulation_shared;
  const {general_conditions,general_guided,special,work_scope}=it.answers;
  it.answers={};
  for(const [k,v] of Object.entries({general_conditions,general_guided,special,work_scope}))if(v!==undefined)it.answers[k]=v;
  if(general_conditions)for(const scope of Object.values(general_conditions))scope.confirmed=false;
  if(general_guided)invalidateGuided(i);
  delete it.review_standard;delete it.standard_selection;delete it.expense.standard_costs;
 }
 else{
  for(const k of quantityKeys||['install_m2','remove_m2','quantity_m','same_quantity','rule_qty','install_qty','remove_qty'])delete it.answers[k];
  invalidateGuided(i);for(const scope of Object.values(it.answers.general_conditions||{}))scope.confirmed=false;
 }
 if(itemEdit&&!clear)invalidateQuantityCosts(it);
 else invalidateCosts(it);
 markDirty();
}
function invalidateQuantityCosts(it){
 it.material.scope_confirmed=false;
 for(const line of draft.materials)if(line.allocations.some(a=>a.item_id===it.id))line.scope_confirmed=false;
 for(const line of [...it.expense.lines,...Object.values(it.expense.standard_costs||{}),it.expense.equipment].filter(Boolean)){
  line.confirmed=false;line.no_overlap=false;
 }
}
function renameForSearch(it,name){
 const previous=it.standard_selection?.[1]?.[0]??it.scope_work_name, index=draft.items.indexOf(it);
 const compact=value=>String(value??'').normalize('NFKC').replace(/\s+/g,'').toLowerCase();
 it.work_name=name;
 if(it.standard_selection&&compact(previous)===compact(name)){
  it.standard_selection=standardSelection(it);
  invalidateItem(index,false,[]);
  return;
 }
 if(it.answers.rule_id&&it.standard_selection){
  const excluded=['work_scope','special','general_conditions','general_guided','rule_qty','install_qty','remove_qty','small_quantity','small_quantity_basis'];
  const previousAnswers=Object.fromEntries(Object.keys(it.answers)
   .filter(key=>!['rule_key','rule_id','rule_revision','pilot_standard'].includes(key))
   .filter(key=>!excluded.includes(key)&&it.answers[key]!=null).map(key=>[key,it.answers[key]]));
  if(Object.keys(previousAnswers).length)it.name_answer_review={rule:it.answers.rule_id,hash:it.standard_selection[0],name:previous,answers:previousAnswers};
 }
 const oldSize=it.answers.size_mm||it.answers.diameter_mm,oldThickness=it.answers.thickness_mm;
 const pipe=label=>/보온/.test(label||'')&&/배관|pipe|직관/i.test(label||'')&&!/밸브|플랜지|덕트|부속/i.test(label||'');
 const carryPipe=pipe(it.scope_work_name||previous)&&pipe(name)&&!it.phase_group;
 delete it.scope_work_name;
 delete it.answers.work_scope;
 for(const key of ['scaffold_kind','coating_method','coating_kind','facility_scope','work_search_hint','work_target'])delete it[key];
 invalidateItem(index,true);
 if(carryPipe){
  const explicitSize=name.match(/(?<!\d)(\d+)\s*[aA](?![a-zA-Z0-9])/);
  if(oldSize!=null&&(!explicitSize||Number(explicitSize[1])===Number(oldSize)))it.answers.diameter_mm=it.answers.size_mm=oldSize;
  if(oldThickness!=null)it.answers.thickness_mm=oldThickness;
 }
}
function releaseStandard(it,index){
 const keys=['rule_key','rule_id','rule_revision','pilot_standard'];
 if(it.answers.rule_id)it.released_rule={id:it.answers.rule_id,hash:standardContext().document_hash};
 for(const key of keys)delete it.answers[key];
 delete it.review_standard;delete it.standard_selection;
 delete it.expense.standard_costs;
 it.standard_released=true;
 invalidateItem(index,false,[]);
}
function searchChangedScope(){
 if(wizardVisible())wizStage('standard');
 else{render();return analyzeCurrent(selected);}
}
function uncheck(path){set(path,false);const box=$('content').querySelector(`input[data-path="${path}"]`);if(box)box.checked=false}
function invalidateGuided(i,section,phase,key,entryPath){
 const p=`items.${i}.answers.general_guided`,g=get(p);
 if(!g)return;
 const narrative=['reason','adjustment_reason','reviewer'].includes(key);
 const rate=['percent','hours','partial_basis','composite_reviewed','independent','others_none'].includes(key);
 const changedEnvironment=['entries','site_facts','conditions','excluded_conditions','mode','impact','extent','reduced_ability','applies'].includes(key)||!key;
 if(['percent','extent','impact','conditions','mode'].includes(key)&&entryPath&&get(entryPath+'.partial_basis')){
  set(entryPath+'.partial_basis','');
  const control=$('content').querySelector(`select[data-path="${entryPath}.partial_basis"]`);
  if(control)control.value='';
 }
 if(!section||section==='shared'){
  uncheck(p+'.shared.confirmed');
  if(g.source_review&&changedEnvironment)uncheck(p+'.shared.source_confirmed');
  if(!narrative&&!rate)for(const ph of (g.compact?['both']:['install','remove']))uncheck(`${p}.checks.${ph}`);
  if(changedEnvironment){
   uncheck(p+'.shared.independent');
   for(const [j,entry] of g.shared.entries.entries())if(entry.kind==='environment')uncheck(`${p}.shared.entries.${j}.composite_reviewed`);
  }
 }
 if(!section||section==='phases'){
  for(const ph of phase?[phase]:Object.keys(g.phases)){
   uncheck(`${p}.phases.${ph}.confirmed`);
   if(g.source_review&&changedEnvironment)uncheck(`${p}.phases.${ph}.source_confirmed`);
   if(changedEnvironment){
    uncheck(`${p}.phases.${ph}.independent`);
    for(const [j,entry] of g.phases[ph].entries.entries())if(entry.kind==='environment')uncheck(`${p}.phases.${ph}.entries.${j}.composite_reviewed`);
   }
  }
 }
}
function queueGuidedAnalysis(it){
 clearTimeout(answerTimers.get(it));
 answerTimers.set(it,setTimeout(()=>{
  const index=draft.items.indexOf(it);
  if(index!==-1)void analyzeCurrent(index,{reuse:true,quiet:true}).catch(e=>note(e.message));
 },220));
}
function repaintGuided(it){
 showUnapplied();
 if(analysis[it.id])repaintAnalysis(it,()=>true);
}
// A note inserted while a button is being pressed shifts the page so the release misses the button: the first click was lost.
let pressing=false,afterPointer=null;
document.addEventListener('pointerdown',e=>{pressing=!!e.target.closest('button,label,input[type=checkbox]')},true);
function releasePointer(){setTimeout(()=>{pressing=false;const repaint=afterPointer;afterPointer=null;repaint?.();});}
document.addEventListener('pointerup',releasePointer,true);
document.addEventListener('pointercancel',releasePointer,true);
window.addEventListener('blur',releasePointer);
function readControl(el){if(el.type==='checkbox')return el.checked;if(el.dataset.json)return el.value===''?null:JSON.parse(el.value);return el.value;}
$('content').addEventListener('focusin',e=>{
 const el=e.target;if(el.matches('input:not([type="checkbox"])[data-path*=".general_guided."]'))el.dataset.initialValue=el.value;
});
$('content').addEventListener('input',e=>{
 const el=e.target;
 if(el.dataset.valveId&&el.type==='number'){
  const row=draft.items.find(row=>row.id===el.dataset.valveId);
  if(row){
   const specs=analysis[draft.items[selected]?.id]?.valve_specs||[],rows=valveRows(row);
   for(const other of valvePair(row)){
    editValveSpec(other,el.dataset.valveKey,el.value,specs);
    showScheduleStatus(other,valveRowStatus(other,rows,specs));
   }
   $('valve-counts').textContent=valveCounts(rows);
  }
  return;
 }
 if(!el.dataset.path||el.type==='checkbox'||el.tagName==='SELECT')return;
 set(el.dataset.path,el.value);
 if(get('final_cost.workflow')==='guided-v1'&&['notice_date','days','estimated_price','estimated_amount','pps_basis'].some(k=>el.dataset.path==='final_cost.'+k))uncheck('final_cost.pps_scope_confirmed');
 if(el.dataset.path.endsWith('.material.reason'))uncheck(el.dataset.path.replace(/\.reason$/,'.scope_confirmed'));
 if(el.dataset.path.includes('.answers.general_conditions.'))uncheck(el.dataset.path.split('.').slice(0,5).join('.')+'.confirmed');
 if(el.dataset.path===`items.${selected}.quantity`)updateMassSummary();
 if(el.dataset.path.includes('.answers.general_guided.')){
  const parts=el.dataset.path.split('.');
  if(parts.at(-1)==='percent'){
   const entry=parts.slice(0,parts.indexOf('entries')+2).join('.');
   if(parts.includes('condition_reviews')){
    const total=$('content').querySelector(`[data-gc-total="${entry}"]`);
    if(total)total.textContent=environmentReviewTotal(get(entry));
   }
   const scope=el.closest('[data-gc-scope]');
   for(const rate of scope?.querySelectorAll('[data-gc-confirmed]')||[])rate.textContent='미확정';
   for(const amounts of scope?.querySelectorAll('[data-gc-amounts]')||[])amounts.hidden=true;
  }
  if(parts[4]==='reviewer')set('general_reviewer',el.value);
  if(parts.at(-1)==='reason'){
   const key=parts.slice(0,-1).join('.');
   const live=[...$('content').querySelectorAll('[data-gc-basis]')].find(x=>x.dataset.gcBasis===key);
   if(live)live.textContent=gcBasis(get(key));
  }
 }
 if(['design_date','wage_override_reason'].includes(el.dataset.path))updateWageAvailability();
 if(el.dataset.path==='design_date')updateStandardApplication();
 if(el.dataset.hold&&$('work-analysis'))$('work-analysis').hidden=true;
 if(el.dataset.question)showUnapplied();
});
$('content').addEventListener('change',async e=>{
 const target=e.target.dataset.insulationTarget;
 if(target){
  const row=draft.items.find(row=>row.id===target);
  if(row?.phase_group)changeInsulationTarget(row,e.target.value);
  render();return;
 }
 const valve=e.target.dataset.valveId&&draft.items.find(row=>row.id===e.target.dataset.valveId);
 if(valve?.valve_group){
  if(e.target.type==='number')return;
  const key=e.target.dataset.valveKey,value=e.target.value;
  const specs=analysis[draft.items[selected]?.id]?.valve_specs||[];
  for(const row of valvePair(valve))editValveSpec(row,key,value,specs);
  if(pressing)afterPointer=render;else render();
  return;
 }
 const el=e.target,p=el.dataset.path;if(!p||!el.isConnected)return;try{
 let val=readControl(el);
 const parts=p.split('.');
 const item=parts[0]==='items'?draft.items[+parts[1]]:null;
 const control=el.dataset.kind,value=el.dataset.value;
 const impactEdit=control==='gcimpact';
 const entryPath=parts.slice(0,-1).join('.');
 if(impactEdit){
  const impacts=gcImpacts(get(p));
  val=el.checked?[...new Set([...impacts,value])]:impacts.filter(x=>x!==value);
 }
 const impactDetailEdit=parts.at(-1)==='reason'&&el.dataset.initialValue!==String(val)&&gcImpacts(get(entryPath)?.impact).includes('기타');
 if(control==='site-fact'||control==='site-empty'||control==='guided-kind'){
  const scopePath=p.slice(0,p.lastIndexOf('.')),scope=get(scopePath);
  if(control==='guided-kind'){
   const seeded=siteEntries(scope.site_facts||selectedSiteFacts(item)).find(e=>e.kind===value);
   val=el.checked?[...scope.entries,seeded||{kind:value,applies:'yes',reason:''}]:scope.entries.filter(e=>e.kind!==value);
  }else{
   const current=scope.site_facts||[];
   val=control==='site-empty'?(el.checked?[]:null):el.checked?[...current,value]:current.filter(x=>x!==value);
   const entries=siteEntries(val||[]).map(seed=>scope.entries.find(e=>e.kind===seed.kind&&
    (e.kind!=='environment'||JSON.stringify([...(e.conditions||[]),...(e.excluded_conditions||[])].sort())===JSON.stringify([...seed.conditions].sort())))||seed);
   set(scopePath+'.entries',entries);
  }
  set(p,val);
  if(parts[3]==='general_guided'){
   uncheck(scopePath+'.others_none');
   invalidateGuided(+parts[1],parts[4],parts[5],parts.at(-1),scopePath);
   repaintGuided(item);
  }else{
   uncheck(scopePath+'.confirmed');uncheck(scopePath+'.independent');
   await analyzeCurrent(+parts[1]);
  }
  return;
 }
 if(parts[0]==='items'&&parts[2]==='quantity'&&el.type==='number')val=get(p); // input already saved the raw value; blur may follow unit conversion.
 if(parts[0]==='items'&&parts[3]==='general_guided'){
  const i=+parts[1],it=draft.items[i],kind=el.dataset.value;
  const env=el.dataset.kind==='gcenv';
  if(env){
   const list=get(p)||[];
   val=el.checked?[...new Set([...list,kind])]:list.filter(v=>v!==kind);
  }
  set(p,val);
  const key=parts.at(-1);
  let changedKey=impactDetailEdit?'impact':key;
  if(key==='decision'&&parts.at(-3)==='condition_reviews'){
   const entryPath=parts.slice(0,-3).join('.'),entry=get(entryPath);
   const scope=get(parts.slice(0,-5).join('.'));
   const expected=environmentFacts(parts[4]==='shared'?selectedSiteFacts(it):scope.site_facts||selectedSiteFacts(it));
   if(expected.length===1&&entry?.conditions?.length===1&&entry.conditions[0]===expected[0]&&!entry.excluded_conditions?.length){
    set(entryPath+'.applies',val==='apply'?'yes':val==='exclude'?'no':'unknown');
    changedKey='applies';
   }
  }
  if(impactEdit||impactDetailEdit)uncheck(parts.slice(0,-3).join('.')+'.others_none');
  if(!['confirmed','source_confirmed','install','remove','both'].includes(key)&&el.dataset.initialValue!==String(val))invalidateGuided(i,['shared','phases'].includes(parts[4])?parts[4]:null,parts[5],changedKey,entryPath);
  if(parts[4]==='reviewer')set('general_reviewer',val);
  // General labor surcharges recalculate the amount without changing the reviewed material or quote scope.
  showUnapplied();
  if(env||impactEdit||['mode','extent','decision','reduced_ability','applies','percent','adjustment_reason','rate_difference_reason','partial_basis','overlap'].includes(key)||parts[4]==='reviewer')repaintGuided(it);
  const entry=parts.includes('entries')?get(parts.slice(0,parts.indexOf('entries')+2).join('.')):null;
  if(key==='confirmed'||key==='both'||key==='source_confirmed'||wiz.gcAttempt.has(it)||
   (entry?.kind==='height'&&entry.working_position_confirmed&&entry.method&&entry.height_m&&entry.reason))queueGuidedAnalysis(it);
  return;
 }
 if(parts[0]==='items'&&parts[3]==='general_conditions'&&(impactEdit||impactDetailEdit)){
  set(p,val);
  const phase=parts.slice(0,5).join('.');
  for(const key of ['confirmed','independent','source_confirmed'])uncheck(phase+'.'+key);
  uncheck(entryPath+'.composite_reviewed');
  if(get(entryPath+'.partial_basis'))set(entryPath+'.partial_basis','');
  repaintGuided(item);
  return;
 }
 if(p==='document_hash'){
  const before=draft.document_hash||info.source.sha256;
  if(!val||val===before){render();return;}
  if(draft.items.length&&!confirm('원문을 바꾸면 이 설계를 별도 초안으로 저장하고 품셈·비용 적용 근거를 다시 확인합니다. 계속할까요?')){render();return;}
  draftId=null;analysisRevision++;draft.items.forEach((it,i)=>{invalidateItem(i,true);if(it.direct_quote){it.direct_quote.supervisor_confirmed=false;it.direct_quote.no_overlap=false;}});
  for(const m of draft.materials)m.scope_confirmed=false;
 }
 if(item&&parts[2]==='quantity_mode'&&wizardVisible()&&(wiz.stage==='qty'||itemEdit)){
  set(p,val);
  if(val==='dimensions'){
   if(!item.dimension_type&&/비계/.test(item.work_name)&&!/수평/.test(item.work_name))item.dimension_type='scaffold';
   if(!item.dimension_rows?.length)item.dimension_rows=[{id:id(),label:'',dim_unit:'m',bottom:'0',count:'1'}];
  }
  invalidateItem(+parts[1]);render();return;
 }
 if(el.dataset.kind==='trades'||el.dataset.kind==='special'||el.dataset.kind==='gcenv'){let cur=Array.isArray(get(p))?[...get(p)]:[],v=el.dataset.value;
  if(el.checked){if(el.dataset.kind==='special'){if(['해당 없음','확인 필요'].includes(v))cur=[];else cur=cur.filter(x=>!['해당 없음','확인 필요'].includes(x))}cur=[...new Set([...cur,v])]}else cur=cur.filter(x=>x!==v);val=cur;
 }
 const previous=get(p);
 if(parts[0]==='items'&&parts[2]==='unit'&&previous!==val){
  const it=draft.items[+parts[1]];
  if(it.quantity_mode==='direct'&&it.quantity){
   const from=workUnit(previous),to=workUnit(val);
   const converted=compatibleWorkUnit(from,to)?from===to?it.quantity:massShift(String(it.quantity),to==='kg'?3:-3):'';
   const message=converted?`같은 물량을 ${groupMass(converted)} ${val}로 표시할까요?`:`기존 물량 ${it.quantity}${previous?' '+previous:''}을 지우고 새 단위의 실측 물량을 다시 입력할까요?`;
   if(from!==to&&!confirm(message)){el.value=previous;return;}
   set(`items.${parts[1]}.quantity`,converted);
  }
  set(p,val);invalidateItem(+parts[1],false,[]);if(wizardVisible()&&$('mass-summary'))wiz.stage='qty';render();return;
 }
 set(p,val);
 if(item&&parts[2]==='answers'&&parts.length===4)shareCurrentAnswer(item,parts[3],val);
 if(item?.phase_group&&wiz.stage==='phase-group'&&
    (['quantity','insulation_material'].includes(parts[2])||['diameter_mm','size_mm','thickness_mm','material'].includes(parts[3]))){
  invalidateItem(+parts[1],false,parts[2]==='quantity'?['rule_qty','quantity_m']:[]);
  showScheduleStatus(item,insulationRowStatus(item));
  return;
 }
 if(item&&control==='special'&&previous!==val){
  item.special_review_pending=true;
  if(sameAnswer(val,['해당 없음'])&&['valve-common','insulation-common'].includes(wiz.stage))shareNoSpecial(item);
  clearTimeout(answerTimers.get(item));
  for(const picker of $('content').querySelectorAll('[data-special-picker]')){
   for(const box of picker.querySelectorAll('[data-kind="special"]'))if(box.dataset.path===p)box.checked=val.includes(box.dataset.value);
   picker.querySelector('[data-special-count]').textContent=`${val.length}개 선택`;
  }
  showUnapplied();
  return;
 }
 if(previous!==val&&parts[0]==='items'&&parts[3]==='general_conditions'){
  const phase=parts.slice(0,5).join('.');
  if(parts.at(-1)!=='confirmed')uncheck(phase+'.confirmed');
  if(['applies','mode','conditions','excluded_conditions'].includes(parts.at(-1)))uncheck(phase+'.independent');
 }
 if(previous!==val&&['final_cost.trade','final_cost.contract_type'].includes(p)){
  uncheck('final_cost.pps_scope_confirmed');
 }
 if(parts[0]==='items'&&parts[2]==='material'&&parts[3]==='supply_review')changeMaterialSupply(+parts[1],val);
 if(parts[0]==='materials'&&parts[2]==='supply'&&previous!==val)uncheck(parts.slice(0,2).join('.')+'.reuse_confirmed');
 if(['design_date','wage_override_reason'].includes(p))updateWageAvailability();
 if(['design_date','standard_application_mode'].includes(p))updateStandardApplication();
 if(['final_cost.indirect_material.enabled','final_cost.adjustment.enabled'].includes(p)){render();return;}
 if(parts[0]==='items'&&parts.length===4&&
    (parts[2]==='material'&&parts[3]==='status'||parts[2]==='expense'&&parts[3]==='other_status')){
  set(parts.slice(0,3).join('.')+'.none_confirmed',val==='none');
 }
 if(parts[0]==='role_mappings'&&parts[2]!=='confirmed')uncheck(parts.slice(0,2).join('.')+'.confirmed');
 if(parts[0]==='items'){
  const base=parts.slice(0,2).join('.'),q=base+'.direct_quote';
  if((parts[2]==='direct_quote'&&!['no_overlap','supervisor_confirmed'].includes(parts[3]))||
     (['work_name','standard_mode'].includes(parts[2])&&get(q))){
   uncheck(q+'.supervisor_confirmed');uncheck(q+'.no_overlap');
  }
 }
 if(parts[0]==='materials'&&parts[2]==='price_candidates'&&parts.length===5&&!['confirmed','no_overlap','vat_excluded'].includes(parts[4])){const base=parts.slice(0,4).join('.');uncheck(base+'.confirmed');uncheck(base+'.no_overlap');}
 if(parts[0]==='materials'&&['loss','rounding'].includes(parts[2])&&!['confirmed','no_specific_rule_confirmed'].includes(parts[3]))uncheck(parts.slice(0,3).join('.')+'.confirmed');
 if(parts[0]==='items'&&parts[2]==='expense'&&parts[3]==='equipment'&&!['confirmed','no_overlap'].includes(parts[4])){uncheck(parts.slice(0,4).join('.')+'.confirmed');uncheck(parts.slice(0,4).join('.')+'.no_overlap');}
 if(parts[0]==='items'&&parts[2]==='expense'&&parts[3]==='lines'&&!['confirmed','no_overlap'].includes(parts[5])){uncheck(parts.slice(0,5).join('.')+'.confirmed');uncheck(parts.slice(0,5).join('.')+'.no_overlap');}
 if(parts[0]==='items'&&parts[2]==='expense'&&parts[3]==='lines'){
  const exp=draft.items[+parts[1]].expense,line=exp.lines[+parts[4]];
  if(parts[5]==='kind')resetMachineProfile(line);
  if(parts[5]==='kind'||parts[5]==='equipment_spec'){resetDistinctMachines(exp,line.id);render();return;}
 }
 if(parts[0]==='items'&&parts[2]==='expense'&&parts[3]==='machine_pair_reviews'&&parts[5]==='confirmed'){
  const exp=draft.items[+parts[1]].expense,pair=machinePairs(exp).find(x=>x.key===parts[4]);
  if(pair)set(parts.slice(0,5).join('.')+'.members',pair.members);
 }
 if(parts[0]==='items'&&parts[3]==='standard_costs'&&!['confirmed','no_overlap'].includes(parts[5])){uncheck(parts.slice(0,5).join('.')+'.confirmed');uncheck(parts.slice(0,5).join('.')+'.no_overlap');}
 if(parts[0]==='materials'&&parts[2]==='allocations'){uncheck(parts.slice(0,2).join('.')+'.scope_confirmed');if(!pressing)note('물량이 바뀌어 이 자재의 규격·포함범위·중복 확인만 해제했습니다. 할증·구매단위·가격 확인은 그대로 유지됩니다.','pending')}
 if(parts[0]==='items'&&el.dataset.hold){
  if(parts[2]==='work_name')renameForSearch(item,val);
  else invalidateItem(+parts[1],false,parts[2]==='quantity'?analysis[item.id]?.linked_quantity?.keys||[]:null);
  if(el.dataset.redraw)render();else{if($('work-analysis'))$('work-analysis').hidden=true;if(!pressing&&get(parts.slice(0,2).join('.')+'.standard_mode')!=='direct_quote')note('작업정보가 변경되었습니다. 품셈 자동 검색을 다시 눌러주세요.','hold');}
 }
 else if(el.dataset.question){
  const i=+parts[1],it=draft.items[i];
  if(parts[3]==='method'&&analysis[it.id]?.family==='scaffold'&&['manual','lifting'].includes(val)){
   invalidateItem(i,true);Object.assign(it.answers,{pilot_standard:'scaffold',method:val});
   it.standard_selection=standardSelection(it);return analyzeCurrent(i);
  }
  if(it.answers.general_guided)invalidateGuided(i);
  if(itemEdit)invalidateQuantityCosts(it);
  else invalidateCosts(it);
  showUnapplied();
  clearTimeout(answerTimers.get(it));
  if(el.tagName==='SELECT'||el.type==='checkbox'){
   answerTimers.set(it,setTimeout(()=>{
    const index=draft.items.indexOf(it);
    if(index!==-1)void analyzeCurrent(index,{reuse:true});
   },120));
  }else if(!pressing)note(wizardVisible()?'화면의 ‘답변 적용’ 또는 ‘수정한 답변 적용’을 눌러주세요.':'‘답변 적용 및 공량 확인’을 눌러주세요.','hold');
 }
 else if(parts[0]==='materials'&&el.dataset.hold){let m=draft.materials[+parts[1]];m.scope_confirmed=false;for(const c of m.price_candidates)c.confirmed=false;if(parts[2]==='unit'){m.rounding.confirmed=false;m.unit_mass_confirmed=false}if(el.dataset.redraw)render();else {const box=$('content').querySelector(`input[data-path="materials.${parts[1]}.scope_confirmed"]`);if(box)box.checked=false;for(let j=0;j<m.price_candidates.length;j++){const b=$('content').querySelector(`input[data-path="materials.${parts[1]}.price_candidates.${j}.confirmed"]`);if(b)b.checked=false;}if(!pressing)note('자재 규격 변경: 범위와 가격 후보를 다시 확인하세요.','ok');}}
 else if(parts[0]==='materials'&&parts[2]==='supply'&&['provided','reused'].includes(val)&&draft.materials[+parts[1]].price_candidates.length){let m=draft.materials[+parts[1]];if(confirm('구매가 아닌 공급 방식으로 변경하면 입력한 구매 단가 후보를 제거합니다. 계속할까요?')){m.price_candidates=[];m.selected_price_id=null}else m.supply='purchase';render();}
 else if(parts[0]==='items'&&parts[2]==='expense'&&parts[3]==='equipment'&&parts[4]==='status'&&val==='no_charge'){draft.items[+parts[1]].expense.equipment.krw_per_day=null;render();}
 else if(el.dataset.redraw)render();
 if(el.dataset.kind==='trades')render();
 }catch(err){note(err.message)}
});
function showUnapplied(){
 const v=$('content').querySelector('[data-calculated]');
 if(v)v.innerHTML='<p class="muted">입력값이 변경되었습니다. 답변을 적용해 다시 계산하세요.</p>';
 for(const summary of $('content').querySelectorAll('[data-gc-values]'))summary.hidden=true;
}
function analysisInput(it){
 const {expense,material,direct_quote,...item}=it;
 return JSON.stringify({item,...standardContext()});
}
function repaintAnalysis(it,current){
 if(it.special_review_pending)return;
 if(itemEdit){
  const active=document.activeElement;
  if($('content').contains(active)&&active.matches('input[data-path]:not([type="checkbox"]),textarea[data-path]'))return;
  if(current()&&it===draft.items[selected]&&!pressing)render();
  else if(current()&&pressing)afterPointer=()=>repaintAnalysis(it,current);
  return;
 }
 if(!page&&wizardVisible()){
  const shown=draft.items[selected];
  if(current()&&(shown===it||wiz.stage==='phase-group'&&shown?.phase_group&&shown.phase_group.id===it.phase_group?.id)&&
     ['standard','qty','work','valve-table','valve-common','phase-group','insulation-common','cost'].includes(wiz.stage)){
   if(pressing){afterPointer=()=>repaintAnalysis(it,current);return;}
   render();
  }
  return;
 }
 if(page||step!==1||!current())return;
 if(pressing){afterPointer=()=>repaintAnalysis(it,current);return;}
 const index=draft.items.indexOf(it),row=$('content').querySelector(`[data-action="item"][data-index="${index}"]`);
 if(row)row.innerHTML=itemSummary(it,index);
 const root=$('work-analysis');
 if(!root||index!==selected)return;
 const active=document.activeElement,focus=root.contains(active)?active.dataset.path:null;
 const position=[window.scrollX,window.scrollY];
 const selection=focus?[active.selectionStart,active.selectionEnd]:null;
 rememberOpenSections(root);
 root.innerHTML=workAnalysis(it,selected);
 root.hidden=false;
 enhanceDates(root);
 const target=focus&&[...root.querySelectorAll('[data-path]')].find(e=>e.dataset.path===focus&&e.dataset.value===active.dataset.value);
 if(target&&target.getClientRects().length){
  target.focus({preventScroll:true});
  if(selection[0]!=null)target.setSelectionRange(...selection);
 }
 window.scrollTo(...position);
}
async function analyzeCurrent(i=selected,{reuse=false,quiet=false}={}){
 const it=draft.items[i];
 if(!it?.work_name.trim()){if(!quiet)note('작업명을 입력하세요.');return;}
 if(it.standard_mode==='direct_quote'&&!(it.valve_group&&wiz.stage==='valve-table'))return;
 clearTimeout(answerTimers.get(it));
 const key=analysisInput(it),revision=analysisRevision,sourceDraft=draft;
 const current=()=>draft===sourceDraft&&draft.items.includes(it)&&revision===analysisRevision&&analysisInput(it)===key;
 const visible=()=>!quiet&&!page&&(wizardVisible()?wiz.stage==='work':step===1)&&draft.items[selected]===it;
 try{
  const prior=analysisRequests.get(it);
  if(prior?.key===key&&prior.revision===revision)return await prior.done;
  if(prior){try{await prior.done;}catch{}if(!current())return;return analyzeCurrent(draft.items.indexOf(it),{reuse:true,quiet});}
  if(reuse&&analyzedInputs.get(it)===key&&analysis[it.id])return analysis[it.id];
  if(visible())note('품셈 분석 중…','pending');
  const request={key,revision,done:api('analyze',JSON.parse(key)).then(a=>{
   if(!current())return;
   analysis[it.id]=a;analyzedInputs.set(it,key);itemsToRestore.delete(it);
   repaintAnalysis(it,current);
   if(visible())note(a.result.resources.length?'완료 · 공량을 확인하세요.':'보류 · 추가 조건과 검토 근거를 확인하세요.',a.result.resources.length?'ok':'hold');
   return a;
  })};
  analysisRequests.set(it,request);
  try{return await request.done;}
  finally{if(analysisRequests.get(it)===request)analysisRequests.delete(it);}
 }catch(e){if(quiet)throw e;if(visible()&&current())note(e.message);}
}
async function analyzeAll(){
 for(const it of draft.items)if(it.work_name.trim()&&!it.exclusion_reason)await analyzeCurrent(draft.items.indexOf(it),{reuse:true,quiet:true});
}
function restoreItemAnalysis(){
 const it=draft.items[selected];
 if(it?.work_name.trim()&&it.standard_mode!=='direct_quote'&&itemsToRestore.has(it)){
  void analyzeCurrent(selected,{reuse:true});
 }
}
async function previewNow(){
 if(!draft.items.length){note('품을 한 개 이상 추가하세요.');return;}
 const scope=wizardVisible()&&wiz.stage==='labor'?'labor':'direct';
 const revision=draftRevision,key=JSON.stringify(draft),sourceDraft=draft;
 if(previewRequest?.key===key&&previewRequest.scope===scope&&previewRequest.sourceDraft===sourceDraft&&previewRequest.revision===revision)return;
 const request={key,sourceDraft,revision,scope};
 previewRequest=request;
 const current=()=>previewRequest===request&&draft===sourceDraft&&draftRevision===revision&&JSON.stringify(draft)===key&&step===3&&!page;
 note(scope==='labor'?'직접노무비 계산 중…':'공사비 계산 중…','pending');
 try{
  const result=await api('preview',{draft:JSON.parse(key),scope});
  if(!current())return;
  const mode=$('excel-mode')?.value,y=window.scrollY;
  if(result.review_receipt&&preview?.review_receipt===result.review_receipt)
   result.approval_receipt=preview.approval_receipt;
  preview=result;render();window.scrollTo(window.scrollX,y);
  if(mode&&$('excel-mode'))$('excel-mode').value=mode;
  const held=scope==='labor'?result.direct_labor_krw==null:result.direct_construction_total_krw==null||(result.final_cost!=null&&result.final_cost.total_krw==null);
  note(held?'보류 · 미확정 항목과 검토 근거를 확인하세요.':scope==='labor'?'완료 · 직접노무비를 확인하세요.':'완료 · 공사비를 확인하세요.',held?'hold':'ok');
 }catch(e){if(current()){preview=null;render();note(e.message);}}
 finally{if(previewRequest===request)previewRequest=null;}
}
async function go(n){
 await syncCalculationSources();
 page=null;if(n>0&&(!draft.title.trim()||!draft.trades.length||!draft.design_date)){step=0;render();note('공사명, 설계기준일, 공종을 확인하세요.');return}
 step=n;
 if(n===2){try{await analyzeAll()}catch(e){note(e.message)}}
 render();window.scrollTo(0,0);
 if(n===1)restoreItemAnalysis();
 if(n===3)void previewNow();
}
function openDialog(t,html){if($('dialog').open&&$('new-design-save'))return;$('dialog-title').textContent=t;$('dialog-body').innerHTML=html;enhanceDates($('dialog-body'));$('dialog').append($('alert'));$('dialog').showModal();}
function releaseSources(){for(const url of sourceBlobs)URL.revokeObjectURL(url);sourceBlobs=[];}
function paintSourceBoxes(img,boxes,coordinates){
 const w=img.naturalWidth/1.5,h=img.naturalHeight/1.5;
 const markers=coordinates.filter(box=>Array.isArray(box)&&box.length===4&&box.every(Number.isFinite))
  .filter(([x,y,r,b])=>x>=0&&y>=0&&r<=w&&b<=h&&r>x&&b>y).map(([x,y,r,b])=>{
   const mark=document.createElement('span');
   Object.assign(mark.style,{left:`${x/w*100}%`,top:`${y/h*100}%`,width:`${(r-x)/w*100}%`,height:`${(b-y)/h*100}%`});
   return mark;
  });
 boxes.replaceChildren(...markers);
 return markers[0];
}
async function showSources(pages, context={},coordinates=[],caption=''){
 try{
  const files=await Promise.all(pages.map(page=>api('source',{page,...context},'blob')));
  releaseSources();
  sourceBlobs=files.map(f=>URL.createObjectURL(f.blob));
  const images=pages.map((p,i)=>`<figure><figcaption>PDF ${p}쪽</figcaption><div class="question-source-page"><img src="${attr(sourceBlobs[i])}" alt="표준품셈 원문 ${p}쪽"><div class="question-source-boxes" aria-hidden="true"></div></div></figure>`);
  openDialog(`표준품셈 · PDF ${pages.join(' · ')}쪽`,
   (caption?`<p class="hint">${esc(caption)}</p>`:'')+
   `<div class="btns source-controls">${action('source-zoom','축소','secondary small','data-value="-1"')}${action('source-zoom','확대','secondary small','data-value="1"')}</div><div id="source-zoom-view" data-level="1"><div class="${pages.length>1?'source-spread':'source-single'}">${images.join('')}</div></div>`);
  const img=$('dialog-body').querySelector('.question-source-page img'),boxes=img?.nextElementSibling;
  if(coordinates.length&&img){
   await img.decode();
   if(boxes.isConnected){
    const mark=paintSourceBoxes(img,boxes,coordinates);
    if(mark)mark.scrollIntoView({block:'center',inline:'center'});
   }
  }
 }catch(e){note(e.message);return;}
}
function showSource(pg,context={},coordinates=[]){return showSources([pg],context,coordinates);}
function clearDialog(){if($('dialog').open)$('dialog').close();releaseSources();}
$('dialog-close').addEventListener('click',clearDialog);
$('dialog').addEventListener('close',()=>{releaseSources();$('content').before($('alert'));});
async function save(){
 if(itemEdit){note('현재 품의 수정을 적용하거나 취소한 뒤 저장하세요.','hold');return false;}
 const revision=draftRevision,hash=draft.document_hash;
 let r=await api('save',{draft_id:draftId,draft:{...draft,wizard_progress:wiz&&{
  stage:wiz.stage,item_id:wiz.itemId||draft.items[selected]?.id,paused:wiz.paused,item_stages:wiz.itemStages
 }}});
 if(draft.document_hash!==hash){note('완료 · 이전 원문 버전의 초안을 저장했습니다.','ok');return false;}
 draftId=r.draft_id;
 if(draftRevision!==revision){note('완료 · 요청 시점의 초안을 저장했습니다. 이후 변경은 다시 저장하세요.','ok');return false;}
 if(r.wage_version_id&&!draft.wage_version_id){draft.wage_version_id=r.wage_version_id;if(!page&&step===0)render();}
 dirty=false;
 const insulationStatus=$('content').querySelector('[data-insulation-save]');
 if(insulationStatus)insulationStatus.textContent='이 PC에 저장된 초안';
 note('이 PC에 초안을 저장했습니다. 초안 ID '+draftId,'ok');
 return true;
}
async function load(){try{let r=await api('drafts');openDialog('로컬 초안 불러오기',r.drafts.length?r.drafts.map(d=>`<div class="ref"><div><strong>${esc(d.title||'이름 없는 초안')}</strong><small>${esc(reviewTime(d.updated_at))}</small></div>${action('load-draft','열기','secondary small',`data-id="${attr(d.draft_id)}"`)}</div>`).join(''):'<p>저장된 초안이 없습니다.</p>')}catch(e){note(e.message)}}
$('save').addEventListener('click',()=>runAction($('save'),save));$('load').addEventListener('click',()=>runAction($('load'),load));
let startingNewDesign=false;
function startNewDesign(){
 startingNewDesign=true;
 // A new document reuses /api/info and retires every pending callback from this design.
 window.location.reload();
}
$('new-design').addEventListener('click',()=>{
 note('');
 openDialog('새 공사설계',`<p>현재 설계를 어떻게 처리할까요?</p><div class="btns spaced">
 ${action('new-design-save','현재 설계 저장 후 새로 시작','primary','id="new-design-save"')}
 ${action('new-design-discard','저장하지 않고 새로 시작','secondary')}
 ${action('new-design-cancel','취소','secondary','autofocus')}</div>`);
});
// ---------------------------------------------------------------- Question-by-question design over the shared draft
function newWizard(progress){
 const stages=['info','name','standard','qty','work','valve-table','valve-common','phase-group','insulation-common','insulation-target','labor','cost','direct','full'];
 return {stage:stages.includes(progress?.stage)?progress.stage:'info',paused:progress?.paused===true,
  itemId:null,scrollY:0,special:false,analysisError:new WeakMap(),gcAttempt:new WeakMap(),itemStages:{...progress?.item_stages}};
}
let wiz=newWizard();
function wizardVisible(){return wiz&&!wiz.paused;}
function resumeWizard(){
 if(wiz.itemId){
  const i=draft.items.findIndex(x=>x.id===wiz.itemId);
  if(i>=0)selected=i;
  else wiz.stage=draft.items.length?'work':'info';
 }
 wiz.itemId=null;wiz.paused=false;page=null;
 step=['labor','direct','full'].includes(wiz.stage)?3:wiz.stage==='cost'?2:wiz.stage==='info'?0:1;
 render();window.scrollTo(0,wiz.scrollY);
 if(step===3&&!preview)void previewNow();
}
function pauseWizard(){
 if(wiz.paused)return;
 wiz.itemId=draft.items[selected]?.id;wiz.scrollY=window.scrollY;wiz.paused=true;
}
function wizStage(stage){
 clearInlineReview();
 if((stage==='labor')!==(wiz.stage==='labor')){preview=null;previewRequest=null;}
 const item=draft.items[selected];
 if(stage!=='work')delete wiz.reviewField;
 if(item&&wiz.stage==='valve-table'&&stage!=='valve-table'&&analyzedInputs.get(item)!==analysisInput(item))
  delete analysis[item.id];
 if(item&&['name','standard','qty','work','valve-table','valve-common','phase-group','insulation-common','cost'].includes(stage))wiz.itemStages[item.id]=stage;
 wiz.stage=stage;wiz.scrollY=0;wiz.special=false;resumeWizard();
}
function locateDesignField(path){
 const matches=[...$('content').querySelectorAll('[data-path],[data-answer-path]')].filter(el=>(el.dataset.path||el.dataset.answerPath)===path);
 return matches.find(el=>el.getClientRects().length)||matches[0];
}
async function focusDesignField(path){
 if(!focusInput(locateDesignField(path)))note('이 입력란은 현재 표시할 수 없습니다. 같은 품의 적용 여부와 작업 범위를 확인하세요.','hold');
}
const WIZ_COMPONENTS={'철골 제작 및 설치':{name:'철골 제작 및 설치',unit:'t',type:'steel'},'기존 시설 해체':{name:'정비시설 기존 시설 철거',unit:'식'},'발판 및 그레이팅':{name:'기성 그레이팅 설치',unit:'',type:'steel'},'난간':{name:'정비용 난간 설치',unit:'t',type:'steel'},'비계 설치 및 해체':{name:'비계 설치 및 해체',unit:'㎡',type:'scaffold'},'바탕처리':{name:'바탕처리 작업',unit:'㎡',type:'paint'},'방청 및 마감도장':{name:'방청 및 마감도장',unit:'㎡',type:'paint'}};
const WIZ_SCAFFOLDS=[
 ['2-7-1','강관비계','승인된 규칙 사용 또는 원문 검토'],
 ['system','시스템비계','인력 2-7-2 · 양중장비 2-7-3, 계산 지원'],
 ['2-7-4','강관틀비계','2-7-4 원문 검토·등록 후 계산'],
 ['2-7-5','수평비계','원문 검토·직접 작성'],
 ['2-7-6','강관 조립말비계(이동식)','원문 검토·직접 작성'],
 ['other','기타 또는 확인 필요','원문 직접 찾기'],
];
const WIZ_PAINT_METHODS=[
 ['11-1-3','철재면 바탕만들기'],['11-2-6','녹막이 페인트 붓칠'],
 ['11-2-4','유성 페인트 붓칠'],['11-2-5','유성 페인트 롤러칠'],
 ['11-2-2','수성페인트 롤러칠'],
 ['other','기타 또는 확인 필요'],
];
function wizardSourceCode(it){
 return [it.scaffold_kind||analysis[it.id]?.named_scaffold_kind,it.coating_method].find(x=>/^\d+-\d+-\d+$/.test(x||''));
}
function wizardScopeTitle(it){
 return [...WIZ_SCAFFOLDS,...WIZ_PAINT_METHODS].find(([key])=>key===wizardSourceCode(it))?.[1];
}
function massShift(raw,places){
 const match=/^(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(raw);
 if(!match||!Number.isFinite(Number(raw))||Number(raw)<=0||raw.length>80)return '';
 const [,whole,fraction='',power='0']=match;
 const digits=whole+fraction,point=whole.length+Number(power)+places;
 if(!Number.isInteger(point)||Math.abs(point)>100)return '';
 const decimal=point<=0?'0.'+'0'.repeat(-point)+digits:point>=digits.length?digits+'0'.repeat(point-digits.length):digits.slice(0,point)+'.'+digits.slice(point);
 return decimal.replace(/^0+(?=\d)/,'').replace(/(\.\d*?)0+$/,'$1').replace(/\.$/,'');
}
function groupMass(value){const [whole,fraction]=value.split('.');return whole.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(fraction?'.'+fraction:'');}
function massSummary(it){
 if(!it||it.quantity_mode!=='direct'||!['kg','t'].includes(it.unit))return '';
 const raw=String(it.quantity??''),entered=massShift(raw,0),converted=massShift(raw,it.unit==='t'?3:-3);
 if(!entered||!converted)return '중량을 잰 자료의 단위를 확인하고 입력하세요.';
 const areas=it.component_of?draft.items.filter(x=>x!==it&&x.component_of===it.component_of&&x.unit==='㎡'&&x.quantity_mode==='direct'&&Number(x.quantity)>0):[];
 return `입력한 중량: ${groupMass(entered)}${it.unit} = ${groupMass(converted)}${it.unit==='t'?'kg':'t'}. kg와 t를 확인하세요.`+
  (areas.length?' 같은 구성의 별도 면적: '+areas.map(x=>`${x.work_name} ${fmt(x.quantity)}㎡`).join(' · ')+'.':'');
}
function updateMassSummary(){const el=$('mass-summary');if(el)el.textContent=massSummary(draft.items[selected]);}
function wizardRuleMatches(it,code,division){
 const chosen=wizardSourceCode(it);
 if(chosen)return code===chosen&&division.startsWith(chosen.startsWith('2-7-')?'공통':'건축');
 if(['heat','fire_paint','sprayed'].includes(it.coating_kind))return !WIZ_PAINT_METHODS.some(([key])=>key===code);
 return true;
}
const WIZ_QUESTION={method:'어떤 방법으로 설치합니까?',phase:'설치만, 해체만, 둘 다 중 무엇입니까?',protection_net:'비계 주위에 보호망을 시공합니까?',same_quantity:'설치와 해체 물량이 같나요?',pipe_material:'어떤 재질의 배관을 작업하나요?',valve_type:'밸브가 배관에 어떻게 연결되나요?',pressure:'규격서의 실제 사용압력은 원문의 어느 열에 해당하나요? Class 또는 PSI 표기는 자동 환산하지 않습니다.',pump_kw:'펌프 명판에 표시된 출력은 몇 kW인가요?'};
const STEEL_QUESTION={target_confirm:'철판, 앵글, 파이프 등으로 만든 잡철물을 설치하나요?',analogy:'이 작업에 잡철물 품셈을 적용할 근거가 있나요?',special_member:'주문제작·공장가공 대형부재나 특수철물을 설치하나요?',install_type:'어떤 방식으로 제작하고 설치하나요?',steel:'어떤 철재를 사용하나요?',simple_product:'용접이나 부속자재 연결 없이 완성품을 놓아 설치하나요?',complex_member:'트러스·곡선처럼 복잡하거나 절단·절곡·용접이 많은가요?'};
const STEEL_OPTION={install_type:{'제품 설치':'완성된 제품 설치','현장제작 설치':'현장에서 직접 제작 및 설치'},special_member:{'해당 없음':'아니요','해당 또는 확인 필요':'예 · 별도 계상 필요'},analogy:{'원문 잡철물 또는 감독자 승인 유사 적용':'원문에 해당하거나 감독자가 유사 적용을 승인함','확인 필요':'적용 근거 확인 필요'}};
const SMALL_METHODS={
 '소규모 기준 적용':'같은 규격의 독립 작업 · 소규모 기준 적용',
 '외부 제약 · 계획 시공량 검토 필요':'출입·작업시간 제한 등으로 계획 물량을 따로 검토',
 '복합 공종 시공으로 실제 물량 적용':'여러 공종이 함께 시행되는 예외 · 실제 물량 검토',
 '강관비계 규격 혼재 · 소요일수 1일 이상 검토':'같은 강관비계 작업에 여러 규격 · 전체 작업일수 검토',
 '확인 필요':'현장 조건이 아직 확인되지 않음 · 계산 보류'
};
function questionLabel(q,a){
 if(q.key==='small_quantity')return '실측 작업량에 소규모 기준을 어떻게 적용할까요?';
 if(q.key==='small_quantity_basis')return '선택한 작업량 기준의 근거를 확인하세요';
 if(a.result.code==='7-3-3'&&q.key==='target_confirm'&&q.reviewed_scope==='해당')return '옥내 바닥배수구를 설치하나요?';
 if(['size_mm','diameter_mm'].includes(q.key)&&/관규격|관경|호칭경/.test(q.label))return '배관의 호칭지름은 얼마인가요?';
 if(a.result.code==='9-1-2'&&a.result.division.startsWith('기계설비')&&STEEL_QUESTION[q.key])return STEEL_QUESTION[q.key];
 return WIZ_QUESTION[q.key]||q.label.replace(/\s*\([^()]*\[주\][^()]*\)/g,'').replace(/\[주\]\s*[①-⑳]?\s*/g,'').trim();
}
function questionOption(q,a,value){
 if(q.key==='small_quantity')return SMALL_METHODS[value]||String(value);
 const labels=a.result.code==='9-1-2'&&a.result.division.startsWith('기계설비')?STEEL_OPTION[q.key]:null;
 return labels?.[value]||dict[String(value)]||String(value);
}
function questionHelp(q,a,helpId='question-help'){
 if(q.key==='small_quantity'||q.key==='small_quantity_basis'){
  const rows=q.small_review?.rows||[],values=a.input_answers||{},height=values.height_m;
  const quantities=rows.map(r=>`${phaseLabel(r.phase)} · 실측 ${fmt(r.actual)} ${a.unit} · 원문 1일 시공량 ${fmt(r.daily)} ${a.unit}${r.daily!==r.adjusted_daily?' · 조건 보정 후 '+fmt(r.adjusted_daily)+' '+a.unit:''}`);
  const recommend=q.small_review?.single_basis?
   '같은 규격의 독립 작업이며 아래 예외가 없다면 소규모 기준 적용을 선택하세요. 실측량과 원문 1일 시공량을 비교해 산정 물량을 정합니다.':
   '외부 제약, 여러 공종이 함께 시행되는 범위, 같은 작업의 규격·단계별 물량이 다른지 확인하세요.';
  return `<div id="${attr(helpId)}">${height?notice(`입력한 설치 높이 ${height} m`):''}${quantities.length?list(quantities):''}
   <p class="hint">${recommend} ${pageButtons([75])}</p>
   <details><summary>실제 물량으로 적용할 수 있는 예외 확인</summary><ul>
   <li>외부 제약 · 출입 통제 등으로 계획 시공량의 적용 근거를 따로 확인합니다.</li>
   <li>복합 공종 · 이 품이 다른 공종과 함께 시행되는 실제 작업 범위인지 확인합니다. 공사에 여러 품을 등록했다는 사실만으로는 해당하지 않습니다.</li>
   <li>규격 혼재 · 같은 강관비계 작업에 여러 규격이 있으면 검토·Excel에서 규격별 물량과 소요일수 합계를 검토합니다.</li></ul></details></div>`;
 }
 const peers=[...a.questions,...a.answered];
 const sources=q.sources||(q.key==='phase'?peers.find(x=>x.sources?.length)?.sources:[]);
 const {unit,bounds=[],source_rows}=q.numeric||{};
 const range=source_rows?.join(', ')||bounds.map(([op,value])=>`${value}${unit||''} ${{'<':'미만','<=':'이하','>':'초과','>=':'이상'}[op]}`).join(' · ');
 const hints={phase:'실제 계약 범위에서 새로 설치하는 물량과 철거하는 물량을 구분하세요. 한 단계만 작업하면 그 단계만 선택하세요.',
  special:'좁은 통로, 작업 간섭, 출입 통제 등 실제로 있는 상황을 표시하세요. 공량을 계산하기 전에 작업 단계별로 기준 적용과 근거를 검토합니다.',
  same_quantity:'설치와 해체 도면의 작업 구간을 비교하세요. 두 범위가 다르면 두 물량을 각각 입력하세요.'};
 const quantity=/^(rule_qty|install_qty|remove_qty|install_m2|remove_m2|quantity_m)$/.test(q.key);
 const fieldGuide=q.guide||(/구경|관경|호칭|관규격|직경/.test(q.label)?'도면의 배관·밸브 일람표에서 호칭지름(DN 또는 A)과 규격을 확인하세요. 외경은 규격표에서 구분합니다.':
  /압력|출력|장비 규격/.test(q.label)?'장비 명판이나 제작사 규격표에서 압력 등급, 정격 출력 또는 해당 장비 규격을 확인하세요.':
  /보온재|두께|마감/.test(q.label)?'설계 도면의 보온 일람표와 시방서에서 재질, 두께, 마감 표시를 확인하세요.':
  /접합|연결|공법|방법/.test(q.label)?'접합 상세도와 시방서에서 실제 접합 형식과 시공 방법을 확인하세요.':
  /철거|해체|재사용/.test(q.label)?'철거 도면과 작업계획서에서 철거 대상, 절단 여부, 재사용 범위를 확인하세요.':'');
 const hint=hints[q.key]||(q.reviewed_scope?`이 규칙의 적용 범위는 ‘${q.reviewed_scope}’입니다. 현장 조건과 다르면 실제 값으로 답하고 다른 품셈을 검토하세요.`:
  q.kind==='number'?`${quantity?'도면이나 실측에서 해당 작업 단계의 물량을 확인하세요.':'도면, 규격서나 명판에서 질문에 해당하는 실제 값을 확인하세요.'}${unit?` 입력 단위는 ${unit}입니다.`:''}${range?` 등록 범위는 ${range}입니다. 범위를 벗어나면 인접 값으로 바꾸지 마세요.`:''}`:
  '현장 시방서나 작업계획서에서 질문에 해당하는 작업 범위를 확인하세요. 아래 발췌에서 실제 조건에 해당하는 항목을 찾고, 적용 여부가 불명확하면 확인을 보류하세요.');
 return evidenceHelp(sources,[fieldGuide,hint].filter(Boolean).join(' '),helpId,q.label!==questionLabel(q,a)?q.label:'',q.source_ids);
}
function evidenceHelp(sources,hint,helpId='',label='',ids=[]){
 const title=s=>[s.division,s.title].filter(Boolean).join(' · ');
 const tooltip=[hint,...(sources||[]).flatMap(s=>[title(s),...s.excerpts.map(e=>`${e.page}쪽 · ${e.location} · ${e.text}`)])].join('\n');
 const sections=(sources||[]).map(s=>{
  const pages=[...new Set(s.excerpts.map(e=>e.page))];
  const links=pages.map(p=>action('source',`원문 ${p}쪽 열기`,'secondary small',`data-page="${p}" data-hash="${attr(s.document_hash)}" data-coordinates="${attr(JSON.stringify(s.excerpts.filter(e=>e.page===p&&e.bbox).map(e=>e.bbox)))}"`)).join(' ');
  return `<section><h4>${esc(title(s))}</h4>${s.excerpts.map(e=>`<p><b>PDF ${e.page}쪽 · ${esc(e.location)}</b><br><span class="source-excerpt-text">${esc(e.text)}</span></p>`).join('')}${links}<details><summary>기술 상세정보</summary><small class="block">${esc([s.code,s.revision?`개정 ${s.revision}`:'',s.rule_id,ids.join(', '),`문서 SHA-256 ${s.document_hash}`].filter(Boolean).join(' · '))}</small></details></section>`;
 }).join('');
 return `<details ${helpId?`id="${attr(helpId)}"`:''} class="question-help"><summary title="${attr(tooltip)}">ⓘ <span>원문과 답변 기준</span></summary><div class="question-excerpt"><p>${esc(hint)}</p>${label?`<p>${esc(label)}</p>`:''}${sections||'<p>이 질문에 연결된 원문 발췌를 확인할 수 없습니다. 적용할 규칙 또는 실제 작업 기록을 확인하세요.</p>'}</div></details>`;
}
function generalHelp(a,kind,key,hint){
 const docs=a.general_sources||{};
 const names=key==='confirmed'?['basis','overlap']:kind==='environment'&&['hours','excludes_preparation_wait'].includes(key)?['environment','time']:key==='adjustment_reason'?['basis',kind]:[kind];
 const explanation={
  security:'보안구역의 출입·작업 통제로 실제 시공 가능시간이 줄었는지 작업허가 기록과 대조하세요.',
  height:'이미 설치된 비계 위에서 일하거나 고소작업차에 탑승해 일하는 위치의 높이를 확인하세요. 비계 자체를 설치·해체하는 높이는 여기서 검토하는 높이와 다릅니다.',
  time:'휴전·단수처럼 해당 구간에서 일할 수 있는 시간이 제한됐는지 확인하세요. 예를 들어 허용 5시간에 준비·대기가 1시간이면, 실제 작업 가능시간 4시간을 표에서 대조합니다.',
  special:'중요기기의 분해·가공·조립 또는 특수 시방·공법으로 별도 기술과 안전관리가 필요한 작업인지 시방서와 대조하세요.',
  environment:'예를 들어 좁은 통로가 실제로 자재 운반을 제한하는 경우, 영향받는 작업 단계와 물량을 확인하세요. 여러 환경이 같은 손실을 일으키면 각각의 비율을 더할 수 없습니다.',
  basis:'개별 품셈에서 이미 반영된 보정과 비교하세요. 일부 물량에만 영향이 있으면 영향 구간을 나누거나 해당 작업단계의 조정 근거를 확인하세요.'};
 return evidenceHelp(names.map(k=>docs[k]).filter(Boolean),docs[kind]&&explanation[kind]||hint,'',key==='confirmed'?'':hint);
}
function wizHeader(extra=''){return `<div class="step-title">질문형 설계${extra?` · ${esc(extra)}`:''}</div>`}
function wizProgress(a){return a?`<p class="muted wiz-progress">답한 질문 ${a.answered.length}개 · 남은 질문 ${a.questions.length}개</p>`:''}
function wizChoice(q,i,a){
 const ok=q.options||[];
 return ok.map(o=>`<button type="button" class="wiz-option" data-action="wiz-answer" data-index="${i}" data-answer-path="items.${i}.answers.${attr(q.key)}" data-key="${attr(q.key)}" data-json="${attr(JSON.stringify(o))}">${esc(questionOption(q,a,o))}</button>`).join('')+(q.key==='small_quantity'?'':action('wiz-unsure','잘 모르겠어요','secondary'));
}
function wizSpecial(it,i,a){
 const chosen=Array.isArray(it.answers.special)?it.answers.special.filter(x=>x!=='해당 없음'&&x!=='확인 필요'):[];
 if(wiz.special||chosen.length||it.special_review_pending)return specialPicker(`items.${i}.answers.special`,'현장에서 어떤 상황이 있나요?',info.special);
 return `<h2>특수 작업환경이 있습니까?</h2><p class="hint">예: 좁은 작업공간, 고소작업, 출입 제한, 야간작업. 해당하지 않으면 기본 품으로 계산합니다.</p><div class="wiz-options"><button type="button" class="wiz-option" data-action="wiz-no-special" data-index="${i}" data-answer-path="items.${i}.answers.special">없음 (기본 품으로 계산)</button><button type="button" class="wiz-option" data-action="wiz-has-special" data-index="${i}">있음 (조건 선택)</button></div>`;
}
function specialPicker(path,label,options){
 const i=+path.split('.')[1],chosen=get(path)||[];
 return `<div class="field" data-special-picker><span>${esc(label)}</span><div class="checks">${options.filter(v=>v!=='출입·작업시간 통제'||chosen.includes(v)).map(v=>check(SITE_FACTS.find(([,key])=>key===v)?.[2]||v,path,{kind:'special',value:v,checked:chosen.includes(v),question:true})).join('')}</div>
 <small aria-live="polite" data-special-count>${chosen.length}개 선택</small><small>해당 없음·확인 필요는 단독 선택. 야간과 중량물은 별도 산정 검토가 필요합니다.</small>
 ${action('wiz-special-apply','다음 · 선택한 조건 검토','primary small',`data-index="${i}"`)}</div>`;
}
function wizQuestion(q,i,a){
 const it=draft.items[i],p=`items.${i}.answers.${q.key}`;
 const label=questionLabel(q,a),help=questionHelp(q,a);
 const failures=(a.result.question_issues||[]).filter(x=>x.field===q.key);
 const issues=failures.map(x=>warn(x.message)).join('')+(failures.length?conditionAlternatives():'');
 if(q.key==='special')return wizSpecial(it,i,a)+help;
 if(q.key==='small_quantity')return `<h2>${esc(label)}</h2>${help}${issues}<div class="wiz-options">${wizChoice(q,i,a)}</div>`;
 if(q.key==='small_quantity_basis')return `<h2>${esc(label)}</h2><p>선택한 방법 · ${esc(SMALL_METHODS[it.answers.small_quantity]||it.answers.small_quantity)}</p>
  ${help}${issues}${questionField(q,p)}<div class="btns spaced">${action('wiz-small-basis','답변 적용','primary')}${action('wiz-small-change','적용 방법 다시 선택')}</div>`;
 if(q.kind==='number'){
  const {unit,bounds}=q.numeric||{};
  const ranges=(bounds||[]).map(([op,value])=>`${value}${unit||''} ${{'<':'미만','<=':'이하','>':'초과','>=':'이상'}[op]}`).join(' · ');
  return `<h2>${esc(label)}</h2>${help}<div class="grid">${field(unit?`답변 (${unit})`:'답변',p,{type:'number',value:q.value??'',q:true,hint:ranges,placeholder:'수치 입력'})}</div>${issues}<div class="btns spaced">${action('wiz-answer-num','확인','',`data-index="${i}" data-key="${attr(q.key)}"`)}${action('wiz-unsure','잘 모르겠어요')}</div>`;
 }
 if(q.key==='phase'&&a.family==='scaffold')return wizPhase(it,a)+help;
 if(q.kind==='select')return `<h2>${esc(label)}</h2>${help}${issues}${a.result.code==='9-1-2'&&q.key==='special_member'?warn('대형부재나 특수철물이면 별도로 계상합니다.'):''}<div class="wiz-options">${wizChoice(q,i,a)}</div>`;
 return `<h2>${esc(label)}</h2>${help}${questionField(q,p)}<div class="btns spaced">${action('analyze','답변 적용','')}${action('wiz-unsure','잘 모르겠어요')}</div>`;
}
function pendingQuestion(it,a){
 const review=wiz.reviewField;
 return (review?.item===it.id&&a.questions.find(q=>q.key===review.key))||a.questions[0];
}
function conditionAlternatives(){
 return `<p class="hint">해당 원문을 대조해 다른 적용 품셈을 찾거나, 지원 범위 밖의 작업이면 별도 산정 근거가 있는 직접견적을 검토하세요.</p><div class="btns">${action('wiz-search','다른 원문 찾기','secondary small')}${action('quote-from-search','근거 있는 직접견적 입력','secondary small')}</div>`;
}
function componentDuplicates(component,it){
 const terms={scaffold:/비계/,steel:/철골|잡철물/,paint:/도장|페인트|붓칠|롤러|바탕처리/};
 return draft.items.filter(x=>x!==it&&(x.work_name===component.name||
  component.type&&terms[component.type].test(x.work_name)));
}
function wizCompose(it){
 return `<h1>정비편의시설에 포함되는 작업을 선택하세요</h1><p class="hint">필요한 작업을 선택하세요. 각 품의 실제 물량과 비계 종류·도장 공법은 다음 질문에서 확인합니다.</p><div class="checks">${Object.entries(WIZ_COMPONENTS).map(([name,c])=>{
  const duplicates=componentDuplicates(c,it);
  return `<label class="check"><input type="checkbox" class="wiz-comp" value="${attr(name)}">${esc(name)} (${esc(c.unit)})${duplicates.length?` <small>중복 범위 확인 · ${esc(duplicates.map(x=>x.work_name).join(', '))}</small>`:''}</label>`;
 }).join('')}</div><div class="btns spaced">${action('wiz-compose','선택한 작업으로 품 구성','')}</div>`;
}
const WIZ_MAINT=['정비편의시설','정비용발판','작업발판','철골프레임','철제지지대','점검용플랫폼'];
function facilityQuestion(a,it){
 const options=a.work_guidance.facility_options;
 if(it.facility_scope)return `<p class="hint">선택한 작업 유형 · ${esc(options.find(([k])=>k===it.facility_scope)?.[1]||'')}</p>${action('facility-reset','시설 종류 다시 선택')}`;
 return `<h2>어떤 시설을 설치하나요?</h2><div class="wiz-options">${options.map(([k,label])=>action('facility-scope',label,'wiz-option',`data-value="${k}"`)).join('')}</div>`;
}
function targetQuestion(a,it){
 const options=a.work_guidance.target_options;
 const chosen=options.find(([key])=>key===it.work_target);
 return panel('이 품에서 실제로 하는 작업은 무엇인가요?',`<p>여러 작업을 함께 시공하면 품을 나눠 물량과 품셈을 각각 검토하세요.</p><div class="btns">${options.map(([key,label])=>action('work-target',label,key===chosen?.[0]?'primary':'secondary',`data-value="${attr(key)}" aria-pressed="${key===chosen?.[0]}"`)).join('')}</div>`);
}
function searchNarrowing(i){
 return panel('어떤 대상에 어떤 작업을 하나요?',field('검색에 사용할 대상·재질·공법 (선택)',`items.${i}.work_search_hint`,{maxlength:180,placeholder:'예: 철재 발판 제작, PVC 배관 접착'})+`<div class="btns spaced">${action('analyze','이 조건으로 로컬 품셈 찾기')}${action('wiz-search','부문·장 직접 탐색')}${action('quote-from-search','근거 있는 직접견적')}</div>`);
}
const recommendations=new WeakMap();
const recommendationFit={match:'적합 후보',conditional:'조건 확인 필요',unsuitable:'부적합 후보',uncertain:'판단 곤란'};
const vagueValveName=name=>/^밸브(?:를|류)?(?:설치|취부|신설)(?:작업|공사)?$/.test(name.normalize('NFKC').replace(/\s+/g,''));
function recommendationInput(it){
 return {work_name:it.work_name,hint:it.work_search_hint||'',work_target:it.work_target||null,
  document_hash:draft.document_hash||info.source.sha256};
}
function currentRecommendation(it){
 const entry=recommendations.get(it);
 return entry?.key===JSON.stringify(recommendationInput(it))?entry:null;
}
function recommendationPanel(it,referenceOnly=false){
 if(it.answers.rule_key||it.answers.pilot_standard||it.review_standard||it.standard_mode==='direct_quote')return '';
 if(!info.ai_active||info.ai_provider!=='gemini')return info.external_ai_allowed?`<div class="spaced"><span class="hint">AI 추천은 선택 사항입니다. 키 없이 로컬 품셈을 검색할 수 있습니다.</span> ${action('manage','AI 설정','secondary','data-view="ai"')}</div>`:'';
 const entry=currentRecommendation(it),r=entry?.result;
 const button=entry?.sending?'<p role="status">Gemini 추천을 기다리는 중입니다. 로컬 품셈 검색을 계속할 수 있습니다.</p>':
  action('rec-preview',entry?.errorKind==='server_busy'?'AI 추천 다시 시도':r?'AI 품셈 다시 추천':'AI 품셈 추천','secondary');
 if(!r)return `<div class="spaced">${button}${entry?.message?warn(entry.message):''}</div>`;
 const compound=r.components.length>1;
 const components=r.components.map((component,i)=>{
  const cards=[...component.candidates].sort((a,b)=>Object.keys(recommendationFit).indexOf(a.fit)-Object.keys(recommendationFit).indexOf(b.fit));
  const main=cards.filter(c=>['match','conditional'].includes(c.fit));
  const others=main.length?cards.filter(c=>!main.includes(c)):[];
  const shown=main.length?main:cards;
  const scaffold=shown.filter(c=>c.source.division==='공통부문'&&['2-7-2','2-7-3'].includes(c.source.code));
  const compare=scaffold.length===2;
  const card=choice=>{
   const c=choice.source,d=`data-index="${i}" data-ref="${attr(choice.id)}"`;
   const canPick=!referenceOnly&&['match','conditional'].includes(choice.fit)&&wizardRuleMatches(it,c.code,c.division);
   const fit=choice.fit==='match'&&r.clarification?'작업 범위 확인 필요':recommendationFit[choice.fit];
   const method=c.division==='공통부문'&&({'2-7-2':'인력','2-7-3':'양중장비'}[c.code]);
   const reason=`<p><b>AI 추천 이유</b> ${esc(choice.reason)}</p>${choice.difference?`<p><b>AI가 설명한 후보 차이</b> ${esc(choice.difference)}</p>`:''}`;
   const controls=`<div class="btns">${action('source','원문 보기','secondary small',`data-page="${c.page}" data-hash="${attr(c.document_hash)}"`)}${canPick?action('rec-pick',compound?'이 세부 작업 검토':r.clarification?'범위 확인 후 선택':'이 품셈 선택','primary small',d):''}</div>`;
   return `<article class="candidate-card ref"><div><span class="candidate-fit">${esc(fit)}</span><h4>${method?`${esc(c.code)} · ${esc(method)} 방식`:esc(c.title)}</h4>${method?`<p class="candidate-method">${method==='인력'?'인력으로 비계 부재를 올리고 내리는 작업':'양중장비로 비계 부재를 올리고 내리는 작업'}</p>`:''}<small>원문 근거 · ${esc(c.division)} · PDF ${c.page}쪽</small></div>${controls}
    <details class="candidate-reason" ${compare?'':'open'}><summary>AI 추천 이유와 원문 제목</summary><small>${esc(c.chapter)} · ${esc(c.title)}</small>${reason}</details></article>`;
  };
  return `<section class="recommendation-group"><h3>${esc(component.label)}</h3>${compare?`<div class="candidate-comparison" aria-label="시스템비계 작업방법 비교">${scaffold.map(card).join('')}</div>`:''}
   ${shown.filter(c=>!compare||!scaffold.includes(c)).map(card).join('')}${!cards.length?warn('이 작업에 맞는 후보가 부족합니다. 대상·재질·공법을 넣어 다시 찾으세요.'):''}
   ${others.length?`<details class="other-candidates"><summary>그 외 검토 후보 ${others.length}건 보기</summary>${others.map(card).join('')}</details>`:''}</section>`;
 }).join('');
 return panel('Gemini 품셈 추천',`<p>${esc(r.summary)}</p><p class="hint">추천 이유는 공개 제목을 바탕으로 작성했습니다. 실제 규격과 적용 조건은 원문 및 설계 질문에서 확인하세요.</p>${r.clarification?warn(r.clarification):''}${compound?notice('각 세부 작업의 범위와 물량을 따로 확인하세요. 필요한 것만 품으로 구성할 수 있습니다.'):''}${components}${button}`);
}
function repaintRecommendation(it){
 if(!page&&draft.items[selected]===it&&(!wizardVisible()||['standard','work','qty'].includes(wiz.stage)))render();
}
async function previewRecommendation(it){
 const body=recommendationInput(it),entry={key:JSON.stringify(body)};
 recommendations.set(it,entry);
 try{
  const p=await api('ai/recommend',body);
  if(currentRecommendation(it)!==entry||draft.items[selected]!==it)return;
  if(p.recommendation){entry.result=p.recommendation;repaintRecommendation(it);return;}
  if(!p.preview){entry.message=p.message;repaintRecommendation(it);return;}
  entry.preview=p;
  const blocked=p.preview.guard_problems.length;
  openDialog('Gemini 추천 전송 확인',`<p>공개 작업 용어와 원문 제목·부문·장·번호·쪽을 ${esc(p.provider.model)}에 1회 보냅니다.</p><p class="hint">${esc(p.provider.url)}</p><details open><summary>보낼 본문</summary><pre class="wire-body">${esc(p.wire_text)}</pre></details><details><summary>전송 승인 식별 정보</summary><code>${esc(p.preview.payload_sha256)}</code></details><div class="btns">${blocked?warn('전송 범위를 검토해야 합니다. 로컬 검색을 사용하세요.'):action('rec-send','이 내용으로 1회 전송','primary')}</div>`);
  note('');
 }catch(e){entry.message=e.message;repaintRecommendation(it);note('');}
}
async function sendRecommendation(it,entry){
 try{
  const p=entry.preview;
  let r=await api('ai/send',{job_id:p.job_id,confirm_sha256:p.preview.payload_sha256});
  while(['sending','validating'].includes(r.state)&&currentRecommendation(it)===entry){
   await new Promise(ok=>setTimeout(ok,750));
   r=await api('ai/status',{job_id:p.job_id});
  }
  entry.result=r.recommendation;
  entry.errorKind=r.error_kind;
  entry.message=r.recommendation?'':r.message||'AI 추천을 완료하지 못했습니다. 로컬 후보를 확인하세요.';
  if(r.error_kind==='server_busy')entry.message+=' · 로컬 검색을 계속하거나 새 전송 미리보기에서 다시 시도할 수 있습니다.';
 }catch(e){entry.message=e.message;}
 finally{entry.sending=false;if(currentRecommendation(it)===entry)repaintRecommendation(it);}
}
function wizPhase(it,a){
 const namePhase=a.scaffold_name_phase;
 const options=['install','remove','both'].map(v=>action('wiz-phase',dict[v],'wiz-option',`data-value="${v}"`)).join('');
 return `<h2>${WIZ_QUESTION.phase}</h2><p class="hint">${esc(it.work_name)}${namePhase?' · 작업명에 해당 범위가 적혀 있습니다. 다른 범위를 선택하면 이름 변경안을 확인합니다.':''}</p><div class="wiz-options">${options}</div>`;
}
function wizAnalysis(it,i){
 const key=analysisInput(it);
 if(wiz.analysisError.get(it)?.key===key)return;
 if(analysis[it.id])return analysis[it.id];
 if(analysisRequests.has(it))return;
 const state=wiz;
 void analyzeCurrent(i,{reuse:true,quiet:true}).catch(error=>{
  state.analysisError.set(it,{key,message:error.message});
  if(wiz===state&&!page&&wizardVisible()&&draft.items[selected]===it&&['standard','qty','work','valve-table','valve-common','insulation-common'].includes(wiz.stage))render();
 });
}
function insulationAnalysis(row){
 const rows=scheduleRows(phaseRows(row),'all'),source=rows.includes(row)?row:rows[0];
 return source&&wizAnalysis(source,draft.items.indexOf(source));
}
function wizard(){
 const info0=!draft.title.trim()||!draft.design_date||!draft.trades.length||wiz.stage==='info';
 const exit=action('wiz-exit','전문가용 상세 모드','secondary small');
 if(wiz.stage==='labor'&&!info0)return wizHeader('직접노무비')+laborResult(exit);
 if(info0)return wizHeader('1. 공사 기본정보')+`<h1>어떤 공사를 설계하시나요?</h1>`+(!info.wages.length&&!setupDeferred?setupPanel():'')+panel('공사 기본정보',`<div class="grid">${field('공사명','title',{placeholder:'예: 설비 보수공사',maxlength:300,wide:true})}${field('설계기준일','design_date',{type:'date',hint:'등록 품셈 및 노임의 적용 여부를 이 날짜로 확인합니다.'})}${standardPurpose()}${field('검토 감독자 (선택)','general_reviewer',{maxlength:100,hint:'품별 할증 검토에서 이름을 재사용합니다. 확인은 품마다 직접 진행합니다.'})}</div><div class="field"><span>공종 (여러 개 선택 가능)</span><div class="checks">${info.trades.map(t=>check(t,'trades',{kind:'trades',value:t,checked:draft.trades.includes(t)})).join('')}</div></div>`)+`<div class="toolbar">${exit}${action('wiz-next-info','다음: 작업 입력','')}</div>`;
 if(['direct','full'].includes(wiz.stage))return wizHeader(wiz.stage==='direct'?'직접공사비':'제비율·전체 공사비')+`<div class="row"><h1>${wiz.stage==='direct'?'직접공사비를 확인하세요':'전체 공사비 산정 근거를 확인하세요'}</h1>${exit}</div>`+result(wiz.stage==='direct');
 selected=Math.min(selected,Math.max(0,draft.items.length-1));
 const it=draft.items[selected],i=selected,p=`items.${i}`;
 const tag=`품 ${i+1}${it?.component_of?' · '+it.component_of:''}`;
 const search=action('wiz-search','품셈 직접 찾기·규칙 작성');
 if(!it)return wizHeader('작업 입력')+`<h1>어떤 작업을 하시나요?</h1><div class="toolbar">${exit}${action('wiz-add-item','첫 작업 추가','')}</div>`;
 if(inlineReviewActive(M.designTarget))return wizHeader(`${tag} · ${M.designTarget.started?'원문 검토':'설계 방법'}`)+inlineReviewPanel(it);
 if(it.phase_group&&wiz.stage==='phase-group')return phaseGroupPanel(it,insulationAnalysis(it));
 if(wiz.stage==='name'||!it.work_name.trim())return wizHeader(`${tag} · 작업`)+`<h1>어떤 작업을 하시나요?</h1><p class="intro">작업 이름을 입력하면 관련 품셈을 찾습니다.</p>`+panel('작업 이름',`<div class="grid">${field('작업명',p+'.work_name',{wide:true,placeholder:'예: 비계 설치 및 해체',maxlength:300,hold:true})}</div>`)+`<div class="toolbar wizard-controls">${action('step','이전 · 공사 기본정보','secondary','data-step="0"')}<div class="btns">${exit}${action('wiz-name','다음 · 품셈 찾기','')}</div></div>`;
 if(!it.component_of&&!it.answers.rule_key&&!it.review_standard&&!it.standard_mode&&(it.facility_scope==='maintenance'||WIZ_MAINT.some(w=>it.work_name.replace(/\s+/g,'').includes(w))))return wizHeader(`${tag} · 구성 작업`)+recommendationPanel(it)+wizCompose(it)+`<div class="toolbar">${it.facility_scope?action('facility-reset','시설 종류 다시 선택'):action('wiz-back-name','이전 질문','secondary')}${exit}</div>`;
 if(wiz.stage==='cost')return wizCost(it,i,tag,exit);
 if(it.standard_mode==='direct_quote'&&wiz.stage!=='valve-table')return wizHeader(`${tag} · 직접견적`)+directQuoteForm(it,p)+`<div class="toolbar">${action('quote-switch','이전 · 설계 방법 변경','secondary')}${scopeActions(it,i)}${exit}${it.phase_group?insulationReturn():''}${action('wiz-cost','선택 비용 검토')}${action('wiz-labor','직접노무비 확인','primary')}</div>`;
 if(it.special_review_pending&&wiz.stage==='work')return wizSpecial(it,i)+(it.phase_group?insulationReturn():'');
 const a=wizAnalysis(it,i);
 if(!a){
  const error=wiz.analysisError.get(it),failure=error?.key===analysisInput(it)?error:null;
  return wizHeader(`${tag} · 분석`)+(failure?warn(failure.message)+action('wiz-retry','다시 찾기'):'<h1>품셈을 찾고 있습니다…</h1>')+`<div class="btns">${search}${exit}</div>`;
 }
 if(it.valve_group&&wiz.stage==='valve-table')return valveTable(it,a);
 if(it.valve_group&&wiz.stage==='valve-common')return valveCommonPanel(it,a);
 if(it.phase_group&&wiz.stage==='insulation-common')return groupCommonPanel(it,a,insulationRulePeers(it),INSULATION_COMMON_KEYS,'insulation');
 if(a.insulation_phase&&((a.insulation_target_required&&wiz.stage!=='name')||wiz.stage==='insulation-target'))
  return wizHeader('보온 대상')+`<h1>어떤 대상의 보온을 작업하나요?</h1>
   <p>${esc(it.work_name)} · ${phaseLabel(a.insulation_phase)}</p>
   <div class="btns">${Object.keys(INSULATION_TARGETS).map(target=>action('set-insulation-target',target,'secondary',`data-value="${target}"`)).join('')}</div>
   <div class="btns">${action('wiz-back-name','이전 · 작업명 확인')}${search}</div>`;
 if(partsRemovalRow(it)&&(!it.answers.rule_id||partsWrongRule(it)))
  return wizHeader('부속품 보온 해체')+`<h1>${esc(it.insulation_detail||'부속품')} 보온 해체 근거를 확인하세요</h1>`+
   notice(partsWrongRule(it)?'현재 설치 규칙이 연결되어 있어 해체 공량을 계산할 수 없습니다. 아래 해체 품셈을 선택하면 기존 구경·두께·수량을 보존합니다.':'해체 품셈을 선택한 뒤 조건을 입력하세요. 개별 해체품 우선 여부를 확인하고 원문 근거를 승인합니다.')+partsRemovalActions(it,i)+
   `<div class="grid">${field('부속품 실제 수량 (개)',p+'.quantity',{type:'number'})}
    ${field('구경 (mm)',p+'.answers.size_mm',{type:'number'})}${field('보온 두께 (mm)',p+'.answers.thickness_mm',{type:'number'})}</div>`+
   (insulationQuantityHint(it)?notice(insulationQuantityHint(it)):'')+
   pageButtons([813,815,818,825,979,980])+
   `<div class="btns">${insulationReturn()}${search}${action('group-direct-basis','승인된 별도 직접비 검토','primary',`data-index="${i}"`)}</div>`;
 const scopeQuestion=a.questions.find(q=>q.key==='work_scope');
 if(wiz.stage!=='qty'&&scopeQuestion&&!a.work_split_required)return wizHeader(`${tag} · 작업 범위 확인`)+wizQuestion(scopeQuestion,i,a)+
   a.result.blockers.filter(b=>/작업 범위|범위를/.test(b)).map(warn).join('')+
   `<div class="btns">${action('wiz-back-name','작업명 수정')}${scopeActions(it,i)}${exit}</div>`+recommendationPanel(it,true);
 if(wiz.stage!=='qty'&&a.phase_group_available&&!workGroup(it))return wizHeader(`${tag} · 보온 복합 작업`)+
  `<h1>보온의 실제 작업 범위를 확인하세요</h1><p>${esc(it.work_name)}</p>`+
  '<p>직관과 부속품의 해체·설치 행을 추가할 수 있습니다. 길이와 개수는 각 행에서 확인하세요.</p>'+
  `<div class="btns">${action('wiz-phase-start','기존 보온재 철거 후 새 보온재 설치','primary','data-value="replace"')}${action('wiz-phase-start','기존 보온재를 분리해 재사용','secondary','data-value="reinstall"')}${action('wiz-back-name','작업명 확인')}${search}</div>`;
 if(wiz.stage!=='qty'&&a.work_split_required&&!it.valve_group&&/밸브|valve/i.test(it.work_name)
    &&!/일반\s*밸브|감압|알람|안전\s*밸브|보온|도장|액추에이터/.test(it.work_name)&&a.candidates.some(c=>c.code==='13-1-3')){
  return wizHeader(`${tag} · 밸브 복합 작업`)+`<h1>이 밸브의 실제 작업 범위를 선택하세요</h1><p>${esc(it.work_name)}</p>`+
   notice('플랜트 밸브 독립 작업일 때 규격·물량표로 구성합니다. 일반밸브·특수 밸브 또는 배관 품에 포함된 작업은 별도 원문과 적용 범위를 확인하세요.')+
   `<div class="btns">${action('wiz-valve-start','플랜트 밸브 취외 후 같은 곳 재취부','secondary','data-value="reinstall"')}${action('wiz-valve-start','플랜트 밸브 철거 후 신규품 설치','secondary','data-value="replace"')}${action('wiz-back-name','작업명 확인')}${search}</div>`;
 }
 if(wiz.stage!=='qty'&&(a.scaffold_split_required||a.work_split_required))return wizHeader(`${tag} · 작업 범위 확인`)+`<h1>작업을 나눠 입력하세요</h1><p>${esc(it.work_name)}</p>`+
  warn(a.result.blockers.find(b=>b.includes('각각의 품'))||a.result.blockers[0])+ `<div class="btns">${action('wiz-back-name','작업명 수정','primary')}${action('wiz-add-item','별도 작업 추가')}</div>`+recommendationPanel(it,true);
 if(wiz.stage!=='qty'&&a.coating_split_required)return wizHeader(`${tag} · 작업 범위 확인`)+`<h1>바탕만들기와 도장을 나눠 입력하세요</h1><p>${esc(it.work_name)}</p>`+
  notice('이 품의 작업명에는 바탕만들기 또는 도장 한 작업만 남기세요. 나머지 작업은 별도 품으로 추가해 각 면적과 공법을 확인하세요.')+
  `<div class="btns">${action('wiz-back-name','작업명 수정','primary')}${action('wiz-add-item','별도 작업 추가')}</div>`;
 const r=a.result||{},reviewed=reviewedQuestions(a),answered=reviewed.length?`<details class="wiz-answered" data-keep="wiz-answered-${attr(it.id)}" ${openSections.has('wiz-answered-'+it.id)?'open':''}><summary>이미 답한 질문 ${reviewed.length}개 · 수정</summary><div class="question-list">${reviewed.filter(q=>q.key!=='phase'||a.family!=='scaffold').map(q=>questionField(q,p+'.answers.'+q.key,a)).join('')}</div>${a.family==='scaffold'?wizPhase(it,a)+questionHelp({key:'phase',label:WIZ_QUESTION.phase},a,'answered-phase-help'):''}${action('analyze','수정한 답변 적용','secondary small')}</details>`:'';
 const back=it.phase_group?insulationReturn():it.valve_group?action('wiz-valve-table','이전 · 밸브 규격·물량표','secondary'):action('wiz-back-qty','이전 · 작업명·물량 수정','secondary');
 const selectedRule=a.rule_options?.find(o=>o.rule_key===it.answers.rule_key);
 const unit=selectedRule?.quantity_unit||({scaffold:'㎡',insulation:'m'}[a.family])||it.unit;
 const pinned=it.answers.rule_key||['scaffold','insulation'].includes(it.answers.pilot_standard);
 const direct=it.quantity_mode==='direct',missingAmount=!it.unit||!(Number(it.quantity)>0);
 const picking=!pinned&&wiz.stage!=='qty'&&(wiz.stage==='standard'||direct&&missingAmount);
 const sizing=wiz.stage==='qty'||unit&&pinned&&direct&&!(Number(it.quantity)>0);
 if(sizing&&!picking&&(wiz.stage==='qty'||(a.family!=='scaffold'||it.answers.method)&&!a.rule_change)){
  const scaffold=a.family==='scaffold'||['2-7-1','2-7-4'].includes(r.code);
  const mode=scaffold?field('물량 입력 방식',p+'.quantity_mode',{options:[['direct','면적 직접 입력'],['dimensions','길이·높이로 산출']],wide:true}):'';
  const mismatch=it.quantity&&!compatibleWorkUnit(it.unit,unit);
  const existing=mismatch?warn(`기존 물량 ${it.quantity}${it.unit?' '+it.unit:' (단위 확인 필요)'}을 보존합니다. 품셈 단위 ${unit}의 실측 물량은 별도로 입력할 수 있습니다.`):'';
  const units=[...new Set([unit,it.unit,...(!pinned?['개','m','㎡','kg','t','대','식']:['kg','t'].includes(unit)?['kg','t']:[])].filter(Boolean))];
  const inputs=direct?`<div class="grid">${field('단위',p+'.unit',{options:units,hold:true})}${field(quantityInputLabel(it,unit),p+'.quantity',{type:'number',hold:true,hint:'0보다 큰 실제 작업물량'})}</div><p id="mass-summary" class="hint" aria-live="polite">${esc(massSummary(it))}</p>`:
   scaffold?`<div class="grid">${dimEditor(it,p,true)}</div>${analyzedInputs.get(it)===analysisInput(it)?a.warnings.map(warn).join('')+dimResult(a):''}`:
   `<p>${esc(it.unit)} · 기존 치수 입력을 사용합니다.</p>${action('wiz-detail','치수 입력 검토')}`;
  const canSeparate=direct&&mismatch&&!it.phase_group&&a.family!=='insulation';
  return wizHeader(`${tag} · 물량`)+`<h1>작업물량은 얼마입니까?</h1><p class="intro">${esc(it.work_name)} · ${esc(r.standard_title||unit)}</p>`+
   (direct?existing:'')+panel('작업물량',mode+inputs)+`<div class="toolbar wizard-controls"><div class="btns">${it.phase_group?back:action('wiz-back-name','이전 · 작업명 수정')}${r.code?action('wiz-change-method','설계 방법 변경'):''}${a.insulation_phase&&!it.phase_group?action('insulation-target','보온 대상 확인'):''}</div><div class="btns">${exit}${canSeparate?action('wiz-qty','기존 물량 보존 · 품셈 물량 별도 입력','primary','data-keep-quantity="1"'):action('wiz-qty','다음 · 조건 확인','')}</div></div>`;
 }
 if(a.valve_removal&&r.code==='13-1-3')return wizHeader(`${tag} · 철거 기준 확인`)+
  '<h1>선택한 13-1-3을 기준으로 철거를 설계하세요</h1>'+notice('13-4-6이 준용하는 4-1-7에서 해당 분류와 개별 해체품 우선 여부, 특수기기, 재사용을 확인합니다.')+
  `<div class="btns">${back}${action('method-valve-removal','13-1-3 기준 철거 검토','primary',`data-index="${i}"`)}${pageButtons([825,979,980])}</div>`;
 if(a.removal_design?.source_code===r.code)return wizHeader(`${tag} · 철거 기준 확인`)+
  `<h1>${esc(a.removal_design.code)} 해체 적용 조건을 확인하세요</h1>`+
  notice('현재 선택은 설치 품셈입니다. 해체 작업의 등록 원문으로 이동해 구경, 물량과 조건을 계속 검토할 수 있습니다.')+
  `<div class="btns">${back}${action('method-removal','해체 기준 검토','primary',`data-index="${i}"`)}${pageButtons([a.removal_design.page])}</div>`;
 let body;
 const coating=a.work_guidance?.coating_options;
 const scopeTitle=wizardScopeTitle(it);
 if(a.scaffold_type_required&&!it.scaffold_kind&&!it.review_standard)body=`<h1>어떤 종류의 비계입니까?</h1><p>${esc(it.work_name)}</p><div class="wiz-options">${WIZ_SCAFFOLDS.map(([key,label,status])=>key==='system'?action('use-pilot',`${label} (${status})`,'wiz-option','data-key="scaffold"'):action('wiz-scaffold-kind',`${label} (${status})`,'wiz-option',`data-value="${key}"`)).join('')}</div>`;
 else if(picking&&!a.named_scaffold_kind&&!it.scaffold_kind&&a.work_guidance?.target_options&&!a.work_guidance.target_options.some(([k])=>k===it.work_target))body=targetQuestion(a,it);
 else if(a.family==='hold'&&a.work_guidance?.facility_options&&!it.facility_scope)body=facilityQuestion(a,it);
 else if(a.family==='hold'&&!it.review_standard&&coating&&!it.coating_kind)body=`<h1>어떤 목적의 도장입니까?</h1><div class="wiz-options">${[...coating,['unknown','기타 또는 확인 필요']].map(([key,label])=>action('wiz-coating',label,'wiz-option',`data-value="${attr(key)}"`)).join('')}</div>`;
 else if(a.family==='hold'&&!it.review_standard&&it.coating_kind==='general'&&!it.coating_method)body=`<h1>어떤 도장 작업을 합니까?</h1><div class="wiz-options">${WIZ_PAINT_METHODS.map(([key,label])=>action('wiz-paint-method',label,'wiz-option',`data-value="${key}"`)).join('')}</div>`;
 else if(a.family==='scaffold'&&(picking||wiz.stage==='standard'||sizing)&&!it.answers.method){
  const q=a.questions.find(q=>q.key==='method')||a.answered.find(q=>q.key==='method');
  body=`<h1>시스템비계를 어떤 방법으로 설치·해체합니까?</h1><p>${esc(it.work_name)}</p>${q?questionHelp(q,a):''}<div class="wiz-options">${['manual','lifting'].map(method=>action('wiz-pilot-method',dict[method],'wiz-option',`data-value="${method}"`)).join('')}</div>`;
 }
 else if(a.family==='insulation'&&picking)body=`<h1>배관보온 해체 품셈을 확인하세요</h1><p class="intro">${esc(r.standard_title||'4-1-4 배관보온 해체')} · 물량 단위 m</p><div class="btns">${action('source','원문 보기','secondary','data-page="978"')}${action('method-open','이 품셈으로 설계','primary','data-code="4-1-4" data-page="978"')}</div>`;
 else if(picking){
  const candidates=a.candidates.filter(c=>wizardRuleMatches(it,c.code,c.division));
  const rules=a.rule_options?.filter(o=>wizardRuleMatches(it,o.code,o.division));
  const supported=rules?.some(o=>o.related&&!o.stale_base&&!o.stale_excerpt)||candidates.some(c=>c.pilot_selectable);
  const reviewable=candidates.some(c=>c.definitions?.length)||rules?.some(o=>o.related&&(o.stale_base||o.stale_excerpt));
  const legacy=legacyStandardHint(it.work_search_hint||it.work_name);
  body=`<h1>${supported?'작업 대상과 공법에 맞는 품셈을 선택하세요':reviewable?'품셈의 원문을 검토한 뒤 설계를 이어가세요':'이 작업은 현재 자동 산정할 수 없습니다'}</h1><p class="intro">${esc(it.work_name)}</p>`+(legacy?warn(legacy):'')+
   (!supported&&!reviewable?notice(candidates.length?'원문 범위와 별도 산정 근거를 확인하세요.':'등록 원문 검색에서 일치 후보를 찾지 못했습니다. 대상·공법을 구체화하거나 부문·장을 직접 확인하세요.'):'')+
   ruleSection({...a,rule_options:rules},it)+(candidates.length?panel('추천 원문 후보',candidates.map(c=>standardCandidate(c,a,it)).join('')):'')+searchNarrowing(i);
 }
 else if(a.rule_change)body=`<h1>품셈 개정을 다시 확인하세요</h1>`+ruleSection(a,it);
 else if(a.family==='scaffold'&&!it.answers.phase)body=wizHeader(`${tag} · 작업 범위`)+wizPhase(it,a)+questionHelp(a.questions.find(q=>q.key==='phase')||{key:'phase',label:WIZ_QUESTION.phase},a);
 else if(r.quantity_conflicts?.length)body=quantityReview(a,i)+answered;
 else if(a.questions.length)body=wizHeader(`${tag} · 조건`)+wizProgress(a)+wizQuestion(pendingQuestion(it,a),i,a)+answered;
 else if(r.resources?.length){
  const applied=appliedQuantity(r),entered=a.quantity&&`${fmt(a.quantity)} ${a.unit}`;
  const basis=massSummary(it)||(entered&&entered!==applied?`기본 입력 물량 ${entered}`:'');
  body=wizHeader(`${tag} · 공량`)+`<h1>공량이 계산됐습니다</h1><p class="intro">${esc(it.work_name)} · 적용 물량 ${esc(applied)} · ${esc(r.standard_title||'')}</p>${basis?`<p class="hint">${esc(basis)}</p>`:''}`+`<div data-calculated="1">${workAnalysisSummary(a)}</div>`+generalSection(it,i,a)+answered+`<div id="wiz-estimate"></div><div class="toolbar">${it.phase_group?'':back}<div class="btns">${action('wiz-add-item','새로운 품 추가')}${draft.items[i+1]?action('wiz-next-item','기존 다음 품 설계','secondary',`data-index="${i+1}"`):''}${action('wiz-cost','선택 · 재료비·경비')}${action('wiz-labor','직접노무비 확인','primary')}</div></div>`;
 }
 else{
  const special=Array.isArray(it.answers.special)&&it.answers.special.some(x=>x!=='해당 없음'&&x!=='확인 필요');
  const unsupported=special?it.answers.special.filter(x=>['야간작업','중량물 취급'].includes(x)):[];
  const rules=a.rule_options?.filter(o=>wizardRuleMatches(it,o.code,o.division));
  const guiding=special&&a.phases.length&&it.answers.special.every(x=>x==='출입·작업시간 통제'||SITE_FACTS.some(([kind,key])=>kind&&key===x));
  const messages=(r.blockers||[]).filter(b=>(!guiding||!b.startsWith('특수조건이 선택됨'))&&
   !(it.answers.general_guided&&r.general_issues?.length&&b.startsWith('일반 할증 검토 필요:')));
  body=wizHeader(`${tag} · 확인 필요`)+`<h1>${special?'특수 작업환경의 검토가 필요합니다':'적용할 품셈을 확인하세요'}</h1>${messages.map(b=>warn(b)).join('')}`+
   (selectedRule&&phaseRuleBlocked(selectedRule,it)?panel('작업 구분에 맞는 품셈으로 변경',notice('현재 규칙은 이 작업에 적용할 수 없습니다. 물량을 다시 입력할 필요 없이 다른 철거·설치 품셈을 검색하거나 승인된 별도 산정 근거를 선택하세요.')+`<div class="btns">${action('wiz-search','다른 품셈 직접 검색','primary')}${action('quote-from-search','근거 있는 직접견적','secondary')}</div>`):'')+
   (r.mixed_candidate&&r.blockers.some(x=>x.includes('1-2-9 [주]③'))?action('wiz-labor','관련 규격과 소요일수 검토'):'')+
   (special||it.answers.general_conditions||it.answers.general_guided?`<div id="work-analysis">${generalSection(it,i,a)}</div>`:'')+ruleSection({...a,rule_options:rules},it)+answered;
  if(unsupported.length)body+=panel('별도 산정 검토',warn(`${unsupported.join('·')}은 현재 자동 산정 범위 밖입니다. 작업조건을 남겨두고 해당 원문 또는 승인된 별도 산정 근거를 확인하세요. 근거가 있으면 상세 모드에서 직접견적 적용 범위를 검토할 수 있습니다.`)+(unsupported.includes('야간작업')?generalHelp(a,'night','night','야간 시공 여부와 별도 검토 근거를 확인하세요.'):''));
  if(!special&&a.work_guidance?.note)body+=notice(a.work_guidance.note);
  if(!special&&a.work_guidance?.facility_options&&it.facility_scope)body+=facilityQuestion(a,it);
  const candidates=a.candidates.filter(c=>wizardRuleMatches(it,c.code,c.division));
  if(!special&&!scopeTitle&&candidates.length)body+=panel('추천 원문 후보',candidates.map(c=>standardCandidate(c,a,it)).join(''));
  if(!special)body+=searchNarrowing(i);
 }
 const multi=!it.valve_group&&a.valve_specs?.length&&(r.code==='13-1-3'&&!a.valve_removal||selectedRule?.base_code==='13-1-3');
 const insulationMulti=!workGroup(it)&&it.answers.rule_key?.startsWith('기계설비:13-3-1:');
 const previousAnswers=it.name_answer_review;
 const offer=previousAnswers&&previousAnswers.rule===it.answers.rule_id&&previousAnswers.hash===standardContext().document_hash?
  `<details><summary>이전 작업의 답변 검토 후 재사용</summary><p>${esc(previousAnswers.name)}에서 입력한 답변입니다. 현재 작업에 그대로 적용되는 항목만 선택하세요.</p>
  ${[...a.questions,...a.answered].filter(q=>Object.hasOwn(previousAnswers.answers,q.key)).map(q=>
   `<label class="check"><input type="checkbox" data-reuse-answer="${attr(q.key)}">${esc(questionLabel(q,a))} · ${esc(questionOption(q,a,previousAnswers.answers[q.key]))}</label>`).join('')}
  ${action('wiz-reuse-name-answers','선택한 이전 답변 적용','secondary small')}</details>`:'';
 return (body.startsWith('<div class="step-title">')?'':wizHeader(tag))+
  `<div class="wiz-tools btns">${it.phase_group||!r.resources?.length?back:''}${pinned&&r.code?action('wiz-change-method','설계 방법 변경'):''}${scopeActions(it,i)}${a.insulation_phase&&!it.phase_group?action('insulation-target','보온 대상·규격표 열기'):''}${search}${it.scaffold_kind||it.coating_kind?action('wiz-scope-reset','선택한 종류·공법 변경'):''}${exit}</div>`+
  (exclusionStatus(it)?notice(exclusionStatus(it)+' · 작업명, 규격 및 입력 물량을 보존합니다.'):'')+
  (pinned&&r.code?notice(`${r.resources?.length?'현재 적용 품셈':'선택한 품셈 · 조건 검토 중'} · ${r.standard_title||r.code}`):'')+offer+
  (multi?action('wiz-valve-start','여러 규격과 물량을 표로 입력','secondary',`data-value="${a.valve_removal?'remove':'install'}"`):'')+
  (insulationMulti?action('wiz-phase-start','보온 대상·규격 추가','secondary','data-value="install"'):'')+
  a.warnings.map(warn).join('')+(a.questions.length?(r.blockers||[]).filter(b=>!(r.question_issues||[]).some(x=>x.message===b)).map(warn).join(''):'')+
  (it.review_standard?notice(`검토 대상 · ${it.review_standard.title} · PDF ${it.review_standard.page}쪽. 적용할 검증 규칙을 선택할 때까지 계산을 보류합니다.`):'')+recommendationPanel(it)+body;
}
function laborScopeReview(qr,answers){
 if(!qr.record_id)return '';
 const choices=(qr.question_schema||[]).filter(q=>q.kind==='select'&&answers[q.key]!=null)
  .map(q=>`${questionLabel(q,{result:qr})} ${questionOption(q,{result:qr},answers[q.key])}`);
 const rows=(qr.work_scope_review||[]).map(row=>tr([esc(row.kind),esc(row.text),esc(row.selection),
  `${esc(row.source)} ${pageButtons([row.page])}`]));
 const title=qr.status==='resource_quantity_calculated'?'적용 품셈의 작업 범위':'선택 품셈의 작업 범위 · 적용 미확정';
 return `<details><summary>${title}</summary>${choices.length?`<ul>${choices.map(choice=>`<li>${esc(choice)}</li>`).join('')}</ul>`:''}
  ${rows.length?table(['구분','작업 범위','선택·검토','원문 근거'],rows):'<p class="hint">등록 규칙에 포함·제외·별도 작업으로 확인된 원문 근거가 없습니다.</p>'}</details>`;
}
function laborResult(exit){
 const nav=`<div class="toolbar">${action('wiz-work','작업으로 돌아가기')}</div>`;
 const options=`<details data-keep="optional-costs" ${openSections.has('optional-costs')?'open':''}><summary>재료비·경비 및 전체 공사비 검토</summary><div class="btns">${action('wiz-cost','재료비·경비 입력')}${action('wiz-direct','직접공사비 계산')}${exit}</div></details>`;
 const header='<h1>직접노무비를 확인하세요</h1>';
 if(!preview||preview.export_scope!=='labor')return header+nav+action('preview','직접노무비 계산','primary');
 const r=preview, pending=r.direct_labor_krw==null, issues=blockers(r);
 const totals=`<div class="summary-amount"><span>직접노무비</span><strong id="labor-total">${esc(money(r.direct_labor_krw))}</strong>${pending&&r.known_labor_subtotal_krw!=null?`<small>확인된 소계 ${esc(money(r.known_labor_subtotal_krw))}</small>`:''}</div><p class="hint">간접노무비, 재료비, 경비, 제비율 및 부가세는 미산정입니다.</p>`;
 const rows=r.items.map((it,i)=>{
  const qr=it.quantity_result;
  const rules=(qr.pending_cost_rules||[]).filter(rule=>rule.rate!=null&&['labor_cost_percentage','material_labor_percentage'].includes(rule.kind));
  const excluded=rules.map(rule=>`<p class="hint">${rule.kind==='material_labor_percentage'?'잡재료비':'공구손료·경장비 경비'} · 해당 인력품의 ${esc(fmt(Number(rule.rate)*100))}% · 미산정 ${pageButtons(qr.source_pdf_pages||[])}</p>`).join('');
  return tr([`<strong>${esc(it.work_name)}</strong><small class="block">${esc(qr.standard_title||'품셈 미확정')}</small>${qr.valve_spec?`<small class="block">${esc(qr.valve_spec)}</small>`:''}${laborScopeReview(qr,it.answers)}<details><summary>공량과 원문</summary>${workAnalysisSummary({result:qr})}${excluded}${pageButtons(qr.source_pdf_pages||[])}</details>${action('edit-result-item','물량·조건 수정','secondary small',`data-index="${draftIndex(r,i)}"`)}`,esc(itemAmounts(r,i)[0])]);
 });
 const roleRows=r.labor_by_role.map(x=>tr([x.role,fmt(x.days),money(x.wage?.krw_per_day),money(x.amount_krw)].map(esc)));
 const exportButton=r.standard_application?.status==='comparison'?'':`${excelOutputMode()}${action('export-labor',pending?'직접노무비 검토용 Excel':'직접노무비 Excel 출력','primary')}`;
 const grouped=[['밸브 작업별 합계',r.valve_groups],['보온 작업별 합계',r.phase_groups]].filter(([,groups])=>groups?.length)
  .map(([title,groups])=>{
   const rows=groups.map(group=>tr([esc(group.title),esc(group.items.join(' · ')),
    esc(group.quantities.map(q=>`${phaseLabel(q.phase)} ${fmt(q.quantity)} ${q.unit}`).join(' · ')),esc(money(group.total))]));
   return panel(title,table(['상위 작업','산출 행','입력 물량','직접노무비'],rows));
  }).join('');
 return header+totals+nav+`<div class="btns">${action('preview','다시 계산')}${exportButton}</div>`+
  (issues.length?panel('확인할 사항',issueList(r,issues)):'')+mixedScaffold(r)+duplicateReview(r)+grouped+excludedResults(r)+
  panel('품별 직접노무비',(r.document_version?`<p class="hint">${esc(r.document_version)}</p>`:'')+table(['작업·적용 품셈','직접노무비'],rows))+panel('직종별 직접노무비',table(['직종','공량(인·일)','단가(원/일)','금액'],roleRows)+wageFixes(r))+options;
}
function mixedScaffold(r){
 const m=r.mixed_scaffold_review;
 if(!m)return '';
 return panel('강관비계 규격별 소요일수 검토',
  table(['품','높이','실측량','원문 일당','소요일수'],m.rows.map(row=>tr([
   `${row.item} · ${row.work_name}`,row.height+' m',row.actual+' ㎡',row.daily+' ㎡/일',row.days+'일'
  ].map(esc))))+notice('규격별 소요일수 합 '+m.days+'일 · 공통 1-2-9 [주]③ 및 2-7-1')+pageButtons([75,103])+
  (m.approved?notice(`감독자 ${m.reviewer} · ${m.basis}`):m.eligible?
   `<label class="field"><span>감독자 이름</span><input id="mixed-reviewer" maxlength="50" value="${attr(draft.general_reviewer||'')}"></label>
    <label class="field"><span>같은 작업의 위치·도면과 규격별 물량 및 일당 검토 근거</span><input id="mixed-basis" maxlength="100"></label>
    ${action('mixed-approve','같은 작업의 규격·일당을 확인하고 미적용 승인','primary')}`:
   warn(m.incompatible?'동일 강관비계 규격별 물량은 복합공종 예외로 확정할 수 없습니다. 해당 품의 적용 선택을 다시 검토하세요.':'같은 강관비계의 서로 다른 두 개 이상 규격, 쌍줄비계 및 보호망 적용, 소요일수 합 1일 이상이 필요합니다. 범위를 충족하지 않으면 원문을 근거로 별도 산정하세요.')));
}
function duplicateReview(r){
 return (r.duplicate_groups||[]).map((group,i)=>panel(group.confirmed?'독립 작업 확인 기록':group.plant?'플랜트 배관과 포함 작업 확인':'중복 작업 확인',
  (group.confirmed?'':warn(group.message))+`<div data-duplicate-group="${i}">${group.members.map(m=>
   `<div class="subpanel"><strong>품 ${m.item} · ${esc(m.work_name)}</strong>`+
   (group.confirmed?`<p>${esc(m.reference)}</p>`:`<label class="field spaced"><span>${group.field_rack?'배관 구간 또는 현장 제작 PIPE RACK의 도면 근거':group.plant?'실제 배관 구간 식별자':'실제 작업 위치 또는 부재 식별 근거'}</span><input type="text" data-duplicate-reference maxlength="160" value="${attr(m.reference)}" placeholder="예: 동측 통로 G-01"></label>`)+
   action('edit-result-item','작업 수정','secondary small',`data-index="${draftIndex(r,m.item-1)}"`)+
   (group.confirmed?'':action('duplicate-edit','작업 정보에서 삭제','danger small',`data-index="${draftIndex(r,m.item-1)}"`))+'</div>').join('')}`+
   (group.confirmed?'':action('duplicate-confirm',group.field_rack?'현장 제작 PIPE RACK 별도 계상 확인':'별도 위치·부재로 확인','primary',`data-index="${i}"`))+'</div>'
 )).join('');
}
function workAnalysisSummary(a){
 const qr=a.result,small=qr.small_quantity;
 const rows=(qr.resources||[]).map(x=>{
  const applied=x.small_quantity?.applied??x.quantity,basis=x.daily_output??x.base_quantity,pre=x.before_general_amount??x.amount;
  return tr([x.name,phaseLabel(x.phase)||x.phase||'',`${fmt(x.quantity)} ${x.quantity_unit}`,`${fmt(applied)} ${x.quantity_unit}`,`${fmt(applied)} ÷ ${fmt(basis)} × ${fmt(x.factor)}`,`${fmt(pre)} → ${fmt(x.amount)} ${x.unit}`].map(esc));
 });
 const rule=small?`<p class="hint">${esc(small.choice)} · ${esc(small.basis)} ${pageButtons([small.pdf_page])}</p>`:'';
 return rows.length?table(['직종·장비','작업','실제 물량','산정 물량','산식','할증 전 → 적용 공량'],rows)+rule:'';
}
function wizCost(it,i,tag,exit){
 const quote=it.standard_mode==='direct_quote',mat=it.material?.status,exp=it.expense?.other_status;
 const ready=v=>v==='none'||v==='entered';
 const ask=(act,title,hint)=>`<h1>${title}</h1><p class="hint">${hint}</p><div class="wiz-options">${action(act,'없음 (확인)','wiz-option','data-value="none"')}${action(act,'있음 (내역 입력)','wiz-option','data-value="entered"')}</div>`;
 let body;
 if(!quote&&!ready(mat)&&it.material?.supply_review!=='unknown'){
  if(!analysis[it.id])wizAnalysis(it,i);
  body=`<h1>이 품의 자재는 누가 공급하나요?</h1>${materialScopeHelp(analysis[it.id])}<div class="wiz-options">${MATERIAL_SUPPLY.map(([key,label])=>action('wiz-mat',label,'wiz-option',`data-value="${key}"`)).join('')}</div>`;
 }
 else if(!quote&&!ready(exp))body=ask('wiz-exp','따로 계상할 장비 임대, 운반 또는 기타 직접경비가 있습니까?','품셈에 포함된 장비나 자동 공구손료는 아래 비용 검토에서 확인합니다.');
 else{
  if(!quote&&!analysis[it.id])wizAnalysis(it,i);
  const next=draft.items.findIndex((x,k)=>k>i);
  body=`<h1>${esc(it.work_name)}의 재료비와 직접경비를 검토하세요</h1>`+
   (mat==='entered'?'<p class="hint">자재 내역을 추가해 이 품에 실제 소요량을 배분하고 단가의 규격·출처를 확인하세요.</p>':'')+
   (exp==='entered'?'<p class="hint">별도 경비를 추가하고 임대 장비라면 대수·사용량·단가와 근거를 입력하세요.</p>':'')+
   costItem(it,i)+(mat==='entered'?materialEntries():'')+
   `<div class="btns spaced">${next>=0?action('wiz-next-item',`다음 품: ${draft.items[next].work_name||'작업 입력'}`,'',`data-index="${next}"`):action('wiz-finish','다음: 직접공사비 확인','')}${action('wiz-add-item','다른 작업 추가')}</div>`;
 }
 return wizHeader(`${tag} · 재료비·경비`)+`<div class="wiz-tools btns">${action('wiz-work','이전 · 조건·할증 검토')}${exit}</div>`+(!ready(mat)||!ready(exp)?automaticExpenses(analysis[it.id]):'')+body+`<div id="wiz-estimate"></div>`;
}
function changeMaterialSupply(i,value){
 const p=`items.${i}.material`;
 set(p+'.supply_review',value);
 set(p+'.status',value==='none'?'none':value==='unknown'?'unknown':'entered');
 set(p+'.none_confirmed',value==='none');uncheck(p+'.scope_confirmed');uncheck(p+'.mix_confirmed');
}
function syncSpecialScopes(it,i){
 const facts=selectedSiteFacts(it),g=it.answers.general_guided;
 const prior=it.answers.general_conditions||{};
 const a=analysis[it.id];
 const scopes=[...Object.values(prior),...(g?[g.shared,...Object.values(g.phases)]:[])];
 for(const c of scopes){
  if(Array.isArray(c.site_facts))c.site_facts=c.site_facts.filter(f=>facts.includes(f));
  const scoped=c===g?.shared||a?.phases.length===1?facts:c.site_facts||[];
  c.entries=siteEntries(scoped).map(seed=>{
   const before=c.entries.find(e=>e.kind===seed.kind);
   if(!before)return seed;
   if(seed.kind!=='environment')return before;
   const excluded=(before.excluded_conditions||[]).filter(x=>seed.conditions.includes(x));
   return {...before,conditions:seed.conditions.filter(x=>!excluded.includes(x)),excluded_conditions:excluded};
  });
  c.confirmed=false;c.source_confirmed=false;c.independent=false;c.others_none=false;
 }
 if(g)invalidateGuided(i);
}
const EDIT_SECTIONS=[['name','작업명'],['standard','품셈·공법'],['qty','물량·산출식'],['work','규격·높이·설치/해체 조건'],['special','특수 작업환경'],['general','일반 할증'],['cost','재료비·경비']];
function editToolbar(){
 const e=itemEdit,i=EDIT_SECTIONS.findIndex(([key])=>key===e.section);
 return panel(`품 ${selected+1} 수정 · ${draft.items[selected].work_name}`,
  `<div class="btns">${EDIT_SECTIONS.map(([k,label])=>action('edit-section',label,k===e.section?'primary':'secondary',`data-value="${k}"`)).join('')}</div>
  <div class="btns spaced">${action('edit-section','전체 조건 처음부터','secondary','data-value="name"')}
  ${i>0?action('edit-section','이전','secondary',`data-value="${EDIT_SECTIONS[i-1][0]}"`):''}
  ${i+1<EDIT_SECTIONS.length?action('edit-section','다음','secondary',`data-value="${EDIT_SECTIONS[i+1][0]}"`):''}
  ${action('apply-item-edit','수정 적용','primary')}${action('cancel-item-edit','취소')}</div>`);
}
function editItemView(){
 const it=draft.items[selected],p=`items.${selected}`,a=wizAnalysis(it,selected);
 const section=itemEdit.section,from=EDIT_SECTIONS.find(([key])=>key===section)[1];
 if(inlineReviewActive(M.designTarget)||section==='standard')return wizard();
 const fields=(qs)=>qs.map(q=>`<div class="question">${questionField(q,p+'.answers.'+q.key,a)}</div>`).join('');
 let body='';
 if(section==='name')body=field('작업명',p+'.work_name',{wide:true,hold:true,maxlength:300});
 if(section==='qty'){
  const unit=a?.result.quantity_unit||it.unit;
  body=`<div class="grid">${field('물량 입력 방식',p+'.quantity_mode',{options:[['direct','직접 물량 입력'],['dimensions','치수 산출'],...(['rectangle','length'].includes(it.quantity_mode)?[it.quantity_mode]:[])],hold:true,redraw:true})}
   ${it.quantity_mode==='direct'?field('단위',p+'.unit',{options:[...new Set([unit,'㎡','m','개','EA','개소','kg','t','㎥','조','식'].filter(Boolean))],hold:true})+field(quantityInputLabel(it,unit),p+'.quantity',{type:'number',hold:true}):
    it.quantity_mode==='dimensions'?dimEditor(it,p):field('길이(m)',p+'.dimensions.length',{type:'number',hold:true})+(it.quantity_mode==='rectangle'?field('높이 또는 폭(m)',p+'.dimensions.width',{type:'number',hold:true}):'')+field('개소수',p+'.dimensions.count',{type:'number',hold:true})}</div>`+
   (a?.input_answers?dimResult(a)+quantityReview(a,selected):'');
 }
 if(section==='work')body=a?fields([...new Map([...a.answered,...a.questions].map(q=>[q.key,q])).values()].filter(q=>q.key!=='special'&&(q.key!=='phase'||a.family!=='scaffold')))+(a.family==='scaffold'?wizPhase(it,a):'')+quantityReview(a,selected):'';
 if(section==='special')body=specialPicker(p+'.answers.special','실제 특수 작업환경',info.special);
 if(section==='general')body=a?generalSection(it,selected,a):'';
 if(section==='cost')body=it.standard_mode==='direct_quote'?directQuoteForm(it,p):costItem(it,selected)+`<div class="row"><h3>이 품의 자재 내역</h3>${action('add-material','+ 자재 추가')}</div>`+
  draft.materials.map((m,i)=>m.allocations.every(x=>!x.item_id||x.item_id===it.id)?materialLine(m,i):
   m.allocations.some(x=>x.item_id===it.id)?notice(`${m.name||'자재'} · 여러 품에 배분된 자재는 재료비·경비 화면에서 검토합니다.`):'').join('');
 if((section==='work'||section==='general')&&!a)body=it.standard_mode==='direct_quote'?notice('직접견적의 근거와 비용은 재료비·경비에서 확인하세요.'):notice('품셈 분석 중입니다.');
 if(['qty','work','general'].includes(section))body+=`<div id="work-analysis">${(a?.result.blockers||[]).map(warn).join('')}</div>`+action('analyze','현재 답변으로 공량 확인','secondary small')+
  (a&&analyzedInputs.get(it)===analysisInput(it)&&a.result.resources?.length?workAnalysisSummary(a):'');
 return panel(from,body);
}
function openItemEdit(index){
 const original=draft,priorWizard=wiz,priorAnalysis=analysis;
 itemEdit={original,priorWizard,priorAnalysis,preview,dirty,step,selected,section:'work',index};
 draft=clone(draft);draft.item_edit_pending=true;
 selected=index;preview=null;analysis={};wiz=newWizard({stage:'work'});page=null;
 render();
}
function endItemEdit(apply){
 const e=itemEdit,edited=draft.items[e.index];
 const changed=JSON.stringify(edited)!==JSON.stringify(e.original.items[e.index])||JSON.stringify(draft.materials)!==JSON.stringify(e.original.materials);
 if(apply&&(edited.special_review_pending||!edited.work_name.trim())){
  note('작업명과 선택한 특수조건을 먼저 확인하세요.','hold');return;
 }
 const materials=draft.materials;
 clearInlineReview();analysisRevision++;draftRevision++;itemEdit=null;page=null;
 draft=e.original;wiz=e.priorWizard;step=e.step;selected=e.selected;analysis=e.priorAnalysis;preview=e.preview;dirty=e.dirty;
 if(apply&&changed){
  draft.items[e.index]=edited;draft.materials=materials;
  delete analysis[edited.id];itemsToRestore.add(edited);markDirty();
 }
 render();
 if(apply&&changed&&step===3)void previewNow();
 note(apply?'현재 품의 수정을 적용했습니다.':'현재 품의 수정을 취소했습니다.','ok');
}
function quantityInputLabel(it,unit){
 const u=workUnit(unit),name=it.work_name;
 if(u==='m2')return /비계/.test(name)?'품셈 기준 확인 면적(㎡)':'실제 작업 면적(㎡)';
 if(u==='m')return /보온/.test(name)?'보온 대상 배관 길이(m)':/배관/.test(name)?'작업 배관 길이(m)':'실제 작업 길이(m)';
 if(['kg','t'].includes(u))return `실측 또는 근거를 확인한 작업 중량(${unit})`;
 if(['개','개소','조'].includes(u))return `실제 작업 수량(${unit})`;
 return '기본 작업물량';
}
async function wizApplied(i){
 const it=draft.items[i];
 if(itemEdit)invalidateQuantityCosts(it);
 else invalidateCosts(it);
 if(it.answers.general_guided)invalidateGuided(i);
 try{
  const a=await analyzeCurrent(i,{quiet:true});
  if(a&&!a.result.resources.length)note('보류 · 작업조건과 미확정 사유를 확인하세요.','hold');
 }catch(error){
  wiz.analysisError.set(it,{key:analysisInput(it),message:error.message});
 }
 if(!page&&wizardVisible())render();
}
async function handle(b){const act=b.dataset.action,i=Number(b.dataset.index),j=Number(b.dataset.sub),it=draft.items[i],m=draft.materials[i];
 if(itemEdit&&(['wiz-exit','wiz-detail','wiz-add-item','add-item','remove-item','wiz-finish','wiz-direct','wiz-full','wiz-labor','export-labor','export','export-full','export-provisional','wiz-compose','wiz-next-item','item','step'].includes(act)||act==='rec-component'&&b.dataset.add)){
  note('현재 품의 수정을 적용하거나 취소한 뒤 이동하세요.','hold');return;
 }
 switch(act){
 case 'open-item-edit':case 'edit-result-item':return openItemEdit(i);
 case 'edit-section':
  itemEdit.section=b.dataset.value;wiz.stage=itemEdit.section==='standard'?'standard':'work';clearInlineReview();page=null;render();return;
 case 'apply-item-edit':return endItemEdit(true);
 case 'cancel-item-edit':return endItemEdit(false);
 case 'condition-review-start':{
  const p=b.dataset.path;
  set(p+'.condition_reviews',{});
  if(p.includes('.general_guided.'))invalidateGuided(selected);
  else uncheck(p.split('.').slice(0,5).join('.')+'.confirmed');
  render();return;
 }
 case 'rec-preview':return previewRecommendation(draft.items[selected]);
 case 'rec-send':{
  const c=draft.items[selected],entry=currentRecommendation(c);
  if(!entry?.preview||entry.sending)return;
  clearDialog();entry.sending=true;repaintRecommendation(c);
  void sendRecommendation(c,entry);return;
 }
 case 'rec-pick':case 'rec-component':case 'rec-confirm-scope':{
  const c=draft.items[selected],entry=currentRecommendation(c),group=entry?.result?.components[i];
  const a=analysis[c.id];
  if(a?.work_split_required||a?.scaffold_split_required||a?.questions.some(q=>q.key==='work_scope'))return;
  const choice=group?.candidates.find(x=>x.id===b.dataset.ref&&['match','conditional'].includes(x.fit));
  if(!choice||!wizardRuleMatches(c,choice.source.code,choice.source.division))return;
  if(act==='rec-pick'&&entry.result.components.length>1){
   const d=`data-index="${i}" data-ref="${attr(choice.id)}"`;
   openDialog('세부 작업 범위 확인',`<p>추천 작업 · ${esc(group.label)}</p><p>시공할 작업명을 직접 입력하세요. 품별로 실제 물량을 확인합니다.</p>${input('rec-work-name','세부 작업명',{max:300})}<div class="btns">${!c.quantity&&c.quantity_mode==='direct'?action('rec-component','현재 품을 이 작업으로 구체화','primary',d):''}${action('rec-component','새 품으로 추가','secondary',d+' data-add="1"')}</div>`);
   return;
  }
  if(act==='rec-pick'&&entry.result.clarification){
   const d=`data-index="${i}" data-ref="${attr(choice.id)}"`,source=choice.source;
   const refine=vagueValveName(c.work_name)?input('rec-scope-work','밸브 종류와 설비가 드러나는 작업명',
    {max:300,placeholder:'예: 일반 급수밸브 설치, 소방 알람밸브 설치'}):'';
   openDialog('품셈 적용 범위 확인',`<p>${esc(source.title)} · PDF ${source.page}쪽</p>${warn(entry.result.clarification)}${refine}
   ${box('rec-scope-confirmed','실제 작업 범위와 원문 품셈이 맞는지 확인했습니다.')}
   <div class="btns">${action('rec-confirm-scope','확인하고 이 품셈 선택','primary',d)}</div>`);
   return;
  }
  if(act==='rec-confirm-scope'){
   const name=$('rec-scope-work')?.value.trim();
   if($('rec-scope-work')&&(!name||vagueValveName(name)))throw new Error('밸브 종류와 설비가 드러나는 작업명을 입력하세요.');
   if(!$('rec-scope-confirmed')?.checked)throw new Error('실제 작업 범위와 원문 품셈을 확인하세요.');
   clearDialog();
   if(name&&name!==c.work_name){
    renameForSearch(c,name);
    return searchChangedScope();
   }
  }
  if(act==='rec-component'){
   const name=val('rec-work-name').trim();
   if(!name)throw new Error('실제 시공할 세부 작업명을 입력하세요.');
   if(draft.items.some(x=>x!==c&&x.work_name===name))throw new Error('같은 작업명의 품이 있습니다. 서로 다른 범위가 드러나도록 작업명을 입력하세요.');
   clearDialog();
   if(b.dataset.add){draft.items.push({...newItem(),work_name:name,component_of:c.component_of||c.work_name});selected=draft.items.length-1;}
   else{c.component_of=c.component_of||c.work_name;renameForSearch(c,name);}
   markDirty();
   return searchChangedScope();
  }
  return selectRecommendation(choice.source);
 }
 case 'wiz-phase':{
  const c=draft.items[selected],value=b.dataset.value,namePhase=analysis[c.id]?.scaffold_name_phase;
  if(namePhase&&namePhase!==value){
   const label={install:'설치',remove:'해체',both:'설치 및 해체'}[value];
   const proposed=c.work_name.replace(/(?:설치|해체|철거)(?:\s*(?:및|\/|·)?\s*(?:설치|해체|철거))?/,label);
   if(proposed===c.work_name||!confirm(`작업명에 적힌 범위와 선택한 범위가 다릅니다.\n기존: ${c.work_name}\n변경안: ${proposed}\n이 작업명으로 변경할까요?`))return;
   renameForSearch(c,proposed);
   return searchChangedScope();
  }else if(c.answers.phase===value)return;
  for(const k of ['install_m2','remove_m2','same_quantity'])delete c.answers[k];
  c.answers.phase=value;
  return wizApplied(selected);
 }
 case 'wiz-compose':{
  const names=[...$('content').querySelectorAll('.wiz-comp:checked')].map(e=>e.value);
  if(!names.length){note('포함할 작업을 하나 이상 선택하세요.');return}
  const c=draft.items[selected],first=WIZ_COMPONENTS[names[0]];
  const overlaps=names.filter(name=>componentDuplicates(WIZ_COMPONENTS[name],c).length);
  if(overlaps.length&&!confirm(`기존 품과 범위가 겹칠 수 있습니다. 별도 작업과 물량을 확인했습니까?\n${overlaps.join(', ')}`))return;
  c.component_of=c.work_name;c.unit=first.unit;c.quantity='';invalidateItem(selected,true);c.work_search_hint=first.name;
  const rest=names.slice(1).map(n=>({...newItem(),work_name:WIZ_COMPONENTS[n].name,unit:WIZ_COMPONENTS[n].unit,component_of:c.component_of}));
  draft.items.splice(selected+1,0,...rest);if(wizardVisible())wizStage('standard');else render();return;
 }
 case 'wiz-next-item':{
  const item=draft.items[i];if(!item)return;
  selected=i;wiz.itemId=null;
  if(item.phase_group)return wizStage('phase-group');
  if(item.valve_group)return wizStage('valve-table');
  const stage=wiz.itemStages[item.id];wizStage(['name','standard','qty','work','cost'].includes(stage)?stage:item.work_name.trim()?'work':'name');return;
 }
 case 'wiz-start':return resumeWizard();
 case 'wiz-exit':case 'wiz-detail':pauseWizard();return go(act==='wiz-detail'?1:step);
 case 'wiz-next-info':{if(!draft.title.trim()||!draft.design_date||!draft.trades.length){note('공사명, 설계기준일, 공종을 확인하세요.');return}const application=standardApplication();if(application.hold){note(application.message,'hold');return}await syncCalculationSources();if(!draft.items.length){draft.items.push(newItem());selected=0;markDirty();}wizStage('work');return;}
 case 'wiz-name':{
  const c=draft.items[selected];if(!c?.work_name.trim()){note('작업명을 입력하세요.');return;}
  wizStage(c.answers.rule_key||c.answers.pilot_standard?'qty':'standard');return;
 }
 case 'source-zoom':{
  const view=$('source-zoom-view');if(!view)return;
  const level=Math.max(0.75,Math.min(2.5,Number(view.dataset.level)+Number(b.dataset.value)*0.25));
  view.dataset.level=String(level);view.style.width=`${level*100}%`;
  view.querySelector('.question-source-boxes span')?.scrollIntoView({block:'center',inline:'center'});return;
 }
 case 'wiz-pilot-method':{
  const c=draft.items[selected],code=b.dataset.value==='lifting'?'2-7-3':'2-7-2';
  const candidate=analysis[c.id]?.candidates.find(x=>x.code===code&&x.pilot==='scaffold');
  if(!candidate)throw new Error('내장 품셈의 원문을 다시 확인하세요.');
  return openDesignMethods(c,candidate,{pilot:true});
 }
 case 'wiz-qty':{
  const c=draft.items[selected];
  if(c.quantity_mode==='direct'&&(c.phase_group&&!insulationParts(c)||analysis[c.id]?.family==='insulation')&&c.unit&&workUnit(c.unit)!=='m'){
   note('직관 보온 물량은 실제 길이(m)로 입력하세요. 개수와 면적은 길이로 바꿔 쓰지 않습니다.','hold');return;
  }
  if(c.quantity_mode==='direct'&&!b.dataset.keepQuantity&&(!c.unit||!(Number(c.quantity)>0))){
   note('단위와 0보다 큰 물량을 입력하세요.');return;
  }
  if(c.quantity_mode==='dimensions'){
   const a=await analyzeCurrent(selected,{reuse:true,quiet:true});
   if(!a?.quantity||!a.input_answers.quantity_rows){note(a?.warnings[0]||'치수와 산출 행을 확인하세요.','hold');return;}
  }
  wizStage(c.answers.rule_key||c.answers.pilot_standard?'work':'standard');
  const a=await analyzeCurrent(selected,{reuse:true,quiet:true});
  if(a&&!a.result.resources.length)note('보류 · 작업조건과 미확정 사유를 확인하세요.','hold');
  return;
 }
 case 'resolve-work-quantity':{
  const a=analysis[it.id],link=a?.linked_quantity,conflicts=a?.result.quantity_conflicts;
  if(!link||!conflicts?.length||analyzedInputs.get(it)!==analysisInput(it))return;
  if(b.dataset.value==='rule'){
   const values=[...new Set(conflicts.map(x=>x.value))];
   if(values.length!==1||values[0]==null)return;
   it.quantity=values[0];it.unit=link.unit;
  }
  for(const key of link.keys)delete it.answers[key];
  invalidateCosts(it);invalidateGuided(i);
  for(const scope of Object.values(it.answers.general_conditions||{}))scope.confirmed=false;
  markDirty();if(!wizardVisible())render();return analyzeCurrent(i);
 }
 case 'wiz-retry':{const c=draft.items[selected];wiz.analysisError.delete(c);delete analysis[c.id];render();return;}
 case 'wiz-search':return openWizardSearch();
 case 'work-target':{
  const it=draft.items[selected];
  if(it.work_target!==b.dataset.value)invalidateItem(selected,true);
  set(`items.${selected}.work_target`,b.dataset.value);return analyzeCurrent(selected);
 }
 case 'facility-scope':case 'facility-reset':{
  const item=draft.items[selected],value=b.dataset.value||'';
  if(item.facility_scope!==value)invalidateItem(selected,true);
  item.facility_scope=value;markDirty();
  if(item.facility_scope==='other')return openWizardSearch();
  if(item.facility_scope==='maintenance'&&wizardVisible()){render();return;}
  return analyzeCurrent(selected);
 }
 case 'wiz-scaffold-kind':case 'wiz-coating':case 'wiz-paint-method':{
  const c=draft.items[selected],key={ 'wiz-scaffold-kind':'scaffold_kind','wiz-coating':'coating_kind','wiz-paint-method':'coating_method' }[act];
  invalidateItem(selected,true);c[key]=b.dataset.value;
  if(act==='wiz-scaffold-kind'){wizStage('standard');return;}
  if(act==='wiz-coating'&&c.coating_kind==='general'){render();return;}
  wizStage('standard');return;
 }
 case 'wiz-scope-reset':{
  const c=draft.items[selected];
  delete c.scaffold_kind;delete c.coating_kind;delete c.coating_method;
  invalidateItem(selected,true);wizStage('standard');return;
 }
 case 'wiz-back-name':wizStage('name');return;
 case 'wiz-back-qty':wizStage('qty');return;
 case 'method-valve-removal':return openPlantValveRemoval(it,analysis[it.id]);
 case 'method-removal':return openRemovalMethod(it,analysis[it.id]);
 case 'label-work':{
  if(!it)return;
  openDialog('표시 작업명 수정',notice('여기서 수정하는 이름은 설계서에 표시합니다. 시공 범위와 품셈은 현재 선택을 사용합니다.')+
   input('item-display-name','표시 이름',{value:it.work_name,max:300})+
   action('save-work-label','표시 이름 적용','primary',`data-index="${i}"`));
  return;
 }
 case 'save-work-label':{
  if(!it)return;
  const label=val('item-display-name').trim();
  if(!label)return note('표시할 작업명을 입력하세요.','hold');
  if(label.length>300)return note('표시 작업명은 300자 이내로 입력하세요.','hold');
  clearDialog();
  if(label===it.work_name)return;
  it.scope_work_name||=it.work_name;
  it.work_name=label;it.standard_selection=standardSelection(it);
  delete analysis[it.id];markDirty();render();return;
 }
 case 'release-standard':{
  if(!it)return;
  releaseStandard(it,i);
  if(!['phase-group','valve-table'].includes(wiz.stage)){selected=i;return wizStage('standard');}
  render();return;
 }
 case 'toggle-exclusion':{
  if(!it)return;
  if(!it.exclusion_reason){
   openDialog('산출 항목 제외',`<p>${esc(it.work_name)}</p>`+
    input('work-exclusion-reason','계약 범위에서 제외하는 사유',{max:300,wide:true})+
    action('save-exclusion','사유를 기록하고 제외','primary',`data-index="${i}"`));
   return;
  }
  delete it.exclusion_reason;
  for(const material of draft.materials)
   if(material.allocations.some(row=>row.item_id===it.id))material.scope_confirmed=false;
  markDirty();render();return;
 }
 case 'save-exclusion':{
  if(!it)return;
  const reason=val('work-exclusion-reason').trim();
  if(!reason)return note('산출 제외 사유를 입력하세요.','hold');
   if(reason.length>300)return note('제외 사유는 300자 이내로 입력하세요.','hold');
  it.exclusion_reason=reason;clearDialog();
  for(const material of draft.materials)
   if(material.allocations.some(row=>row.item_id===it.id))material.scope_confirmed=false;
  markDirty();render();return;
 }
 case 'wiz-phase-start':return beginPhaseGroup(draft.items[selected],b.dataset.value);
 case 'insulation-target':return wizStage('insulation-target');
 case 'set-insulation-target':{
  const row=draft.items[selected],phase=analysis[row.id]?.insulation_phase,target=b.dataset.value;
  if(!phase||row.phase_group||!Object.hasOwn(INSULATION_TARGETS,target))return;
  const key=INSULATION_TARGETS[target];
  const priorSize=row.answers.size_mm||row.answers.diameter_mm,priorThickness=row.answers.thickness_mm;
  if(key&&row.unit!=='개'&&row.quantity&&
     !confirm(`기존 물량 ${row.quantity} ${row.unit}을 별도 보존하고 부속 개수를 새로 확인할까요?`))return;
  row.scope_work_name=`플랜트 ${key?target:'배관 직관'} 보온재 ${phase==='remove'?'해체':'설치'}`;
  row.insulation_target=key?'parts':'pipe';row.insulation_detail=target;
  delete row.answers.work_scope;
  if(key){
   if(row.unit!=='개'&&row.quantity){
    row.insulation_prior_quantity={quantity:row.quantity,unit:row.unit};
    row.quantity='';
   }
   row.unit='개';
   if(row.answers.pilot_standard||row.answers.rule_key&&!row.answers.rule_key.endsWith(':parts'))releaseStandard(row,selected);
   row.answers.part=key;
   if(priorSize!=null)row.answers.size_mm=priorSize;
   if(priorThickness!=null)row.answers.thickness_mm=priorThickness;
  }
  if(!row.unit)row.unit='m';
  row.phase_group={id:id(),title:row.work_name,mode:phase,phase};
  row.standard_selection=standardSelection(row);
  invalidateItem(selected,false,[]);return wizStage('phase-group');
 }
 case 'insulation-install-phase':{
  const row=draft.items[selected],group=row?.phase_group;
  if(group?.mode!=='remove'||draft.items.length>=100)return;
  const rows=phaseRows(row),added=newItem(),parts=insulationParts(row);
  for(const other of rows)other.phase_group.mode='replace';
  added.phase_group={...group,phase:'install'};
  added.insulation_target=parts?'parts':'pipe';
  added.insulation_detail=row.insulation_detail;
  added.work_name=`플랜트 ${parts?(row.insulation_detail||'부속품'):'배관 직관'} 보온 신규 설치`;
  added.unit=parts?'개':'m';
  if(parts&&row.answers.part)added.answers.part=row.answers.part;
  draft.items.splice(draft.items.indexOf(rows.at(-1))+1,0,added);
  markDirty();render();return;
 }
 case 'wiz-phase-group':shareNoSpecial(draft.items[selected]);return wizStage('phase-group');
 case 'insulation-finish':
  wizStage('phase-group');
  if(dirty||!draftId)await save();
  return;
 case 'wiz-phase-row':selected=i;return wizStage(partsWrongRule(it)?'standard':it.answers.rule_id||it.answers.pilot_standard?'work':'standard');
 case 'parts-other-search':selected=i;return openWizardSearch();
 case 'insulation-bulk-apply':{
  const phase=val('insulation-bulk-phase'),unit=val('insulation-bulk-unit');
  const key=b.dataset.value,value=val('insulation-bulk-'+key);
  if(!phase||!unit)return note('적용 단계와 대상을 선택하세요.','hold');
  if(unit==='all'&&['quantity','material'].includes(key))
   return note('이 항목은 단위를 구분해 적용합니다. 직관(m) 또는 부속품(개)을 선택하세요.','hold');
  if(!value||['size_mm','thickness_mm','quantity'].includes(key)&&!(Number.isFinite(Number(value))&&Number(value)>0)||
     key==='quantity'&&unit==='개'&&!Number.isSafeInteger(Number(value)))
   return note('구경·두께·물량은 0보다 커야 하고 부속품 수량은 정수여야 합니다.','hold');
  const excluded=[];
  let applied=0,unitChanged=0;
  for(const [position,row] of phaseRows(it).entries()){
   const rowUnit=insulationParts(row)?'개':'m';
   const reason=phase!=='all'&&row.phase_group.phase!==phase?'선택 단계 외':
    unit!=='all'&&rowUnit!==unit?'선택 대상 외':row.exclusion_reason?`산출 제외 (${row.exclusion_reason})`:
    row.standard_mode==='direct_quote'?'별도 직접비 검토':
    key==='target'&&row.insulation_detail===value?'이미 같은 대상':
    row.quantity_mode!=='direct'&&(key==='quantity'||key==='target'&&rowUnit!==(INSULATION_TARGETS[value]?'개':'m'))?'치수 산출 행 · 개별 검토':
    key==='quantity'&&row.unit&&workUnit(row.unit)!==unit?'입력 단위 불일치':
    key==='material'&&(unit!=='m'||row.phase_group.phase!=='remove')?'4-1-4 직관 해체 재질 대상 외':'';
   if(reason){excluded.push(`${position+1}행 ${reason}`);continue;}
   applied++;
   if(key==='target'){if(changeInsulationTarget(row,value,true))unitChanged++;continue;}
   const index=draft.items.indexOf(row);
   const path=['quantity','insulation_material'].includes(key)?key:'answers.'+insulationKey(row,key);
   if(key==='quantity'&&!row.unit)set(`items.${index}.unit`,unit);
   if(String(get(`items.${index}.${path}`))===value)continue;
   set(`items.${index}.${path}`,value);
   invalidateItem(index,false,key==='quantity'?['rule_qty','quantity_m']:[]);
  }
  render();
  note(`${applied}행 적용${unitChanged?` · 단위 변경 ${unitChanged}행, 새 물량 입력 필요`:''}${excluded.length?` · 적용 제외 ${excluded.length}행 (${excluded.join(' / ')})`:''}`,applied?'ok':'hold');return;
 }
 case 'parts-removal-review':{
  if(!it?.phase_group||!insulationParts(it)||it.phase_group.phase!=='remove')return;
  selected=i;const a=await analyzeCurrent(i,{quiet:true});
  const c=a?.candidates.find(x=>x.code==='4-1-7'&&x.page===979);
  if(!c)return note('4-1-7 원문 후보를 찾지 못했습니다.','hold');
  return openDesignMethods(it,{...c,title:'부속품 보온재 철거 · 13-3-1 개당 × 4-1-7 보온재'},{rules:a.rule_options.filter(r=>r.rule_key===PARTS_REMOVAL_KEY),definitions:(c.definitions||[]).filter(d=>d.name==='maint-4-1-7-removal-of-13-3-1-parts.json'),pilot:false});
 }
 case 'insulation-rule':{
  if(!it?.phase_group||it.phase_group.mode==='reinstall')return;
  const phase=it.phase_group.phase,parts=insulationParts(it),key=b.dataset.key,peers=insulationPeers(it);
  const rule=insulationAnalysis(draft.items[selected])?.rule_options.find(r=>r.rule_key===key&&!r.stale_base&&!r.stale_excerpt);
  if(phase==='remove'?(parts?(!rule||key!==PARTS_REMOVAL_KEY):key!=='insulation'):(!rule||key!=='기계설비:13-3-1:'+(parts?'parts':'pipe')))return;
  const identity=rule?.rule_id||'insulation';
  const wrong=rule?.rule_key===PARTS_REMOVAL_KEY?peers.filter(partsWrongRule):[];
  if(wrong.length&&!confirm(`해체 행 ${wrong.length}개의 설치 규칙을 승인된 해체 규칙으로 바꿀까요? 규격과 물량은 유지합니다.`))return;
  for(const row of peers.filter(row=>scheduleRuleNeeded(row,rule,rule?null:'insulation')||wrong.includes(row)))
   if(rule?.rule_key===PARTS_REMOVAL_KEY)replacePartsInstallRule(row,rule);else pinScheduleRule(row,rule,'insulation','insulation');
  const linked=peers.filter(row=>ruleIdentity(row)===identity);
  const anchor=linked[0]&&insulationAnchor(linked[0]);
  if(!anchor)return;
  if(commonConfirmed(anchor,anchor.insulation_common)){
   propagateConditions(anchor,linked,anchor.insulation_common.values,'insulation_shared');
   render();return;
  }
  selected=draft.items.indexOf(anchor);return wizStage('insulation-common');
 }
 case 'insulation-common':
  if(!it?.phase_group||!ruleIdentity(it)||it.exclusion_reason)return;
  selected=i;return wizStage('insulation-common');
 case 'insulation-add':{
  const current=draft.items[selected],group=current?.phase_group;
  if(!group||draft.items.length>=100)return;
  const copy=b.dataset.value==='copy';
  const phase=copy?it.phase_group.phase:b.dataset.phase;
  if(!copy&&!Object.hasOwn(INSULATION_TARGETS,b.dataset.value))return;
  const detail=copy?it.insulation_detail:b.dataset.value;
  const parts=copy?insulationParts(it):detail!=='직관';
  const related=phaseRows(current).filter(row=>row.phase_group.phase===phase);
  if(!related.length)return;
  const template=copy?it:related.find(row=>!row.exclusion_reason&&insulationParts(row)===parts);
  const row=newItem();
  row.phase_group={...group,phase};row.insulation_target=parts?'parts':'pipe';
  if(detail)row.insulation_detail=detail;
  const target=parts?(detail||'부속품'):'배관';
  row.work_name=copy?(template.scope_work_name||template.work_name):
   (phase==='remove'?`플랜트 ${target} 보온재 해체`:`플랜트 ${target} 보온 ${group.mode==='reinstall'?'재설치':'신규 설치'}`);
  row.unit=parts?'개':'m';
  if(template){
   row.answers=clone(template.answers);
   for(const key of ['rule_qty','quantity_m','general_conditions','general_guided'])delete row.answers[key];
   if(!copy)for(const key of ['part','size_mm','diameter_mm','thickness_mm','material'])delete row.answers[key];
   if(copy&&template.quantity_mode==='direct')row.quantity=template.quantity;
   if(copy&&template.insulation_material)row.insulation_material=template.insulation_material;
   if(copy&&template.quantity_mode!=='direct')for(const key of ['quantity_mode','dimension_type','dimension_rows','dimension_output_unit','dimensions'])
    if(Object.hasOwn(template,key))row[key]=clone(template[key]);
   row.standard_selection=standardSelection(row);
   if(!copy){
    const peers=insulationRulePeers(template),anchor=peers.find(other=>commonConfirmed(other,other.insulation_common));
    for(const key of INSULATION_COMMON_KEYS)delete row.answers[key];
    if(anchor){Object.assign(row.answers,clone(anchor.insulation_common.values));row.insulation_shared=clone(anchor.insulation_common.values);}
   }
  }
  if(!copy&&parts)row.answers.part=INSULATION_TARGETS[detail];
  draft.items.splice(draft.items.indexOf(copy?it:related.at(-1))+1,0,row);
  selected=draft.items.indexOf(current);markDirty();render();return;
 }
 case 'insulation-remove':{
  if(!it?.phase_group)return;
  const next=phaseRows(it).find(row=>row!==it&&row.phase_group.phase===it.phase_group.phase);
  if(!next)return;
  if(draft.materials.some(m=>m.allocations.some(a=>a.item_id===it.id))){note('이 규격에 연결된 자재 배분을 먼저 확인하세요.');return;}
  if(!confirm('이 보온 규격 행과 개별 조건을 삭제할까요?'))return;
  delete analysis[it.id];delete wiz.itemStages[it.id];clearTimeout(answerTimers.get(it));
  draft.items.splice(i,1);selected=draft.items.indexOf(next);markDirty();render();return;
 }
 case 'wiz-phase-share':case 'apply-phase-share':{
  if(!it?.phase_group)return;
  const parts=insulationParts(it),unit=parts?'개':'m';
  const options=insulationCounterparts(it);
  if(act==='wiz-phase-share'&&options.length>1){
   openDialog('같은 보온 대상을 선택하세요',choice('insulation-copy-target','물량·구경을 복사할 행',options.map(row=>[row.id,
    `품 ${draft.items.indexOf(row)+1} · ${row.work_name} · ${row.quantity||'물량 미입력'} ${row.unit}`]))+
    action('apply-phase-share','같은 대상 확인 · 복사','primary',`data-index="${i}"`));
   return;
  }
  const other=act==='apply-phase-share'?options.find(row=>row.id===val('insulation-copy-target')):options[0];
  if(act==='apply-phase-share')clearDialog();
  if(!other||other.quantity_mode!=='direct')return;
  const a=analysis[it.id],quantity=a?.unit===unit?a.quantity:it.unit===unit&&it.quantity_mode==='direct'?it.quantity:null;
  const key=row=>row.phase_group.phase==='remove'&&!parts?'diameter_mm':'size_mm';
  const size=it.answers[key(it)]||a?.input_answers[key(it)];
  if(!quantity&&!size){note('이 단계의 길이(m) 또는 실제 구경을 먼저 입력하세요.','hold');return;}
  if((quantity&&other.quantity&&(String(other.quantity)!==String(quantity)||other.unit!==unit)||size&&other.answers[key(other)]&&other.answers[key(other)]!==size||
      parts&&other.answers.part&&other.answers.part!==it.answers.part)&&!confirm('같은 대상의 물량과 구경으로 다른 단계의 입력을 바꿀까요?'))return;
  if(quantity){other.quantity=String(quantity);other.unit=unit;}
  if(size)other.answers[key(other)]=String(size);
  if(parts&&it.answers.part)other.answers.part=it.answers.part;
  invalidateItem(draft.items.indexOf(other),false);
  render();return;
 }
 case 'wiz-valve-start':return beginValveGroup(draft.items[selected],b.dataset.value);
 case 'wiz-valve-table':shareNoSpecial(draft.items[selected]);return wizStage('valve-table');
 case 'confirm-valve-target':{
  if(!it?.valve_group||it.valve_group.phase!=='remove'||!confirm(`“${it.work_name}”의 현장 약어를 직접 확인했습니다. 독립 플랜트 밸브 철거 범위로 품셈을 검토할까요?`))return;
  it.scope_work_name='플랜트 밸브 기존품 철거';
  it.standard_selection=standardSelection(it);
  invalidateItem(i,false,[]);await analyzeCurrent(i,{quiet:true});render();return;
 }
 case 'restore-valve-pair':{
  if(!it?.valve_group||it.valve_group.mode!=='reinstall')return;
  const other=valvePair(it,true).find(row=>row!==it);
  if(other?.valve_pair_id&&other.valve_pair_id!==it.valve_pair_id)
   return note('이 행은 이미 다른 단계의 규격과 연결되어 있습니다. 같은 대상을 확인한 후 규격을 각각 입력하세요.','hold');
  if(!other?.answers.valve_type||!other.answers.pressure||!other.answers.size_mm||!other.quantity)
   return note('연결 단계의 접속·구경·사용압력과 수량을 먼저 확인하세요.','hold');
  if(!confirm(`같은 밸브인지 확인하세요. ${other.answers.valve_type} · ${other.answers.size_mm} mm · ${other.answers.pressure} · ${other.quantity}개를 이 행에 복사할까요?`))return;
  for(const key of ['valve_type','valve_size','size_mm','pressure'])if(other.answers[key]!=null)it.answers[key]=other.answers[key];
  it.quantity=other.quantity;it.unit='개';
  it.valve_pair_id=other.valve_pair_id=other.valve_pair_id||id();
  invalidateItem(i,false,[]);render();return;
 }
 case 'group-direct-basis':{
  if(workGroup(it)?.mode!=='reinstall'&&!(it?.phase_group?.phase==='remove'&&insulationParts(it)))return;
  selected=i;
  if(it.standard_mode==='direct_quote')return wizStage('work');
  return beginDesignQuote(it,null);
 }
 case 'wiz-valve-base':{
  const row=valveRows(draft.items[selected]).find(item=>item.valve_group.phase==='install');
  if(!row)return;
  selected=draft.items.indexOf(row);
  const a=await analyzeCurrent(selected,{quiet:true});
  if(draft.items[selected]!==row||wiz.stage!=='valve-table')return;
  return openCandidateMethods(row,a?.candidates.find(c=>c.code==='13-1-3'&&c.page===790),a);
 }
 case 'wiz-reuse-name-answers':{
  const row=draft.items[selected],previous=row.name_answer_review;
  if(!previous||previous.rule!==row.answers.rule_id||previous.hash!==standardContext().document_hash)return;
  const checks=[...$('content').querySelectorAll('[data-reuse-answer]:checked')];
  if(!checks.length){note('현재 작업에 그대로 적용되는 답변을 하나 이상 선택하세요.');return;}
  for(const check of checks){
   const key=check.dataset.reuseAnswer;
   if(Object.hasOwn(previous.answers,key))set(`items.${selected}.answers.${key}`,previous.answers[key]);
  }
  return wizApplied(selected);
 }
 case 'wiz-valve-row':selected=i;return wizStage(it.answers.rule_id?'work':'standard');
 case 'wiz-valve-previous':return wizStage(draft.items[selected].answers.rule_id?'work':'standard');
 case 'return-review':{
  shareNoSpecial(draft.items[selected]);if(draftId&&dirty)await save();
  const back=wiz.reviewReturn;
  delete wiz.reviewReturn;
  return wizStage(back||'labor');
 }
 case 'wiz-valve-common':
  if(!it?.valve_group||!it.answers.rule_id||it.exclusion_reason)return;
  selected=i;return wizStage('valve-common');
 case 'valve-title':{
  const row=draft.items[selected];
  openDialog('상위 작업 표시명 수정',input('valve-display-title','설계서 표시명',{value:row.valve_group.title,max:300})+
   action('valve-title-save','표시 이름 적용','primary',`data-index="${selected}"`));
  return;
 }
 case 'valve-title-save':{
  const title=val('valve-display-title').trim();
  if(!title||title.length>300)return note('표시명을 300자 이내로 입력하세요.','hold');
  for(const row of valveRows(it)){
   if(analysis[it.id]?.valve_intent_pending)row.valve_intent_unconfirmed=true;
   row.valve_group.title=title;
  }
  clearDialog();markDirty();render();return;
 }
 case 'valve-confirm-mode':{
  const current=draft.items[selected],mode=b.dataset.value;
  if(!current?.valve_group||current.valve_group.mode!=='replace'||!['replace','reinstall'].includes(mode))return;
  for(const row of valveRows(current)){
   if(mode==='reinstall'){
    row.valve_group.mode=mode;
    delete row.answers.removal_reuse;
    delete row.valve_common;delete row.valve_shared;
    if(row.valve_group.phase==='install')row.scope_work_name='플랜트 밸브 기존품 재취부';
   }else row.valve_intent_confirmed='replace';
   delete row.valve_intent_unconfirmed;
   invalidateItem(draft.items.indexOf(row),false,[]);
  }
  await analyzeCurrent(selected,{reuse:true,quiet:true});render();return;
 }
 case 'valve-bulk-apply':{
  const phase=val('valve-bulk-phase'),key=b.dataset.value,value=val('valve-bulk-'+key);
  const specs=analysis[it.id]?.valve_specs||[];
  if(!value||(['size_mm','quantity'].includes(key)&&!(Number.isSafeInteger(Number(value))&&Number(value)>0)))
   return note('적용할 값 또는 0보다 큰 정수를 입력하세요.','hold');
  const rows=scheduleRows(valveRows(it),phase);
  for(const row of rows){
   if(String(key==='quantity'?row.quantity:row.answers[key])!==value)editValveSpec(row,key,value,specs);
  }
  const conflicts=rows.filter(row=>valveSpecConflict(row,specs)).length;
  render();
  note(`${rows.length}행에 적용했습니다. 규격 조합 재검토 ${conflicts}행.`,conflicts?'hold':'ok');return;
 }
 case 'wiz-valve-preview':await analyzeAll();render();return;
 case 'wiz-valve-add':{
  if(!it?.valve_group)return;
  const templates=valvePair(it,true),current=draft.items[selected];
  if(draft.items.length+templates.length>100)return;
  const copy=b.dataset.value==='copy', keys=['rule_key','rule_id','rule_revision',...VALVE_COMMON_KEYS];
  const pair=templates.length===2?id():null;
  for(const template of templates){
   const row=newItem();
   Object.assign(row,{work_name:template.scope_work_name||template.work_name,unit:'개',quantity:copy?it.quantity:'',valve_group:{...template.valve_group}});
   if(pair)row.valve_pair_id=pair;
   const defaults=valvePeers(template).map(other=>other.valve_common).find(common=>
    common?.rule===template.answers.rule_id&&common.hash===standardContext().document_hash);
   row.answers=Object.fromEntries(keys.filter(k=>template.answers[k]!=null&&(copy||!defaults||!VALVE_COMMON_KEYS.includes(k))&&
    (k!=='special'||sameAnswer(template.answers.special,['해당 없음']))).map(k=>[k,clone(template.answers[k])]));
   if(!copy&&defaults){Object.assign(row.answers,clone(defaults.values));row.valve_shared=clone(defaults.values);}
   if(template.valve_intent_confirmed)row.valve_intent_confirmed=template.valve_intent_confirmed;
   if(copy)for(const key of ['valve_type','valve_size','size_mm','pressure'])if(it.answers[key]!=null)row.answers[key]=it.answers[key];
   row.standard_selection=standardSelection(row);
   const last=valveRows(template).filter(other=>other.valve_group.phase===template.valve_group.phase).at(-1);
   draft.items.splice(draft.items.indexOf(last)+1,0,row);
  }
  selected=draft.items.indexOf(current);
  markDirty();render();return;
 }
 case 'wiz-valve-remove':{
  if(!it?.valve_group||valveRows(it).filter(row=>row.valve_group.phase===it.valve_group.phase).length<2)return;
  const removing=valvePair(it);
  if(draft.materials.some(m=>m.allocations.some(x=>removing.some(row=>row.id===x.item_id)))){note('이 규격에 연결된 자재 배분을 먼저 확인하세요.');return;}
  if(!confirm('이 규격 행과 개별 조건을 삭제할까요?'))return;
  const next=valveRows(it).find(row=>!removing.includes(row));
  for(const row of removing){
   delete analysis[row.id];delete wiz.itemStages[row.id];clearTimeout(answerTimers.get(row));
   draft.items.splice(draft.items.indexOf(row),1);
  }
  selected=draft.items.indexOf(next);
  markDirty();render();return;
 }
 case 'wiz-valve-rule':{
  const current=draft.items[selected],phase=b.dataset.value;
  const rule=analysis[current.id]?.rule_options.find(r=>r.rule_key===b.dataset.key&&!r.stale_base&&!r.stale_excerpt&&r.phases.includes(phase));
  if(!current.valve_group||!rule||!(rule.code==='13-1-3'||rule.base_code==='13-1-3'))return;
  const peers=scheduleRows(valveRows(current),phase);
  if(peers.some(row=>analysis[row.id]?.valve_intent_pending||row.valve_intent_unconfirmed))
   return note('철거와 설치의 실제 작업 범위를 먼저 확인하세요.','hold');
  for(const row of peers.filter(row=>scheduleRuleNeeded(row,rule)))pinScheduleRule(row,rule,null,'valve');
  const linked=peers.find(row=>row.answers.rule_id===rule.rule_id);
  if(!linked)return;
  const anchor=valveAnchor(linked);
  if(valveCommonConfirmed(anchor)){
   propagateConditions(anchor,valvePeers(anchor),anchor.valve_common.values,'valve_shared');
   render();return;
  }
  selected=draft.items.indexOf(anchor);
  return wizStage('valve-common');
 }
 case 'wiz-valve-share':case 'insulation-share':{
  const valve=act==='wiz-valve-share',kind=valve?'valve':'insulation';
  if(!(valve?it?.valve_group:it?.phase_group)||!ruleIdentity(it)||it.exclusion_reason)return;
  if(it.special_review_pending&&sameAnswer(it.answers.special,['해당 없음']))delete it.special_review_pending;
  const a=await analyzeCurrent(i,{reuse:true,quiet:true});
  const keys=valve?VALVE_COMMON_KEYS:INSULATION_COMMON_KEYS,peers=valve?valvePeers(it):insulationRulePeers(it);
  const values=checkedCommonValues(it,a,keys);
  if(!Object.keys(values).length||a.questions.some(q=>keys.includes(q.key)))
   return note('표시된 공통 질문을 먼저 확인하세요. 개별 특수환경은 이 단계의 각 규격에서 검토할 수 있습니다.','hold');
  it[kind+'_common']={rule:ruleIdentity(it),hash:standardContext().document_hash,values:clone(values)};
  propagateConditions(it,peers,values,kind+'_shared');
  markDirty();
  let unresolved=0;
  for(const row of peers){
   const checked=await analyzeCurrent(draft.items.indexOf(row),{reuse:true,quiet:true});
   if(checked?.questions.length||checked?.result.status!=='resource_quantity_calculated')unresolved++;
  }
  const back=wiz.reviewReturn;
  delete wiz.reviewReturn;
  if(draftId&&dirty)await save();
  wizStage(back||(valve?'valve-table':'phase-group'));
  note(`같은 단계·승인 규칙 ${peers.length}행의 공통 조건을 확인했습니다. 규격·물량 또는 개별 조건 확인 ${unresolved}행.`,unresolved?'hold':'ok');return;
 }
 case 'wiz-work':{
  const row=draft.items[selected];
  return wizStage(wiz.stage==='labor'&&row?.phase_group?'phase-group':wiz.stage==='labor'&&row?.valve_group?'valve-table':'work');
 }
 case 'wiz-unsure':{
  const help=$(b.dataset.help||'question-help');
  if(help){help.open=true;focusInput(help.querySelector('summary'));}
  note('답변을 보류했습니다. 도면·시방서·규격표에서 확인할 항목을 펼쳤습니다.','hold');return;
 }
 case 'wiz-answer':{
  const path=`items.${selected}.answers.${b.dataset.key}`,value=JSON.parse(b.dataset.json);
  if(get(path)===value)return;
  if(b.dataset.key==='method'&&analysis[it.id]?.family==='scaffold'&&['manual','lifting'].includes(value)){
   invalidateItem(selected,true);Object.assign(it.answers,{pilot_standard:'scaffold',method:value});
   return finishStandardSelection(it,'㎡');
  }
  set(path,value);return wizApplied(selected);
 }
 case 'wiz-small-change':
  set(`items.${selected}.answers.small_quantity`,'');return wizApplied(selected);
 case 'wiz-small-basis':{
  const path=`items.${selected}.answers.small_quantity_basis`,item=draft.items[selected];
  const control=locateDesignField(path),value=control?.value.trim()||'';
  if(value.length<5||value.length>1000){note('현장 근거를 5~1,000자로 입력하세요.','hold');control?.focus();return;}
  set(path,value);
  item.answers.small_quantity_basis_choice=item.answers.small_quantity;
  return wizApplied(selected);
 }
 case 'wiz-answer-num':{
  const c=draft.items[selected],key=b.dataset.key,a=analysis[c.id],q=a&&pendingQuestion(c,a);
  if(q?.key!==key||q.kind!=='number')return;
  const path=`items.${selected}.answers.${key}`;
  const el=$('content').querySelector(`[data-path="${path}"]`),v=(el?.value||'').trim();
  if(!v||!Number.isFinite(Number(v))){note('숫자를 입력하세요.');return;}
  const labels={'<':'미만','<=':'이하','>':'초과','>=':'이상'};
  const n=Number(v),checks={'<':b=>n<b,'<=':b=>n<=b,'>':b=>n>b,'>=':b=>n>=b};
  for(const [op,limit] of q.numeric?.bounds||[['>','0']]){
   if(!checks[op](Number(limit))){note(`${limit}${q.numeric?.unit||''} ${labels[op]}의 값을 입력하세요.`);return;}
  }
  set(path,v);return wizApplied(selected);
 }
 case 'wiz-special-apply':{
  const c=draft.items[i];
  if(!c.answers.special?.length){note('실제 조건, 해당 없음 또는 확인 필요를 명시적으로 선택하세요.','hold');return;}
  delete c.special_review_pending;
  if(c.answers.special.includes('해당 없음')){
   delete c.answers.general_conditions;delete c.answers.general_guided;
  }else{
   syncSpecialScopes(c,i);
  }
  wiz.special=false;markDirty();await analyzeCurrent(i,{quiet:true});render();return;
 }
 case 'wiz-has-special':wiz.special=true;render();return;
 case 'wiz-no-special':{
  const c=draft.items[selected],had=(c.answers.special||[]).some(x=>x!=='해당 없음')||c.answers.general_conditions||c.answers.general_guided;
  if(had&&!confirm('이 품의 특수 작업환경을 실제로 "해당 없음"으로 확정하고 입력했던 할증 검토를 삭제할까요?\n취소하면 조건과 검토를 그대로 둡니다.'))return;
  c.answers.special=['해당 없음'];delete c.answers.general_conditions;delete c.answers.general_guided;wiz.special=false;
  if(c.valve_shared)delete c.valve_shared.special;
  invalidateCosts(c);markDirty();
  const a=await analyzeCurrent(selected);
  if(had&&a?.result.resources.length&&!a.questions.length)wizStage('cost');
  else render();
  return;
 }
 case 'wiz-labor':shareNoSpecial(draft.items[selected]);await syncCalculationSources();if(draftId&&dirty)await save();wizStage('labor');return;
 case 'wiz-cost':wizStage('cost');return;
 case 'wiz-mat':changeMaterialSupply(selected,b.dataset.value);render();return;
 case 'wiz-exp':{
  const path=`items.${selected}.expense`,value=b.dataset.value;
  set(path+'.other_status',value);set(path+'.none_confirmed',value==='none');render();return;
 }
 case 'wiz-add-item':draft.items.push(newItem());selected=draft.items.length-1;markDirty();wizStage(wiz.stage==='info'?'info':'name');return;
 case 'wiz-finish':case 'wiz-direct':await syncCalculationSources();wizStage('direct');return;
 case 'wiz-full':wizStage('full');return;
 case 'pps-start':{
  fullGuideStep=0;fullGuideCache=null;set('final_cost.mode','pps');set('final_cost.workflow','guided-v1');if(!get('final_cost.stage'))set('final_cost.stage','design');render();return;
 }
 case 'pps-step':fullGuideStep=+b.dataset.value;render();await previewNow();return;
 case 'pps-focus':{
  let key=b.dataset.value;
  const seen=new Set();
  const rows=preview?.final_cost?.rows||fullGuideCache?.review?.rows||[];
  while(!seen.has(key)){
   seen.add(key);
   const row=rows.find(r=>r.key===key);
   if(row?.review_status!=='waiting')break;
   const next=row.basis.find(k=>rows.some(r=>r.key===k&&r.amount_krw==null));
   if(!next)break;key=next;
  }
  const category=info.pps_review.facts[key]?.[0];
  const review=preview?.final_cost||fullGuideCache?.review;
  const rating=rows.find(r=>r.key===key);
  const rounding=rating?.review_status==='basis'&&rating.original_rate&&!get('final_cost.rounding');
  if(review?.estimate_issue&&['employment','retirement','admin','profit'].includes(key)&&!review.contract_amount_issue){
   fullGuideStep=0;render();
   const paths=['estimated_price','facts.estimate_tax','facts.estimate_vat','facts.estimate_furnished','estimated_amount'].map(k=>'final_cost.'+k);
   return focusDesignField(paths.find(path=>get(path)==null||get(path)==='')||paths.at(-1));
  }
  if(['employment','safety'].includes(key)&&review?.contract_amount_issue){
   fullGuideStep=0;render();
   const paths=['final_cost.facts.contract_net','final_cost.facts.contract_tax','final_cost.facts.contract_vat','final_cost.facts.contract_amount_basis'];
   draft.materials.forEach((m,i)=>{
    if((m.supply||inheritedSupply(m))==='provided')for(const field of ['installer','net','tax','vat','basis'])paths.push(`materials.${i}.contract_value.${field}`);
   });
   paths.push('final_cost.facts.contract_amount_confirmed');
   const vatIssue=review.contract_amount_issue.includes('VAT ');
   return focusDesignField(paths.find(path=>get(path)==null||get(path)===''||get(path)===false)||(vatIssue?paths.find(path=>path.endsWith('contract_vat')):paths[0]));
  }
  fullGuideStep=key==='vat'?3:rounding?0:category==='quote'?2:category?1:0;
  render();
  const root='final_cost.',f=root+'facts.',row=root+'rows.'+key+'.',kind=get(row+'kind')||'default';
  const expectedFacts={employment:['employment_contractor','employment_basis'],environment:['environment_class','environment_basis','environment_separate'],safety:['safety_scope','safety_basis','safety_finished','safety_class','safety_health','safety_no_overlap'],rental_guarantee:['rental_class','rental_basis','rental_required'],subcontract_guarantee:['subcontract_required','subcontract_basis']};
  const needed=(expectedFacts[key]||[]).map(k=>f+k).find(path=>locateDesignField(path)&&!get(path));
  const p=key==='vat'?root+'tax':rounding?root+'rounding':!category?(!get(root+'trade')?root+'trade':!get(root+'contract_type')?root+'contract_type':!get(root+'notice_date')?root+'notice_date':!get(root+'days')?root+'days':!get(root+'estimated_price')?root+'estimated_price':!get(root+'estimated_amount')?root+'estimated_amount':root+'pps_basis'):
   kind!=='default'?(needed||(!get(row+'reason')?row+'reason':kind==='amount'&&!get(row+'amount')?row+'amount':kind==='rate'&&(!get(row+'rate')||rating?.issue.includes('100%'))?row+'rate':row+'scope_reviewed')):
   rating?.issue.includes('입력값(')?f+key+'_total':needed||row+'kind';
  return focusDesignField(p);
 }
 case 'step':{
  const target=+b.dataset.step;if(!wizardVisible())return go(target);
  shareNoSpecial(draft.items[selected]);if(target===3&&draftId&&dirty)await save();
  await syncCalculationSources();
  const current=draft.items[selected];
  if(target===2&&current?.standard_mode!=='direct_quote'&&!analysis[current?.id]?.result.resources.length){
   wizStage('work');note('재료비·경비를 검토할 품의 공량과 적용조건을 먼저 확인하세요.','hold');return;
  }
  wizStage(['info',current&&wiz.itemStages[current.id]||'work','cost','labor'][target]);return;
 }
 case 'back':return go(Math.max(0,step-1));case 'next':return go(Math.min(3,step+1));
 case 'add-item':draft.items.push(newItem());selected=draft.items.length-1;markDirty();render();return;
 case 'item':selected=i;render();restoreItemAnalysis();return;
 case 'remove-item':{
  const item=draft.items[selected];if(!item)return;
  const rows=item.phase_group?phaseRows(item):[item];
  if(draft.materials.some(m=>m.allocations.some(a=>rows.some(row=>a.item_id===row.id)))){note('재료비·경비에서 연결된 자재 소요량을 먼저 다른 품에 배분하거나 삭제하세요.');return;}
  if(!confirm(item.phase_group?'이 보온 작업의 해체·설치와 연결된 조건·경비를 삭제할까요?':'이 품과 연결된 개별 조건·경비 입력을 삭제할까요?'))return;
  for(const row of rows){
   delete analysis[row.id];delete wiz.itemStages[row.id];clearTimeout(answerTimers.get(row));
   draft.items.splice(draft.items.indexOf(row),1);
  }
  selected=Math.max(0,Math.min(selected,draft.items.length-1));markDirty();
  if(wizardVisible()){wiz.itemId=null;wizStage(draft.items[selected]?wiz.itemStages[draft.items[selected].id]||'work':'work');}else render();
  return;
 }
 case 'record-check':{const r=await api('freshness-record',{source:$('fresh-source').value,result:$('fresh-result').value,checker:$('fresh-checker').value,note:$('fresh-note').value,published_on:$('fresh-result').value==='new_found'?$('fresh-published').value:''});info.freshness=r.freshness;render();note('확인 결과를 기록했습니다. 등록 자료는 바뀌지 않습니다.','ok');return;}
 case 'setup-later':setupDeferred=true;render();$('content').querySelector('[data-path="title"]')?.focus();return;
 case 'setup-wages':M.firstWage=!info.wages.length;return openManage('wages');
 case 'manage-source-status':return openManage(b.dataset.view);
 case 'check-public':{const r=await api('freshness-check',{source:b.dataset.source});info.freshness=r.freshness;render();return;}
 case 'focus-issue':{
  if(b.dataset.view)return openManage(b.dataset.view);
  const back=wizardVisible()&&['labor','direct','full'].includes(wiz.stage)?wiz.stage:null;
  selected=i;const targetStep=Number(b.dataset.step);
  const path=b.dataset.path,key=path.split('.').at(-1),group=workGroup(it);
  if(it&&targetStep===1&&wizardVisible()){
   wiz.reviewReturn=back;
   const common=b.dataset.common||(b.dataset.valveCommon?'valve':'');
   if(common){
    wizStage(common==='valve'?'valve-common':'insulation-common');
    await analyzeCurrent(i,{reuse:true,quiet:true});
    focusInput(locateDesignField(path));
    return;
   }
   const sizeKeys=it.valve_group?['valve_type','pressure','size_mm']:['diameter_mm','size_mm','thickness_mm','material','part'];
   const bulkField=[...sizeKeys,'quantity','quantity_m','rule_qty','install_qty','remove_qty','quantity_conflict'].includes(key);
   if(group&&it.standard_mode!=='direct_quote'&&!b.dataset.basis&&(bulkField||key==='work_name')){
    wizStage(it.valve_group?'valve-table':'phase-group');
    if(it.valve_group)await analyzeCurrent(i,{reuse:true,quiet:true});
    if(bulkField)focusScheduleField(it,key);
    return;
   }
   const ruleReview=key==='work_name'&&!it.standard_mode;
   if(path.startsWith(`items.${i}.answers.`)||key==='work_scope')wiz.reviewField={item:it.id,key};
   wizStage(ruleReview?'standard':key==='quantity'?'qty':'work');
   if(it.standard_mode!=='direct_quote')await analyzeCurrent(i,{reuse:true,quiet:true});
   if(focusInput(locateDesignField(path))||key==='work_name'||b.dataset.basis)return;
   const analyzed=analysis[it.id];
   if(analyzed?.family==='scaffold'&&!it.answers.phase)
    note('설치·해체 범위를 먼저 선택하면 요청한 조건을 확인할 수 있습니다.','hold');
   else if(analyzed?.questions.some(q=>q.key===key)||path.includes('.answers.general_'))
    note('현재 화면의 선행 물량·적용 범위와 조건을 먼저 확인하세요.','hold');
   const focus=$('content').querySelector('#work-analysis, [data-special-picker], .wiz-options button, h1');
   focus?.scrollIntoView({block:'nearest'});
   return;
  }
  if(wizardVisible()&&[1,2].includes(targetStep))wizStage(targetStep===2?'cost':b.dataset.path.endsWith('.work_name')?'name':'work');
  else{pauseWizard();await go(targetStep);}
  if(step===1&&draft.items[selected]&&!analysis[draft.items[selected].id])await analyzeCurrent(selected);
  return focusDesignField(b.dataset.path);
 }
 case 'gc-start':{
  const phases=analysis[it.id]?.phases||[];
  it.answers.general_conditions=Object.fromEntries(phases.map(ph=>[ph,gcBlank(phases.length===1?selectedSiteFacts(it):[])]));
  markDirty();return analyzeCurrent(i);
 }
 case 'gc-guided':{
  const phases=analysis[it.id]?.phases||[];
  if(!phases.length)return;
  const shared=gcGuidedBlank();
  shared.entries=siteEntries(it.answers.special||[]);
  it.answers.general_guided={site_first:true,compact:true,source_review:true,mode:phases.length===2?'unknown':'separate',reviewer:draft.general_reviewer||'',
   shared,checks:{},phases:Object.fromEntries(phases.map(ph=>[ph,phases.length===1?clone(shared):gcGuidedBlank()]))};
  invalidateCosts(it);markDirty();repaintGuided(it);return;
 }
 case 'gc-use-answer':{
  const path=b.dataset.path,current=draft.items[selected],parts=path.split('.');
  if(b.dataset.wholeScope){
   const entry=get(path);
   for(const name of entry.conditions){
    const review=entry.condition_reviews[name];
    if(review?.decision==='apply'&&!review.scope)set(`${path}.condition_reviews.${name}.scope`,b.dataset.wholeScope);
   }
  }else{
   const value=b.dataset.source?get(b.dataset.source):b.dataset.value;
   if(!value?.trim()){note('공통 현장 설명을 먼저 입력하세요.','hold');return;}
   set(path,value);
  }
  if(parts.at(-1)==='percent')set(parts.slice(0,-1).join('.')+'.partial_basis','');
  invalidateGuided(selected,parts[4],parts[5],b.dataset.wholeScope?'scope':parts.at(-1));
  repaintGuided(current);
  if(wiz.gcAttempt.has(current))queueGuidedAnalysis(current);
  return;
 }
 case 'gc-step':{
  const current=draft.items[selected],index=selected;
  wiz.gcAttempt.set(current,true);
  const a=await analyzeCurrent(index,{reuse:true,quiet:true});
  if(!a||draft.items[selected]!==current){note('입력이 변경됐습니다. 다시 확인하세요.','hold');return;}
  render();
  const completed=a.result.resources.length>0;
  const issues=generalIssues(current,index,a.result.general_issues);
  note(completed?'완료 · 확정한 할증률과 공량을 확인하세요.':
   '보류 · '+(issues[0]?.message||a.result.blockers[0]||'필요한 답변과 원문 적용조건을 확인하세요.'),completed?'ok':'hold');
  if(!completed&&!issues.some(issue=>focusInput(locateDesignField(issue.path))))$('guided-conditions')?.scrollIntoView({block:'nearest'});
  return;
 }
 case 'gc-phase':it.answers.general_conditions[b.dataset.phase]=gcBlank(analysis[it.id]?.phases.length===1?selectedSiteFacts(it):[]);markDirty();return analyzeCurrent(i);
 case 'gc-stop':{
  if(!confirm('이 품의 할증 검토 입력을 지울까요? 선택한 실제 작업조건은 유지됩니다.'))return;
  delete it.answers.general_conditions;delete it.answers.general_guided;
  invalidateCosts(it);markDirty();
  return analyzeCurrent(i);
 }
 case 'gc-copy':{
  const src=draft.items[j].answers.general_conditions,prior=it.answers.general_conditions||{},phases=analysis[it.id]?.phases||[];
  it.answers.general_conditions=Object.fromEntries(phases.map(ph=>{
   const c=src[ph]?clone(src[ph]):gcBlank();
   delete c.site_facts;delete c.scope_mode;
   if(prior[ph]?.site_facts)c.site_facts=prior[ph].site_facts;
   c.confirmed=false;c.source_confirmed=false;return [ph,c];
  }));
  markDirty();note('복사한 조건을 이 품의 실제 단계와 대조하고 다시 확인하세요.','ok');return analyzeCurrent(i);
 }
 case 'scaffold-layout':{
  const entries=['width','length','height','count'].map(key=>[key,$(`scaffold-${key}`).value]);
  const dims=Object.fromEntries(entries),sides=SCAFFOLD_SIDES.filter(([key])=>$(`scaffold-${key}`).checked);
  if(entries.some(([,value])=>!Number.isFinite(Number(value))||Number(value)<=0)||!Number.isInteger(Number(dims.count))||!sides.length){note('폭·길이·높이와 정수 개소수를 입력하고 설치면을 하나 이상 선택하세요.','hold');return;}
  if(it.dimension_rows?.some(r=>r.length||r.top)&&!confirm('현재 치수 행을 선택한 설치면의 치수 행으로 바꿀까요?'))return;
  it.scaffold_layout={...dims,sides:sides.map(([key])=>key)};
  it.dimension_rows=sides.map(([,label,key])=>({id:id(),label,dim_unit:'m',length:dims[key],bottom:'0',top:dims.height,count:dims.count}));
  invalidateItem(i);render();await analyzeCurrent(i);return;
 }
 case 'dim-add':it.dimension_rows=[...(it.dimension_rows||[]),{id:id(),label:'',dim_unit:'m',count:'1'}];invalidateItem(i);break;
 case 'dim-remove':it.dimension_rows.splice(j,1);invalidateItem(i);break;
 case 'focus-answer':{
  return focusDesignField(b.dataset.focusPath);
 }
 case 'analyze':{
  const item=draft.items[selected],a=await analyzeCurrent();
  if(b.dataset.result&&a&&step===1&&!page&&draft.items[selected]===item){
   $('work-analysis')?.querySelector(a.result.resources.length?'[data-calculated]':'#work-blockers')?.scrollIntoView({block:'nearest'});
  }
  return;
 }
 case 'source':return showSource(+b.dataset.page,b.dataset.doc?{candidate_id:+b.dataset.doc}:b.dataset.hash?{document_hash:b.dataset.hash}:page?{}:{document_hash:draft.document_hash},JSON.parse(b.dataset.coordinates||'[]'));
 case 'edit-quote':if(itemEdit){itemEdit.section='cost';render();return;}return openItemEdit(i);
 case 'add-expense':it.expense.lines.push({id:id(),name:'',category:'',kind:'',confirmed:false,no_overlap:false});break;
 case 'accept-limited':{const c=b.dataset.code;draft.accepted_limited_codes=[...new Set([...(draft.accepted_limited_codes||[]),c])];preview=null;break;}
 case 'add-role-map':draft.role_mappings=[...(draft.role_mappings||[]),{source_role:b.dataset.role,applied_role:'',krw_per_day:'',basis:'',confirmed:false}];break;
 case 'remove-role-map':draft.role_mappings.splice(+b.dataset.index,1);preview=null;break;
 case 'remove-expense':resetDistinctMachines(it.expense,it.expense.lines[j].id);it.expense.lines.splice(j,1);break;
 case 'add-material':draft.materials.push(newMaterial());break;
 case 'remove-material':if(!confirm('자재 내역을 삭제할까요?'))return;draft.materials.splice(i,1);break;
 case 'add-allocation':m.allocations.push({item_id:wizardVisible()&&draft.items[selected]?.id||'',quantity:'',basis:'',role:''});m.scope_confirmed=false;break;
 case 'apply-nominal':{set(`materials.${i}.nominal_mm`,b.dataset.value);m.scope_confirmed=false;render();return;}
 case 'use-body-quantity':{
  const a=m.allocations[j],scope=analysis[a.item_id]?.material_scope;
  const from=workUnit(scope?.unit),to=workUnit(m.unit);
  if(a.role!=='body'||!scope?.quantity||!compatibleWorkUnit(from,to))return;
  const q=from===to?scope.quantity:massShift(scope.quantity,to==='kg'?3:-3);
  set(`materials.${i}.allocations.${j}.${m.loss.mode==='included'?'net_quantity':'quantity'}`,q);
  m.scope_confirmed=false;
  note('품셈 설치 정미량을 가져왔습니다. 혼합 공급은 이 자재가 맡는 구간의 수량과 근거를 확인하세요.','ok');
  break;
 }
 case 'remove-allocation':m.allocations.splice(j,1);m.scope_confirmed=false;break;
 case 'add-price':m.price_candidates.push(newCandidate(m));break;
 case 'remove-price':if(m.selected_price_id===m.price_candidates[j].id)m.selected_price_id=null;m.price_candidates.splice(j,1);break;
 case 'pick-price':m.selected_price_id=m.price_candidates[j].id;break;
 case 'match-price':for(const k of ['name','material','spec','unit'])m.price_candidates[j][k]=m[k];m.price_candidates[j].confirmed=false;break;
 case 'clear-vat-override':delete draft.final_cost.rows.vat;note('이전 부가가치세 변경 기록을 초기화했습니다. 과세 구분과 근거를 확인하고 다시 계산하세요.','ok');break;
 case 'clear-pps-rates':
  for(const key of info.pps_fixed_rows){
   if(draft.final_cost.rows[key]?.kind!=='default')delete draft.final_cost.rows[key];
  }
  note('이전 일반관리비·이윤 변경 기록을 초기화했습니다. 공식 요율을 다시 검토하세요.','ok');break;
 case 'duplicate-edit':
  selected=i;pauseWizard();return go(1);
 case 'mixed-approve':{
  const review=preview?.mixed_scaffold_review;
  const reviewer=$('mixed-reviewer')?.value.trim(),basis=$('mixed-basis')?.value.trim();
  if(!review?.eligible||review.approved||!reviewer||basis?.length<5||reviewer.includes(' | ')){
   note('감독자와 같은 작업의 규격·물량 근거를 입력하세요.','hold');return;
  }
  const refs=Object.entries(draft.duplicate_reviews||{}).filter(([key])=>key!==review.signature).slice(-99);
  draft.duplicate_reviews={...Object.fromEntries(refs),[review.signature]:reviewer+' | '+basis};
  markDirty();return previewNow();
 }
 case 'duplicate-confirm':{
  const group=preview?.duplicate_groups?.[i];
  if(!group||group.confirmed)return;
  const fields=[...b.closest('[data-duplicate-group]').querySelectorAll('[data-duplicate-reference]')];
  const refs=fields.map(f=>f.value.trim());
  if(refs.some(ref=>ref.length<2)){note('각 품의 실제 작업 위치 또는 부재 식별 근거를 입력하세요.','hold');return;}
  const keep=new Set(preview.duplicate_groups.flatMap(g=>g.members.map(m=>m.signature)));
  if(preview.mixed_scaffold_review)keep.add(preview.mixed_scaffold_review.signature);
  const saved=Object.fromEntries(Object.entries(draft.duplicate_reviews||{}).filter(([key])=>keep.has(key)));
  group.members.forEach((m,k)=>saved[m.signature]=refs[k]);
  draft.duplicate_reviews=saved;markDirty();return previewNow();
 }
 case 'preview':return previewNow();
 case 'approve-full-cost':{
  if(!preview?.review_receipt){note('전체 공사비를 다시 계산한 뒤 결과를 확인하세요.','hold');return;}
  const reviewed=preview,revision=draftRevision;
  const response=await api('approve-full-cost',{draft,review_receipt:reviewed.review_receipt});
  if(preview!==reviewed||draftRevision!==revision||step!==3||page)return;
  reviewed.approval_receipt=response.approval_receipt;
  const mode=$('excel-mode')?.value,y=window.scrollY;
  render();window.scrollTo(window.scrollX,y);
  if(mode)$('excel-mode').value=mode;
  note('현재 산정 조건의 전체 공사비 Excel 출력이 승인되었습니다.','ok');return;
 }
 case 'export-labor':case 'export':case 'export-full':case 'export-provisional':{if(!preview){note('입력값을 바꾸셨습니다. 다시 계산한 후 출력하세요.');return;}const scope=act==='export-labor'?'labor':act==='export-full'?'full':act==='export-provisional'?'provisional':'direct';const pending=(scope==='labor'?preview.direct_labor_krw:preview.direct_construction_total_krw)===null&&scope!=='provisional';if(pending&&!confirm('미확정 항목이 남아 있습니다. 검토용 Excel을 출력하시겠습니까?'))return;let result=await api('export',{draft,draft_id:draftId,scope,allow_pending:pending,mode:$('excel-mode').value,approval_receipt:scope==='full'?preview.approval_receipt:undefined},'blob');const url=URL.createObjectURL(result.blob);const a=document.createElement('a');a.href=url;a.download=result.name||'estimate.xlsx';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);note('Excel을 생성했습니다. 로컬 출력 폴더에도 저장됩니다.','ok');return;}
 case 'load-draft':{
  if(dirty&&!confirm('저장하지 않은 현재 입력을 버리고 초안을 불러올까요?'))return;
  let r=await api('load',{draft_id:b.dataset.id});
  const {wizard_progress,...savedDraft}=r.draft;
  savedDraft.design_id ||= id();
  const wasPaused=wiz.paused;
  draft=savedDraft;draftId=b.dataset.id;dirty=false;preview=null;analysis={};selected=0;step=0;page=null;
  if(draft.final_cost)draft.final_cost.confirmed=false;
  wiz=newWizard(wizard_progress||{stage:draft.items.length?'work':'info',paused:wasPaused});
  wiz.itemId=wizard_progress?.item_id;
  const stale=draft.items.flatMap((it,i)=>JSON.stringify(standardSelection(it))!==JSON.stringify(it.standard_selection??null)?[i]:[]);
  for(const i of stale){releaseStandard(draft.items[i],i);wiz.itemStages[draft.items[i].id]='standard';}
  for(const it of draft.items)itemsToRestore.add(it);
  const pending=draft.items.flatMap((it,i)=>it.material?.status==='entered'&&(!it.material.scope_confirmed||draft.materials.some(m=>m.allocations.some(a=>a.item_id===it.id&&!a.role)))?[i+1]:[]);
  clearDialog();if(wiz.paused)render();else resumeWizard();
  note(['저장된 초안을 불러왔습니다.',stale.length?`품 ${stale.map(i=>i+1).join(', ')}의 품셈을 다시 선택하세요.`:'',pending.length?`품 ${pending.join(', ')}의 자재 역할과 수량을 확인하세요.`:'',draft.final_cost?.mode==='pps'?'공고·계약금액 구성과 비목을 다시 계산한 뒤 전체 Excel을 승인하세요.':''].filter(Boolean).join(' '),'ok');return;
 }
 case 'machine-profile-pick':{const rows=(await api('equipment-profile-list')).profiles;openDialog('승인 장비 프로필 선택',rows.length?rows.map(p=>`<div class="ref">${esc(p.editable.equipment_spec)} · 개정 ${p.revision} · ${esc(p.reviewer)} ${action('machine-profile-select','선택','secondary',`data-path="${attr(b.dataset.path)}" data-key="${attr(p.key)}" data-revision="${p.revision}"`)}</div>`).join(''):'<p>자료·규칙 관리의 장비 프로필에서 승인한 항목이 필요합니다.</p>');return;}
 case 'machine-profile-select':{const rows=(await api('equipment-profile-list')).profiles;const p=rows.find(x=>x.key===b.dataset.key&&x.revision===Number(b.dataset.revision));if(!p)throw new Error('승인 장비 프로필을 찾을 수 없습니다.');const line=get(b.dataset.path);if(line?.kind!=='machine_ownership')throw new Error('장비 손료 행을 선택하세요.');resetDistinctMachines(get(b.dataset.path.split('.').slice(0,-2).join('.')),line.id);set(b.dataset.path,{...line,...p.editable,category:'rental',name:p.editable.equipment_spec,confirmed:false,no_overlap:false,operating_confirmed:false,vat_excluded:null,equipment_profile:{key:p.key,revision:p.revision,sha256:p.sha256}});clearDialog();render();return;}
 case 'machine-profile-clear':{const line=get(b.dataset.path);if(line?.equipment_profile){resetMachineProfile(line);resetDistinctMachines(get(b.dataset.path.split('.').slice(0,-2).join('.')),line.id)}break;}
 default:return manageAction(b);
 }markDirty();render();}
async function runAction(b,run){
 if(!draft)return;
 if(actionInProgress){note(actionInProgress+' 처리 중입니다. 완료 후 다시 눌러주세요.','pending');return;}
 const label=b.textContent.trim();
 actionInProgress=label;b.disabled=true;
 note(label+' 처리 중…','pending');
 const status=$('alert').firstElementChild;
 try{
  await run();
  if(!$('alert').firstElementChild||$('alert').firstElementChild===status)note('완료 · '+label,'ok');
 }catch(err){note(err.message);}
 finally{actionInProgress=null;b.disabled=false;}
}
document.addEventListener('click',e=>{
 const b=e.target.closest('button[data-action]');
 if(!b||startingNewDesign)return;
 if(b.dataset.action==='new-design-cancel'){clearDialog();return;}
 if(b.dataset.action==='new-design-discard'){startNewDesign();return;}
 if(b.dataset.action==='new-design-save'){
  void runAction(b,async()=>{if(await save()&&b.isConnected&&$('dialog').open)startNewDesign();});return;
 }
 if(!actionInProgress&&['analyze','preview'].includes(b.dataset.action)){void handle(b);return;}
 void runAction(b,()=>handle(b));
});
window.addEventListener('beforeunload',e=>{if(dirty&&!startingNewDesign){e.preventDefault();e.returnValue=''}});
// Normalize explicitly entered equipment unit/date fields, never supply a guessed rate.
// UI-state adapter preserves the engine's strict unit and evidence checks.
(async()=>{
 try{
  info=await api('info');draft=info.draft;
  $('source-info').textContent=`${info.source.title} · ${info.source.version}`;
  scopeInfo();render();$('new-design').disabled=false;$('save').disabled=false;$('load').disabled=false;
 }catch(e){$('content').innerHTML='<p>로컬 자료를 불러오지 못했습니다. <a href="/">다시 불러오기</a></p>';note(e.message);}
})();
