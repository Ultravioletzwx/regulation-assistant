# A版研读工作台 Implementation Plan

> 用户已确认A版及审核、证据方案。本次按已授权顺序在当前工作目录内联执行，不另设审批环节。

**Goal:** 将静态A版落地为真实工作台，完成可持久化且可追溯的确认、撤销、疑问与重试，统一证据入口。

**Architecture:** 保留FastAPI与SQLite任务JSON存储，新增独立审核模块处理状态、历史、请求去重与历史标记兼容；所有写操作沿用事务及解读版本检查。Vue工作台使用单一解读结果驱动目录、详情、疑问和进度；复用PDF组件，增加只读溯源面板。已有AI结果和历史记录保留，不重新分析法规。

**Tech Stack:** Python/FastAPI/Pydantic/SQLite；Vue 3/Vite/lucide；unittest与Playwright浏览器验证。

## Task 1：审核存储和历史兼容

Files: 新建`backend/review.py`、`tests/test_review.py`；修改`backend/main.py`。

- [x] 写接口检查：重复确认、同一请求重试、修改内容后重用请求ID、过时版本、撤销、疑问创建/修改/关闭、确认并关闭、旧存疑兼容、持久化失败回滚。

```python
first = client.patch(base + '/conclusions/c1', json={
    'run_id': 'run1', 'revision': 0, 'status': 'approved', 'request_id': 'r1'})
retry = client.patch(base + '/conclusions/c1', json={
    'run_id': 'run1', 'revision': 0, 'status': 'approved', 'request_id': 'r1'})
assert first.status_code == retry.status_code == 200
assert client.get(base).json()['metrics']['review_actions'] == 1
```

- [x] 在`prepare_review_state(result)`中补齐审核时间、历史及问题列表。旧needs_edit映射为可追溯的历史问题，ID稳定，缺少描述保持为空，不补造用户或时间。
- [x] 在`apply_review(result, conclusion_id, update)`中校验run_id/revision，按request_id去重；状态和内容未改变时不重复计数。确认、撤销及编辑留历史；确认关闭问题须显式表达。
- [x] 在`apply_question(result, conclusion_id, update)`中校验原因及可选说明，创建或更新同事项问题，重新打开已确认事项并保存历史。关闭问题回到未审核；AI未决项始终保留。
- [x] 新增问题写接口，GET解读结果返回兼容后的问题和审核历史；主接口仍在同一事务中保存。单条PATCH响应保留原字段结构供既有调用者使用。
- [x] 运行`.venv\Scripts\python.exe -m unittest discover -s tests -p test_review.py -v`，验证以上行为及SQLite重载。

## Task 2：真实审核交互

Files: 新建`frontend/src/useInterpretation.js`、`frontend/src/ReviewPanel.vue`；修改`frontend/src/InterpretationView.vue`。

- [x] 将读取、轮询、审核写入、问题动作集中到composable；同一结果供进度、主题列表和详情使用。每次用户写操作生成UUID，网络重试复用原UUID及请求内容。
- [x] ReviewPanel显示保存中、成功时间、失败重试、撤销、修改及疑问面板。失败保留草稿；响应丢失后按原请求重试；冲突提示重新读取并保留本地输入，不伪装成功。
- [x] 问题提供五种原因、选填说明、列表、修改、关闭和返回事项。其他问题需要一句说明。关闭面板、切换主题、返回项目及刷新均保护脏草稿。
- [x] 正文修改保存后自动请求已有概览刷新接口；状态确认不重新调用模型。异步刷新失败不影响已保存的审核结果。

## Task 3：合并证据入口

Files: 新建`frontend/src/SourcePanel.vue`；修改`frontend/src/App.vue`与`InterpretationView.vue`。

- [x] 移除正式主导航中的旧条款审核页签，提供资料与溯源抽屉。
- [x] SourcePanel列出法规文件、引用缺口、全量条款搜索及关联解读。点击原文打开真实PDF原页；点击关联事项回到唯一审核页面。
- [x] 配对/解除配对历史及旧审核记录只读展示，不混入新版进度；历史导出仅在次级区域注明使用旧条款数据，既有服务端导出功能保留且不升级。
- [x] 保留具体变化中的新旧要求、摘录、高亮及PDF切换、页码跳转、放大。PDF开启后跨事项保持开启，选中事项时更新到对应来源。

## Task 4：A版视觉落地

Files: 修改`frontend/src/App.vue`、`frontend/src/InterpretationView.vue`、`frontend/src/style.css`；新增`DESIGN.md`记录已选A版。

- [x] 左侧浅石墨目录、冷白正文、蓝色强调、精简项目栏；整体概览/六主题/我的疑问/资料溯源按已批准样稿组织。
- [x] 概览保留真实总体说明及重点变化；主题分类保留，详情强化新旧要求对照、工程关注和未决问题。所有信息来自当前API，不使用样稿演示状态。
- [x] 状态使用文字和图标，成功/存疑/失败分别表达；提示不覆盖固定动作区。正文15–16px，窄屏折叠目录，响应式证据区。
- [x] 新建任务、MPDB已有样本打开、分析中/失败恢复等既有入口保留。

## Task 5：验证与完成审计

Files: 新建`docs/review-workbench-acceptance.md`及截图；更新README。

- [x] 先备份当前SQLite并记录真实审核状态、内容、原件哈希；真实UI写入测试采用独立联调任务，不改变用户正式样本的既有结果。
- [x] 运行完整`python -m unittest discover -s tests -v`及`npm --prefix frontend run build`。
- [x] 浏览器验证：确认/撤销后刷新、重复点击、网络响应丢失后的同请求重试、500失败保留草稿、409冲突恢复、疑问创建修改关闭、确认关闭、旧存疑显示、目录与进度同步、原文来源及溯源搜索。
- [x] 检查1440/1280/390视口、无脚本错误、正文/动作可见，视觉与A版样稿对照。
- [x] 重新读取真实样本和原件，证明用户记录保留；正常8768入口加载最终版本；逐条对照获批方案记录证据后标记完成。

验收完成：见`docs/review-workbench-acceptance.md`；正常8768入口已更新，正式审核结果与备份对照保持一致。
