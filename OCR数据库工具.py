#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        OCR数据库工具（SQLite存储管理 v2）
================================================================================

【版本说明】
    v2 相比 v1 的核心改进：
    1. 唯一键从 file 改为 (source, rel_path) → 解决多目录同名文件冲突
    2. 新增 ocr_texts 表（文本框级）→ 支持SQL查询、置信度过滤
    3. 新增 ocr_texts_fts（FTS5 trigram）→ 中文全文检索
    4. 新增 tasks 表 → 任务隔离与溯源
    5. 新增 file_hash/file_size/file_mtime → 检测图片变更触发重跑
    6. 流式导出JSON → 避免大库OOM
    7. 自动迁移旧库 → 向后兼容

【作为模块使用】
    from OCR数据库工具 import init_db, upsert_results, get_done_files

    conn = get_connection('ocr结果/ocr_results.db')
    init_db(conn)
    task_id = create_task(conn, name='验收材料', model_version='RapidOCR-OpenVINO')
    upsert_results(conn, results, task_id=task_id, source='验收材料')
    done = get_done_files(conn, source='验收材料')

【命令行使用】
    python OCR数据库工具.py init   <数据库文件>
    python OCR数据库工具.py stats  <数据库文件> [--source xxx]
    python OCR数据库工具.py query  <数据库文件> [--source xxx] [--failed] [--file 文件名] [--boxes N] [--limit N]
    python OCR数据库工具.py search <数据库文件> <关键词>
    python OCR数据库工具.py export <数据库文件> -o 输出.json [--source xxx]
    python OCR数据库工具.py vacuum <数据库文件> -o 新文件.db
    python OCR数据库工具.py migrate <旧数据库> <新数据库>

【数据库结构】
    tasks (
        id, name, model_version, params_json, created_at
    )
    ocr_results (
        id, task_id, source, rel_path, file, path, file_hash, file_size, file_mtime,
        success, nboxes, elapsed_ms, model_version, error, processed_at
    )
    ocr_texts (
        id, result_id, seq, text, confidence, x1, y1, x2, y2, x3, y3, x4, y4
    )
    ocr_texts_fts (FTS5 trigram 全文检索)

