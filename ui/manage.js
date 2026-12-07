'use strict';
// TASK-006A screens: reviewed rules, wage versions, price candidates and saved runs.
// Loaded before app.js and uses its helpers at call time. Inputs here carry data-m or an id (never data-path).
let page=null;
const M={ai:null,verify:null,plant:{reviews:[]},sources:null,sourceAI:null,rules:null,review:null,search:null,wages:null,wageDetail:null,wageStage:null,prices:null,priceSearch:null,quoted:null,pick:null,runs:null,changed:false};
let standardSearchSequence=0;
const PAGES=[['rules','품셈 규칙 검토'],['wages','노임 자료'],['prices','가격 자료'],['equipment','장비 프로필'],['runs','저장 실행'],['ai','AI 설정'],['verify','PDF 독립 검증'],['plant','플랜트 배관 원문 검토'],['sources','신규 원문 등록·비교']];
const CALC={per_unit:'단위당 품',daily_crew:'일일 작업조',removal_ratio:'신설품 비율 철거'};
const PHASE={install:'설치',remove:'해체(철거)',install_remove:'설치·해체 1회'};
const DISP={applicability:'적용 조건',includes:'포함 작업',separate_review:'별도 계상·적용 검토',combined_cost_hold:'공구손료·잡재료비 비용 보류',separate_cost_decision:'별도 비용 결정 필요',labor_percentage:'노무비 비율(공구손료 등)',output_multiplier:'시공량 보정',labor_surcharge:'품 할증',base_only:'가산 없는 기본품만 적용',optional_analogy:'준용 대상은 별도 검토',removal_ratio:'철거 비율',relocation:'이설',specific_priority:'개별 품셈 우선',info:'참고(계산에 미사용)'};
const SPEC_STATE={unverified:'원문 대조 전',verify_failed:'정의 읽기 실패',current:'등록됨 · 현재 원문과 내용 동일'};
const FLAG={normal:'정상',limited_sample:'조사현장 5개 미만(*)',unreported:'미조사(**)'};
const BASIS={material_only:'재료비 단가',installed_composite:'시공비 포함 단가',equipment_rental:'장비 임대',unknown:'가격 성격 미확인'};
const VAT={excluded:'VAT 별도',included:'VAT 포함',unknown:'VAT 미확인'};
const TRANSPORT={included:'운반비 포함',excluded:'운반비 별도',unknown:'운반 조건 미확인'};
const SOURCE_TYPE={official_file:'공식 파일자료',official_api:'공식 API',supplier_quote:'공급사 견적',licensed_manual:'이용 권한 자료',user_input:'사용자 직접 입력'};

const short=v=>String(v||'').slice(0,12);
const named=x=>String(x.title||'').startsWith(x.code)?x.title:`${x.code} ${x.title||''}`;  // source titles usually start with their code
const val=i=>($(i)?.value||'').trim();
const input=(i,label,opts={})=>`<label class="field ${opts.wide?'wide':''}"><span>${esc(label)}</span><input id="${i}" type="${opts.type||'text'}" value="${attr(opts.value||'')}" maxlength="${opts.max||500}" ${opts.accept?`accept="${attr(opts.accept)}"`:''}>${opts.hint?`<small>${esc(opts.hint)}</small>`:''}</label>`;
const choice=(i,label,options,value='')=>`<label class="field"><span>${esc(label)}</span><select id="${i}"><option value="">선택해주세요</option>${options.map(([v,t])=>`<option value="${attr(v)}" ${v===value?'selected':''}>${esc(t)}</option>`).join('')}</select></label>`;
const box=(i,label)=>`<label class="check"><input type="checkbox" id="${i}">${esc(label)}</label>`;
const table=(heads,rows,cls='')=>`<div class="table-wrap ${cls}"><table><thead><tr>${heads.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
const tr=cells=>`<tr>${cells.map(c=>`<td>${c}</td>`).join('')}</tr>`;
const list=items=>items.length?`<ul class="compact">${items.map(s=>`<li>${esc(s)}</li>`).join('')}</ul>`:'';
const pageButtons=pages=>`<div class="btns">${pages.map(pg=>action('source',`원문 ${pg}쪽`,'secondary small',`data-page="${pg}"`)).join('')}</div>`;
const readB64=file=>new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(String(r.result).split(',',2)[1]||'');r.onerror=()=>bad(new Error('파일을 읽지 못했습니다.'));r.readAsDataURL(file)});
function download(result){const url=URL.createObjectURL(result.blob),a=document.createElement('a');a.href=url;a.download=result.name||'estimate.xlsx';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}

function manageNav(){const el=document.getElementById('manage-nav');if(el)el.innerHTML=PAGES.map(([k,t])=>`<button type="button" data-action="manage" data-view="${k}" class="${page===k?'active':''}">${esc(t)}</button>`).join('');}
function managePage(){return `<div class="row"><div class="step-title">자료·규칙 관리</div>${action('manage-close',wizardVisible()?'이전 질문으로 돌아가기':'설계 화면으로 돌아가기')}</div>`+({rules:rulesPage,wages:wagesPage,prices:pricesPage,equipment:equipmentPage,runs:runsPage,ai:aiPage,verify:verifyPage,plant:plantPage,sources:sourcesPage}[page])();}
function equipmentPage(){
 const p=M.equipmentPreview, sources=M.equipmentOrigin, docs=(M.equipmentDocs||[]).filter(d=>d.kind==='other').map(d=>[d.doc_id,`#${d.doc_id} · ${d.title}`]);
 const sourceReview=panel('산출표 개정 등록·비교',`<div class="grid">${choice('eq-origin','후보 산출표',docs)}${choice('eq-origin-ref','비교할 이전 원문(선택)',docs)}${choice('eq-origin-kind','자료 구분',[['official','사용자 확인 대상'],['synthetic','합성 비교 시험본']])}${input('eq-origin-url','사용자가 확인한 게시처 주소')}${input('eq-origin-pages','후보 표가 있는 PDF 쪽(예 4,6)')}${input('eq-origin-refpages','기준 2026 표 쪽(예 4,6)')}${input('eq-origin-end','적용 종료일(YYYY-MM-DD)')}</div>${action('eq-origin-preview','산출표 구조·차이 확인')}`)
 +input('eq-post-id','대한건설협회 공식 게시물 번호')+action('eq-attachment','공식 첨부 SHA-256 대조')
 +choice('eq-coefficient','연결할 계산 승인 표준품셈',[info.source,...(info.source_versions||[])].map(v=>[v.sha256,v.title]),info.source.sha256)
 +(sources?panel('산출표 대조 결과',`<p>${esc(sources.payload.title)} · ${esc(sources.payload.effective_on)}~${esc(sources.payload.effective_until)} · SHA-256 ${esc(sources.payload.document_hash)}</p>`+
 (sources.payload.publisher_verification?.check_id?notice(`공식 게시물 ${sources.payload.publisher_verification.post_id} · ${sources.payload.publisher_verification.attachment_name||''} · ${sources.payload.publisher_verification.state==='attachment_match'?'온라인 첨부 해시 일치':sources.payload.publisher_verification.state==='failed'?'온라인 첨부 확인 실패':'등록 원문과 다른 첨부 확인'} · ${sources.payload.publisher_verification.checked_at||''}`):'')+
 table(['분류번호','상태','기존 원문 행','새 원문 행'],Object.entries(sources.changes).map(([code,c])=>tr([code,({added:'추가',removed:'삭제',changed:'변경',scope_review:'쪽 범위 대조 필요'})[c.state],c.before?.fields.join(' / ')||'—',c.after?.fields.join(' / ')||'—'].map(esc))))+
 (sources.payload.application?notice(`인쇄 적용 연도 · 산출표 ${sources.payload.application.price.year}년(${sources.payload.application.price.from}~${sources.payload.application.price.until}) · 손료계수 품셈 ${sources.payload.application.coefficient.year}년(${sources.payload.application.coefficient.from}~${sources.payload.application.coefficient.until}). 승인 기간은 이 범위 안이어야 합니다.`):'')+
 (sources.payload.scope==='official'? notice(({known_attachment_match:'알려진 2026 기준 SHA-256 일치 · 이 검토에 연결된 온라인 재확인 기록 없음',attachment_match:'온라인 첨부와 SHA-256 일치 · 적용 기간과 변경 행 검토 필요'})[sources.payload.publisher_verification?.state]||'게시처 첨부 파일 일치 미확인 · 참고 검토로 저장')+`<div class="grid">${input('eq-origin-reviewer','검토자')}${input('eq-origin-note','게시처·적용 기간·표 비교 근거')}</div><label class="check"><input id="eq-origin-confirmed" type="checkbox">등록 파일의 변경 행과 적용 기간을 직접 확인했습니다</label>${action('eq-origin-approve','산출표 참고 검토 저장','primary')}`:'<p>합성 비교 결과는 시험용입니다.</p>')):'');
 const supported=Object.values(M.equipmentSupported||{});
 return `<h1>장비 프로필</h1><p>대한건설협회 2026 산출표를 신규 원문 등록·비교에서 등록하세요. 지원 장비의 기계가격과 품셈 손료계수를 대조한 뒤 승인하세요.</p>`
 +'<details><summary>지원 장비 분류번호</summary>'+table(['장비','분류번호'],supported.map(f=>tr([esc(f.name),esc(f.codes.join(', '))])))+'</details>'+sourceReview
 +panel('원문 대조',`<div class="grid">${choice('eq-source','등록된 원문',docs)}${input('eq-code','장비 분류번호')}${input('eq-spec','산출표 규격 (예: 7ton)')}</div><details><summary>개정 산출표의 근거 위치</summary><div class="grid">${input('eq-coeff-page','표준품셈 계수 PDF 쪽',{type:'number'})}${input('eq-coeff-table','해당 쪽 표 번호',{type:'number'})}${input('eq-operator-page','표준품셈 운전원 PDF 쪽',{type:'number'})}${input('eq-fuel-page','산출표 연료 안내 PDF 쪽',{type:'number'})}</div></details>${action('eq-preview','가격·계수 원문 대조')}`)
 +(p?panel('승인 전 대조',`<p>${esc(p.profile.editable.equipment_spec)} · 시간당 손료 ${fmt(p.profile.hourly_krw)}원</p><p>SHA-256 ${esc(p.sha256)}</p><pre class="wire-body">${esc(JSON.stringify(p.profile.editable,null,2))}</pre><div class="grid">${input('eq-reviewer','검토자 이름')}${input('eq-note','같은 기종·규격의 원문과 출처를 대조한 의견')}</div><label class="check"><input id="eq-confirmed" type="checkbox">원문 행과 개별 계수를 대조했습니다</label>${action('eq-approve','새 개정 승인','primary')}`):'')
 +(p&&Object.keys(p.changes||{}).length?panel('직전 승인 프로필과의 차이',table(['근거 항목','직전 승인','이번 대조'],
   Object.entries(p.changes).map(([k,v])=>tr([esc(k),esc(JSON.stringify(v.before??null)),esc(JSON.stringify(v.after??null))])))):'')
 +panel('승인된 개정',table(['장비','개정','검토자','공식 첨부 상태'],(M.equipmentProfiles||[]).map(p=>{const a=p.attachment_status||{};
   return tr([esc(p.editable.equipment_spec),esc(p.revision),esc(p.reviewer),
    (a.blocking_reason?`<b>신규 계산 보류</b> · ${esc(a.blocking_reason)}`:esc(({offline_known:'2026 기준 SHA-256 일치 · 온라인 재확인 기록 없음',attachment_match:'온라인 공식 첨부 해시 일치'})[a.state]||'첨부 확인 미확인'))
    +(a.checked_at?`<br><small>마지막 확인 시각 ${esc(a.checked_at)}</small>`:'')]);})));
}

// ---------------------------------------------------------------- work step: rule choice, local review, split

