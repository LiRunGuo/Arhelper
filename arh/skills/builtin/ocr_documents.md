---
name: ocr_documents
description: PDF/扫描文档的文字提取 —— 文本型 PDF 用 pymupdf，扫描件用 marker-pdf 做 OCR。
version: "1.0"
tools:
  - exec
  - read_file
  - write_file
parameters:
  path:
    type: string
    description: PDF 文件绝对路径，或 URL
    required: true
  output:
    type: string
    description: 提取后的 markdown/txt 输出路径（默认同目录 同名 .md）
    required: false
  mode:
    type: string
    enum: [auto, pymupdf, marker, web_extract]
    default: auto
    description: 提取策略；auto 会先试 pymupdf，失败再 marker
  pages:
    type: string
    description: （可选）页码范围，如 "1-10" / "1,3,5"
    required: false
max_turns: 8
use_subagent: true
---

# OCR & Documents Extraction Skill

从 PDF 文档 `{path}` 提取文字内容。

## 策略选择（auto 模式）

### 1. 如果 `{path}` 是 URL
→ 用 `exec curl -o /tmp/doc.pdf "{path}"` 下载到本地，再处理。
→ 或者直接 `exec python3 -c "import urllib.request; urllib.request.urlretrieve(url, '/tmp/doc.pdf')"`

### 2. 文本型 PDF（优先）

**用 pymupdf**（轻量、快、不需要模型）：

```bash
python3 -c "
import fitz  # pymupdf
doc = fitz.open('{path}')
out = []
for i, page in enumerate(doc):
    text = page.get_text()
    out.append(f'## Page {i+1}\n\n{text}\n')
print('\n'.join(out))
" > {output}
```

若 `pymupdf` 未装：`exec {python} -m pip install pymupdf --quiet`（注意用启动时探测到的 python 绝对路径）

### 3. 扫描件 / 图像 PDF

pymupdf 产出几乎为空或只有页眉 → 改用 **marker-pdf** 做 OCR：

```bash
python3 -m marker.scripts.convert_single {path} --output_dir /tmp/marker_out/
```

若 marker 未装：`pip install marker-pdf`（注意 marker 较大，需先确认 GPU/CPU 可用）

### 4. 远程 URL 简单情况

对 arxiv / 网页文章：ARH 已有 `web_fetch` 工具直接调：

```
web_fetch(url="https://arxiv.org/pdf/2402.03300")
```

## 页码选择

如用户指定了 `{pages}`（如 "1-10"），只提取这些页，不要全文提取。

## 输出格式

保存到 `{output}`（默认 `{path}` 去 .pdf 加 .md）：

```markdown
# <文档标题>

**来源**: {path}
**提取方式**: pymupdf / marker / web_extract
**页数**: X

## Page 1
...

## Page 2
...
```

## 验证

提取完成后，`read_file` 读一下输出，**确认不是空文件**：
- < 100 字 → 可能是扫描件，换 marker 重试
- 乱码 → 可能是非 UTF-8 编码 PDF，报告失败给用户

## 禁止

- 不要对超过 100 页的 PDF 全文提取而不分页（会爆 context）
- 不要假装读到内容 —— 提取失败就说失败，建议用户换工具
- 不要对加密 PDF 硬上 OCR —— 先报错让用户提供密码
