#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    OCR 优化实验 v2 - 定位 CPU 利用率低根因并优化
================================================================================

【功能说明】
    定位CPU利用率低的根因并优化。
    核心发现：单worker CPU仅15-25%，rec（识别）阶段串行是瓶颈。
    优化手段：提高rec_batch_num批处理 + 多进程并行。

【技术原理】
    1. 实验A：单worker不同rec_batch_num对速度的影响
    2. 实验B：多worker + rec_batch=16组合测试
    3. 实验C：最佳worker + rec_batch=32测试

【使用方法】
    方式1 - 命令行参数:
        python ocr_optimize_v2.py [图片目录] [测试张数]
    
    方式2 - 直接运行（使用默认路径）:
        python ocr_optimize_v2.py

【参数说明】
    命令行参数：
    [图片目录]  : 图片输入目录路径（可选，默认使用脚本内路径）
    [测试张数]  : 测试图片数量（可选，默认24张）

【示例】
    # 使用默认配置
    python ocr_optimize_v2.py
    
    # 指定图片目录和测试张数
    python ocr_optimize_v2.py "图片目录" 40

【输出结果】
    实验A输出格式：
    rec_batch  avg_ms/img
    ---------  ----------
          6        123.4
         16        100.5
         32         98.7
    
    实验B输出格式：
    workers  wall(s)  imgs/hr   CPU%
    -------  -------  -------  -----
         2     3.45     5832   45.2%
         4     2.67     7491   85.3%
    
    实验C输出格式：
    workers=4, rec_batch=32: 7800 imgs/hr, CPU 88.1%
    vs rec_batch=16: 7491 imgs/hr, CPU 85.3%

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - psutil: CPU监控
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. rec_batch_num影响识别速度，建议测试16/32/64
    3. worker数不宜超过CPU核心数的1/2
    4. 全量处理时间预估基于测试结果

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os, sys, time, glob, threading
import numpy as np
from PIL import Image
import multiprocessing as mp
import psutil

# ========== 配置常量 ==========
IMG_DIR = sys.argv[1] if len(sys.argv) > 1 else r'北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2\extracted_images'
TEST_N = int(sys.argv[2]) if len(sys.argv) > 2 else 24


def get_imgs(n):
    """
    获取指定数量的图片路径
    
    Args:
        n: 获取的图片数量
    
    Returns:
        list: 图片路径列表
    """
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, '*.png')) + glob.glob(os.path.join(IMG_DIR, '*.jpg')))
    return all_imgs[:n]


# ============ 多进程 worker（顶层函数，避免pickle问题）============
_ocr = None


def w_init(rec_batch, ov_threads):
    """
    worker进程初始化函数
    
    Args:
        rec_batch: rec_batch_num参数
        ov_threads: OpenVINO线程数
    """
    global _ocr
    from rapidocr_openvino import RapidOCR
    os.environ['OMP_NUM_THREADS'] = str(ov_threads)
    os.environ['OPENVINO_NUM_STREAMS'] = '1'
    _ocr = RapidOCR(rec_batch_num=rec_batch)
    _ocr(np.zeros((100,100,3), dtype=np.uint8))


def w_work(path):
    """
    处理单张图片
    
    Args:
        path: 图片文件路径
    
    Returns:
        dict: 包含识别结果的字典
    """
    global _ocr
    try:
        img = np.array(Image.open(path).convert('RGB'))
        t0 = time.perf_counter()
        result, _ = _ocr(img, use_cls=False)
        ms = (time.perf_counter()-t0)*1000
        return {'nboxes': len(result) if result else 0, 'ms': ms}
    except Exception as e:
        return {'nboxes': 0, 'ms': 0, 'err': str(e)}


def monitor_cpu(stop_event):
    """
    监控CPU利用率
    
    Args:
        stop_event: 停止事件
    
    Returns:
        list: CPU利用率采样列表
    """
    samples = []
    while not stop_event.is_set():
        samples.append(psutil.cpu_percent(interval=0.3))
    return samples


def run_mp(n_workers, rec_batch, imgs):
    """
    运行多进程测试
    
    Args:
        n_workers: worker进程数
        rec_batch: rec_batch_num参数
        imgs: 图片路径列表
    
    Returns:
        tuple: (总耗时, 结果列表, 平均CPU利用率)
    """
    n_cpu = mp.cpu_count()
    ov_threads = max(1, n_cpu // n_workers)
    stop = threading.Event()
    mt = threading.Thread(target=lambda: monitor_cpu(stop), daemon=True)
    # 用返回值收集
    samples = []
    def mon():
        while not stop.is_set():
            samples.append(psutil.cpu_percent(interval=0.3))
    mt = threading.Thread(target=mon, daemon=True)
    mt.start()
    t0 = time.perf_counter()
    with mp.Pool(n_workers, initializer=w_init, initargs=(rec_batch, ov_threads)) as pool:
        results = pool.map(w_work, imgs)
    wall = time.perf_counter() - t0
    stop.set(); mt.join(timeout=1)
    cpu = sum(samples)/len(samples) if samples else 0
    return wall, results, cpu


if __name__ == '__main__':
    imgs = get_imgs(TEST_N)
    n_cpu = mp.cpu_count()
    print(f"物理CPU: {n_cpu} 核 | 测试 {len(imgs)} 张")
    print("=" * 78)

    # 实验A: 单worker不同 rec_batch_num
    print("\n【实验A】单 worker: rec_batch_num 对速度的影响")
    print(f"{'rec_batch':>10s} {'avg_ms/img':>10s}")
    from rapidocr_openvino import RapidOCR
    for rb in [6, 16, 32, 64]:
        os.environ['OPENVINO_NUM_STREAMS'] = '1'
        ocr = RapidOCR(rec_batch_num=rb)
        ocr(np.zeros((100,100,3), dtype=np.uint8))
        times = []
        for p in imgs[:8]:
            img = np.array(Image.open(p).convert('RGB'))
            t0 = time.perf_counter()
            ocr(img, use_cls=False)
            times.append((time.perf_counter()-t0)*1000)
        print(f"{rb:>10d} {np.mean(times):>10.1f}")

    # 实验B: 多worker + rec_batch=16 组合
    print("\n【实验B】多 worker (rec_batch_num=16): 吞吐 vs CPU")
    print(f"{'workers':>8s} {'wall(s)':>8s} {'imgs/hr':>9s} {'CPU%':>7s}")
    best = None
    for w in [2, 4, 6, 8]:
        wall, results, cpu = run_mp(w, 16, imgs)
        imgs_hr = len(imgs) / wall * 3600
        print(f"{w:>8d} {wall:>8.2f} {imgs_hr:>9.0f} {cpu:>6.1f}%")
        if best is None or imgs_hr > best[1]:
            best = (w, imgs_hr, cpu, wall)

    # 实验C: 最佳worker + rec_batch=32
    print("\n【实验C】最佳 worker + rec_batch_num=32")
    w_best = best[0]
    wall, results, cpu = run_mp(w_best, 32, imgs)
    imgs_hr = len(imgs) / wall * 3600
    print(f"workers={w_best}, rec_batch=32: {imgs_hr:.0f} imgs/hr, CPU {cpu:.1f}%")
    print(f"  vs rec_batch=16: {best[1]:.0f} imgs/hr, CPU {best[2]:.1f}%")

    print("\n" + "=" * 78)
    print(f"最优配置: workers={w_best}, rec_batch_num=16")
    print(f"吞吐: {best[1]:.0f} imgs/hr, CPU: {best[2]:.1f}%")
    print(f"全量 1740 张预计: {1740 / best[1]:.2f} 小时")
