// Authoring tool only. Application exports fill the checked-in native PPTX asset.
// Run with the bundled Artifact Tool runtime: set RUNTIME_NODE_MODULES first.
import fs from 'node:fs/promises'
import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'

if (!process.env.RUNTIME_NODE_MODULES) throw new Error('Set RUNTIME_NODE_MODULES to the bundled Node package directory')
const require = createRequire(path.join(process.env.RUNTIME_NODE_MODULES, '__review_template__.cjs'))
const { Presentation, PresentationFile } = await import(pathToFileURL(require.resolve('@oai/artifact-tool')).href)
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const output = path.join(root, 'assets', 'templates')
const preview = path.join(root, 'data', 'template-preview')
await fs.mkdir(output, { recursive: true })
await fs.mkdir(preview, { recursive: true })
const FONT = 'Microsoft YaHei'
const color = { ink: '#14243C', blue: '#2859CA', muted: '#5C697D', line: '#DCE3EE', white: '#FFFFFF', pale: '#F4F7FC', amber: '#9A5A1C' }
const deck = Presentation.create({ slideSize: { width: 1280, height: 720 } })
const layouts = []
function text(slide, name, value, x, y, w, h, pt = 20, fill = color.ink, bold = false) {
  const shape = slide.shapes.add({ name: 'ra:' + name, geometry: 'textbox',
    position: { left: x, top: y, width: w, height: h }, fill: 'none', line: { fill: 'none', width: 0 } })
  shape.text = value
  shape.text.style = { fontSize: `${pt}pt`, typeface: FONT, color: fill, bold,
    wrap: 'square', autoFit: 'none', verticalAlignment: 'top', insets: 0 }
  return shape
}
function base(key, title, subtitle = '') {
  const slide = deck.slides.add()
  const cover = key === 'cover'
  slide.background.fill = cover ? color.ink : color.white
  layouts.push({ key, slide: layouts.length })
  text(slide, 'section', subtitle || '法规变化解读', 64, 30, 1100, 26, 12, cover ? '#BDCDF3' : color.blue, true)
  text(slide, 'title', title, 64, 76, 1152, 108, 32, cover ? color.white : color.ink, true)
  text(slide, 'source', '【法规文件、条款与物理页码】', 64, 652, 1050, 42, 11, cover ? '#BDCDF3' : color.muted)
  text(slide, 'page', '01', 1160, 652, 56, 28, 11, cover ? '#BDCDF3' : color.muted)
  slide.speakerNotes.text = `REGULATION_LAYOUT:${key}\n复用模板 v1。文字、对照表与版式对象可编辑；法规图示替换为实际原页图像。`
  return slide
}

