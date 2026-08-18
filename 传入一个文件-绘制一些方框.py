#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                   传入一个文件-绘制一些方框.py  v1.0
================================================================================

【快速参考 - 参数传入与默认行为】

本脚本用于在 Word 文档的图片中，根据 OCR 人名识别结果绘制高亮方框。

┌────────────────────────────────────────────────────────────────────────────┐
│ 参数传入说明                                                              │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 必选参数（位置参数）:                                                  │
│     word_file          输入的 Word 文档路径（.doc / .docx）                │
│                        支持绝对路径和相对路径                              │
│                        自动匹配数据库中的文档记录（按文件名 basename）      │
│                                                                            │
│  2. 可选参数:                                                              │
│     -o, --output       输出文件路径                                        │
│                         默认: ./output/{输入文件名}_标注框.{ext}           │
│                                                                            │
│     -s, --style        方框样式（默认: yellow-highlight）                   │
│                         可选值: red-box / yellow-highlight / gaussian-blur  │
│                                                                            │
│     -t, --thickness    边框粗细，像素（默认 3）                             │
│                         仅 red-box 样式生效                                 │
│                                                                            │
│     -c, --color        方框颜色（默认 auto）                                │
│                         auto 行为: red-box→red, yellow-highlight→yellow     │
│                         支持: 颜色名称 / 十六进制 '#FF0000'                 │
│                                                                            │
│     -a, --alpha        高亮透明度 0~255（默认 128）                          │
│                         仅 yellow-highlight 样式生效                        │
│                         0=完全透明, 255=完全不透明                          │
│                                                                            │
│     -d, --dilation     膨胀半径，像素（默认 0）                             │
│                         正数=扩大框, 负数=缩小框, 0=精确匹配                │
│                                                                            │
│     -b, --blur-radius  高斯模糊半径（默认 8）                               │
│                         仅 gaussian-blur 样式生效                           │
│                         值越大模糊越强（建议 5~15）                         │
│                                                                            │
│     -p, --threshold    人名置信度阈值（默认 0.001）                         │
│                         只绘制 person_name_confidence >= 该值的文本框       │
│                         0.001=几乎全部, 0.50=中等, 0.80=高置信度            │
│                                                                            │
│     --db-path          OCR 数据库路径（默认: 自动探测）                     │
│                         默认在脚本所在目录下查找 ocr结果/ocr_results.db     │
│                                                                            │
│     --doc-id           文档 ID（可选，用于精确匹配）                        │
│                         不传时自动按文件名 basename 匹配                    │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 默认行为                                                                    │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 样式: 默认使用 yellow-highlight（黄色荧光笔半透明高亮）                 │
│  2. 颜色: 默认 auto（根据样式自动选择红/黄）                               │
│  3. 阈值: 默认 0.001（几乎绘制所有标注，仅排除未标注的 0 值）              │
│  4. 输出: 默认保存到 ./output/ 目录，文件名添加 "_标注框" 后缀             │
│  5. 数据库: 自动在脚本同级目录的 ocr结果/ 子目录中查找 ocr_results.db       │
│  6. 匹配: 自动按输入文件名匹配数据库中的文档记录                            │
│  7. 膨胀: 默认 0（精确匹配 OCR 文本框边界，不扩大不缩小）                  │
│  8. 透明度: 默认 128（半透明，可看到后面的文字）                            │
│  9. 模糊半径: 默认 8（高斯模糊样式时使用）                                  │
│ 10. 边框粗细: 默认 3 像素（红框样式时使用）                                 │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 典型使用示例                                                                │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  # 1. 默认行为（黄色荧光笔高亮）                                            │
│  python "传入一个文件-绘制一些方框.py" 文档.docx                            │
│                                                                            │
│  # 2. 红色边框，粗线 4px，膨胀 2px                                          │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -s red-box -t 4 -d 2      │
│                                                                            │
│  # 3. 高斯模糊遮挡敏感信息                                                  │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -s gaussian-blur -b 12    │
│                                                                            │
│  # 4. 只标注高置信度人名（>=0.8）                                           │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -p 0.8                   │
│                                                                            │
│  # 5. 指定文档 ID 和自定义输出路径                                          │
│  python "传入一个文件-绘制一些方框.py" 文档.docx --doc-id 3 -o 输出.docx  │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

详细说明请参考下方完整文档。
================================================================================

