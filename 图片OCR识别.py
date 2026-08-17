#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        图片OCR识别器（智能版 v2）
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
    --resume            : 从上次中断处继续（跳过已处理的）
    --retry-failed      : 配合 --resume 重跑失败项
    --source            : 来源标识（默认自动取输入路径basename）
    --calc-hash         : 计算文件哈希（检测图片变更，较慢）
    --export-json       : 完成后导出结果到JSON文件

【示例】
    # 识别单张图片
    python 图片OCR识别.py 图片.png
    
    # 识别整个目录
    python 图片OCR识别.py ./图片目录
    
    # 指定输出目录和进程数
    python 图片OCR识别.py ./图片目录 -o ./结果 -w 8

    # 断点续传
    python 图片OCR识别.py ./图片目录 -o ./结果 --resume

    # 断点续传并重跑失败项
    python 图片OCR识别.py ./图片目录 -o ./结果 --resume --retry-failed

    # 完成后导出JSON
    python 图片OCR识别.py ./图片目录 -o ./结果 --export-json

【输出文件】
    ocr结果/
    ├── ocr_results.db       # SQLite数据库（识别结果主存储）
    └── all_results.json     # 可选导出的JSON（--export-json时生成）

【查询/统计/导出】
    使用配套工具 OCR数据库工具.py：
    python OCR数据库工具.py stats  ocr结果/ocr_results.db
    python OCR数据库工具.py query  ocr结果/ocr_results.db --failed
    python OCR数据库工具.py search ocr结果/ocr_results.db "卫宁健康"
    python OCR数据库工具.py export ocr结果/ocr_results.db -o 结果.json