function selectorText(s){return `${s.label}: `+(s.values.length>4?`${s.values[0]} … ${s.values.at(-1)} (${s.values.length}개)`:s.values.join(' / '));}
// Do not offer a direct design path when the server reports a phase mismatch.
function phaseRuleBlocked(rule,it=null){
 if(!rule)return false;
 const current=it&&typeof analysis!=='undefined'?analysis[it.id]?.rule_options?.find(x=>x.rule_key===rule.rule_key):null;
 return [...(rule.scope_notes||[]),...(current?.scope_notes||[])].some(x=>/설치 규칙입니다\. 해체·철거|해체\(철거\) 규칙입니다|설치·해체 합산 품입니다|작업명의 설치·해체 범위와 선택한 작업 구분이 다릅니다/.test(x));
}
function ruleCard(o,selected){
 const rows=[['부문·장',`${o.division} ${o.chapter||''}`],['적용 작업',o.phases.map(p=>PHASE[p]||p).join(', ')],['계산 방식 / 물량 단위',`${CALC[o.calculation_type]} / ${o.quantity_unit}`],['규격·선택 범위',o.selectors.map(selectorText).join(' · ')||'선택 항목 없음'],['적용 조건',o.conditions.map(c=>`${c.label} → ${c.required}`).join(' · ')],['승인',`개정 r${o.revision} · 검토자 ${o.reviewer} · ${reviewTime(o.reviewed_at)}`]];
 return `<div class="subpanel rule-card" data-rule-key="${attr(o.rule_key)}"><div class="row"><strong>${esc(named(o))}</strong>${phaseRuleBlocked(o)?'<span class="tag">작업 구분 불일치 · 적용 불가</span>':selected?'<span class="tag">이 품에 선택됨</span>':action('use-rule','이 규칙 선택','small',`data-key="${attr(o.rule_key)}"`)}</div><div class="table-wrap"><table><tbody>${rows.map(([k,v])=>`<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join('')}</tbody></table></div>${o.scope_notes.map(warn).join('')}${o.stale_excerpt?warn('원문 표 누락 점검 방식이 바뀌었습니다. 새 계산에 사용하기 전에 근거를 다시 검증·승인하세요.'):''}${o.stale_base?warn('기준 설치 규칙이 개정됐습니다. 이 철거 규칙을 다시 검토·승인하기 전에는 계산이 보류됩니다.'):''}${pageButtons(o.pages)}</div>`;
}
function ruleSection(a,it){
 if(!a.rule_options)return '';
 const chosen=it.answers?.rule_key,related=a.rule_options.filter(o=>o.related),others=a.rule_options.filter(o=>!o.related);
 let html='';
 if(a.rule_change){const c=a.rule_change,previous=c.pinned_rule_id?String(c.pinned_rule_id).split(':').at(-1):'선택 없음';
  html+=`<div class="subpanel" id="rule-change"><h3>규칙 개정 변경 확인이 필요합니다</h3>${warn(`저장된 선택(${previous})과 최신 승인 개정(r${c.latest_revision})이 다릅니다. 자동으로 바꾸지 않으며, 다시 선택하기 전에는 계산하지 않습니다.`)}${list(c.differences)}<p class="hint">다시 선택하면 이 품의 조건 답변과 경비·자재 확인을 새로 받습니다.</p>${a.rule_options.some(o=>o.rule_key===c.rule_key)?action('use-rule',`변경 내용을 확인했고 r${c.latest_revision} 선택`,'',`data-key="${attr(c.rule_key)}"`):''}</div>`;}
 if(chosen)html+=`<div class="row"><span class="tag">선택한 등록 규칙: ${esc(chosen)} ${esc(it.answers.rule_revision?'r'+it.answers.rule_revision:'')}</span>${action('clear-rule','규칙 선택 해제','secondary small')}</div>`;
 const cards=group=>group.map(o=>ruleCard(o,o.rule_key===chosen&&!a.rule_change)).join('');
 html+=`<details id="rule-options" ${!chosen&&related.length?'open':''}><summary>검토·등록된 계산 규칙 — 관련 ${related.length}개 / 전체 ${a.rule_options.length}개 (직접 선택해야 적용)</summary>${related.length>1&&!chosen?notice('관련 규칙이 여러 개입니다. 적용 작업·규격 범위·조건을 비교해 직접 선택하세요. 범위가 모호하면 원문을 확인하세요.'):''}${cards(related)||'<p class="hint">이 작업의 원문 후보에 연결된 등록 규칙이 없습니다. 자료·규칙 관리의 품셈 규칙 검토에서 확인하세요.</p>'}${others.length?`<details><summary>그 밖의 등록 규칙 ${others.length}개</summary>${cards(others)}</details>`:''}</details>`;
 return html;
}
function localReview(a){
 const r=a.local_review;if(!r)return '';
 if(r.message)return `<div class="subpanel" id="local-review"><h3>로컬 검토 결과</h3>${warn(r.message)}</div>`;
 const role={primary:'주 후보',reference:'주 후보를 참조',comparison:'비교 후보'};
 return `<details id="local-review"><summary>검색 근거와 보류 사유</summary><p class="hint">${esc(r.candidates.map(c=>`${c.code} ${c.title} (${role[c.role]||c.role}, ${c.pdf_page}쪽)`).join(' · '))}</p>${r.local_holds.map(warn).join('')}${r.local_conflicts.map(warn).join('')}</details>`;
}
function splitNotice(it){return String(it.work_name||'').includes('교체')?`<div class="notice">교체는 철거와 설치를 각각 다른 품으로 계산합니다. ${action('split-replace','철거·설치 두 품으로 나누기','small')}</div>`:'';}

// ---------------------------------------------------------------- cost step: separate-cost decisions and stored prices

function standardCosts(it,i,a){
 const rules=(a?.result.pending_cost_rules||[]).filter(r=>r.kind==='separate_cost_decision');
 return rules.map(r=>{const base=`items.${i}.expense.standard_costs.${r.id}`,cur=it.expense?.standard_costs?.[r.id]||{};
  return `<div class="subpanel standard-cost"><h3>원문에서 별도 계상하는 비용 (${esc(r.id)})</h3><p>${esc(r.evidence)}</p><div class="grid">${field('결정',base+'.status',{options:[['quoted','금액 있음 (견적·산출 근거)'],['no_charge','비용 없음 (근거 필요)'],['unknown','확인 필요']],redraw:true})}${cur.status==='quoted'?field('금액 (원)',base+'.amount_krw',{type:'number'}):cur.status==='no_charge'?field('비용이 없는 사유',base+'.reason'):''}</div>${cur.status==='quoted'||cur.status==='no_charge'?evidence(base):''}</div>`}).join('');
}
function directQuoteForm(it,p){
 const q=`${p}.direct_quote`,v=it.direct_quote||{},L={material:'재료비',labor:'노무비',expense:'직접경비'};
 const parts=v.breakdown==='itemized'?Object.keys(L).map(k=>field(L[k]+' (원)',`${q}.${k}_krw`,{type:'number'})+field(L[k]+' 0원 사유',`${q}.zero_reasons.${k}`,{hint:'금액이 0원일 때 입력'})).join('')
  :v.breakdown==='lump_sum'?field('일괄 견적 금액 (원, 참고)',`${q}.lump_sum_krw`,{type:'number'}):'';
 return `<div class="subpanel" id="quote-form"><h3>직접견적 (표준품셈 없음·직접 적용 곤란)</h3><p class="hint">승인된 견적만 씁니다. VAT·간접비·이윤을 뺀 직접비만 입력하고, 재료비·노무비·직접경비로 나뉘면 각 비목에 집계합니다. 0원 항목은 사유가 필요합니다. 구성이 불명확한 일괄 견적은 참고 금액으로만 표시되어 합계가 확정되지 않습니다.</p><div class="grid">${field('품셈 없음 또는 직접 적용 곤란 사유',q+'.no_standard_reason',{wide:true})}${field('견적 출처',q+'.source',{wide:true})}${field('견적 작성일',q+'.source_date',{type:'date'})}${field('작업 범위',q+'.scope',{wide:true})}${field('수량',q+'.quantity',{type:'number'})}${field('단위',q+'.unit')}${field('금액 구성',q+'.breakdown',{options:[['itemized','재료비·노무비·직접경비로 구분됨'],['lump_sum','구성 불명확한 일괄 견적 (참고 금액)']],redraw:true})}${parts}${field('VAT',q+'.vat_included',{options:[[false,'VAT 제외 금액'],[true,'VAT 포함 (사용 불가)']],json:true})}${field('간접비·이윤',q+'.indirect_included',{options:[[false,'직접비만'],[true,'간접비·이윤 포함 (사용 불가)']],json:true})}${field('검토 감독자',q+'.reviewer')}</div><div class="checks">${check('다른 품목(품셈 계산·자재·경비)과 중복되지 않음을 확인',q+'.no_overlap')}${check('감독자 최종 검토 완료',q+'.supervisor_confirmed')}</div></div>`;
}
function generalTool(it,i,a){
 const r=a?.result;if(!r||!r.rule_id)return '';
 const rules=r.pending_cost_rules||[];
 if(rules.some(x=>x.kind==='labor_cost_percentage')||rules.some(x=>x.kind==='separate_cost_decision'&&String(x.evidence||'').includes('공구손료')))return '';
 const base=`items.${i}.expense.general_tool`,cur=it.expense?.general_tool||{};
 return `<div class="subpanel general-tool"><h3>공구손료 — 공통부문 1-2-6 (개별 품셈에 규정 없음)</h3><p class="hint">명시되지 않은 공구손료는 산정근거를 밝혀 인력품(노임할증·작업시간 증가 외 품 할증 제외)의 3%까지 계상할 수 있습니다(PDF 70쪽). 자동 적용하지 않습니다.</p><div class="grid">${field('결정',base+'.status',{options:[['applied','적용 (3% 이하, 산정근거)'],['not_applied','미적용 (사유)']],redraw:true})}${cur.status==='applied'?field('적용률 (%)',base+'.rate_percent',{type:'number'})+field('산정근거',base+'.basis',{wide:true}):cur.status==='not_applied'?field('미적용 사유',base+'.reason',{wide:true}):''}</div></div>`;
}
function storedPrice(m,p,x,i,j){
 const mismatch=['name','material','spec','unit'].some(k=>String(m[k]||'')!==String(x[k]||''));
 return `<div class="subpanel stored-price ${m.selected_price_id===x.id?'price-picked':''}"><div class="row"><strong>가격 자료에서 선정 ${j+1} ${m.selected_price_id===x.id?'· 적용 선택':''}</strong><div class="btns">${action('pick-price','이 단가 적용','secondary small',`data-index="${i}" data-sub="${j}"`)}${action('remove-price','삭제','danger small',`data-index="${i}" data-sub="${j}"`)}</div></div><p>${esc(`${x.name} / ${x.material} / ${x.spec}`)} · <b>${esc(money(x.krw_per_unit))}</b> / ${esc(x.unit)} · 자료 기준일 ${esc(x.source_date)} · ${x.includes_transport?'운반비 포함':'운반비 미포함'}${x.valid_until?' · 유효기한 '+esc(x.valid_until):''}</p><p class="hint">출처: ${esc(x.source)}</p><p class="hint">확인 근거: ${esc(x.inclusions)}</p>${x.transport_review?`<p class="hint">미포함 운반비 처리: ${esc(x.transport_review)}</p>`:''}${mismatch?warn('자재의 품명·재질·규격·단위가 선정 당시와 다릅니다. 이 단가는 계산에 쓰이지 않습니다. 다시 검색·선정하세요.'):''}<div class="checks">${check('자료·단가 확인',p+'.confirmed')}${check('포함비용·중복 계상 확인',p+'.no_overlap')}</div></div>`;
}
function storedEquipment(it,i,e){
 const x=e.equipment,p=`items.${i}.expense.equipment`;
 return `<div class="stored-price subpanel price-picked"><div class="row"><strong>가격 자료에서 선정한 장비 단가</strong>${action('clear-equipment','선정 해제','danger small',`data-index="${i}"`)}</div><p>${esc(x.spec)} · <b>${esc(money(x.krw_per_day))}</b> / 대·일 · 자료 기준일 ${esc(x.source_date)}</p><p class="hint">출처: ${esc(x.source)}</p><p class="hint">확인 근거: ${esc(x.inclusions)}</p><div class="checks">${check('자료·단가 확인',p+'.confirmed')}${check('포함비용·중복 계상 확인',p+'.no_overlap')}</div></div>`;
}

// ---------------------------------------------------------------- price selection dialog

function priceRows(results,selectable){
 return results.length?table(['품명 / 재질','규격 · 단위','단가','출처 · 적용일','조건','주의',''].slice(0,selectable?7:6),results.map(c=>tr([`${esc(c.name)}<small class="block">${esc(c.material||'재질 항목 없음')}</small>`,`${esc(c.spec)}<small class="block">${esc(c.unit)}</small>`,`<span class="nowrap">${esc(money(c.price_krw))}</span>`,`${esc(c.source_name)}<small class="block">${esc(SOURCE_TYPE[c.source_type]||c.source_type)} · ${esc(c.source_date)}${c.source_period?' · '+esc(c.source_period):''}${c.valid_until?' · 유효기한 '+esc(c.valid_until):''}</small>${c.past_price?'<span class="tag past">과거 가격</span>':''}`,esc(`${BASIS[c.price_basis]} · ${VAT[c.vat]} · ${c.kind==='material'?TRANSPORT[c.transport]:'장비'}`),c.warnings.map(w=>`<small class="block warn-text">${esc(w)}</small>`).join('')||'—'].concat(selectable?[action('choose-candidate','선정 검토','secondary small',`data-id="${attr(c.candidate_id)}"`)]:[]))),'price-results'):'<p class="muted">검색 결과가 없습니다.</p>';
}
function quoteForm(d={}){
 return `<div class="grid">${choice('q-kind','구분',[['material','재료'],['equipment','장비']],d.kind||'')}${choice('q-source-type','자료 유형',[['supplier_quote','공급사 견적'],['licensed_manual','이용 권한이 있는 가격자료'],['user_input','사용자 직접 입력']])}${input('q-name','품명 / 장비명',{value:d.name})}${input('q-material','재질 (재료)',{value:d.material})}${input('q-spec','규격',{value:d.spec})}${input('q-unit','단위 (장비는 대·일)',{value:d.unit})}${input('q-price','단가 (원)',{type:'number'})}${choice('q-basis','가격 성격',[['material_only','재료비만'],['installed_composite','시공비 포함'],['equipment_rental','장비 임대'],['unknown','확인 필요']])}${choice('q-vat','부가세',[['excluded','별도'],['included','포함'],['unknown','확인 필요']])}${choice('q-transport','운반비',[['included','포함'],['excluded','별도'],['unknown','확인 필요']])}${input('q-source-name','공급사 / 자료명')}${input('q-date','견적일 / 자료 기준일',{type:'date'})}${input('q-valid','유효기한 (선택)',{type:'date'})}${input('q-evidence','견적번호·쪽 등 확인 근거')}${input('q-inclusions','포함 내역·거래조건',{wide:true})}</div>`;
}
const quoteRecord=()=>({kind:val('q-kind'),source_type:val('q-source-type'),name:val('q-name'),material:val('q-material'),spec:val('q-spec'),unit:val('q-unit'),price_krw:val('q-price'),price_basis:val('q-basis'),vat:val('q-vat'),transport:val('q-transport'),source_name:val('q-source-name'),source_date:val('q-date'),valid_until:val('q-valid'),evidence:val('q-evidence'),inclusions:val('q-inclusions')});
function pickTarget(){const k=M.pick;return k.kind==='material'?draft.materials[k.index]:draft.items[k.index];}
function equipmentSpec(it){return it.answers?.equipment_spec||it.expense?.equipment?.spec||'';}
function pickBody(){
 const k=M.pick,target=pickTarget(),c=k.chosen;
 const line=k.kind==='material'?`자재: ${target.name} / ${target.material} / ${target.spec} / ${target.unit}`:`장비 규격: ${equipmentSpec(target)}`;
 let html=`<div id="pick-error" role="alert">${k.error?`<div class="error">${esc(k.error)}</div>`:''}</div><p><strong>${esc(line)}</strong></p><p class="hint">설계기준일 ${esc(draft.design_date)} 기준으로 경고를 표시합니다. 최신 출처일·품명 순이며 가격순이 아니고, 미리 선택되는 항목도 없습니다.</p>`;
 if(c){const need=c.needs||[],has=n=>need.includes(n);
  if(c.kind==='material'&&c.source_type.startsWith('official_')&&target.spec!==c.spec){
   html+=table(['항목','설계 입력','공식 후보'],[['품명','name'],['재질','material'],['규격 (구경·압력·형식)','spec'],['단위','unit']].map(([label,key])=>tr([esc(label),esc(target[key]),esc(c[key]||'공식 규격 문구 확인')])));
   html+=box('sel-adopt','재질·구경·압력·단위가 일치하여 공식 규격 표기를 채택합니다')+input('sel-spelling','표기 변경의 근거');
  }
  return html+`<div class="subpanel" id="pick-form"><div class="row"><h3>선정 검토: ${esc(c.name+' '+c.spec)}</h3>${action('unchoose-candidate','목록으로','secondary small')}</div>${priceRows([c],false)}<div class="grid">${input('sel-reviewer','검토자',{max:100})}${input('sel-reason','선정 사유')}${has('vat_evidence')?input('sel-vat','부가세 별도임을 확인한 근거',{wide:true}):''}${has('includes_transport')?choice('sel-transport','이 단가의 운반비 포함 여부 (확인 결과)',[['true','포함'],['false','미포함']])+input('sel-transport-evidence','운반 조건을 확인한 근거'):''}${c.kind==='material'?input('sel-transport-review','운반비 미포함이면 그 처리 근거',{wide:true}):''}${has('older_source_reason')?input('sel-older','과거(이전 발표) 가격을 적용하는 사유',{wide:true}):''}</div><div class="checks spaced">${box('sel-overlap','다른 비용과 중복 계상되지 않음을 확인')}</div>${action('confirm-candidate','선정 기록 후 이 설계에 적용','')}</div>`;}
 html+=`<div class="grid">${input('pick-query','검색어 (품명·규격의 모든 단어 포함)',{value:k.query,wide:true})}</div><div class="btns spaced">${action('pick-search','검색','')}</div>`;
 if(k.results)html+=`<p class="hint">전체 ${k.results.total}건 중 ${k.results.shown}건 표시. 더 좁히려면 규격 단어를 추가하세요.</p>`+priceRows(k.results.results,true);
 return html+`<details><summary>목록에 없으면 견적 직접 입력</summary>${quoteForm(k.kind==='material'?{kind:'material',name:target.name,material:target.material,spec:target.spec,unit:target.unit}:{kind:'equipment',spec:equipmentSpec(target),unit:'대·일'})}<div class="btns spaced">${action('pick-quote','견적 등록 후 선정 검토','')}</div></details>`;
}
function drawPick(){const k=M.pick,heading=k.kind==='material'?'재료 가격 검색·선정':'장비 가격 검색·선정';if($('dialog').open){$('dialog-title').textContent=heading;$('dialog-body').innerHTML=pickBody();enhanceDates($('dialog-body'));}else openDialog(heading,pickBody());}
async function searchPick(){const k=M.pick;k.results=await api('price-search',{kind:k.kind,query:k.query,design_date:draft.design_date});}
async function pickAction(act,b){
 const k=M.pick;
 try{
  k.error='';
  if(act==='pick-search'){k.query=val('pick-query');await searchPick();}
  if(act==='choose-candidate')k.chosen=k.results.results.find(c=>c.candidate_id===b.dataset.id);
  if(act==='unchoose-candidate')k.chosen=null;
  if(act==='pick-quote'){const r=await api('price-quote',{record:quoteRecord(),design_date:draft.design_date});if(r.candidate.kind!==k.kind)throw new Error('견적의 구분(재료/장비)이 선정 대상과 다릅니다.');k.chosen=r.candidate;}
  if(act==='confirm-candidate'){
   const target=pickTarget(),checks={no_overlap:$('sel-overlap').checked};
   for(const [i,key] of [['sel-vat','vat_evidence'],['sel-transport-evidence','transport_evidence'],['sel-transport-review','transport_review'],['sel-older','older_source_reason']])if($(i))checks[key]=val(i);
   if($('sel-transport')&&val('sel-transport'))checks.includes_transport=val('sel-transport')==='true';
   const body={candidate_id:k.chosen.candidate_id,design_date:draft.design_date,reviewer:val('sel-reviewer'),reason:val('sel-reason'),checks};
   if($('sel-adopt')?.checked){checks.adopt_official=true;checks.spelling_reason=val('sel-spelling');}
   if(k.kind==='material')body.line={name:target.name,material:target.material,spec:target.spec,unit:target.unit};else body.spec=equipmentSpec(target);
   const {entry}=await api('price-select',body);
   if(k.kind==='material'){if(entry.spec_change){target.spec=entry.spec;target.scope_confirmed=false;}target.price_candidates=[...target.price_candidates.filter(x=>x.id!==entry.id),entry];target.selected_price_id=entry.id;}
   else target.expense.equipment=entry;
   markDirty();clearDialog();M.pick=null;render();note('선정 기록을 남기고 이 설계에 적용했습니다. 초안 저장을 눌러 보관하세요.','ok');return;
  }
 }catch(e){k.error=e.message;}
 // keep what the user typed when only an error is added
 if(k.error&&$('pick-error')){$('pick-error').innerHTML=`<div class="error">${esc(k.error)}</div>`;$('pick-error').scrollIntoView({block:'nearest'});}else drawPick();
}

// ---------------------------------------------------------------- rule review

const REVIEW_SECTIONS=[
 ['적용 조건',['applicability']],['포함 작업',['includes']],
 ['별도 산정',['separate_review','combined_cost_hold','separate_cost_decision']],
 ['할증·보정 및 비용 규정',['labor_percentage','output_multiplier','labor_surcharge','removal_ratio']],
 ['적용 제외·개별 품셈 우선',['relocation','specific_priority']],
 ['기타 주석·표 근거',[]],['AI 비교·관련 후보 근거',[]]
];
function reviewEvidence(result){
 const p=result.payload,evidence={...result.ai_evidence,...p.evidence};
 const groups=[],covered=new Set(),sections=REVIEW_SECTIONS.map(([label])=>({label,groups:[]}));
 const add=(label,ids)=>{
  const unique=[...new Set(ids.filter(id=>Object.hasOwn(evidence,id)))];
  unique.forEach(id=>covered.add(id));
  const group={label,ids:unique,index:unique.length?groups.length:null,pages:[...new Set(unique.map(id=>evidence[id].pdf_page))].sort((a,b)=>a-b)};
  if(unique.length)groups.push(group);
  return group;
 };
 const lines=p.lines.map(line=>{
  const label=[PHASE[line.phase]||line.phase,...Object.values(line.select)].join(' · ');
  const references=line.resources.flatMap(r=>(r.derivation||'').split(/[\s(),]+/)).filter(id=>Object.hasOwn(evidence,id));
  const group=add(label,[...line.resources.map(r=>r.cell),line.output_cell,...references.filter(id=>evidence[id].kind==='cell')]);
  group.pages=[...new Set([...group.pages,...references.map(id=>evidence[id].pdf_page)])].sort((a,b)=>a-b);
  return {line,group};
 });
 const extras=new Map();
 for(const [id,e] of Object.entries(evidence)){
  if(covered.has(id))continue;
  const code=e.code||id.split(':')[0];
  const comparison=!Object.hasOwn(p.evidence,id)&&code!==p.code;
  const disposition=p.separate_review.some(n=>n.note_id===id)?'separate_review':p.dispositions[id];
  const category=REVIEW_SECTIONS.findIndex(([,types])=>types.includes(disposition));
  const section=comparison?sections.at(-1):sections[category<0?5:category];
  const parts=e.row_path||[];
  const label=e.kind==='note'?DISP[disposition]||'원문 주석':parts.join(' · ')||'표 값';
  const key=e.kind==='note'?id:JSON.stringify([comparison,e.pdf_page,code,id.split(':').slice(0,-1),parts]);
  if(!extras.has(key))extras.set(key,{label,section,entries:[],code});
  extras.get(key).entries.push([id,e]);
 }
 for(const {label,section,entries,code} of extras.values()){
  const group=add(label,entries.map(([id])=>id));
  section.groups.push({...group,entries,code});
 }
 return {evidence,groups,lines,sections};
}
function reviewPageButtons(pages,group){
 return pages.map(pg=>action('review-source',`PDF ${pg}쪽`,'secondary small',`data-page="${pg}" ${group?.index!=null?`data-group="${group.index}"`:''}`)).join(' ');
}
function reviewTick(v,g,compact=false){
 if(g.index===null||v.result.same_as_latest)return '';
 return `<label class="check review-check"><input type="checkbox" id="review-mark-${g.index}" data-m="evidence" data-index="${g.index}" aria-label="${attr(g.label+' 원문 대조 확인')}" ${v.checks.has(g.index)?'checked':''}><span>확인${compact?'':` <small>(근거 ${g.ids.length}개)</small>`}</span></label>`;
}
function reviewProgress(v){
 const checked=v.checks.size,total=v.groups.length,count=v.checked.size,all=Object.keys(v.evidence).length;
 return `묶음 ${checked}/${total} · 개별 근거 ${count}/${all} · 미확인 묶음 ${total-checked}개`;
}
function setReviewChecks(v,index,checked){
 if(checked)v.checks.add(index);else v.checks.delete(index);
 updateReviewChecks(v);
}
function updateReviewChecks(v){
 v.checked=new Set([...v.checks].flatMap(i=>v.groups[i].ids));
 $('evidence-count').textContent=reviewProgress(v);
 for(const id of ['review-prev','review-next'])$(id).hidden=v.checks.size===v.groups.length;
}
function steelReviewMatrix(v,roles){
 const types=v.result.payload.selectors.find(s=>s.key==='install_type').values;
 const cols=types.flatMap(type=>v.lines.filter(({line})=>line.select.install_type===type));
 const cells=roles.map(role=>tr([esc(role),...cols.map(({line})=>line.resources.filter(r=>r.name===role).map(r=>{
  const e=v.evidence[r.cell],where=`PDF ${e?.pdf_page||757}쪽 · ${line.select.install_type} · ${line.select.steel} · ${role}`;
  return `<span title="${attr(where)}"><strong>${esc(r.factor)}</strong> ${esc(r.unit)}</span>`;
 }).join('<br>')||'—')]));
 cells.push(tr(['원문 대조',...cols.map(({group})=>reviewTick(v,group,true)+reviewPageButtons(group.pages,group))]));
 const evidence=cols.flatMap(({line})=>line.resources.map(r=>{
  const e=v.evidence[r.cell];return `PDF ${e?.pdf_page||757}쪽 · ${line.select.install_type} · ${line.select.steel} · ${r.name} (${r.cell})`;
 }));
 return `<div class="table-wrap"><table class="steel-review"><thead><tr><th rowspan="2">직종</th>${types.map(type=>`<th colspan="${cols.filter(({line})=>line.select.install_type===type).length}" scope="colgroup">${esc(type)}</th>`).join('')}</tr><tr>${cols.map(({line})=>`<th scope="col">${esc(line.select.steel)}</th>`).join('')}</tr></thead><tbody>${cells.join('')}</tbody></table></div><p class="hint">PDF ${v.result.payload.page}쪽 · 작업방법, 철재 구분, 직종 순서로 원문 칸을 대조하세요.</p><details><summary>공량표 원문 위치와 기술 식별자</summary>${list(evidence)}</details>`;
}
function reviewTables(v){
 const p=v.result.payload;
 const roles=[...new Set(v.lines.flatMap(({line})=>line.resources.map(r=>r.name)))];
 const hasOutput=v.lines.some(({line})=>line.daily_output!=null);
 const title=p.calculation_type==='daily_crew'?'작업조 공량 및 일 시공량 대조':'조건별 직종·장비 공량 대조';
 const heads=[...(p.selectors.length?p.selectors.map(s=>s.label):['적용 조건']),...(p.phases.length>1?['작업']:[]),...roles,...(hasOutput?['일 시공량']:[]),v.result.same_as_latest?'관련 PDF':'원문 대조 확인'];
 const data=v.lines.map(({line,group})=>tr([
  ...(p.selectors.length?p.selectors.map(s=>`<strong>${esc(line.select[s.key]||'—')}</strong>`):['공통']),
  ...(p.phases.length>1?[esc(PHASE[line.phase]||line.phase)]:[]),
  ...roles.map(role=>line.resources.filter(r=>r.name===role).map(r=>`<strong>${esc(r.factor)}</strong> ${esc(r.unit)}${r.derivation?`<details><summary>산출 근거</summary>${esc(r.derivation)}</details>`:''}`).join('<br>')||'—'),
  ...(hasOutput?[line.daily_output==null?'—':esc(`${line.daily_output} ${p.quantity.unit}/일`)]:[]),
  reviewTick(v,group)+reviewPageButtons(group.pages,group)
 ]));
 let html=v.lines.length?`<h3>${title}</h3>`:'';
 const selector=v.lines.length>20&&p.selectors.find(s=>new Set(v.lines.map(({line})=>line.select[s.key])).size>1);
 if(p.rule_key==='기계설비:9-1-2')html+=steelReviewMatrix(v,roles);
 else if(selector){
  const groups=new Map();
  v.lines.forEach(({line},i)=>{
   const value=line.select[selector.key]||'공통';
   if(!groups.has(value))groups.set(value,[]);
   groups.get(value).push(data[i]);
  });
  html+=[...groups].map(([value,rows],i)=>{
   const key=`rule-${v.result.sha256}-${i}`;
   return `<details class="review-quantity-group" data-keep="${attr(key)}" ${openSections.has(key)?'open':''}><summary>${esc(`${selector.label} ${value} · ${rows.length}행`)}</summary>${table(heads,rows,'rule-quantities')}</details>`;
  }).join('');
 }else if(v.lines.length)html+=table(heads,data,'rule-quantities');
 const applied=p.conditions.map(c=>c.kind==='limit'?`${c.label} · 실제 값(${c.unit}) · 원문 범위 ${c.required}`:`${c.label} · 계산에 필요한 답 ${c.required}`);
 const options=p.selectors.map(selectorText);
 const unavailable=p.unavailable||[];
 for(const section of v.sections){
  let details='';
  if(section.label==='적용 조건'&&(applied.length||options.length))details=`<details><summary>설계 화면의 조건·규격 질문</summary>${list([...applied,...options])}</details>`;
  if(section.label==='적용 제외·개별 품셈 우선'&&unavailable.length)details=`<details><summary>원문 값이 없는 조합 ${unavailable.length}개</summary>${list(unavailable.map(row=>Object.values(row).join(' · ')))}</details>`;
  if(!section.groups.length&&!details)continue;
  html+=`<section class="subpanel rule-notes"><h3>${section.label}</h3>${details}${section.groups.map(g=>{
   const texts=g.entries.map(([id,e])=>{
    const adjustments=p.adjustments.filter(x=>x.note_id===id).map(a=>
     a.multiplier?`시공량 ×${a.multiplier}`:a.cap?`품 할증 상한 ${a.cap}%`:
     a.percent==null?'':`품 ${Math.abs(Number(a.percent))}% ${Number(a.percent)<0?'감산':'가산'}`);
    const cost=p.expenses.find(x=>x.note_id===id&&x.kind==='labor_cost_percentage'&&x.rate!=null);
    const rate=cost?`노무비의 ${Number(cost.rate)*100}%`:'';
    return e.kind==='note'?[e.text,...adjustments,rate].filter(Boolean).join(' · '):[...(e.col_path||[]),`${e.value} ${e.unit||''}`].join(' · ');
   });
   const noteEntry=g.entries.find(([,e])=>e.kind==='note');
   const label=noteEntry?authorNote({...noteEntry[1],evidence_id:noteEntry[0]}):g.code!==p.code?`${g.code} · ${g.label}`:[section.label,'별도 계상'].includes(g.label)?'':g.label;
   return `<div class="rule-note"><div>${label?`<strong>${esc(label)}</strong>`:''}${texts.length===1?`<p>${esc(texts[0])}</p>`:list(texts)}<details><summary>근거 위치</summary>${list(g.ids)}</details></div><div>${reviewTick(v,g)}${reviewPageButtons(g.pages,g)}</div></div>`;
  }).join('')}</section>`;
 }
 return html;
}
function reviewSourcePane(v){
 return `<section id="review-source-pane" class="subpanel"><h3>PDF 원문 대조</h3><div class="btns">${action('source','크게 보기','secondary small',`id="review-source-large" ${v.source?`data-page="${v.source.page}"`:'hidden'}`)}${action('review-source-back','대조 항목으로 돌아가기','secondary small','id="review-source-back" hidden')}</div><p id="review-source-status" role="status">${v.source?`PDF ${v.source.page}쪽`:'원문 쪽 버튼을 누르면 여기에 표시됩니다.'}</p><div class="review-source-picture"><img id="review-source-image" ${v.source?`src="${attr(v.source.url)}" alt="표준품셈 원문 PDF ${v.source.page}쪽"`:'hidden alt=""'}><div id="review-source-boxes" aria-hidden="true"></div></div></section>`;
}
async function reviewSourceBoxes(){
 const source=M.review?.source,img=$('review-source-image'),boxes=$('review-source-boxes');
 if(!source?.coordinates?.length||!img||!boxes)return;
 try{await img.decode();}catch{return;}
 if(M.review?.source!==source||!boxes.isConnected)return;
 // The existing /api/source rasterizes page coordinates with Matrix(1.5,1.5).
 paintSourceBoxes(img,boxes,source.coordinates);
}
async function showReviewSource(button){
 const v=M.review,pg=Number(button.dataset.page),pane=$('review-source-pane'),status=$('review-source-status'),img=$('review-source-image');
 v.sourceFrom=button;
 $('review-source-back').hidden=false;
 if(getComputedStyle(pane).position!=='sticky')pane.scrollIntoView({block:'start'});
 status.textContent=`PDF ${pg}쪽 불러오는 중…`;
 const large=$('review-source-large');
 img.hidden=true;large.hidden=true;
 try{
  const file=await api('source',{page:pg,document_hash:v.result.payload.document_hash},'blob');
  const url='data:image/png;base64,'+await readB64(file.blob);
  if(M.review!==v||!pane.isConnected)return;
  const group=button.dataset.group!==undefined?v.groups[+button.dataset.group]:null;
  const coordinates=(group?.ids||[]).map(id=>v.evidence[id]).filter(e=>e?.pdf_page===pg&&e.kind==='cell'&&Array.isArray(e.bbox)&&e.bbox.length===4&&e.bbox.every(Number.isFinite)).map(e=>e.bbox);
  v.source={page:pg,url,coordinates};
  $('review-source-boxes').innerHTML='';
  img.src=url;img.alt=`표준품셈 원문 PDF ${pg}쪽`;img.hidden=false;
  large.dataset.page=pg;large.hidden=false;
  status.textContent=`PDF ${pg}쪽`+(group&&!coordinates.length?' · 자동 위치 확인 불가. 해당 쪽의 표 또는 주석을 대조하세요.':'');
  void reviewSourceBoxes();
 }catch(e){status.textContent='원문을 불러오지 못했습니다. '+e.message;}
}
function focusReviewField(field){
 if(!field)return;
 for(let parent=field.parentElement;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
 field.scrollIntoView({block:'center'});
 field.focus({preventScroll:true});
}
function nextReviewGroup(v,direction=0){
 const pending=v.groups.filter(g=>!v.checks.has(g.index));
 if(!pending.length)return;
 const group=direction>0?pending.find(g=>g.index>(v.focusGroup??-1))||pending[0]:
  direction<0?(v.focusGroup===undefined?pending.at(-1):pending.findLast(g=>g.index<v.focusGroup)||pending.at(-1)):pending[0];
 v.focusGroup=group.index;
 focusReviewField($('review-mark-'+group.index));
}
function reviewPanel(){
 const v=M.review;if(!v)return '';
 if(v.registered){const r=v.registered.rule;return panel('규칙 승인·등록 완료',`<div class="success-note" id="approve-result" role="status">${esc(`${named(r)} 개정 r${r.revision}을 등록했습니다. 검토자 ${r.reviewer} · ${reviewTime(r.reviewed_at)}`)}</div><details><summary>원문 및 규칙 식별 정보</summary><p class="hint">원문 해시 ${esc(r.document_hash)}<br>규칙 내용 해시 ${esc(r.payload_sha256)}</p></details>${v.registered.dependents.filter(d=>d.needs_review).map(d=>warn(`종속 규칙 재검토 필요: ${d.title} (${d.rule_id}) — 이전 기준 개정에 연결돼 있어 다시 검증·승인하기 전에는 계산이 보류됩니다.`)).join('')}${M.guidedRule?action('review-return','설계 화면으로 돌아가기','primary'):''}${M.guidedRule&&wizardVisible()&&r.document_hash===(draft.document_hash||info.source.sha256)?action('wiz-approved-select','이 규칙을 현재 품에 선택하고 돌아가기'):''}`);}
 const result=v.result;
 if(!result.ok){
  const failure=authorNoteFailure(result.reason);
  return panel(`원문 검증 결과: ${v.label}`,`<div class="error" id="verify-failure">등록할 수 없습니다 — ${esc(failure?.message||result.reason)}</div>
   ${failure?action('author-fix-note','해당 주석으로 돌아가기','primary',`data-note="${attr(failure.number)}"`):''}
   <p class="hint">원문의 적용 범위를 확인하세요. 지원되지 않는 산식에는 현장 견적과 검토 근거를 사용하세요.</p>${M.designTarget?.itemId?action('catalog-quote','이 품에 근거 있는 직접견적 입력'):''}`);
 }
 const p=result.payload,pages=[...new Set([p.page,...Object.values(v.evidence).map(e=>e.pdf_page)])].sort((a,b)=>a-b);
 let html=`<p>${esc(info.source.version)} · ${esc(p.division+' '+(p.chapter||''))}</p><p><b>기준 단위</b> ${esc(`${p.quantity.base_quantity||''} ${p.quantity.unit}`.trim())} · <b>적용 작업 범위</b> ${esc(p.phases.map(x=>PHASE[x]||x).join(', '))} · ${esc(CALC[p.calculation_type])}</p><div class="btns">${reviewPageButtons(pages)}</div><details><summary>원문 및 규칙 식별 정보</summary><p>규칙 키 ${esc(p.rule_key)}<br>원문 해시 ${esc(p.document_hash)}<br>규칙 내용 해시 ${esc(result.sha256)}</p></details>`;
 if(result.same_as_latest){
  html+=notice(`등록된 최신 개정 r${result.latest.revision}을 사용할 수 있습니다. 검토자 ${result.latest.reviewer} · ${reviewTime(result.latest.reviewed_at)}`);
  if(M.guidedRule)html+=action('review-return','설계 화면으로 돌아가기','primary');
  html+=`<div class="rule-comparison"><details><summary>승인된 규칙 내용 보기</summary>${reviewTables(v)}</details>${reviewSourcePane(v)}</div>`;
  return `<div id="review">${panel(named(p),html)}</div>`;
 }
 if(p.base_rule)html+=notice(`기준 설치 규칙 ${p.base_rule.rule_id} (${p.base_rule.code} ${p.base_rule.title}) 의 신설 품에 ${p.base_rule.ratio_category?`4-1-7 표 '${p.base_rule.ratio_category}' 철거율 적용: `+Object.entries(p.base_rule.ratio_percents).map(([k,v])=>(p.base_rule.specific_removal||{})[k]?`${k} → ${p.base_rule.specific_removal[k]} 개별 해체품 우선(보류)`:`${k} ${v}%`).join(' / ')+` · 이설 ${p.base_rule.relocation_percent}%는 표시만(자동 계산 안 함)`:p.base_rule.ratio_percent+'% 적용'}`);
 if(result.latest){
  html+=`<h3>등록된 r${result.latest.revision}과 달라지는 점 (승인하면 새 개정)</h3>${list(result.differences)}`;
  const shortEvidence=e=>e?[e.pdf_page+'쪽',e.text,...(e.row_path||[]),...(e.col_path||[]),e.value,e.unit].filter(x=>x!=null).join(' · '):'—';
  html+=result.changed_evidence?.length?table(['변경 근거','기존 승인','이번 검증'],result.changed_evidence.map(e=>
   tr([e.id,shortEvidence(e.before),shortEvidence(e.after)].map(esc)))):notice('표시된 계산 근거는 이전 개정과 같습니다. 이번 원문 검증 결과를 확인해 개정 승인을 진행하세요.');
 }
 if(result.dependents.length)html+=warn('새 개정을 등록하면 종속 철거 규칙을 다시 검토해야 합니다. '+result.dependents.map(d=>d.title).join(', '));
 html+=notice('전체 규칙을 등록하려면 모든 행과 주석을 대조하세요. 행을 확인하면 해당 행의 개별 근거를 모두 확인한 것으로 기록합니다. 여러 행에 공통인 근거는 확인한 다른 행에도 있을 때 유지됩니다. 설계에서 쓸 높이·규격은 설계 화면에서 실제 값을 입력하세요.');
 const finished=v.checks.size===v.groups.length?'hidden':'';
 html+=`<div class="review-progress"><strong id="evidence-count" role="status">${reviewProgress(v)}</strong><div class="btns">${v.lines.length?action('review-group-all','공량표 전체 확인','secondary small','data-value="table"'):''}${v.sections.some(s=>s.groups.length)?action('review-group-all','주석·별도 근거 전체 확인','secondary small','data-value="notes"'):''}${action('review-prev','이전 미확인','secondary small',`id="review-prev" ${finished}`)}${action('review-next','다음 미확인','secondary small',`id="review-next" ${finished}`)}<a href="#approve-form">검토 승인으로 이동</a></div></div><div class="rule-comparison"><div>${reviewTables(v)}</div>${reviewSourcePane(v)}</div>`;
 html+=`<div class="subpanel" id="approve-form"><h3>검토 승인</h3><div class="grid">${input('approve-reviewer','검토자 (본인 이름)',{max:100,value:M.ruleReviewer||draft.general_reviewer})}${input('approve-note','검토 메모 (선택)')}</div><div class="checks spaced">${box('approve-confirmed','원문 PDF와 직접 대조했습니다')}</div>${action('approve-rule','검토 승인·등록','')}<p id="approve-status" role="status"></p><p class="hint">승인하면 검토 일시와 원문 해시를 포함한 개정이 저장됩니다.</p></div>`;
 return `<div id="review">${panel(named(p),html)}</div>`;
}
function rulesPage(){
 const d=M.rules;if(!d)return '<p>등록 규칙 목록을 불러옵니다. 실패하면 메뉴에서 다시 선택하세요.</p>';
 const registered=d.rules.length?table(['품셈','계산·개정','검토','해시(원문 / 규칙)','상태',''],d.rules.map(r=>tr([`${esc(named(r))}<small class="block">${esc(r.division)} · ${esc(r.rule_key)}</small>`,`${esc(CALC[r.calculation_type])} r${r.revision}`,`${esc(r.reviewer)}<small class="block">${esc(reviewTime(r.reviewed_at))}</small>`,`<small>${esc(short(r.document_hash))}<br>${esc(short(r.payload_sha256))}</small>`,r.stale_excerpt&&r.latest?'<b class="warn-text">원문 표 재검토 필요</b>':r.stale_base&&r.latest?'<b class="warn-text">기준 규칙 개정됨 · 재검토 필요</b>':r.latest?'최신 개정':'이전 개정',pageButtons(r.pages)+(r.latest&&(r.stale_excerpt||r.stale_base)?action('verify-revision','이전 정의 재검토','secondary small',`data-id="${attr(r.rule_id)}"`):'')])),'rule-table'):'<p class="muted">등록한 규칙이 없습니다.</p>';
 const specs=d.specs.map(s=>{
  const review=M.review?.body.spec_name===s.name?M.review:null;
  const verified=review?.registered?.rule??(review?.result.same_as_latest?review.result.latest:null);
  const state=verified&&d.rules.some(r=>r.latest&&r.rule_id===verified.rule_id&&!r.stale_base&&!r.stale_excerpt)?'current':s.state;
  return `<div class="ref" data-spec="${attr(s.name)}"><div><strong>${esc(named(s))}</strong><small><span class="tag">${esc(SPEC_STATE[s.approved_rule?'current':state])}</span> ${esc(s.division||'')} · PDF ${esc(s.page)}쪽 · ${esc(CALC[s.calculation_type]||'')}</small>${definitionDescription(s)}<details><summary>상세 근거</summary><small>${esc(s.name)}</small></details></div>${action('verify-spec','원문 검증·검토','secondary small',`data-name="${attr(s.name)}"`)}</div>`;
 }).join('');
 const search=M.search, sameSource=(draft.document_hash||info.source.sha256)===d.document_hash;
 const selection=M.guidedRule&&wizardVisible()&&sameSource;
 const found=search?.loading?'<p role="status">선택한 범위의 품셈을 찾고 있습니다…</p>':search?search.results.map(c=>{
  const location=`data-page="${c.page}" data-code="${attr(c.code)}"`;
  const choices=selection?c.registered_rules.map(k=>action('wiz-catalog-select','등록 규칙 선택 · '+k,'secondary small',`${location} data-key="${attr(k)}"`)).join('')
   +action('wiz-catalog-select','검토 대상으로 선택','secondary small',location)
   +(c.pilot?action('wiz-catalog-select','내장 규칙 적용 범위 확인','secondary small',`${location} data-pilot="${attr(c.pilot)}"`):''):'';
  return `<div class="ref" data-code="${attr(c.code)}" data-page="${c.page}"><div>${esc(c.title)}<small><span class="tag">${c.registered_rules.length?'검토·등록된 규칙':c.pilot?'내장 검증 규칙':c.spec_files.length?'미등록 규칙 · 검토 후 등록':'원문 검색 지원 · 계산 규칙 미등록'}</span> ${esc(c.division||'')} ${esc(c.chapter||'')} · PDF ${c.page}쪽</small></div><div class="btns">${sameSource?action('catalog-design','이 품셈으로 설계','primary small',location):''}${action('source','원문 보기','secondary small',`data-page="${c.page}"`)}<details><summary>원문·규칙 관리</summary><div class="btns">${choices}${c.spec_files.map(n=>action('verify-spec','기존 규칙 정의 검토','secondary small',`data-name="${attr(n)}"`)).join('')}${action('author-open','신규 규칙 직접 작성 / AI 보조','secondary small',location)}</div></details></div></div>`;
 }).join('')||'<p class="muted">후보가 없습니다. 장 선택을 비우고 품셈 번호 또는 제목으로 검색하면 장을 확인할 수 없는 원문도 찾을 수 있습니다.</p>':'';
 const legacy=legacyStandardHint(search?.query);
 const searchPanel=panel('품셈 직접 검색·부문 탐색',`<div class="grid">${input('std-query','품셈 번호 또는 제목',{value:search?.query,wide:true})}${choice('std-division','부문',(search?.divisions||[]).map(t=>[t,t]),search?.division)}${choice('std-chapter','장',(search?.chapters||[]).map(t=>[t,t]),search?.chapter)}</div><p class="hint">부문과 장을 고르면 해당 목록이 열립니다. 목록 안에서 번호나 제목을 검색할 수 있습니다.</p><div class="btns spaced">${action('std-search','검색','')}${search?.offset>0?action('std-search','이전 결과','secondary',`data-offset="${Math.max(0,search.offset-15)}"`):''}${search?.offset+15<search?.total?action('std-search','다음 결과','secondary',`data-offset="${search.offset+15}"`):''}</div>${legacy?warn(legacy):''}<div class="ref-list">${found}</div>`);
 return `<h1>품셈 계산 규칙 검토·등록</h1><p class="intro">원문 표·주석을 대조해 승인한 규칙으로 계산합니다. 원문으로 직접 작성하거나 AI 분석을 보조로 사용할 수 있습니다.</p>${M.guidedRule?notice(sameSource?'원문과 작업 범위를 확인한 뒤 규칙을 선택하세요. 등록과 이 설계에 적용하는 절차는 각각 확인합니다.':'현재 설계의 원문 버전은 이 규칙 목록의 원문과 다릅니다. 설계 상세 화면이나 신규 원문 등록·비교에서 해당 버전 규칙을 검토하세요.'):''}${reviewPanel()}${authorPanel()}`
 +catalogDesignPanel()+searchPanel
 +panel('등록된 계산 규칙',registered)
 +panel('검토할 수 있는 규칙 정의 (프로그램 포함 파일)',`<div class="ref-list">${specs}</div>`)
 +panel('사용자 작성 규칙 정의 검토',`<p class="hint">지원 유형: 단위당 품 · 일일 작업조 · 신설품 비율 철거. 작성된 정의 파일(.json)을 선택하면 계수는 파일이 아니라 등록 원문에서 읽어 검증합니다. 원문 후보 검색의 규칙 작성 버튼에서 직접 작성할 수 있습니다.</p><label class="field"><span>규칙 정의 파일</span><input type="file" data-m="spec-file" accept=".json"></label>`)
 ;
}
function definitionDescription(s){
 return `<p>${esc((s.scope||[]).join(' · '))}</p>${s.reason?warn(s.reason):''}`;
}
function catalogDesignPanel(){
 const target=M.designTarget;if(!target||M.review||author)return '';
 const c=target.source;
 const destination=target.itemId&&draft.items.some(it=>it.id===target.itemId)?'<p class="hint">작성 중인 품에 연결합니다.</p>':draft.items.length?`<div class="grid">${choice('catalog-target','어디에 적용할까요?',[
  ['new','새 품으로 추가'],...draft.items.map((it,i)=>[it.id,`기존 품 ${i+1} · ${it.work_name||'작업명 입력 전'}`])],target.itemId||'')}</div>`:'';
 const registered=c.registered_rules.map(key=>M.rules.rules.find(r=>r.latest&&r.rule_key===key)).filter(Boolean);
 return `<div id="catalog-design">${destination}${methodChoices({source:c,rules:registered,definitions:c.definitions||[],pilot:c.pilot,catalog:true})}</div>`;
}
function finishStandardSelection(it,unit){
 delete it.standard_released;delete it.released_rule;
 it.standard_selection=standardSelection(it);
 if(unit&&!it.unit&&!it.quantity)it.unit=unit;
 if(!wizardVisible()){render();return analyzeCurrent(selected);}
 const needsInfo=!draft.title.trim()||!draft.design_date||!draft.trades.length;
 const needsQty=it.answers.pilot_standard==='scaffold'||it.quantity_mode==='direct'&&(!it.quantity||!compatibleWorkUnit(it.unit,unit));
 wizStage(needsInfo?'info':needsQty?'qty':'work');
}
function carryStandardInputs(it,previous,rule,source){
 const same=rule&&it.released_rule?.hash===standardContext().document_hash&&it.released_rule.id===rule.rule_id;
 if(same){Object.assign(it.answers,previous);return;}
 let keys=[];
 if(rule?.code==='13-1-3'||rule?.base_code==='13-1-3')keys=['valve_type','valve_size','size_mm','pressure'];
 if(rule?.code==='13-3-1'||rule?.base_code==='13-3-1')keys=['size_mm','thickness_mm','part'];
 if(source.pilot==='insulation'&&!rule)keys=['diameter_mm','thickness_mm','material','reuse','cut_removal'];
 for(const key of keys)if(previous[key]!=null)it.answers[key]=previous[key];
}
async function applyCatalogDesign(rule){
 const target=M.designTarget,c=target.source;
 const digest=draft.document_hash||info.source.sha256;
 if(digest!==(target.inline?info.source.sha256:M.rules.document_hash)||rule&&(rule.document_hash!==digest||rule.code!==c.code||rule.page!==c.page||rule.stale_base||rule.stale_excerpt))throw new Error('선택한 품셈의 원문과 승인 규칙을 다시 확인하세요.');
 const index=draft.items.findIndex(it=>it.id===target.itemId);
 if(target.itemId&&index<0)throw new Error('적용할 기존 품을 찾을 수 없습니다.');
 const it=index<0?newItem():draft.items[index];
 if(!wizardRuleMatches(it,c.code,c.division||''))throw new Error('선택한 작업 종류·공법과 다른 품셈입니다.');
 if(phaseRuleBlocked(rule,it))throw new Error('실제 작업 구분과 맞지 않는 규칙입니다. 철거·설치에 맞는 다른 품셈을 검색하세요.');
 if(partsRemovalRow(it)&&rule?.code==='13-3-1'&&rule.phases?.includes('install')&&!rule.phases?.includes('remove')){
  throw new Error('설치 전용 품셈입니다. 해체 품셈 선택에서 철거 규칙을 선택하거나 원문을 근거로 별도 규칙을 검토하세요.');
 }
 if(it.phase_group&&it.insulation_detail&&rule?.code==='13-3-1'&&
    rule.rule_key.endsWith(':parts')!==(it.insulation_detail!=='직관'))
  throw new Error('보온 대상과 품셈 단위를 확인하세요. 직관과 부속품 원문 표는 각각 선택합니다.');
 await syncCalculationSources();
 if(target.inline&&!inlineReviewActive(target))throw new Error('규칙은 등록됐지만 설계 항목이 바뀌었습니다. 현재 품에서 적용할 규칙을 선택하세요.');
 if(index<0)draft.items.push(it);
 selected=index<0?draft.items.length-1:index;
 const previous=it.answers;
 const sameRule=rule&&previous.rule_id===rule.rule_id&&it.standard_selection?.[0]===digest;
 const valveTransition=rule?.base_code==='13-1-3'&&previous.rule_key==='기계설비:13-1-3';
 const insulationPilot=!rule&&c.pilot==='insulation';
 invalidateItem(selected,true);
 delete it.standard_mode;
 if(!it.work_name.trim())it.work_name=c.title.replace(/^\d+-\d+-\d+\s*/, '').trim();
 Object.assign(it.answers,rule?{rule_key:rule.rule_key,rule_id:rule.rule_id,rule_revision:rule.revision}:{pilot_standard:c.pilot});
 if(sameRule)Object.assign(it.answers,previous);
 carryStandardInputs(it,previous,rule,c);
 if(valveTransition||it.valve_group&&(rule?.code==='13-1-3'||rule?.base_code==='13-1-3'))for(const key of ['valve_type','valve_size','size_mm','pressure','valve_independent'])
  if(previous[key]!=null)it.answers[key]=previous[key];
 if(insulationPilot){
  const previousInstall=previous.rule_key?.startsWith('기계설비:13-3-1:');
  const carried=previousInstall?{diameter_mm:previous.size_mm,thickness_mm:previous.thickness_mm}:
   Object.fromEntries(['diameter_mm','thickness_mm','material','reuse','cut_removal'].map(key=>[key,previous[key]]));
  for(const [key,value] of Object.entries(carried))if(value!=null)it.answers[key]=value;
 }
 if(it.phase_group&&rule?.code==='13-3-1'&&previous.size_mm!=null)it.answers.size_mm=previous.size_mm;
 if(it.phase_group&&rule?.code==='13-3-1')it.insulation_target=rule.rule_key.endsWith(':parts')?'parts':'pipe';
 if(c.pilot==='scaffold'&&!rule){it.scaffold_kind='system';it.answers.method=c.code==='2-7-3'?'lifting':'manual';}
 if(target.resume&&JSON.stringify(standardSelection(it))===JSON.stringify(target.resume.selection))
  Object.assign(it.answers,target.resume.answers);
 if(target.inline)clearInlineReview();
 M.designTarget=null;M.guidedRule=false;wiz.itemId=null;
 const needsInfo=!draft.title.trim()||!draft.design_date||!draft.trades.length;
 if(target.detailed&&!needsInfo){page=null;step=1;}else wiz.paused=false;
 if(!needsInfo&&it.phase_group&&rule?.rule_key===PARTS_REMOVAL_KEY){
  delete it.standard_released;delete it.released_rule;
  it.standard_selection=standardSelection(it);
  if(it.insulation_detail&&INSULATION_TARGETS[it.insulation_detail])it.answers.part=INSULATION_TARGETS[it.insulation_detail];
  const peers=insulationPeers(it), wrong=peers.filter(row=>row!==it&&partsWrongRule(row));
  const replaceWrong=wrong.length&&confirm(`같은 해체 작업의 설치 규칙 ${wrong.length}행도 해체 규칙으로 바꿀까요? 규격과 물량은 유지합니다.`);
  for(const row of peers.filter(row=>row!==it&&(scheduleRuleNeeded(row,rule)||replaceWrong&&wrong.includes(row))))replacePartsInstallRule(row,rule);
  it.standard_selection=standardSelection(it);
  return wizStage('insulation-common');
 }
 if(!needsInfo&&it.valve_group&&(it.valve_group.mode==='reinstall'||!it.quantity)){
  delete it.standard_released;delete it.released_rule;
  it.standard_selection=standardSelection(it);
  return wizStage('valve-table');
 }
 return finishStandardSelection(it,rule?.quantity_unit||(c.pilot==='scaffold'?'㎡':'m'));
}
async function continueCandidate(c){
 const rules=c.registered_rules||[],specs=c.spec_files||[];
 M.designTarget={source:c,itemId:draft.items[selected].id,started:true,detailed:wiz.paused};
 M.review=null;author=null;
 if(rules.length===1&&specs.every(name=>M.rules.specs.find(s=>s.name===name)?.approved_rule===rules[0])){
  const rule=M.rules.rules.find(r=>r.latest&&r.rule_key===rules[0]);
  if(rule&&!rule.stale_base&&!rule.stale_excerpt)return applyCatalogDesign(rule);
  if(rule)return runVerify({recheck_rule_id:rule.rule_id},named(c));
 }
 if(!rules.length&&specs.length===1&&M.rules.specs.find(s=>s.name===specs[0])?.state!=='verify_failed')return runVerify({spec_name:specs[0]},named(c));
 if(!rules.length&&!specs.length&&!c.pilot){
  await authorAction({dataset:{action:'author-open',code:c.code,page:c.page}});
  if(author){author.message='이 품셈에 적용할 계산 규칙이 없습니다. 원문으로 직접 작성하거나 AI 초안을 검토할 수 있습니다. 표 구조가 지원 범위를 벗어나면 근거 있는 직접견적을 사용하세요.';render();}
  return;
 }
 render();$('catalog-design')?.scrollIntoView({block:'center'});
}
async function selectRecommendation(reference){
 const it=draft.items[selected],digest=draft.document_hash||info.source.sha256;
 if(digest!==reference.document_hash||digest!==info.source.sha256)throw new Error('설계 원문이 바뀌었습니다. 후보를 다시 찾아주세요.');
 const query=reference.code,division=reference.division;
 const matches=await api('standard-search',{query,division});
 const source=matches.results.find(c=>c.code===reference.code&&c.page===reference.page&&
  c.division===reference.division&&c.title===reference.title&&c.chapter===reference.chapter);
 if(!source)throw new Error('선택한 후보가 등록 원문과 일치하지 않습니다. 로컬에서 다시 찾아주세요.');
 const a=await analyzeCurrent(selected,{quiet:true,reuse:true});
 if(!a||draft.items[selected]!==it||a.scaffold_split_required)return;
 return openCandidateMethods(it,source,a);
}
function inlineReviewActive(target){
 const it=draft.items[selected];
 return !!(target?.inline&&M.designTarget===target&&!page&&wizardVisible()&&it===target.item&&
  draft===target.draft&&wiz.stage===target.stage&&analysisInput(it)===target.input);
}
function openDesignMethods(it,c,{rules=[],definitions=c.definitions||[],pilot=c.pilot_selectable}={}){
 M.review=null;author=null;page=null;M.guidedRule=false;
 M.designTarget={source:c,itemId:it.id,inline:true,item:it,draft,stage:wiz.stage,
  input:analysisInput(it),rules,definitions,pilot};
 render();$('design-methods')?.scrollIntoView({block:'start'});
}
function methodChoices(target){
 const {source:c,rules,definitions,pilot,catalog}=target;
 const blocked=rules.filter(r=>phaseRuleBlocked(r,target.item));
 const verified=rules.filter(r=>!r.stale_base&&!r.stale_excerpt&&!phaseRuleBlocked(r,target.item));
 const method=(key,title,description,primary=false,extra='')=>{
  const disabled=standardContext().document_hash!==info.source.sha256&&!['source','quote','record'].includes(key);
  return `<div class="subpanel">${action(catalog?'catalog-method':'design-method',title,primary?'primary':'secondary',`data-value="${key}" ${extra} ${disabled?'disabled':''}`)}<p class="hint">${esc(disabled?'이 원문 판본의 규칙 사용·작성은 연결되어 있지 않습니다.':description)}</p></div>`;
 };
 const direct=verified.map(r=>method('approved',r.removal_label||'바로 설계하기',`승인된 규칙으로 물량·조건을 입력합니다. ${(r.scope||[]).join(' · ')}`,true,`data-key="${attr(r.rule_key)}"`)).join('')
  +(pilot?method('pilot','바로 설계하기','내장 검증 규칙으로 물량과 실제 시공 조건을 확인합니다.',true):'');
 const review=definitions.map(d=>method('review',d.removal_label||(d.blocked?'규격 제한 확인':d.prerequisite?'선행 설치 규칙 검토':d.plant_mapping?'플랜트 표 매핑 검토':'원문 검토 후 설계'),
  [d.base?'선행 설치 품셈의 승인 필요':d.plant_mapping?'플랜트 표 매핑 승인 필요':'원문과 적용 근거를 확인해 승인한 뒤 같은 품의 설계를 이어갑니다.',...(d.scope||[])].join(' · '),
  !direct&&!d.blocked&&!d.base&&!d.plant_mapping,`data-name="${attr(d.name)}"`)).join('')
  +rules.filter(r=>r.stale_base||r.stale_excerpt).map(r=>method('recheck','등록 규칙 다시 검토','기준 설치 규칙 또는 원문 근거의 최신 상태를 확인합니다.',false,`data-key="${attr(r.rule_key)}"`)).join('');
 return `<div id="design-methods">${panel('이 품셈을 어떻게 설계할까요?',`<p>${esc(c.title)} · ${esc(c.division||'')} · PDF ${c.page}쪽</p>`+
  (blocked.length?warn('선택한 원문에 등록된 규칙 중 실제 작업 구분과 맞지 않는 규칙은 바로 적용할 수 없습니다. 철거·설치에 맞는 별도 원문 또는 승인된 근거를 선택하세요.')+(!catalog?action('wiz-search','다른 품셈 직접 검색','primary'):''):'')+
  (!direct?notice('바로 설계하기는 이 원문 판본·적용 범위의 확인된 규칙이 있을 때 사용할 수 있습니다. 먼저 원문을 검토하세요. 승인 전에는 공량과 확정 Excel을 보류합니다.'):'')+
  `<div class="grid">${direct}${review}${method('source','원문 및 적용조건 확인','표와 주석이 인쇄된 페이지를 엽니다.')}${method('units','표 구조·단위 검토','작업조·시공량·단위와 원문 위치를 비교합니다.')}${method('manual','원문으로 직접 작성','원문에서 공량표와 적용 조건을 골라 검증·승인을 요청합니다.')}${method('ai','AI 규칙 초안 작성',info.external_ai_allowed?'기존 분석을 확인하거나 명시적으로 승인해 초안을 요청합니다.':'외부 분석은 꺼져 있습니다. 저장 분석을 확인하거나 원문에서 작성할 수 있습니다.')}${method('quote','근거 있는 직접견적','견적의 포함 범위와 재료비·노무비·경비를 직접 검토합니다.')}</div>`+
  `<div class="btns spaced">${!direct&&!review?action(catalog?'catalog-method':'design-method','검토 대상으로 기록','secondary','data-value="record"'):''}${action(catalog?'catalog-cancel':'wiz-cancel-review','이전 · 다른 품셈 선택')}${action(catalog?'catalog-cancel':'wiz-cancel-review','취소')}</div>`)}</div>`;
}
function openCandidateMethods(it,c,a){
 if(!c||a?.scaffold_split_required||a?.coating_split_required||!wizardRuleMatches(it,c.code,c.division||''))return;
 if(a?.removal_design?.source_code===c.code)return openRemovalMethod(it,a);
 const local=a?.candidates.find(x=>x.code===c.code&&x.page===c.page);
 return openDesignMethods(it,{...c,...local},{rules:(a?.rule_options||[]).filter(r=>(c.registered_rules||[]).includes(r.rule_key))});
}
function openRemovalMethod(it,a){
 const destination=a?.removal_design;
 if(!destination)return;
 if(destination.base_code)return openPlantValveRemoval(it,a);
 const removal=a.candidates.find(c=>c.code===destination.code&&c.page===destination.page);
 if(!removal)return;
 if(removal.code==='4-1-4'){
  return openDesignMethods(it,{...removal,title:'배관보온 해체 · 유지관리 4-1-4 · 적용 조건 확인'},{
   rules:[],pilot:removal.pilot_selectable});
 }
 return openCandidateMethods(it,removal,a);
}
function openPlantValveRemoval(it,a){
 const removal=a.candidates.find(c=>c.code==='4-1-7'&&c.page===979);
 if(!removal){note('13-4-6이 준용하는 4-1-7 원문 후보를 찾지 못했습니다. 등록 원문을 확인하세요.','hold');return;}
 const title='플랜트 밸브 철거 · 기준 13-1-3 · 13-4-6에서 4-1-7 준용';
 return openDesignMethods(it,{...removal,title},{rules:a.rule_options.filter(r=>r.base_code==='13-1-3'),
  definitions:(removal.definitions||[]).filter(d=>d.base_code==='13-1-3'),pilot:false});
}
function clearInlineReview(){
 if(!M.designTarget?.inline)return;
 M.designTarget=null;M.review=null;author=null;
}
function inlineReviewPanel(it){
 const target=M.designTarget,c=target.source;
 if(!target.started&&!author&&!M.review)return methodChoices(target);
 if(target.plant)return action('design-method-back','이전 · 설계 방법')+plantPage(target.plant);
 if(author&&!M.review)return action('design-method-back','이전 · 설계 방법')+authorPanel();
 const record=M.review?.result?.ok===false?action('wiz-record-review','검토 대상으로 기록','secondary'):'';
 return `<h1>현재 품의 원문과 적용 범위를 검토하세요</h1><p>${esc(it.work_name)} · ${esc(c.title)} · PDF ${c.page}쪽</p>`+
  notice('원문과 규칙의 적용 범위를 확인하고 승인하면 이 품의 물량·조건 질문으로 이어집니다. 현장 규격과 조건은 이어지는 질문에서 확인합니다.')+
  `<div class="btns spaced">${target.rules?action('design-method-back','이전 · 설계 방법'):action('wiz-cancel-review','이전 · 품셈 후보')}${record}</div>`+
  (M.review?reviewPanel():'<p role="status">등록 원문에서 계산 근거를 확인하고 있습니다…</p>');
}
function beginDesignQuote(it,source){
 const initial=analysis[it.id],selection=standardSelection(it),savedAnswers=it.answers;
 const resume=selection&&source&&initial?.result?.code===source.code&&initial.result.division?.replace(/부문$/,'')===source.division?.replace(/부문$/,'')
  ?{selection,context:standardContext(),answers:Object.fromEntries((initial.answered||[]).map(({key})=>key)
    .filter(key=>!['special','general_conditions','general_guided','rule_id','rule_key','rule_revision','pilot_standard'].includes(key)&&it.answers[key]!==undefined)
    .map(key=>[key,it.answers[key]]))}:null;
 invalidateItem(selected,true);
 if(workGroup(it)){
  for(const key of ['valve_type','valve_size','size_mm','pressure','diameter_mm','part','thickness_mm','material','reuse','cut_removal'])
   if(savedAnswers[key]!=null)it.answers[key]=savedAnswers[key];
  if(it.quantity&&it.unit)it.direct_quote={quantity:it.quantity,unit:it.unit,...it.direct_quote};
 }
 it.standard_mode='direct_quote';
 if(source)it.quote_reference={code:source.code,page:source.page,division:source.division,document_hash:standardContext().document_hash,resume};
 else delete it.quote_reference;
 if(it.direct_quote){it.direct_quote.no_overlap=false;it.direct_quote.supervisor_confirmed=false;}
 clearInlineReview();M.designTarget=null;M.guidedRule=false;
 if(wizardVisible())wizStage('work');else{page=null;step=1;render();}
}
async function leaveDesignQuote(it,discard){
 const ref=it.quote_reference;
 if(discard)delete it.direct_quote;
 else if(it.direct_quote){it.direct_quote.no_overlap=false;it.direct_quote.supervisor_confirmed=false;}
 delete it.quote_reference;delete it.standard_mode;
 invalidateItem(selected,true);clearDialog();wizStage('standard');
 if(!ref||ref.document_hash!==standardContext().document_hash||ref.document_hash!==info.source.sha256)return;
 const result=await api('standard-search',{query:ref.code,division:ref.division});
 const c=result.results.find(x=>x.code===ref.code&&x.page===ref.page&&x.division===ref.division);
 if(!c||draft.items[selected]!==it||wiz.stage!=='standard')return;
 const a=await analyzeCurrent(selected,{quiet:true,reuse:true});
 if(!a||draft.items[selected]!==it)return;
 const local=a.candidates.find(x=>x.code===c.code&&x.page===c.page);
 const source={...c,...local,definitions:local?.definitions??c.definitions??[]};
 openCandidateMethods(it,source,a);
 const target=M.designTarget;
 if(!ref.resume||!Array.isArray(ref.resume.selection?.[2])||!inlineReviewActive(target)||
    Object.entries(standardContext()).some(([key,value])=>ref.resume.context?.[key]!==value))return;
 const [hash,facts,[key,ruleId,revision,pilot]]=ref.resume.selection;
 const currentFacts=['work_name','work_target','scaffold_kind','coating_kind','coating_method','facility_scope'].map(k=>it[k]??null);
 if(hash!==ref.document_hash||JSON.stringify(facts)!==JSON.stringify(currentFacts))return;
 const rule=target.rules.find(r=>r.rule_key===key&&r.rule_id===ruleId&&r.revision===revision&&!r.stale_base&&!r.stale_excerpt);
 if(!rule&&!(pilot&&target.pilot))return;
 target.resume=ref.resume;
 return applyCatalogDesign(rule||null);
}
async function startDesignReview(it,source,body){
 if((draft.document_hash||info.source.sha256)!==info.source.sha256||!wizardRuleMatches(it,source.code,source.division||''))return;
 M.guidedRule=false;M.review=null;author=null;
 M.designTarget={source,itemId:it.id,started:true,inline:true,item:it,draft,stage:wiz.stage,input:analysisInput(it)};
 render();window.scrollTo(0,0);
 try{await runVerify(body,named(source));}
 catch(error){if(inlineReviewActive(M.designTarget)){clearInlineReview();render();}throw error;}
}
function applyDesignCandidate(it,c,rule=null){
 if(!wizardRuleMatches(it,c.code,c.division||''))return;
 if(phaseRuleBlocked(rule,it))throw new Error('실제 작업 구분과 맞지 않는 규칙입니다. 다른 품셈을 선택하세요.');
 const kind=analysis[it.id]?.named_scaffold_kind;
 const previous=it.answers;
 const sameRule=rule&&previous.rule_id===rule.rule_id&&it.standard_selection?.[0]===standardContext().document_hash;
 const valveTransition=rule?.base_code==='13-1-3'&&previous.rule_key==='기계설비:13-1-3';
 invalidateItem(selected,true);
 if(rule){
  if(wizardVisible()&&!page&&(rule.stale_base||rule.stale_excerpt))return startDesignReview(it,c,{recheck_rule_id:rule.rule_id});
  if(kind)it.scaffold_kind=kind;
  if(sameRule)Object.assign(it.answers,previous);
  carryStandardInputs(it,previous,rule,c);
  if(valveTransition)for(const key of ['valve_type','size_mm','pressure','valve_independent'])
   if(previous[key]!=null)it.answers[key]=previous[key];
  Object.assign(it.answers,{rule_key:rule.rule_key,rule_id:rule.rule_id,rule_revision:rule.revision});
  return finishStandardSelection(it,rule.quantity_unit);
 }
 if(c.pilot_selectable){
  carryStandardInputs(it,previous,null,c);
  it.answers.pilot_standard=c.pilot;
  if(c.pilot==='scaffold'){
   it.scaffold_kind='system';it.answers.method=c.code==='2-7-3'?'lifting':'manual';
  }
  return finishStandardSelection(it,c.pilot==='scaffold'?'㎡':'m');
 }
 it.review_standard={code:c.code,page:c.page,title:c.title,document_hash:draft.document_hash||info.source.sha256};
 delete it.standard_released;delete it.released_rule;
 it.standard_selection=standardSelection(it);
 if(wizardVisible())wizStage('standard');else render();
 note('원문을 검토 대상으로 남겼습니다. 이 상태에서는 공량을 계산할 수 없습니다.','hold');
 return analyzeCurrent(selected,{reuse:true});
}
async function runVerify(body,label){
 const target=M.designTarget?.inline?M.designTarget:null;
 if(target)target.verifying=body;
 note('원문 대조 중…','pending');const result=await api('rule-verify',body);
 if(target&&(!inlineReviewActive(target)||target.verifying!==body))return;
 if(target?.prerequisite&&result.same_as_latest)return continueRemovalReview(target);
 if(M.designTarget?.started&&result.same_as_latest&&!result.latest.stale_base&&!result.latest.stale_excerpt){await applyCatalogDesign(result.latest);return;}
 M.review={body,label,result,checks:new Set(),checked:new Set(),...(result.ok?reviewEvidence(result):{})};
 render();($('review')||$('content')).scrollIntoView();
 note(result.ok?'완료 · 원문과 적용 근거를 검토하세요.':'보류 · '+(authorNoteFailure(result.reason)?.message||result.reason),result.ok?'ok':'hold');
}
function continueRemovalReview(target){
 const definition=target.prerequisite;
 delete target.prerequisite;
 M.review=null;render();
 return runVerify({spec_name:definition.name},named(target.source));
}

// ---------------------------------------------------------------- wages

const rateTable=rates=>`<label class="field"><span>직종 필터 (코드·직종명·표시)</span><input data-m="rate-filter"></label>`+table(['코드','직종','일 노임(원)','일 기준시간','표시','원문 근거'],rates.map(r=>tr([esc(r.code),esc(r.name),r.krw_per_day===null?'<b>미확정(미조사)</b>':`<span class="nowrap">${esc(money(r.krw_per_day))}</span>`,esc(r.hours_per_day),esc(FLAG[r.flag]),`<small>${esc(r.evidence)}</small>`])),'rate-table');
const flagCounts=f=>`정상 ${f.normal} · 표본부족 ${f.limited_sample} · 미조사 ${f.unreported}`;
function stagePanel(){
 const s=M.wageStage;if(!s)return '';
 const d=s.dataset,counts={normal:0,limited_sample:0,unreported:0};for(const r of d.rates)counts[r.flag]++;
 let html=`<p><strong>${esc(d.title)}</strong> · ${esc(d.publisher)} · 적용일 ${esc(d.effective_date)} · ${d.rates.length}직종 (${esc(flagCounts(counts))})</p><p class="hint">출처: ${esc(d.source_url)}<br>${(d.source?.documents||[]).map(x=>`${esc(x.file)} sha256 ${esc(x.sha256)}`).join('<br>')}</p>`;
 html+=`<h3>${s.from_files?'올린 첨부 문서에서 이 PC가 검증한 항목':'파일에 적힌 검사 내역 (이번에 원문으로 다시 검증하지 않음)'}</h3>${list(d.source?.checks||[])||'<p class="muted">검사 내역 없음: 원문과 직접 대조해야 합니다.</p>'}`;
 if(s.from_files&&!d.source?.hwpx_cross_checked)html+=warn('HWPX 없이 PDF만 추출했습니다. 두 형식 대조 검사가 없습니다.');
 if(s.duplicate_of)html+=warn(`같은 적용일·같은 노임이 이미 등록돼 있습니다(버전 ${short(s.duplicate_of)}). 중복 등록하지 않습니다.`)+action('wage-detail','기존 등록 노임 보기','secondary small',`data-id="${attr(s.duplicate_of)}"`);
 html+='<h3>등록 버전과 비교</h3>'+s.comparisons.map(c=>`<div class="subpanel"><p><strong>${esc(c.old_title)}</strong> (${esc(short(c.old_version_id))}) · 적용일 ${esc(c.old_effective_date)} · ${c.old_jobs}직종 → 새 자료 ${c.new_jobs}직종 · 동일 ${c.identical} · 변경·누락 ${c.differences.length} · 추가 ${c.added_jobs}</p>${c.differences.length?table(['직종','기존','새 자료'],c.differences.slice(0,200).map(x=>tr([esc(`${x.code} ${x.old?.name||x.name}`),x.old?esc(`${money(x.old.krw_per_day)} (${FLAG[x.old.flag]})`):'—',x.new?esc(`${money(x.new.krw_per_day)} (${FLAG[x.new.flag]})`):esc(x.reason)]))):''}${c.same_effective_date?'<p class="hint">같은 적용일의 버전이 함께 있으면 설계에서 사용할 버전을 직접 선택해야 합니다.</p>':''}</div>`).join('');
 if(s.pages.length)html+=`<h3>올린 원문의 노임 표 쪽</h3><div class="btns">${s.pages.map(pg=>action('wage-page',`첨부 ${pg}쪽`,'secondary small',`data-page="${pg}"`)).join('')}</div>`;
 html+=`<h3>전체 직종</h3>${rateTable(d.rates)}`;
 if(!s.duplicate_of)html+=`<div class="subpanel" id="wage-approve"><h3>검토 후 등록</h3><div class="grid">${input('wage-reviewer','검토자 (본인 이름)',{max:100})}${input('wage-note','검토 메모 (선택)')}</div><div class="checks spaced">${box('wage-confirmed','원문 첨부 문서와 직접 대조했습니다')}</div>${action('wage-register','검토 승인·노임 버전 등록','')}<p class="hint">미조사 직종은 금액 없이 등록되며 계산에서 미확정으로 남습니다.</p></div>`;
 return `<div id="wage-stage">${panel('새 노임 자료 검토 (아직 등록 전)',html)}</div>`;
}
function wagesPage(){
 const d=M.wages;if(!d)return '<p>불러오는 중…</p>';
 const rows=d.versions.map(w=>tr([`${esc(w.effective_date)}<small class="block">${esc(short(w.version_id))}</small>`,`${esc(w.title)}<small class="block">${esc(w.publisher)} · 확인 기준일 ${esc(w.checked_as_of)} · ${esc(w.source_check)}</small>`,esc(`${w.jobs}직종 · ${flagCounts(w.flags)}`),w.review_status==='public_text_reviewed_test'?'내장 시험 기준(일부 직종)':w.reviews.length?w.reviews.map(r=>`${esc(r.reviewer)}<small class="block">${esc(reviewTime(r.reviewed_at))}</small>`).join(''):'사람 검토 표시(검토자 기록 없음)',`<div class="btns">${action('wage-detail','직종·근거 조회','secondary small',`data-id="${attr(w.version_id)}"`)}${action('wage-use',draft.wage_version_id===w.version_id?'이 설계에 적용 중':'이 설계에 적용','secondary small',`data-id="${attr(w.version_id)}"`)}</div>`]));
 const detail=M.wageDetail?`<div id="wage-detail">${panel(`직종 조회: ${M.wageDetail.dataset.title} (${short(M.wageDetail.version_id)})`,rateTable(M.wageDetail.dataset.rates))}</div>`:'';
 return `<h1>노임 자료 관리</h1><p class="intro">등록된 버전은 바꾸지 않습니다. 새 자료는 검토·비교 후 사람이 승인해야 등록되며, 이 화면은 자료를 내려받지 않습니다.</p>`
 +(M.firstWage?panel('공식 노임 준비','<ol><li>대한건설협회 발표분의 보고서 PDF를 준비하세요. 같은 발표분의 HWPX는 선택이며 교차 검증에 권장합니다.</li><li>PDF에서 읽은 적용일과 직종·단가를 확인하세요. 공사 설계일은 공사 기본정보에서 따로 입력합니다. HWPX를 함께 올리면 두 파일을 대조합니다.</li><li>원문을 직접 확인한 뒤 이름을 적어 등록하세요.</li></ol>'+((info.freshness||[]).find(f=>f.source==='wage')?.url? `<a href="${attr(info.freshness.find(f=>f.source==='wage').url)}" target="_blank" rel="noreferrer">대한건설협회 공식 게시처</a>`:'')+(info.wages.length?action('manage-close','공사설계로 이동',''):'')):'')
 +panel('등록된 노임 버전',table(['적용일','자료','직종','검토',''],rows))+detail+stagePanel()
 +panel('새 노임 자료 올리기',`<p>정상은 공표된 노임이 있는 일반 조사 직종입니다. 표본 부족은 조사현장 5개 미만으로 표시된 직종이며, 적용 여부를 별도로 확인합니다. 미조사는 해당 기간의 공표 노임이 없어 계산에서 미확정으로 남습니다.</p><div class="grid">${input('wage-pdf','임금실태조사 보고서 PDF (필수)',{type:'file',accept:'.pdf'})}${input('wage-hwpx','같은 게시물의 HWPX (선택 · 교차 검증 권장)',{type:'file',accept:'.hwpx'})}${input('wage-url','공식 게시물 주소 (선택)')}</div><div class="btns spaced">${action('wage-stage-files','공식 노임 검토 준비','')}</div><div id="wage-upload-error" role="status"></div><hr><div class="grid">${input('wage-json','또는 이 프로그램 형식의 구조화 노임 자료(.json)',{type:'file',accept:'.json'})}</div><div class="btns spaced">${action('wage-stage-json','구조화 자료 검토 준비')}</div>`);
}

// ---------------------------------------------------------------- prices and saved runs

function pricesPage(){
 const d=M.prices;if(!d)return '<p>불러오는 중…</p>';
 const sources=d.sources.length?table(['자료','유형','자료 기준일','구분','건수'],d.sources.map(s=>tr([esc(s.source_name),esc(SOURCE_TYPE[s.source_type]),esc(s.source_date),s.kind==='material'?'재료':'장비',String(s.count)]))):'<p class="muted">등록한 가격 자료가 없습니다.</p>';
 const picked=d.selections.length?table(['번호','품목','단가','자료 기준일','검토자·사유','선정 시각'],d.selections.map(s=>tr([String(s.selection_id),esc(`${s.name} ${s.spec||''}`),esc(money(s.price)),esc(s.source_date),esc(`${s.reviewer} · ${s.reason}`),`<small>${esc(s.selected_at)}</small>`]))):'<p class="muted">선정 기록이 없습니다.</p>';
 const found=M.priceSearch?`<p class="hint">전체 ${M.priceSearch.result.total}건 중 ${M.priceSearch.result.shown}건 · ${esc(M.priceSearch.result.ordering)}</p>${priceRows(M.priceSearch.result.results,false)}`:'';
 return `<h1>재료·장비 가격 자료</h1><p class="intro">가격 후보는 설계에 자동 적용되지 않습니다. 선정은 재료비·경비 단계의 해당 자재(장비)에서 검토자·사유와 함께 합니다.</p>`
 +panel('가격 후보 검색',`<div class="grid">${choice('price-kind','구분',[['material','재료'],['equipment','장비']],M.priceSearch?.kind||'material')}${input('price-query','검색어',{value:M.priceSearch?.query})}</div><div class="btns spaced">${action('price-search','검색','')}</div>${found}`)
 +panel('견적·가격 직접 입력',quoteForm()+(M.quoted?`<div class="success-note" id="quote-result">${esc(`등록: ${M.quoted.name} ${M.quoted.spec} ${money(M.quoted.price_krw)}${M.quoted.warnings.length?' · 주의: '+M.quoted.warnings.join(', '):''}`)}</div>`:'')+`<div class="btns spaced">${action('price-quote','가격 후보로 등록','')}</div>`)
 +panel('조달청 정기자재단가 CSV 가져오기',`<p class="hint">공공데이터포털에서 직접 내려받은 파일만 올리세요. 부가세·운반 조건은 미확인으로 저장됩니다.</p><div class="grid">${input('pps-file','CSV 파일',{type:'file',accept:'.csv'})}${input('pps-date','데이터셋 기준일',{type:'date'})}</div><div class="btns spaced">${action('price-import','가져오기','')}</div>`)
 +panel('보유 자료',sources)+panel('최근 선정 기록',picked);
}
function runsPage(){
 const d=M.runs;if(!d)return '<p>불러오는 중…</p>';
 return `<h1>저장 실행</h1><p class="intro">Excel을 출력할 때 저장한 계산 스냅샷입니다. 이후 규칙·노임·가격을 새로 등록해도 아래 실행의 내용은 바뀌지 않습니다.</p>`+panel('실행 목록',excelOutputMode()+(d.runs.length?table(['번호','공사명','설계기준일','직접공사비','전체 공사비','적용 규칙·노임','저장 시각',''],d.runs.map(r=>tr([String(r.run_id),esc(r.title),esc(r.design_date),esc(money(r.total)),r.full_total==null?'직접공사비만':esc(money(r.full_total)),`<small>${esc(r.rule_ids.map(x=>x.replace(/^rule:[0-9a-f]+:/,'')).join(', ')||'내장 품셈')}<br>노임 ${esc(short(r.wage_version_id)||'미확정')}</small>`,`<small>${esc(reviewTime(r.created_at))}</small>`,action('export-run','Excel 다시 출력','secondary small',`data-id="${r.run_id}"`)])),'run-table'):'<p class="muted">저장한 실행이 없습니다.</p>'));
}


// ---------------------------------------------------------------- TASK-009: AI settings and independent source check
function aiSelection(d,selection){
 const {provider,model}=selection;
 const models=d.models.map(m=>`<option value="${attr(m.id)}" ${m.id===model?'selected':''}>${esc(m.id)} · ${esc(m.verified?'실제 시험 통과':'실제 시험 전(검증 완료 아님)')}</option>`).join('');
 const modelField=provider==='gemini'?`<label class="field"><span>Gemini 모델</span><select id="ai-model">${models}</select></label>`:
  provider==='exaone'?`<p>EXAONE 모델 <strong>${esc(d.exaone_model)}</strong></p>`:'';
 const p=d.provider_details[provider];
 return modelField+(provider==='none'?'<p>로컬 검색·계산 · 외부 AI 호출 없음</p>':
  `<p>이미지 판독 ${p.image_reading?'지원':'미지원'} · 요청 제한시간 ${p.timeout_s}초 · 하루 상한 ${p.daily_limit}회 · 전체 제공자 합산 하루 상한 ${d.total_daily_limit}회 · 자동 재시도 없음</p>`);
}
function aiPage(){
 const d=M.ai;if(!d)return '<p>불러오는 중…</p>';
 const selection=M.aiSelection;
 const prov=Object.entries(d.providers).map(([k,t])=>`<option value="${attr(k)}" ${k===selection.provider?'selected':''}>${esc(t)}</option>`).join('');
 const appliedModel=d.provider==='gemini'?d.model:d.provider==='exaone'?d.exaone_model:'';
 const conn=d.connection?`<p>${esc(d.connection.ok?'연결 확인':'연결 실패')} · ${esc(d.connection.message)} · ${esc(d.connection.checked_at)}${d.connection.http_status?` · HTTP ${d.connection.http_status}`:''}${d.connection.elapsed_s!=null?` · ${d.connection.elapsed_s}초`:''}</p><small>${esc(d.connection.note)}</small>`:'<p>연결 시험 전</p>';
 const keyRow=slot=>`<div class="row"><span>${slot==='gemini'?'Gemini':'EXAONE'} 키: ${d.keys_set[slot]?'입력됨 ••••••••':'없음'}</span>${d.keys_set[slot]?action('ai-clear-key','키 지우기','secondary small',`data-slot="${slot}"`):''}</div>`;
 return `<h1>AI 설정</h1><p class="intro">키는 이 프로그램이 실행되는 동안 메모리에만 있습니다. 파일·DB·로그·Excel·브라우저 저장소에 남지 않으며, 선택한 제공자의 공식 주소로 인증 헤더에만 실려 갑니다. 제공자·모델·키를 바꾸면 이전 전송 승인은 모두 사라집니다.</p>`
  +(d.external_allowed?notice('기본 AI OFF · 동일한 설계 및 자료를 사용합니다. 기관이 허용한 공개 정보만 전송하고 요청마다 확인·승인하세요.'):warn('기관 정책에 의해 외부 AI가 차단되었습니다. 로컬 기능은 그대로 사용할 수 있습니다.'))
  +(!d.external_allowed?'<p id="ai-applied" role="status">현재 적용된 제공자 · AI 미사용</p>':
   `<fieldset><legend>선택적 AI 설정</legend>`
  +panel('제공자와 모델',`<p id="ai-applied" role="status">현재 상태 · ${d.active?'AI ON':'AI OFF'} · ${esc(d.providers[d.provider])}${appliedModel?' · '+esc(appliedModel):''}</p><label class="field"><span>선택 중인 제공자</span><select id="ai-provider">${prov}</select></label><div id="ai-provider-details">${aiSelection(d,selection)}</div>${action('ai-save','선택 적용','primary')}`)
  +panel('API 키(세션 전용)',`${keyRow('gemini')}${keyRow('exaone')}<div class="grid"><label class="field"><span>키를 넣을 제공자</span><select id="ai-key-for"><option value="gemini">Gemini</option><option value="exaone">EXAONE</option></select></label><label class="field"><span>API 키</span><input id="ai-key" type="password" autocomplete="off" spellcheck="false" maxlength="200"></label></div>${action('ai-key','키 입력','primary')}`)
  +panel('적용된 제공자의 연결 시험',d.connection_request&&d.keys_set.gemini?`${conn}<p>GET ${esc(d.connection_request.url)} · SHA-256 ${esc(d.connection_request.request_sha256)}</p>${action('ai-connect','Gemini 연결 시험(모델 조회 1회)','secondary')}`:notice(d.provider==='exaone'?'EXAONE은 화면 연결 시험을 지원하지 않습니다.':d.provider==='gemini'?'연결 시험 전 · Gemini 키를 입력하세요.':'AI 미사용 · 먼저 제공자를 선택해 적용하세요.'))+'</fieldset>');
}
const VKEYS=['일치','불일치','누락','판정 불가','추가 판독(원문 대조 필요)','라벨','원문상 해당 없음','값 미확인'];
function verifyResult(r){
 if(!r)return '';
 if(r.status!=='received')return warn(`판독 실패: ${r.result.message||r.result.error_kind} — 이 쪽은 미검증으로 남습니다.`);
 const s=r.result.summary,rows=r.result.rows.filter(x=>x.status!=='일치').concat(r.result.added);
 const keys=s['추가 판독(원문 대조 필요)']===undefined?['일치','불일치','누락','추가 수치','판정 불가']:VKEYS; // an old record keeps its own counts
 const bound=(r.result.table_binding||[]).map(t=>`표 ${t.ai_table}: ${t.code||'식별 안 됨('+t.reason+')'}`).join(' · ');
 return `<p>Python ${s.python_cells}칸 · Gemini ${s.gemini_cells}칸 · ${esc(keys.map(k=>k+' '+(s[k]??0)).join(' · '))} (원문 텍스트에 없는 수치 ${s.not_in_source_text})</p>`
  +(bound?`<p class="hint">원문 표 대응: ${esc(bound)}</p>`:'')
  +(s.not_in_source_text?warn('Gemini가 원문 텍스트에 없는 수치를 냈습니다. 이 판독은 정답으로 쓰지 않으며 어떤 값도 고치지 않습니다.'):'')
  +notice('판독 결과는 Python 추출값을 고치거나 규칙을 승인하지 않습니다. 일치해도 자동 승인하지 않습니다.')
  +(rows.length?table(['상태','행','열','Python','Gemini','비고'],rows.map(x=>tr([esc(x.status),esc((x.row||[]).join(' > ')),esc((x.col||[]).join(' > ')),esc(x.python??''),esc(x.gemini??''),esc(x.held_table?'불완전 표(신규 규칙 차단)':x.not_in_source_text?'원문 텍스트에 없는 수치':'')]))):'<p>표시할 차이가 없습니다.</p>');
}
function verifyPage(){
 const v=M.verify||{};
 let html=`<h1>PDF 독립 검증</h1><p class="intro">Python이 원문을 두 방식으로 추출해 비교하고, 필요하면 사용자가 승인한 요청으로 Gemini가 쪽 이미지를 따로 읽습니다. Gemini에는 Python 추출값이나 정답을 보내지 않습니다. 검토하지 않은 쪽은 검증 완료로 표시하지 않습니다.</p>`
  +panel(v.candidate_id?`후보 ${v.candidate_id} · 쪽 선택`:'쪽 선택',`<div class="grid">${input('verify-page','PDF 쪽 번호',{value:v.page||'',max:4})}</div>${action('verify-check','Python 점검','primary')}`);
 const c=v.check;
 if(c){
  html+=panel(`PDF ${c.page}쪽(인쇄 ${c.printed_page??'?'}) · ${c.state}`,`<p>두 추출기 비교: ${esc(c.cross_status)} ${esc(JSON.stringify(c.difference_kinds))} · 검토 대상 표 ${c.review_targets}개 · 이어지는 쪽 ${esc(c.adjacent_pages.join(', '))}</p>`
   +table(['품셈','표','상태','사유','값'],c.tables.map(t=>tr([esc(t.code),`t${t.table_no}`,esc(t.status==='complete'?(t.calculation_status==='cell_review'?'구조 판독 완료 · 단위 또는 병합 범위 미확정':'구조 추출 완료(원문 확인 전)'):'불완전 — 신규 규칙 차단'),esc(t.reasons.join('; ')),String(t.cells)])))
   +`<div class="btns">${action('source','원문 쪽 보기','secondary small',`data-page="${c.page}" data-doc="${v.candidate_id||''}"`)}${action('verify-prepare','Gemini 이미지 판독 요청 준비','secondary',`data-mode="image"`)}${action('verify-prepare','추가 확인: PDF 판독 요청 준비(별도 승인)','secondary small',`data-mode="pdf"`)}</div>`
   +(c.records.length?table(['기록','방식','모델','상태','검토',''],c.records.map(r=>tr([`#${r.verification_id} ${esc(reviewTime(r.created_at))}`,esc(r.mode),esc(r.model),esc(r.integrity_problem||r.status),esc(r.reviewer?`${r.reviewer} · ${r.decision}`:'검토 전'),r.integrity_problem?'':action('verify-open','결과 보기','secondary small',`data-id="${r.verification_id}"`)]))):''));
 }
 const p=v.prepared;
 if(p&&!p.reused)html+=panel('전송 전 확인',warn(`실제 외부 전송: Google Gemini (POST ${p.url}) · 모델 ${p.model}`)+`<p>보내는 것: ${esc(p.sent.join(', '))} (${p.media_bytes.toLocaleString()} bytes, SHA-256 ${esc(p.media_sha256)})</p><p>보내지 않는 것: ${esc(p.not_sent.join(', '))}</p><details><summary>전송 본문 ${p.body_bytes.toLocaleString()} bytes (첨부는 해시로 표시)</summary><pre class="wire-body">${esc(JSON.stringify(p.body_preview,null,2))}</pre></details><p>요청 SHA-256 ${esc(p.request_sha256)}</p>${action('verify-send','표시된 요청 1회 전송 승인','primary')}`);
 if(p&&p.reused)html+=notice(p.message);
 const r=v.result;
 if(r)html+=panel(`판독 결과 #${r.verification_id}`,(r.original?`<p>최초 기록 #${r.original.verification_id} · ${esc(r.original.compare_version)} → ${esc(r.compare_version)} · 결과 SHA-256 ${esc(r.result_sha256)}</p>`+
  table(['비교','일치','확인 필요'],[tr(['최초',esc(r.original.summary?.['일치']),esc(r.original.summary?.attention)]),tr(['재검증',esc(r.summary?.['일치']),esc(r.summary?.attention)])])+
  action('verify-open','최초 결과 보기','secondary small',`data-id="${r.original.verification_id}"`):'')+verifyResult(r)+
  (r.can_recheck?action('verify-recheck','저장 응답 재검증 (외부 호출 없음)','secondary',`data-id="${r.verification_id}"`):'')+
  (r.status==='received'&&!r.can_recheck?`<div class="grid">${input('verify-reviewer','검토자 이름')}${choice('verify-decision','검토 결정',[['source_checked','원문 대조 완료 — Python 값 확인'],['needs_fix','원문 대조 결과 추출 보완 필요'],['hold','보류']])}${input('verify-note','원문을 본 결과(차이가 있으면 필수)',{wide:true})}</div>${action('verify-review','검토 기록','primary')}`:''));
 return html;
}