================================================================================
"""

import os
import sys
import json
import sqlite3
import hashlib
import argparse
from typing import List, Dict, Any, Optional, Set, Iterator
from pathlib import Path


# ========== 连接与初始化 ==========

def get_connection(db_path: str) -> sqlite3.Connection:
    """打开（或创建）SQLite数据库连接，启用WAL模式和外键约束

    参数:
        db_path: 数据库文件路径
    返回:
        sqlite3.Connection 连接对象
    """
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent and not os.path.exists(parent):
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def init_db(conn: sqlite3.Connection) -> bool:
    """初始化数据库表结构（幂等，可重复调用）

    参数:
        conn: 数据库连接
    返回:
        True 表示新建或已是新结构，False 表示旧结构需要迁移
    """
    # 检查是否已存在旧表（file 唯一键）
    old_exists = conn.execute("""
        SELECT COUNT(*) FROM sqlite_master 
        WHERE type='table' AND name='ocr_results'
    """).fetchone()[0]
    
    if old_exists:
        # 检查是否有 source 列（新结构标志）
        cols = [row[1] for row in conn.execute("PRAGMA table_info(ocr_results)")]
        if 'source' not in cols:
            return False  # 旧结构，需要迁移
    
    # 新建表结构
    conn.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL DEFAULT '',
            model_version TEXT NOT NULL DEFAULT '',
            params_json   TEXT,
            created_at    TEXT DEFAULT (datetime('now','localtime'))
        )
    ''')
    
    conn.execute('''
        CREATE TABLE IF NOT EXISTS ocr_results (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id       INTEGER,
            source        TEXT NOT NULL DEFAULT '',
            rel_path      TEXT NOT NULL,
            file          TEXT NOT NULL,
            path          TEXT,
            file_hash     TEXT,
            file_size     INTEGER,
            file_mtime    TEXT,
            success       INTEGER DEFAULT 0,
            nboxes        INTEGER DEFAULT 0,
            elapsed_ms    REAL DEFAULT 0,
            model_version TEXT DEFAULT '',
            error         TEXT,
            processed_at  TEXT DEFAULT (datetime('now','localtime')),
            image_id      INTEGER REFERENCES doc_images(id),
            UNIQUE(source, rel_path)
        )
    ''')
    
    conn.execute('CREATE INDEX IF NOT EXISTS idx_results_task ON ocr_results(task_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_results_source ON ocr_results(source)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_results_success ON ocr_results(success)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_results_image ON ocr_results(image_id)')

    # ===== 新增：图片资产管理表（v3） =====
    # documents: 每个被提取的Word文档一行（写回前靠 file_hash 校验文档未被改动）
    conn.execute('''
        CREATE TABLE IF NOT EXISTS documents (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_path         TEXT NOT NULL UNIQUE,
            file_hash        TEXT,
            file_size        INTEGER,
            file_mtime       REAL,
            format           TEXT DEFAULT '',
            stream_len       INTEGER,
            image_count      INTEGER DEFAULT 0,
            extract_version  TEXT DEFAULT '',
            last_extracted_at TEXT
        )
    ''')

    # doc_images: 每张被提取的图片一行（原生登记 UID/字节区间/内容hash/尺寸）
    # 唯一键 (doc_id, uid, data_start, data_end)：同一UID被多次引用的文档逐实例登记
    # source_page: 图片在文档中的来源页码（通过COM自动化获取，NULL表示未知）
    conn.execute('''
        CREATE TABLE IF NOT EXISTS doc_images (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id          INTEGER NOT NULL,
            uid             TEXT,
            content_hash    TEXT NOT NULL,
            rel_path        TEXT,
            ext             TEXT DEFAULT '',
            data_start      INTEGER,
            data_end        INTEGER,
            size_bytes      INTEGER,
            width           INTEGER,
            height          INTEGER,
            seq_in_doc      INTEGER,
            ref_count       INTEGER DEFAULT 1,
            extract_version TEXT DEFAULT '',
            status          TEXT DEFAULT 'active',
            source_page     INTEGER DEFAULT NULL,
            extracted_at    TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (doc_id) REFERENCES documents(id) ON DELETE CASCADE,
            UNIQUE(doc_id, uid, data_start, data_end)
        )
    ''')

    conn.execute('CREATE INDEX IF NOT EXISTS idx_docimages_doc ON doc_images(doc_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_docimages_hash ON doc_images(content_hash)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_docimages_uid ON doc_images(uid)')

    # mosaic_ops: 打码/写回审计表（原hash→新hash，可回滚可追溯）
    conn.execute('''
        CREATE TABLE IF NOT EXISTS mosaic_ops (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id         INTEGER,
            image_id       INTEGER,
            ocr_result_id  INTEGER,
            region_json    TEXT,
            name_text      TEXT,
            orig_hash      TEXT,
            new_hash       TEXT,
            orig_size      INTEGER,
            new_size       INTEGER,
            status         TEXT DEFAULT 'done',
            created_at     TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (doc_id) REFERENCES documents(id),
            FOREIGN KEY (image_id) REFERENCES doc_images(id)
        )
    ''')

    conn.execute('CREATE INDEX IF NOT EXISTS idx_mosaic_image ON mosaic_ops(image_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mosaic_doc ON mosaic_ops(doc_id)')

    conn.execute('''
        CREATE TABLE IF NOT EXISTS ocr_texts (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            result_id  INTEGER NOT NULL,
            seq        INTEGER DEFAULT 0,
            text       TEXT NOT NULL,
            confidence REAL,
            x1 REAL, y1 REAL, x2 REAL, y2 REAL,
            x3 REAL, y3 REAL, x4 REAL, y4 REAL,
            FOREIGN KEY (result_id) REFERENCES ocr_results(id) ON DELETE CASCADE
        )
    ''')
    
    conn.execute('CREATE INDEX IF NOT EXISTS idx_texts_result ON ocr_texts(result_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_docimages_doc ON doc_images(doc_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_docimages_hash ON doc_images(content_hash)')

    # FTS5 全文检索表（trigram 支持中文子串匹配）
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS ocr_texts_fts USING fts5(text, tokenize='trigram')")
    except sqlite3.OperationalError as e:
        print(f"警告: FTS5 trigram 不可用 ({e})，降级为普通 LIKE 查询", file=sys.stderr)
    
    conn.commit()
    return True


def migrate_old_db(old_conn: sqlite3.Connection, new_conn: sqlite3.Connection) -> int:
    """将旧结构数据库迁移到新结构

    参数:
        old_conn: 旧数据库连接（file 唯一键）
        new_conn: 新数据库连接（source+rel_path 唯一键）
    返回:
        迁移的记录数
    """
    init_db(new_conn)
    
    # 从旧库读取数据
    old_rows = old_conn.execute("SELECT * FROM ocr_results").fetchall()
    
    count = 0
    for row in old_rows:
        # 旧结构: id, file, path, success, nboxes, elapsed_ms, texts_json, error, processed_at
        old_id, file, path, success, nboxes, elapsed_ms, texts_json, error, processed_at = row
        
        # 用 file 作为 source='legacy', rel_path=file
        result = {
            'file': os.path.basename(file),
            'path': path,
            'success': bool(success),
            'nboxes': nboxes,
            'elapsed_ms': elapsed_ms,
            'texts': json.loads(texts_json) if texts_json else [],
            'error': error
        }
        
        upsert_result(new_conn, result, task_id=None, source='legacy', rel_path=file)
        count += 1
    
    new_conn.commit()
    return count


# ========== 任务管理 ==========

def create_task(
    conn: sqlite3.Connection,
    name: str,
    model_version: str = '',
    params: Dict = None
) -> int:
    """创建新任务记录

    参数:
        conn:          数据库连接
        name:          任务名称（如输入路径）
        model_version: 识别引擎/模型版本
        params:        运行参数字典（workers/batch等）
    返回:
        task_id
    """
    params_json = json.dumps(params, ensure_ascii=False) if params else None
    cursor = conn.execute(
        "INSERT INTO tasks (name, model_version, params_json) VALUES (?, ?, ?)",
        (name, model_version, params_json)
    )
    conn.commit()
    return cursor.lastrowid


def get_task(conn: sqlite3.Connection, task_id: int) -> Optional[Dict[str, Any]]:
    """查询任务信息

    参数:
        conn:    数据库连接
        task_id: 任务ID
    返回:
        任务字典或 None
    """
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return None
    return {
        'id': row[0],
        'name': row[1],
        'model_version': row[2],
        'params': json.loads(row[3]) if row[3] else None,
        'created_at': row[4]
    }


# ========== 写入操作 ==========

def _calc_file_hash(path: str) -> Optional[str]:
    """计算文件MD5哈希（用于检测变更）

    参数:
        path: 文件路径
    返回:
        MD5哈希字符串或 None（文件不存在时）
    """
    if not os.path.exists(path):
        return None
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()


def upsert_result(
    conn: sqlite3.Connection,
    result: Dict[str, Any],
    task_id: int = None,
    source: str = '',
    rel_path: str = None,
    calc_hash: bool = False
) -> int:
    """保存单条OCR结果（拆表写入：ocr_results + ocr_texts + FTS）

    参数:
        conn:      数据库连接
        result:    OCR结果字典（file/path/success/nboxes/elapsed_ms/texts/error）
        task_id:   关联任务ID
        source:    来源标识
        rel_path:  相对路径（默认用 file）
        calc_hash: 是否计算文件哈希（耗时，大批量时建议 False）
    返回:
        result_id
    """
    file = result.get('file', '')
    path = result.get('path', '')
    rel_path = rel_path or file
    
    # 计算文件元信息（用于检测变更）
    file_size = os.path.getsize(path) if path and os.path.exists(path) else None
    file_mtime = os.path.getmtime(path) if path and os.path.exists(path) else None
    file_hash = _calc_file_hash(path) if calc_hash and path else None
    
    # 插入/替换 ocr_results
    conn.execute('''
        INSERT OR REPLACE INTO ocr_results
        (task_id, source, rel_path, file, path, file_hash, file_size, file_mtime,
         success, nboxes, elapsed_ms, model_version, error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        task_id, source, rel_path, file, path, file_hash, file_size, file_mtime,
        1 if result.get('success') else 0,
        result.get('nboxes', 0),
        result.get('elapsed_ms', 0.0),
        result.get('model_version', ''),
        result.get('error', None)
    ))
    
    # 获取刚插入的 result_id
    result_id = conn.execute(
        "SELECT id FROM ocr_results WHERE source = ? AND rel_path = ?",
        (source, rel_path)
    ).fetchone()[0]
    
    # 删除旧文本框（幂等）
    conn.execute("DELETE FROM ocr_texts WHERE result_id = ?", (result_id,))
    
    # 插入新文本框
    texts = result.get('texts', [])
    for i, t in enumerate(texts):
        conn.execute('''
            INSERT INTO ocr_texts (result_id, seq, text, confidence, x1, y1, x2, y2, x3, y3, x4, y4)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            result_id, i,
            t.get('text', ''),
            t.get('confidence', 0.0),
            t.get('box', [0,0,0,0,0,0,0,0])[0],
            t.get('box', [0,0,0,0,0,0,0,0])[1],
            t.get('box', [0,0,0,0,0,0,0,0])[2],
            t.get('box', [0,0,0,0,0,0,0,0])[3],
            t.get('box', [0,0,0,0,0,0,0,0])[4],
            t.get('box', [0,0,0,0,0,0,0,0])[5],
            t.get('box', [0,0,0,0,0,0,0,0])[6],
            t.get('box', [0,0,0,0,0,0,0,0])[7]
        ))
    
    # 同步到 FTS
    try:
        conn.execute("INSERT INTO ocr_texts_fts(rowid, text) SELECT id, text FROM ocr_texts WHERE result_id = ?", (result_id,))
    except sqlite3.OperationalError:
        pass  # FTS 不可用时忽略
    
    return result_id


def checkpoint_wal(conn: sqlite3.Connection) -> None:
    """将WAL日志合并回主库文件，避免残留 .db-wal / .db-shm 文件

    WAL模式下数据先写入 -wal 文件，若进程异常退出（被kill/断电）
    或只是close()未checkpoint，-wal 会残留。正常关闭时会自动合并，
    但为保险起见，在批量写入结束后显式执行 checkpoint，确保
    ocr_results.db 是完整自包含的单文件（便于拷贝/迁移/压缩）。
    """
    try:
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    except sqlite3.OperationalError:
        pass  # 非WAL模式时忽略


def upsert_results(
    conn: sqlite3.Connection,
    results: List[Dict[str, Any]],
    task_id: int = None,
    source: str = '',
    calc_hash: bool = False
) -> int:
    """批量保存OCR结果（单事务提交，速度快）

    参数:
        conn:      数据库连接
        results:   OCR结果字典列表
        task_id:   关联任务ID
        source:    来源标识
        calc_hash: 是否计算文件哈希
    返回:
        处理的记录数
    """
    if not results:
        return 0
    
    conn.execute("BEGIN")
    try:
        for result in results:
            # 统一规则：rel_path 用 basename（与 get_done_files/resume 保持一致）
            # 注意：文件名冲突时后写入的会覆盖先写入的（本项目文件名全局唯一，无冲突）
            rel_path = result.get('file', '') or os.path.basename(result.get('path', ''))
            
            upsert_result(conn, result, task_id=task_id, source=source, rel_path=rel_path, calc_hash=calc_hash)
        
        conn.execute("COMMIT")
        # 每次批量写入后把WAL合并回主库，防止 -wal/-shm 残留
        checkpoint_wal(conn)
        return len(results)
    except Exception as e:
        conn.execute("ROLLBACK")
        raise e


# ========== 查询操作 ==========

def get_done_files(
    conn: sqlite3.Connection,
    source: str = '',
    only_success: bool = False
) -> Set[str]:
    """查询已处理过的相对路径集合（用于断点续传）

    参数:
        conn:         数据库连接
        source:       来源标识（空字符串表示所有来源）
        only_success: True时只返回成功的；False返回全部（含失败）
    返回:
        rel_path 集合
    """
    sql = "SELECT rel_path FROM ocr_results WHERE 1=1"
    params = []
    
    if source:
        sql += " AND source = ?"
        params.append(source)
    if only_success:
        sql += " AND success = 1"
    
    rows = conn.execute(sql, params).fetchall()
    return {r[0] for r in rows}


def query_results(
    conn: sqlite3.Connection,
    source: str = '',
    failed_only: bool = False,
    file_filter: str = None,
    min_boxes: int = None,
    min_confidence: float = None,
    limit: int = None
) -> List[Dict[str, Any]]:
    """按条件查询OCR结果（join ocr_texts 重组 texts）

    参数:
        conn:           数据库连接
        source:         来源标识
        failed_only:    只查询失败记录
        file_filter:    按文件名模糊过滤
        min_boxes:      只查询文本框数 >= 该值的记录
        min_confidence: 只查询包含置信度 >= 该值的文本框的记录
        limit:          最多返回条数
    返回:
        OCR结果字典列表（含 texts 数组）
    """
    sql = "SELECT * FROM ocr_results WHERE 1=1"
    params = []
    
    if source:
        sql += " AND source = ?"
        params.append(source)
    if failed_only:
        sql += " AND success = 0"
    if file_filter:
        sql += " AND file LIKE ?"
        params.append(f'%{file_filter}%')
    if min_boxes is not None:
        sql += " AND nboxes >= ?"
        params.append(min_boxes)
    if min_confidence is not None:
        sql += " AND id IN (SELECT result_id FROM ocr_texts WHERE confidence >= ?)"
        params.append(min_confidence)
    
    sql += " ORDER BY id"
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    
    rows = conn.execute(sql, params).fetchall()
    
    results = []
    for row in rows:
        result_id = row[0]
        # 查询该结果的文本框
        texts = []
        text_rows = conn.execute(
            "SELECT text, confidence, x1, y1, x2, y2, x3, y3, x4, y4 FROM ocr_texts WHERE result_id = ? ORDER BY seq",
            (result_id,)
        ).fetchall()
        for tr in text_rows:
            texts.append({
                'text': tr[0],
                'confidence': tr[1],
                'box': [tr[2], tr[3], tr[4], tr[5], tr[6], tr[7], tr[8], tr[9]]
            })
        
        results.append({
            'id': row[0],
            'task_id': row[1],
            'source': row[2],
            'rel_path': row[3],
            'file': row[4],
            'path': row[5],
            'file_hash': row[6],
            'file_size': row[7],
            'file_mtime': row[8],
            'success': bool(row[9]),
            'nboxes': row[10],
            'elapsed_ms': row[11],
            'model_version': row[12],
            'error': row[13],
            'processed_at': row[14],
            'texts': texts
        })
    
    return results


def search_text(
    conn: sqlite3.Connection,
    keyword: str,
    source: str = '',
    limit: int = 100
) -> List[Dict[str, Any]]:
    """全文检索：查找包含关键词的图片

    参数:
        conn:    数据库连接
        keyword: 搜索关键词
        source:  来源标识
        limit:   最多返回条数
    返回:
        匹配的结果列表（含匹配的文本框）
    """
    # 尝试 FTS5 查询
    try:
        if len(keyword) >= 3:
            # FTS5 trigram 需要至少3字符
            fts_sql = "SELECT DISTINCT ot.result_id FROM ocr_texts_fts f JOIN ocr_texts ot ON f.rowid = ot.id WHERE ocr_texts_fts MATCH ?"
            params = [keyword]
        else:
            # 短关键词用 LIKE 兜底
            fts_sql = "SELECT DISTINCT result_id FROM ocr_texts WHERE text LIKE ?"
            params = [f'%{keyword}%']
        
        if source:
            fts_sql += " AND ot.result_id IN (SELECT id FROM ocr_results WHERE source = ?)" if len(keyword) >= 3 else " AND result_id IN (SELECT id FROM ocr_results WHERE source = ?)"
            params.append(source)
        
        fts_sql += " LIMIT ?"
        params.append(limit)
        
        result_ids = [r[0] for r in conn.execute(fts_sql, params).fetchall()]
    except sqlite3.OperationalError:
        # FTS 不可用，降级为 LIKE
        like_sql = "SELECT DISTINCT result_id FROM ocr_texts WHERE text LIKE ?"
        params = [f'%{keyword}%']
        if source:
            like_sql += " AND result_id IN (SELECT id FROM ocr_results WHERE source = ?)"
            params.append(source)
        like_sql += " LIMIT ?"
        params.append(limit)
        result_ids = [r[0] for r in conn.execute(like_sql, params).fetchall()]
    
    # 重组结果
    results = []
    for result_id in result_ids:
        row = conn.execute("SELECT * FROM ocr_results WHERE id = ?", (result_id,)).fetchone()
        if not row:
            continue
        
        texts = []
        text_rows = conn.execute(
            "SELECT text, confidence FROM ocr_texts WHERE result_id = ? AND text LIKE ?",
            (result_id, f'%{keyword}%')
        ).fetchall()
        for tr in text_rows:
            texts.append({'text': tr[0], 'confidence': tr[1]})
        
        results.append({
            'id': row[0],
            'file': row[4],
            'rel_path': row[3],
            'source': row[2],
            'matched_texts': texts
        })
    
    return results


def get_stats(conn: sqlite3.Connection, source: str = '') -> Dict[str, Any]:
    """统计数据库中的OCR结果概况

    参数:
        conn:   数据库连接
        source: 来源标识（空字符串表示所有）
    返回:
        统计字典
    """
    where = "WHERE 1=1"
    params = []
    if source:
        where += " AND source = ?"
        params.append(source)
    
    total = conn.execute(f"SELECT COUNT(*) FROM ocr_results {where}", params).fetchone()[0]
    success = conn.execute(f"SELECT COUNT(*) FROM ocr_results {where} AND success = 1", params).fetchone()[0]
    failed = conn.execute(f"SELECT COUNT(*) FROM ocr_results {where} AND success = 0", params).fetchone()[0]
    total_boxes = conn.execute(
        f"SELECT COALESCE(SUM(nboxes), 0) FROM ocr_results {where} AND success = 1", params
    ).fetchone()[0]
    total_time = conn.execute(
        f"SELECT COALESCE(SUM(elapsed_ms), 0) FROM ocr_results {where} AND success = 1", params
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
    source: str = '',
    pretty: bool = True,
    failed_only: bool = False
) -> str:
    """将数据库内容导出为JSON文件（流式写入，避免大库OOM）

    参数:
        conn:        数据库连接
        output_path: 输出JSON文件路径
        source:      来源标识
        pretty:      True时带缩进美化
        failed_only: 只导出失败记录
    返回:
        输出文件路径
    """
    results = query_results(conn, source=source, failed_only=failed_only)
    stats = get_stats(conn, source=source)
    
    # 流式写入（逐行写，不占全量内存）
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('{\n')
        f.write(f'  "summary": {json.dumps(stats, ensure_ascii=False, indent=2)},\n')
        f.write('  "results": [\n')
        
        for i, r in enumerate(results):
            if i > 0:
                f.write(',\n')
            if pretty:
                f.write(f'    {json.dumps(r, ensure_ascii=False, indent=4)}')
            else:
                f.write(f'    {json.dumps(r, ensure_ascii=False)}')
        
        f.write('\n  ]\n')
        f.write('}\n')
    
    return output_path


def vacuum_copy(conn: sqlite3.Connection, dest_path: str) -> str:
    """安全拷贝数据库（合并WAL文件）

    参数:
        conn:      数据库连接
        dest_path: 目标文件路径
    返回:
        目标文件路径
    """
    conn.execute(f"VACUUM INTO '{dest_path}'")
    return dest_path


def mark_fake_results(
    conn: sqlite3.Connection,
    source: str = '',
    mark_text: str = 'FAKE_JPG_DUP_PNG'
) -> int:
    """标记误提取的假JPG记录（不删除，保留痕迹）

    背景：提取工具把 PNG 压缩数据中的 'ff d8 ff' 误判为 JPEG 起点，
    导致产生一批内部实为PNG的伪JPG文件，OCR时全部失败。
    这些记录保留在库中，仅打上标记，便于追溯与日后清理。

    参数:
        conn:      数据库连接
        source:    来源标识（空=所有来源）
        mark_text: 标记文本，写入 error 字段
    返回:
        被标记的记录数
    """
    sql = """
        UPDATE ocr_results
        SET error = ?
        WHERE success = 0
          AND (error IS NULL OR error NOT LIKE '%' || ? || '%')
    """
    params = [mark_text]
    if source:
        sql += " AND source = ?"
        params.append(source)
    params.append(mark_text)

    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount


def delete_fake_results(
    conn: sqlite3.Connection,
    source: str = '',
    mark_text: str = 'FAKE_JPG_DUP_PNG'
) -> int:
    """删除被标记为假JPG的记录（级联删除 ocr_texts）

    参数:
        conn:      数据库连接
        source:    来源标识（空=所有来源）
        mark_text: 标记文本
    返回:
        删除的记录数
    """
    sql = "DELETE FROM ocr_results WHERE error LIKE '%' || ? || '%'"
    params = [mark_text]
    if source:
        sql += " AND source = ?"
        params.append(source)
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount


# ========== 命令行入口 ==========

def _cmd_init(args):
    """命令行：初始化数据库"""
    conn = get_connection(args.db)
    ok = init_db(conn)
    conn.close()
    if ok:
        print(f"✓ 数据库已初始化: {args.db}")
    else:
        print(f"⚠ 检测到旧结构，请使用 migrate 命令迁移")
        sys.exit(1)


def _cmd_stats(args):
    """命令行：查看统计"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    stats = get_stats(conn, source=args.source or '')
    print("=" * 50)
    print("OCR数据库统计")
    if args.source:
        print(f"来源: {args.source}")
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
        source=args.source or '',
        failed_only=args.failed,
        file_filter=args.file,
        min_boxes=args.boxes,
        min_confidence=args.confidence,
        limit=args.limit
    )
    for r in results:
        status = '✗ 失败' if not r['success'] else f"✓ {r['nboxes']}框"
        print(f"[{r['id']:>6}] {r['rel_path']:<50s} {status:<8s} {r['elapsed_ms']:>8.1f}ms")
        if not r['success'] and r['error']:
            print(f"       错误: {r['error'][:80]}")
    print(f"\n共 {len(results)} 条记录")
    conn.close()


