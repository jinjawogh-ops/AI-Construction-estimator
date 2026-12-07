'use strict';
let author = null;
const AI_KINDS={per_unit:'단위당 품',included_work:'포함 작업',excluded_work:'제외 작업',separate_cost:'별도 계상',labor_cost_percentage:'인력품 비율',applicability:'적용 조건',rule_conflict:'규정 충돌',multiply_daily_output:'시공량 보정',labor_surcharge:'품 할증',removal_ratio:'철거 비율',related_standard:'관련 품셈',daily_crew:'일일 작업조'};
const usageText=u=>u&&u.total_tokens!=null?`토큰 입력 ${u.prompt_tokens??'—'} · 출력 ${u.completion_tokens??'—'}(추론 ${u.reasoning_tokens??'—'}) · 합계 ${u.total_tokens}`:'토큰 기록 없음';
const cite=(ids,ev)=>[...new Set(ids||[])].map(i=>`<small class="block">${esc(i)}: ${esc(ev[i]||'원문 근거 조회 불가')}</small>`).join('');
const valueClaim=v=>[v.evidence_id,...(v.row_path??[]),...(v.col_path??[]),`${v.value} ${v.unit??''}`.trim()].join(' · ');
const FINDING_ORIGINS={ai:'AI 응답 오류',source:'원문 추출·표 구조 확인',structure:'규칙 작성 범위 확인',local:'프로그램 질문 연결 확인',supervisor:'감독자 추가 확인',validation:'근거 검증 차단'};
// What the AI returned, shown read-only next to the source text it cites (TASK-006D).
function interpretation(x,ev){
 return table(['구분','AI 응답','원문 근거'],[
  ...x.candidate_judgments.map(j=>tr([esc('후보 판정 '+j.code),esc(`${j.fit} — ${j.reason}`),cite(j.evidence_ids,ev)])),
  ...x.conditions.map(c=>tr([esc('조건 '+c.key),esc(`${c.label} [${c.options.join(' / ')}] (${c.effect})`),cite(c.evidence_ids,ev)])),
  ...x.questions.map(q=>tr([esc(`질문 ${q.id} → 조건 ${q.condition_key}`),esc(`${q.question} [${q.options.join(' / ')}]`),cite(q.evidence_ids,ev)])),
  ...x.rules.map(r=>tr([esc('규칙 '+(AI_KINDS[r.kind]||r.kind)),esc(r.description+(r.values.length?' · 값 '+r.values.map(valueClaim).join(', '):'')),cite([...r.evidence_ids,...r.values.map(v=>v.evidence_id)],ev)]))
 ])+(x.hold_reasons.length?warn('보류 사유: '+x.hold_reasons.join(' / ')):'')+(x.unknowns.length?warn('미해결: '+x.unknowns.join(' / ')):'');
}
function recordsPanel(a){
 const rs=a.records||[];if(!rs.length)return '';
 return '<div id="ai-records"><h3>AI 분석 기록 (이 품셈)</h3>'+rs.map((r,k)=>{
  let body=`<p class="ai-state"><b>${esc(r.state_label)}</b>${r.error_label?' · '+esc(r.error_label):''}${r.finish_reason?' · 종료 '+esc(r.finish_reason):''}</p><p class="hint">${esc(`${String(r.created_at).replace('T',' ').slice(0,19)} UTC · ${r.provider} ${r.model} · 프롬프트 ${r.prompt_version} · 응답 ${r.elapsed_s??'—'}초 · ${usageText(r.usage)}`)}</p>`;
  if(r.problems?.length)body+=warn('형식 문제: '+r.problems.join(', '));
  if(r.findings.length){
   const hard=r.findings.filter(f=>f.severity==='hard'),diff=r.findings.filter(f=>String(f.code).startsWith('ai_difference'));
   body+=notice(`검증 요약 · 차단 ${hard.length}건 · AI와 프로그램 판단 차이 ${diff.length}건 · 기타 검토 ${r.findings.length-hard.length-diff.length}건. ${hard.length?'차단 항목이 있는 AI 해석은 계산에 적용하지 않습니다.':'AI 해석은 감독자 원문 확인 후에만 적용됩니다.'}`);
   body+=table(['수준','검증 항목','위치','내용'],r.findings.map(f=>tr([esc(FINDING_ORIGINS[f.origin]||(f.severity==='hard'?'차단 (계산 미적용)':String(f.code).startsWith('ai_difference')?'AI 차이 기록':'검토')),esc(f.code),esc(f.item||''),esc(f.message)])),'ai-findings');
  }
  if(r.analysis)body+=`<details ${k===0?'open':''}><summary>AI 해석과 원문 (${r.usable?'근거 연결 확인 · 원문 대조 및 승인 필요':'읽기 전용 · 이 응답으로 규칙을 만들 수 없음'})</summary>${interpretation(r.analysis,r.evidence)}</details>`;
  const held=r.findings.filter(f=>f.severity==='hard');
  const holdText=held.length&&held.every(f=>f.origin&&f.origin!=='ai'&&f.origin!=='validation')
   ?'원문 구조 또는 적용 조건을 감독자가 추가 확인해야 합니다. 이 응답은 계산 보류 상태입니다.'
   :'이 분석은 계산에 적용할 수 없습니다. 위 검증 항목과 원문을 확인하세요.';
  body+=r.usable?action('author-draft','이 분석으로 규칙 정의 작성','secondary small',`data-draft="${attr(r.draft_id)}"`):notice(holdText)+action('author-manual','이 품셈을 원문으로 직접 작성 (AI 해석은 참고용)','primary small');
  return `<div class="subpanel ai-record" data-status="${attr(r.status)}">${body}</div>`;
 }).join('')+'</div>';
}
async function loadRecords(a){const r=await api('ai-records',{code:a.code,page:a.page});if(author===a){a.records=r.records;render();}}

