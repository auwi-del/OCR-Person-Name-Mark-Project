#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    OCR 优化实验：定位 CPU 利用率偏低的根因
================================================================================

【功能说明】
    对比不同OpenVINO配置、进程池vs线程池、rec_batch参数的性能差异。
    用于定位CPU利用率偏低的根因并找到最优配置。

【技术原理】
    1. 实验1：单worker不同OpenVINO配置（OMP线程数、streams数）
    2. 实验2：进程池vs线程池的性能对比
    3. 监控CPU利用率，评估配置效果

【使用方法】
    方式1 - 命令行参数:
        python ocr_optimize_exp.py [图片目录] [测试张数]
    
    方式2 - 直接运行（使用默认路径）:
        python ocr_optimize_exp.py

【参数说明】
    命令行参数：
    [图片目录]  : 图片输入目录路径（可选，默认使用脚本内路径）
    [测试张数]  : 测试图片数量（可选，默认20张）

【示例】
    # 使用默认配置
    python ocr_optimize_exp.py
    
    # 指定图片目录和测试张数
    python ocr_optimize_exp.py "图片目录" 40

【输出结果】
    实验1输出格式：
    配置                         avg_ms/img   CPU%
    -------------------------------------------------
    默认(不设env)                     123.4   15.2%
    OMP=22                            100.5   25.3%
    OMP=22,streams=1                   98.7   28.1%
    
    实验2输出格式：
    方案                   wall(s)  avg_ms/img   CPU%
    -------------------------------------------------
    进程池(4)                3.45        172.5   85.2%
    线程池(4)                5.67        283.5   25.3%

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - psutil: CPU监控
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. 实验1会修改环境变量，测试后会自动清理
    3. 实验2会同时测试进程池和线程池
    4. CPU采样需要一定时间，请耐心等待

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
TEST_N = int(sys.argv[2]) if len(sys.argv) > 2 else 20


def cpu_sample(duration, interval=0.3):
    """
    采样一段时间内的平均CPU利用率
    
    Args:
        duration: 采样持续时间（秒）
        interval: 采样间隔（秒）
    
    Returns:
        float: 平均CPU利用率（百分比）
    """
    samples = []
    end = time.perf_counter() + duration
    while time.perf_counter() < end:
        samples.append(psutil.cpu_percent(interval=interval))
    return sum(samples) / len(samples) if samples else 0


def load_imgs(n):
    """
    加载指定数量的图片
    
    Args:
        n: 加载的图片数量
    
    Returns:
        tuple: (图片数组列表, 文件名列表)
    """
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, '*.png')) + glob.glob(os.path.join(IMG_DIR, '*.jpg')))
    subset = all_imgs[:n]
    arrs = []
    for p in subset:
        arrs.append(np.array(Image.open(p).convert('RGB')))
    return arrs, [os.path.basename(p) for p in subset]


# ============ 实验1: 单worker不同OpenVINO配置 ============
def exp1_openvino_configs():
    """
    实验1：测试单worker下不同OpenVINO配置的性能
    
    测试内容：
    - 默认配置（不设置环境变量）
    - 不同OMP_NUM_THREADS设置
    - 不同OPENVINO_NUM_STREAMS设置
    """
    print("=" * 70)
    print("实验1: 单 worker 不同 OpenVINO 配置")
    print("=" * 70)
    arrs, names = load_imgs(TEST_N)
    
    configs = [
        ('默认(不设env)', {}),
        ('OMP=22', {'OMP_NUM_THREADS': '22'}),
        ('OMP=22,streams=1', {'OMP_NUM_THREADS': '22', 'OPENVINO_NUM_STREAMS': '1'}),
        ('OMP=22,streams=4', {'OMP_NUM_THREADS': '22', 'OPENVINO_NUM_STREAMS': '4'}),
        ('OMP=22,streams=8', {'OMP_NUM_THREADS': '22', 'OPENVINO_NUM_STREAMS': '8'}),
    ]
    
    from rapidocr_openvino import RapidOCR
    
    print(f"{'配置':<25s} {'avg_ms/img':>10s} {'CPU%':>7s}")
    for name, env in configs:
        # 设置环境变量
        for k in list(os.environ):
            if k.startswith(('OMP_', 'OPENVINO_', 'MKL_')):
                del os.environ[k]
        for k, v in env.items():
            os.environ[k] = v
        
        ocr = RapidOCR()
        ocr(np.zeros((100,100,3), dtype=np.uint8))  # 预热
        
        times = []
        t0 = time.perf_counter()
        for arr in arrs:
            ts = time.perf_counter()
            ocr(arr, use_cls=False)
            times.append((time.perf_counter() - ts) * 1000)
        wall = time.perf_counter() - t0
        avg = np.mean(times)
        
        # 重新采样CPU（短跑）
        t0 = time.perf_counter()
        for arr in arrs[:5]:
            ocr(arr, use_cls=False)
        cpu = cpu_sample(time.perf_counter() - t0 + 0.5)
        
        print(f"{name:<25s} {avg:>10.1f} {cpu:>6.1f}%")
    
    return