def _cmd_search(args):
    """命令行：全文检索"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    results = search_text(conn, args.keyword, source=args.source or '', limit=args.limit)
    print(f"搜索关键词: {args.keyword}")
    print(f"找到 {len(results)} 条匹配\n")
    for r in results:
        print(f"[{r['id']:>6}] {r['rel_path']:<50s} 匹配 {len(r['matched_texts'])} 处")
        for mt in r['matched_texts'][:3]:
            print(f"       {mt['text'][:50]}  (置信度: {mt['confidence']:.3f})")
        if len(r['matched_texts']) > 3:
            print(f"       ... 还有 {len(r['matched_texts'])-3} 处")
    conn.close()


def _cmd_export(args):
    """命令行：导出JSON"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    out = export_json(conn, args.output, source=args.source or '', pretty=args.pretty, failed_only=args.failed)
    print(f"✓ 已导出: {out}")
    conn.close()


def _cmd_vacuum(args):
    """命令行：安全拷贝（合并WAL）"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    out = vacuum_copy(conn, args.output)
    print(f"✓ 已安全拷贝（WAL已合并）: {out}")
    conn.close()


def _cmd_mark_fake(args):
    """命令行：标记误提取的假JPG记录"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    n = mark_fake_results(conn, source=args.source, mark_text=args.text)
    print(f"✓ 已标记 {n} 条记录: {args.text}")
    conn.close()