const AUTHOR_STEPS=['표 확인','작업조건 구분','직종·장비 연결','주석 검토','최종 확인'];
const AUTHOR_LABELS=[['labor','직종'],['equipment','장비'],['condition','작업조건'],['cost','비용 기준'],['other','표 설명']];
function authorNote(e){const marker=/^\s*(?:\[주\]\s*)?([①-⑳])/.exec(e.text);return marker?'주석 '+marker[1]:e.text.includes('비고')||e.evidence_id.endsWith(':n1')&&!/^\s*\[주\]/.test(e.text)?'비고 / 첫 주석':'주석 '+e.evidence_id.split(':n').pop();}
function authorNoteFailure(message){
 const id=/^\d+-\d+-\d+:n(\d+)\b/.exec(message);
 const note=id&&author?.editor?.notes.find(e=>e.evidence_id===id[0]);
 return note?{number:id[1],message:authorNote(note)+' · '+message.slice(id[0].length).trimStart()}:null;
}
function sourceCellButton(e){
 return action('author-source-cell','셀 위치','secondary small',`data-evidence="${attr(e.evidence_id)}"`);
}
function sourceGrid(cells){
 const rows=new Map(),columns=new Map();
 for(const cell of cells){
  const labels=cell.row_path.length?cell.row_path:cell.quantity_kind==='work_output'?['일일 시공량']:[];
  const row=JSON.stringify(labels),col=JSON.stringify(cell.col_path);
  if(!rows.has(row))rows.set(row,new Map());
  if(!columns.has(col))columns.set(col,cell.col_path.join(' / ')||'공량');
  if(!rows.get(row).has(col))rows.get(row).set(col,[]);
  rows.get(row).get(col).push(cell);
 }
 const paths=[...columns.keys()].map(col=>JSON.parse(col));
 const depth=Math.max(1,...paths.map(p=>p.length));
 const headers=Array.from({length:depth},(_,i)=>{
  let html=i===0?`<th scope="col" rowspan="${depth}">원문 행</th>`:'';
  for(let j=0;j<paths.length;){
   const path=paths[j];let count=1;
   if(path.length>i+1){
    const group=JSON.stringify(path.slice(0,i+1));
    while(paths[j+count]?.length>i+1&&JSON.stringify(paths[j+count].slice(0,i+1))===group)count++;
   }
   if(i===0||path.length>i)html+=`<th scope="${count>1?'colgroup':'col'}" colspan="${count}" rowspan="${path.length<=i+1?depth-i:1}">${esc(path[i]||'수량')}</th>`;
   j+=count;
  }
  return `<tr>${html}</tr>`;
 }).join('');
 const data=[...rows].map(([row,values])=>tr([esc(JSON.parse(row).join(' / ')||'공통'),...[...columns.keys()].map(col=>
  values.get(col)?.map(e=>`${e.table_status==='complete'&&e.calculation_status==='ready'?`<strong>${esc(e.raw??e.value)}</strong> ${esc(e.unit||'')}`:`<span class="warn-text">판독 후보 ${esc(e.raw??e.value)} · 원문 대조 필요</span>`} ${sourceCellButton(e)}`).join('')||'<span class="muted">연결된 값 없음</span>')])).join('');
 return `<div class="table-wrap"><table class="source-grid"><thead>${headers}</thead><tbody>${data}</tbody></table></div>`;
}
function authorStages(a,d){
 const s=d.spec,step=a.step||0;
 const stage=(i,body)=>`<section class="subpanel" ${step===i?'':'hidden'}><h3>${AUTHOR_STEPS[i]}</h3>${body}</section>`;
 const selectedTable=a.fields['author-table']??String(s.table||'');
 const cells=d.cells.filter(e=>String(e.table_no)===selectedTable);
 const rowScope=selectedTable===String(s.table)&&s.row_scope;
 const size=s.selectors.find(x=>x.kind==='size');
 const variant=s.selectors.find(x=>x.kind==='choice');
 const paths=Object.keys(d.labels);
 const classification=kind=>paths.map((p,i)=>{
  const value=a.fields['role-'+i]??d.labels[p].kind;
  if((kind==='resource')!==['labor','equipment'].includes(value))return '';
  return tr([esc(p),esc(d.labels[p].basis),choice('role-'+i,'원문 분류',AUTHOR_LABELS,value)]);
 });
 let html=notice(`${step+1}/${AUTHOR_STEPS.length} · ${AUTHOR_STEPS[step]}`);
 html+=stage(0,choice('author-type','계산 유형',Object.entries(CALC),s.calculation_type)+choice('author-phase','작업 구분',Object.entries(PHASE),s.phase)
  +choice('author-table','표와 기준수량',d.tables.map(t=>[String(t.table_no),`표 ${t.table_no} · ${t.basis||'기준 확인 필요'} · ${t.status==='complete'?'표 추출 완료':'원문 구조 확인 필요'}`]),selectedTable)
  +(cells.length?sourceGrid(cells):notice('원문에서 사용할 표를 선택하세요.'))
  +(rowScope?warn('일부 직종 값이 확인되지 않는 규격 '+d.excluded_rows.join(' · ')+'은 별도 검토가 필요합니다. 계산 대상은 '+rowScope.join(' · ')+'입니다.')
    +box('author-row-scope','원문 PDF에서 두 범위를 대조했으며 값이 모두 있는 규격만 승인 대상으로 확인합니다.'): '')
  +list(d.problems.map(p=>p.replace(/\b\d+-\d+-\d+:n(\d+)/g,'주석 $1'))));
 html+=stage(1,table(['원문 항목','분류 근거','분류 확인'],classification('condition'))+choice('author-selector','규격 선택 기준',[['size','행의 규격(mm)'],['band','열의 높이 구간(m)']],size?'size':'')
  +input('author-variants','규칙을 바꾸는 작업조건 값 (원문 표기, 쉼표 구분)',{value:variant?.values.join(', ')})+input('author-unit','일일 시공량 단위')+input('author-install','작업조 설치 행 이름')+input('author-remove','작업조 해체 행 이름')
  +choice('author-base','철거품의 기준 설치 규칙',(a.availableRules??M.rules?.rules??[]).filter(r=>r.latest!==false&&r.calculation_type==='per_unit'&&!r.stale_base&&!r.stale_excerpt).map(r=>[r.rule_key,named(r)])));
 html+=stage(2,table(['원문 항목','연결 근거','연결 확인'],classification('resource'))+notice('장비는 원문의 공량 자원으로 연결합니다. 기종·사용량과 적용 가능한 장비 자료는 설계의 경비 단계에서 확인하세요.'));
 html+=stage(3,d.notes.map(e=>{
  const n=e.evidence_id.split(':n').pop(),own=s.conditions.filter(c=>c.notes.includes(Number(n)));
  const scope=s.notes[n]==='base_only'?'가산의 산정 기초와 대상 직종을 감독자가 확인해야 합니다. 이 정의는 가산 조건이 없는 작업을 승인 대상으로 합니다.'
   :s.notes[n]==='optional_analogy'?'원 품셈 작업을 승인할 수 있습니다. 실제 준용은 적용 범위와 산정 근거를 별도로 확인합니다.':'';
  const rows=own.map(c=>c.limit?`<div class="limit-row">${notice(`원문 범위 ${d.limits[c.key]?.required||c.limit} · 실제 값(${d.limits[c.key]?.unit||''}) 확인`)}${input('cond-'+c.key,'이 범위를 묻는 질문 문구',{value:c.label})}</div>`:input('cond-'+c.key,'적용 조건 질문 (해당/해당 아님)',{value:c.label})).join('');
  return `<div class="subpanel"><strong>${esc(authorNote(e))}</strong><p>${esc(e.text)}</p>${choice('disp-'+n,'주석 처리',Object.entries(DISP),s.notes[n])}${scope?notice(scope):''}${rows}${input('question-'+n,own.length?'추가 확인 질문 또는 처리 사유 (선택)':'적용 질문, 보정 질문 또는 참고 처리 사유')}<details><summary>ⓘ 원문 근거</summary>PDF ${e.pdf_page}쪽 · ${esc(e.evidence_id)}<p>${esc(e.text)}</p></details></div>`;
 }).join('')||'<p>추출된 주석이 없습니다. 원문 PDF를 함께 확인하세요.</p>');
 html+=stage(4,notice('작성한 내용은 원문에서 다시 검증합니다. 검증 후 모든 근거와 검토자 정보를 확인해야 등록할 수 있습니다.')
  +(d.analysis?`<details><summary>AI 해석과 원문 대조</summary>${interpretation(d.analysis,a.records.find(r=>r.draft_id===d.draft_id)?.evidence||{})}</details>`:''));
 return html+`<div class="btns spaced">${step?action('author-step','이전','secondary',`data-step="${step-1}"`):''}${step<4?action('author-step','다음','primary',`data-step="${step+1}"`):action('author-verify','작성한 정의 검증','primary')}</div>`;
}
function authorPanel(){
 if(!author)return '';
 const a=author, d=a.editor;
 let html=pageButtons([a.page]);
 if(!a.method)html+=action('author-ai','고급 · AI 규칙 초안 미리보기')+' '+action('author-manual','원문으로 직접 작성')+' '+action('author-units','표 구조·단위 검토')+(M.designTarget?.itemId?' '+action('catalog-quote','근거 있는 직접견적'):'');
 if(a.method==='ai')html+= info.ai_active?action('author-ai','AI 규칙 초안 미리보기'):
  notice('이 실행에서는 외부 AI가 꺼져 있습니다. 아래에 저장된 분석이 있으면 확인할 수 있습니다.');
 if(a.units)html+=unitReviewPanel(a.units);
 if(a.message)html+=notice(a.message);
 if(a.preview){
  const p=a.preview;
  const NAMES={gemini:'Google Gemini',exaone:'LG EXAONE'};
  const who=NAMES[p.provider.name]&&p.preview.transmission_enabled?warn('실제 외부 전송: '+NAMES[p.provider.name]+' (POST '+p.provider.url+') · 모델 '+p.provider.model+' · 제공자·모델·키를 바꾸면 이 승인은 사라집니다.'):notice(p.provider.name==='mock'?'모의 공급자: 외부로 전송하지 않습니다.':'외부 전송 꺼짐: 이 화면에서는 아무것도 전송하지 않습니다.');
  const effort=p.provider.effort??'모델 기본값(요청에 지정하지 않음)';
  html+=who+'<p>시험 후보 설정 · 추론 '+esc(effort)+' · 최대 출력 '+esc(p.provider.max_tokens)+'토큰 · 출력 형식 '+esc(p.provider.schema_mode)+' · 하루 최대 '+esc(p.daily_limit)+'회</p><details open><summary>전송 예정 UTF-8 본문</summary><pre class="wire-body">'+esc(p.wire_text)+'</pre></details><p>SHA-256 '+esc(p.preview.payload_sha256)+'</p>';
  html+=p.preview.transmission_enabled?action('author-send','표시된 본문 1회 전송 승인'):notice('외부 전송이 꺼져 있습니다.');
 }
 if(a.status)html+=notice(a.status);
 if(!d)html+=recordsPanel(a);
 if(d){
  if(M.designTarget?.itemId&&d.notes.length)html+=`<details><summary>원문 주석 ${d.notes.length}개</summary>${list(d.notes.map(n=>n.text))}</details>`;
  html+=authorStages(a,d);
 }
 return '<section id="author-panel">'+panel(named(a),html)+'</section>';
}

