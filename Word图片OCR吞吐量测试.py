#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    Word 文档提取图片的 OCR 吞吐量测试
================================================================================

【功能说明】
    测试从Word文档提取的图片进行OCR识别的吞吐量。
    使用多进程并行处理，测试不同worker数下的性能。

【技术原理】
    1. 从指定目录加载提取的图片
    2. 使用RapidOCR-OpenVINO进行文字识别
    3. 测试不同worker数下的吞吐量
    4. 保存详细的OCR结果到JSON文件

【使用方法】
    方式1 - 直接运行（使用默认路径）:
        python word_ocr_throughput.py
    
    方式2 - 修改脚本中的路径常量:
        IMG_DIR = r'图片目录路径'
        TEST_N = 20  # 测试图片数量

【参数说明】
    脚本开头的常量定义：
    IMG_DIR     : 图片输入目录路径
    OUTPUT_FILE : 结果输出文件路径
    TEST_N      : 测试图片数量（默认20张）

【示例】
    # 修改脚本中的路径后运行
    python word_ocr_throughput.py

【输出文件】
    JSON文件格式：
    {
        "summary": {
            "total_images": 100,
            "total_time_ms": 12345.6,
            "avg_ms_per_image": 123.45,
            "total_text_boxes": 1500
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
    - 测试1/4/8个worker的吞吐量
    - 保存详细的识别结果

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. 每个worker会占用一定内存（模型大小）
    3. 测试结果受图片大小和文字数量影响
    4. 结果保存为JSON文件，便于后续分析

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os, time, json, glob
import numpy as np
from PIL import Image
import multiprocessing as mp

# ========== 配置常量 ==========
IMG_DIR = r'北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2\extracted_images'
OUTPUT_FILE = 'word_ocr_results.json'
TEST_N = 20  # 先用20张测试

# 全局变量：每个worker独立的OCR实例
_ocr = None


def worker_init():
    """
    worker进程初始化函数
    
    每个worker进程启动时调用一次，加载OCR模型并进行预热。
    避免每次处理图片时重复加载模型。
    """
    global _ocr
    from rapidocr_openvino import RapidOCR
    _ocr = RapidOCR()
    # 预热：处理一张空图片，初始化模型
    _ocr(np.zeros((100,100,3), dtype=np.uint8))


def process_one(path):
    """
    处理单张图片
    
    Args:
        path: 图片文件路径
    
    Returns:
        dict: 包含识别结果的字典
            - file: 文件名
            - nboxes: 识别的文本框数量
            - elapsed_ms: 识别耗时（毫秒）
            - texts: 文本列表，每个包含文本内容和置信度
    """
    global _ocr
    try:
        img = np.array(Image.open(path).convert('RGB'))
    except Exception as e:
        return {
            'file': os.path.basename(path),
            'error': f'无法加载图片: {str(e)[:50]}',
            'nboxes': 0,
            'elapsed_ms': 0,
            'texts': []
        }
    
    t0 = time.perf_counter()
    result, elapse = _ocr(img, use_cls=False)
    ms = (time.perf_counter() - t0) * 1000
    nboxes = len(result) if result is not None else 0
    
    # 提取文本内容
    texts = []
    if result:
        for box_info in result:
            text = box_info[1]
            conf = box_info[2]
            texts.append({'text': text, 'confidence': float(conf)})
    
    return {
        'file': os.path.basename(path),
        'nboxes': nboxes,
        'elapsed_ms': ms,
        'texts': texts
    }


if __name__ == '__main__':
    # 匹配所有图片（png和jpg）
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, '*.png')) + 
                      glob.glob(os.path.join(IMG_DIR, '*.jpg')))
    
    print(f"总图片数: {len(all_imgs)}")
    print(f"测试前 {TEST_N} 张\n")
    
    subset = all_imgs[:TEST_N]
    print(f"OCR: RapidOCR-OpenVINO (CPU), use_cls=False, 每个worker预加载\n")
    
    # 打印表头
    print(f"{'workers':>8s} {'total_ms':>10s} {'avg_ms/img':>10s} {'imgs/hr':>10s}")
    
    # 测试不同 worker 数
    for n_workers in [1, 4, 8]:
        with mp.Pool(n_workers, initializer=worker_init) as pool:
            t0 = time.perf_counter()
            results = pool.map(process_one, subset)
            t1 = time.perf_counter()
        total_ms = (t1-t0)*1000
        avg_ms = total_ms / len(subset)
        imgs_per_hour = 3600000 / total_ms * len(subset)
        print(f"{n_workers:>8d} {total_ms:>10.0f} {avg_ms:>10.1f} {imgs_per_hour:>10.0f}")
    
    # 用最佳 worker 数处理全部图片
    print(f"\n用 4 workers 处理全部 {len(all_imgs)} 张图片...")
    with mp.Pool(4, initializer=worker_init) as pool:
        t0 = time.perf_counter()
        all_results = pool.map(process_one, all_imgs)
        t1 = time.perf_counter()
    
    total_ms = (t1-t0)*1000
    avg_ms = total_ms / len(all_imgs)
    total_boxes = sum(r['nboxes'] for r in all_results)
    
    print(f"\n完成!")
    print(f"总耗时: {total_ms/1000:.1f} 秒")
    print(f"平均: {avg_ms:.1f} ms/图")
    print(f"总文本框: {total_boxes}")
    
    # 保存结果
    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        json.dump({
            'summary': {
                'total_images': len(all_imgs),
                'total_time_ms': total_ms,
                'avg_ms_per_image': avg_ms,
                'total_text_boxes': total_boxes
            },
            'results': all_results
        }, f, ensure_ascii=False, indent=2)
    
    print(f"结果已保存: {OUTPUT_FILE}")
