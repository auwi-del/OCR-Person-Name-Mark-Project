#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        图片OCR识别器（智能版）
================================================================================

【功能说明】
    智能识别目录中所有图片的文字内容，支持多种图片格式。
    使用RapidOCR-OpenVINO引擎，支持多进程并行处理。
    识别结果存储于SQLite数据库（支持断点续传、增量写入、条件查询）。

【使用方法】
    python 图片OCR识别.py <路径> [选项]

【参数说明】
    <路径>              : 图片路径或包含图片的目录（必需）
    -o, --output        : 输出目录（默认：./ocr结果）
    -w, --workers       : 并行进程数（默认：4）
    --no-subdir         : 不递归子目录
    --batch             : 每批处理数量（默认：50）
    --resume            : 从上次中断处继续
    --export-json       : 完成后导出结果到JSON文件（可选，默认:all_results.json）

【示例】
    # 识别单张图片
    python 图片OCR识别.py 图片.png
    
    # 识别整个目录
    python 图片OCR识别.py ./图片目录
    
    # 指定输出目录和进程数
    python 图片OCR识别.py ./图片目录 -o ./结果 -w 8

    # 断点续传
    python 图片OCR识别.py ./图片目录 -o ./结果 --resume

    # 完成后导出JSON（兼容旧版）
    python 图片OCR识别.py ./图片目录 -o ./结果 --export-json

【输出文件】
    ocr结果/
    ├── ocr_results.db       # SQLite数据库（识别结果主存储）
    └── all_results.json     # 可选导出的JSON（--export-json时生成）

【数据库结构】
    ocr_results (
        id, file, path, success, nboxes, elapsed_ms, texts_json, error, processed_at
    )
    - file 为唯一键，INSERT OR REPLACE 幂等写入，天然支持断点续传
    - 每批只增量写入本批数据，避免全量重写的 O(n²) 问题

【查询/统计/导出】
    使用配套工具 OCR数据库工具.py：
    python OCR数据库工具.py stats  ocr结果/ocr_results.db
    python OCR数据库工具.py query  ocr结果/ocr_results.db --failed
    python OCR数据库工具.py export ocr结果/ocr_results.db -o 结果.json

【依赖库】
    - rapidocr_openvino: pip install rapidocr-openvino
    - numpy, Pillow: pip install numpy Pillow
    - sqlite3: Python 内置

