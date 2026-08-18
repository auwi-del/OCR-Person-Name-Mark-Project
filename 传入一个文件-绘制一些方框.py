#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                   传入一个文件-绘制一些方框.py  v1.0
================================================================================

【功能】
    传入一个 Word 文档（.doc / .docx），根据 OCR 结果数据库（ocr_results.db）
    中已标注的 person_name_confidence，在文档所有图片中的人名文本框位置
    绘制高亮方框，替换原始图片并输出新文档。

【工作流程】
    1. 解析输入的 Word 文件路径 → 匹配数据库中的文档记录
    2. 从数据库读取该文档所有图片的 OCR 文本框（含 person_name_confidence）
    3. 对每张图片，在所有 person_name_confidence > 阈值 的文本框位置绘制方框
    4. 将修改后的图片精确替换回 Word 文档副本

【支持的方框样式】
    red-box               醒目红边框（可配颜色、粗细）
    yellow-highlight      黄色荧光笔半透明高亮（可配透明度、颜色）
    gaussian-blur         高斯模糊遮挡（可配模糊半径）

【参数】
    positional:
        <word_file>         输入的 Word 文档路径（.doc 或 .docx）

    -o, --output            输出文件路径（默认: 输入文件名 + _标注框）
    -s, --style             方框样式: red-box / yellow-highlight / gaussian-blur
                              （默认: yellow-highlight）
    -t, --thickness         边框粗细，像素（默认 3，仅 red-box 生效）
    -c, --color             方框颜色，支持名称/十六进制（默认 auto）
                              red-box 默认 red；yellow-highlight 默认 yellow
    -a, --alpha             高亮透明度 0~255（默认 128，仅 yellow-highlight 生效）
    -d, --dilation          膨胀半径，像素（默认 0，文本框向外扩展）
    -b, --blur-radius       高斯模糊半径（默认 8，仅 gaussian-blur 生效）
    -p, --threshold         人名置信度阈值（默认 0，只绘制 >= 该值的文本框）
    --db-path               OCR 数据库路径（默认: 自动探测）
    --doc-id                文档 ID（可选，用于精确匹配；不传则自动匹配文件名）

【示例】
    python "传入一个文件-绘制一些方框.py" word版_1.docx -s red-box -t 4
    python "传入一个文件-绘制一些方框.py" word版_1.doc  -s gaussian-blur -b 12
    python "传入一个文件-绘制一些方框.py" word版_1.docx -s yellow-highlight -a 160
    python "传入一个文件-绘制一些方框.py" word版_1.docx -s red-box -c '#FF0000' -d 5
    python "传入一个文件-绘制一些方框.py" word版_1.docx -p 0.5  --doc-id 3

【依赖】
    pip install pillow olefile
================================================================================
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


def get_person_textboxes(db_path, doc_id, threshold=0.0):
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
    parser.add_argument('-o', '--output', help='输出文件路径（默认: 输入文件名 + _标注框）')
    parser.add_argument('-s', '--style', choices=['red-box', 'yellow-highlight', 'gaussian-blur'],
                        default='yellow-highlight', help='方框样式（默认: yellow-highlight）')
    parser.add_argument('-t', '--thickness', type=int, default=3, help='边框粗细（默认 3，仅 red-box）')
    parser.add_argument('-c', '--color', default='auto', help='方框颜色（默认: red-box→red, yellow-highlight→yellow）')
    parser.add_argument('-a', '--alpha', type=int, default=128, help='高亮透明度 0~255（默认 128）')
    parser.add_argument('-d', '--dilation', type=float, default=0, help='膨胀半径，像素（默认 0）')
    parser.add_argument('-b', '--blur-radius', type=float, default=8, help='高斯模糊半径（默认 8）')
    parser.add_argument('-p', '--threshold', type=float, default=0, help='人名置信度阈值（默认 0）')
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
        root, ext = os.path.splitext(args.word_file)
        args.output = f"{root}_标注框{ext}"

    print(f"\n[替换] 写入 {args.output} ...")

    if doc_type == 'docx':
        replaced = replace_in_docx(args.word_file, args.output, replacements)
        print(f"[完成] 替换 {replaced} 张图片  →  {args.output}")
    else:
        success, fail = replace_in_doc(args.word_file, args.output, replacements_doc)
        print(f"[完成] 成功 {success} 张 / 失败 {fail} 张  →  {args.output}")


if __name__ == '__main__':
    main()