/* Persistent settings, verified account snapshots and local asset charts. */
let editorState=null, editorMode=null, accountRows=[], watchRows=[], targetRows={},targetModes={}, controls={};
const todayShanghai=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
function field(value,type='text',step='any'){
  const input=el('input');input.type=type;input.value=value??'';input.required=true;
  if(type==='number')input.step=step;return input;
}
function choice(value,options){const s=el('select');for(const [v,label] of options){const o=el('option',label);o.value=v;s.append(o);}s.value=value;return s;}
function labelled(label,input){const div=el('label',null,'edit-field');div.append(el('span',label),input);return div;}
function smallButton(text,fn){const b=el('button',text);b.type='button';b.onclick=()=>{$('editor-confirm').checked=false;fn();};return b;}
function inputGrid(parent,values){const g=el('div',null,'edit-grid');parent.append(g);for(const [key,label,value] of values){const f=field(Number(Number(value).toFixed(8)),'number');controls[key]=f;g.append(labelled(label,f));}}
function gridTable(headers){const w=el('div',null,'table-wrap'),t=el('table'),h=el('thead'),r=el('tr');headers.forEach(x=>r.append(el('th',x)));h.append(r);t.append(h);const b=el('tbody');t.append(b);w.append(t);return {w,b};}
function rowOf(body,items){const r=el('tr');for(const item of items){const cell=el('td');cell.append(item);r.append(cell);}body.append(r);return r;}
function makePolicy(){
  const p=editorState.policy,b=$('editor-body');
  b.append(el('h3','资产及地区目标（百分比）'));
  inputGrid(b,[...Object.entries(p.asset_targets).map(([k,v])=>['asset:'+k,({equity:'股票',bonds:'债券',cash:'现金'})[k]+' %',v*100]),...Object.entries(p.regions).map(([k,v])=>['region:'+k,k+' %',v*100]),...Object.entries(p.us_split).map(([k,v])=>['us:'+k,k+'（美国内部 %）',v*100]),['bond-min','债券下限 %',p.bond_range[0]*100],['bond-max','债券上限 %',p.bond_range[1]*100],['premium-cap','跨境ETF溢价上限 %',(p.execution.legacy_excel_premium_cap??.08)*100]]);
  b.append(el('h3','行情跟踪清单'),el('p','已核实的产品自动识别资产类别；其他基金请选择所属类别，或暂时留作仅跟踪。删除跟踪不会删除历史数据，实际有持仓的基金仍会采集。','muted'));
  const t=gridTable(['代码','名称','类型','资产类别','操作']);b.append(t.w);
  const categories=[['','未分类（仅跟踪）'],...editorState.categories.filter(c=>c!=='现金类').map(c=>[c,c])];
  const matches=(record,bucket)=>{const expected=editorState.us_buckets[bucket];return record.category.value===(expected?'美国股票':bucket)&&(!expected||editorState.instruments[record.code.value]?.index===expected);};
  function refreshTargets(){
    for(const [bucket,rows] of Object.entries(targetRows))for(const rec of rows){
      const old=rec.code.value,items=watchRows.filter(r=>/^\d{6}$/.test(r.code.value)&&matches(r,bucket)).map(r=>[r.code.value,r.code.value+' '+r.name.value]);
      if(old&&!items.some(([code])=>code===old))items.push([old,old+'（类别/跟踪待核对）']);
      rec.code.replaceChildren(...[['','请选择标的'],...items].map(([v,label])=>{const o=el('option',label);o.value=v;return o;}));rec.code.value=old;
    }
  }
  function add(item={}){
    const code=field(item.code),name=field(item.name),kind=choice(item.kind||'etf',[['etf','场内ETF'],['otc','场外基金']]),category=choice(item.category||'',categories);code.pattern='[0-9]{6}';code.maxLength=6;
    const record={code,name,kind,category};const row=rowOf(t.b,[code,name,kind,category,smallButton('移除',()=>{watchRows=watchRows.filter(x=>x!==record);row.remove();refreshTargets();})]);watchRows.push(record);
    category.disabled=!!editorState.known_categories[code.value];
    function autoClassify(){const info=editorState.instruments[code.value];if(info&&info.kind!=='manual'){name.value=info.name;kind.value=info.kind;category.value=info.category||'';}category.disabled=!!editorState.known_categories[code.value];refreshTargets();}
    code.addEventListener('input',autoClassify);code.addEventListener('change',autoClassify);
    name.addEventListener('input',refreshTargets);category.addEventListener('change',refreshTargets);refreshTargets();
  }
  p.collection.codes.forEach(code=>add({code,...editorState.instruments[code]}));b.append(smallButton('新增跟踪标的',()=>add()));
  b.append(el('h3','每月操作 · 类别内目标标的'),el('p','可仅设置共享的类别总目标，或指定各标的内部比例。共享目标不设单独比例，当次预算由符合条件的候选均分；没有指定标的则暂停新增。','muted'));
  const groups=el('div',null,'target-groups');b.append(groups);
  for(const bucket of editorState.allocation_buckets){
    const card=el('section',null,'target-group'),head=el('div',null,'target-group-head'),summary=el('span',null,'target-sum'),body=el('div',null,'target-rows');targetRows[bucket]=[];
    const initial=p.target_allocations[bucket]||[],mode=choice(initial.length&&initial.every(r=>r.weight!=null)?'weighted':'shared',[['shared','共享类别总目标'],['weighted','按标的权重拆分']]);mode.setAttribute('aria-label',bucket+' 目标方式');targetModes[bucket]=mode;
    head.append(el('strong',bucket),summary);card.append(head,labelled('目标方式',mode),body);groups.append(card);
    function updateSum(){const rows=targetRows[bucket],shared=mode.value==='shared',sum=rows.reduce((a,r)=>a+Number(r.weight.value||0),0);summary.textContent=rows.length?(shared?'共用总比例':`合计 ${Number(sum.toFixed(6))}%`):'未指定';summary.classList.toggle('invalid',!shared&&rows.length>0&&Math.abs(sum-100)>1e-6);for(const r of rows){r.weight.hidden=shared;r.weight.disabled=shared;r.weight.required=!shared;r.percent.hidden=shared;r.line.classList.toggle('shared-target-row',shared);}}
    mode.addEventListener('change',()=>{if(mode.value==='weighted'&&targetRows[bucket].length===1&&!targetRows[bucket][0].weight.value)targetRows[bucket][0].weight.value=100;$('editor-confirm').checked=false;updateSum();});
    function addTarget(item={}){
      const selected=choice('',[['','请选择标的'],...(item.code?[[item.code,item.code]]:[])]);selected.value=item.code||'';selected.required=true;
      const weight=field(item.weight==null?(targetRows[bucket].length?null:100):Number((item.weight*100).toFixed(8)),'number');weight.min=0.000001;weight.max=100;weight.setAttribute('aria-label',bucket+' 类别内比例');selected.setAttribute('aria-label',bucket+' 目标标的');
      const line=el('div',null,'target-row'),percent=el('span','%'),rec={code:selected,weight,line,percent};line.append(selected,weight,percent,smallButton('移除',()=>{targetRows[bucket]=targetRows[bucket].filter(r=>r!==rec);line.remove();updateSum();}));body.append(line);targetRows[bucket].push(rec);
      weight.addEventListener('input',updateSum);refreshTargets();updateSum();
    }
    for(const item of initial)addTarget(item);
    card.append(smallButton('新增该类别标的',()=>addTarget()));updateSum();
  }
}
function makeAccount(cashOnly=false){
  const a=editorState.account,b=$('editor-body'),last=a?.as_of?.slice(0,10),day=todayShanghai();
  controls.date=field(day,'date');controls.date.max=day;if(last)controls.date.min=last;
  controls.cash=field(a?.cash_cny??0,'number');controls.cash.min=0;
  controls.flow=field(last===day?a.flow:null,'number');
  controls.date.addEventListener('change',()=>{controls.flow.value=controls.date.value===last?(a.flow??''):'';});
  const top=el('div',null,'edit-grid');top.append(labelled('快照日期',controls.date),labelled('银行/券商现金（不含货基）',controls.cash),labelled('上次快照后实际净入金 / 转出为负',controls.flow));b.append(top);
  b.append(el('p','净入金＝投资账户外部转入减转出。买卖基金和账户内转账不计入，没有外部转入或转出时填 0。同日再次保存会生成修订版本，净入金仍填写整个期间的金额。','muted'));
  if(cashOnly){
    b.append(el('p','填写到账后的现金余额。资产历史沿用上次确认的持仓估值；有买卖或货基余额变动时，请更新完整账户快照。','muted'));
    return;
  }
  b.append(el('p','份额可改，确认单价应对应所选日期。可引用最新行情作为输入，再与券商或基金账户核对。货基请填写实际余额（单价 1）。','muted'));
  const t=gridTable(['代码','名称','类别','渠道','份额/余额','确认单价','引用行情','操作']);b.append(t.w);
  function add(item={}){
    const code=field(item.code),name=field(item.name),category=choice(editorState.instruments[item.code]?.category||item.category||'',[['','请选择类别'],...editorState.categories.map(c=>[c,c])]),channel=choice(item.channel||'境内场内',editorState.channels.map(c=>[c,c])),quantity=field(item.quantity??0,'number'),price=field(item.historical_price??0,'number');code.pattern='[0-9]{6}';code.maxLength=6;quantity.min=0;price.min=0;category.required=true;
    function autoClassify(){const info=editorState.instruments[code.value];if(!info)return;name.value=info.name;if(info.category)category.value=info.category;if(info.kind==='manual')channel.value='货币基金';else if(info.kind==='otc')channel.value=['中国股票','人民币债券'].includes(info.category)?'场外基金':'场外QDII';else if(info.kind==='etf')channel.value=['中国股票','人民币债券'].includes(info.category)?'境内场内':'跨境场内';$('editor-confirm').checked=false;}
    code.addEventListener('input',autoClassify);code.addEventListener('change',autoClassify);
    const rec={code,name,category,channel,quantity,price};const hint=el('small','');const quote=smallButton('填入最新价',()=>{const m=report.sections.find(x=>x.name==='最新行情').rows.find(x=>x.code===code.value);const otc=channel.value.startsWith('场外');const value=otc?m?.nav:m?.last_price??m?.close;const time=otc?m?.nav_date:m?.price_time??m?.close_date;if(value==null){hint.textContent='无可用报价';return;}price.value=value;hint.textContent=time||'时点未知';$('editor-confirm').checked=false;});const group=el('div');group.append(quote,hint);const row=rowOf(t.b,[code,name,category,channel,quantity,price,group,smallButton('移除',()=>{accountRows=accountRows.filter(x=>x!==rec);row.remove();})]);accountRows.push(rec);
  }
  (a?.positions||[]).forEach(add);b.append(smallButton('新增持仓',()=>add()));
}
const basisLabel={auto:'自动选取行情',close:'收盘参考',intraday:'盘中参考'};
function makePlan(){
  const p=editorState.monthly_plan,b=$('editor-body'),g=el('div',null,'edit-grid');b.append(g);
  controls.basis=choice(p.basis,[['auto','自动 · 有效盘中优先'],['close',basisLabel.close],['intraday',basisLabel.intraday]]);
  g.append(labelled('行情口径',controls.basis));
  b.append(el('p','自动口径优先采用有效盘中行情，缺失或过期时采用有效的最近收盘行情。此设置持续生效。','muted'));
}
function makeQuote(initialCode){
  const b=$('editor-body'),g=el('div',null,'edit-grid');b.append(g);
  const codes=editorState.active_codes,previous=editorState.manual_quotes,planBasis=editorState.monthly_plan.basis;
  const defaultCode=codes.includes(initialCode)?initialCode:codes[0];
  controls.code=choice(defaultCode,codes.map(c=>[c,c+' '+(editorState.instruments[c]?.name||c)]));g.append(labelled('基金',controls.code));
  const body=el('div');b.append(body);
  function rebuild(){
    body.replaceChildren();
    delete controls.iopv;
    const code=controls.code.value,info=editorState.instruments[code],records=previous[code]||{};
    const otc=info?.kind==='otc',priceOnly=info?.kind==='etf'&&['中国股票','人民币债券'].includes(info.category);
    const price=priceOnly&&(records.price?.revision??0)>(records.iopv?.revision??0)?records.price:records.iopv;
    const last=otc?records.subscription:price;
    const planHint=el('p',null,'muted');
    if(!otc)body.append(planHint);
    if(last){
      const label=otc?'申购状态':basisLabel[last.basis];
      body.append(el('p',`上一条手动记录为${label} · ${last.observed_at||last.price_time} · ${last.source}`,'muted'));
    }
    const grid=el('div',null,'edit-grid');body.append(grid);
    const now=todayShanghai()+'T'+new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date());
    const weekday=new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Shanghai',weekday:'short'}).format(new Date());
    const time=now.slice(11),trading=['Mon','Tue','Wed','Thu','Fri'].includes(weekday)&&((time>='09:30'&&time<'11:30')||(time>='13:00'&&time<'15:00'));
    const initialBasis=planBasis==='auto'?(trading?'intraday':'close'):planBasis;
    controls.basis=choice(otc?'subscription':initialBasis,otc?[['subscription','场外申购状态']]:[['intraday','盘中同步行情'],['close','正式收盘行情']]);
    controls.observed=field(now,'datetime-local');controls.observed.step=60;
    controls.source=field(last?.source||'');grid.append(labelled('口径',controls.basis),labelled('行情 / 核对时间（北京时间）',controls.observed),labelled('数据来源（券商/软件）',controls.source));
    if(otc){controls.status=choice('limited',[['limited','限额申购'],['open','开放且无额度限制'],['suspended','暂停申购']]);controls.limit=field(null,'number');controls.limit.min=0;const lf=labelled('当日剩余申购额度（元）',controls.limit);grid.append(labelled('本人渠道申购状态',controls.status),lf);controls.status.onchange=()=>{controls.limit.required=controls.status.value==='limited';lf.hidden=!controls.limit.required;};}
    else{
      controls.price=field(null,'number');controls.price.min=0;
      grid.append(labelled(priceOnly?'ETF 价格':'同期ETF价格',controls.price));
      if(!priceOnly){
        controls.iopv=field(null,'number');controls.iopv.min=0;
        grid.append(labelled('同一时点 IOPV',controls.iopv));
      }
      const market=report.sections.find(section=>section.name==='最新行情').rows.find(row=>row.code===code);
      const lastClose=market?.close_date?market.close_date+'T15:00':'';
      function updateBasis(){
        const basis=controls.basis.value;
        controls.observed.value=basis==='close'?(lastClose<=now?lastClose:''):now;
        planHint.textContent=planBasis==='auto'?'计划按各标的选用有效盘中或收盘行情。':`计划使用${basisLabel[planBasis]}。${basis===planBasis?'':`当前选择${basisLabel[basis]}。`}`;
      }
      controls.basis.onchange=()=>{
        $('editor-confirm').checked=false;
        controls.price.value='';
        if(controls.iopv)controls.iopv.value='';
        updateBasis();
      };
      updateBasis();
      body.append(el('p',priceOnly?'请填写券商显示的价格及对应时间。盘中参考价有效期为 10 分钟。收盘价请填写实际交易日 15:00 的数据。':'请从同一个行情界面核对同期价格和 IOPV。盘中数据须在交易时段的 10 分钟内。收盘价和 IOPV 请填写实际交易日 15:00 的数据。','muted'));
    }
  }
  controls.code.onchange=()=>{$('editor-confirm').checked=false;rebuild();};rebuild();
}
async function openEditor(mode,{focusTargets=false,focusCash=false,code}={}){try{
  if(!serviceReady)return;
  const response=await fetch('/api/settings',{cache:'no-store'});if(!response.ok)throw Error('无法读取配置');const value=await response.json();if(!checkVersion(value))return;if(value.restart_required){serviceWarning('代码已更新，请重启后台后再编辑。');return;}
  if(mode==='cash'&&!value.account)mode='account';
  editorState=value;editorMode=mode;controls={};accountRows=[];watchRows=[];targetRows={};targetModes={};$('editor-body').replaceChildren();$('editor-error').textContent='';$('editor-confirm').checked=false;
  const accountMode=mode==='account'||mode==='cash';
  $('editor-title').textContent={policy:'修改配置与跟踪标的',account:'更新并确认账户快照',cash:'更新账户现金',plan:'行情口径',quote:'手动录入行情 / 申购额度'}[mode];$('editor-info').textContent=mode==='policy'?'股票、债券、现金合计100%；地区目标合计等于股票比例。':accountMode?'上次确认日期 '+(editorState.account?.as_of||'尚无账户记录')+'。保存后计划自动读取现金余额。':mode==='plan'?'按账户可投入现金和所选行情计算建议。':'手动录入的行情单独保存，可用于计划计算。';
  if(mode==='policy')makePolicy();else if(accountMode)makeAccount(mode==='cash');else if(mode==='plan')makePlan();else makeQuote(code);$('editor').showModal();if(focusTargets)document.querySelector('.target-groups')?.scrollIntoView({block:'start'});if(focusCash)controls.cash.focus();
}catch(e){message(e.message,true);}}
$('edit-policy').onclick=()=>openEditor('policy');$('edit-account').onclick=()=>openEditor('account');
$('edit-plan').onclick=$('plan-edit-inline').onclick=()=>openEditor('plan');$('edit-quote').onclick=$('plan-quote-inline').onclick=()=>openEditor('quote');
$('plan-account-inline').onclick=()=>openEditor('cash',{focusCash:true});
$('plan-target-inline').onclick=()=>openEditor('policy',{focusTargets:true});
$('editor-close').onclick=()=>$('editor').close();
$('editor-body').addEventListener('input',()=>$('editor-confirm').checked=false);
$('editor-form').onsubmit=async event=>{
  event.preventDefault();if(!serviceReady){$('editor-error').textContent='后台暂不可用，请重新加载后确认保存。';return;}if(!$('editor-confirm').checked)return;const b=$('editor-save');b.disabled=true;$('editor-error').textContent='';
  try{
    let data,url;const num=k=>Number(controls[k].value),pct=prefix=>Object.fromEntries(Object.keys(controls).filter(k=>k.startsWith(prefix)).map(k=>[k.slice(prefix.length),num(k)/100]));
    if(editorMode==='policy'){url='/api/settings';const allocations=Object.fromEntries(Object.entries(targetRows).map(([bucket,rows])=>[bucket,rows.map(r=>({code:r.code.value,weight:targetModes[bucket].value==='shared'?null:Number(r.weight.value)/100}))]));for(const [bucket,rows] of Object.entries(allocations))if(targetModes[bucket].value==='weighted'&&rows.length&&Math.abs(rows.reduce((sum,r)=>sum+r.weight,0)-1)>1e-8)throw Error(bucket+' 类别内比例合计必须为100%');data={revision:editorState.policy_revision,asset_targets:pct('asset:'),regions:pct('region:'),us_split:pct('us:'),bond_range:[num('bond-min')/100,num('bond-max')/100],premium_cap:num('premium-cap')/100,watchlist:watchRows.map(x=>({code:x.code.value,name:x.name.value,kind:x.kind.value,category:x.category.value})),target_allocations:allocations};}
    else if(editorMode==='account'||editorMode==='cash'){
      url='/api/account';data={revision:editorState.account_revision,as_of:controls.date.value,cash_cny:num('cash'),flow:num('flow')};
      if(editorMode==='cash')data.cash_only=true;
      else data.positions=accountRows.map(x=>Object.fromEntries(Object.entries(x).map(([k,v])=>[k,['quantity','price'].includes(k)?Number(v.value):v.value])));
    }
    else if(editorMode==='plan'){url='/api/plan';data={revision:editorState.monthly_plan.revision,basis:controls.basis.value};}
    else{
      url='/api/manual-quote';
      const code=controls.code.value,basis=controls.basis.value;
      const recordType=basis==='subscription'?'subscription':controls.iopv?'iopv':'price';
      const prior=editorState.manual_quotes[code]?.[recordType];
      data={code,basis,revision:prior?.revision??0,observed_at:controls.observed.value+(controls.observed.value.length===16?':00':'')+'+08:00',source:controls.source.value};
      if(basis==='subscription')Object.assign(data,{status:controls.status.value,limit:num('limit')});
      else{
        data.price=num('price');
        if(controls.iopv)data.iopv=num('iopv');
      }
    }
    const r=await fetch(url,{method:'PUT',headers:writeHeaders(true),body:JSON.stringify({...data,confirmed:true})});if(!r.ok)throw Error((await r.json()).detail||'保存失败');$('editor').close();if(editorMode==='plan')active='每月操作';await load();message('已确认保存到本地数据库。原记录保留，重启后继续使用。');
  }catch(e){$('editor-error').textContent=e.message;}finally{b.disabled=false;}
};
const accountHistoryDialog=$('account-history');
const undoSubmit=$('account-undo-submit');
const savedTime=new Intl.DateTimeFormat('zh-CN',{
  timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'
});
let accountUndoSelection=null;

