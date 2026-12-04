# 引用网络图

> 生成时间：2026-10-09　数据源：data/papers.jsonl
> 记录数：76　含引用字段（ref_enrich）：0　引用边：0

## 一、引用关系图

> ⚠ 当前 jsonl 中尚无 `ref_enrich` 数据。引用字段由 `daily_rec.py` 的 Phase 4.5 在每日运行时抓取，需累积若干轮后本图才会出现引用边。

## 三、关键词簇共现图（引用数据不足时的兜底视图）

```mermaid
graph LR
  dexterous_hand["灵巧手"] -- 10 --> sensor_array["传感器阵列"]
  hand_control["手控抓取"] --- sensor_array["传感器阵列"]
  dexterous_hand["灵巧手"] --- hand_control["手控抓取"]
  dexterous_hand["灵巧手"] --- tactile_deep_learning["触觉深度学习"]
```

| 簇 A | 簇 B | 共现篇次 |
|---|---|:--:|
| 灵巧手 | 传感器阵列 | 10 |
| 手控抓取 | 传感器阵列 | 1 |
| 灵巧手 | 手控抓取 | 1 |
| 灵巧手 | 触觉深度学习 | 1 |

---

_由 scripts/citation_graph.py 自动生成。_
