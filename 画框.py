#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                         图片OCR画框工具（纯脚本版 v1）
================================================================================

【功能说明】
    遍历输入文件夹中的全部图片（递归，jpg/png），从 SQLite OCR 数据库中
    读取每张图片的文本框坐标，在图片上绘制检测框，另存到输出目录。

    完全自动化：一次命令行调用即可批量处理，无需人工介入、无需配置。

【工作流程】
    1. 递归扫描输入文件夹 → 收集所有 .jpg/.jpeg/.png 图片（忽略大小写）
    2. 以只读模式打开 OCR 数据库（绝不写入，安全）
    3. 按【文件名 basename】匹配数据库中的记录（rel_path / file 字段）
    4. 读取该记录的 ocr_texts 文本框坐标（四角点，8个浮点数）
    5. 用 Pillow 在图片上绘制检测框（四边形），可选标注文本
    6. 另存到输出目录，保持输入的子目录结构

【数据库表结构】（详见 OCR数据库工具.py）

    ocr_results (
        id, task_id, source, rel_path, file, path, file_hash, file_size,
        file_mtime, success, nboxes, elapsed_ms, model_version, error,
        processed_at
    )
    ocr_texts (
        id, result_id, seq, text, confidence,
        x1, y1, x2, y2, x3, y3, x4, y4      -- 四个角点坐标（顺序: 左上→右上→右下→左下）
    )

    匹配规则: 用图片文件名的 basename 与 ocr_results.rel_path（或 file）比对。
    若库中同 basename 存在多条记录（多来源/多次重跑），取 id 最大的（最新）。

【使用方法】
    python 画框.py <输入文件夹> [选项]

【参数说明】
    <输入文件夹>          : 必填。要画框的图片目录，递归扫描其中所有 jpg/png

    -d, --db <路径>       : OCR数据库文件（默认: ./ocr结果/ocr_results.db）
    -o, --output <路径>   : 输出根目录（默认: ./画框结果）
                            实际输出 = {输出根目录}/{输入文件夹名}/{输入内的相对子目录}
                            例: 输入 word图片/材料A，输出 ./画框结果/材料A/xxx.jpg

    --no-subdir           : 不递归子目录，只处理输入文件夹直接子级
    --limit N             : 最多处理 N 张图（测试用，默认不限制）
    --threshold T         : 只绘制置信度 >= T 的文本框（0~1，默认 0 即全部）
    --color <颜色>        : 框线颜色，支持名称/十六进制（默认 green）
                           如: red / #FF0000 / (255,0,0)
    --low-color <颜色>    : 低于 --threshold 的框使用该颜色（需配合 --threshold）
                           默认: 低置信度框仍用 --color
    --width N             : 框线宽度，像素（默认 2）
    --show-text           : 在框上方绘制识别出的文字（默认不绘制，保持画面干净）

【输出说明】
    - 输出目录自动创建；目录结构镜像输入文件夹
    - 图片格式保持不变（png→png, jpg→jpg）
    - 数据库中无记录的图片：默认【跳过】，结束后打印统计
      用 --copy-missing 可改为原样复制（不画框）到输出目录
    - 数据库记录存在但无文本框（nboxes=0）：默认仍复制原图，计入"无框"统计

【退出码】
    0 = 全部处理完成；1 = 输入参数错误/数据库打不开/没有找到图片

【依赖】
    pip install pillow
    （无需 OCR 引擎、无需数据库写入权限）

================================================================================
"""

import os
import sys
import sqlite3
import argparse
from pathlib import Path

from PIL import Image, ImageDraw


# ========== 图片文件收集 ==========

def find_image_files(root: str, recursive: bool = True) -> list:
    """递归收集目录下所有 jpg/jpeg/png 图片（忽略大小写）

    参数:
        root:      输入目录
        recursive: True 时递归子目录
    返回:
        排序后的图片绝对路径列表
    """
    root = Path(root).resolve()
    exts = {'.jpg', '.jpeg', '.png'}
    files = []
    if recursive:
        for ext in exts:
            files.extend(str(p) for p in root.rglob('*' + ext))
            files.extend(str(p) for p in root.rglob('*' + ext.upper()))
    else:
        for ext in exts:
            files.extend(str(p) for p in root.glob('*' + ext))
            files.extend(str(p) for p in root.glob('*' + ext.upper()))
    return sorted(set(files))


# ========== 数据库读取 ==========

def open_db_readonly(db_path: str) -> sqlite3.Connection:
    """只读模式打开 SQLite 数据库

    使用 uri=True + mode=ro，任何写入尝试都会抛错，
    确保画框过程绝不会改动数据库。
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"数据库文件不存在: {db_path}")
    uri = 'file:' + str(Path(db_path).resolve()).replace('\\', '/') + '?mode=ro'
    return sqlite3.connect(uri, uri=True)


