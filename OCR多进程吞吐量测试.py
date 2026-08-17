#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    多进程OCR吞吐量测试 - 带预加载
================================================================================

【功能说明】
    测试不同worker数下的OCR吞吐量，每个worker独立加载OCR模型。
    使用进程池避免GIL限制，充分利用多核CPU。

【技术原理】
    1. 每个worker进程独立初始化OCR实例（避免重复加载）
    2. 使用multiprocessing.Pool进行并行处理
    3. 测试不同worker数下的吞吐量和CPU利用率
    4. 预估大规模处理的时间

【使用方法】
    方式1 - 直接运行（使用默认路径）:
        python ocr_throughput.py
    
    方式2 - 修改脚本中的路径常量:
        IMG_DIR = r'图片目录路径'
        TEST_N = 20  # 测试图片数量

【参数说明】
    脚本开头的常量定义：
    IMG_DIR : 图片输入目录路径
    TEST_N  : 测试图片数量（默认20张）

【示例】
    # 修改脚本中的路径后运行
    python ocr_throughput.py

【输出结果】
    表格格式：
    workers   total_ms  avg_ms/img  imgs/hr  40万图(h)
    --------  --------  ----------  -------  ---------
         1      12345       617.3     5832       68.6
         4       3456       172.8    20833       19.2
         ...

【性能指标】
    - OCR引擎：RapidOCR-OpenVINO（CPU模式）
    - 每个worker独立加载模型，避免竞争
    - 测试1/2/4/8/12/16个worker的吞吐量

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. 每个worker会占用一定内存（模型大小）
    3. worker数不宜超过CPU核心数
    4. 测试结果受图片大小和文字数量影响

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
IMG_DIR = r'C:\Users\Linyi\Desktop\北京市顺义区医院图片'
TEST_N = 20  # 测试图片数量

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
        tuple: (文本框数量, 识别耗时毫秒)
    """
    global _ocr
    img = np.array(Image.open(path).convert('RGB'))
    t0 = time.perf_counter()
    result, elapse = _ocr(img, use_cls=False)
    ms = (time.perf_counter() - t0) * 1000
    nboxes = len(result) if result is not None else 0
    return (nboxes, ms)


if __name__ == '__main__':
    # 收集所有图片文件
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, 'image_*.png')))
    subset = all_imgs[:TEST_N]
    
    print(f"目录中总图片数: {len(all_imgs)}, 测试 {len(subset)} 张")
    print(f"OCR引擎: RapidOCR-OpenVINO (CPU), use_cls=False, 每个worker预加载\n")
    
    # 打印表头
    print(f"{'workers':>8s} {'total_ms':>10s} {'avg_ms/img':>10s} {'imgs/hr':>10s} {'40万图(h)':>10s}")
    
    # 测试不同worker数
    for n_workers in [1, 2, 4, 8, 12, 16]:
        with mp.Pool(n_workers, initializer=worker_init) as pool:
            t0 = time.perf_counter()
            results = pool.map(process_one, subset)
            t1 = time.perf_counter()
        
        total_ms = (t1-t0)*1000
        avg_ms = total_ms / len(subset)
        total_boxes = sum(r[0] for r in results)
        imgs_per_hour = 3600000 / total_ms * len(subset)
        hours_400k = 400000 / imgs_per_hour
        
        print(f"{n_workers:>8d} {total_ms:>10.0f} {avg_ms:>10.1f} {imgs_per_hour:>10.0f} {hours_400k:>10.1f}")
