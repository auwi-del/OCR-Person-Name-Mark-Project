#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
            Word文档图片来源页补充工具（v2 - 整合版）
================================================================================

【功能说明】
    通过 Word COM 自动化，获取文档中每张图片的来源页码，
    并更新到 ocr_results.db 的 doc_images.source_page 字段。

    v2 整合改进：
    - 扫描页眉/页脚中的图片（来自 测试页码匹配.py）
    - 每个文档独立 Word 进程 + 重试机制（来自 _tmp_groundtruth.py）
    - 跟踪图片位置信息：main_inline / main_floating / header / footer
    - 自动清理 Word 进程，防止残留

    工作原理：
    1. 从数据库读取每个文档的图片列表（按 seq_in_doc 排序）
    2. 用 Word COM 打开文档，获取所有图片的页码：
       - InlineShapes（嵌入式图片）
       - Shapes（浮动图片）
       - 页眉/页脚中的图片
    3. 按文档顺序匹配（二进制提取的图片顺序 ≈ COM InlineShapes 顺序）
    4. 匹配成功则写入 source_page，不成功则留 NULL

    限制说明：
    - 仅支持 Windows + 安装了 Microsoft Word 或 WPS Office
    - 二进制提取的图片数 ≠ COM 图片数时，按最小数量匹配
    - 不修改已有非 NULL 的 source_page 值（除非 --force）

【使用方法】
    python 补充来源页.py [数据库路径] [选项]

【参数说明】
    [数据库路径]        : ocr_results.db 路径（默认：./ocr结果/ocr_results.db）
    --doc-id N          : 只处理指定 doc_id
    --force             : 强制覆盖已有的 source_page 值
    --dry-run           : 只显示将要更新的内容，不实际写入
    --no-cleanup        : 不自动关闭 Word 进程
    --retries N         : 每个文档的最大重试次数（默认：3）

【示例】
    python 补充来源页.py
    python 补充来源页.py ./ocr结果/ocr_results.db --doc-id 5
    python 补充来源页.py --dry-run
    python 补充来源页.py --force --retries 5

