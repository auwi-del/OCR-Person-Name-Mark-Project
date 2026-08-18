#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                         Word文档图片替换工具（参数化版）
================================================================================

【功能说明】
    将画框后的图片替换回 Word 文档副本。通过 OLE2 Data 流字节级精确替换，
    保持文档结构不变。

【核心原则】
    失败则一定采用文档内部自带的原始图片（不修改字节）。

【工作原理】
    1. 复制原始 Word 文档
    2. 读取 OLE2 Data 流中的图片字节区间（来自数据库登记）
    3. 对每张图片，读取对应的画框版本
    4. 精确调整画框图片的字节大小，使其与原始大小完全一致
    5. 替换 Data 流中的字节
    6. 保存为新的 Word 文档

【字节大小匹配策略】
    - 新图 ≤ 原大小：在 PNG IEND 前插入 tEXt ancillary chunk 精确填充
    - 新图 > 原大小：渐进压缩
      · 调色板量化（256→128→64→32→16→8→4 色）
      · 灰度 + 调色板量化
      · 降分辨率（75%→50%→25%）+ 调色板量化
    - JPEG 格式：二分搜索 quality 参数 + COM 段填充
    - 所有策略失败：保留原始图片（核心原则）

【使用方法】
    # 基本用法：指定文档ID、原始文档、画框目录
    python 替换图片.py --doc-id 3 --input "原始文档.docx" --boxed-dir "画框结果/文档名"

    # 完整参数
    python 替换图片.py \\
        --doc-id 3 \\
        --input "北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2/word版_1.docx" \\
        --boxed-dir "画框结果/word版_1" \\
        --db "ocr结果/ocr_results.db" \\
        --output "word版_1_画框.docx"

    # 自动推导输出文件名（默认在输入文件名后加 "_画框"）
    python 替换图片.py --doc-id 3 --input "word版_1.docx" --boxed-dir "画框结果/word版_1"

【参数说明】
    --doc-id, -d        : 文档ID（数据库 documents 表中的 id，必填）
    --input, -i         : 原始 Word 文档路径（.doc 或 .docx，必填）
    --boxed-dir, -b     : 画框图片目录路径（必填）
                          目录中应包含 {前缀}_img{NNNN}.png 或 .jpg 格式文件
    --db                : OCR 数据库路径（默认: ./ocr结果/ocr_results.db）
    --output, -o        : 输出文档路径（默认: {输入文件名}_画框.{扩展名}）
    --temp, -t          : 临时副本路径（默认: {输入文件名}_temp.{扩展名}）
                          处理完成后会删除或重命名为输出文件

【画框图片命名规则】
    画框目录中的图片必须遵循命名规则：
        {前缀}_img{NNNN}.{ext}
    其中：
        - {前缀}：任意字符串（通常与文档名相关）
        - {NNNN}：4位数字序号，对应数据库中的 seq_in_doc
        - {ext}：png 或 jpg（与数据库登记的 ext 字段一致）

    示例：
        北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1_img0000.png
        北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1_img0001.jpg

【输出说明】
    - 生成新的 Word 文档，图片已替换为画框版本
    - 失败的图片保留原始版本（符合核心原则）
    - 控制台输出统计信息：成功数、失败数、失败详情

【退出码】
    0 = 处理完成（可能有部分失败）
    1 = 参数错误或文件不存在

【依赖】
    pip install pillow olefile

【示例场景】
    # 场景1：处理 word版_1（doc_id=3）
    python 替换图片.py \\
        --doc-id 3 \\
        --input "北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2/北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1.docx" \\
        --boxed-dir "画框结果/北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1"

    # 场景2：处理 word版_2（doc_id=17，假设画框完成）
    python 替换图片.py \\
        --doc-id 17 \\
        --input "北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2/北京市顺义区医院2020年度信息化建设提升项目验收材料word版_2.doc" \\
        --boxed-dir "画框结果/北京市顺义区医院2020年度信息化建设提升项目验收材料word版_2"

