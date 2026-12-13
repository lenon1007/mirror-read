---
name: mirror-read
description: "基于近 14 天 AI Agent 会话与聊天感悟镜鉴的双轨荐书（主轨修‘道’ v4 四合一标星合订本 + 副轨启‘术’传记/产业史）与微信读书电纸书自动归组技能。触发词：双周荐书、共读荐书、给我推荐几本书、mirror-read、把这本书做成共读标星版传微信读书。"
---

# mirror-read — 知行共读 · 双轨荐书与微信读书电纸书交付

通过回看用户过去 14 天与 AI 交互的真实问题、在研文档（及可选的本人聊天感悟），建立“知行镜鉴”书单，并将重磅书编译为专为**微信读书 + 墨水屏电纸书 / 小屏彩墨手机**打磨的 **v4 四合一共读标星版 EPUB**，自动上传并静默归入微信读书「本周荐书」分组。

## 两种触发场景

### 场景 A：完整跑一期双轨荐书（7~8 本：主轨 2+0/1 本 + 副轨 5 本）

1. **抽取近 14 天语料**：
   ```bash
   mirror-read collect --days 14 --out-dir /tmp/mirror_read_14d
   ```
   读取 `/tmp/mirror_read_14d/cleaned_prompts.md`、`recent_workspace_files.txt`、`wechat_self_talks.md`（若启用）以及数据目录下的 `书架状态.yaml`（排除已读与往期已推书目）。

2. **按双轨铁律拟定书单**：
   - **主轨（修“道”深读 · 2 本保底 + 0/1 本弹性触发，简体中文版豆瓣 ≥ 8.0）**：
     - **槽位 1（必出）**：决策心法 / 认知偏差 / 博弈心理（如《超越智商》）
     - **槽位 2（必出）**：客观世界演化规律 / 复杂系统 / 科学认识论（如《复杂》《无穷的开始》）
     - **槽位 3（按需触发「人生哲思席」，0 或 1 本）**：**仅当**近 14 天语料中确实出现独立于具体业务之外的人生感悟、压力与自由、时间感怀、家庭育儿或处世心性母题时激活（如《非对称风险》、塞内加、蒙田）；若无则严禁硬凑，只出 2 本。
   - **副轨（启“术”闲读/听书 · 固定 5 本，简体中文版豆瓣 ≥ 8.0）**：
     - 每一本必须 **1:1 咬合**过去 14 天用户具体在推进的项目或主题；优先**公司传记、产业人物传记、产业博弈史、顶尖实战者访谈**，严禁推荐教科书、工程手册或编程/金工教程。
     - 调用 `mirror-read verify-weread "<书名1>" "<书名2>" ...` 逐本核验微信读书在架（`soldout == 0`，优先会员免费 `memberFree == true`）。

3. **逐本编译主轨 v4 共读标星版 EPUB**：
   - 准备好原书 EPUB 后，提取完整纯文本与 OPF 章节路径：
     ```bash
     mirror-read extract-epub --epub "<原书.epub>" --out-dir /tmp/mr_book
     ```
   - 通读 `/tmp/mr_book/full_book.txt`，产出三份前置 Markdown：
     1. **全书拆书稿**：读取并遵循李继刚开源的 [`ljg-book`](https://github.com/lijigang/ljg-skills) 技能（`install.sh` 已自动从上游拉取安装，详见同级技能目录 `ljg-book/SKILL.md` 与 `ljg-book/references/coverage-map.md`；若本机装有 `bun`，运行 `bun <skills_dir>/ljg-book/scripts/validate_note.ts <拆书稿.md> --coverage <coverage.md>` 校验至 `"ok": true`）。
     2. **小屏电纸书排版铁律**：`为什么推荐给你.md` 与 `目录结构与逐章摘要.md` 禁止写任何流程报幕说明，禁止使用 `- ` / `1. ` / `> ` 列表或引用缩进，全部用顶格满宽自然段，每章标题明确标上 `【★必读】`/`【☆选读】`/`【可略】`。
   - 生成 `/tmp/mr_book/ratings.json`（将 `spine.json` 中的 `href_rel_to_opf` 映射为 `"【★必读】"` / `"【☆选读】"` / `"【可略】"`），编译合订本：
     ```bash
     mirror-read build-omnibus \
       --orig-epub "<原书.epub>" \
       --title "<简短书名>" \
       --why-md "<书名>_为什么推荐给你.md" \
       --book-md "<时间戳>--拆书-<书名>__book.md" \
       --toc-md "<书名>_目录结构与逐章摘要.md" \
       --ratings-json /tmp/mr_book/ratings.json \
       --out-omnibus "<数据目录>/电纸书/合订本_<书名>（拆书导读+全书原文）.epub"
     ```

4. **自动上传微信读书并静默归组**：
   ```bash
   mirror-read deliver-weread \
     --epub "<合订本1.epub>" --epub "<合订本2.epub>" \
     --secondary-keyword "<副轨1>" ... --secondary-keyword "<副轨5>"

   mirror-read rotate-shelf "<主轨1>（共读标星版）" "<主轨2>（共读标星版）" "<副轨1>" ... "<副轨5>"
   ```
   更新 `书架状态.yaml` 并运行 `mirror-read build-ledger`。

### 场景 B：单点把某本指定书做成「共读标星版」传入微信读书

当用户直接指定一本书（例如*“帮我把《XXX》按共读标星版拆完传进微信读书”*）时，直接执行上面第 3 步提取全文、撰写个性化导读+拆书+逐章标星摘要、编译 `《书名（共读标星版）.epub》`，调用 `mirror-read deliver-weread --epub ...` 上传并归入「本周荐书」。