async function openAccountHistory(){
  if(!serviceReady)return;
  try{
    const response=await fetch('/api/account/history',{cache:'no-store'});
    if(!response.ok)throw Error('无法读取账户快照记录');
    const history=await response.json();
    if(!checkVersion(history))return;
    if(history.restart_required){serviceWarning('代码已更新，请重启后台后再编辑。');return;}

    accountUndoSelection=null;
    $('account-undo-footer').hidden=true;
    $('account-history-error').textContent='';
    const table=gridTable(['快照日期','保存时间（上海）','实际净入金（元）','总资产（元）','状态','操作']);
    const activeRecords=history.records.filter(record=>!record.undone_at);
    const current=activeRecords[0];
    const activeOrder=new Map(activeRecords.map((record,index)=>[record.revision,index]));
    const effectiveDates=new Set();
    const list=$('account-history-list');
    list.replaceChildren(table.w);
    for(const record of history.records){
      const index=activeOrder.get(record.revision);
      let status='已撤销';
      let action='—';
      if(index!==undefined){
        status=index===0?'当前快照':effectiveDates.has(record.as_of)?'同日旧版':'历史快照';
        effectiveDates.add(record.as_of);
        action=el('button',index===0?'撤销':'撤销此笔及之后');
        action.type='button';
        action.onclick=()=>{
          if(undoSubmit.disabled)return;
          const restored=activeRecords[index+1]||history.baseline;
          const target=restored?`${restored.as_of}（${restored.saved_at?savedTime.format(new Date(restored.saved_at))+' 保存':'Excel 导入'}，¥ ${amount(restored.total_cny)}）`:null;
          accountUndoSelection={revision:history.revision,through_revision:record.revision};
          $('account-undo-summary').textContent=`将撤销 ${index+1} 笔快照。${target?'恢复到账户快照 '+target+'。':'账户将回到尚无快照的状态。'}`;
          $('account-history-error').textContent='';
          $('account-undo-footer').hidden=false;
          undoSubmit.focus();
        };
      }
      rowOf(table.b,[record.as_of,savedTime.format(new Date(record.saved_at)),amount(record.flow),amount(record.total_cny),status,action]);
    }
    if(history.baseline)rowOf(table.b,[history.baseline.as_of,'Excel 导入','—',amount(history.baseline.total_cny),current?'导入基准':'当前快照','—']);
    if(!history.baseline&&!history.records.length)list.replaceChildren(el('p','暂无账户快照','muted'));
    if(!accountHistoryDialog.open)accountHistoryDialog.showModal();
  }catch(error){message(error.message,true);}
}