def build_index(conn: sqlite3.Connection) -> dict:
    """建立 basename → 记录字典

    同 basename 多条记录（多来源/重跑）时取 id 最大的（最新写入）。
    """
    rows = conn.execute(
        "SELECT id, rel_path, file FROM ocr_results ORDER BY id"
    ).fetchall()
    index = {}
    for rid, rel_path, file in rows:
        key = rel_path or file  # 本项目 rel_path 即 basename
        index[key] = rid
    return index


def get_boxes(conn: sqlite3.Connection, result_id: int) -> list:
    """读取一条 OCR 记录的文本框（坐标 + 文本 + 置信度）"""
    rows = conn.execute(
        "SELECT text, confidence, x1,y1,x2,y2,x3,y3,x4,y4 "
        "FROM ocr_texts WHERE result_id = ? ORDER BY seq",
        (result_id,)
    ).fetchall()
    boxes = []
    for t in rows:
        boxes.append({
            'text': t[0],
            'confidence': t[1],
            'points': [(t[2], t[3]), (t[4], t[5]), (t[6], t[7]), (t[8], t[9])]
        })
    return boxes


# ========== 画框 ==========

def parse_color(color: str) -> tuple:
    """解析颜色参数 → RGB 元组（支持名称/#hex/(r,g,b)）"""
    try:
        if color.startswith('(') and color.endswith(')'):
            return tuple(int(x.strip()) for x in color[1:-1].split(','))
    except Exception:
        pass
    return ImageDraw.ImageColor.getrgb(color)


def draw_boxes(img: Image.Image, boxes: list, args) -> Image.Image:
    """在图片上绘制检测框，返回新图（不修改原图）

    box 的 points 是四个角点 [左上, 右上, 右下, 左下]，
    用四条直线连成四边形（支持旋转框）。
    """
    draw = ImageDraw.Draw(img)
    color_main = parse_color(args.color)
    color_low = parse_color(args.low_color) if args.low_color else color_main

    for b in boxes:
        pts = [(round(x), round(y)) for x, y in b['points']]
        # 置信度低于阈值 → 低置信度颜色
        color = color_main if b['confidence'] >= args.threshold else color_low

        # 画四条边（line 支持 width；polygon 不支持）
        for i in range(4):
            draw.line([pts[i], pts[(i + 1) % 4]], fill=color, width=args.width)

        # 可选：框上方标注文本
        if args.show_text and b['text']:
            label = b['text']
            # 取左上角附近位置
            x = pts[0][0]
            y = pts[0][1] - 14
            if y < 0:
                y = pts[0][1] + 4
            draw.text((x, y), label, fill=color)

    return img


# ========== 主流程 ==========