{
  const slide = base('cover', '【法规解读标题】', '汽车被动安全 · 法规研析')
  slide.background.fill = color.ink
  const heading = slide.shapes.items.find(shape => shape.name === 'ra:title')
  heading.position = { left: 64, top: 177, width: 1130, height: 192 }
  heading.text.style = { fontSize: '46pt', typeface: FONT, color: color.white, bold: true,
    wrap: 'square', autoFit: 'none', verticalAlignment: 'top', insets: 0 }
  text(slide, 'subtitle', '【旧版】 → 【新版】', 68, 407, 1110, 60, 24, '#BDCDF3')
  text(slide, 'body', '【适用工况与本次解读范围】', 68, 492, 1110, 76, 19, '#D7DFEF')
  slide.shapes.items.find(shape => shape.name === 'ra:source').text = '【送审范围与导出时间】'
}
{
  const slide = base('overview', '整体变化', '先把握修订方向')
  text(slide, 'lead', '【用一段话概括本次修订的方向和主要影响】', 64, 210, 1152, 142, 25)
  text(slide, 'body', '【重点变化一】\n\n【重点变化二】\n\n【重点变化三】', 64, 382, 1152, 236, 20, color.muted)
}
{
  const slide = base('highlight', '【重点变化标题】', '重点修订')
  text(slide, 'body', '【变化摘要：直接说明改变了什么，以及影响哪些工作】', 64, 218, 690, 258, 24)
  text(slide, 'left_label', '旧版要求', 850, 206, 330, 34, 16, color.muted)
  text(slide, 'old', '【旧值】', 844, 256, 360, 104, 42, color.muted, true)
  text(slide, 'right_label', '新版要求', 850, 397, 330, 34, 16, color.blue)
  text(slide, 'new', '【新值】', 844, 447, 360, 104, 42, color.blue, true)
  text(slide, 'impact', '【需要关注的工程事项】', 64, 546, 700, 76, 18, color.amber)
}
{
  const slide = base('topic', '【工程主题】', '按工程主题研读')
  text(slide, 'lead', '【本主题的变化方向与涉及范围】', 64, 210, 1152, 116, 24)
  text(slide, 'body', '01  【技术变化事项】\n\n02  【技术变化事项】\n\n03  【待核对事项】', 64, 358, 1152, 266, 21)
}
{
  const slide = base('comparison', '【具体变化事项】', '新旧要求对照')
  text(slide, 'left_label', '旧版', 64, 202, 544, 35, 16, color.muted, true)
  text(slide, 'right_label', '新版', 672, 202, 544, 35, 16, color.blue, true)
  text(slide, 'old', '【旧版要求及适用条件】', 64, 251, 544, 258, 21)
  text(slide, 'new', '【新版要求及适用条件】', 672, 251, 544, 258, 21, color.blue)
  text(slide, 'impact', '【变化解读与工程关注】', 64, 553, 1152, 78, 18, color.amber)
}
{
  const slide = base('parameters', '【参数与公差变化】', '参数对照')
  const table = slide.tables.add({ rows: 4, columns: 3, left: 64, top: 216, width: 1152, height: 342,
    columnWidths: [384, 384, 384], values: [['参数 / 条件', '旧版要求', '新版要求'],
      ['【参数名称】', '【数值、单位、公差】', '【数值、单位、公差】'],
      ['【参数名称】', '【数值、单位、公差】', '【数值、单位、公差】'],
      ['【适用条件】', '【旧版条件】', '【新版条件】']] })
  table.borders.assign({ style: 'solid', fill: color.line, width: 1 })
  for (let row = 0; row < 4; row++) for (let col = 0; col < 3; col++) {
    const cell = table.getCell(row, col)
    cell.fill = row === 0 ? color.ink : row % 2 ? color.white : color.pale
    cell.text.style = { fontSize: '20pt', typeface: FONT, bold: row === 0, color: row === 0 ? color.white : col === 2 ? color.blue : color.ink }
  }
  text(slide, 'impact', '【由工程师核对参数、单位和公差】', 64, 585, 1152, 44, 18, color.amber)
}
{
  const slide = base('evidence', '【原文依据】', '原页图示与技术要求')
  text(slide, 'body', '【图示说明或与本项变化直接相关的要求】', 64, 216, 384, 312, 21)
  text(slide, 'image', '【放置法规原页图示或表格截图】', 500, 206, 716, 408, 20, color.muted)
  text(slide, 'impact', '【仍需核对的图形或公式】', 64, 551, 384, 76, 18, color.amber)
}
{
  const slide = base('issues', '【待专家关注事项】', '送审关注')
  text(slide, 'body', '01  【问题与关联变化】\n     【已有依据及尚缺内容】\n\n02  【问题与关联变化】\n     【已有依据及尚缺内容】', 64, 216, 1152, 404, 21)
}

await fs.writeFile(path.join(output, 'regulation-review-v1.json'), JSON.stringify({
  version: 1, name: '法规研析 · 清晰送审模板', width: 1280, height: 720, font: FONT,
  colors: color, layouts, bodyMinimumPt: 18,
}, null, 2))
await (await PresentationFile.exportPptx(deck)).save(path.join(output, 'regulation-review-v1.pptx'))
for (const [index, slide] of deck.slides.items.entries()) {
  const image = await deck.export({ slide, format: 'png', scale: 1 })
  await fs.writeFile(path.join(preview, `layout-${index + 1}.png`), new Uint8Array(await image.arrayBuffer()))
}
await fs.rename(path.join(output, 'regulation-review-v1.pptx.inspect.ndjson'), path.join(preview, 'template.inspect.ndjson')).catch(() => {})
console.log(JSON.stringify({ template: path.join(output, 'regulation-review-v1.pptx'), layouts: layouts.length, preview }))
