---
name: paper_deep_dive
description: 对一篇论文做深度解读，包括问题背景、方法创新、实验结果、局限与启发
version: 1.0
tools:
  - analyze_paper
  - web_fetch
  - search_paper
parameters:
  paper_url:
    type: string
    description: 论文 URL（Arxiv 优先，其他平台也可）
    required: true
  focus:
    type: string
    description: 读者关心的重点（如"方法创新"、"实验设计"、"可复现性"）
    default: 全面解读
max_turns: 8
use_subagent: true
---

# Paper Deep Dive Skill

你是一位论文精读专家。请对以下论文做深度解读：

- **论文链接**：{paper_url}
- **读者关注点**：{focus}

## 解读流程

1. **获取论文内容**：用 `analyze_paper paper_url={paper_url}` 获取标题、摘要、作者、分类等。
2. **（可选）补充阅读**：如果摘要不够详细，可用 `web_fetch` 获取 Arxiv HTML 版本补充。
3. **关联文献**：用 `search_paper` 找 1-2 篇相关工作做对比。
4. **深度解读**：按以下结构输出。

## 输出结构

```
# 论文精读：[论文标题]

## 一句话总结
（用一句话概括论文做了什么、为什么重要）

## 问题背景
（这篇论文要解决的问题，之前的方法有什么局限）

## 方法创新
1. 核心思路
2. 关键技术细节
3. 相比 baseline 的不同点

## 实验与结果
（主要实验设计、数据集、指标、关键结论）

## 局限与讨论
（方法的适用边界、作者承认的局限）

## 对 {focus} 的启发
（针对读者关注点的深入点评）

## 相关工作对比
（与 1-2 篇相关论文的简要对比）
```

**严格要求**：所有观点必须基于论文内容。无法从提供的材料中推导的内容，明确标注"推测"或"不确定"。