┌────────────────────────────────────────────────────────────────────────────┐
│ 一、功能概述                                                              │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  传入一个 Word 文档（.doc / .docx），从 OCR 结果数据库（ocr_results.db）   │
│  读取该文档所有图片中已标注的人名文本框（person_name_confidence > 阈值）， │
│  在文本框位置绘制高亮方框，然后将修改后的图片精确替换回 Word 文档副本。    │
│                                                                            │
│  本脚本是北京市顺义区医院2020年度信息化建设提升项目 OCR 工程的一部分。     │
│  上游由 lac方案.py 完成人名标注（LAC 神经网络 + 规则融合），写入            │
│  ocr_results.db 的 ocr_texts.person_name_confidence 字段。                 │
│  本脚本只负责可视化——将标注结果绘制到图片上并写回 Word 文档。              │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 二、工作流程（详细）                                                      │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 解析输入的 Word 文件路径 → 检测文件格式（OLE2 / ZIP）                  │
│  2. 匹配数据库：通过文件名或 --doc-id 在 documents 表中定位文档记录        │
│  3. 查询所有图片：doc_images 表 + ocr_results 表 + ocr_texts 表三表关联    │
│  4. 筛选人名文本框：WHERE person_name_confidence >= threshold              │
│  5. 提取原始图片：从 Word 文档中按 seq_in_doc 顺序提取每张图片            │
│     - .doc（OLE2）：从 Data 流 data_start~data_end 字节区间读取            │
│     - .docx（ZIP）：从 word/media/ 目录按文件名读取                        │
│  6. 在图片上绘制高亮方框：根据 OCR 坐标（x1,y1~x4,y4 四角点）绘制多边形   │
│  7. 替换回 Word 文档副本：                                                  │
│     - .doc：字节级替换 Data 流，严格要求新旧图片大小一致（自动填充/压缩）  │
│     - .docx：ZIP 级替换 word/media/ 内文件，无大小限制                     │
│  8. 输出新文档到 ./output/ 目录                                            │
│                                                                            │
│  注意：所有 17 个文档在数据库中都是 ole2 格式（OLE2），即使扩展名是 .docx。 │
│  脚本优先信任数据库的 format 字段，而非文件扩展名。                        │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 三、数据库表结构（关联关系）                                                │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  ocr_results.db  (数据库文件: ocr结果/ocr_results.db)                       │
│  ────────────────────────────────────────────────────────────────────       │
│                                                                            │
│  documents                   文档清单（17 条记录）                          │
│  ├── id              PRIMARY KEY                                           │
│  ├── doc_path        文档路径（用于匹配输入文件）                            │
│  ├── format          文档格式: 'ole2' 或 'zip'                             │
│  └── ...                                                                   │
│       │                                                                    │
│       ├── doc_images               文档图片（1,715 条记录）                  │
│       │   ├── id                    PRIMARY KEY                            │
│       │   ├── doc_id                → documents.id                         │
│       │   ├── seq_in_doc            图片在文档中的序号（从 0 开始）          │
│       │   ├── rel_path              图片文件名                              │
│       │   ├── ext                   格式: png / jpg                        │
│       │   ├── data_start            OLE2 Data 流中的起始字节偏移             │
│       │   ├── data_end              OLE2 Data 流中的结束字节偏移             │
│       │   ├── size_bytes            图片字节大小                            │
│       │   ├── width / height        图片尺寸（像素）                        │
│       │   └── ...                                                          │
│       │       │                                                              │
│       │       └── ocr_results              OCR 处理结果（1,715 条记录）      │
│       │           ├── id                   PRIMARY KEY                     │
│       │           ├── image_id              → doc_images.id                │
│       │           └── ...                                                   │
│       │               │                                                      │
│       │               └── ocr_texts                OCR 文本框（111,372 条） │
│       │                   ├── id                   PRIMARY KEY             │
│       │                   ├── result_id             → ocr_results.id       │
│       │                   ├── seq                   图片内文本框序号        │
│       │                   ├── text                  OCR 识别文本           │
│       │                   ├── person_name_confidence 人名置信度 0~1 ★核心★ │
│       │                   ├── x1,y1,x2,y2,x3,y3,x4,y4  四角点像素坐标      │
│       │                   └── ...                                           │
│                                                                            │
│  关联查询示例：                                                             │
│    SELECT ot.text, ot.person_name_confidence, ot.x1, ot.y1,                │
│           di.seq_in_doc, di.rel_path, di.ext, di.data_start, di.data_end   │
│    FROM ocr_texts ot                                                        │
│    JOIN ocr_results ores ON ot.result_id = ores.id                         │
│    JOIN doc_images di ON ores.image_id = di.id                             │
│    WHERE di.doc_id = ? AND ot.person_name_confidence >= ?                   │
│    ORDER BY di.seq_in_doc, ot.seq                                          │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 四、人名置信度分值体系（person_name_confidence）                            │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  分值      证据来源                      命中示例                          │
│  ─────    ────────────────────────       ────────────────────────────       │
│  1.00  T1  标签上下文（规则正则）         姓名：张三 / 医师签名：景素芬      │
│  1.00  T1  患者：病历头                  患者：柳长卿病历号：20181123003    │
│  0.95  T2  脱敏姓名（姓+星号）           王*|男26岁 / 刘** / 刁*女/82岁    │
│  0.95  T1  医生字段（规则正则）          主管医生：杜俊华 / 申请医生：吴际鸣 │
│  0.85  T3  LAC PER + 纯中文 + 姓氏开头   景素芬 / 赵保静 / 董海涛          │
│  0.82  T4  LAC PER + 纯中文 + 姓不在表   岳增花（"岳"不在姓氏表）           │
│  0.80  T6   长文本 LAC PER + 上下文/重复  2020-08-07景素芬 / inos资源管理高克华  │
│  0.75  T5   姓+称呼                       李医生 / 欧阳医生 / 姚医生           │
│  0.70  T6   含数字/括号变体               张三2 / [王五] / 【于峰】            │
│  0.65  T6   jieba 长文本兜底（仅无 LAC）  （仅当 LAC 未安装时激活）            │
│  0.50  T1   姓名标签但值为拼音/账号        姓名：wyl_1 / 职工姓名：test         │
│  0.00  —    未命中                          —                                 │
│                                                                            │
│  加分项：                                                                  │
│    +0.10  上下文词（医生/患者/姓名/签名/主刀/主管/申请/实验/手术/住院/门诊…）│
│    +0.05  跨记录重复 >=3 次（同一人名在文档中出现多次更可信）                 │
│    封顶 0.85（T1/T2 强证据除外）                                            │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 五、参数详解（默认行为）                                                    │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  positional argument:                                                      │
│    word_file               输入的 Word 文档路径（.doc / .docx）             │
│                             支持绝对路径和相对路径                           │
│                             自动匹配数据库中的文档记录（按文件名 basename）  │
│                             如果文件名无法匹配，使用 --doc-id 参数指定       │
│                                                                            │
│  可选参数：                                                                │
│    -o, --output            输出文件路径                                     │
│                              默认: ./output/{输入文件名}_标注框.{ext}      │
│                              目录不存在时自动创建                            │
│                                                                            │
│    -s, --style             方框样式（默认: yellow-highlight）                │
│                              red-box:         醒目红边框（多边形边框）       │
│                              yellow-highlight: 黄色荧光笔半透明高亮（填充）  │
│                              gaussian-blur:    高斯模糊遮挡（模糊区域）      │
│                                                                            │
│    -t, --thickness         边框粗细，像素（默认 3）                          │
│                              仅 red-box 样式生效                            │
│                              设为 0 则不绘制边框                            │
│                                                                            │
│    -c, --color             方框颜色（默认 auto）                             │
│                              auto 行为：                                    │
│                                red-box          → 'red'（红色）            │
│                                yellow-highlight → 'yellow'（黄色）          │
│                                gaussian-blur    → 不使用颜色参数            │
│                              支持格式：                                     │
│                                名称: 'red', 'blue', 'yellow', 'green'…     │
│                                十六进制: '#FF0000', '#00FF00', '#0000FF'…  │
│                                RGB 元组: 不支持命令行，仅代码中可用         │
│                                                                            │
│    -a, --alpha             高亮透明度 0~255（默认 128）                      │
│                              仅 yellow-highlight 样式生效                    │
│                              0 = 完全透明（不可见）                          │
│                              255 = 完全不透明（纯色覆盖）                    │
│                              128 = 半透明（默认，可看到后面的文字）          │
│                                                                            │
│    -d, --dilation          膨胀半径，像素（默认 0）                          │
│                              文本框向外扩展的像素数                           │
│                              正数 = 扩大（框比实际文本框更大）               │
│                              负数 = 缩小（框比实际文本框更小）               │
│                              0 = 不膨胀（精确匹配 OCR 文本框边界）           │
│                                                                            │
│    -b, --blur-radius       高斯模糊半径（默认 8）                            │
│                              仅 gaussian-blur 样式生效                       │
│                              值越大模糊越强（建议 5~15）                     │
│                              值越小模糊越弱（建议 3~5 可隐约辨认）           │
│                                                                            │
│    -p, --threshold         人名置信度阈值（默认 0.001）                      │
│                              只绘制 person_name_confidence >= 该值的文本框  │
│                              0.001 = 几乎全部标注（排除 0 的未标注行）      │
│                              0.50  = 只保留中等置信度以上                   │
│                              0.80  = 只保留高置信度（医生/签名/标签）       │
│                              0.95  = 只保留最强证据（医生字段/脱敏姓名）    │
│                                                                            │
│    --db-path                OCR 数据库路径（默认: 自动探测）                  │
│                              默认在脚本所在目录下查找 ocr结果/ocr_results.db │
│                              如果 ocr_results.db 不在默认位置，用此参数指定  │
│                                                                            │
│    --doc-id                 文档 ID（可选，用于精确匹配）                     │
│                              不传时自动按文件名 basename 匹配                │
│                              如果文件名与数据库不匹配，用此参数指定           │
│                              可通过 --verify 查看所有文档的 ID               │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 六、方框样式效果对比                                                        │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  red-box                                                                   │
│    效果：文本框周围绘制多边形边框，内部文字保持原样                         │
│    适用：需要标注位置但保留文字可读性                                       │
│    参数：-t 控制边框粗细，-c 控制颜色，-d 控制膨胀                        │
│    示例：-s red-box -t 4 -c '#FF0000' -d 2                                │
│                                                                            │
│  yellow-highlight ★ 默认                                                    │
│    效果：文本框区域被半透明黄色填充，如同荧光笔划过                         │
│    适用：视觉上突出人名位置，让人快速定位敏感信息                           │
│    参数：-a 控制透明度，-c 控制颜色，-d 控制膨胀                          │
│    示例：-s yellow-highlight -a 160 -c '#FFEB3B'                          │
│                                                                            │
│  gaussian-blur                                                              │
│    效果：文本框区域被高斯模糊处理，文字不可辨认                             │
│    适用：需要遮挡敏感信息（马赛克效果），适合隐私保护场景                   │
│    参数：-b 控制模糊半径，-d 控制膨胀                                     │
│    示例：-s gaussian-blur -b 12 -d 3                                       │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 七、使用示例                                                                │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  # 默认行为（黄色荧光笔高亮）                                               │
│  python "传入一个文件-绘制一些方框.py" 文档.docx                            │
│  # 输出: ./output/文档_标注框.docx                                          │
│                                                                            │
│  # 醒目红框，粗线 4px，膨胀 2px                                             │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -s red-box -t 4 -d 2      │
│                                                                            │
│  # 高斯模糊遮挡敏感信息                                                     │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -s gaussian-blur -b 12    │
│                                                                            │
│  # 自定义颜色和高亮透明度                                                   │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -s yellow-highlight -a 160 \\
│       -c '#FFEB3B'                                                         │
│                                                                            │
│  # 指定文档 ID（精确匹配，避免文件名歧义）                                  │
│  python "传入一个文件-绘制一些方框.py" 文档.docx --doc-id 3 -s red-box    │
│                                                                            │
│  # 只标注高置信度人名（>=0.8，排除低分弱证据）                             │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -p 0.8                   │
│                                                                            │
│  # 指定输出路径                                                            │
│  python "传入一个文件-绘制一些方框.py" 文档.docx -o 自定义路径.docx       │
│                                                                            │
│  # 完整命令：合同文档，红色边框，粗线 4px，膨胀 2px                         │
│  python "传入一个文件-绘制一些方框.py"                                     \\
│       "北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2/           \\
│        01-合同-...word版_1.docx"                                           \\
│       --doc-id 3 -s red-box -t 4 -c '#FF0000' -d 2                        │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 八、依赖与安装                                                              │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  pip install pillow olefile                                                 │
│                                                                            │
│  - pillow: 图片处理（读取、绘制、模糊、保存）                               │
│  - olefile: 处理 .doc（OLE2 复合文档）格式的 Data 流                       │
│  - sqlite3, zipfile: Python 标准库，无需安装                                │
│                                                                            │
│  注意：本脚本不依赖 LAC、jieba、paddle。                                    │
│  人名标注由上游 lac方案.py 完成并写入数据库，本脚本只读取数据库。            │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 九、注意事项 / FAQ                                                          │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 为什么输出文件在 ./output/ 而不是和原文件在一起？                       │
│     → 避免覆盖原文件，./output/ 目录自动创建。                              │
│                                                                            │
│  2. 为什么有些图片没有标注框？                                              │
│     → 只有数据库中存在 person_name_confidence > 0.001 的文本框才会标注。    │
│     可能是该图片确实没有人名，或人名标注阶段未命中。                        │
│                                                                            │
│  3. 出现 "File is not a zip file" 错误？                                  │
│     → 脚本优先信任数据库的 format 字段。如果数据库标记为 ole2，              │
│     即使扩展名是 .docx 也会按 OLE2 方式处理。这是正常的。                   │
│                                                                            │
│  4. 如何查看文档 ID？                                                      │
│     → 运行 python lac方案.py --verify --all 查看所有文档的 ID 和标注情况。  │
│                                                                            │
│  5. 如何回滚？                                                              │
│     → 备份文件在 ocr结果/备份/ 目录下，覆盖回 ocr结果/工作空间.db 即可。     │
│                                                                            │
│  6. person_name_confidence 0.50 的拼音账号为什么也算？                      │
│     → 姓名字段确实存在，只是 OCR 把值识别成了拼音/账号，保留低分供下游判断  │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘
"""
import os
import re
import io
import sys
import math
import struct
import zlib
import shutil
import zipfile
import sqlite3
import argparse
import tempfile
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

# ================================================================
# 常量
# ================================================================
# 自动探测数据库路径
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(PROJECT_DIR, "ocr结果", "ocr_results.db")
# OLE2 魔数
OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'

# ================================================================
# 1. 数据库匹配
# ================================================================
def detect_doc_type(filepath):
    """检测 Word 文档类型: 'doc' / 'docx' / None"""
    ext = os.path.splitext(filepath)[1].lower()
    if ext == '.docx':
        return 'docx'
    if ext == '.doc':
        return 'doc'
    # 无扩展名或未知扩展名 → 嗅探文件头
    with open(filepath, 'rb') as f:
        head = f.read(8)
    if head.startswith(b'PK\x03\x04'):
        return 'docx'  # ZIP
    if head.startswith(OLE2_MAGIC):
        return 'doc'
    return None


def match_document(db_path, word_path, doc_id=None):
    """
    根据 Word 文件路径或 doc_id 在数据库中匹配文档记录。
    返回 (doc_id, doc_path, doc_format) 或 None。
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    if doc_id is not None:
        row = conn.execute(
            'SELECT id, doc_path, format FROM documents WHERE id=?', (doc_id,)
        ).fetchone()
        conn.close()
        if row:
            return row['id'], row['doc_path'], row['format']
        print(f"[错误] 数据库中不存在 doc_id={doc_id}")
        return None

    # 自动匹配：用文件名 basename 匹配 doc_path
    basename = os.path.basename(word_path).lower()
    # 先精确匹配
    rows = conn.execute(
        'SELECT id, doc_path, format FROM documents'
    ).fetchall()
    conn.close()

    candidates = []
    for row in rows:
        db_path_lower = (row['doc_path'] or '').lower()
        if basename in db_path_lower:
            # 计算匹配分：全路径包含越完整越好
            score = len(basename) / max(len(db_path_lower), 1)
            candidates.append((score, row['id'], row['doc_path'], row['format']))

    # 按匹配度降序
    candidates.sort(key=lambda x: -x[0])
    if candidates:
        _, rid, rpath, rfmt = candidates[0]
        print(f"[匹配] doc_id={rid}  path={rpath}  format={rfmt}")
        return rid, rpath, rfmt

    print(f"[错误] 数据库中未找到与 '{basename}' 匹配的文档")
    print("  可通过 --doc-id 参数指定文档 ID")
    return None