const UNIT_KIND={row_unit:'인쇄 단위 열',column_unit:'수량 열 머리글',output_unit:'시공량 머리글',selector:'규격 기준',
 value_percent:'수치에 인쇄된 %',table_basis:'표의 기준수량',table_unit_declaration:'수량 열이 하나인 표의 단위 표기',ratio_title:'생산량 비율 표 제목',equipment_coefficient:'장비 계수의 지수 표기',
 equipment_service_time:'장비 내용시간·가동시간'};
const REVIEW_LABEL={unit_not_printed:'수량 단위 미확인',unit_conflict:'인쇄 단위가 서로 다름',ambiguous_printed_unit:'같은 행의 단위 적용 범위 미확인',
 equipment_coefficient:'장비 계수 전용 검증 필요',equipment_service_time:'장비 내용시간 전용 검증 필요'};
function structureReason(reason){
 if(reason.includes('spans several columns'))return '값 칸이 여러 인쇄 열에 걸침';
 if(reason.includes('more value lines than labels'))return '한 인쇄 행에서 값과 라벨 수가 다름';
 if(reason.includes('numeric line(s) without cell evidence')||reason.includes('do not align'))return '값의 행·열 근거 연결 필요';
 if(reason.includes('digit coverage'))return '같은 표에 미해석 숫자 포함';
 if(reason.includes('header')||reason.includes('identifiable data row'))return '머리글·데이터 경계 확인 필요';
 return '원문 표 구조 확인 필요';
}
function unitReviewPanel(v){
 const held=v.tables.filter(t=>t.status==='incomplete');
 const rows=v.cells.filter(e=>e.calculation_status!=='ready'||e.table_status==='incomplete');
 const candidates=held.flatMap(t=>(t.digit_regions||[]).filter(r=>['unresolved_value','range_or_expression'].includes(r.category)).map(r=>
  tr([esc(t.pdf_page),esc(t.table_no),esc(r.cell?.map(n=>n+1).join(' / ')||'경계 확인 필요'),esc(r.raw),esc(r.category==='range_or_expression'?'범위·복합식':'행·열 대응 필요')])));
 let body=notice('표 구조와 수량 단위의 확인 결과를 원문 위치에 저장합니다. 계산 규칙을 사용하려면 계산 근거를 별도로 검증·승인하세요.');
 if(rows.some(e=>e.quantity_kind.startsWith('equipment_')))body+=action('manage-source-status','장비 프로필에서 내용시간·가동시간·손료계수 확인','secondary','data-view="equipment"');
 body+=list(held.map(t=>`PDF ${t.pdf_page}쪽 표 ${t.table_no} · 구조 보류 · ${[...new Set(t.reasons.map(structureReason))].join(' / ')}`));
 body+=pageButtons([...new Set(v.tables.map(t=>t.pdf_page))]);
 if(v.notes?.length)body+=`<details><summary>원문 주석·비고 ${v.notes.length}개</summary>${v.notes.map(e=>
  `<p>${esc(authorNote(e))} · ${esc(e.text)} ${action('author-source-cell','주석 위치','secondary small',`data-evidence="${attr(e.evidence_id)}"`)}</p>`).join('')}</details>`;
 body+=v.tables.filter(t=>t.status!=='text_only').map(t=>{
  const cells=v.cells.filter(e=>e.table_no===t.table_no&&e.pdf_page===t.pdf_page);
  const states={blank:'인쇄 빈 칸',dash:'인쇄 — (미계상 근거 별도 확인)',unknown:'원문 미확정'};
  const missing=(t.non_numeric_regions||[]).map(r=>`<li>${esc(`행 ${r.cell[0]+1} · 열 ${r.cell[1]+1} · ${states[r.category]||'판독 보류'}`)} ${action('author-unit-page','원문 쪽','secondary small',`data-page="${t.pdf_page}"`)}</li>`);
  const help='일당표는 작업조 인원과 하루 시공량을 표시합니다. 단위당 표의 값은 표에 인쇄된 기준 물량의 공량입니다.';
  return `<details ${v.tables.length===1?'open':''}><summary>PDF ${t.pdf_page}쪽 · 표 ${t.table_no} · ${esc(t.basis||'기준수량 원문 확인')}</summary><p class="hint">${help}</p>
   ${cells.length?sourceGrid(cells):notice('검증된 숫자 칸을 추출하지 못했습니다. 원문 표에서 확인하세요.')}${missing.length?`<ul>${missing.join('')}</ul>`:''}</details>`;
 }).join('');
 if(candidates.length)body+=table(['PDF 쪽','표','인쇄 행 / 열','원문 표기','보류 사유'],candidates);
 const merges=held.flatMap(t=>(t.held_column_scopes||[]).map(r=>tr([
  `${t.pdf_page}쪽 표 ${t.table_no}`,r.raw.join(' / '),r.columns.join(' ~ '),
  r.headers.map(h=>h.join(' / ')).join(' | ')].map(esc))));
 if(merges.length)body+=table(['위치','병합 칸의 원문값','인쇄 적용 열','머리글'],merges);
 if(rows.length)body+=table(['원문 → 정규값','수치 종류','인쇄 위치','수량 단위 후보와 출처','상태','검토'],rows.map(e=>tr([
  esc(`${e.raw} → ${e.value}`),`<span title="${attr(e.value_category.note)}">${esc(e.value_category.label)}</span>`,esc(`PDF ${e.pdf_page}쪽 표 ${e.table_no} · ${e.row_path.join(' / ')} · ${e.col_path.join(' / ')} · 인쇄 행 ${e.physical_rows.join(', ')} / 열 ${e.column_scope.join(', ')}`),
  list(e.unit_candidates.map(s=>[s.unit,UNIT_KIND[s.kind],s.raw].filter(Boolean).join(' · '))),
  esc([e.table_status==='incomplete'?'표 구조 보류':'',e.calculation_status==='scope_review'?'병합 범위 확인':'',
   REVIEW_LABEL[e.unit_source]||e.unit||'적용 범위 확인'].filter(Boolean).join(' · ')),
  sourceCellButton(e)+action('author-unit-cell','이 칸 검토','secondary small',`data-evidence="${attr(e.evidence_id)}"`)
 ])));
 if(!held.length&&!rows.length)body+=notice('이 구역에서 감지된 표에 검토 대기 값이 없습니다. 이미지 전용 및 감지되지 않은 표는 PDF에서 직접 확인하세요.');
 if(v.selected){
  const e=v.selected;
  const options=e.unit_candidates.flatMap((s,i)=>s.unit&&['row_unit','column_unit','output_unit','value_percent','table_unit_declaration','ratio_title'].includes(s.kind)
   &&!e.quantity_kind.startsWith('equipment_')?[[String(i),`${s.unit} · ${UNIT_KIND[s.kind]} · ${s.raw}`]]:[]);
  body+=panel('PDF '+e.pdf_page+'쪽 · '+e.raw,sourceCellButton(e)+`<details><summary>추출 상세 정보</summary>${esc(e.evidence_id)}</details>`+choice('unit-decision','검토 결과',[['held','보류 유지'],...(options.length?[['confirmed_unit','인쇄 단위 확인']]:[])],'held')
   +choice('unit-option','원문 단위 후보',options)+input('unit-reviewer','검토자',{max:100})+input('unit-note','확인한 적용 범위 또는 보류 사유')
   +box('unit-confirmed','원문에서 이 칸의 위치와 단위 출처를 대조했습니다')+action('author-unit-save','검토 기록 저장'));
 }
 if(v.reviews.length)body+=list(v.reviews.map(r=>`PDF ${r.cell.pdf_page}쪽 · ${r.cell.raw} · ${r.option?.unit||'보류'} · ${r.reviewer} · ${r.reviewed_at} · ${r.note}`));
 return panel('표 구조·단위 검토',body);
}

