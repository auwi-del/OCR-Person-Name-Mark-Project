#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        OCR数据库工具（SQLite存储管理）
================================================================================

【功能说明】
    为OCR识别结果提供SQLite数据库的存储、查询、统计与导出功能。
    以"低耦合"为设计原则：所有函数只依赖传入的数据库连接，不依赖全局状态，
    既可作为命令行工具独立使用，也可作为模块被其他脚本导入调用。

【作为模块使用】
    from OCR数据库工具 import init_db, upsert_results, get_done_files

    conn = get_connection('ocr结果/ocr_results.db')
    init_db(conn)
    upsert_results(conn, results)          # 批量保存
    done = get_done_files(conn)            # 断点续传时查询已完成

【命令行使用】
    python OCR数据库工具.py init   <数据库文件>
    python OCR数据库工具.py stats  <数据库文件>
    python OCR数据库工具.py query  <数据库文件> [--failed] [--file 文件名] [--boxes 数量] [--limit N]
    python OCR数据库工具.py export <数据库文件> -o 输出.json [--pretty]

【数据库表结构】
    ocr_results (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,  -- 自增主键
        file         TEXT UNIQUE NOT NULL,               -- 图片文件名（唯一键，断点续传依据）
        path         TEXT,                               -- 图片完整路径
        success      INTEGER DEFAULT 0,                  -- 是否成功（1成功/0失败）
        nboxes       INTEGER DEFAULT 0,                  -- 识别文本框数量
        elapsed_ms   REAL DEFAULT 0,                     -- 单张识别耗时（毫秒）
        texts_json   TEXT,                               -- 识别文本内容（JSON数组）
        error        TEXT,                               -- 失败时的错误信息
        processed_at TEXT                                -- 处理时间
    )

【设计要点】
    - 使用 WAL 模式：写入与读取互不阻塞，崩溃后数据不损坏
    - INSERT OR REPLACE：以 file 为唯一键，重复写入幂等，天然支持断点续传
    - 每个批次只增量写入本批数据，避免全量重写的 O(n²) 问题