$('account-history-open').onclick=$('account-history-inline').onclick=openAccountHistory;
$('account-history-close').onclick=()=>accountHistoryDialog.close();
accountHistoryDialog.oncancel=event=>{if(undoSubmit.disabled)event.preventDefault();};
$('account-history-form').onsubmit=async event=>{
  event.preventDefault();
  if(!accountUndoSelection||undoSubmit.disabled)return;
  const errorText=$('account-history-error');
  if(!serviceReady){errorText.textContent='请重新加载页面，再核对并撤销。';return;}
  undoSubmit.disabled=true;
  $('account-history-close').disabled=true;
  errorText.textContent='';
  try{
    const response=await fetch('/api/account/undo',{
      method:'POST',headers:writeHeaders(true),body:JSON.stringify({...accountUndoSelection,confirmed:true})
    });
    if(!response.ok)throw Error((await response.json()).detail||'撤销失败');
    accountHistoryDialog.close();
    await load();
    message('已撤销所选快照。可在账户快照记录中查看原始记录。');
  }catch(error){errorText.textContent=error.message;}
  finally{undoSubmit.disabled=false;$('account-history-close').disabled=false;}
};

function svgChart(id,rows,series,{includeZero=true}={}){
  const target=$(id);target.replaceChildren();
  const values=rows.flatMap(r=>series.map(s=>r[s.key])).filter(Number.isFinite);
  if(!values.length){target.append(el('p','暂无已确认资产历史','muted'));return;}
  if(includeZero)values.push(0);
  const low=Math.min(...values),high=Math.max(...values);
  const minimumRange=includeZero?1:Math.max(Math.abs(high)*.01,1);
  const extra=Math.max(0,minimumRange-(high-low));
  const lo=low-extra/2,hi=high+extra/2,pad=(hi-lo)*.05;
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 560 240');svg.setAttribute('role','img');svg.setAttribute('aria-label',series.map(s=>s.label).join('、'));
  const start=Date.parse(rows[0].date),end=Date.parse(rows.at(-1).date);
  const x=i=>start===end?315:75+(Date.parse(rows[i].date)-start)/(end-start)*455,y=v=>195-(v-lo+pad)/(hi-lo+2*pad)*165;
  const shape=(tag,attrs,text)=>{const n=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));if(text!=null)n.textContent=text;svg.append(n);return n;};
  for(let i=0;i<5;i++){const v=lo+(hi-lo)*i/4;shape('line',{x1:75,x2:530,y1:y(v),y2:y(v),stroke:'#dce4ed'});shape('text',{x:2,y:y(v)+4,fill:'#51617a','font-size':11},Math.max(Math.abs(lo),Math.abs(hi))>=10000?(v/10000).toFixed(2)+'万':v.toFixed(2)+'元');}
  for(const s of series){
    const points=rows.flatMap((row,i)=>Number.isFinite(row[s.key])?[{row,x:x(i),y:y(row[s.key])}]:[]);
    const d=points.map((point,i)=>`${i?'L':'M'}${point.x},${point.y}`).join(' ');
    const path=shape('path',{d,stroke:s.color,'stroke-width':2.4,fill:'none'});
    if(s.dashed)path.setAttribute('stroke-dasharray','6 4');
    const marker=s.dashed?{r:4.6,fill:'none',stroke:s.color,'stroke-width':1.4}:{r:3.5,fill:s.color};
    for(const point of points){
      const circle=shape('circle',{cx:point.x,cy:point.y,...marker});
      const title=document.createElementNS(ns,'title');
      title.textContent=`${point.row.date} · ${s.label} ¥ ${amount(point.row[s.key])}`;
      circle.append(title);
    }
  }
  const ticks=[0,Math.floor((rows.length-1)/2),rows.length-1];for(const i of new Set(ticks))shape('text',{x:x(i),y:225,'text-anchor':i===0?'start':i===rows.length-1?'end':'middle','font-size':12,fill:'#51617a'},rows[i].date);
  target.append(svg);const legend=el('div',null,'chart-legend');for(const s of series){const span=el('span',s.label,s.dashed?'dashed':'');span.style.color=s.color;legend.append(span);}target.append(legend);
}
function accountCharts(){
  const rows=report.sections.find(s=>s.name==='资产历史').rows,last=rows.at(-1);
  $('asset-panel').hidden=!['资产历史','趋势图'].includes(active);
  const box=$('profit-metrics');box.replaceChildren();
  if(last){
    const metrics=[['期末总资产',last.total],['累计投入',last.invested],['本期投资盈亏',last.period_gain],['累计投资盈亏',last.cumulative_gain]];
    for(const [label,val] of metrics){
      const card=el('div');card.append(el('small',label),el('strong','¥ '+amount(val)));box.append(card);
    }
  }
  svgChart('asset-chart',rows,[
    {key:'total',label:'期末总资产',color:'#315c91'},
    {key:'invested',label:'累计投入',color:'#6a927c',dashed:true},
  ],{includeZero:false});
  svgChart('profit-chart',rows,[{key:'cumulative_gain',label:'累计投资盈亏',color:'#315c91'}]);
  $('history-note').textContent=rows.length<2?'目前只有起始快照；确认下一期账户后即可形成趋势，不用历史行情虚构个人收益。':`${rows.length} 个确认快照 · 简化收益率使用期末净入金假设。`;
  if(last?.valuation_basis==='沿用持仓估值')$('history-note').textContent+=' 最近一次现金更新沿用上次确认的持仓估值。';
}
const allocationColors={'美国股票':'#376BA8','日本股票':'#D4A547','英国股票':'#8976B1','德国股票':'#C87855','法国股票':'#51A6A5','其他海外':'#AB916A','中国股票':'#D46077','人民币债券':'#388A65','现金类':'#91A3B8'};
function allocationDonut(id,rows,key,label){
  const container=$(id);container.replaceChildren();const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 200 200');svg.setAttribute('role','img');
  const known=rows.some(r=>r[key]!=null),total=rows.reduce((sum,r)=>sum+(r[key]||0),0),stocks=rows.filter(r=>!['人民币债券','现金类'].includes(r.category)).reduce((sum,r)=>sum+(r[key]||0),0);
  svg.setAttribute('aria-label',known?label+'：'+rows.map(r=>r.category+' '+format(r[key],'percent')).join('，'):label+'：暂无已确认账户');
  function node(tag,attrs,text){const n=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));if(text!=null)n.textContent=text;svg.append(n);return n;}
  const circle={cx:100,cy:100,r:72,fill:'none','stroke-width':29};node('circle',{...circle,stroke:'#e5ecf3'});let offset=0;
  if(known&&total>0)for(const row of rows){const share=row[key];if(!share||share<=0)continue;const length=share/total*100;const slice=node('circle',{...circle,stroke:allocationColors[row.category]||'#8491a5',pathLength:100,'stroke-dasharray':`${length} ${100-length}`,'stroke-dashoffset':-offset,transform:'rotate(-90 100 100)'});const title=document.createElementNS(ns,'title');title.textContent=row.category+' '+format(share,'percent');slice.append(title);offset+=length;}
  node('text',{x:100,y:91,'text-anchor':'middle','font-size':12,fill:'#687b90'},known?'股票占比':'账户状态');
  node('text',{x:100,y:116,'text-anchor':'middle','font-size':known?23:16,'font-weight':650,fill:'#17283f'},known?(stocks*100).toFixed(1)+'%':'未确认');
  container.append(svg);
}
function allocationCharts(){
  if(active!=='配置参数')return;
  const rows=report.allocation_overview||[];
  $('allocation-overview-note').textContent=report.baseline.imported?'当前按 '+report.baseline.date+' 确认账户统计；目标按当前配置。':'尚未确认账户，目标配置仍可查看。';
  allocationDonut('actual-allocation-chart',rows,'actual_weight','当前配置');allocationDonut('target-allocation-chart',rows,'target_weight','目标配置');
  const t=el('table',null,'allocation-legend-table'),head=el('thead'),hr=el('tr');for(const title of ['资产类别','当前','目标'])hr.append(el('th',title));head.append(hr);t.append(head);
  const b=el('tbody');for(const row of rows){const tr=el('tr'),c=el('td'),swatch=el('span',null,'allocation-swatch');swatch.style.backgroundColor=allocationColors[row.category]||'#8491a5';c.append(swatch,el('span',row.category));tr.append(c,el('td',format(row.actual_weight,'percent'),'num'),el('td',format(row.target_weight,'percent'),'num'));b.append(tr);}t.append(b);$('allocation-legend').replaceChildren(t);
}
const originalTable=table;table=function(){originalTable();if(report){accountCharts();allocationCharts();}};
chart=function(){
  const code=$('chart-code').value,key=$('chart-metric').value,rows=report.sections.find(s=>s.name==='趋势图').rows.filter(r=>r.code===code&&r[key]!=null);
  const target=$('chart');target.replaceChildren();if(!rows.length){$('chart-note').textContent='该标的暂无此指标。场外基金请查看单位净值或净值走势。';return;}
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 1000 260');svg.setAttribute('role','img');svg.setAttribute('aria-label',code+' '+$('chart-metric').selectedOptions[0].textContent);
  const vals=rows.map(r=>r[key]),low=Math.min(...vals),high=Math.max(...vals),pad=Math.max((high-low)*.05,Math.abs(high)*.001,.0001),lo=low-pad,hi=high+pad,start=Date.parse(rows[0].date),end=Date.parse(rows.at(-1).date);
  const x=r=>start===end?520:85+(Date.parse(r.date)-start)/(end-start)*875,y=v=>216-(v-lo)/(hi-lo)*185;
  const node=(tag,attrs,text)=>{const n=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));if(text!=null)n.textContent=text;svg.append(n);return n;};
  const formatVal=v=>key==='premium'?(v*100).toFixed(2)+'%':v.toFixed(key.includes('index')?1:4);
  for(let i=0;i<5;i++){const v=lo+(hi-lo)*i/4;node('line',{x1:85,x2:960,y1:y(v),y2:y(v),stroke:'#e2e9f2'});node('text',{x:4,y:y(v)+5,fill:'#63778f','font-size':14},formatVal(v));}
  let d='';rows.forEach((r,i)=>{const gap=i&&Date.parse(r.date)-Date.parse(rows[i-1].date)>4*86400000;d+=(i===0||gap?'M':'L')+x(r)+','+y(r[key])+' ';});node('path',{d,stroke:'#315c91',fill:'none','stroke-width':2});if(rows.length===1)node('circle',{cx:x(rows[0]),cy:y(rows[0][key]),r:4,fill:'#315c91'});
  for(const i of new Set([0,Math.floor((rows.length-1)/2),rows.length-1]))node('text',{x:x(rows[i]),y:244,'text-anchor':i===0?'start':i===rows.length-1?'end':'middle',fill:'#63778f','font-size':14},rows[i].date);
  target.append(svg);$('chart-note').textContent=`${rows[0].date} 至 ${rows.at(-1).date} · ${rows.length} 个有效样本 · 最新 ${formatVal(rows.at(-1)[key])} · 缺失日期不补零`;
};
const originalRender=render;render=function(){
  if(!checkVersion(report))return;
  const select=$('chart-code'),old=select.value,market=report.sections.find(s=>s.name==='最新行情').rows;
  select.replaceChildren(...market.map(r=>{const o=el('option',r.code+' '+r.name);o.value=r.code;return o;}));if(market.some(r=>r.code===old))select.value=old;
  originalRender();const b=report.baseline,p=report.monthly_plan;
  $('total').parentElement.querySelector('p').textContent='最后确认的总资产';$('baseline').textContent=b.date+' · '+(b.source||'尚未确认');if(b.estimated_total!=null){$('baseline').textContent+=' · 最新行情估算 ¥ '+amount(b.estimated_total);}
  $('spendable-cash').textContent=p.spendable_cash==null?'—':'¥ '+amount(p.spendable_cash);
  $('plan-caption').textContent=p.cash==null?'待确认账户':`账户现金 ¥ ${amount(p.cash)} · 已扣除所需现金预留`;
  $('plan-summary').textContent=p.cash==null?'确认账户现金和持仓后自动计算。':`${p.month} · 计划估算总资产 ¥ ${amount(p.planning_total)} · 目标现金 ¥ ${amount(p.cash_reserve)} · 分配预算 ¥ ${amount(p.budget)} · 建议合计 ¥ ${amount(p.recommended)} · ${basisLabel[p.basis]}`;
  const running=report.runs.some(r=>r.status==='running');$('refresh').disabled=running;$('refresh').textContent=running?'正在采集…':'采集最新数据';
  const c=report.policy.collection,minutes=c.market_poll_seconds/60;
  $('collection-info').textContent=`交易时段${minutes===60?'每小时':`每${minutes}分钟`}自动采集${minutes===60?'（09:30、10:30、11:30 / 13:00、14:00、15:00）':''}；每日 ${c.daily_times.join('、')} 补充收盘行情与净值。页面每分钟读取本地数据库，不额外向行情源请求。`;
  $('version-label').textContent='PortfolioTrace '+report.app_version;
};
$('refresh').onclick=async()=>{if(!serviceReady)return;const b=$('refresh');b.disabled=true;try{const r=await fetch('/api/refresh',{method:'POST',headers:writeHeaders()});if(!r.ok)throw Error((await r.json()).detail||'采集未启动');const result=await r.json();message(result.status==='running'?'后台已经在采集，无需重复启动。':'采集已启动，已有行情仍可查看。');await load();}catch(e){message(e.message,true);b.disabled=!serviceReady;}};
load();timer=setInterval(()=>{if(document.visibilityState==='visible')load();},60000);
