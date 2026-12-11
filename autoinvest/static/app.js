let report=null, active='最新行情', timer=null;
const UI_PROTOCOL=10;
const ASSET_VERSION=document.querySelector('meta[name="autoinvest-assets"]')?.content;
let requestSequence=0, serviceReady=false;
const $=id=>document.getElementById(id);
const amount=n=>n==null?'—':new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}).format(n);
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;}
function message(text,error=false){$('message').textContent=text;$('message').className=error?'error':'';}
function compatible(payload){return payload?.ui_protocol===UI_PROTOCOL&&payload.asset_version===ASSET_VERSION;}
function writeHeaders(json=false){return {'X-AutoInvest-Request':'1','X-AutoInvest-UI':String(UI_PROTOCOL),'X-AutoInvest-Assets':ASSET_VERSION,...(json?{'Content-Type':'application/json'}:{})};}
const actionIds=['refresh','export','edit-plan','edit-quote','edit-account','edit-policy','plan-account-inline','plan-edit-inline','plan-target-inline','plan-quote-inline','account-history-open','account-history-inline'];
actionIds.forEach(id=>$(id).disabled=true);
function serviceWarning(text,clear=false){
  serviceReady=false;actionIds.forEach(id=>$(id).disabled=true);
  $('service-warning-text').textContent=text;$('service-warning').hidden=false;
  if(clear){report=null;$('tabs').replaceChildren();$('table').replaceChildren();$('section-content').classList.remove('settings-layout');$('row-count').textContent='';$('section-title').textContent='等待后台更新';$('section-note').textContent='版本匹配后将自动重新读取。';['asset-panel','chart-panel','plan-panel','allocation-overview'].forEach(id=>$(id).hidden=true);['total','spendable-cash','targets'].forEach(id=>$(id).textContent='—');$('baseline').textContent='—';$('plan-caption').textContent='等待后台更新';$('collection-info').textContent='等待新版本后台';$('asof').textContent='当前页面与后台版本不一致。';$('message').textContent='';}
}
function checkVersion(payload){if(!compatible(payload)){serviceWarning('页面与后台版本不一致。请关闭仍在运行的旧 PortfolioTrace 服务（Ctrl+C），重新双击 StartPortfolioTrace.command，然后重新加载本页。你的账户和行情数据不会丢失。',true);return false;}return true;}
function format(v,type){if(v==null||v==='')return '—';if(type==='percent')return (v*100).toFixed(2)+'%';if(type==='money')return amount(v);if(type==='price')return Number(v).toFixed(4);if(type==='number')return Number(v).toLocaleString('zh-CN',{maximumFractionDigits:4});return String(v);}
function table(){
  if(!report)return;
  const s=report.sections.find(x=>x.name===active),filter=$('filter').value.trim().toLowerCase();
  $('section-title').textContent=s.name;$('section-note').textContent=s.note;
  const rows=s.rows.filter(r=>(active!=='趋势图'||r.code===$('chart-code').value)&&(!filter||Object.values(r).some(v=>String(v??'').toLowerCase().includes(filter))));
  const isSettings=active==='配置参数';$('table').classList.toggle('settings-wrap',isSettings);$('section-content').classList.toggle('settings-layout',isSettings);$('allocation-overview').hidden=!isSettings;
  const t=el('table',null,active==='配置参数'?'settings-table':''),head=el('thead'),hr=el('tr');
  for(const c of s.columns)hr.append(el('th',c.label,c.type!=='text'?'num':''));head.append(hr);t.append(head);
  const body=el('tbody');let subclassHeading=false;for(const r of rows){
    if(isSettings&&r.subclass&&!subclassHeading){const divider=el('tr',null,'settings-divider'),label=el('td','类别内拆分');label.colSpan=s.columns.length;divider.append(label);body.append(divider);subclassHeading=true;}
    const tr=el('tr',null,r.allocation_role==='shared_parent'?'shared-parent':r.allocation_role==='shared_candidate'?'shared-candidate':'');for(const c of s.columns){
    const v=r[c.key],type=active==='配置参数'&&c.key==='value'?(r.value_type||(String(r.unit).includes('比例')?'percent':'money')):c.type==='mixed'?r.value_type:c.type,td=el('td',format(v,type));
    if(type!=='text')td.classList.add('num');if(v==null)td.classList.add('missing');
    if(type==='percent'&&c.key.includes('premium')&&v>.03)td.classList.add('premium');
    if(['notes','quality','subscription','reason'].includes(c.key))td.classList.add('long');
    if(c.key==='status'){
      const badge=el('span',v,`strategy ${String(v).startsWith('可买')||v==='限额申购'||v==='可申购'?'eligible':String(v).includes('待')||String(v).includes('过高')?'hold':'neutral'}`);
      td.replaceChildren(badge);
      if(active==='每月操作'&&r.code&&['待更新IOPV','待更新价格'].includes(v)){
        badge.title=r.reason;
        const label=v==='待更新IOPV'?'录入 IOPV':'录入价格';
        const button=el('button',label,'quote-action');
        button.type='button';
        button.setAttribute('aria-label',`为 ${r.code} ${label}`);
        button.onclick=()=>openEditor('quote',{code:r.code});
        td.append(button);
      }
    }
    if((c.key.endsWith('source')||c.key==='source_url')&&typeof v==='string'&&/^https?:\/\//.test(v)){const a=el('a','查看来源');a.href=v;a.target='_blank';a.rel='noopener noreferrer';td.replaceChildren(a);}tr.append(td);
  }body.append(tr);}
  if(!rows.length){const tr=el('tr'),td=el('td','暂无符合条件的数据');td.colSpan=s.columns.length;tr.append(td);body.append(tr);}t.append(body);$('table').replaceChildren(t);
  $('row-count').textContent=rows.length+' 条记录 · 缺失值显示为 — · 水平滚动可查看日期、来源和说明';$('chart-panel').hidden=active!=='趋势图';$('plan-panel').hidden=active!=='每月操作';document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('active',b.textContent===active));if(active==='趋势图')chart();
}
function chart(){const code=$('chart-code').value;const rows=report.sections.find(s=>s.name==='趋势图').rows.filter(r=>r.code===code&&r.premium!=null);$('chart').replaceChildren();if(rows.length<2){$('chart-note').textContent='有效历史样本不足。';return;}const ns='http://www.w3.org/2000/svg';const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 1000 260');svg.setAttribute('role','img');svg.setAttribute('aria-label',code+' 同日NAV溢价历史');const lo=Math.min(0,...rows.map(r=>r.premium)),hi=Math.max(...rows.map(r=>r.premium))+.005;const start=Date.parse(rows[0].date),end=Date.parse(rows.at(-1).date);const x=r=>65+(Date.parse(r.date)-start)/(end-start)*910;const y=v=>218-(v-lo)/(hi-lo)*185;for(let i=0;i<5;i++){const value=lo+(hi-lo)*i/4;const line=document.createElementNS(ns,'line');for(const[k,v]of Object.entries({x1:65,x2:975,y1:y(value),y2:y(value),stroke:'#e2e9f2'}))line.setAttribute(k,v);svg.append(line);const text=document.createElementNS(ns,'text');text.setAttribute('x','7');text.setAttribute('y',y(value)+5);text.setAttribute('fill','#63778f');text.setAttribute('font-size','14');text.textContent=(value*100).toFixed(1)+'%';svg.append(text);}let d='';rows.forEach((r,i)=>{const gap=i&&Date.parse(r.date)-Date.parse(rows[i-1].date)>4*86400000;d+=(i===0||gap?'M':'L')+x(r).toFixed(1)+','+y(r.premium).toFixed(1)+' ';});const path=document.createElementNS(ns,'path');path.setAttribute('d',d);path.setAttribute('stroke','#315c91');path.setAttribute('fill','none');path.setAttribute('stroke-width','2');svg.append(path);$('chart').append(svg);$('chart-note').textContent=`${rows[0].date} 至 ${rows.at(-1).date} · ${rows.length} 个有效样本 · 最新事后NAV溢价 ${(rows.at(-1).premium*100).toFixed(2)}% · 超过4个自然日的间隔断开显示`;}
function render(){const b=report.baseline;$('total').textContent='¥ '+amount(b.total_cny);$('baseline').textContent=b.date+(b.imported?' · 已确认的账户快照':' · 示例资产，请确认自己的账户');const a=report.policy.asset_targets;$('targets').textContent=[a.equity,a.bonds,a.cash].map(x=>(x*100).toFixed(0)+'%').join(' / ');document.querySelectorAll('.allocation span').forEach((e,i)=>e.style.width=[a.equity,a.bonds,a.cash][i]*100+'%');$('asof').textContent='报表生成于 '+new Date(report.generated_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+'（上海时间）。每条市场数据另有自己的日期。';$('tabs').replaceChildren();for(const s of report.sections){const b=el('button',s.name);b.onclick=()=>{active=s.name;$('filter').value='';table();};$('tabs').append(b);}table();$('fx').replaceChildren();for(const r of report.fx){const d=el('div',null,'fx-item');d.append(el('span',r._code),el('strong',r.rate.toFixed(4)),el('small',r.date));$('fx').append(d);}if(!report.fx.length)$('fx').append(el('p','尚未取得参考汇率','muted'));const ix=report.nasdaq_total_return;$('index-note').textContent=ix?`纳指100总回报指数：${ix.level.toLocaleString()}（USD，${ix.date}，FRED转载）。标普500总回报尚未接入。`:'指数总回报尚未取得。';$('runs').replaceChildren();const states={ok:'采集完成',partial:'部分来源失败',failed:'采集失败',running:'采集中'};for(const r of report.runs.slice(0,3)){const div=el('div',null,'run');div.append(el('strong',states[r.status]||r.status),el('time',new Date(r.started_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})));const detail=r.detail?JSON.parse(r.detail):null;if(detail?.errors?.length){const d=el('details'),s=el('summary',detail.errors.length+' 项未完成');d.append(s,el('p',detail.errors.map(e=>e.task+'：'+e.error).join('\n')));div.append(d);}$('runs').append(div);}if(!report.runs.length)$('runs').append(el('p','尚无采集记录','muted'));$('limitations').textContent=report.limitations.join('。')+'。';}
async function load(){
  const seq=++requestSequence;
  try{
    const r=await fetch('/api/report',{cache:'no-store'});if(!r.ok)throw Error('读取报表失败');const value=await r.json();if(seq!==requestSequence)return;
    if(!checkVersion(value))return;
    if(!Array.isArray(value.sections)||!value.policy?.collection||!value.baseline||!value.monthly_plan)throw Error('报表结构不完整');
    report=value;serviceReady=true;$('service-warning').hidden=true;actionIds.forEach(id=>$(id).disabled=false);
    render();
    if(value.restart_required)serviceWarning('检测到 PortfolioTrace 已更新，但当前后台仍在运行旧版本。请关闭原启动窗口中的服务（Ctrl+C），重新双击 StartPortfolioTrace.command，再重新加载页面。当前只显示旧版本报表。');
  }catch(e){if(seq===requestSequence)serviceWarning('暂时无法读取后台数据。请检查 PortfolioTrace 启动窗口，重新加载页面。已保存的数据不会丢失。');}
}
$('filter').addEventListener('input',()=>table());$('chart-code').addEventListener('change',()=>{if(!report)return;const rows=report.sections.find(s=>s.name==='趋势图').rows.filter(r=>r.code===$('chart-code').value);if(!rows.some(r=>r[$('chart-metric').value]!=null))$('chart-metric').value=rows.some(r=>r.nav_index!=null)?'nav_index':'price_index';table();});$('chart-metric').addEventListener('change',()=>{if(report)chart();});
$('refresh').onclick=async()=>{const b=$('refresh');b.disabled=true;try{const r=await fetch('/api/refresh',{method:'POST',headers:{'X-AutoInvest-Request':'1'}});if(!r.ok)throw Error((await r.json()).detail||'采集未启动');message('采集已启动。已有数据仍可查看，完成后会更新采集状态。');await load();}catch(e){message(e.message,true);}finally{b.disabled=false;}};
$('export').onclick=async()=>{if(!report)return;const b=$('export');b.disabled=true;const label=b.textContent;b.textContent='正在生成…';try{const r=await fetch('/api/export.xlsx?report_id='+encodeURIComponent(report.report_id));if(!r.ok)throw Error((await r.json()).detail||'导出失败');const blob=await r.blob(),url=URL.createObjectURL(blob),a=el('a');a.href=url;a.download='PortfolioTrace-研究快照-'+new Date().toISOString().slice(0,10)+'.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);message('已导出当前页面快照，原Excel未修改。');}catch(e){message(e.message,true);}finally{b.disabled=false;b.textContent=label;}};
$('reload-page').onclick=()=>location.reload();