================================================================================
"""

import os
import sys
import time
import json
import sqlite3
import argparse
import subprocess
from pathlib import Path
from typing import List, Dict, Optional, Tuple


# ========== Word 进程管理 ==========

def cleanup_word():
    """关闭所有 Word 进程"""
    try:
        subprocess.run(['taskkill', '/F', '/IM', 'WINWORD.EXE'],
                       capture_output=True, timeout=10)
        time.sleep(0.5)
    except Exception:
        pass


# ========== COM 图片采集 ==========

def _collect_inline_shapes(doc) -> List[dict]:
    """采集主文档 InlineShapes（嵌入式图片）"""
    images = []
    try:
        for i in range(1, doc.InlineShapes.Count + 1):
            try:
                shape = doc.InlineShapes(i)
                page = shape.Range.Information(3)  # wdActiveEndPageNumber
                images.append({
                    'type': 'inline',
                    'location': 'main_inline',
                    'index': i,
                    'page': page,
                    'width_pt': round(shape.Width, 1),
                    'height_pt': round(shape.Height, 1),
                })
            except Exception:
                images.append({
                    'type': 'inline',
                    'location': 'main_inline',
                    'index': i,
                    'page': None,
                    'width_pt': 0,
                    'height_pt': 0,
                })
    except Exception:
        pass
    return images


def _collect_shapes(doc) -> List[dict]:
    """采集主文档 Shapes（浮动图片）"""
    images = []
    try:
        for i in range(1, doc.Shapes.Count + 1):
            try:
                shape = doc.Shapes(i)
                # 只处理图片类型 (type=13 = msoPicture)
                if shape.Type == 13:
                    try:
                        page = shape.Anchor.Information(3)
                    except Exception:
                        page = None
                    images.append({
                        'type': 'shape',
                        'location': 'main_floating',
                        'index': i,
                        'page': page,
                        'width_pt': round(shape.Width, 1),
                        'height_pt': round(shape.Height, 1),
                    })
            except Exception:
                pass
    except Exception:
        pass
    return images


def _collect_header_footer_images(doc) -> List[dict]:
    """采集页眉/页脚中的图片"""
    images = []
    try:
        for sec_idx in range(1, doc.Sections.Count + 1):
            section = doc.Sections(sec_idx)
            # 获取该节的起始页码（用于页眉页脚图片的页码回退）
            try:
                sec_page = section.Range.Information(3)
            except Exception:
                sec_page = None

            # 检查页眉（1=primary, 2=first page, 3=even pages）
            for hf_type in (1, 2, 3):
                try:
                    header = section.Headers(hf_type)
                    if header.Exists:
                        for i in range(1, header.Range.InlineShapes.Count + 1):
                            try:
                                shape = header.Range.InlineShapes(i)
                                # 页眉图片可能无法获取精确页码，使用节的起始页
                                try:
                                    page = shape.Range.Information(3)
                                except Exception:
                                    page = sec_page
                                images.append({
                                    'type': 'inline',
                                    'location': f'header_s{sec_idx}_h{hf_type}',
                                    'index': i,
                                    'page': page,
                                    'width_pt': round(shape.Width, 1),
                                    'height_pt': round(shape.Height, 1),
                                })
                            except Exception:
                                pass
                except Exception:
                    pass

                # 检查页脚
                try:
                    footer = section.Footers(hf_type)
                    if footer.Exists:
                        for i in range(1, footer.Range.InlineShapes.Count + 1):
                            try:
                                shape = footer.Range.InlineShapes(i)
                                try:
                                    page = shape.Range.Information(3)
                                except Exception:
                                    page = sec_page
                                images.append({
                                    'type': 'inline',
                                    'location': f'footer_s{sec_idx}_f{hf_type}',
                                    'index': i,
                                    'page': page,
                                    'width_pt': round(shape.Width, 1),
                                    'height_pt': round(shape.Height, 1),
                                })
                            except Exception:
                                pass
                except Exception:
                    pass
    except Exception:
        pass
    return images


def get_com_page_numbers(doc_path: str, retries: int = 3) -> Optional[List[dict]]:
    """通过 COM 获取文档中所有图片的页码（带重试）

    扫描范围：
    - 主文档 InlineShapes（嵌入式图片）
    - 主文档 Shapes（浮动图片，type=13）
    - 页眉/页脚中的图片

    参数:
        doc_path: Word 文档路径
        retries: 最大重试次数

    返回:
        [{'type': 'inline'|'shape', 'location': str, 'index': int,
          'page': int, 'width_pt': float, 'height_pt': float}, ...]
        失败返回 None
    """
    try:
        import win32com.client
    except ImportError:
        print("  错误: win32com 不可用，请安装 pywin32 (pip install pywin32)")
        return None

    for attempt in range(retries):
        word = None
        doc = None
        try:
            word = win32com.client.Dispatch('Word.Application')
            word.Visible = False
            word.DisplayAlerts = False
            word.ScreenUpdating = False

            doc = word.Documents.Open(
                os.path.abspath(doc_path),
                ReadOnly=True,
                AddToRecentFiles=False,
                ConfirmConversions=False
            )

            images = []
            images.extend(_collect_inline_shapes(doc))
            images.extend(_collect_shapes(doc))
            images.extend(_collect_header_footer_images(doc))

            doc.Close(False)
            word.Quit()
            del doc, word

            return images

        except Exception as e:
            try:
                if doc:
                    doc.Close(False)
            except Exception:
                pass
            try:
                if word:
                    word.Quit()
            except Exception:
                pass
            del doc, word

            if attempt < retries - 1:
                time.sleep(2)
                cleanup_word()
            else:
                return None

    return None


# ========== 匹配与更新 ==========

def match_and_update(
    conn: sqlite3.Connection,
    doc_id: int,
    doc_path: str,
    com_images: List[dict],
    dry_run: bool = False,
    force: bool = False
) -> Tuple[int, int, int]:
    """将 COM 获取的页码匹配到数据库中的图片

    策略：按文档顺序匹配（先 InlineShapes，再 Shapes）
    取两者最小数量进行 1:1 匹配。

    返回:
        (成功匹配数, 跳过数, 未匹配数)
    """
    db_images = conn.execute('''
        SELECT id, seq_in_doc, source_page
        FROM doc_images
        WHERE doc_id = ?
        ORDER BY seq_in_doc
    ''', (doc_id,)).fetchall()

    if not db_images:
        return 0, 0, 0

    # 分离主文档图片和页眉页脚图片
    main_images = [img for img in com_images if img['location'] in ('main_inline', 'main_floating')]
    hf_images = [img for img in com_images if img['location'] not in ('main_inline', 'main_floating')]

    # 合并：先主文档，再页眉页脚
    all_com_pages = []
    for img in main_images:
        if img['page'] is not None:
            all_com_pages.append(img['page'])
    for img in hf_images:
        if img['page'] is not None:
            all_com_pages.append(img['page'])

    if not all_com_pages:
        return 0, 0, len(db_images)

    matched = 0
    skipped = 0
    n_match = min(len(db_images), len(all_com_pages))

    for i in range(n_match):
        db_id, seq, existing_page = db_images[i]
        new_page = all_com_pages[i]

        if existing_page is not None and not force:
            skipped += 1
            continue

        if not dry_run:
            conn.execute(
                'UPDATE doc_images SET source_page = ? WHERE id = ?',
                (new_page, db_id)
            )
        matched += 1

    unmatched = len(db_images) - n_match + (n_match - matched - skipped)
    return matched, skipped, unmatched


# ========== 文档处理 ==========

def process_document(
    conn: sqlite3.Connection,
    doc_id: int,
    doc_path: str,
    retries: int = 3,
    dry_run: bool = False,
    force: bool = False
) -> dict:
    """处理单个文档

    返回:
        处理结果字典
    """
    doc_name = os.path.basename(doc_path)
    result = {
        'doc_id': doc_id,
        'doc_name': doc_name,
        'success': False,
        'db_count': 0,
        'com_count': 0,
        'com_inline': 0,
        'com_shape': 0,
        'com_hf': 0,
        'matched': 0,
        'skipped': 0,
        'unmatched': 0,
        'error': None
    }

    db_count = conn.execute(
        'SELECT COUNT(*) FROM doc_images WHERE doc_id = ?', (doc_id,)
    ).fetchone()[0]
    result['db_count'] = db_count

    if db_count == 0:
        result['success'] = True
        return result

    if not force:
        existing = conn.execute(
            'SELECT COUNT(*) FROM doc_images WHERE doc_id = ? AND source_page IS NOT NULL',
            (doc_id,)
        ).fetchone()[0]
        if existing == db_count:
            result['success'] = True
            result['skipped'] = db_count
            result['error'] = '已有全部页码，跳过'
            return result

    if not os.path.exists(doc_path):
        result['error'] = f'文档不存在: {doc_path}'
        return result

    com_images = get_com_page_numbers(doc_path, retries=retries)

    if com_images is None:
        result['error'] = 'COM 获取失败'
        return result

    result['com_count'] = len(com_images)
    result['com_inline'] = sum(1 for img in com_images if img['location'] == 'main_inline')
    result['com_shape'] = sum(1 for img in com_images if img['location'] == 'main_floating')
    result['com_hf'] = sum(1 for img in com_images if img['location'] not in ('main_inline', 'main_floating'))

    if not com_images:
        result['error'] = 'COM 未找到图片'
        return result

    matched, skipped, unmatched = match_and_update(
        conn, doc_id, doc_path, com_images,
        dry_run=dry_run, force=force
    )

    result['matched'] = matched
    result['skipped'] = skipped
    result['unmatched'] = unmatched
    result['success'] = True

    return result


# ========== 主入口 ==========

def main():
    parser = argparse.ArgumentParser(
        description='Word文档图片来源页补充工具（v2 - 整合版）',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        'db', nargs='?', default='./ocr结果/ocr_results.db',
        help='数据库路径（默认：./ocr结果/ocr_results.db）'
    )
    parser.add_argument('--doc-id', type=int, help='只处理指定 doc_id')
    parser.add_argument('--force', action='store_true', help='强制覆盖已有的 source_page')
    parser.add_argument('--dry-run', action='store_true', help='只显示，不写入')
    parser.add_argument('--no-cleanup', action='store_true', help='不自动关闭 Word 进程')
    parser.add_argument('--retries', type=int, default=3, help='每个文档的最大重试次数（默认：3）')

    args = parser.parse_args()

    db_path = args.db
    if not os.path.exists(db_path):
        print(f"数据库不存在: {db_path}")
        sys.exit(1)

    if not args.no_cleanup:
        cleanup_word()

    import OCR数据库工具 as dbmod
    conn = dbmod.get_connection(db_path)

    # 确保 source_page 列存在
    cols = [row[1] for row in conn.execute("PRAGMA table_info(doc_images)").fetchall()]
    if 'source_page' not in cols:
        print("正在添加 source_page 列...")
        conn.execute("ALTER TABLE doc_images ADD COLUMN source_page INTEGER DEFAULT NULL")
        conn.commit()
        print("✓ source_page 列已添加")

    if args.doc_id:
        docs = conn.execute(
            'SELECT id, doc_path, image_count FROM documents WHERE id = ?',
            (args.doc_id,)
        ).fetchall()
    else:
        docs = conn.execute(
            'SELECT id, doc_path, image_count FROM documents ORDER BY id'
        ).fetchall()

    if not docs:
        print("未找到要处理的文档")
        conn.close()
        sys.exit(1)

    print(f"找到 {len(docs)} 个文档待处理")
    if args.dry_run:
        print("(dry-run 模式，不实际写入)")
    print()

    total_matched = 0
    total_skipped = 0
    success_count = 0
    error_count = 0

    start_time = time.perf_counter()

    for doc_id, doc_path, image_count in docs:
        doc_name = os.path.basename(doc_path)

        result = process_document(
            conn, doc_id, doc_path,
            retries=args.retries,
            dry_run=args.dry_run, force=args.force
        )

        if result['success']:
            if result.get('error') == '已有全部页码，跳过':
                print(f"  {doc_name:<55} 跳过（已有 {result['skipped']} 个页码）")
            else:
                info = f"匹配 {result['matched']}/{result['db_count']}"
                com_parts = []
                if result['com_inline'] > 0:
                    com_parts.append(f"{result['com_inline']}i")
                if result['com_shape'] > 0:
                    com_parts.append(f"{result['com_shape']}s")
                if result['com_hf'] > 0:
                    com_parts.append(f"{result['com_hf']}h")
                if com_parts:
                    info += f" (COM={'+'.join(com_parts)})"
                if result['skipped'] > 0:
                    info += f" 跳过 {result['skipped']}"
                print(f"✓ {doc_name:<55} {info}")
            total_matched += result['matched']
            total_skipped += result['skipped']
            success_count += 1
        else:
            print(f"✗ {doc_name:<55} 错误: {result['error']}")
            error_count += 1

        if not args.no_cleanup:
            cleanup_word()
            time.sleep(0.5)

    elapsed = time.perf_counter() - start_time

    if not args.dry_run and total_matched > 0:
        conn.commit()
        print(f"\n✓ 已提交 {total_matched} 条更新到数据库")

    conn.close()

    print()
    print("=" * 60)
    print(f"处理完成！")
    print(f"  成功: {success_count} 个文档")
    print(f"  失败: {error_count} 个文档")
    print(f"  匹配: {total_matched} 张图片")
    print(f"  跳过: {total_skipped} 张图片")
    print(f"  耗时: {elapsed:.1f} 秒")
    print("=" * 60)


if __name__ == '__main__':
    main()
