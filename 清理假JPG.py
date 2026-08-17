#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        清理误提取的假JPG文件
================================================================================

【背景】
    Word文档图片提取脚本用 'ff d8 ff' 作为JPEG起点扫描二进制流，
    但PNG图片的压缩数据（zlib流）中恰好会出现 'ff d8 ff' 字节序列，
    导致把PNG内部数据误切为'伪JPEG'文件。
    这些伪JPG文件OCR时全部失败（cannot identify image file）。

【本脚本功能】
    1. 校验：确认每个失败JPG内部确实藏有完整PNG，且目录中已有相同PNG
    2. 删除：从 word图片 目录删除这25个假JPG文件
    3. 标记：数据库中对应记录打上标记 FAKE_JPG_DUP_PNG（保留痕迹，不删记录）
    4. 统计：打印清理前后对比

【使用方法】
    python 清理假JPG.py
"""

import os
import sys
import struct
import sqlite3
import hashlib
from pathlib import Path

# 项目根目录
BASE = Path(__file__).resolve().parent
DB_PATH = BASE / 'ocr结果' / 'ocr_results.db'
IMG_ROOT = BASE / 'word图片'

MARK_TEXT = 'FAKE_JPG_DUP_PNG'


def find_png(data: bytes, offset: int = 0):
    """在字节流中查找完整PNG，返回 (起点, 终点)；找不到返回 (None, None)"""
    i = data.find(b'\x89PNG\r\n\x1a\n', offset)
    if i < 0:
        return None, None
    pos = i + 8
    while pos + 8 <= len(data):
        length = struct.unpack('>I', data[pos:pos+4])[0]
        chunk_type = data[pos+4:pos+8]
        end = pos + 12 + length
        if end > len(data):
            return None, None
        if chunk_type == b'IEND':
            return i, end
        pos = end
    return None, None


def verify_and_clean(delete: bool = False):
    """校验并清理假JPG

    参数:
        delete: True=实际删除文件+标记数据库；False=仅校验预览
    返回:
        校验通过的假JPG列表 [(file, path, 对应PNG路径)]
    """
    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    rows = conn.execute(
        "SELECT file, path FROM ocr_results WHERE success=0 AND error LIKE '%cannot identify%'"
    ).fetchall()
    conn.close()
    print(f"数据库失败记录: {len(rows)} 条")

    # 预扫描目录中所有PNG的哈希（只算一次，避免反复读文件）
    png_index = {}  # hash -> [相对路径...]
    for p in IMG_ROOT.rglob('*.png'):
        try:
            h = hashlib.md5(p.read_bytes()).hexdigest()
            png_index.setdefault(h, []).append(str(p.relative_to(IMG_ROOT)))
        except OSError:
            pass
    print(f"目录中PNG: {len(png_index)} 个唯一哈希")

    verified = []
    for file, path in rows:
        p = Path(path)
        if not p.exists():
            print(f"  ✗ 文件已不存在: {file}")
            continue
        blob = p.read_bytes()

        # 1. 内部必须有完整PNG
        s, e = find_png(blob)
        if not s:
            print(f"  ✗ 内部无完整PNG: {file}")
            continue
        inner = blob[s:e]
        inner_hash = hashlib.md5(inner).hexdigest()

        # 2. 目录中必须有相同PNG
        dup = png_index.get(inner_hash, [])
        if not dup:
            print(f"  ✗ 目录中无相同PNG（此图可能唯一，不能删）: {file}")
            continue

        verified.append((file, path, dup[0]))
        print(f"  ✓ {file[-42:]:<44} == {dup[0][-36:]}")

    print(f"\n校验通过: {len(verified)}/{len(rows)}")

    if not delete:
        print("（预览模式，未执行删除。加 --delete 参数执行）")
        return verified

    # 执行删除
    deleted = 0
    for file, path, dup_rel in verified:
        p = Path(path)
        try:
            p.unlink()
            deleted += 1
            print(f"  🗑  已删除文件: {p.name}")
        except OSError as e:
            print(f"  ✗ 删除失败: {p.name} ({e})")

    # 数据库标记（不删除记录，保留痕迹）
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.execute(
        """UPDATE ocr_results SET error = ?
           WHERE success = 0 AND file IN ({})""".format(
            ','.join('?' * len(verified))),
        [MARK_TEXT] + [f for f, _, _ in verified]
    )
    conn.commit()
    conn.close()

    print(f"\n完成: 删除文件 {deleted} 个，数据库标记 {cur.rowcount} 条")
    return verified


if __name__ == '__main__':
    delete = '--delete' in sys.argv
    verify_and_clean(delete=delete)
