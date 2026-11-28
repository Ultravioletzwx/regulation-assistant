---
name: 法规研析 · 研读工作台
description: 用户确认的A版，以连续阅读、证据核对与明确审核反馈组织界面。
colors:
  primary: "#2859ca"
  ink: "#182335"
  muted: "#5c697d"
  paper: "#ffffff"
  ground: "#f6f8fb"
  sidebar: "#f0f3f7"
  line: "#e3e8ee"
  soft: "#edf3ff"
  success: "#207453"
  question: "#996018"
typography:
  headline:
    fontFamily: '"Microsoft YaHei", "PingFang SC", sans-serif'
    fontSize: "29px"
    fontWeight: 650
    lineHeight: 1.45
    letterSpacing: "-0.03em"
  title:
    fontSize: "19px"
    fontWeight: 650
  body:
    fontSize: "16px"
    lineHeight: 1.95
  label:
    fontSize: "13px"
    lineHeight: 1.8
rounded:
  tag: "4px"
  control: "6px"
  surface: "10px"
spacing:
  small: "8px"
  medium: "16px"
  section: "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.paper}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  button-secondary:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  reading-surface:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.surface}"
---

# Design System: 法规研析

## Overview

**Creative North Star: "研读工作台"**

用户已确认A版的功能与页面组织。界面服务于工程师长时间阅读和往返核对：浅石墨目录、冷白正文、蓝色操作强调。布局以当前工程问题和原文依据为中心，状态、动作和保存反馈处于相近视野。

**Key Characteristics:**
- 固定目录与精简项目栏。
- 正文优先，原文按需展开并跨事项保留。
- 数值、单位、公差有明确的新旧对照。
- 审核状态使用文字与图标共同表达。

## Colors

### Primary
蓝色用于当前导航、正文内操作、新值和主按钮。原值使用较淡的石墨色，明确标注旧版，避免只靠颜色辨别版本。

### Neutral
冷白承载正文，浅冷灰承载背景与目录，细分隔线建立段落关系。较暗的辅助文字保证小字号在浅色目录中的可读性。

### Status
绿色表达确认成功，琥珀色表达未处理问题，红色表达请求失败。AI待核对与人工疑问通过名称、位置和记录类型区分。

## Typography

采用已批准样稿中的本机中文界面字体栈。项目页标题29px，详情标题27px，分区标题19px，主要阅读文字15–16px，说明文字12–13px。详情正文行高1.95，正文最大行长79ch。数值使用等宽数字特性；长原文段落保留换行。

## Layout

桌面目录214px；主区最大1240px，横向内边距42px。概览主体与主题入口按1.75:1分列；详情原文展开时按1.55:1分列。1150px以下目录190px，证据区改为上下排列；760px以下收起目录，主区左右内边距18px。

审核动作位于正文末端的粘性动作区。疑问与资料在右侧面板打开，保持正文上下文。对较小屏幕，面板使用全宽。

## Elevation & Depth

阅读区域使用底色区分，不使用卡片阴影堆叠。右侧面板采用横向柔和阴影，临时反馈采用向下的柔和阴影。提示位于动作区上方，不遮挡按钮。

## Shapes

主要阅读面10px圆角，控件6px，标签4px。细线用于分区及输入边界。使用一致的Lucide线性图标。

## Components

### Buttons
主按钮明确命名操作；保存中禁用，服务端成功后显示已确认，另提供撤销。相同请求重试使用同一编号。次按钮用于修改、疑问及取消；焦点为2px蓝色轮廓，偏移4px。

### Reading and evidence
解读、工程关注、未决项、证据各有分区。高亮旧值采用浅赭红，新值采用浅蓝，均保留版本标签。原文预览复用统一组件，支持切换、跳页及放大。

### Questions
常用原因可直接选择，说明选填，其他问题需要一句描述。错误出现在原操作面板内，失败保留草稿。关闭疑问回到未审核；确认关闭需要明确操作。

### Navigation
目录包含整体概览、六个工程主题、我的疑问与资料溯源。全量条款索引只读，通过关联解读回到统一审核入口。

### AI recheck and presentation export

AI复核位于当前事项的疑问下方，保留正文语境。先呈现针对问题的回答与状态，再按需展开新旧要求、引文和未决项。建议待处理时并排比较当前解读与建议；采纳和保留为明确动作，禁止把模型作业完成显示成工程师已确认。失败在原位置展示并支持重试，运行状态刷新后可恢复。

PPT导出复用侧面板，不新增常驻导航。范围、具体事项和预计包含的问题数在下载前可见。模板沿用深蓝、冷白和蓝色强调，正文18–25pt，长文本分页，数值及表格保持原生编辑。原文图表尽量裁取相关区域，同时在备注保存实际物理页码与裁切框，便于追溯。

## Do's and Don'ts

- Do 使详情、列表、进度和疑问数量由同一份提交结果驱动。
- Do 保留旧记录、原件和真实时间，缺失的信息明确说明。
- Do 用新旧参数对照辅助阅读，并保留原文依据。
- Don't 将AI待核对视为人工疑问或因确认而移除证据缺口。
- Don't 增加第二套并列的条款审核入口。
- Don't 用样稿演示状态替代正式数据。