================================================================================
"""

import os
import sys
import time
import argparse
import numpy as np
from PIL import Image
from pathlib import Path
from typing import List, Dict, Any, Tuple
from concurrent.futures import ProcessPoolExecutor, as_completed

# 导入数据库工具模块（低耦合：OCR脚本只负责识别，存储交给数据库模块）
import OCR数据库工具 as db
from OCR数据库工具 import (
    get_connection, init_db, upsert_results, get_done_files,
    create_task
)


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
        
        # 提取结果（含坐标）
        texts = []
        if result:
            for box_info in result:
                box = box_info[0]  # 4个角点坐标: [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
                flat_box = [
                    float(box[0][0]), float(box[0][1]),
                    float(box[1][0]), float(box[1][1]),
                    float(box[2][0]), float(box[2][1]),
                    float(box[3][0]), float(box[3][1])
                ]
                texts.append({
                    'text': box_info[1],
                    'confidence': float(box_info[2]),
                    'box': flat_box
                })
        
        return {
            'file': os.path.basename(path),
            'path': str(Path(path).resolve()),
            'success': True,
            'nboxes': len(result) if result else 0,
            'elapsed_ms': round(elapsed_ms, 2),
            'texts': texts,
            'error': None
        }
    except Exception as e:
        return {
            'file': os.path.basename(path),
            'path': str(Path(path).resolve()),
            'success': False,
            'nboxes': 0,
            'elapsed_ms': 0,
            'texts': [],
            'error': str(e)[:200]
        }


# ========== 文件查找函数 ==========

def find_image_files(path: str, recursive: bool = True) -> List[str]:
    """查找目录中的所有图片文件"""
    path = Path(path).resolve()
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


# ========== 获取模型版本 ==========

def get_model_version() -> str:
    """获取 RapidOCR-OpenVINO 版本号"""
    try:
        import importlib.metadata
        return f"RapidOCR-OpenVINO/{importlib.metadata.version('rapidocr-openvino')}"
    except Exception:
        return "RapidOCR-OpenVINO/unknown"


# ========== 主函数 ==========

def main():
    parser = argparse.ArgumentParser(
        description='图片OCR识别器（智能版 v2）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python 图片OCR识别.py 图片.png
  python 图片OCR识别.py ./图片目录 -o ./结果 -w 8
  python 图片OCR识别.py ./图片目录 --resume
  python 图片OCR识别.py ./图片目录 --resume --retry-failed
  python 图片OCR识别.py ./图片目录 --export-json
        """
    )
    parser.add_argument('path', help='图片路径或目录路径')
    parser.add_argument('-o', '--output', default='./ocr结果', help='输出目录（默认：./ocr结果）')
    parser.add_argument('-w', '--workers', type=int, default=4, help='并行进程数（默认：4）')
    parser.add_argument('--no-subdir', action='store_true', help='不递归子目录')
    parser.add_argument('--batch', type=int, default=50, help='每批处理数量（默认：50）')
    parser.add_argument('--resume', action='store_true', help='从上次中断处继续')
    parser.add_argument('--retry-failed', action='store_true', help='配合--resume，重跑失败项')
    parser.add_argument('--source', help='来源标识（默认自动取输入路径basename）')
    parser.add_argument('--calc-hash', action='store_true', help='计算文件哈希（检测图片变更）')
    parser.add_argument('--export-json', action='store_true', help='完成后导出结果到JSON文件')
    
    args = parser.parse_args()
    
    # 规范化输入路径
    input_path = Path(args.path).resolve()
    
    # 确定来源标识
    source = args.source or input_path.name
    
    # 创建输出目录
    os.makedirs(args.output, exist_ok=True)
    
    # 查找图片文件
    files = find_image_files(str(input_path), recursive=not args.no_subdir)
    
    if not files:
        print(f"未找到图片文件: {args.path}")
        sys.exit(1)
    
    model_version = get_model_version()
    
    print(f"找到 {len(files)} 张图片")
    print(f"来源标识: {source}")
    print(f"输出目录: {args.output}")
    print(f"进程数: {args.workers}")
    print(f"模型版本: {model_version}")
    
    # 打开数据库（自动初始化表结构）
    db_path = os.path.join(args.output, 'ocr_results.db')
    conn = get_connection(db_path)
    
    # 检测旧库结构并提示迁移
    init_ok = init_db(conn)
    if not init_ok:
        print(f"\n⚠ 检测到旧版数据库结构，需要先迁移:")
        print(f"  python OCR数据库工具.py migrate {db_path} {db_path}.new")
        print(f"  然后重命名: {db_path}.new → {db_path}")
        conn.close()
        sys.exit(1)
    
    # 创建任务记录
    task_id = create_task(
        conn,
        name=f"OCR: {source}",
        model_version=model_version,
        params={
            'workers': args.workers,
            'batch': args.batch,
            'recursive': not args.no_subdir,
            'calc_hash': args.calc_hash,
            'input_path': str(input_path)
        }
    )
    
    # 断点续传
    if args.resume:
        # 根据 --retry-failed 决定：只跳过成功的 / 跳过全部
        only_success = args.retry_failed
        done_files = get_done_files(conn, source=source, only_success=only_success)
        # 用 (source, rel_path) 做去重：rel_path 是相对于 input_path 的路径
        done_keys = done_files
        
        files = [
            f for f in files
            if os.path.relpath(f, str(input_path)) not in done_keys
        ]
        
        if args.retry_failed:
            # 只跳过成功的，失败的会重跑
            skipped_total = get_done_files(conn, source=source, only_success=False)
            failed_count = len(skipped_total - get_done_files(conn, source=source, only_success=True))
            print(f"断点续传: 已完成 {len(skipped_total)} 张（含 {failed_count} 张失败待重跑），剩余 {len(files)} 张")
        else:
            print(f"断点续传: 已完成 {len(done_keys)} 张（含失败），剩余 {len(files)} 张")
    
    if not files:
        print("\n所有图片已处理完成！")
        stats = db.get_stats(conn, source=source)
        # 更新任务结束时间
        conn.execute("UPDATE tasks SET finished_at = datetime('now','localtime') WHERE id = ?", (task_id,))
        conn.commit()
        # 可选：导出JSON
        if args.export_json:
            json_out = os.path.join(args.output, 'all_results.json')
            db.export_json(conn, json_out, source=source, pretty=True)
            print(f"已导出JSON: {json_out}")
        conn.close()
        sys.exit(0)
    
    print(f"任务ID: {task_id}")
    print()
    
    # 分批处理
    batches = [files[i:i+args.batch] for i in range(0, len(files), args.batch)]
    
    total_images = 0
    total_boxes = 0
    total_time = 0
    
    start_time = time.perf_counter()
    
    for batch_idx, batch in enumerate(batches):
        batch_start = time.perf_counter()
        
        # 准备任务
        tasks_list = [(f, i % args.workers) for i, f in enumerate(batch)]
        
        # 多进程处理
        batch_results = []
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(ocr_single_image, task): task[0] for task in tasks_list}
            
            for future in as_completed(futures):
                result = future.result()
                batch_results.append(result)
                
                # 显示相对路径（更简洁）
                rel = os.path.relpath(result['path'], str(input_path)) if result.get('path') else result['file']
                display = rel if len(rel) < 50 else '...' + rel[-47:]
                
                if result['success']:
                    print(f"✓ {display:<50s} {result['nboxes']:>4d} 框  {result['elapsed_ms']:>8.1f}ms")
                    total_boxes += result['nboxes']
                else:
                    print(f"✗ {display:<50s} 错误: {result['error']}")
        
        batch_elapsed = time.perf_counter() - batch_start
        total_time += batch_elapsed
        total_images += len(batch)
        
        # 增量写入数据库（幂等，支持断点续传）
        upsert_results(
            conn, batch_results,
            task_id=task_id,
            source=source,
            calc_hash=args.calc_hash
        )
        
        # 打印批次统计
        avg_ms = total_time * 1000 / total_images if total_images > 0 else 0
        remaining = len(files) - total_images
        est_remaining = avg_ms * remaining / 1000
        
        print(f"\n[批次 {batch_idx+1}/{len(batches)}] "
              f"累计 {total_images}/{len(files)} | "
              f"平均 {avg_ms:.0f}ms/张 | "
              f"剩余 ~{est_remaining:.0f}s\n")
    
    # 更新任务结束时间
    conn.execute("UPDATE tasks SET finished_at = datetime('now','localtime') WHERE id = ?", (task_id,))
    conn.commit()
    
    # 汇总统计（按来源）
    stats = db.get_stats(conn, source=source)
    
    # 可选：导出JSON
    if args.export_json:
        json_out = os.path.join(args.output, 'all_results.json')
        db.export_json(conn, json_out, source=source, pretty=True)
        print(f"已导出JSON: {json_out}")
    
    conn.close()
    
    # 打印汇总
    print("=" * 60)
    print(f"处理完成！")
    print(f"  来源: {source}")
    print(f"  任务ID: {task_id}")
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