function readDefinition(d){
 const s=structuredClone(d.spec);
 s.calculation_type=val('author-type');s.phase=val('author-phase');s.table=Number(val('author-table'));
 s.roles=[];s.conditions=[];s.selectors=[];s.adjustments=[];s.info_reasons={};
 if(s.row_scope&&s.table===d.spec.table&&s.calculation_type==='per_unit'){
  if(!$('author-row-scope').checked)throw new Error('표 확인에서 공량 값이 모두 있는 규격 범위를 확인하세요.');
 }else delete s.row_scope;
 const selectedLabels=new Set(d.cells.filter(e=>e.table_no===s.table).flatMap(e=>[...e.row_path,...e.col_path]));
 Object.keys(d.labels).forEach((p,i)=>{
  if(s.calculation_type!=='removal_ratio'&&!selectedLabels.has(p))return;
  const kind=val('role-'+i);
  if(!kind&&s.calculation_type!=='removal_ratio')throw new Error(`작업조건 구분에서 '${p}' 항목을 확인하세요.`);
  if(['labor','equipment'].includes(kind)){
   const match=(kind===d.labels[p].kind&&d.labels[p].match)||p.replace(/\s/g,'');
   if(!s.roles.some(r=>r.match===match&&r.kind===kind))s.roles.push({match,kind});
  }
 });
 const selector=val('author-selector');
 if(selector)s.selectors.push({key:selector==='size'?'size_mm':'height_m',kind:selector,label:selector==='size'?'규격(mm)':'높이(m)'});
 const variants=val('author-variants').split(',').map(x=>x.trim()).filter(Boolean);
 if(variants.length)s.selectors.push({key:'variant',kind:'choice',label:'원문 구분·재질',values:variants});
 if(s.calculation_type==='daily_crew'){
  s.phase='by_row';s.phase_labels={};s.quantity={unit:val('author-unit')};
  for(const phase of ['install','remove'])if(val('author-'+phase))s.phase_labels[phase]=val('author-'+phase);
 }
 if(s.calculation_type==='removal_ratio'){delete s.table;delete s.phase;s.base_rule=val('author-base');}
 for(const e of d.notes){
  const n=e.evidence_id.split(':n').pop(), method=val('disp-'+n),label=val('question-'+n);
  if(!method)throw new Error(authorNote(e)+' 처리 방법을 선택하세요.');
  s.notes[n]=method;
  if(method==='info')s.info_reasons[n]=label;
  if(method==='removal_ratio')s.ratio_note=Number(n);
  if(method==='applicability'&&s.calculation_type!=='removal_ratio'){
   const own=d.spec.conditions.filter(c=>c.notes.includes(Number(n)));
   for(const c of own){
    const text=val('cond-'+c.key);if(!text)throw new Error(e.evidence_id+' 조건 질문 필요: '+(c.limit||c.label));
    s.conditions.push(c.limit?{key:c.key,label:text,notes:c.notes,limit:c.limit}:{...c,label:text});
   }
   if(label)s.conditions.push({key:'scope_'+n+'_q',label,notes:[Number(n)],required:'해당',options:['해당','해당 아님']});
   else if(!own.length)throw new Error(e.evidence_id+' 적용 조건 질문 필요');
  }
  if(['output_multiplier','labor_surcharge'].includes(method)){
   if(!label)throw new Error(e.evidence_id+' 보정 조건 질문 필요');
   s.adjustments.push({key:'adjust_'+n,label,note:Number(n),when:'해당',options:['해당','해당 아님']});
  }
 }
 return s;
}