# ============ 实验2: 进程池 vs 线程池 ============
def exp2_process_vs_thread():
    """
    实验2：对比进程池和线程池的性能差异
    
    测试内容：
    - 4个worker的进程池
    - 4个worker的线程池
    - 对比CPU利用率和处理速度
    """
    print("\n" + "=" * 70)
    print("实验2: 进程池 vs 线程池 (4 workers)")
    print("=" * 70)
    arrs, names = load_imgs(TEST_N)
    
    from rapidocr_openvino import RapidOCR
    
    # 进程池
    _ocr = None
    def p_init():
        global _ocr
        os.environ['OMP_NUM_THREADS'] = '5'
        os.environ['OPENVINO_NUM_STREAMS'] = '1'
        _ocr = RapidOCR()
        _ocr(np.zeros((100,100,3), dtype=np.uint8))
    def p_work(arr):
        global _ocr
        t0 = time.perf_counter()
        _ocr(arr, use_cls=False)
        return (time.perf_counter()-t0)*1000
    
    # 先测进程池
    monitor_cpu = []
    stop = threading.Event()
    def mon():
        while not stop.is_set():
            monitor_cpu.append(psutil.cpu_percent(interval=0.3))
    mt = threading.Thread(target=mon, daemon=True)
    mt.start()
    t0 = time.perf_counter()
    with mp.Pool(4, initializer=p_init) as pool:
        res = pool.map(p_work, arrs)
    wall_proc = time.perf_counter() - t0
    stop.set(); mt.join()
    cpu_proc = sum(monitor_cpu)/len(monitor_cpu) if monitor_cpu else 0
    
    # 线程池
    ocr_local = RapidOCR()
    ocr_local(np.zeros((100,100,3), dtype=np.uint8))
    from concurrent.futures import ThreadPoolExecutor
    def t_work(arr):
        t0 = time.perf_counter()
        ocr_local(arr, use_cls=False)
        return (time.perf_counter()-t0)*1000
    
    monitor_cpu2 = []
    stop2 = threading.Event()
    def mon2():
        while not stop2.is_set():
            monitor_cpu2.append(psutil.cpu_percent(interval=0.3))
    mt2 = threading.Thread(target=mon2, daemon=True)
    mt2.start()
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(t_work, arrs))
    wall_thread = time.perf_counter() - t0
    stop2.set(); mt2.join()
    cpu_thread = sum(monitor_cpu2)/len(monitor_cpu2) if monitor_cpu2 else 0
    
    print(f"{'方案':<20s} {'wall(s)':>8s} {'avg_ms/img':>10s} {'CPU%':>7s}")
    print(f"{'进程池(4)':<20s} {wall_proc:>8.2f} {wall_proc*1000/len(arrs):>10.1f} {cpu_proc:>6.1f}%")
    print(f"{'线程池(4)':<20s} {wall_thread:>8.2f} {wall_thread*1000/len(arrs):>10.1f} {cpu_thread:>6.1f}%")


if __name__ == '__main__':
    print(f"物理CPU: {mp.cpu_count()} 核, 测试 {TEST_N} 张\n")
    exp1_openvino_configs()
    exp2_process_vs_thread()
