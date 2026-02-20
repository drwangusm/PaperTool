# PaperTool - 科研论文搜索下载工具

支持OA（开放获取）和非OA（传统出版商）论文的检索与下载工具。

## 功能特性

### 🔍 搜索功能
- **OA论文搜索**: 使用 OpenAlex + arXiv 检索完全开放获取的论文
- **非OA出版商搜索**: 使用 CrossRef + Semantic Scholar 检索传统出版商的论文
- **支持的主要出版商**:
  - Elsevier (ScienceDirect)
  - Springer
  - Wiley
  - IEEE
  - ACM
  - ACS (美国化学学会)
  - APS (美国物理学会)
  - Nature
  - Science
  - Taylor & Francis
  - SAGE
  - Oxford University Press
  - Cambridge University Press

### 📊 数据字段
- 基础信息: 标题、作者、年份、期刊/会议
- DOI、arXiv ID
- **出版商信息**: 出版商名称、类别、访问类型
- **期刊详情**: 期刊名、卷号、期号、页码
- 下载状态、PDF路径

### 💻 使用方式
- **命令行界面**: 支持脚本化批量操作
- **图形界面**: PyQt5 GUI，直观易用

## 安装依赖

```bash
pip install -r requirements.txt
```

## 快速开始

### 命令行使用

```bash
# 1. 搜索OA论文（默认模式）
python open_oa_paper_tool_patched.py mine --query "machine learning" --year-from 2020

# 2. 搜索非OA出版商论文
python open_oa_paper_tool_patched.py mine --query "deep learning" --non-oa --max 200

# 3. 搜索特定出版商
python open_oa_paper_tool_patched.py mine --query "computer vision" --non-oa --publishers Elsevier Springer

# 4. 列出所有支持的出版商
python open_oa_paper_tool_patched.py mine --list-publishers

# 5. 一键搜索并下载
python open_oa_paper_tool_patched.py oneclick --query "nlp" --outdir ./pdfs

# 6. 仅下载CSV中的PDF
python open_oa_paper_tool_patched.py download --csv papers_ranked.csv --outdir ./pdfs
```

### GUI界面

```bash
python ooa_tool_gui.py
```

## 命令行参数说明

### mine 子命令
- `--query`: 搜索关键词（可多个）
- `--year-from`: 起始年份
- `--year-to`: 截止年份
- `--max`: 每个源最大结果数（默认120）
- `--top`: 最终保留的最大结果数（默认600）
- `--csv`: 输出CSV文件路径
- `--non-oa`: 启用非OA出版商搜索模式
- `--publishers`: 指定出版商（如：Elsevier Springer IEEE）
- `--list-publishers`: 列出所有支持的非OA出版商

### download 子命令
- `--csv`: 输入CSV文件路径
- `--outdir`: PDF输出目录
- `--rate`: 下载速率限制（请求/秒，默认1.0）
- `--start`: 起始行号
- `--end`: 结束行号
- `--overwrite`: 覆盖已存在的文件
- `--retry-failed`: 仅重试之前失败的下载

### oneclick 子命令
包含 mine 和 download 的所有参数

## GUI界面说明

1. **查询与基础参数**
   - 输入关键词（用逗号分隔）
   - 设置年份范围
   - 选择搜索模式：OA论文 或 非OA出版商
   - 非OA模式下可指定出版商筛选

2. **输出设置**
   - CSV文件路径
   - PDF下载目录
   - 下载范围（start/end）

3. **操作按钮**
   - 🔎 仅检索（mine）
   - ⏬ 检索+下载（oneclick）
   - 📥 范围下载（download）

4. **CSV预览**
   - 可搜索过滤
   - 显示出版商、访问类型等信息
   - 双击可打开网页

## CSV字段说明

| 字段 | 说明 |
|------|------|
| rank | 排名序号 |
| title | 论文标题 |
| authors | 作者列表 |
| year | 发表年份 |
| venue | 会议/期刊名称 |
| doi | DOI号 |
| arxiv_id | arXiv ID |
| source | 数据来源 |
| is_oa | 是否为OA（1=是，0=否）|
| publisher | 出版商名称 |
| publisher_category | 出版商类别（主要出版商/学术协会/大学出版社）|
| access_type | 访问类型（open_access/hybrid/non_oa）|
| journal_name | 期刊名称 |
| volume | 卷号 |
| issue | 期号 |
| pages | 页码 |
| download_status | 下载状态 |
| pdf_path | PDF文件路径 |

## 注意事项

1. **非OA论文**: 检索到的非OA论文通常需要机构访问权限才能下载全文
2. **API限制**: CrossRef和Semantic Scholar有速率限制，工具已内置延迟机制
3. **PDF下载**: 工具会尝试从多个来源解析PDF链接，但不保证所有论文都能成功下载

## 许可证

MIT License