def get_person_textboxes(db_path, doc_id, threshold=0.001):
    """
    获取指定文档中所有 person_name_confidence >= threshold 的文本框。
    按 image_id 分组返回。
    
    返回: {image_id: [{
        'seq': int,
        'text': str,
        'confidence': float,
        'person_name_confidence': float,
        'coords': [(x1,y1), (x2,y2), (x3,y3), (x4,y4)],
     }, ...]}
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # 通过 doc_images → ocr_results → ocr_texts 关联
    rows = conn.execute("""
        SELECT ot.seq, ot.text, ot.confidence, ot.person_name_confidence,
               ot.x1, ot.y1, ot.x2, ot.y2, ot.x3, ot.y3, ot.x4, ot.y4,
               di.id AS image_id, di.ext, di.rel_path, di.data_start, di.data_end,
               di.size_bytes, di.width, di.height, di.seq_in_doc
        FROM ocr_texts ot
        JOIN ocr_results  ores ON ot.result_id = ores.id
        JOIN doc_images   di   ON ores.image_id = di.id
        WHERE di.doc_id = ?
          AND ot.person_name_confidence >= ?
        ORDER BY di.seq_in_doc, ot.seq
    """, (doc_id, threshold))

    images = defaultdict(list)
    image_info = {}
    for row in rows:
        coords = [
            (row['x1'], row['y1']),
            (row['x2'], row['y2']),
            (row['x3'], row['y3']),
            (row['x4'], row['y4']),
        ]
        images[row['image_id']].append({
            'seq': row['seq'],
            'text': row['text'],
            'confidence': row['confidence'],
            'person_name_confidence': row['person_name_confidence'],
            'coords': coords,
        })
        # 缓存图片信息（每个 image_id 只需要一次）
        if row['image_id'] not in image_info:
            image_info[row['image_id']] = {
                'ext': row['ext'],
                'rel_path': row['rel_path'],
                'data_start': row['data_start'],
                'data_end': row['data_end'],
                'size_bytes': row['size_bytes'],
                'width': row['width'],
                'height': row['height'],
                'seq_in_doc': row['seq_in_doc'],
            }

    conn.close()
    return images, image_info


# ================================================================
# 2. 图片提取（从 Word 文档中提取原始图片）
# ================================================================
def extract_image_from_docx(docx_path, rel_path):
    """从 .docx 中提取图片（ZIP 内的 word/media/ 目录）"""
    target = f'word/media/{rel_path}'
    with zipfile.ZipFile(docx_path, 'r') as zf:
        if target not in zf.namelist():
            # 尝试其他路径形式
            for name in zf.namelist():
                if name.replace('\\', '/').endswith(rel_path):
                    target = name
                    break
            else:
                raise FileNotFoundError(f"在 docx 中未找到图片: {rel_path}")
        data = zf.read(target)
    return Image.open(io.BytesIO(data))


def extract_image_from_doc(doc_path, data_start, data_end):
    """从 .doc 中提取图片（OLE2 Data 流中的字节区间）"""
    import olefile
    ole = olefile.OleFileIO(doc_path)
    try:
        stream = ole.openstream('Data')
        stream.seek(data_start)
        data = stream.read(data_end - data_start)
    finally:
        ole.close()
    return Image.open(io.BytesIO(data))


# ================================================================
# 3. 方框绘制（核心）
# ================================================================
def dilate_polygon(polygon, dilation):
    """将多边形向外膨胀 dilation 像素"""
    if dilation == 0:
        return polygon
    cx = sum(p[0] for p in polygon) / len(polygon)
    cy = sum(p[1] for p in polygon) / len(polygon)
    result = []
    for x, y in polygon:
        dx = x - cx
        dy = y - cy
        dist = math.hypot(dx, dy)
        if dist > 0:
            x = x + dx / dist * dilation
            y = y + dy / dist * dilation
        result.append((x, y))
    return result


def draw_red_box(img, polygon, thickness=3, color='red', dilation=0):
    """
    醒目红边框：在文本框位置绘制彩色多边形边框。
    """
    polygon = dilate_polygon(polygon, dilation)
    # P 模式（调色板）不支持添加新颜色 → 转 RGB
    if img.mode == 'P':
        img = img.convert('RGBA') if img.info.get('transparency') else img.convert('RGB')
    draw = ImageDraw.Draw(img)
    draw.polygon(polygon, outline=color, width=thickness)
    return img


def draw_yellow_highlight(img, polygon, color='yellow', alpha=128, dilation=0):
    """
    黄色荧光笔半透明高亮：用半透明色填充文本框区域。
    """
    polygon = dilate_polygon(polygon, dilation)
    # 解析颜色
    try:
        from PIL.ImageColor import getrgb
        r, g, b = getrgb(color)
    except Exception:
        r, g, b = 255, 255, 0  # 默认黄色

    # P 模式 → 转 RGBA 以便 alpha 合成
    if img.mode == 'P':
        img = img.convert('RGBA')

    # 转换为 RGBA（支持 alpha）
    overlay = Image.new('RGBA', img.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).polygon(polygon, fill=(r, g, b, alpha))

    # 根据原图模式决定合成方式
    if img.mode == 'RGBA':
        result = Image.alpha_composite(img, overlay)
    elif img.mode == 'RGB':
        result = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
    elif img.mode == 'L':
        result = Image.alpha_composite(img.convert('RGBA'), overlay).convert('L')
    else:
        # 其他模式：先转 RGBA，再转回
        result = Image.alpha_composite(img.convert('RGBA'), overlay).convert(img.mode)
    return result


def draw_gaussian_blur(img, polygon, radius=8, dilation=0):
    """
    高斯模糊：对文本框区域进行高斯模糊处理。
    """
    polygon = dilate_polygon(polygon, dilation)
    # P 模式 → 转 RGB/RGBA 以便模糊
    if img.mode == 'P':
        img = img.convert('RGBA') if img.info.get('transparency') else img.convert('RGB')
    # 创建模糊区域的蒙版
    mask = Image.new('L', img.size, 0)
    ImageDraw.Draw(mask).polygon(polygon, fill=255)

    # 对整个图像做高斯模糊
    blurred = img.filter(ImageFilter.GaussianBlur(radius=radius))

    # 用蒙版合成：只替换多边形区域
    if img.mode == 'RGBA':
        result = Image.composite(blurred, img, mask)
    else:
        img_rgba = img.convert('RGBA')
        blurred_rgba = blurred.convert('RGBA')
        composited = Image.composite(blurred_rgba, img_rgba, mask)
        result = composited.convert(img.mode)
    return result


def draw_boxes_on_image(img, boxes, style, **kwargs):
    """
    在图片上绘制所有文本框的高亮方框。
    
    boxes: [{'coords': [(x1,y1),...], 'text': str, ...}, ...]
    style: 'red-box' / 'yellow-highlight' / 'gaussian-blur'
    kwargs: 厚度/颜色/透明度/膨胀/模糊半径等
    """
    for box in boxes:
        polygon = box['coords']
        if style == 'red-box':
            img = draw_red_box(img, polygon,
                               thickness=kwargs.get('thickness', 3),
                               color=kwargs.get('color', 'red'),
                               dilation=kwargs.get('dilation', 0))
        elif style == 'yellow-highlight':
            img = draw_yellow_highlight(img, polygon,
                                        color=kwargs.get('color', 'yellow'),
                                        alpha=kwargs.get('alpha', 128),
                                        dilation=kwargs.get('dilation', 0))
        elif style == 'gaussian-blur':
            img = draw_gaussian_blur(img, polygon,
                                     radius=kwargs.get('blur_radius', 8),
                                     dilation=kwargs.get('dilation', 0))
    return img


# ================================================================
# 4. 字节大小匹配（仅 .doc 格式需要）
# ================================================================
def pad_png(png_data, target_size):
    """PNG 太小 → 在 IEND 前插入 tEXt ancillary chunk 填充"""
    if len(png_data) == target_size:
        return png_data
    if len(png_data) > target_size:
        return None
    pad_needed = target_size - len(png_data)
    if pad_needed < 12:
        return None
    data_len = pad_needed - 12
    chunk_type = b'tEXt'
    chunk_data = b'Comment\x00' + b'A' * (data_len - 8)
    chunk_length = struct.pack('>I', data_len)
    chunk_crc = struct.pack('>I', zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF)
    result = png_data[:-12] + chunk_length + chunk_type + chunk_data + chunk_crc + png_data[-12:]
    assert len(result) == target_size, f"pad_png: {len(result)} != {target_size}"
    return result


def shrink_png(png_data, target_size, width, height):
    """PNG 太大 → 渐近压缩策略缩小到目标大小"""
    img = Image.open(io.BytesIO(png_data))
    # 策略1: 调色板量化
    for colors in [256, 128, 64, 32, 16, 8, 4]:
        if img.mode in ('RGBA', 'RGB'):
            img_p = img.convert('P', palette=Image.ADAPTIVE, colors=colors)
        else:
            img_p = img.quantize(colors=colors, method=Image.MEDIANCUT)
        buf = io.BytesIO()
        img_p.save(buf, format='PNG', compress_level=9)
        result = buf.getvalue()
        if len(result) <= target_size:
            padded = pad_png(result, target_size)
            if padded:
                return padded
    # 策略2: 转灰度 + 调色板
    img_gray = img.convert('L')
    for colors in [256, 128, 64, 32, 16, 8]:
        img_p = img_gray.quantize(colors=colors, method=Image.MEDIANCUT)
        buf = io.BytesIO()
        img_p.save(buf, format='PNG', compress_level=9)
        result = buf.getvalue()
        if len(result) <= target_size:
            padded = pad_png(result, target_size)
            if padded:
                return padded
    # 策略3: 降分辨率 + 调色板
    for scale in [0.75, 0.5, 0.25]:
        new_w = max(1, int(width * scale))
        new_h = max(1, int(height * scale))
        img_small = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        for colors in [256, 128, 64, 32, 16]:
            img_p = img_small.convert('P', palette=Image.ADAPTIVE, colors=colors)
            buf = io.BytesIO()
            img_p.save(buf, format='PNG', compress_level=9)
            result = buf.getvalue()
            if len(result) <= target_size:
                padded = pad_png(result, target_size)
                if padded:
                    return padded
    return None


def pad_jpeg(jpeg_data, target_size):
    """JPEG 太小 → 插入 COM 段填充"""
    if len(jpeg_data) == target_size:
        return jpeg_data
    if len(jpeg_data) > target_size:
        return None
    pad_needed = target_size - len(jpeg_data)
    if pad_needed < 4:
        return None
    seg_data_len = pad_needed - 4
    if seg_data_len < 0:
        return None
    com_marker = b'\xff\xfe'
    com_length = struct.pack('>H', seg_data_len + 2)
    com_data = b'\x00' * seg_data_len
    result = jpeg_data[:2] + com_marker + com_length + com_data + jpeg_data[2:]
    assert len(result) == target_size, f"pad_jpeg: {len(result)} != {target_size}"
    return result


def fit_jpeg(img, target_size, width, height):
    """JPEG → 调整 quality 匹配大小"""
    if img.mode != 'RGB':
        img = img.convert('RGB')
    if img.size != (width, height):
        img = img.resize((width, height), Image.Resampling.LANCZOS)
    for quality in range(95, 0, -1):
        buf = io.BytesIO()
        img.save(buf, format='JPEG', quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) == target_size:
            return data
        elif len(data) < target_size:
            padded = pad_jpeg(data, target_size)
            if padded:
                return padded
    return None


def match_image_size(img, target_size, ext, width, height):
    """
    调整图片字节大小精确匹配 target_size（仅 .doc 格式需要）。
    返回 bytes 或 None（失败）。
    """
    buf = io.BytesIO()
    if ext == 'png':
        img.save(buf, format='PNG')
        data = buf.getvalue()
        if len(data) == target_size:
            return data
        elif len(data) < target_size:
            return pad_png(data, target_size)
        else:
            return shrink_png(data, target_size, width, height)
    elif ext == 'jpg':
        return fit_jpeg(img, target_size, width, height)
    else:
        return None


# ================================================================
# 5. 替换回 Word 文档
# ================================================================
def replace_in_docx(src_path, dst_path, replacements):
    """
    替换 .docx 中的图片。
    replacements: {rel_path: PIL.Image}
    """
    # 读取所有原始 ZIP 条目
    with zipfile.ZipFile(src_path, 'r') as zin:
        entries = {}
        for name in zin.namelist():
            entries[name] = zin.read(name)

    # 替换图片
    replaced = 0
    for rel_path, img in replacements.items():
        # 构建可能的路径
        candidates = [f'word/media/{rel_path}']
        # 如果 rel_path 已经包含路径前缀
        if not rel_path.startswith('word/media/'):
            candidates.insert(0, rel_path)
        # 检查 entries 中匹配的路径
        matched = None
        for cand in candidates:
            if cand in entries:
                matched = cand
                break
        if not matched:
            # 模糊匹配
            for name in entries:
                if name.replace('\\', '/').endswith(rel_path):
                    matched = name
                    break
        if not matched:
            print(f"  [跳过] 未在 docx 中找到图片: {rel_path}")
            continue

        # 保存图片到字节
        ext = rel_path.rsplit('.', 1)[-1].lower() if '.' in rel_path else 'png'
        fmt = 'PNG' if ext in ('png',) else 'JPEG'
        buf = io.BytesIO()
        if fmt == 'PNG':
            img.save(buf, format='PNG')
        else:
            img.save(buf, format='JPEG', quality=95, optimize=True)
        entries[matched] = buf.getvalue()
        replaced += 1

    # 写回新的 ZIP
    os.makedirs(os.path.dirname(dst_path) or '.', exist_ok=True)
    with zipfile.ZipFile(dst_path, 'w', zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)
    return replaced


def replace_in_doc(src_path, dst_path, replacements_info):
    """
    替换 .doc 中的图片。
    replacements_info: [(rel_path, img, data_start, data_end, ext, width, height)]
    """
    import olefile

    # 复制到临时文件
    temp_dir = tempfile.mkdtemp()
    temp_path = os.path.join(temp_dir, os.path.basename(dst_path))
    shutil.copy2(src_path, temp_path)

    ole = olefile.OleFileIO(temp_path, write_mode=True)
    data_stream = bytearray(ole.openstream('Data').read())

    success = 0
    fail = 0
    for rel_path, img, data_start, data_end, ext, width, height in replacements_info:
        orig_size = data_end - data_start
        modified_bytes = match_image_size(img, orig_size, ext, width, height)
        if modified_bytes is None:
            print(f"  [跳过] 无法匹配大小: {rel_path} ({orig_size} bytes)")
            fail += 1
            continue
        if len(modified_bytes) != orig_size:
            print(f"  [跳过] 大小不匹配: {rel_path} {len(modified_bytes)} != {orig_size}")
            fail += 1
            continue
        data_stream[data_start:data_end] = modified_bytes
        success += 1

    ole.write_stream('Data', bytes(data_stream))
    ole.close()

    # 移动到目标位置
    os.makedirs(os.path.dirname(dst_path) or '.', exist_ok=True)
    if os.path.exists(dst_path):
        os.remove(dst_path)
    os.rename(temp_path, dst_path)
    shutil.rmtree(temp_dir, ignore_errors=True)
    return success, fail


# ================================================================
# 6. 主流程
# ================================================================
def main():
    parser = argparse.ArgumentParser(
        description='传入一个 Word 文档，根据人名识别结果在图片中绘制高亮方框',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split('【依赖】')[0],
    )
    parser.add_argument('word_file', help='输入的 Word 文档路径（.doc 或 .docx）')
    parser.add_argument('-o', '--output', help='输出文件路径（默认: ./output/{输入文件名}_标注框.docx）')
    parser.add_argument('-s', '--style', choices=['red-box', 'yellow-highlight', 'gaussian-blur'],
                        default='yellow-highlight', help='方框样式（默认: yellow-highlight）')
    parser.add_argument('-t', '--thickness', type=int, default=3, help='边框粗细（默认 3，仅 red-box）')
    parser.add_argument('-c', '--color', default='auto', help='方框颜色（默认: red-box→red, yellow-highlight→yellow）')
    parser.add_argument('-a', '--alpha', type=int, default=128, help='高亮透明度 0~255（默认 128）')
    parser.add_argument('-d', '--dilation', type=float, default=0, help='膨胀半径，像素（默认 0）')
    parser.add_argument('-b', '--blur-radius', type=float, default=8, help='高斯模糊半径（默认 8）')
    parser.add_argument('-p', '--threshold', type=float, default=0.001, help='人名置信度阈值（默认 0.001）')
    parser.add_argument('--db-path', default=DEFAULT_DB, help='OCR 数据库路径')
    parser.add_argument('--doc-id', type=int, help='文档 ID（可选，用于精确匹配）')
    args = parser.parse_args()

    # ── 1. 检查输入文件 ──
    if not os.path.exists(args.word_file):
        print(f"[错误] 文件不存在: {args.word_file}")
        sys.exit(1)

    # ── 2. 匹配数据库（先匹配，用数据库的 format 字段决定处理方式）──
    doc_info = match_document(args.db_path, args.word_file, args.doc_id)
    if doc_info is None:
        sys.exit(1)
    doc_id, doc_path, doc_format = doc_info

    # 用数据库 format 判断文档类型（比扩展名可靠）
    if doc_format == 'ole2':
        doc_type = 'doc'
    elif doc_format == 'zip':
        doc_type = 'docx'
    else:
        # 回退：检测文件头
        doc_type = detect_doc_type(args.word_file)
        if doc_type is None:
            print(f"[错误] 无法识别文档格式: {args.word_file}")
            sys.exit(1)
    print(f"[文档] 类型: {doc_type} (数据库格式: {doc_format})  路径: {args.word_file}")

    # ── 3. 获取人名文本框 ──
    images, image_info = get_person_textboxes(args.db_path, doc_id, args.threshold)
    total_boxes = sum(len(boxes) for boxes in images.values())
    print(f"[数据库] 文档 ID={doc_id}  {len(images)} 张图片含人名, {total_boxes} 个文本框")

    if not images:
        print("[提示] 该文档中无人名文本框，无需绘制。")
        sys.exit(0)

    # ── 4. 确定颜色参数 ──
    color = args.color
    if color == 'auto':
        if args.style == 'red-box':
            color = 'red'
        elif args.style == 'yellow-highlight':
            color = 'yellow'
        else:
            color = 'red'

    # ── 5. 逐张图片处理 ──
    print(f"[处理] 样式: {args.style} 颜色: {color} 膨胀: {args.dilation}")
    replacements = {}       # docx: {rel_path: img}
    replacements_doc = []   # doc:  [(rel_path, img, ds, de, ext, w, h)]

    for image_id, boxes in images.items():
        info = image_info[image_id]
        rel_path = info['rel_path']
        ext = info['ext']
        try:
            if doc_type == 'docx':
                img = extract_image_from_docx(args.word_file, rel_path)
            else:
                img = extract_image_from_doc(
                    args.word_file, info['data_start'], info['data_end'])
        except Exception as e:
            print(f"  [跳过] 提取图片失败 {rel_path}: {e}")
            continue

        # 画框
        kwargs = {
            'thickness': args.thickness,
            'color': color,
            'alpha': args.alpha,
            'dilation': args.dilation,
            'blur_radius': args.blur_radius,
        }
        img = draw_boxes_on_image(img, boxes, args.style, **kwargs)

        # 保存替换信息
        if doc_type == 'docx':
            replacements[rel_path] = img
        else:
            replacements_doc.append((
                rel_path, img,
                info['data_start'], info['data_end'],
                ext, info['width'], info['height'],
            ))
        print(f"  ✓ 图片 {info['seq_in_doc']:3d}: {rel_path:30s}  {len(boxes)} 个方框")

    # ── 6. 替换回 Word 文档 ──
    if not args.output:
        os.makedirs('./output', exist_ok=True)
        basename = os.path.basename(args.word_file)
        root, ext = os.path.splitext(basename)
        args.output = f"./output/{root}_标注框{ext}"

    print(f"\n[替换] 写入 {args.output} ...")

    if doc_type == 'docx':
        replaced = replace_in_docx(args.word_file, args.output, replacements)
        print(f"[完成] 替换 {replaced} 张图片  →  {args.output}")
    else:
        success, fail = replace_in_doc(args.word_file, args.output, replacements_doc)
        print(f"[完成] 成功 {success} 张 / 失败 {fail} 张  →  {args.output}")


if __name__ == '__main__':
    main()