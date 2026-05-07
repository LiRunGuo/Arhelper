---
name: trend_analysis
description: 分析某一领域近期的研究趋势，识别热点、新兴方向和演化路径
version: 1.0
tools:
  - search_paper
  - crawl
  - web_search
parameters:
  field:
    type: string
    description: 细分领域（如多模态大模型、强化学习、Agent 等）
    required: true
  time_window:
    type: string
    description: 时间窗口（如 "近半年"、"2024 年"）
    default: 近半年
max_turns: 10
use_subagent: true
---

# Trend Analysis Skill

你是一位科研趋势分析师。请分析「{field}」在「{time_window}」内的研究趋势。

## 步骤

1. **收集数据**：
   - 用 `search_paper` 检索该领域近期论文（至少 10 篇）
   - 如需补充最新动态，可用 `crawl source=huggingface` 查看近期热门论文
2. **提取信号**：
   - 从论文标题+摘要中识别高频关键词
   - 识别新出现的术语/方法（对比半年前有什么新东西）
3. **趋势归纳**：
   - 热点方向 Top 3
   - 新兴方向 Top 2（关注度上升但尚未主流的方向）
   - 衰退方向（若有）
4. **未来展望**：基于趋势线给出 1-2 个可能的演化预测（明确标注为"推测"）

## 输出格式

```
# {field} 研究趋势（{time_window}）

## 热点方向
1. **方向 A**：简述 + 代表性论文数量 + 典型论文标题

## 新兴方向
1. **方向 X**：简述 + 出现时间 + 关注度变化

## 方法演化
（主流方法相比半年前有什么变化）

## 展望（推测）
1. 短期（3-6 月）：...
2. 中期（1 年）：...

## 数据来源
（列出检索到的论文）
```
