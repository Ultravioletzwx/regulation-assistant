// Artifact Tool authors the reusable native asset; runtime only fills it.
import fs from 'node:fs/promises'
import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'
if (!process.env.RUNTIME_NODE_MODULES) throw new Error('Set RUNTIME_NODE_MODULES')
const require = createRequire(path.join(process.env.RUNTIME_NODE_MODULES, '__review_template__.cjs'))
const { Presentation, PresentationFile } = await import(pathToFileURL(require.resolve('@oai/artifact-tool')).href)
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const output = path.join(root, 'assets/templates')
const preview = path.join(root, 'data/template-v2-preview')
await fs.mkdir(output, { recursive: true }); await fs.mkdir(preview, { recursive: true })
const FONT = 'Microsoft YaHei'
const color = { ink: '#000000', green: '#10362D', pale: '#EAF1EA', warm: '#F7ECD9', line: '#DCE5DB', white: '#FFFFFF', muted: '#4D574F', paper: '#FCFDF9' }
const deck = Presentation.create({ slideSize: { width: 1600, height: 900 } })
const layouts = []
function box(slide, name, x,y,w,h,fill,stroke='none') {
  return slide.shapes.add({name, geometry:'rect', position:{left:x,top:y,width:w,height:h},fill,
    line:{fill:stroke,width:stroke==='none'?0:1}})
}
function text(slide,name,value,x,y,w,h,pt=16,fill=color.ink,bold=false) {
  const shape=box(slide,'ra:'+name,x,y,w,h,'none')
  shape.text=value
  shape.text.style={fontSize:`${pt}pt`,typeface:FONT,color:fill,bold,wrap:'square',autoFit:'none',verticalAlignment:'top',insets:0}
  return shape
}
function base(key,title,section) {
  const slide=deck.slides.add(); slide.background.fill=color.paper
  layouts.push({key,slide:layouts.length})
  text(slide,'project','汽车安全法规 AI Agent',1080,22,455,28,15,color.green,true)
  text(slide,'title',title,64,72,1472,78,32,color.ink,true)
  box(slide,'标题分隔线',64,170,1472,2,color.line)
  text(slide,'section',section,64,184,1472,25,12,color.muted)
  text(slide,'source','【文件 · 条款 · 物理页码；完整依据见备注】',64,746,1450,36,10,color.muted)
  box(slide,'结论底栏',64,792,1472,58,color.green)
  text(slide,'conclusion','【本页核心判断：直接说明变化及边界】',100,802,1400,38,20,color.white,true)
  text(slide,'page',String(layouts.length).padStart(2,'0'),1480,864,56,24,12,color.ink)
  slide.speakerNotes.text=`REGULATION_LAYOUT:${key}\n复用模板 v2。根据用户20261128偏好及背景痛点参考制作；正文与图表保持可编辑，证据使用实际原页。底栏只写本页可被证据支持的判断。`
  return slide
}
{
 const s=base('cover','【法规解读标题】','法规变化解读 · 送审汇报')
 box(s,'范围底色',64,256,1472,410,color.pale)
 text(s,'subtitle','【旧版】 → 【新版】',104,308,1392,70,32,color.green,true)
 text(s,'body','【适用工况、条款范围与送审边界】',104,424,1300,174,20)
}
{
 const s=base('overview','整体变化','先把握总体方向，再看具体事项')
 text(s,'lead','【本次修订方向与主要影响】',64,232,1472,62,20,color.ink,true)
 box(s,'变化底色',64,318,1472,390,color.pale)
 text(s,'body','01  【关键变化及适用范围】\n\n02  【延续要求及重要边界】\n\n03  【需要专家判断的具体问题】',96,346,1408,330,16)
}
{
 const s=base('highlight','【本项变化的直接判断】','重点修订')
 text(s,'body','【用简短文字说明变化，完整说明放在备注或附录】',64,250,730,300,16)
 box(s,'旧版条件',850,234,686,190,color.warm)
 box(s,'新版条件',850,456,686,190,color.pale)
 text(s,'left_label','旧版要求',878,254,600,30,18,color.ink,true)
 text(s,'old','【旧版关键要求】',878,310,610,98,24)
 text(s,'right_label','新版要求',878,478,600,30,18,color.ink,true)
 text(s,'new','【新版关键要求】',878,532,610,98,24,color.green,true)
 text(s,'impact','【工程关注】',64,590,730,104,16)
}
{
 const s=base('topic','【工程主题】','按技术对象组织，避免逐条堆砌')
 text(s,'lead','【本主题的总体介绍与变化方向】',64,232,1472,70,20,color.ink,true)
 box(s,'主题底色',64,328,1472,380,color.pale)
 text(s,'body','01  【技术变化】\n\n02  【延续或结构调整】\n\n03  【仍需核对的问题】',96,354,1408,330,16)
}
{
 const s=base('comparison','【具体技术事项】','新旧要求与适用条件')
 box(s,'旧版底色',64,230,712,432,color.warm)
 box(s,'新版底色',824,230,712,432,color.pale)
 text(s,'left_label','旧版',88,250,664,35,18,color.ink,true)
 text(s,'right_label','新版',848,250,664,35,18,color.ink,true)
 text(s,'old','【旧版要求及适用条件】',88,308,664,326,16)
 text(s,'new','【新版要求及适用条件】',848,308,664,326,16)
 text(s,'impact','【变化的工程含义；事实与建议分别表述】',64,686,1472,45,16)
}
{
 const s=base('parameters','【参数与公差对照】','数值、单位、公差、条件对应展示')
 const table=s.tables.add({rows:4,columns:3,left:64,top:246,width:1472,height:408,columnWidths:[400,536,536],
 values:[['参数 / 条件','旧版要求','新版要求'],['【参数名称】','【数值、单位、公差】','【数值、单位、公差】'],['【参数名称】','【旧版条件】','【新版条件】'],['【适用边界】','【旧版条件】','【新版条件】']]})
 table.borders.assign({style:'solid',fill:color.white,width:2})
 for(let r=0;r<4;r++)for(let c=0;c<3;c++){
  const cell=table.getCell(r,c); cell.fill=r===0?color.green:c===1?color.warm:color.pale
  cell.text.style={fontSize:'16pt',typeface:FONT,bold:r===0,color:r===0?color.white:color.ink}
 }
 text(s,'impact','【明确参数变化的适用条件】',64,686,1472,45,16)
}
{
 const s=base('evidence','【原文证据与核心判断】','原件图示 / 表格 / 引文局部')
 text(s,'body','【简短说明图表中与本项判断直接有关的内容】',64,250,430,290,16)
 text(s,'impact','【仍需核对的具体内容】',64,594,430,112,16)
 box(s,'证据展示底色',548,230,988,488,color.pale)
 text(s,'image','【嵌入实际法规图示或完整表格；保留清晰标注】',566,248,952,452,16,color.muted)
}
{
 const s=base('issues','【待专家关注事项】','已有依据、具体问题、需要的判断')
 text(s,'body','01  【明确问题及已有依据】\n\n02  【尚缺的证据或需要专家判断的边界】',64,246,1472,470,16)
}
{
 const s=base('matrix','【四项关键发现】','同层级事项采用统一矩阵')
 for(let i=0;i<4;i++){
  const x=64+(i%2)*760,y=234+Math.floor(i/2)*244
  box(s,`事项${i+1}`,x,y,712,220,i===2?color.warm:color.pale)
  text(s,`number_${i+1}`,`0${i+1}`,x+24,y+20,55,28,12,color.green,true)
  text(s,`heading_${i+1}`,'【同层级事项标题】',x+92,y+18,590,42,18,color.ink,true)
  text(s,`item_${i+1}`,'【精华要点，完整论据见备注】',x+24,y+86,664,110,16)
 }
}
{
 const s=base('flow','【工程解读与审核流程】','每一步明确输入、产出与责任')
 for(let i=0;i<4;i++){
  const x=64+i*380
  box(s,`步骤${i+1}`,x,302,332,272,i===2?color.warm:color.pale)
  text(s,`number_${i+1}`,`0${i+1}`,x+22,326,60,26,12,color.green,true)
  text(s,`heading_${i+1}`,['导入法规','AI 梳理','工程师校核','专家审核'][i],x+22,390,288,40,18,color.ink,true)
  text(s,`item_${i+1}`,'【本步产出与核对要点】',x+22,458,288,84,15)
  if(i<3)text(s,`arrow_${i+1}`,'→',x+342,408,36,40,20,color.green)
 }
}
await fs.writeFile(path.join(output,'regulation-review-v2.json'),JSON.stringify({version:2,name:'法规研析 · 评审示例版',width:1600,height:900,font:FONT,colors:color,layouts,bodyMinimumPt:16,titlePt:32,conclusionPt:20,tableRowPixels:102},null,2))
await(await PresentationFile.exportPptx(deck)).save(path.join(output,'regulation-review-v2.pptx'))
for(const [index,slide] of deck.slides.items.entries()){
 const png=await deck.export({slide,format:'png',scale:1})
 await fs.writeFile(path.join(preview,`layout-${index+1}.png`),new Uint8Array(await png.arrayBuffer()))
}
await fs.rename(path.join(output,'regulation-review-v2.pptx.inspect.ndjson'),path.join(preview,'template.inspect.ndjson')).catch(()=>{})
console.log(JSON.stringify({template:path.join(output,'regulation-review-v2.pptx'),layouts:layouts.length,preview}))
