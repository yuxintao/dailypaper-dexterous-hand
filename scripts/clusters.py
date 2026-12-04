#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""关键词簇定义：评分过滤、簇命中统计与落盘簇 id 的唯一来源。

拆成独立模块的原因：backfill_jsonl.py / trend.py 需要复用同一套簇定义，
但不应该 import daily_rec.py（它会连带 import search / decompose，
在 CI 缺 anthropic 包或未装依赖时会 ImportError）。
"""
import re

# ============================================================
# 8 个关键词簇的匹配正则（与 criteria.yml 的评价准则对应）
# ============================================================
RELEVANCE_KEYWORDS = [
    # Cluster 1: magnetic tactile / hall effect
    r"magnetic.{0,5}tactile|tactile.{0,5}magnetic|hall.{0,5}effect|hall.{0,5}sensor|magnetic.{0,5}field.{0,5}sens|magnetic.{0,5}localization|magnetic.{0,5}flux",
    # Cluster 2: robot hand / dexterous manipulation
    r"dexterous.{0,5}hand|robot.{0,5}hand|robot.{0,5}finger|prosthetic.{0,5}hand|gripper|manipulator|grasp",
    # Cluster 3: sensor array / tactile skin / e-skin
    r"sensor.{0,5}array|tactile.{0,5}skin|e.{0,2}skin|tactile.{0,5}sens|touch.{0,5}sens|soft.{0,5}sensor|flexible.{0,5}sensor",
    # Cluster 4: tactile deep learning
    r"tactile.{0,5}(deep|learn|neural|CNN|MLP|transformer|GNN)|force.{0,5}estimation.{0,5}(neural|learn|deep)|(neural|deep|learn).{0,5}tactile",
    # Cluster 5: magnetic modeling / dipole / simulation
    r"dipole.{0,5}model|magnetic.{0,5}(forward|inverse|inversion|simulation|FEM|finite.{0,5}element)|COMSOL",
    # Cluster 6: hand control / grasp / tactile servo
    r"impedance.{0,5}control|force.{0,5}control|grasp.{0,5}plan|slip.{0,5}detect|tactile.{0,5}servo|force.{0,5}feedback",
    # Cluster 7: calibration / noise / domain adaptation for sensors
    r"sensor.{0,5}(calibrat|noise|drift|domain.{0,5}adapt|transfer)|self.{0,5}supervised.{0,5}(tactile|touch|sensor)",
    # Cluster 8: novel tactile paradigms
    r"elastic.{0,5}wave.{0,5}tactile|ultrasonic.{0,5}tactile|triboelectric|piezoelectric.{0,5}touch|capacitive.{0,5}tactile|fiber.{0,5}optic.{0,5}tactile",
]

# 与 RELEVANCE_KEYWORDS 一一对应的簇 id（落盘用）
# 注意：第 7 簇在 knowledge_graph.yml 中名为 tactile_simulation（触觉仿真/虚实迁移），
# 但上面的第 7 条正则匹配的是 sensor calibration / noise / domain adaptation，
# 两者语义不同，故此处单独命名为 sensor_calibration，避免落盘数据产生误导。
CLUSTER_IDS = [
    "magnetic_tactile",
    "dexterous_hand",
    "sensor_array",
    "tactile_deep_learning",
    "magnetic_modeling",
    "hand_control",
    "sensor_calibration",
    "novel_tactile",
]


def _match_text(paper: dict) -> str:
    """匹配用文本：标题 + 摘要，小写。"""
    title = paper.get("title", "")
    abstract = paper.get("abstract", "")
    if isinstance(abstract, dict):
        abstract = abstract.get("text", "")
    return (title + " " + str(abstract)).lower()


def is_relevant(paper: dict) -> bool:
    """是否至少命中 1 个关键词簇。"""
    text = _match_text(paper)
    return any(re.search(p, text, re.IGNORECASE) for p in RELEVANCE_KEYWORDS)


def cluster_ids_of(paper: dict) -> list:
    """返回命中的关键词簇 id 列表。"""
    text = _match_text(paper)
    return [cid for cid, pattern in zip(CLUSTER_IDS, RELEVANCE_KEYWORDS)
            if re.search(pattern, text, re.IGNORECASE)]


def count_cluster_hits(paper: dict) -> int:
    """命中簇的数量 0-8。"""
    return len(cluster_ids_of(paper))


if __name__ == "__main__":
    demo = {"title": "Magnetic tactile sensor array for a dexterous robot hand",
            "abstract": {"text": "A hall effect sensor array with deep learning calibration."}}
    print("命中簇：", cluster_ids_of(demo))
    print("命中数：", count_cluster_hits(demo))
