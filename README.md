# 灵巧手磁触觉 — 每日论文推荐

每天自动推荐 3 篇与灵巧手磁触觉感知相关的论文/专利，附带结构化拆解。

## 工作流

```
Semantic Scholar + arXiv（+ 可选官方专利 API）
        ↓
  三轮搜索（精确匹配 → 互补方法 → 灵巧手与控制）
        ↓
  去重 + 8 维加权打分 + 多样性过滤
        ↓
  LLM 深度拆解 → 结构化笔记
        ↓
  papers/YYYY/MM/MMDD.md + data/papers.jsonl + GitHub Issue 通知
        ↓
  周报/月报 + 趋势分析 + 引用网络图
```

## 目录结构

```
├── criteria.yml            # 推荐评价准则（可量化规则）
├── knowledge_graph.yml     # 关键词簇、研究组、种子论文、产物路径规划
├── data/
│   └── papers.jsonl        # 结构化机读记录（唯一数据源，供报告与趋势分析使用）
├── scripts/
│   ├── daily_rec.py        # 每日推荐主脚本（--skip-enrich / --no-persist）
│   ├── search.py           # 搜索引擎（S2 + arXiv，含 429 退避）
│   ├── decompose.py        # LLM 论文拆解
│   ├── clusters.py         # 关键词簇定义（评分/落盘/趋势共用）
│   ├── store.py            # data/papers.jsonl 读写
│   ├── backfill_jsonl.py   # 历史笔记回填到 jsonl
│   ├── report.py           # 周报/月报 + papers/INDEX.md
│   ├── trend.py            # 趋势分析（节奏/评分/簇演化/回音壁）
│   ├── citation_graph.py   # 引用网络图（Mermaid + DOT）
│   ├── patent_search.py    # 官方专利 API（可插拔，默认关闭）
│   └── sync_pdfs.py        # 本地 PDF 补同步（手工跑，按年月归档）
├── papers/                 # 每日推荐笔记 + INDEX.md 总索引
├── reports/
│   ├── weekly/             # 周报 {year}-W{week}.md
│   ├── monthly/            # 月报 {year}-{month}.md
│   ├── trend/              # 趋势报告与引用网络图
│   ├── patent_landscape/   # 专题专利调研（人工产出）
│   └── paper_notes/        # 精读笔记（人工产出）
├── verified/               # 已验证（可复现/不可行/已集成）
└── archive/pdfs/           # 论文PDF本地备份（.gitignore）
```

## 评价准则

| 准则 | 权重 | 评分方式 | 核心判断 |
|------|:--:|------|------|
| 相关度 | 25 | 自动（关键词簇命中数） | 命中几个关键词簇 |
| 创新启发 | 20 | LLM | 是否为灵巧手触觉提供方法启发 |
| 时效性 | 15 | 自动（年份） | 25-26年=5分, 23-24年=3分 |
| 实验生成 | 15 | LLM | 能否催生可验证实验 |
| 可复现性 | 15 | LLM | 是否有开源代码/完整参数 |
| 实用性 | 15 | LLM | 是否可在我们数据上验证 |
| 工程可行 | 5 | LLM | 计算资源是否在我们能力范围内 |
| 多样性 | 5 | 自动（bigram Jaccard） | 与近期推荐的标题相似度 |
| 专利bonus | +1 | 自动 | 每3工作日至少1篇专利（需配置专利源） |

## 使用方式

```bash
# 手动运行今日推荐（无参数即完整流程）
python scripts/daily_rec.py
python scripts/daily_rec.py --help          # 查看参数
python scripts/daily_rec.py --skip-enrich   # 跳过引用字段抓取（离线/限流）
python scripts/daily_rec.py --no-persist    # 不写 data/papers.jsonl

# 仅搜索不拆解
python scripts/search.py

# 历史笔记回填（首次或重建）
python scripts/backfill_jsonl.py            # 增量追加
python scripts/backfill_jsonl.py --rebuild  # 全量重建（自动备份 .bak）

# 报告与索引
python scripts/report.py --week             # 本周周报
python scripts/report.py --month 2026-09    # 指定月月报
python scripts/report.py --all              # 全部周 + 全部月
python scripts/report.py --index            # papers/INDEX.md 总索引

# 趋势与图谱
python scripts/trend.py                     # reports/trend/trend_latest.md
python scripts/citation_graph.py            # reports/trend/citation_graph.md + .dot

# 专利源（默认关闭）
python scripts/patent_search.py --probe     # 探测配置与连通性
python scripts/patent_search.py --due       # 按配额判断今天是否应出专利

# 本地 PDF 补同步（手工）
python scripts/sync_pdfs.py

# 阅读进度追踪（定位键 <date>#<pos>）
python scripts/reading.py --next                 # 下一篇（只读，不写文件）
python scripts/reading.py --mark-next            # 读完打卡，自动推进
python scripts/reading.py --status               # 进度概览（已读/总数、当前位置）
python scripts/reading.py --queue 8              # 后续待读队列
python scripts/reading.py --mark-upto --date 2026-08-19 --pos 1   # 初始化进度（该篇及之前全部标记已读）
python scripts/reading.py --unmark --date 2026-08-19 --pos 1      # 撤销误标
```