def main():
    parser = argparse.ArgumentParser(
        description='图片OCR画框工具：从OCR数据库读取文本框坐标并绘制到图片上',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 基本用法：处理整个目录，输出到 ./画框结果/目录名/
  python 画框.py word图片/材料A

  # 指定数据库与输出目录
  python 画框.py word图片/材料A -d ocr结果/ocr_results.db -o 我的画框

  # 只画置信度>=0.8的框，低置信度用红色
  python 画框.py word图片/材料A --threshold 0.8 --low-color red

  # 测试：只处理3张
  python 画框.py word图片/材料A --limit 3
        """
    )
    parser.add_argument('input', help='输入文件夹路径（递归扫描jpg/png）')
    parser.add_argument('-d', '--db', default='./ocr结果/ocr_results.db',
                        help='OCR数据库文件（默认: ./ocr结果/ocr_results.db）')
    parser.add_argument('-o', '--output', default='./画框结果',
                        help='输出根目录（默认: ./画框结果）')
    parser.add_argument('--no-subdir', action='store_true', help='不递归子目录')
    parser.add_argument('--limit', type=int, default=0, help='最多处理N张（测试用）')
    parser.add_argument('--threshold', type=float, default=0.0,
                        help='置信度阈值，只绘制>=该值的框（默认0=全部）')
    parser.add_argument('--color', default='green', help='框颜色（默认green）')
    parser.add_argument('--low-color', default='', help='低于阈值的框颜色（默认同--color）')
    parser.add_argument('--width', type=int, default=2, help='框线宽度（默认2）')
    parser.add_argument('--show-text', action='store_true', help='框上方标注识别文本')
    parser.add_argument('--copy-missing', action='store_true',
                        help='库中无记录的图片原样复制到输出目录（默认跳过）')

    args = parser.parse_args()

    # ---- 输入检查 ----
    input_path = Path(args.input).resolve()
    if not input_path.is_dir():
        print(f"✗ 输入不是有效目录: {args.input}")
        sys.exit(1)

    # ---- 收集图片 ----
    files = find_image_files(str(input_path), recursive=not args.no_subdir)
    if not files:
        print(f"✗ 未找到任何 jpg/png 图片: {args.input}")
        sys.exit(1)
    if args.limit > 0:
        files = files[:args.limit]

    # ---- 打开数据库（只读） ----
    try:
        conn = open_db_readonly(args.db)
    except Exception as e:
        print(f"✗ 数据库打开失败: {e}")
        sys.exit(1)
    index = build_index(conn)

    # ---- 输出目录 ----
    out_root = Path(args.output).resolve()
    dir_name = input_path.name  # 输入文件夹名，作为输出第一层
    print(f"输入目录  : {input_path}")
    print(f"数据库    : {Path(args.db).resolve()}")
    print(f"输出目录  : {out_root / dir_name}")
    print(f"图片数量  : {len(files)} 张")
    print()

    # ---- 逐张处理 ----
    n_ok, n_no_record, n_nobox, n_fail = 0, 0, 0, 0

    for i, f in enumerate(files, 1):
        fpath = Path(f)
        base = fpath.name

        # 输出路径：镜像输入目录结构
        rel_to_input = fpath.relative_to(input_path) if fpath.parent != input_path else Path(base)
        out_path = out_root / dir_name / rel_to_input
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # 匹配数据库
        result_id = index.get(base)
        if result_id is None:
            if args.copy_missing:
                try:
                    with Image.open(f) as im:
                        im.load()
                        im.save(out_path)
                except Exception:
                    n_fail += 1
                    print(f"✗ [{i}/{len(files)}] {base}: 复制失败")
                    continue
                n_no_record += 1
                print(f"- [{i}/{len(files)}] {base}: 库中无记录，已原样复制")
            else:
                n_no_record += 1
                print(f"- [{i}/{len(files)}] {base}: 库中无记录，跳过")
            continue

        boxes = get_boxes(conn, result_id)

        try:
            with Image.open(f) as im:
                img = im.convert('RGB') if im.mode not in ('RGB', 'RGBA', 'L') else im.copy()
                if boxes:
                    img = draw_boxes(img, boxes, args)
                img.save(out_path)
        except Exception as e:
            n_fail += 1
            print(f"✗ [{i}/{len(files)}] {base}: 处理失败 - {str(e)[:80]}")
            continue

        if not boxes:
            n_nobox += 1
            print(f"· [{i}/{len(files)}] {base}: 无文本框，原图复制")
        else:
            n_ok += 1
            print(f"✓ [{i}/{len(files)}] {base}: {len(boxes)} 个框 → {out_path.name}")

    conn.close()

    # ---- 汇总 ----
    print()
    print("=" * 60)
    print(f"处理完成！ 共 {len(files)} 张")
    print(f"  已画框     : {n_ok} 张")
    print(f"  无文本框   : {n_nobox} 张（原图复制）")
    print(f"  库中无记录 : {n_no_record} 张（{'原样复制' if args.copy_missing else '跳过'}）")
    print(f"  处理失败   : {n_fail} 张")
    print(f"  输出目录   : {out_root / dir_name}")
    print("=" * 60)


if __name__ == '__main__':
    main()