async function loadEditor(a,id){
 const d=await api('rule-editor',{query:a.query,page:a.page,code:a.code,...(id?{draft_id:id}:{})});
 if(author===a){a.editor=d;a.fields={};a.step=0;a.preview=null;render();}
}
async function authorAction(b){
 const act=b.dataset.action;
 if(act==='author-open'){
  const c=M.search.results.find(r=>r.code===b.dataset.code&&r.page===Number(b.dataset.page));
  if(!c)return;
  author={query:M.search.query||c.code,title:c.title,page:c.page,code:c.code};M.review=null;return loadRecords(author);
 }
 const a=author;if(!a)return;
 if(act==='author-unit-page')return showSources([+b.dataset.page],{document_hash:a.units.doc_sha256},[],
  '자동 위치 확인 불가. 이 쪽의 해당 행과 열을 직접 확인하세요.');
 if(act==='author-source-cell'){
  const e=[...(a.units?.cells||[]),...(a.units?.notes||[]),...(a.editor?.cells||[])].find(e=>e.evidence_id===b.dataset.evidence);
  if(!e)return;
  if(e.kind==='note'){
   const hasStart=e.bbox?.length===4&&e.bbox.every(Number.isFinite);
   return showSources([e.pdf_page],{document_hash:e.document_hash},hasStart?[e.bbox]:[],
    hasStart?`${authorNote(e)} · 시작 줄 강조`:`${authorNote(e)} · 자동 위치 확인 불가. 이 쪽의 비고·주석을 직접 확인하세요.`);
  }
  const exact=e.table_status==='complete'&&e.calculation_status==='ready'&&e.bbox?.length===4&&e.bbox.every(Number.isFinite);
  const tableInfo=`표 ${e.table_no} · ${e.row_path.join(' / ')} · ${e.col_path.join(' / ')}`;
  return showSources([e.pdf_page],{document_hash:e.document_hash},exact?[e.bbox]:[],
   tableInfo+(exact?' · 원문 칸 강조':' · 자동 위치 확인 불가. 원문 표를 직접 확인하세요.'));
 }
 if(act==='author-step'){
  const next=+b.dataset.step;
  if(next===1&&a.step===0&&val('author-type')!=='removal_ratio'&&(!val('author-table')||!val('author-phase')))throw new Error('표와 작업 구분을 선택하세요.');
  a.step=next;render();$('author-panel').scrollIntoView({block:'start'});return;
 }
 if(act==='author-fix-note'){
  if(!a.editor)return;
  M.review=null;a.step=3;render();$('disp-'+b.dataset.note)?.focus();return;
 }
 if(act==='author-units'){a.units=await api('evidence-unit-view',{page:a.page,code:a.code});render();return;}
 if(act==='author-unit-cell'){a.units.selected=a.units.cells.find(e=>e.evidence_id===b.dataset.evidence);render();$('unit-reviewer')?.focus();return;}
 if(act==='author-unit-save'){
  const e=a.units.selected;
  await api('evidence-unit-review',{page:a.page,code:a.code,evidence_id:e.evidence_id,cell_sha256:e.cell_sha256,
   decision:val('unit-decision'),option:val('unit-option')===''?null:Number(val('unit-option')),
   confirmed:$('unit-confirmed').checked,reviewer:val('unit-reviewer'),note:val('unit-note')});
  a.units=await api('evidence-unit-view',{page:a.page,code:a.code});note('원문 단위 검토를 저장했습니다.','ok');render();return;
 }
 if(act==='author-draft'){M.review=null;return loadEditor(a,Number(b.dataset.draft));}
 if(act==='author-manual'){
  M.review=null;a.preview=null;a.status='';a.message='';
  if(a.editor&&!a.editor.draft_id){render();return;}
  return loadEditor(a,null);
 }
 if(act==='author-ai'){
  a.preview=null;a.status='';a.message='';render();
  const p=await api('ai/analyze',{...standardContext(),item:{work_name:a.aiQuery||a.query,answers:{}}});if(author!==a)return;
  if(p.path==='ai_preview'){
   if(p.candidates.some(c=>c.code===a.code&&c.pdf_page===a.page&&c.role==='primary'))a.preview=p;
   else a.message='선택한 품셈이 이 작업의 주 후보가 아닙니다. 검색어를 구체화하거나 원문으로 직접 작성하세요.';
  }
  else if(p.path==='ai_cached')return loadEditor(a,p.draft_id);
  else a.message=p.message||'검증된 로컬 품셈을 사용합니다. AI 호출 0회.';
  render();return;
 }
 if(act==='author-send'){
  const p=a.preview;if(!p||a.busy)return;a.busy=true;
  try{
   let r=await api('ai/send',{job_id:p.job_id,confirm_sha256:p.preview.payload_sha256});
   while(author===a&&['sending','validating'].includes(r.state)){
    a.status='분석 중 · '+r.elapsed_s+'초';render();await new Promise(ok=>setTimeout(ok,500));
    r=await api('ai/status',{job_id:r.job_id});
   }
   if(author!==a)return;
   a.preview=null;a.status=['분석 결과: '+(r.state_label||r.state),r.message||r.blocked_reason,(r.findings?.length?'검증 지적 '+r.findings.length+'건(아래 기록)':''),r.elapsed_s+'초',usageText(r.usage)].filter(Boolean).join(' · ');render();
   await loadRecords(a);
   if(r.status==='review_required')await loadEditor(a,r.draft_id);
  }finally{a.busy=false;}
  return;
 }
 if(act==='author-verify'){
  const d=a.editor,spec=readDefinition(d);
  return runVerify({spec_text:JSON.stringify(spec),...(d.draft_id?{draft_id:d.draft_id}:{})},a.title);
 }
}

function restoreAuthorFields(){
 if(!author?.fields)return;
 for(const [id,value] of Object.entries(author.fields)){
  const el=document.getElementById(id);
  if(el?.closest('#author-panel')){
   if(el.type==='checkbox')el.checked=value;
   else el.value=value;
  }
 }
}
document.addEventListener('input',event=>{
 const el=event.target;
 if(!el.id||!el.closest('#author-panel')||!author?.editor)return;
 author.fields[el.id]=el.type==='checkbox'?el.checked:el.value;
 if(M.review){
  M.review=null;
  document.getElementById('review')?.remove();
  note('정의가 변경되었습니다. 다시 검증한 뒤 승인하세요.');
 }
 if(el.id==='author-table'){delete author.fields['author-row-scope'];render();}
});