================================================================================
"""

import os
import sys
import time
import glob
import argparse
import numpy as np
from PIL import Image
from pathlib import Path
from typing import List, Dict, Any, Tuple
from concurrent.futures import ProcessPoolExecutor, as_completed

# 导入数据库工具模块（低耦合：OCR脚本只负责识别，存储交给数据库模块）
import OCR数据库工具 as db
from OCR数据库工具 import get_connection, init_db, upsert_results, get_done_files


# ========== OCR处理函数 ==========

def ocr_single_image(args: Tuple) -> Dict[str, Any]:
    """处理单张图片（用于多进程）"""
    path, worker_id = args
    
    try:
        # 延迟导入，每个进程独立加载模型
        from rapidocr_openvino import RapidOCR
        ocr = RapidOCR()
        
        # 加载图片
        img = np.array(Image.open(path).convert('RGB'))
        
        # OCR识别
        t0 = time.perf_counter()
        result, elapse = ocr(img, use_cls=False)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        
        # 提取结果
        texts = []
        if result:
            for box_info in result:
                texts.append({
                    'text': box_info[1],
                    'confidence': float(box_info[2])
                })
        
        return {
            'file': os.path.basename(path),
            'path': str(path),
            'success': True,
            'nboxes': len(result) if result else 0,
            'elapsed_ms': round(elapsed_ms, 2),
            'texts': texts,
            'error': None
        }
    except Exception as e:
        return {
            'file': os.path.basename(path),
            'path': str(path),
            'success': False,
            'nboxes': 0,
            'elapsed_ms': 0,
            'texts': [],
            'error': str(e)[:100]
        }


# ========== 文件查找函数 ==========

def find_image_files(path: str, recursive: bool = True) -> List[str]:
    """查找目录中的所有图片文件"""
    path = Path(path)
    extensions = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.tif', '.webp'}
    files = []
    
    if path.is_file():
        if path.suffix.lower() in extensions:
            files.append(str(path))
    elif path.is_dir():
        pattern = '**/*' if recursive else '*'
        for ext in extensions:
            files.extend(str(f) for f in path.glob(f'{pattern}{ext}'))
            files.extend(str(f) for f in path.glob(f'{pattern}{ext.upper()}'))
    
    return sorted(set(files))


# ========== 进度统计函数 ==========

def get_db_stats(conn) -> Dict[str, Any]:
    """汇总统计（成功/失败/文本框/耗时）"""
    stats = db.get_stats(conn)
    return stats


def main():
    parser = argparse.ArgumentParser(
        description='图片OCR识别器（智能版）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python 图片OCR识别.py 图片.png
  python 图片OCR识别.py ./图片目录
  python 图片OCR识别.py ./图片目录 -o ./结果 -w 8
  python 图片OCR识别.py ./图片目录 -o ./结果 --resume --export-json
        """
    )
    parser.add_argument('path', help='图片路径或目录路径')
    parser.add_argument('-o', '--output', default='./ocr结果', help='输出目录（默认：./ocr结果）')
    parser.add_argument('-w', '--workers', type=int, default=4, help='并行进程数（默认：4）')
    parser.add_argument('--no-subdir', action='store_true', help='不递归子目录')
    parser.add_argument('--batch', type=int, default=50, help='每批处理数量（默认：50）')
    parser.add_argument('--resume', action='store_true', help='从上次中断处继续')
    parser.add_argument('--export-json', action='store_true', help='完成后导出结果到JSON文件')
    
    args = parser.parse_args()
    
    # 创建输出目录
    os.makedirs(args.output, exist_ok=True)
    
    # 查找图片文件
    files = find_image_files(args.path, recursive=not args.no_subdir)
    
    if not files:
        print(f"未找到图片文件: {args.path}")
        sys.exit(1)
    
    print(f"找到 {len(files)} 张图片")
    print(f"输出目录: {args.output}")
    print(f"进程数: {args.workers}")
    
    # 打开数据库（自动初始化表结构）
    db_path = os.path.join(args.output, 'ocr_results.db')
    conn = get_connection(db_path)
    init_db(conn)
    
    # 断点续传：跳过已处理的文件
    if args.resume:
        done_files = get_done_files(conn)   # 全部（含失败的）都算已处理
        files = [f for f in files if os.path.basename(f) not in done_files]
        print(f"断点续传: 已有 {len(done_files)} 张在数据库中，剩余 {len(files)} 张")
    else:
        print(f"数据库: {db_path}")
    
    if not files:
        print("所有图片已处理完成！")
        stats = get_db_stats(conn)
        # 可选：导出JSON
        if args.export_json:
            json_out = os.path.join(args.output, 'all_results.json')
            db.export_json(conn, json_out, pretty=True)
            print(f"已导出JSON: {json_out}")
        conn.close()
        sys.exit(0)
    
    print()
    
    # 分批处理
    batches = [files[i:i+args.batch] for i in range(0, len(files), args.batch)]
    
    total_images = 0
    total_boxes = 0
    total_time = 0
    success_count = 0
    error_count = 0
    
    start_time = time.perf_counter()
    
    for batch_idx, batch in enumerate(batches):
        batch_start = time.perf_counter()
        
        # 准备任务
        tasks = [(f, i % args.workers) for i, f in enumerate(batch)]
        
        # 多进程处理
        batch_results = []
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(ocr_single_image, task): task[0] for task in tasks}
            
            for future in as_completed(futures):
                result = future.result()
                batch_results.append(result)
                
                if result['success']:
                    print(f"✓ {result['file']:<40s} {result['nboxes']:>4d} 框  {result['elapsed_ms']:>8.1f}ms")
                    total_boxes += result['nboxes']
                    success_count += 1
                else:
                    print(f"✗ {result['file']:<40s} 错误: {result['error']}")
                    error_count += 1
        
        batch_elapsed = time.perf_counter() - batch_start
        total_time += batch_elapsed
        total_images += len(batch)
        
        # 增量写入数据库（幂等，支持断点续传）
        upsert_results(conn, batch_results)
        
        # 打印批次统计
        avg_ms = (total_time * 1000) / total_images if total_images > 0 else 0
        remaining = len(files) - total_images
        est_remaining = avg_ms * remaining / 1000
        
        print(f"\n[批次 {batch_idx+1}/{len(batches)}] "
              f"累计 {total_images}/{len(files)} | "
              f"平均 {avg_ms:.0f}ms/张 | "
              f"剩余 ~{est_remaining:.0f}s\n")
    
    # 汇总统计
    stats = get_db_stats(conn)
    
    # 可选：导出JSON（兼容旧版all_results.json）
    if args.export_json:
        json_out = os.path.join(args.output, 'all_results.json')
        db.export_json(conn, json_out, pretty=True)
        print(f"已导出JSON: {json_out}")
    
    conn.close()
    
    # 打印汇总
    print("=" * 60)
    print(f"处理完成！")
    print(f"  成功: {stats['success']} 张图片")
    print(f"  失败: {stats['failed']} 张图片")
    print(f"  识别: {stats['total_boxes']} 个文本框")
    print(f"  耗时: {total_time:.2f} 秒")
    if total_images > 0:
        print(f"  速度: {total_images/total_time:.1f} 张/秒")
    print(f"  数据库: {db_path}")
    print("=" * 60)


if __name__ == '__main__':
    main()