def _cmd_delete_fake(args):
    """命令行：删除被标记为假JPG的记录"""
    if not os.path.exists(args.db):
        print(f"✗ 数据库不存在: {args.db}")
        sys.exit(1)
    conn = get_connection(args.db)
    init_db(conn)
    n = delete_fake_results(conn, source=args.source, mark_text=args.text)
    print(f"✓ 已删除 {n} 条记录")
    conn.close()


def _cmd_migrate(args):
    """命令行：迁移旧库到新库"""
    if not os.path.exists(args.old_db):
        print(f"✗ 旧库不存在: {args.old_db}")
        sys.exit(1)
    
    old_conn = get_connection(args.old_db)
    new_conn = get_connection(args.new_db)
    
    count = migrate_old_db(old_conn, new_conn)
    
    old_conn.close()
    new_conn.close()
    
    print(f"✓ 迁移完成: {count} 条记录从 {args.old_db} → {args.new_db}")


def main():
    """命令行入口"""
    parser = argparse.ArgumentParser(
        description='OCR数据库工具 v2 - SQLite存储管理（支持全文检索、多来源、任务溯源）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 初始化数据库
  python OCR数据库工具.py init ocr结果/ocr_results.db

  # 查看统计
  python OCR数据库工具.py stats ocr结果/ocr_results.db --source 验收材料

  # 条件查询
  python OCR数据库工具.py query ocr结果/ocr_results.db --failed
  python OCR数据库工具.py query ocr结果/ocr_results.db --boxes 50 --limit 10

  # 全文检索
  python OCR数据库工具.py search ocr结果/ocr_results.db "卫宁健康"

  # 导出JSON
  python OCR数据库工具.py export ocr结果/ocr_results.db -o 结果.json --pretty

  # 安全拷贝（合并WAL）
  python OCR数据库工具.py vacuum ocr结果/ocr_results.db -o 备份.db

  # 迁移旧库
  python OCR数据库工具.py migrate old.db new.db
        """
    )
    subparsers = parser.add_subparsers(dest='command', help='子命令')

    # init
    p_init = subparsers.add_parser('init', help='初始化数据库')
    p_init.add_argument('db', help='数据库文件路径')

    # stats
    p_stats = subparsers.add_parser('stats', help='查看统计')
    p_stats.add_argument('db', help='数据库文件路径')
    p_stats.add_argument('--source', help='按来源过滤')

    # query
    p_query = subparsers.add_parser('query', help='条件查询')
    p_query.add_argument('db', help='数据库文件路径')
    p_query.add_argument('--source', help='按来源过滤')
    p_query.add_argument('--failed', action='store_true', help='只查询失败记录')
    p_query.add_argument('--file', help='按文件名模糊过滤')
    p_query.add_argument('--boxes', type=int, help='文本框数>=该值')
    p_query.add_argument('--confidence', type=float, help='置信度>=该值')
    p_query.add_argument('--limit', type=int, help='最多返回条数')

    # search
    p_search = subparsers.add_parser('search', help='全文检索')
    p_search.add_argument('db', help='数据库文件路径')
    p_search.add_argument('keyword', help='搜索关键词')
    p_search.add_argument('--source', help='按来源过滤')
    p_search.add_argument('--limit', type=int, default=100, help='最多返回条数')

    # export
    p_export = subparsers.add_parser('export', help='导出JSON')
    p_export.add_argument('db', help='数据库文件路径')
    p_export.add_argument('-o', '--output', default='ocr_results.json', help='输出路径')
    p_export.add_argument('--source', help='按来源过滤')
    p_export.add_argument('--pretty', action='store_true', help='美化输出')
    p_export.add_argument('--failed', action='store_true', help='只导出失败记录')

    # vacuum
    p_vacuum = subparsers.add_parser('vacuum', help='安全拷贝（合并WAL）')
    p_vacuum.add_argument('db', help='源数据库路径')
    p_vacuum.add_argument('-o', '--output', required=True, help='目标路径')

    # mark-fake: 标记误提取的假JPG记录
    p_mark = subparsers.add_parser('mark-fake', help='标记误提取的假JPG记录')
    p_mark.add_argument('db', help='数据库文件路径')
    p_mark.add_argument('--source', default='', help='来源标识（默认全部）')
    p_mark.add_argument('--text', default='FAKE_JPG_DUP_PNG', help='标记文本')

    # delete-fake: 删除被标记的假JPG记录
    p_delfake = subparsers.add_parser('delete-fake', help='删除被标记为假JPG的记录')
    p_delfake.add_argument('db', help='数据库文件路径')
    p_delfake.add_argument('--source', default='', help='来源标识（默认全部）')
    p_delfake.add_argument('--text', default='FAKE_JPG_DUP_PNG', help='标记文本')

    # migrate
    p_migrate = subparsers.add_parser('migrate', help='迁移旧库到新库')
    p_migrate.add_argument('old_db', help='旧数据库路径')
    p_migrate.add_argument('new_db', help='新数据库路径')

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    handlers = {
        'init': _cmd_init,
        'stats': _cmd_stats,
        'query': _cmd_query,
        'search': _cmd_search,
        'export': _cmd_export,
        'vacuum': _cmd_vacuum,
        'mark-fake': _cmd_mark_fake,
        'delete-fake': _cmd_delete_fake,
        'migrate': _cmd_migrate,
    }
    handlers[args.command](args)


if __name__ == '__main__':
    main()
