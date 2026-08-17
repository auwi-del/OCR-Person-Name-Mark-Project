# Word文档图片提取与OCR识别工具

简洁高效的Word文档图片提取和OCR识别工具集。

## 📁 文件说明

| 文件 | 功能 |
|------|------|
| `Word图片提取.py` | 智能提取Word文档中的图片 |
| `图片OCR识别.py` | 智能识别图片中的文字 |
| `Word文档图片提取.py` | 核心提取模块（被Word图片提取.py调用） |

## 🚀 快速开始

### 1. 提取Word文档图片

```bash
# 提取单个文档
python Word图片提取.py 报告.docx

# 提取整个目录（递归子目录）
python Word图片提取.py ./文档目录

# 指定输出目录和线程数
python Word图片提取.py ./文档目录 -o ./输出 -w 8
```

**输出结构：**
```
word图片/
├── 报告1/
│   ├── 报告1_img0000.png
│   └── 报告1_img0001.jpg
└── 子目录/报告2/
    └── 报告2_img0000.png
```

### 2. 图片OCR识别

```bash
# 识别单张图片
python 图片OCR识别.py 图片.png

# 识别整个目录
python 图片OCR识别.py ./图片目录

# 指定输出目录和进程数
python 图片OCR识别.py ./图片目录 -o ./结果 -w 8

# 从上次中断处继续
python 图片OCR识别.py ./图片目录 --resume
```

**输出文件：**
```
ocr结果/
├── all_results.json    # 所有识别结果
└── _progress.json      # 进度文件（用于断点续传）
```

## 📦 依赖安装

```bash
pip install olefile rapidocr-openvino numpy Pillow
```

## 📋 参数说明

### Word图片提取.py

| 参数 | 说明 |
|------|------|
| `<路径>` | Word文档路径或目录路径（必需） |
| `-o, --output` | 输出根目录（默认：./word图片） |
| `-w, --workers` | 并行线程数（默认：4） |
| `--no-subdir` | 不递归子目录 |
| `--flat` | 所有图片放在同一目录 |

### 图片OCR识别.py

| 参数 | 说明 |
|------|------|
| `<路径>` | 图片路径或目录路径（必需） |
| `-o, --output` | 输出目录（默认：./ocr结果） |
| `-w, --workers` | 并行进程数（默认：4） |
| `--no-subdir` | 不递归子目录 |
| `--batch` | 每批处理数量（默认：50） |
| `--resume` | 从上次中断处继续 |

## 🎯 典型工作流程

```bash
# 1. 提取Word文档中的图片
python Word图片提取.py ./验收材料 -o ./word图片

# 2. 对提取的图片进行OCR识别
python 图片OCR识别.py ./word图片 -o ./ocr结果 -w 8
```

## ⚡ 性能特点

- **图片提取**：300-500 张/秒（支持OLE2和ZIP格式）
- **OCR识别**：取决于CPU核心数和图片复杂度
- **多线程/多进程**：充分利用多核CPU
- **断点续传**：OCR支持从中断处继续

## 📝 注意事项

1. 支持.doc和.docx格式的Word文档
2. 自动识别OLE2和ZIP格式
3. OCR需要下载模型文件（首次运行时自动下载）
4. 大文件处理可能需要较长时间