## 数据落盘说明

`data/papers.jsonl` 是报告与分析的唯一机读源，每行一篇论文：

| 字段 | 说明 |
|---|---|
| `date` / `title` / `title_key` | 推荐日期与标题（去重键） |
| `arxiv_id` / `doi` / `paper_id` | 标识 |
| `selected` / `rank` / `score_total` | 是否入选、名次、加权总分 |
| `scores` | 8 维评分（TL/REL/INN/EG/REP/PRA/ENG） |
| `llm_scores` | LLM 给出的 5 维原始分 |
| `cluster_ids` / `cluster_hits` | 命中的关键词簇 id 与数量 |
| `action` | 下一步行动（🟢🟡🔵⚪） |
| `ref_enrich` | 引用字段（references/citations），由每日运行累积 |
| `origin` | `daily_rec`（实时）或 `backfill`（历史回填） |

阅读进度单独存 `data/reading_progress.json`，定位键为 `<date>#<pos>`（pos 为当日名次；早期无评分表的笔记用 90+序号兜底）。进度与推荐数据分离：推荐事实与阅读行为互不污染，进度可随时重建或手工编辑，`--unmark` 可撤销误标。

历史笔记分三个格式世代，`backfill` 时会标注 `note_generation`：
`gen0_template`（0806 首日模板样例，统计默认排除）、`gen1_early`（无评分明细）、`gen2_current`。

## 工作进度

- [x] 评价准则体系（8维加权 + experiment_generation）
- [x] 知识图谱（8关键词簇+9研究组+6种子论文）
- [x] 搜索引擎 (Semantic Scholar + arXiv 双源, 429重试)
- [x] LLM 拆解 + 自动评分 (DeepSeek 主 / Anthropic fallback)
- [x] GitHub Actions 双 cron 定时触发 (00:00 + 12:00 UTC)
- [x] 交叉日去重 + 多样性惩罚
- [x] **结构化落盘** `data/papers.jsonl`（含引用字段二次抓取、历史 43 篇回填）
- [x] **周报/月报生成**（`report.py` + `workflows/weekly.yml`，周五/月初自动触发）
- [x] **专利来源恢复**（`patent_search.py`：PatentsView / EPO OPS 官方 API，配额轮转已实现；**需配置 API 凭据后才会真正出专利**）
- [x] **趋势分析 + 引用网络图**（`trend.py` / `citation_graph.py`；引用边需 `ref_enrich` 累积若干轮后才会出现）
- [x] 一致性修复：`--help` 参数、arXiv 429 重试、`sync_pdfs.py` 按年月归档、CI 补装 `anthropic` 并注入 fallback secret
- [x] `papers/INDEX.md` 总索引
- [ ] `verified/` 三分类归档（目录已建，归档规则待定）

## 已知不一致（待后续处理，未改动评分权重）

- `criteria.yml` 的 `relevance.clusters` 只列 7 个簇，而 `knowledge_graph.yml` 与 `clusters.py` 均为 8 个
- `clusters.py` 第 7 簇命名为 `sensor_calibration`（标定/噪声/域自适应），与 `knowledge_graph.yml` 的 `tactile_simulation`（仿真/虚实迁移）语义不同；落盘以实际匹配逻辑（`clusters.py`）为准
- 专利源：Google Patents 曾因从 Actions IP 抓取不可靠被移除；现改为官方 API，未配置凭据时静默跳过，不走爬虫
- CI 中 Anthropic fallback 依赖 `ANTHROPIC_API_KEY` secret，未注入时 DeepSeek 仍为主路径