// ---------------------------------------------------------------- actions

async function refreshInfo(){const fresh=await api('info');for(const k of ['wages','wage_count','rule_count','freshness','source_versions'])info[k]=fresh[k];scopeInfo();}
function plantRows(payload, checks=false){
 return warn(payload.calculation_hold)+payload.rows.map(row=>`<details><summary>구경 ${row.size_mm}mm · 연속 표 ${row.continuation_page}쪽</summary>`+
 table(['PDF 쪽','인쇄 열','원문값','원문 위치'],row.cells.map(c=>tr([
  esc(c.page),esc(c.column),esc(c.value),action('plant-cell','셀 위치','secondary small',
   `data-cell="${attr(c.id)}" data-size="${row.size_mm}" data-preview="${checks}"`)+
   `<details><summary>추출 상세 정보</summary>${esc(c.id)}</details>`
 ])))+'</details>'+
 (checks?`<label class="check"><input type="checkbox" data-plant-row="${row.size_mm}">구경 ${row.size_mm}mm의 두 표 대응을 대조했습니다</label>`:'')).join('');
}
const PLANT_STATE={current:'현재 원문·현재 후보와 같음',candidate_changed:'후보가 달라짐 · 재검토 필요',document_changed:'다른 원문에서 남긴 기록 · 재검토 필요'};
const PLANT_OPINION={agree:'일치',disagree:'불일치',hold:'보류'};
const opinionSelect=(kind,key,label)=>`<select data-plant-opinion="${kind}" data-key="${key}" aria-label="${attr(label)}"><option value="">의견 없음</option><option value="agree">일치</option><option value="disagree">불일치</option><option value="hold">보류</option></select>`;
function plantOpinionPanel(v){
 const c=v.candidate,h=v.history||{reviews:[]};
 let body=warn('이 기록은 검토 의견의 보존입니다. 계산 규칙이나 원문 근거 승인이 아니며, 786쪽 구경 식별 근거가 없는 행은 의견이 일치여도 미확인으로 남습니다.')
  +table(['785쪽 구경','연속 표 행','후보 상태','내 의견'],c.candidates.map(r=>tr([r.size_mm+'mm',r.page+'쪽 '+r.row+'행',r.status==='unconfirmed'?'구경 식별 근거 미확인':'같은 쪽 대응 후보'].map(esc).concat([opinionSelect('row',r.anchor_row,r.size_mm+'mm 행 대응 의견')]))))
  +'<details><summary>열 대응 의견</summary>'+table(['인쇄 열','공법·직종','내 의견'],c.columns.map(x=>tr([x.column,x.heading].map(esc).concat([opinionSelect('column',x.column,x.heading+' 열 대응 의견')]))))+'</details>'
  +input('plant-op-reviewer','검토자 (본인 이름)',{max:100})+input('plant-op-note','검토 의견 (확인한 점과 남은 의문)',{max:1000,wide:true})
  +box('plant-op-confirmed','두 쪽의 원문을 열어 위 후보를 대조했습니다')+action('plant-op-save','검토 의견 저장');
 body+='<h3>저장한 검토 의견</h3>'+(h.reviews.length?h.reviews.map((r,i)=>{
   const p=r.payload,n=k=>p.rows.filter(x=>x.opinion===k).length;
   return `<details${r.needs_review||i===0?' open':''}><summary>${esc(PLANT_STATE[r.state])} · ${esc(p.reviewer)} · ${esc(p.reviewed_at)}</summary>`
    +`<p>${esc(p.note)}</p><p>행 일치 ${n('agree')} · 불일치 ${n('disagree')} · 보류 ${n('hold')} · 계산 사용 없음 · 원문 SHA-256 ${esc(p.document_hash.slice(0,16))}…</p>`
    +(r.changed_rows.length?`<p>현재 후보와 위치가 달라진 구경: ${esc(r.changed_rows.join(', '))}mm</p>`:'')+'</details>';}).join(''):'<p>저장된 검토 의견이 없습니다.</p>');
 return panel('연속 표 검토 의견',body);
}
function plantPage(v=M.plant){
 const p=v.preview,s=v.input||{};
 if(v.loading)return '<p>저장된 원문 근거를 불러오는 중입니다.</p>';
 let html='<h1>13-1-1 플랜트 배관 원문 검토</h1><p>압력배관용 탄소강관 KS D3562 SCH#40의 PDF 785–786쪽. 두 쪽을 열어 병합 머리글과 786쪽 첫 대응 구경을 대조하세요.</p>'
  +action('plant-spread','785·786쪽 나란히 보기')+pageButtons([785,786]);
 html+=v.definition?`<p>설계 검토 범위 ${esc(s.first_mm)}~${esc(s.last_mm)}mm · 786쪽 첫 대응 ${esc(s.next_page_mm)}mm</p>`:
  `<div class="grid">${input('plant-first','시작 구경(mm)',{type:'number',value:s.first_mm})}${input('plant-last','끝 구경(mm)',{type:'number',value:s.last_mm})}${input('plant-next','786쪽 첫 대응 구경(mm)',{type:'number',value:s.next_page_mm})}</div>`;
 html+=action('plant-preview','원문 대응 검증');
 if(v.candidate)html+=panel('연속 표 연결 후보',notice(v.candidate.reason)
  +'<p>기준 구경 행 '+esc(v.candidate.anchor_rows)+'개 · 785쪽 '+esc(v.candidate.row_counts[0])+'행 · 786쪽 '+esc(v.candidate.row_counts[1])+'행</p>'
  +`<p class="hint">원문 SHA-256 ${esc(v.candidate.document_hash)}. 개정 원문은 신규 원문 등록·비교에서 다시 대조하세요.</p>`
  +'<details><summary>두 쪽의 열 대응</summary>'+table(['인쇄 열','공법·직종'],v.candidate.columns.map(c=>tr([c.column,c.heading].map(esc))))+'</details>'
  +'<details><summary>인쇄 행 순서 기준 대응 후보</summary>'+table(['785쪽 인쇄 구경','연속 표 인쇄 행','상태','기존 승인 규칙'],v.candidate.candidates.map(c=>
   tr([c.size_mm+'mm',c.page+'쪽 '+c.row+'행',c.status==='unconfirmed'?'구경 식별 근거 미확인':'같은 쪽 대응 후보',
    v.candidate.approved_rule?.sizes.map(Number).includes(c.size_mm)?'개정 '+v.candidate.approved_rule.revision+'에 포함':'—'].map(esc))))+'</details>');
 if(v.candidate)html+=plantOpinionPanel(v);
 if(p)html+=panel('원문 대조',plantRows(p.payload,true)+input('plant-reviewer','검토자 (본인 이름)',{max:100})+box('plant-confirmed','표의 머리글·병합 범위와 두 쪽의 행을 원문에서 대조했습니다')+action('plant-approve','확인 범위 원문 근거 등록'));
 if(v.definition&&v.reviews.some(r=>r.payload.rows[0]?.size_mm===s.first_mm&&r.payload.rows.at(-1)?.size_mm===s.last_mm&&r.payload.next_page_mm===s.next_page_mm))
  html+=action('plant-design-rule','원문 검토 후 설계','primary');
 html+=panel('저장한 원문 근거',v.reviews.map(r=>`<details><summary>${esc(`${r.reviewer} · ${reviewTime(r.reviewed_at)} · ${r.sha256}`)}</summary>${plantRows(r.payload)}</details>`).join('')||'<p>저장된 원문 근거가 없습니다.</p>');
 return html;
}
const SRC_KIND={standard:'표준품셈',errata:'정오표',wage:'노임단가',other:'기타 공식 자료'};
const SRC_STATE={candidate_ok:'정상 후보',review_required:'불일치·불완전 쪽 사용자 검토 필요',extraction_failed:'추출 실패',differences_found:'현재 원문과 차이 있음',no_difference:'차이 없음'};
const SRC_DIFF={changed:'내용 변경',removed:'삭제',added:'추가',moved:'쪽 이동'};
const IMPACT={unchanged:'영향 없음',page_shift:'쪽 이동(내용 동일)',needs_review:'재검토 필요'};
function sourceCalculation(x){
 const id=x.doc_id,attrs=`data-doc="${id}"`,p=M.sourceRule?.id===id?M.sourceRule:null;
 let body=notice('이 문서의 근거를 새로 대조한 규칙만 등록할 수 있습니다. 활성화 후 설계에서 원문을 별도로 선택합니다.')+
   `<label class="field"><span>이 원문의 품셈 규칙 JSON</span><textarea id="src-rule-${id}" rows="5">${esc(p?.spec?JSON.stringify(p.spec,null,2):'')}</textarea></label>`+
   `<div class="btns">${action('src-rule-preview','계산 규칙 근거 확인','secondary',attrs)}${action('src-tool-preview','선택 쪽의 공통 1-2-6 근거 확인','secondary',attrs)}${action('src-common-preview','공통 일반 할증(1-4) 대조','secondary',attrs+' data-kind="general"')}${action('src-common-preview','공통 재료 할증(1-3-1) 대조','secondary',attrs+' data-kind="material"')}${x.used_for_calculation?'':action('src-activate','이 원문 계산 활성화','primary',attrs)}</div>`;
 if(p?.payload){
  const entries=Object.entries(p.payload.evidence);
  body+=`<h4>${esc(p.payload.title)} · SHA-256 ${esc(p.confirm_sha256)}</h4>`+
   p.payload.pages.map(n=>action('source',`PDF ${n}쪽 열기`,'secondary small',`${attrs} data-page="${n}"`)).join('')+
   table(['대조','근거 ID','쪽','행·열·단위','값'],entries.map(([k,e])=>tr([
      `<input type="checkbox" data-src-evidence="${attr(k)}" aria-label="${attr(k)} 원문 대조">`,esc(k),String(e.pdf_page),esc([...(e.row_path||[]),...(e.col_path||[]),e.unit].filter(Boolean).join(' · ')),esc(e.text||e.value)])))+
   action('src-rule-approve','확인한 규칙 승인','primary',attrs);
 }
 if(p?.policy)body+=`<p>인력품 상한 ${esc(p.policy.rate_cap)}% · SHA-256 ${esc(p.confirm_sha256)}</p><pre>${esc(p.policy.source)}</pre>`+
  p.policy.pages.map(n=>action('source',`PDF ${n}쪽 열기`,'secondary small',`${attrs} data-page="${n}"`)).join('')+
  `<label class="check"><input id="src-tool-checked-${id}" type="checkbox">원문과 상한을 대조했습니다</label>`+action('src-tool-approve','확인한 공통 공구손료 승인','primary',attrs);
 if(p?.common)body+=`<p>${esc(p.common.kind==='general'?'공통 일반 할증(1-4)':'공통 재료 할증(1-3-1)')} · ${esc(p.common.basis)} · SHA-256 ${esc(p.confirm_sha256)}</p>`+
  table(['구역','제목','상태','2026 쪽','새 쪽'],p.common.sections.map(s=>tr([s.code,s.title,SRC_DIFF[s.status]||'동일',(s.old_pages||[]).join(', '),(s.new_pages||[]).join(', ')].map(esc))))+
  (p.common.changes?.length?table(['구분','기존 → 신규','근거'],p.common.changes.map(c=>tr([esc(c.label||c.key),esc(c.old.join(', ')+' → '+c.new.join(', ')+' '+c.unit),esc(`PDF ${c.pdf_page}쪽 · 표 ${c.table} · 행 ${c.row} · 열 ${c.column}${c.merged_row?' · 병합 칸 순번 '+c.merged_row:''}`)])))+'<label class="field"><span>대조한 개정 요율과 구간</span><textarea id="src-common-values">'+esc(JSON.stringify(p.common.values,null,2))+'</textarea></label>':'')+
  `<label class="check"><input id="src-common-checked-${id}" type="checkbox">원문의 해당 쪽, 요율, 적용 조건과 주석을 대조했습니다</label>`+action('src-common-approve','확인한 버전별 공통 할증 정책 승인','primary',attrs);
 return `<details ${p?'open':''}><summary>계산 규칙 등록 및 원문 활성화</summary>${body}</details>`;
}
function sourceDoc(x){
 const e=x.checks.extraction,c=x.checks.comparison,counts=o=>Object.entries(o).map(([k,v])=>`${k} ${v}`).join(' · ');
 const status=x.used_for_calculation?'승인 완료 · 설계에서 선택 가능':x.reviews.at(-1)?.decision==='rejected'?'반려':x.reviews.at(-1)?.decision==='approved_for_reference'?'참고 승인 완료 · 계산 적용 승인 대기':'신규 자료 검토 및 승인 대기';
 const publisher=({known_attachment_match:'알려진 공식 첨부 SHA-256 일치',attachment_match:'다운로드한 공식 첨부 SHA-256 일치',
  attachment_changed:'공식 첨부와 등록 파일의 해시가 다름',failed:'공식 첨부 확인 실패'})[x.publisher_verification?.state]||'게시처 첨부 파일 일치 미확인';
 let body=table(['항목','내용'],[['SHA-256',x.sha256],['종류·등록자 기재 발행정보',`${SRC_KIND[x.kind]} · ${x.publisher} · 발행 ${x.published_on} · 적용 ${x.effective_on} · ${x.version}`],['게시처 검증',publisher],['PDF 쪽 수',String(x.page_count)],['등록',`${x.registered_by} · ${x.registered_at}`],['계산 사용',status]].map(r=>tr(r.map(esc))));
 body+=choice(`src-base-${x.doc_id}`,'비교 기준 원문',[info.source,...(info.source_versions||[])].filter(v=>v.sha256!==x.sha256).map(v=>[v.sha256,`${v.title} · ${v.version}`]),c?.result.base_sha256||info.source.sha256);
 body+=`<div class="grid">${input(`src-first-${x.doc_id}`,'검사 시작 PDF 쪽',{type:'number',value:'1'})}${input(`src-last-${x.doc_id}`,'검사 끝 PDF 쪽',{type:'number',value:String(x.page_count)})}${input(`src-page-${x.doc_id}`,'AI 판독 요청을 준비할 PDF 쪽',{type:'number'})}</div><div class="btns spaced">${action('src-extract','Python 이중 추출 검사','secondary',`data-doc="${x.doc_id}"`)}${action('src-compare','현재 원문과 비교','secondary',`data-doc="${x.doc_id}"`)}${action('src-ai','AI 판독 요청 준비 (전송 안 함)','secondary',`data-doc="${x.doc_id}"`)}</div>`;
 if(e){const r=e.result;body+=`<h3 id="src-extract-${x.doc_id}">이중 추출: ${esc(SRC_STATE[e.status]||e.status)}</h3><p>${esc(counts(r.counts))} (PDF ${r.first}~${r.last}쪽)</p>`+(r.review_pages.length?warn('사용자 검토가 필요한 PDF 쪽: '+r.review_pages.join(', ')):'')+(r.table_pages.length?`<p class="hint">표가 있는 PDF 쪽 ${r.table_pages.length}개는 원문 독립 검증으로 대조하세요.</p>`:'');}
 if(c){const r=c.result;body+=`<h3 id="src-compare-${x.doc_id}">현재 원문과 비교: ${esc(SRC_STATE[c.status]||c.status)}</h3><p>${esc(counts(r.counts))}</p>`+table(['구분','부문·품셈','PDF 쪽 (현재 → 후보)','변경 내용'],r.differences.filter(z=>z.status!=='moved').slice(0,300).map(z=>tr([SRC_DIFF[z.status]||z.status,`${z.division||''} ${z.code} ${z.title}`,`${(z.old_pages||[]).join(',')} → ${(z.new_pages||[]).join(',')}`,[z.numbers_removed&&z.numbers_removed.length?'삭제 수치 '+z.numbers_removed.join(', '):'',z.numbers_added&&z.numbers_added.length?'추가 수치 '+z.numbers_added.join(', '):'',z.old_title?'제목 변경: '+z.old_title:''].filter(Boolean).join(' / ')].map(esc))))+`<p class="hint">쪽만 이동하고 내용이 같은 구역 ${r.counts.moved||0}개는 목록에서 생략했습니다.</p><h3>등록 규칙·검증 품셈 영향</h3>`+table(['대상','상태','사유'],r.impact.map(z=>tr([`${z.title} (${z.rule_key})`,IMPACT[z.state]||z.state,z.reasons.join(' / ')].map(esc))));}
 if(c?.result.page_changes?.length){
  const refs=c.result.page_impact||[];
  const kind={stored_reading:'저장 판독',equipment_profile:'장비 프로필',registered_rule:'등록 규칙',calculation_basis:'계산 근거',common_policy:'공통 정책',continuation_review:'연속 표 검토',unit_review:'단위 검토'};
  const state={page_content_changed:'쪽 내용 변경',table_cells_changed:'표 셀 대응 변경',page_position_changed:'요소 위치 변경',section_review:'구역 대조 필요'};
  body+='<h3>변경 쪽과 표</h3>'+table(['기존 쪽','후보 쪽','차이 표','상태'],c.result.page_changes.slice(0,300).map(p=>
   tr([esc(p.old_page),esc(p.new_page??'직접 대조 필요'),esc(p.tables.join(', ')||'—'),esc(state[p.state]||p.state)])))
   +'<h3>근거 재검토</h3>'+table(['종류','대상','원문 쪽'],refs.slice(0,300).map(x=>tr([
    esc(kind[x.kind]||x.kind),esc(x.title),esc(x.pages.join(', '))])));
 }
 if(c?.result.standalone_errata_review)body+=warn(c.result.note);
 if(M.sourceAI&&M.sourceAI.doc_id===x.doc_id){const a=M.sourceAI;body+=`<h3 id="src-ai-${x.doc_id}">AI 판독 요청 미리보기 (전송하지 않음)</h3><p>${esc(`PDF ${a.page}쪽 · 모델 ${a.model} · 요청 ${a.body_bytes} bytes · 요청 해시 ${a.request_sha256}`)}</p><p class="hint">${esc(a.not_sent)}</p>`;}
 body+=(x.reviews.length?list(x.reviews.map(r=>`${r.decision==='approved_for_reference'?'참고 자료 승인':'반려'} · ${r.reviewer} · ${reviewTime(r.reviewed_at)} · ${r.note}`)):'')+`<div class="grid">${input(`src-reviewer-${x.doc_id}`,'검토자',{max:100})}${input(`src-note-${x.doc_id}`,'검토 근거',{wide:true})}</div><div class="btns spaced">${action('src-review','참고 자료로 승인 (계산 전환 아님)','',`data-doc="${x.doc_id}" data-decision="approved_for_reference"`)}${action('src-review','반려','danger',`data-doc="${x.doc_id}" data-decision="rejected"`)}</div>`;
 body+=action('src-verify','이 후보의 독립 검증 화면','secondary',`data-doc="${x.doc_id}"`);
 if(x.kind==='standard'){
  body+=action('src-plant-compare','13-1-1 연속 표 기준본과 대조','secondary',`data-doc="${x.doc_id}"`);
  if(x.reviews.at(-1)?.decision==='approved_for_reference')body+=sourceCalculation(x);
 }
 return panel(`후보 ${x.doc_id}: ${x.title}`,body);
}
function sourcesPage(){
 const d=M.sources;if(!d)return '<p>원문 후보를 불러오는 중입니다…</p>';
 return `<h1>신규 원문 등록·검증·비교</h1><p class="intro">새 공식 PDF를 후보로 등록해 Python 이중 추출과 현재 원문 비교를 합니다. 계산 원문(${esc(short(d.calculation_source))}…), 등록 규칙과 저장 설계는 바뀌지 않습니다.</p>`
 +panel('후보 PDF 등록',`<div class="grid">${input('src-file','PDF 파일',{type:'file',accept:'.pdf'})}<label class="field"><span>문서 종류</span><select id="src-kind">${Object.entries(SRC_KIND).map(([k,v])=>`<option value="${k}">${esc(v)}</option>`).join('')}</select></label>${input('src-publisher','발행기관')}${input('src-title','문서 제목',{wide:true})}${input('src-version','버전')}${input('src-published','발행일',{type:'date'})}${input('src-effective','적용일',{type:'date'})}${input('src-by','등록자',{max:100})}</div><div class="btns spaced">${action('src-register','후보로 등록')}</div>`)
 +(d.documents.map(sourceDoc).join('')||'<p>등록된 후보가 없습니다.</p>');
}
function scopeInfo(){$('scope-info').textContent=`내장 검증 품셈 3개 · 등록 규칙 ${info.rule_count}개 · 노임 ${info.wage_count}직종 등록`;}
async function openManage(view){
 if(!page&&wizardVisible())wiz.scrollY=window.scrollY;
 if(view!=='rules'&&M.search?.loading){standardSearchSequence++;M.search=null;}
 if(view==='rules'){
  M.rules=await api('rules');
  if(!M.search)M.search={query:'',...await api('standard-search',{query:''})};
 }
 if(view==='plant')M.plant={loading:true,reviews:[]};
 if(view==='ai')M.ai=null;
 page=view;render();window.scrollTo(0,0);
 if(view==='rules')return;
 if(view==='wages')M.wages=await api('wages');
 if(view==='prices')M.prices=await api('price-overview');
 if(view==='equipment'){const p=await api('equipment-profile-list');M.equipmentProfiles=p.profiles;M.equipmentSupported=p.supported;M.equipmentDocs=(await api('source-docs')).documents;M.equipmentPreview=null;M.equipmentOrigin=null;}
 if(view==='runs')M.runs=await api('runs');
 if(view==='ai'){
  M.ai=await api('ai-settings',{});
  M.aiSelection={provider:M.ai.provider,model:M.ai.model};info.ai_active=M.ai.active;info.ai_provider=M.ai.provider;
 }
 if(view==='plant'){
  const [list,candidate,history]=await Promise.all([api('plant-table-list',{}),api('plant-table-candidate',{}),api('plant-continuation-history',{})]);
  M.plant={reviews:list.reviews,candidate,history};
 }
 if(view==='sources')M.sources=await api('source-docs',{});
 if(page===view)render();
}
async function openWizardSearch(){
 M.guidedRule=true;M.designTarget=null;M.review=null;author=null;
 const it=draft.items[selected],code=wizardSourceCode(it);
 const query=code||it.work_name,division=code?(it.scaffold_kind?'공통부문':'건축부문'):'';
 await openManage('rules');
 await searchStandards({query,division,chapter:''});
 $('std-query')?.scrollIntoView({block:'center'});
}
async function searchStandards({query,division,chapter,offset=0}){
 const sequence=++standardSearchSequence,prior=M.search;
 M.designTarget=null;M.review=null;author=null;
 M.search={query,division,chapter,divisions:prior?.divisions,chapters:division===prior?.division?prior.chapters:[],loading:true};
 render();
 try{
  const response=await api('standard-search',{query,division,chapter,offset});
  if(page!=='rules'||sequence!==standardSearchSequence)return;
  M.search={query:val('std-query'),...response};
 }catch(error){
  if(page!=='rules'||sequence!==standardSearchSequence)return;
  M.search={...M.search,loading:false,results:[]};
  note(error.message);
 }
 render();
}
async function syncCalculationSources(){
 if(!M.changed)return;
 analysis={};analysisRevision++;preview=null;draftRevision++;
 for(const it of draft.items)itemsToRestore.add(it);
 await refreshInfo();
 M.changed=false;
}
function verifyRequest(path,data){const id=M.verify?.candidate_id;return api(path,id?{...data,candidate_id:id}:data);}
async function manageAction(b){
 const act=b.dataset.action;
 if(act==='eq-preview'){const data={source_id:Number(val('eq-source')),code:val('eq-code').trim(),spec:val('eq-spec').trim(),
  coefficient_page:Number(val('eq-coeff-page')),coefficient_table:Number(val('eq-coeff-table')),operator_page:Number(val('eq-operator-page')),fuel_page:Number(val('eq-fuel-page'))};
  M.equipmentPreview={data,...await api('equipment-profile-preview',data)};render();return;}
 if(act==='eq-attachment'){
  const r=await api('equipment-profile-source-attachment',{source_id:Number(val('eq-origin')),post_id:val('eq-post-id').trim()});
  const fields=['eq-origin','eq-origin-ref','eq-origin-kind','eq-origin-pages','eq-origin-refpages','eq-origin-end','eq-post-id','eq-coefficient'];
  const prior=fields.map(id=>[id,val(id)]);
  M.equipmentProfiles=(await api('equipment-profile-list')).profiles;M.equipmentOrigin=null;M.equipmentPreview=null;render();
  for(const [id,value] of prior)$(id).value=value;
  $('eq-origin-url').value=r.url;
  note(r.state==='attachment_match'?'공식 첨부 SHA-256 일치. 적용 기간과 근거 표를 검토하세요.':
    r.state==='attachment_changed'?'공식 첨부와 등록 파일의 해시가 다릅니다. 새 첨부를 확인하세요.':'공식 첨부 다운로드 또는 확인에 실패했습니다.',r.state==='attachment_match'?'ok':'error');return;
 }
 if(act==='eq-origin-preview'){
  const pages=id=>val(id).split(',').filter(s=>s.trim()).map(Number);
  const data={source_id:Number(val('eq-origin')),reference_id:Number(val('eq-origin-ref'))||null,scope:val('eq-origin-kind'),
   official_url:val('eq-origin-url'),pages:pages('eq-origin-pages'),reference_pages:pages('eq-origin-refpages'),effective_until:val('eq-origin-end'),
   coefficient_sha256:val('eq-coefficient')};
  M.equipmentOrigin={data,...await api('equipment-profile-source-preview',data)};render();return;
 }
 if(act==='eq-origin-approve'){
  const p=M.equipmentOrigin;
  await api('equipment-profile-source-approve',{...p.data,confirm_sha256:p.confirm_sha256,confirmed:$('eq-origin-confirmed').checked,
   reviewer:val('eq-origin-reviewer'),note:val('eq-origin-note')});
  M.equipmentOrigin=null;render();note('산출표 참고 검토를 저장했습니다. 장비 프로필은 원문 대조 후 별도로 승인합니다.','ok');return;
 }
 if(act==='eq-approve'){if(!$('eq-confirmed').checked)throw new Error('원문 대조 확인이 필요합니다.');const p=M.equipmentPreview;await api('equipment-profile-approve',{...p.data,profile:p.profile,confirm_sha256:p.sha256,confirmed:true,reviewer:val('eq-reviewer'),note:val('eq-note')});await openManage('equipment');note('새 승인 개정을 추가했습니다.','ok');return;}
 if(['pick-search','choose-candidate','unchoose-candidate','pick-quote','confirm-candidate'].includes(act))return pickAction(act,b);
 const i=Number(b.dataset.index),it=draft.items[selected];
 switch(act){
  case 'manage':return openManage(b.dataset.view);
  case 'src-register':{const f=$('src-file').files[0];if(!f)throw new Error('PDF 파일을 선택하세요.');note('후보 PDF를 등록하는 중입니다…','ok');M.sources=await api('source-register',{file:await readB64(f),registered_by:val('src-by'),meta:{kind:val('src-kind'),publisher:val('src-publisher'),title:val('src-title'),version:val('src-version'),published_on:val('src-published'),effective_on:val('src-effective')}});note('후보로 등록했습니다. 계산 원문은 바뀌지 않았습니다.','ok');render();return;}
  case 'src-extract':{const id=+b.dataset.doc;note('두 추출기로 쪽을 비교하는 중입니다…','ok');await api('source-extract',{doc_id:id,first:Number(val(`src-first-${id}`)),last:Number(val(`src-last-${id}`))});M.sources=await api('source-docs',{});note('이중 추출 검사를 기록했습니다.','ok');render();return;}
  case 'src-compare':{const id=+b.dataset.doc;note('선택한 원문과 비교하는 중입니다…','ok');await api('source-compare',{doc_id:id,base_sha256:val(`src-base-${id}`)});M.sources=await api('source-docs',{});note('비교 결과를 기록했습니다. 적용된 것은 없습니다.','ok');render();return;}
  case 'src-ai':{const id=+b.dataset.doc;M.sourceAI=await api('source-ai-prepare',{doc_id:id,page:Number(val(`src-page-${id}`))});render();return;}
  case 'src-review':{const id=+b.dataset.doc;await api('source-review',{doc_id:id,decision:b.dataset.decision,reviewer:val(`src-reviewer-${id}`),note:val(`src-note-${id}`)});M.sources=await api('source-docs',{});note('검토 기록을 남겼습니다. 계산 원문은 바뀌지 않습니다.','ok');render();return;}
  case 'src-verify':{const id=+b.dataset.doc;M.verify={candidate_id:id,page:val(`src-page-${id}`)};page='verify';render();return;}
  case 'src-plant-compare':{const id=+b.dataset.doc;const r=await api('plant-edition-compare',{candidate_id:id});
   openDialog('13-1-1 연속 표 개정 대조',notice(`기준 PDF ${r.old_pages.join('·')}쪽 → 후보 PDF ${r.pages.join('·')}쪽 · 이전 의견 ${r.prior_reviews.length}건 재검토`)
    +r.pages.map(p=>action('src-plant-page',`후보 ${p}쪽`,'secondary small',`data-doc="${id}" data-page="${p}"`)).join('')
    +table(['표','머리글','값','열 위치','인쇄 줄 수(기준 → 후보)'],r.tables.map(t=>tr([t.table,t.headers_changed?'변경':'같음',t.values_changed?'변경':'같음',
     t.column_positions_changed?'변경':'같음',t.row_counts_before.join('/')+' → '+t.row_counts_after.join('/')].map(esc))))
    +r.tables.filter(t=>t.changed_cells.length).map(t=>`<details><summary>${esc(t.table)} 변경 칸</summary>`
     +table(['인쇄 행','열','기준','개정'],t.changed_cells.map(c=>tr([c.grid_row,c.column,c.before??'—',c.after??'—'].map(esc))))+'</details>').join('')
    +warn('연속 표 행 식별 근거를 검토하세요. 비교 결과의 계산 상태는 보류입니다.'));return;}
  case 'src-plant-page':return showSource(+b.dataset.page,{candidate_id:+b.dataset.doc});
  case 'src-rule-preview':{const id=+b.dataset.doc,spec=JSON.parse(val(`src-rule-${id}`));M.sourceRule={id,spec,...await api('source-rule-preview',{doc_id:id,spec})};render();return;}
  case 'src-tool-preview':{const id=+b.dataset.doc,pg=Number(val(`src-page-${id}`));M.sourceRule={id,pg,...await api('source-tool-preview',{doc_id:id,page:pg})};render();return;}
  case 'src-common-preview':{const id=+b.dataset.doc,r=await api('source-common-preview',{doc_id:id,kind:b.dataset.kind,review_changes:true});M.sourceRule={id,common:r.policy,confirm_sha256:r.confirm_sha256};render();return;}
  case 'src-activate':case 'src-rule-approve':case 'src-tool-approve':case 'src-common-approve':{
   const id=+b.dataset.doc,p=M.sourceRule,args={doc_id:id,reviewer:val(`src-reviewer-${id}`),note:val(`src-note-${id}`)};
   if(act==='src-rule-approve')Object.assign(args,{spec:p.spec,confirm_sha256:p.confirm_sha256,checked_ids:[...document.querySelectorAll('[data-src-evidence]:checked')].map(e=>e.dataset.srcEvidence)});
   if(act==='src-tool-approve'){if(!$(`src-tool-checked-${id}`).checked)throw new Error('원문을 대조한 뒤 확인란을 선택하세요.');Object.assign(args,{page:p.pg,confirm_sha256:p.confirm_sha256});}
   if(act==='src-common-approve'){if(!$(`src-common-checked-${id}`).checked)throw new Error('원문을 대조한 뒤 확인란을 선택하세요.');Object.assign(args,{kind:p.common.kind,confirm_sha256:p.confirm_sha256,review_changes:true,values:p.common.changes?.length?JSON.parse(val('src-common-values')):undefined});}
   await api(act.replace('src-','source-'),args);M.sourceRule=null;M.sources=await api('source-docs',{});await refreshInfo();note('승인 기록을 저장했습니다.','ok');render();return;
  }
  case 'plant-preview':{
   const v=M.designTarget?.plant||M.plant;
   if(!v.definition)v.input={first_mm:Number(val('plant-first')),last_mm:Number(val('plant-last')),next_page_mm:Number(val('plant-next'))};
   v.preview=await api('plant-table-preview',v.input);render();return;
  }
  case 'plant-spread':return showSources([785,786]);
  case 'plant-cell':{
   const v=M.designTarget?.plant||M.plant;
   const payloads=b.dataset.preview==='true'?[v.preview?.payload]:v.reviews.map(r=>r.payload);
   for(const p of payloads){
    const c=p?.rows.find(r=>r.size_mm===+b.dataset.size)?.cells.find(cell=>cell.id===b.dataset.cell);
    if(!c)continue;
    const exact=c.bbox?.length===4&&c.bbox.every(Number.isFinite);
    return showSources([c.page],{document_hash:p.document_hash},exact?[c.bbox]:[],
     `${b.dataset.size}mm 대응 · ${c.column} · ${exact?'인쇄값 위치':'자동 위치 확인 불가. 이 쪽의 원문을 대조하세요.'}`);
   }
   return;
  }
  case 'plant-op-save':{const v=M.plant;const pick=kind=>[...document.querySelectorAll(`[data-plant-opinion="${kind}"]`)].filter(e=>e.value).map(e=>({[kind==='row'?'anchor_row':'column']:Number(e.dataset.key),opinion:e.value}));await api('plant-continuation-review',{candidate_sha256:v.history.candidate_sha256,rows:pick('row'),columns:pick('column'),reviewer:val('plant-op-reviewer'),note:val('plant-op-note'),confirmed:$('plant-op-confirmed').checked});v.history=await api('plant-continuation-history',{});note('검토 의견을 저장했습니다. 계산에는 사용되지 않습니다.','ok');render();return;}
  case 'plant-approve':{const v=M.designTarget?.plant||M.plant;const checked_rows=[...document.querySelectorAll('[data-plant-row]:checked')].map(e=>Number(e.dataset.plantRow));await api('plant-table-approve',{...v.input,checked_rows,sha256:v.preview.sha256,confirmed:$('plant-confirmed').checked,reviewer:val('plant-reviewer')});v.preview=null;v.reviews=(await api('plant-table-list',{})).reviews;note('원문 확인 범위를 저장했습니다.','ok');render();return;}
  case 'plant-design-rule':{
   const target=M.designTarget;
   if(!inlineReviewActive(target)||!target.plant?.definition)return;
   const definition=target.plant.definition;
   delete target.plant;render();
   return runVerify({spec_name:definition.name},named(target.source));
  }
  case 'ai-save':{
   const {provider,model}=M.aiSelection,changed=provider!==M.ai.provider||(provider==='gemini'&&model!==M.ai.model);
   M.ai=await api('ai-settings',provider==='gemini'?{provider,model}:{provider});
   M.aiSelection={provider:M.ai.provider,model:M.ai.model};info.ai_active=M.ai.active;info.ai_provider=M.ai.provider;
   note(changed?'설정을 적용했습니다. 이전 전송 승인은 모두 사라졌습니다.':'이미 적용된 설정입니다.','ok');render();return;
  }
  case 'ai-key':{const el=$('ai-key'),key=el.value;el.value='';M.ai=await api('ai-settings',{key,key_for:val('ai-key-for'),provider:M.ai.provider,model:M.ai.model});M.aiSelection={provider:M.ai.provider,model:M.ai.model};info.ai_active=M.ai.active;info.ai_provider=M.ai.provider;note('키를 이 실행의 메모리에만 넣었습니다.','ok');render();return;}
  case 'ai-clear-key':M.ai=await api('ai-settings',{clear_key:b.dataset.slot,provider:M.ai.provider,model:M.ai.model});M.aiSelection={provider:M.ai.provider,model:M.ai.model};info.ai_active=M.ai.active;info.ai_provider=M.ai.provider;render();return;
  case 'ai-connect':{const p=M.ai.connection_request;note('Gemini 모델 조회 중…','ok');M.ai=await api('ai-connect',{job_id:p.job_id,confirm_sha256:p.request_sha256});note('');render();return;}
  case 'verify-check':{const pg=Number(val('verify-page'));M.verify={candidate_id:M.verify?.candidate_id,page:pg,check:await verifyRequest('verify-check',{page:pg})};note('');render();return;}
  case 'verify-prepare':{const v=M.verify;v.prepared=await verifyRequest('verify-prepare',{page:v.check.page,mode:b.dataset.mode});v.result=null;if(v.prepared.reused)v.result=await verifyRequest('verify-result',{page:v.check.page,verification_id:v.prepared.record.verification_id});render();return;}
  case 'verify-send':{const v=M.verify;note('Gemini 판독 중입니다…','ok');const r=await verifyRequest('verify-send',{job_id:v.prepared.job_id,confirm_sha256:v.prepared.request_sha256});v.prepared=null;v.result=await verifyRequest('verify-result',{page:v.check.page,verification_id:r.verification_id});v.check=await verifyRequest('verify-check',{page:v.check.page});note('');render();return;}
  case 'verify-open':{const v=M.verify;v.prepared=null;v.result=await verifyRequest('verify-result',{page:v.check.page,verification_id:+b.dataset.id});render();return;}
  case 'verify-recheck':{const v=M.verify;v.prepared=null;const args={page:v.check.page,verification_id:+b.dataset.id};const r=await verifyRequest('verify-recheck',args);v.result=await verifyRequest('verify-result',{...args,verification_id:r.verification_id});v.check=await verifyRequest('verify-check',{page:args.page});render();return;}
  case 'verify-review':{const v=M.verify;const r=await verifyRequest('verify-review',{verification_id:v.result.verification_id,reviewer:val('verify-reviewer'),decision:val('verify-decision'),note:val('verify-note')});v.check=await verifyRequest('verify-check',{page:v.check.page});v.result=await verifyRequest('verify-result',{page:v.check.page,verification_id:v.result.verification_id});note(r.note,'ok');render();return;}
  case 'review-return':
  case 'manage-close':{
   const changed=M.changed;
   await syncCalculationSources();
   page=null;
   M.guidedRule=false;M.firstWage=false;M.designTarget=null;
   if(M.search?.loading)M.search=null;
   standardSearchSequence++;
   if(changed&&step===2){try{await analyzeAll();}catch(e){note(e.message);}}
   render();
   if(wizardVisible())window.scrollTo(0,wiz.scrollY);
   if(step===1)restoreItemAnalysis();
   if(step===3&&!preview)void previewNow();
   return;
  }
  case 'catalog-design':{
   const source=M.search?.results?.find(c=>c.code===b.dataset.code&&c.page===+b.dataset.page);
   if(!source)return;
   if(M.guidedRule&&wizardVisible()&&it)return openCandidateMethods(it,source,analysis[it.id]);
   M.designTarget={source,itemId:M.guidedRule&&wizardVisible()?draft.items[selected]?.id:null,detailed:wiz.paused};M.review=null;author=null;
   render();$('catalog-design').scrollIntoView({block:'center'});return;
  }
  case 'catalog-cancel':M.designTarget=null;render();return;
  case 'catalog-method':{
   const target=M.designTarget;if(!target)return;
   const c=target.source;
   if(b.dataset.value==='source')return showSource(c.page,{document_hash:standardContext().document_hash});
   if(!draft.title.trim()||!draft.design_date||!draft.trades.length)throw new Error('먼저 공사 기본정보를 입력하세요.');
   const destination=target.itemId||val('catalog-target');
   if(draft.items.length&&!destination)throw new Error('기존 품에 적용할지 새 품으로 추가할지 선택하세요.');
   let index=draft.items.findIndex(x=>x.id===destination);
   const newWork=index<0;
   const work=newWork?newItem():draft.items[index];
   if(!work.work_name.trim())work.work_name=c.title.replace(/^\d+-\d+-\d+\s*/, '').trim();
   if(!wizardRuleMatches(work,c.code,c.division||''))throw new Error('선택한 작업과 품셈의 범위를 다시 확인하세요.');
   if(newWork){index=draft.items.length;draft.items.push(work);markDirty();}
   selected=index;wiz.itemId=null;wizStage('standard');
   const a=await analyzeCurrent(selected,{quiet:true,reuse:true});
   if(draft.items[selected]!==work||!a)return;
   openCandidateMethods(work,c,a);
   if(inlineReviewActive(M.designTarget))return manageAction({dataset:{...b.dataset,action:'design-method'}});
   return;
  }
  case 'catalog-quote':{
   const index=draft.items.findIndex(x=>x.id===M.designTarget?.itemId);if(index<0)return;
   selected=index;return beginDesignQuote(draft.items[index],M.designTarget.source);
  }
  case 'catalog-apply':{
   const target=M.designTarget,c=target?.source;
   if(!c)return;
   const destination=target.itemId||val('catalog-target');
   if(draft.items.length&&!destination)throw new Error('기존 품에 적용할지 새 품으로 추가할지 선택하세요.');
   target.itemId=destination&&destination!=='new'?destination:null;target.started=true;
   if(b.dataset.key){
    const rule=M.rules.rules.find(r=>r.latest&&r.rule_key===b.dataset.key&&c.registered_rules.includes(r.rule_key));
    if(!rule||rule.stale_base||rule.stale_excerpt)throw new Error('이 규칙의 원문 또는 기준 개정을 다시 검토하세요.');
    return applyCatalogDesign(rule);
   }
   if(b.dataset.name&&c.spec_files.includes(b.dataset.name))return runVerify({spec_name:b.dataset.name},named(c));
   if(c.pilot)return applyCatalogDesign(null);
   await authorAction({dataset:{action:'author-open',code:c.code,page:c.page}});
   $('author-panel')?.scrollIntoView({block:'start'});return;
  }
  case 'wiz-approved-select':case 'wiz-catalog-select':{
   if(!wizardVisible()||(draft.document_hash||info.source.sha256)!==M.rules.document_hash)return;
   const approved=act==='wiz-approved-select'?M.review?.registered?.rule:null;
   const c=M.search?.results.find(r=>r.code===b.dataset.code&&r.page===Number(b.dataset.page));
   if(!approved&&!c)return;
   if(!approved&&!b.dataset.key&&!b.dataset.pilot)return continueCandidate(c);
   const source=approved||c;
   if(!wizardRuleMatches(it,source.code,source.division||''))throw new Error('선택한 작업 종류·공법과 다른 품셈입니다. 설계에서 작업 종류·공법을 먼저 확인하세요.');
   await syncCalculationSources();
   const key=approved?.rule_key||b.dataset.key;
   let unit;
   if(key){
    if(!approved&&!c.registered_rules.includes(key))return;
    const a=await analyzeCurrent(selected,{quiet:true,reuse:true});
    const rule=a.rule_options.find(x=>x.rule_key===key);
    if(!rule||approved&&rule.rule_id!==approved.rule_id)throw new Error('이 설계에 적용할 승인 규칙을 찾을 수 없습니다.');
    if(phaseRuleBlocked(rule,it))throw new Error('실제 작업 구분과 맞지 않는 규칙입니다. 다른 품셈을 선택하세요.');
    if(partsRemovalRow(it)&&!rule.phases.includes('remove'))throw new Error('설치 전용 품셈입니다. 해체 규칙을 선택하세요.');
    if(partsRemovalRow(it)&&rule.rule_key===PARTS_REMOVAL_KEY){
     replacePartsInstallRule(it,rule);M.guidedRule=false;return wizStage('insulation-common');
    }
    invalidateItem(selected,true);
    Object.assign(it.answers,{rule_key:rule.rule_key,rule_id:rule.rule_id,rule_revision:rule.revision});
    unit=rule.quantity_unit;
   }else if(b.dataset.pilot){
    // The same server routing check used for suggested pilot rules runs after selection.
    invalidateItem(selected,true);it.answers.pilot_standard=c.pilot;
    if(c.pilot==='scaffold')it.scaffold_kind='system';
    unit=c.pilot==='scaffold'?'㎡':'m';
   }
   M.guidedRule=false;return finishStandardSelection(it,unit);
  }
  case 'use-candidate-rule':
  case 'use-rule':{
   const a=analysis[it.id],o=a?.rule_options?.find(x=>x.rule_key===b.dataset.key);if(!o)return;
   if(wizardVisible()&&!page&&a.removal_design?.source_code===o.code)return openRemovalMethod(it,a);
   if(phaseRuleBlocked(o,it))return openDesignMethods(it,o,{rules:[o]});
   if(wizardVisible()&&!page&&wizardRuleMatches(it,o.code,o.division||''))return openDesignMethods(it,o,{rules:[o]});
   return applyDesignCandidate(it,o,o);
  }
  case 'use-pilot':{
   const previous=it.answers;
   invalidateItem(selected,true);it.answers.pilot_standard=b.dataset.key;
   carryStandardInputs(it,previous,null,{pilot:b.dataset.key});
   if(b.dataset.key==='scaffold')it.scaffold_kind='system';
   return finishStandardSelection(it,b.dataset.key==='scaffold'?'㎡':'m');
  }
  case 'review-candidate':{
   const a=analysis[it.id],c=a?.candidates.find(x=>x.page===+b.dataset.page&&x.code===b.dataset.code);
   if(!c)return;
   if(a.scaffold_split_required)return;
   return applyDesignCandidate(it,c);
  }
  case 'wiz-review-spec':{
   const a=analysis[it.id],c=a?.candidates.find(x=>x.page===+b.dataset.page&&x.code===b.dataset.code);
   if(!wizardVisible()||page||a?.scaffold_split_required||a?.coating_split_required||
      !c?.definitions?.some(d=>d.name===b.dataset.name))return;
   return startDesignReview(it,c,{spec_name:b.dataset.name});
  }
  case 'method-open':{
   const sourceDraft=draft,stage=wiz.stage,editor=itemEdit;
   const a=await analyzeCurrent(selected,{quiet:true});
   if(draft!==sourceDraft||draft.items[selected]!==it||wiz.stage!==stage||page||itemEdit!==editor)return;
   return openCandidateMethods(it,a?.candidates.find(c=>c.code===b.dataset.code&&c.page===+b.dataset.page),a);
  }
  case 'wiz-change-method':{
   const a=analysis[it.id],r=a?.result;
   if(!r?.code||!r.division)return;
   const rule=a.rule_options.find(x=>x.rule_id===r.rule_id);
   const found=await api('standard-search',{query:r.code});
   if(draft.items[selected]!==it||analysis[it.id]!==a)return;
   const c=found.results.find(x=>x.code===r.code&&x.division.replace(/부문$/,'')===r.division.replace(/부문$/,'')&&
    (rule?x.page===rule.page:r.source_pdf_pages?.includes(x.page)));
   if(!c)throw new Error('현재 선택의 원문을 찾지 못했습니다. 품셈 직접 찾기에서 같은 판본의 제목을 확인하세요.');
   return openCandidateMethods(it,c,a);
  }
  case 'design-method-back':{
   if(!inlineReviewActive(M.designTarget))return;
   if(author?.method==='manual'&&author.editor)M.designTarget.manualAuthor=author;
   for(const key of ['plant','prerequisite','verifying'])delete M.designTarget[key];
   M.designTarget.started=false;M.review=null;author=null;render();$('design-methods')?.scrollIntoView({block:'start'});return;
  }
  case 'design-method':{
   const target=M.designTarget;
   if(!inlineReviewActive(target))return;
   const c=target.source,mode=b.dataset.value;
   if(mode==='source')return showSource(c.page,{document_hash:standardContext().document_hash});
   if(mode==='quote')return beginDesignQuote(it,c);
   if(mode==='record'){clearInlineReview();return applyDesignCandidate(it,{...c,pilot_selectable:false});}
   if(mode==='approved'){
    const rule=target.rules.find(r=>r.rule_key===b.dataset.key&&!r.stale_base&&!r.stale_excerpt);
    if(rule)return applyCatalogDesign(rule);
    return;
   }
   if(mode==='pilot'){if(target.pilot)return applyCatalogDesign(null);return;}
   if(standardContext().document_hash!==info.source.sha256)throw new Error('이 원문 판본에는 규칙 작성·검토가 연결되어 있지 않습니다.');
   if(mode==='review'||mode==='recheck'){
    const definition=target.definitions.find(d=>d.name===b.dataset.name);
    const rule=target.rules.find(r=>r.rule_key===b.dataset.key);
    if(mode==='review'&&!definition||mode==='recheck'&&!rule)return;
    target.started=true;
    if(definition?.plant_mapping){
     const v=target.plant={definition,input:definition.plant_mapping,loading:true};
     render();
     try{v.reviews=(await api('plant-table-list',{})).reviews;}
     catch(error){if(target.plant===v){delete target.plant;target.started=false;render();}throw error;}
     v.loading=false;
     if(inlineReviewActive(target)&&target.plant===v)render();
     return;
    }
    if(definition?.prerequisite){
     target.prerequisite=definition;render();
     return runVerify({spec_name:definition.prerequisite},'선행 설치 품셈');
    }
    render();
    return runVerify(definition?{spec_name:definition.name}:{recheck_rule_id:rule.rule_id},named(c));
   }
   if(!['manual','units','ai'].includes(mode))return;
   target.started=true;M.review=null;
   if(mode==='manual'&&target.manualAuthor){author=target.manualAuthor;render();return;}
   author={query:it.work_name,title:c.title,page:c.page,code:c.code,method:mode,availableRules:analysis[it.id]?.rule_options||[]};
   render();
   if(mode==='ai')return loadRecords(author);
   return authorAction({dataset:{action:mode==='manual'?'author-manual':'author-units'}});
  }
  case 'quote-switch':{
   if(!it.direct_quote||!Object.keys(it.direct_quote).some(k=>it.direct_quote[k]))return leaveDesignQuote(it,false);
   openDialog('직접견적 입력을 어떻게 할까요?',notice('다른 설계 방법을 사용하면 이 견적의 승인과 계산값은 해제됩니다.')+
    action('quote-switch-keep','입력 보관 후 설계 방법 변경','primary')+action('quote-switch-discard','입력 삭제 후 설계 방법 변경','secondary'));
   return;
  }
  case 'quote-switch-keep':case 'quote-switch-discard':return leaveDesignQuote(it,act==='quote-switch-discard');
  case 'wiz-cancel-review':clearInlineReview();render();return;
  case 'wiz-record-review':{
   const target=M.designTarget;
   if(!inlineReviewActive(target)||M.review?.result?.ok!==false)return;
   clearInlineReview();return applyDesignCandidate(it,target.source);
  }
  case 'quote-from-search':return beginDesignQuote(it);
  case 'coating-confirm':it.coating_kind=analysis[it.id]?.work_guidance?.proposed;markDirty();return analyzeCurrent(selected);
  case 'clear-rule':invalidateItem(selected,true);render();return analyzeCurrent(selected);
  case 'split-replace':{
   const remove={...clone(it),id:id(),work_name:it.work_name.replace('교체','철거'),answers:{},expense:{other_status:'unknown',review_reason:'',lines:[]},material:{status:'unknown',reason:''}};
   invalidateItem(selected,true);it.work_name=it.work_name.replace('교체','설치');it.expense={other_status:'unknown',review_reason:'',lines:it.expense.lines||[]};
   draft.items.splice(selected,0,remove);markDirty();render();note('철거 품과 설치 품으로 나눴습니다. 각 품의 물량을 확인하고 품셈을 선택하세요. 기존 자재 연결은 설치 품에 남겼습니다.','ok');return;}
  case 'price-find':{const m=draft.materials[i];if(!['name','material','spec','unit'].every(k=>String(m[k]||'').trim())){note('자재명·재질·규격·단위를 먼저 입력하세요.');return}M.pick={kind:'material',index:i,query:m.name,results:null,chosen:null,error:''};drawPick();return pickAction('pick-search',b);}
  case 'equip-find':{const target=draft.items[i];if(!equipmentSpec(target).trim()){note('장비 규격을 먼저 입력하세요(품 추가 단계의 장비 규격 질문).');return}M.pick={kind:'equipment',index:i,query:equipmentSpec(target),results:null,chosen:null,error:''};drawPick();return;}
  case 'clear-equipment':delete draft.items[i].expense.equipment;markDirty();render();return;
  case 'author-work':{
   const query=draft.items[selected].work_name;
   await openManage('rules');author=null;M.review=null;M.search={query,...await api('standard-search',{query})};render();return;
  }
  case 'author-open':case 'author-ai':case 'author-manual':case 'author-send':case 'author-verify':case 'author-draft':case 'author-step':case 'author-fix-note':
  case 'author-units':case 'author-unit-page':case 'author-unit-cell':case 'author-unit-save':case 'author-source-cell':return authorAction(b);
  case 'verify-spec':{const def=M.rules.specs.find(s=>s.name===b.dataset.name);return runVerify({spec_name:b.dataset.name},def?named(def):'등록 원문');}
  case 'guided-spec':{
   M.guidedRule=true;author=null;M.review=null;
   await openManage('rules');
   const def=M.rules.specs.find(s=>s.name===b.dataset.name);
   return runVerify({spec_name:b.dataset.name},def?named(def):'선행 설치 품셈');
  }
  case 'verify-revision':return runVerify({recheck_rule_id:b.dataset.id},'등록 규칙 재검토');
  case 'review-source':return showReviewSource(b);
  case 'review-source-back':return focusReviewField(M.review.sourceFrom);
  case 'review-prev':return nextReviewGroup(M.review,-1);
  case 'review-next':return nextReviewGroup(M.review,1);
  case 'review-group-all':{
   const v=M.review,table=b.dataset.value==='table';
   const groups=table?v.lines.map(x=>x.group):v.sections.flatMap(s=>s.groups);
   if(!confirm(table?'공량표 전체와 연결된 표 수치를 원문과 직접 대조했습니까?':'주석, 비용 표와 별도 근거를 모두 원문과 직접 대조했습니까?'))return;
   for(const group of groups)if(group.index!==null){v.checks.add(group.index);const box=$('review-mark-'+group.index);if(box)box.checked=true;}
   updateReviewChecks(v);return;
  }
  case 'approve-rule':{
   const v=M.review,status=$('approve-status'),reviewer=val('approve-reviewer'),confirmed=$('approve-confirmed').checked;
   const target=M.designTarget;
   const fail=(message,field)=>{status.className='warn-text';status.textContent=message;note(message);focusReviewField(field);};
   if(v.checks.size!==v.groups.length){
    fail('미확인 묶음이 있습니다. 이동한 행의 원문을 대조하고 확인하세요.');
    nextReviewGroup(v);return;
   }
   if(!reviewer){fail('검토자 이름을 입력하세요.',$('approve-reviewer'));return;}
   if(!confirmed){fail('원문 PDF와 직접 대조한 뒤 최종 확인란을 선택하세요.',$('approve-confirmed'));return;}
   status.className='';status.textContent='서버에서 원문과 개별 근거를 다시 확인하는 중…';
   const controls=[...$('review').querySelectorAll('[data-m="evidence"], #approve-confirmed, #approve-reviewer, #approve-note')];
   for(const el of controls)el.disabled=true;
   let registered;
   try{
    registered=await api('rule-approve',{...v.body,reviewer,note:val('approve-note'),source_confirmed:confirmed,checked_ids:[...v.checked],confirm_sha256:v.result.sha256});
   }catch(e){fail('등록 실패 · '+e.message);return;}
   finally{for(const el of controls)el.disabled=false;}
   M.ruleReviewer=reviewer;M.changed=true;
   if(target?.inline&&!inlineReviewActive(target)){
    note('규칙을 등록했습니다. 현재 품에서 적용할 규칙을 선택하세요.','ok');return;
   }
   if(target?.prerequisite&&M.review===v)return continueRemovalReview(target);
   if(target?.inline&&M.review!==v)return;
   M.review={body:v.body,registered};
   if(M.designTarget?.started&&registered.rule.code===M.designTarget.source.code&&registered.rule.page===M.designTarget.source.page){
    await applyCatalogDesign(registered.rule);note('규칙을 등록했습니다. 이 품의 설계를 이어가세요.','ok');return;
   }
   try{M.rules=await api('rules');}catch(e){
    render();note('규칙을 등록했습니다. 목록을 다시 보려면 품셈 규칙 검토 메뉴를 선택하세요.','hold');return;
   }
   info.rule_count=M.rules.rules.filter(r=>r.latest).length;scopeInfo();
   render();$('approve-result').scrollIntoView({block:'center'});
   note('완료 · 규칙을 승인하고 등록했습니다.','ok');
   return;}
  case 'std-search':{
   const query=val('std-query'),division=val('std-division');
   const chapter=division===M.search?.division?val('std-chapter'):'';
   const offset=query===M.search?.query&&division===M.search.division&&chapter===M.search.chapter?Number(b.dataset.offset)||0:0;
   return searchStandards({query,division,chapter,offset});
  }
  case 'wage-detail':M.wageDetail=await api('wage-detail',{version_id:b.dataset.id});render();document.getElementById('wage-detail').scrollIntoView();return;
  case 'wage-use':draft.wage_version_id=b.dataset.id;draft.wage_override_reason='';markDirty();M.changed=true;render();note('이 설계의 노임 버전으로 지정했습니다. 최신 적용일이 아니면 공사 기본정보에서 선택 사유를 입력해야 합니다.','ok');return;
  case 'wage-stage-files':case 'wage-stage-json':{
   let body;
   if(act==='wage-stage-json'){const f=$('wage-json').files[0];if(!f)throw new Error('구조화 노임 자료 파일을 선택하세요.');body={dataset_text:await f.text()};}
   else{const pdf=$('wage-pdf').files[0],hwpx=$('wage-hwpx').files[0];if(!pdf)throw new Error('노임 PDF 파일을 선택하세요.');body={pdf_b64:await readB64(pdf),pdf_name:pdf.name,source_url:val('wage-url')};if(hwpx){body.hwpx_b64=await readB64(hwpx);body.hwpx_name=hwpx.name;}}
   note('원문을 추출·검사하는 중입니다…','ok');
   try{M.wageStage=await api('wage-stage',body);}catch(error){
    if(act!=='wage-stage-files')throw error;
    M.wageStage=null;$('wage-stage')?.remove();
    $('wage-upload-error').innerHTML=warn(error.message+' 같은 공고의 원본 PDF와 HWPX인지 확인한 뒤 다시 선택하세요.');
    note('노임 자료의 적용일 또는 원문 대조를 확인하세요.','hold');return;
   }
   note('');render();document.getElementById('wage-stage').scrollIntoView();return;}
  case 'wage-page':{const {blob}=await api('wage-page',{stage_id:M.wageStage.stage_id,page:+b.dataset.page},'blob');releaseSources();sourceBlobs=[URL.createObjectURL(blob)];openDialog(`올린 노임 원문 · ${b.dataset.page}쪽`,`<img src="${attr(sourceBlobs[0])}" alt="노임 원문 ${attr(b.dataset.page)}쪽">`);return;}
  case 'wage-register':{const r=await api('wage-register',{stage_id:M.wageStage.stage_id,reviewer:val('wage-reviewer'),note:val('wage-note'),confirmed:$('wage-confirmed').checked});M.wageStage=null;M.wages={versions:r.versions};M.changed=true;await refreshInfo();render();window.scrollTo(0,0);note(`노임 버전 ${short(r.version_id)}을 등록했습니다. 저장된 설계의 노임 선택은 바뀌지 않습니다.`,'ok');return;}
  case 'price-search':{const kind=val('price-kind')||'material',query=val('price-query');M.priceSearch={kind,query,result:await api('price-search',{kind,query,design_date:draft.design_date})};note('');render();return;}
  case 'price-quote':{const r=await api('price-quote',{record:quoteRecord(),design_date:draft.design_date});M.quoted=r.candidate;M.prices=await api('price-overview');note('');render();return;}
  case 'price-import':{const f=$('pps-file').files[0];if(!f)throw new Error('CSV 파일을 선택하세요.');note('가격 자료를 가져오는 중입니다…','ok');const r=await api('price-import',{csv_b64:await readB64(f),file_name:f.name,dataset_date:val('pps-date')});M.prices=await api('price-overview');M.changed=true;render();note(`읽음 ${r.read}건 · 신규 ${r.new} · 기존 ${r.already_present} · 제외 ${r.skipped}`,'ok');return;}
  case 'export-run':download(await api('export-run',{run_id:+b.dataset.id,mode:$('excel-mode').value},'blob'));note('저장 당시 스냅샷으로 Excel을 다시 만들었습니다.','ok');return;
  default:return;
 }
}
document.addEventListener('change',async e=>{
 const el=e.target;
 try{
  if(page==='rules'&&['std-division','std-chapter'].includes(el.id)){
   await searchStandards({query:val('std-query'),division:val('std-division'),chapter:el.id==='std-chapter'?el.value:''});return;
  }
  if(el.id==='ai-provider'){M.aiSelection.provider=el.value;$('ai-provider-details').innerHTML=aiSelection(M.ai,M.aiSelection);}
  if(el.id==='ai-model')M.aiSelection.model=el.value;
  if(el.dataset.m==='evidence')setReviewChecks(M.review,Number(el.dataset.index),el.checked);
  if(el.dataset.m==='spec-file'&&el.files[0])await runVerify({spec_text:await el.files[0].text()},el.files[0].name);
 }catch(err){note(err.message)}
});
document.addEventListener('input',e=>{
 const el=e.target;if(el.dataset.m!=='rate-filter')return;
 const words=el.value.trim().toLowerCase().split(/\s+/);
 for(const row of el.closest('.panel').querySelectorAll('.rate-table tbody tr'))row.hidden=!words.every(w=>row.textContent.toLowerCase().includes(w));
});
