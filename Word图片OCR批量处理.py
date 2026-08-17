#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    Word 文档提取图片的 OCR 批量处理
================================================================================

【功能说明】
    批量处理从Word文档提取的图片，进行OCR识别。
    支持断点续传、分批保存、输出进度。

【技术原理】
    1. 从指定目录加载提取的图片
    2. 使用RapidOCR-OpenVINO进行文字识别
    3. 支持断点续传，避免重复处理
    4. 分批保存结果，防止数据丢失

【使用方法】
    方式1 - 直接运行（使用默认路径）:
        python word_ocr_batch.py
    
    方式2 - 修改脚本中的路径常量:
        IMG_DIR = r'图片目录路径'
        OUTPUT_DIR = '输出目录'

【参数说明】
    脚本开头的常量定义：
    IMG_DIR     : 图片输入目录路径
    OUTPUT_DIR  : 结果输出目录路径
    BATCH_SIZE  : 每批处理的图片数量（默认50张）
    NUM_WORKERS : 并行进程数（默认4个）

【示例】
    # 修改脚本中的路径后运行
    python word_ocr_batch.py

【输出文件】
    输出目录结构：
        输出目录/
        ├── _progress.json      # 进度文件（用于断点续传）
        └── all_results.json    # 所有图片的OCR结果
    
    JSON文件格式：
    {
        "summary": {
            "total_images": 1740,
            "completed": 500,
            "pending": 1240,
            "total_elapsed_s": 123.4,
            "avg_ms_per_image": 246.8,
            "estimated_remaining_s": 305.8
        },
        "results": [
            {
                "file": "image_001.png",
                "nboxes": 15,
                "elapsed_ms": 123.45,
                "texts": [
                    {"text": "识别的文本", "confidence": 0.9876}
                ]
            }
        ]
    }

【性能指标】
    - OCR引擎：RapidOCR-OpenVINO（CPU模式）
    - 默认4个worker并行处理
    - 每批50张图片，分批保存结果

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. 支持断点续传，中断后重新运行会继续处理
    3. 每批处理完会自动保存进度，防止数据丢失
    4. 处理结果保存为JSON文件，便于后续分析

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os, time, json, glob, sys
import numpy as np
from PIL import Image
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

# ========== 配置常量 ==========
IMG_DIR = r'北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2\extracted_images'
OUTPUT_DIR = 'ocr_output_word'
PROGRESS_FILE = os.path.join(OUTPUT_DIR, '_progress.json')
RESULTS_FILE = os.path.join(OUTPUT_DIR, 'all_results.json')
BATCH_SIZE = 50  # 每批处理的图片数量
NUM_WORKERS = 4  # 并行进程数


def worker_ocr(path):
    """
    处理单个图片（worker进程）
    
    Args:
        path: 图片文件路径
    
    Returns:
        dict: 包含识别结果的字典
    """
    from rapidocr_openvino import RapidOCR
    ocr = RapidOCR()
    try:
        img = np.array(Image.open(path).convert('RGB'))
    except Exception as e:
        return {
            'file': os.path.basename(path),
            'error': str(e)[:60],
            'nboxes': 0,
            'elapsed_ms': 0,
            'texts': []
        }
    t0 = time.perf_counter()
    result, elapse = ocr(img, use_cls=False)
    ms = (time.perf_counter() - t0) * 1000
    nboxes = len(result) if result is not None else 0
    
    texts = []
    if result:
        for box_info in result:
            texts.append({'text': box_info[1], 'confidence': float(box_info[2])})
    
    return {
        'file': os.path.basename(path),
        'nboxes': nboxes,
        'elapsed_ms': ms,
        'texts': texts
    }


if __name__ == '__main__':
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    
    # 收集所有图片
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, '*.png')) + 
                      glob.glob(os.path.join(IMG_DIR, '*.jpg')))
    print(f"总图片数: {len(all_imgs)}")
    
    # 断点续传：读取已处理的文件
    done_files = set()
    done_results = []
    if os.path.exists(RESULTS_FILE):
        try:
            with open(RESULTS_FILE, 'r', encoding='utf-8') as f:
                done_data = json.load(f)
            done_results = done_data.get('results', [])
            done_files = set(r['file'] for r in done_results)
            print(f"断点续传: 已完成 {len(done_results)} 张")
        except Exception as e:
            print(f"读取进度失败: {e}")
    
    # 过滤未完成的图片
    pending_imgs = [p for p in all_imgs if os.path.basename(p) not in done_files]
    print(f"待处理: {len(pending_imgs)} 张")
    
    if not pending_imgs:
        print("全部完成！")
        sys.exit(0)
    
    # 分批处理（每批 50 张）
    batches = [pending_imgs[i:i+BATCH_SIZE] for i in range(0, len(pending_imgs), BATCH_SIZE)]
    print(f"分成 {len(batches)} 批，每批 {BATCH_SIZE} 张")
    
    # 用 4 个进程并行
    print(f"使用 {NUM_WORKERS} 个进程")
    print()
    
    total_start = time.perf_counter()
    processed_count = len(done_results)
    
    for batch_idx, batch in enumerate(batches):
        batch_start = time.perf_counter()
        
        # 进程池处理
        with ProcessPoolExecutor(max_workers=NUM_WORKERS) as executor:
            futures = [executor.submit(worker_ocr, path) for path in batch]
            batch_results = [f.result() for f in futures]
        
        batch_elapsed = time.perf_counter() - batch_start
        processed_count += len(batch_results)
        done_results.extend(batch_results)
        
        # 保存进度
        total_elapsed = time.perf_counter() - total_start
        avg_ms = (total_elapsed * 1000) / processed_count if processed_count > 0 else 0
        
        progress_data = {
            'summary': {
                'total_images': len(all_imgs),
                'completed': processed_count,
                'pending': len(all_imgs) - processed_count,
                'total_elapsed_s': round(total_elapsed, 1),
                'avg_ms_per_image': round(avg_ms, 0),
                'estimated_remaining_s': round(avg_ms * (len(all_imgs) - processed_count) / 1000, 0)
            },
            'results': done_results
        }
        
        with open(RESULTS_FILE, 'w', encoding='utf-8') as f:
            json.dump(progress_data, f, ensure_ascii=False, indent=2)
        
        total_boxes = sum(r['nboxes'] for r in done_results)
        print(f"[{batch_idx+1}/{len(batches)}] {len(batch)}张 {batch_elapsed:.1f}s | "
              f"累计 {processed_count}/{len(all_imgs)} | "
              f"平均 {avg_ms:.0f}ms/图 | "
              f"文本框 {total_boxes} | "
              f"剩余 ~{progress_data['summary']['estimated_remaining_s']:.0f}s")
    
    # 最终统计
    total_elapsed = time.perf_counter() - total_start
    total_boxes = sum(r['nboxes'] for r in done_results)
    
    print(f"\n完成!")
    print(f"总耗时: {total_elapsed:.1f}s")
    print(f"总图片: {len(done_results)}")
    print(f"总文本框: {total_boxes}")
    print(f"平均: {total_elapsed*1000/len(done_results):.0f}ms/图")
    print(f"结果: {RESULTS_FILE}")