================================================================================
"""

import os
import io
import sys
import struct
import zlib
import shutil
import argparse
from pathlib import Path
import olefile
import sqlite3
from PIL import Image


def pad_png(png_data: bytes, target_size: int) -> bytes:
    """PNG 太小 → 在 IEND 前插入 ancillary chunk 填充"""
    if len(png_data) == target_size:
        return png_data
    if len(png_data) > target_size:
        return None
    
    pad_needed = target_size - len(png_data)
    # ancillary chunk: length(4) + type(4) + data + crc(4) = 12 + data_len
    if pad_needed < 12:
        return None
    
    data_len = pad_needed - 12
    chunk_type = b'tEXt'
    chunk_data = b'Comment\x00' + b'A' * (data_len - 8)
    chunk_length = struct.pack('>I', data_len)
    chunk_crc = struct.pack('>I', zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF)
    
    # 插入到 IEND 之前
    result = png_data[:-12] + chunk_length + chunk_type + chunk_data + chunk_crc + png_data[-12:]
    assert len(result) == target_size, f"pad_png: {len(result)} != {target_size}"
    return result


def shrink_png(png_data: bytes, target_size: int, width: int, height: int) -> bytes:
    """
    PNG 太大 → 通过激进压缩策略缩小到目标大小。
    策略逐级递进：减少颜色 → 灰度 → 降分辨率。
    所有策略都失败时返回 None（此时调用方必须保留原始图片）。
    """
    img = Image.open(io.BytesIO(png_data))
    
    # ── 策略组1: 调色板量化（保持 RGBA/RGB 转 P 模式）──
    color_levels = [256, 128, 64, 32, 16, 8, 4]
    for colors in color_levels:
        if img.mode in ('RGBA', 'RGB'):
            img_p = img.convert('P', palette=Image.ADAPTIVE, colors=colors)
        else:
            img_p = img.quantize(colors=colors, method=Image.MEDIANCUT)
        buf = io.BytesIO()
        img_p.save(buf, format='PNG', compress_level=9)
        result = buf.getvalue()
        if len(result) <= target_size:
            return pad_png(result, target_size)
    
    # ── 策略组2: 转灰度 + 调色板 ──
    img_gray = img.convert('L')
    for colors in [256, 128, 64, 32, 16, 8]:
        img_p = img_gray.quantize(colors=colors, method=Image.MEDIANCUT)
        buf = io.BytesIO()
        img_p.save(buf, format='PNG', compress_level=9)
        result = buf.getvalue()
        if len(result) <= target_size:
            return pad_png(result, target_size)
    
    # ── 策略组3: 降分辨率（缩到 75% / 50% / 25%）+ 调色板 ──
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
                return pad_png(result, target_size)
    
    # ── 所有策略都失败 → 返回 None，调用方将保留原始图片 ──
    return None


def fit_jpeg(boxed_path: str, target_size: int, width: int, height: int) -> bytes:
    """JPEG 格式 → 调整 quality 参数来匹配大小"""
    with Image.open(boxed_path) as img:
        if img.mode != 'RGB':
            img = img.convert('RGB')
        if img.size != (width, height):
            img = img.resize((width, height), Image.Resampling.LANCZOS)
        
        # 从高到低搜索 quality
        for quality in range(98, 0, -1):
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=quality, optimize=True)
            data = buf.getvalue()
            
            if len(data) == target_size:
                return data
            elif len(data) < target_size:
                # 用 JPEG COM 段填充
                return pad_jpeg(data, target_size)
        
        # 最低质量还是太大
        return None


def pad_jpeg(jpeg_data: bytes, target_size: int) -> bytes:
    """JPEG 太小 → 插入 COM 段填充"""
    if len(jpeg_data) == target_size:
        return jpeg_data
    if len(jpeg_data) > target_size:
        return None
    
    pad_needed = target_size - len(jpeg_data)
    if pad_needed < 4:
        return None
    
    # JPEG COM 段: FF FE (marker) + length(2) + data
    # marker = 2 bytes, length = 2 bytes, data = length - 2
    seg_data_len = pad_needed - 4  # 4 = 2(marker) + 2(length)
    if seg_data_len < 0:
        return None
    
    com_marker = b'\xff\xfe'
    com_length = struct.pack('>H', seg_data_len + 2)
    com_data = b'\x00' * seg_data_len
    
    # 插入到 SOI 之后 (前2字节)
    result = jpeg_data[:2] + com_marker + com_length + com_data + jpeg_data[2:]
    assert len(result) == target_size, f"pad_jpeg: {len(result)} != {target_size}"
    return result


def find_boxed_image(boxed_dir: str, doc_prefix: str, seq: int) -> str:
    """
    在画框目录中查找对应序号的图片文件。
    优先查找 .png，其次 .jpg。
    
    返回找到的文件路径，未找到返回 None。
    """
    for ext in ['.png', '.jpg']:
        candidate = os.path.join(boxed_dir, f'{doc_prefix}_img{seq:04d}{ext}')
        if os.path.exists(candidate):
            return candidate
    return None


def derive_doc_prefix(boxed_dir: str) -> str:
    """
    从画框目录中推导文档前缀。
    假设目录中至少有一个文件，从文件名中提取前缀。
    
    例如：
        "北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1_img0000.png"
        → "北京市顺义区医院2020年度信息化建设提升项目验收材料word版_1"
    """
    for f in os.listdir(boxed_dir):
        if '_img' in f and (f.endswith('.png') or f.endswith('.jpg')):
            # 找到第一个匹配的文件，提取前缀
            prefix = f.split('_img')[0]
            return prefix
    raise ValueError(f"无法从画框目录推导文档前缀: {boxed_dir}")


def replace_images_in_document(doc_id: int, input_doc: str, boxed_dir: str,
                                db_path: str, output_doc: str, temp_doc: str):
    """
    主替换逻辑。
    
    参数:
        doc_id:     文档ID（数据库 documents 表中的 id）
        input_doc:  原始 Word 文档路径
        boxed_dir:  画框图片目录路径
        db_path:    OCR 数据库路径
        output_doc: 输出文档路径
        temp_doc:   临时副本路径
    """
    
    # 1. 复制原始文档
    print(f"复制原始文档: {input_doc}")
    print(f"临时副本: {temp_doc}")
    shutil.copy2(input_doc, temp_doc)
    
    # 2. 打开数据库获取图片信息
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    images = conn.execute(
        'SELECT uid, ext, data_start, data_end, size_bytes, width, height, seq_in_doc '
        'FROM doc_images WHERE doc_id=? ORDER BY seq_in_doc',
        (doc_id,)
    ).fetchall()
    
    print(f"文档共有 {len(images)} 张图片")
    
    # 3. 推导文档前缀
    try:
        doc_prefix = derive_doc_prefix(boxed_dir)
        print(f"文档前缀: {doc_prefix}")
    except ValueError as e:
        print(f"错误: {e}")
        conn.close()
        sys.exit(1)
    
    # 4. 打开 OLE2 文件
    ole = olefile.OleFileIO(temp_doc, write_mode=True)
    data_stream = bytearray(ole.openstream('Data').read())
    
    # 5. 逐张替换
    #
    # ━━━ 核心原则（写死）━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # 失败则一定采用文档内部自带的原始图片。
    # data_stream 初始化时就是原始字节，失败时 continue 不动字节，
    # 确保原始图片始终保留在文档中。
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    
    success_count = 0
    fail_count = 0
    fail_details = []
    
    for img_info in images:
        seq = img_info['seq_in_doc']
        ext = img_info['ext']
        data_start = img_info['data_start']
        data_end = img_info['data_end']
        orig_size = img_info['size_bytes']
        width = img_info['width']
        height = img_info['height']
        
        # 查找对应的画框图片
        boxed_path = find_boxed_image(boxed_dir, doc_prefix, seq)
        
        if not boxed_path:
            fail_count += 1
            fail_details.append(f"[{seq:3d}] 找不到画框图片")
            continue
        
        try:
            orig_bytes = data_stream[data_start:data_end]
            boxed_size = os.path.getsize(boxed_path)
            
            if ext == 'png':
                # 直接读取磁盘 PNG
                with open(boxed_path, 'rb') as f:
                    new_bytes = f.read()
                
                if len(new_bytes) == orig_size:
                    pass  # 完美匹配
                elif len(new_bytes) < orig_size:
                    new_bytes = pad_png(new_bytes, orig_size)
                    if new_bytes is None:
                        fail_count += 1
                        fail_details.append(f"[{seq:3d}] PNG 填充失败")
                        continue
                else:
                    # 太大，需要缩小
                    new_bytes = shrink_png(new_bytes, orig_size, width, height)
                    if new_bytes is None:
                        # ━━━ 核心原则：失败则保留原始图片（不修改字节）━━━
                        fail_count += 1
                        fail_details.append(f"[{seq:3d}] 保留原始图片（所有压缩策略均失败: {boxed_size}→{orig_size}）")
                        continue
                
            elif ext == 'jpg':
                new_bytes = fit_jpeg(boxed_path, orig_size, width, height)
                if new_bytes is None:
                    # ━━━ 核心原则：失败则保留原始图片（不修改字节）━━━
                    fail_count += 1
                    fail_details.append(f"[{seq:3d}] 保留原始图片（JPEG 无法匹配大小: {boxed_size}→{orig_size}）")
                    continue
            else:
                fail_count += 1
                fail_details.append(f"[{seq:3d}] 不支持的格式: {ext}")
                continue
            
            # 最终验证
            if len(new_bytes) != orig_size:
                fail_count += 1
                fail_details.append(f"[{seq:3d}] 大小不匹配: {len(new_bytes)} != {orig_size}")
                continue
            
            # 替换字节
            data_stream[data_start:data_end] = new_bytes
            success_count += 1
            
            if success_count % 30 == 0:
                print(f"  进度: {success_count}/{len(images)}")
        
        except Exception as e:
            fail_count += 1
            fail_details.append(f"[{seq:3d}] 异常: {e}")
    
    # 6. 写回 OLE2
    print(f"\n写回 Data 流...")
    ole.write_stream('Data', bytes(data_stream))
    ole.close()
    conn.close()
    
    # 7. 重命名为最终输出
    if os.path.exists(output_doc):
        os.remove(output_doc)
    os.rename(temp_doc, output_doc)
    
    print(f"\n{'='*60}")
    print(f"完成！ 共 {len(images)} 张")
    print(f"  成功: {success_count}")
    print(f"  失败: {fail_count}")
    print(f"  输出: {output_doc}")
    print(f"{'='*60}")
    
    if fail_details:
        print(f"\n失败详情 (前20):")
        for d in fail_details[:20]:
            print(f"  {d}")


def main():
    """解析命令行参数并执行替换"""
    parser = argparse.ArgumentParser(
        description='Word文档图片替换工具：将画框后的图片替换回 Word 文档副本',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 处理 word版_1（doc_id=3）
  python 替换图片.py --doc-id 3 \\
      --input "原始文档.docx" \\
      --boxed-dir "画框结果/word版_1"

  # 指定输出路径
  python 替换图片.py --doc-id 3 \\
      --input "word版_1.docx" \\
      --boxed-dir "画框结果/word版_1" \\
      --output "word版_1_画框.docx"
        """
    )
    
    parser.add_argument('--doc-id', '-d', type=int, required=True,
                        help='文档ID（数据库 documents 表中的 id）')
    parser.add_argument('--input', '-i', required=True,
                        help='原始 Word 文档路径（.doc 或 .docx）')
    parser.add_argument('--boxed-dir', '-b', required=True,
                        help='画框图片目录路径')
    parser.add_argument('--db', default='./ocr结果/ocr_results.db',
                        help='OCR 数据库路径（默认: ./ocr结果/ocr_results.db）')
    parser.add_argument('--output', '-o', default='',
                        help='输出文档路径（默认: {输入文件名}_画框.{扩展名}）')
    parser.add_argument('--temp', '-t', default='',
                        help='临时副本路径（默认: {输入文件名}_temp.{扩展名}）')
    
    args = parser.parse_args()
    
    # 验证输入文件
    if not os.path.exists(args.input):
        print(f"错误: 原始文档不存在: {args.input}")
        sys.exit(1)
    
    if not os.path.isdir(args.boxed_dir):
        print(f"错误: 画框目录不存在: {args.boxed_dir}")
        sys.exit(1)
    
    if not os.path.exists(args.db):
        print(f"错误: 数据库不存在: {args.db}")
        sys.exit(1)
    
    # 推导输出路径
    input_path = Path(args.input)
    if args.output:
        output_doc = args.output
    else:
        output_doc = str(input_path.with_stem(f"{input_path.stem}_画框"))
    
    # 推导临时路径
    if args.temp:
        temp_doc = args.temp
    else:
        temp_doc = str(input_path.with_stem(f"{input_path.stem}_temp"))
    
    # 执行替换
    replace_images_in_document(
        doc_id=args.doc_id,
        input_doc=args.input,
        boxed_dir=args.boxed_dir,
        db_path=args.db,
        output_doc=output_doc,
        temp_doc=temp_doc
    )


if __name__ == '__main__':
    main()