================================================================================
"""

import os
import sys
import json
import argparse
import sqlite3
from typing import List, Dict, Any, Optional, Set


# ========== 连接与建表 ==========

def get_connection(db_path: str) -> sqlite3.Connection:
    """打开（或创建）SQLite数据库连接，启用WAL模式

    参数:
        db_path: 数据库文件路径
    返回:
        sqlite3.Connection 连接对象
    """
    # 确保父目录存在
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent and not os.path.exists(parent):
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA journal_mode=WAL')      # WAL模式：读写不互斥，崩溃恢复更安全
    conn.execute('PRAGMA synchronous=NORMAL')    # 平衡性能与安全性
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """初始化数据库表结构（幂等，可重复调用）

    参数:
        conn: 数据库连接
    """
    conn.execute('''
        CREATE TABLE IF NOT EXISTS ocr_results (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            file         TEXT UNIQUE NOT NULL,
            path         TEXT,
            success      INTEGER DEFAULT 0,
            nboxes       INTEGER DEFAULT 0,
            elapsed_ms   REAL DEFAULT 0,
            texts_json   TEXT,
            error        TEXT,
            processed_at TEXT DEFAULT (datetime('now', 'localtime'))
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_file ON ocr_results(file)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_success ON ocr_results(success)')
    conn.commit()


# ========== 写入操作 ==========

def _result_to_row(result: Dict[str, Any]) -> tuple:
    """将OCR结果字典转换为数据库行元组

    参数:
        result: OCR结果字典（file/path/success/nboxes/elapsed_ms/texts/error）
    返回:
        与表字段顺序一致的元组
    """
    return (
        result.get('file', ''),
        result.get('path', ''),
        1 if result.get('success') else 0,
        result.get('nboxes', 0),
        result.get('elapsed_ms', 0.0),
        json.dumps(result.get('texts', []), ensure_ascii=False),
        result.get('error', None)
    )


def upsert_result(conn: sqlite3.Connection, result: Dict[str, Any]) -> None:
    """保存单条OCR结果（存在则覆盖，幂等）

    参数:
        conn:   数据库连接
        result: OCR结果字典
    """
    conn.execute('''
        INSERT OR REPLACE INTO ocr_results
        (file, path, success, nboxes, elapsed_ms, texts_json, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', _result_to_row(result))
    conn.commit()


def upsert_results(conn: sqlite3.Connection, results: List[Dict[str, Any]]) -> None:
    """批量保存OCR结果（单事务提交，速度快）

    参数:
        conn:    数据库连接
        results: OCR结果字典列表
    """
    if not results:
        return
    conn.executemany('''
        INSERT OR REPLACE INTO ocr_results
        (file, path, success, nboxes, elapsed_ms, texts_json, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', [_result_to_row(r) for r in results])
    conn.commit()


# ========== 查询操作 ==========

def get_done_files(conn: sqlite3.Connection, only_success: bool = False) -> Set[str]:
    """查询已处理过的文件名集合（用于断点续传）

    参数:
        conn:         数据库连接
        only_success: True时只返回成功的文件；False返回全部（含失败）
    返回:
        文件名集合
    """
    if only_success:
        rows = conn.execute('SELECT file FROM ocr_results WHERE success = 1').fetchall()
    else:
        rows = conn.execute('SELECT file FROM ocr_results').fetchall()
    return {r[0] for r in rows}


def row_to_result(row: tuple) -> Dict[str, Any]:
    """将数据库行转换为OCR结果字典

    参数:
        row: 数据库查询返回的行
    返回:
        OCR结果字典
    """
    return {
        'id': row[0],
        'file': row[1],
        'path': row[2],
        'success': bool(row[3]),
        'nboxes': row[4],
        'elapsed_ms': row[5],
        'texts': json.loads(row[6]) if row[6] else [],
        'error': row[7],
        'processed_at': row[8]
    }


def query_results(
    conn: sqlite3.Connection,
    failed_only: bool = False,
    file_filter: str = None,
    min_boxes: int = None,
    limit: int = None,
    order_by: str = 'id'
) -> List[Dict[str, Any]]:
    """按条件查询OCR结果

    参数:
        conn:        数据库连接
        failed_only: 只查询失败记录
        file_filter: 按文件名模糊过滤（LIKE %xxx%）
        min_boxes:   只查询文本框数 >= 该值的记录
        limit:       最多返回条数
        order_by:    排序字段（id/elapsed_ms/nboxes）
    返回:
        OCR结果字典列表
    """
    sql = 'SELECT * FROM ocr_results WHERE 1=1'
    params = []

    if failed_only:
        sql += ' AND success = 0'
    if file_filter:
        sql += ' AND file LIKE ?'
        params.append(f'%{file_filter}%')
    if min_boxes is not None:
        sql += ' AND nboxes >= ?'
        params.append(min_boxes)

    sql += f' ORDER BY {order_by}'
    if limit:
        sql += ' LIMIT ?'
        params.append(limit)

    rows = conn.execute(sql, params).fetchall()
    return [row_to_result(r) for r in rows]


def get_stats(conn: sqlite3.Connection) -> Dict[str, Any]:
    """统计数据库中的OCR结果概况

    参数:
        conn: 数据库连接
    返回:
        统计字典
    """
    total = conn.execute('SELECT COUNT(*) FROM ocr_results').fetchone()[0]
    success = conn.execute('SELECT COUNT(*) FROM ocr_results WHERE success = 1').fetchone()[0]
    failed = conn.execute('SELECT COUNT(*) FROM ocr_results WHERE success = 0').fetchone()[0]
    total_boxes = conn.execute(
        'SELECT COALESCE(SUM(nboxes), 0) FROM ocr_results WHERE success = 1'
    ).fetchone()[0]
    total_time = conn.execute(
        'SELECT COALESCE(SUM(elapsed_ms), 0) FROM ocr_results WHERE success = 1'
    ).fetchone()[0]

    return {
        'total_images': total,
        'success': success,
        'failed': failed,
        'total_boxes': total_boxes,
        'total_time_ms': round(total_time, 1),
        'avg_ms_per_image': round(total_time / success, 1) if success else 0
    }


# ========== 导出操作 ==========

def export_json(
    conn: sqlite3.Connection,
    output_path: str,
    pretty: bool = True,
    failed_only: bool = False
) -> str:
    """将数据库内容导出为JSON文件（兼容旧版all_results.json格式）

    参数:
        conn:         数据库连接
        output_path:  输出JSON文件路径
        pretty:       True时带缩进美化，False时紧凑输出
        failed_only:  只导出失败记录
    返回:
        输出文件路径
    """
    results = query_results(conn, failed_only=failed_only)
    stats = get_stats(conn)

    final = {
        'summary': stats,
        'results': results
    }

    with open(output_path, 'w', encoding='utf-8') as f:
        if pretty:
            json.dump(final, f, ensure_ascii=False, indent=2)
        else:
            json.dump(final, f, ensure_ascii=False)

    return output_path


# ========== 命令行入口 ==========

def _cmd_init(args):
    """命令行：初始化数据库"""
    conn = get_connection(args.db)
    init_db(conn)
    conn.close()
    print(f"✓ 数据库已初始化: {args.db}")


def _cmd_stats(args):
    """命令行：查看统计"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    stats = get_stats(conn)
    print("=" * 50)
    print("OCR数据库统计")
    print("=" * 50)
    for k, v in stats.items():
        print(f"  {k:<16}: {v}")
    print("=" * 50)
    conn.close()


