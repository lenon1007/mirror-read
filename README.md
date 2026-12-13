# mirror-read（知行共读）

**Turn your daily AI coding/research sessions (Claude Code, Codex, OpenClaw, T3 Code) and personal chat reflections into a biweekly Dual-Track reading prescription — compiled into star-badged Four-in-One E-Ink Omnibus EPUBs and silently organized into your WeRead (`微信读书`) bookshelf.**

[中文说明](#中文说明) · [致谢](#致谢) · [English Overview](#english-overview) · [Acknowledgements](#acknowledgements)

---

## 中文说明

### 为什么做这个工具

我们想靠读书提升自己，最常卡在两件事上：
1. **不知道此刻该读哪一本**：畅销榜和通用书单跟自己眼下的困惑脱节；而每天与各种 AI Agent 的高频对话（外加日常聊天里的真实感慨），其实像一面极诚实的镜子，完整记录了你最近两周正在攻坚的难题、反复踩中的思维盲区与心性起伏。
2. **重磅好书“放进书架吃灰”或“在电纸书/小屏手机上难啃”**：动辄二三十万字的思想经典，直接硬啃容易半途而废；只看网上的干瘪书评又丢掉了原书的推演血肉。

`mirror-read` 把**「观察近 14 天会话镜鉴 → 双轨选书（修“道” + 启“术”）→ 全书精读拆书与逐章标星 → 编译电纸书友好的四合一合订本 EPUB → 自动上传微信读书并零打扰归入『本周荐书』分组」**串成了一条开箱即用的自动化流水线（同时内置 Claude Code / Codex / OpenClaw / Antigravity 通用 Skill，一句话即可随时手动触发）。

```
近 14 天真实语料镜鉴（全只读 + 自动脱敏密钥/口令/手机号）
 ├── 本机/多机 AI 会话：Claude Code · Codex · OpenClaw · T3 Code（支持休眠机网盘离线缓存）
 ├── 近期在研文档标题：Obsidian / 本地研究库新增与修改文件
 └── 可选微信本人发言：经 wuuud 只读提取本人原创探讨与人生感悟（滤除转发快讯与电商链接）
        │
        ▼
  双轨选书引擎（每两周 7~8 本，自动剔除已读与往期已推台账）
  ├── 【主轨 · 修“道”深读 · 2 本保底 + 0/1 本弹性触发】（中文版豆瓣 ≥ 8.0）
  │     ├─ 槽位 1（必出）：决策心法 / 认知偏差 / 博弈心理（向内修反省心智，如《超越智商》）
  │     ├─ 槽位 2（必出）：客观世界规律 / 复杂系统 / 科学认识论（向外看演化底牌，如《复杂》）
  │     └─ 槽位 3（按需 0/1 本 · 人生哲思席）：仅当近 14 天出现鲜明非业务人生感悟时激活（如《非对称风险》），绝不硬凑
  │          │
  │          ▼  结合 ljg-book 全书精读校验 + build_omnibus_epub 编译器
  │     产出《书名（共读标星版）.epub》四合一电纸书合订本（≤ 3.9 MB）：
  │       ① 为什么推荐这本书给你（直映你近 14 天的具体提问与盲区，零报幕、小屏满宽零缩进）
  │       ② 全书拆书 · 15 分钟认知重演（保留原书血肉与推演转折，先通览全局再决定深啃哪几章）
  │       ③ 目录结构与逐章摘要（每章标注【★必读】/【☆选读】/【可略】）
  │       ④ 原书完整正文（自动剔除正文死目录页，目录 toc.ncx 与每章正文大标题同步加盖星级烙印，超体积插图自动 8-bit 灰度瘦身）
  │
  └── 【副轨 · 启“术”闲读/听书 · 固定 5 本】（中文版豆瓣 ≥ 8.0，实时核验微信读书在架 & 会员免费）
        └─ 1:1 咬合你过去 14 天真实在做的具体项目/主题：优先公司传记、牛人传记、产业史、实战访谈，严禁教材与技术教程
        │
        ▼
  微信读书 & 多端墨水屏电纸书全自动交付（掌阅 Smart / 文石 Boox / 大我 HiBreak 彩墨手机 / iPad 同步即看）
  ├── 上传与加书架：支持 Playwright 本机持久化浏览器直传（单机零云主机依赖）/ cloud-agent-relay 云浏览器 / 纯本地输出
  └── macOS 零抢占双分组轮换（WeReadRotator.app）：
        纯后台静默拉起 WeRead.app（isActive=false 不弹窗、不抢焦点、不动鼠标）
        → 上期「本周荐书」整批归入「历史荐书」（常驻《往期荐书台账.epub》防空夹自动解散）
        → 本期 7~8 本新书统一移入「本周荐书」 → 自动发送 quit 彻底关闭退出 WeRead.app
```

---

### 核心设计亮点

1. **先“道”后“术”的双轨配比，拒绝凑数**：
   - 主轨不只解决眼前具体技术问题，而是往下挖一层，瞄准提问背后暴露出来的思维方法、概率直觉与世界观底色；同时为非业务的压力、自由、时间与家庭教育感悟留出**弹性第 3 席（`2 + 0/1`）**——有真感悟才出，没感悟绝不拿鸡汤硬凑。
   - 副轨 5 本要求每一本都必须指得出你这两周具体在推进的哪项工作（例如正在看半导体存储周期就配产业枭雄传记，正在做配对风控就配《战胜一切市场的人》），并实时请求微信读书接口确认 `soldout == 0`（未下架）与会员免费可读 + App AI 听书，方便通勤散步随时翻阅或听书。
2. **专为墨水屏与小屏阅读器打磨的「v4 共读标星版」合订本**：
   - 在大我 HiBreak Pro C 这类小尺寸彩墨手机和 10.3 寸电纸书（如掌阅 Smart X3 Pro）上实机调优：前置导读与逐章摘要剔除一切多层列表与引用块缩进，确保小屏单页可读字数最大化。
   - 剔除原书里点按无响应的静态 HTML 死目录页；把 `【★必读】`、`【☆选读】`、`【可略】` 同时烙进 EPUB 原生跳转目录（`toc.ncx`）和每一章的正文大标题——既能点目录一键直跳核心必读章，翻正文时抬头也能一眼看清当前章节权重。
3. **纯后台零打扰书架管理（`WeReadRotator.app`）**：
   - 微信读书网页版支持传书与加书架，但不开放书架文件夹分组接口。本项目附带一个百余行 Swift 编写的无界面 `LSUIElement` 后台小程序：平时微信读书桌面端保持完全关闭，换书时以 `open -g -a` 在后台静默拉起（全程 `isActive=false` 绝不抢占你正在打字的窗口、绝不移动鼠标），完成「本周荐书 → 历史荐书」轮换后自动退出进程。

---

### 快速上手（3 分钟跑通）

#### 1. 克隆并一键安装

```bash
git clone https://github.com/lenon1007/mirror-read.git ~/mirror-read
cd ~/mirror-read

# 一键安装：
# 1) 创建 venv 并链接 ~/.local/bin/mirror-read
# 2) 在 macOS 编译后台静默归组组件 WeReadRotator.app
# 3) 自动挂载 mirror-read Skill，并从上游拉取安装李继刚老师的 ljg-book 拆书技能（若已安装则自动复用，传 --update-ljg-book 可同步上游最新版）
# 4) 如需单机通过本机浏览器自动上传微信读书，加上 --with-playwright
bash install.sh --with-playwright
```

> **可选**：若本机安装了 [`bun`](https://bun.sh)，拆书环节还会自动调用 `ljg-book` 自带的 `validate_note.ts` 对全书覆盖度与冷读结构做机械质检。

#### 2. 初始化配置与首次登录授权

```bash
# 生成 ~/.config/mirror-read/config.yaml 与 ~/Documents/MirrorRead/{书库,拆书,电纸书,共读档案,书架状态.yaml}
mirror-read init

# （单机 Playwright 模式）扫码一次保存微信读书网页版登录态
mirror-read login-weread

# （macOS 自动分组）从 Mac App Store 安装并扫码登录一次微信读书客户端后，触发一次辅助功能授权并在「系统设置 → 隐私与安全性 → 辅助功能」勾选 WeReadRotator：
/usr/bin/open -W -g -a ~/Applications/WeReadRotator.app --args --prompt-ax check-ax
```

#### 3. 两种使用方式

**方式一：在 Claude Code / Codex / OpenClaw / Antigravity 对话里直接说（最省心，零额外配置）**

安装脚本已将 [`skill/mirror-read/SKILL.md`](./skill/mirror-read/SKILL.md) 挂载进你的 Agent 技能目录，直接在任意会话里对 Agent 说：
- *“帮我跑一期双周共读荐书”*
- *“帮我把 `~/Downloads/某某书.epub` 按共读标星版拆完传进我的微信读书本周荐书”*

**方式二：命令行与双周全自动排程（例如挂在常开 Mac mini 上每周五凌晨 03:00 自动换书）**

编辑 `~/.config/mirror-read/config.yaml`（参考 [`config.example.yaml`](./config.example.yaml)），可按需配置工作文档扫描目录、多机 SSH / 网盘离线会话缓存、主轨原书获取命令钩子（如自定义 CLI 下书脚本或本地 Calibre 书库检索脚本）以及飞书/Slack Webhook 通知，然后运行：

```bash
# 手动立即执行一期完整流水线
mirror-read run --force

# 交给 launchd 定时调用（未满 14 天自动秒级跳过，满 14 天自动换书并推送通知）
# 模板见 macos/launchd/com.mirror-read.biweekly.plist.example
mirror-read run
```

---

### 常用独立子命令（可单独拆出来当工具用）

```bash
# 1. 仅抽取并清洗脱敏近 14 天本机（及已配置远端）的 AI 提问与文档变更
mirror-read collect --days 14 --out-dir /tmp/my_14d_mirror

# 2. 批量核验一组书在微信读书是否在架（soldout==0）及是否会员免费可读
mirror-read verify-weread "芯片战争" "战胜一切市场的人" "码书"

# 3. 把任意一本现成 EPUB + 三篇导读/拆书/摘要 Markdown 编译成 ≤3.9MB 的 v4 双标星合订本
mirror-read extract-epub --epub ./orig.epub --out-dir /tmp/book_work
mirror-read build-omnibus \
  --orig-epub ./orig.epub \
  --title "超越智商" \
  --why-md ./why.md \
  --book-md ./breakdown.md \
  --toc-md ./toc_digest.md \
  --ratings-json ./ratings.json \
  --out-omnibus ./合订本_超越智商.epub

# 4. 纯后台零抢占把上一期「本周荐书」归入「历史荐书」，并把新书移入「本周荐书」后自动退出微信读书
mirror-read rotate-shelf "超越智商（共读标星版）" "复杂（共读标星版）" "芯片战争"
```

---

### 致谢

特别感谢 **李继刚（[@lijigang](https://github.com/lijigang)）** 开源的 **[`lijigang/ljg-skills`](https://github.com/lijigang/ljg-skills)**（MIT License），尤其是其中的 **`ljg-book`** 拆书技能与结构/覆盖度校验设计（`validate_note.ts`）。

`mirror-read` 主轨合订本里的核心第二部分「全书拆书 · 15 分钟认知重演」，直接站在 `ljg-book` 的方法论肩膀上——拒绝把一本好书压扁成几条干瘪的万能鸡汤，而是保留原书的具体实验、人物血肉、线索交织与推演转折，让你在 15 分钟内先完成一次高质量的全书认知重演，再带着全局视野按 `【★必读】`/`【☆选读】`/`【可略】` 路标去啃原书正文。`install.sh` 会在安装时自动从李继刚老师的上游仓库拉取最新的 `ljg-book` 技能并保留原始 MIT 许可证声明。

---

## English Overview

`mirror-read` is an open-source personal reading companion and e-ink publishing pipeline for heavy users of AI coding & research agents (**Claude Code**, **Codex**, **OpenClaw**, **T3 Code / Antigravity**).

Instead of generic bestseller lists, `mirror-read` mines your own past 14 days of read-only AI prompts, workspace research notes, and optional self-authored chat reflections (with automatic redaction of API keys, passwords, tokens, and phone numbers) to recommend **7–8 books every two weeks** across two complementary tracks:

- **Main Track ("Mental Models & Worldview" · `2 + 0/1` books)**:
  - **Slot 1**: Decision mindset, cognitive bias & probabilistic discipline.
  - **Slot 2**: Objective laws, complex systems & scientific epistemology.
  - **Slot 3 (Dynamic `0/1` Life & Philosophy Seat)**: Triggered *only* when recent reflections surface genuine non-work existential themes (stress, freedom, time, parenting); never padded with filler.
  - Each Main-Track book is full-text analyzed (integrating [`ljg-book`](https://github.com/lijigang/ljg-skills)) and compiled into a **`<= 3.9 MB` v4 Star-Badged Four-in-One E-Ink Omnibus EPUB** containing: *(1) Why This Book Mirrors Your Past 14 Days*, *(2) 15-Minute Whole-Book Cognitive Replay*, *(3) Chapter-by-Chapter Digest*, and *(4) Full Original Book* with dead HTML TOC pages stripped and `【★必读】`/`【☆选读】`/`【可略】` stamped synchronously onto both `toc.ncx` and in-body chapter headings.
- **Secondary Track ("Tactical Biographies & Industry Histories" · `5` books)**:
  - Strictly 1:1 matched to concrete projects you worked on in the past 14 days (company/founder biographies, industry histories, practitioner interviews — zero textbooks), verified live against WeRead's catalog API (`soldout == 0` & Member-Free status).

Delivered straight to **WeRead (`微信读书`)** (via local persistent Playwright Chromium, optional [`cloud-agent-relay`](https://github.com/lenon1007/cloud-agent-relay), or `local-only` EPUB folder) and silently rotated between **`本周荐书` (This Week)** and **`历史荐书` (Archive)** folders on macOS via a zero-focus-theft background `LSUIElement` helper (`WeReadRotator.app`), syncing effortlessly to all your e-ink devices.

## Acknowledgements

Special thanks to **Li Jigang ([@lijigang](https://github.com/lijigang))** for open-sourcing **[`lijigang/ljg-skills`](https://github.com/lijigang/ljg-skills)** under the MIT License — in particular the **`ljg-book`** whole-book decomposition skill and its structural/coverage validator (`validate_note.ts`).

The *"15-Minute Whole-Book Cognitive Replay"* inside `mirror-read`'s Four-in-One E-Ink Omnibus builds directly upon `ljg-book` (automatically fetched from upstream during `bash install.sh` with its original MIT license preserved), keeping each book's concrete evidence, narrative threads, and intellectual turning points alive instead of flattening books into generic bullet-point summaries.

## License

[MIT](./LICENSE) © 2026 lenon1007
