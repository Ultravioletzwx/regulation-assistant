# 汽车安全法规 AI 研读工作台

对新旧汽车安全法规进行分层解读，提供整体变化、工程主题、具体差异、原文 PDF 溯源，以及工程师确认、修正和疑问记录。

应用源码、使用说明和验收记录位于 [regulation-assistant](regulation-assistant/README.md)。

## 本地启动

需要 Python 3.10+ 和 Node.js 22。在 PowerShell 中运行：

```powershell
cd regulation-assistant
Copy-Item .env.example .env  # 首次配置；已有 .env 时跳过
# 在本地 .env 中配置模型 API Key
.\start.ps1
```

浏览器访问 <http://127.0.0.1:8768/>。没有随仓库提供法规原件或历史任务时，通过“新建解读”上传自己的资料；本机已有任务与审核记录继续保存在原来的 data 目录。

## 版本保存范围

仓库保存应用源码、依赖锁文件、测试、产品与设计说明，以及验收文档。API 密钥、运行数据库、上传原件、虚拟环境、前端构建产物、浏览器临时文件、法规交接资料与 PPT 交付文件留在本机，不进入 Git 提交。

已有任务与审核记录不随源码上传；恢复完整本地工作环境时，还需要单独保管本机的 .env 与 regulation-assistant/data 目录。