def _cmd_query(args):
    """命令行：条件查询"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    results = query_results(
        conn,
        failed_only=args.failed,
        file_filter=args.file,
        min_boxes=args.boxes,
        limit=args.limit
    )
    for r in results:
        status = '✗ 失败' if not r['success'] else f"✓ {r['nboxes']}框"
        print(f"[{r['id']:>6}] {r['file']:<45s} {status:<8s} {r['elapsed_ms']:>8.1f}ms")
        if not r['success'] and r['error']:
            print(f"       错误: {r['error'][:80]}")
    print(f"\n共 {len(results)} 条记录")
    conn.close()


def _cmd_export(args):
    """命令行：导出JSON"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    out = export_json(conn, args.output, pretty=args.pretty, failed_only=args.failed)
    print(f"✓ 已导出: {out}")
    conn.close()


def main():
    """命令行入口：支持 init/stats/query/export 四个子命令"""
    parser = argparse.ArgumentParser(
        description='OCR数据库工具 - SQLite存储管理（初始化/统计/查询/导出）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 初始化数据库（也可由OCR脚本自动创建）
  python OCR数据库工具.py init ocr结果/ocr_results.db

  # 查看统计
  python OCR数据库工具.py stats ocr结果/ocr_results.db

  # 查询失败记录
  python OCR数据库工具.py query ocr结果/ocr_results.db --failed

  # 按文件名模糊查询
  python OCR数据库工具.py query ocr结果/ocr_results.db --file 验收

  # 查询文本框较多的图片
  python OCR数据库工具.py query ocr结果/ocr_results.db --boxes 50 --limit 10

  # 导出为JSON
  python OCR数据库工具.py export ocr结果/ocr_results.db -o all_results.json
        """
    )
    subparsers = parser.add_subparsers(dest='command', help='子命令')

    # init 子命令
    p_init = subparsers.add_parser('init', help='初始化数据库')
    p_init.add_argument('db', help='数据库文件路径')

    # stats 子命令
    p_stats = subparsers.add_parser('stats', help='查看统计')
    p_stats.add_argument('db', help='数据库文件路径')

    # query 子命令
    p_query = subparsers.add_parser('query', help='条件查询')
    p_query.add_argument('db', help='数据库文件路径')
    p_query.add_argument('--failed', action='store_true', help='只查询失败记录')
    p_query.add_argument('--file', help='按文件名模糊过滤')
    p_query.add_argument('--boxes', type=int, help='只查询文本框数>=该值的记录')
    p_query.add_argument('--limit', type=int, help='最多返回条数')

    # export 子命令
    p_export = subparsers.add_parser('export', help='导出为JSON')
    p_export.add_argument('db', help='数据库文件路径')
    p_export.add_argument('-o', '--output', default='ocr_results.json', help='输出JSON路径')
    p_export.add_argument('--pretty', action='store_true', help='美化输出（带缩进）')
    p_export.add_argument('--failed', action='store_true', help='只导出失败记录')

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    handlers = {
        'init': _cmd_init,
        'stats': _cmd_stats,
        'query': _cmd_query,
        'export': _cmd_export,
    }
    handlers[args.command](args)


if __name__ == '__main__':
    main()
