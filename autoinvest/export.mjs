import fs from 'node:fs/promises';
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';

const [input, output, previewDir] = process.argv.slice(2);
const report = JSON.parse(await fs.readFile(input, 'utf8'));
const wb = Workbook.create();
function col(n) { let s=''; for(n++;n;n=Math.floor((n-1)/26)) s=String.fromCharCode(65+(n-1)%26)+s; return s; }
const dateKeys=new Set(['date','as_of','close_date','nav_date','nav_premium_date','holdings_date']);
function safe(v,c) {
  if(v==null) return null;
  if(dateKeys.has(c.key)&&typeof v==='string'&&/^\d{4}-\d{2}-\d{2}/.test(v)) return new Date(v.slice(0,10)+'T00:00:00Z');
  return typeof v==='string' && /^[=+@]/.test(v) ? "'"+v : v;
}
for (const [sectionIndex,section] of report.sections.entries()) {
  const sheet = wb.worksheets.add(section.name);
  const last = col(section.columns.length-1);
  const lastRow = Math.max(6, section.rows.length+5);
  sheet.showGridLines=false;
  sheet.getRange(`A1:${last}${lastRow}`).format.font={name:'Arial',size:11,color:'#162337'};
  sheet.getRange(`A1:${last}${lastRow}`).format.rowHeight=24;
  sheet.getRange('A1').values=[[section.name+' · 研究快照']];
  sheet.getRange('A1').format.font={name:'Arial',size:16,bold:true,color:'#162337'};
  const captionEnd=col(Math.min(section.columns.length,7)-1);
  sheet.getRange(`A2:${captionEnd}2`).merge();
  sheet.getRange('A2').values=[['账户快照 '+report.baseline.date+'；导出 '+report.generated_at+'；网页和Excel使用同一数据快照。']];
  sheet.getRange(`A3:${captionEnd}3`).merge();
  sheet.getRange('A3').values=[[section.note]];
  sheet.getRange(`A2:${last}3`).format.wrapText=true;
  sheet.getRange(`A2:${last}3`).format.rowHeight=34;
  sheet.getRange(`A5:${last}5`).values=[section.columns.map(c=>c.label)];
  sheet.getRange(`A5:${last}5`).format={fill:'#243D61',font:{name:'Arial',size:11,bold:true,color:'#FFFFFF'},rowHeight:38,wrapText:true};
  const rows=section.rows.map(r=>section.columns.map(c=>safe(r[c.key]??null,c)));
  // Set text format BEFORE writing: this prevents string type inference from
  // dropping leading zeros or converting zoned timestamps to Excel serials.
  sheet.getRange(`A6:${last}${lastRow}`).setNumberFormat('@');
  if(rows.length) sheet.getRange(`A6:${last}${lastRow}`).values=rows;
  for(let i=0;i<section.columns.length;i++) {
    const c=section.columns[i], letter=col(i);
    const range=sheet.getRange(`${letter}5:${letter}${lastRow}`);
    range.format.columnWidth=c.type==='text' ? (c.key==='name'?34:26) : 20;
    if(['notes','subscription','quality','source_url','last_price_source','close_source','unit'].includes(c.key)) range.format.columnWidth=72;
    if(c.key==='code') range.format.columnWidth=13;
    if(c.key==='category') range.format.columnWidth=18;
    if(['price_time','iopv_time','nav_observed_at','first_seen_at','available_at','price_date'].includes(c.key)) range.format.columnWidth=34;
    const formats={percent:'0.00%',money:'#,##0.00',price:'0.0000',number:'#,##0.00'};
    sheet.getRange(`${letter}6:${letter}${lastRow}`).setNumberFormat(c.key==='code'?'000000':(dateKeys.has(c.key)?'yyyy-mm-dd':(formats[c.type]||'@')));
    if(c.type==='mixed') section.rows.forEach((r,j)=>sheet.getRange(`${letter}${j+6}`).setNumberFormat(formats[r.value_type]||'@'));
  }
  if(rows.length) {const table=sheet.tables.add(`A5:${last}${lastRow}`,true,'Data'+sectionIndex);table.style='TableStyleMedium2';}
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(1);
}
const trends=wb.worksheets.getItem('趋势图');
const assetSection=report.sections.find(s=>s.name==='资产历史');
if(assetSection && assetSection.rows.length>1) {
  const asset=wb.worksheets.getItem('资产历史'),last=assetSection.rows.length+5;
  const columnFor=key=>col(assetSection.columns.findIndex(c=>c.key===key));
  asset.getRange('AE5').values=[['图表日期标签']];
  asset.getRange(`AE6:AE${last}`).setNumberFormat('@');
  asset.getRange(`AE6:AE${last}`).values=assetSection.rows.map(r=>[r.date.slice(0,10).replace('-','年').replace('-','月')+'日']);
  for(const [i,spec] of [['资产与累计投入',['total','invested']],['累计投资盈亏',['cumulative_gain']]].entries()) {
    const chart=asset.charts.add('line',[asset.getRange(`AE6:AE${last}`),...spec[1].map(k=>asset.getRange(`${columnFor(k)}6:${columnFor(k)}${last}`))]);
    chart.title=spec[0];chart.hasLegend=spec[1].length>1;
    chart.xAxis={axisType:'textAxis',tickLabelInterval:Math.max(1,Math.ceil(assetSection.rows.length/6)),tickLabelPosition:'low',majorGridlines:null};
    chart.yAxis={numberFormatCode:'#,##0',numberFormatSourceLinked:false};chart.setPosition(`S${5+21*i}`,`AC${24+21*i}`);
  }
}
const trendRows=report.sections.find(s=>s.name==='趋势图').rows;
if(trendRows.length) {
  trends.getRange('Y5').values=[['图表日期标签']];
  trends.getRange(`Y6:Y${trendRows.length+5}`).setNumberFormat('@');
  trends.getRange(`Y6:Y${trendRows.length+5}`).values=trendRows.map(r=>[r.date.replace('-','年').replace('-','月')+'日']);
  trends.getRange(`Y5:Y${trendRows.length+5}`).format.columnWidth=20;
}
for(const [i,code] of [...new Set(trendRows.map(r=>r.code))].entries()) {
  const rows=report.sections.find(s=>s.name==='趋势图').rows;
  const first=rows.findIndex(r=>r.code===code), count=rows.filter(r=>r.code===code).length;
  if(count>1) {
    // A label helper keeps the chart range-backed without rendering ISO times.
    const codeRows=rows.slice(first,first+count);
    const metric=codeRows.some(r=>r.premium!=null)?'premium':codeRows.some(r=>r.price_index!=null)?'price_index':'nav_index';
    const letter=col(report.sections.find(s=>s.name==='趋势图').columns.findIndex(c=>c.key===metric));
    const chart=trends.charts.add('line',[trends.getRange(`Y${first+6}:Y${first+count+5}`),trends.getRange(`${letter}${first+6}:${letter}${first+count+5}`)]);
    chart.title=code+(metric==='premium'?' 同日收盘/NAV溢价（事后口径）':metric==='price_index'?' 价格走势（基期100）':'净值走势（基期100）');
    chart.hasLegend=false;
    chart.xAxis={axisType:'textAxis',tickLabelInterval:Math.ceil(count/6),tickLabelPosition:'low',majorGridlines:null,textStyle:{typeface:'Arial',fontSize:10}};
    chart.yAxis={numberFormatCode:metric==='premium'?'0.0%':'0.0',numberFormatSourceLinked:false};
    chart.setPosition(`K${5+i*21}`,`W${24+i*21}`);
  }
}
wb.recalculate();
console.log((await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!',options:{useRegex:true,maxResults:10},summary:'export check'})).ndjson);
if(previewDir) {
  await fs.mkdir(previewDir,{recursive:true});
  for(const s of report.sections) {
    const range=s.name==='趋势图'?'K5:W24':`A1:${col(Math.min(s.columns.length,7)-1)}${Math.min(s.rows.length+5,14)}`;
    const png=await wb.render({sheetName:s.name,range,scale:1,format:'png'});
    await fs.writeFile(`${previewDir}/${s.name}.png`,new Uint8Array(await png.arrayBuffer()));
  }
}
await (await SpreadsheetFile.exportXlsx(wb)).save(output);
console.log(JSON.stringify({output,sheets:report.sections.length}));
