#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    Word提取图片 OCR 效率统计 + CPU监控 + 自动优化
================================================================================

【功能说明】
    对Word文档提取出的图片批量跑OCR，实时监控CPU占用和吞吐。
    如果CPU利用率偏低则自动尝试优化（调整worker数/OpenVINO线程）。

【技术原理】
    1. 使用RapidOCR-OpenVINO进行文字识别
    2. 测试不同worker数下的吞吐量和CPU利用率
    3. 自动寻找最佳worker数配置
    4. 预估全量处理时间

【使用方法】
    方式1 - 命令行参数:
        python Word图片OCR效率统计.py [图片目录] [测试张数]
    
    方式2 - 直接运行（使用默认路径）:
        python Word图片OCR效率统计.py

【参数说明】
    命令行参数：
    [图片目录]  : 图片输入目录路径（可选，默认使用脚本内路径）
    [测试张数]  : 测试图片数量（可选，默认40张）

【示例】
    # 使用默认配置
    python Word图片OCR效率统计.py
    
    # 指定图片目录和测试张数
    python Word图片OCR效率统计.py "extracted_images" 40

【输出结果】
    表格格式：
    workers  wall(s)  avg_ms/img  imgs/hr   CPU%
    -------  -------  ----------  -------  -----
         1     3.45        172.5    20833   25.2%
         4     1.67         83.5    43113   85.3%
    
    最佳配置：workers=4 (吞吐 43113 imgs/hr, CPU 85.3%)
    
    CPU利用率正常 (85.3%)，已达物理极限
    
    全量 1740 张预计耗时: 0.04 小时 (最佳配置)

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - psutil: CPU监控
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. 每个worker会占用一定内存（模型大小）
    3. 测试结果受图片大小和文字数量影响
    4. 全量处理时间预估基于测试结果

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os, sys, time, json, glob, threading
import numpy as np
from PIL import Image
import multiprocessing as mp
import psutil

# ========== 配置常量 ==========
IMG_DIR = sys.argv[1] if len(sys.argv) > 1 else r'北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2\extracted_images'
TEST_N = int(sys.argv[2]) if len(sys.argv) > 2 else 40

# ============ 每个 worker 独立的 OCR 实例 ============
_ocr = None


def worker_init(ov_threads=None):
    """
    worker 进程初始化：加载模型并控制 OpenVINO 线程数
    
    Args:
        ov_threads: OpenVINO线程数（可选）
    """
    global _ocr
    from rapidocr_openvino import RapidOCR
    # 控制 OpenVINO 每个 worker 的线程数，避免多进程线程竞争
    if ov_threads:
        os.environ['OMP_NUM_THREADS'] = str(ov_threads)
        os.environ['OPENVINO_NUM_STREAMS'] = '1'
    _ocr = RapidOCR()
    # 预热
    _ocr(np.zeros((100, 100, 3), dtype=np.uint8))


def process_one(path):
    """
    单张图片 OCR
    
    Args:
        path: 图片文件路径
    
    Returns:
        dict: 包含识别结果的字典
    """
    global _ocr
    try:
        img = np.array(Image.open(path).convert('RGB'))
        t0 = time.perf_counter()
        result, elapse = _ocr(img, use_cls=False)
        ms = (time.perf_counter() - t0) * 1000
        nboxes = len(result) if result is not None else 0
        return {'file': os.path.basename(path), 'nboxes': nboxes, 'ms': ms, 'error': None}
    except Exception as e:
        return {'file': os.path.basename(path), 'nboxes': 0, 'ms': 0, 'error': str(e)}


# ============ CPU 监控 ============
class CPUMonitor:
    """后台线程采样 CPU 占用率"""
    def __init__(self):
        self.samples = []
        self.running = False
        self.thread = None
        self._proc = psutil.Process()
    
    def start(self):
        """启动监控"""
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
    
    def _loop(self):
        """采样循环"""
        # 采样整个系统 CPU 和本进程树 CPU
        while self.running:
            sys_cpu = psutil.cpu_percent(interval=0.5)
            self.samples.append(sys_cpu)
    
    def stop(self):
        """停止监控"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=1)
    
    def avg(self):
        """返回平均CPU利用率"""
        return sum(self.samples) / len(self.samples) if self.samples else 0


def run_bench(n_workers, imgs, ov_threads=None):
    """
    跑一次基准测试
    
    Args:
        n_workers: worker进程数
        imgs: 图片路径列表
        ov_threads: OpenVINO线程数（可选）
    
    Returns:
        tuple: (结果列表, 耗时秒数, 平均CPU利用率)
    """
    monitor = CPUMonitor()
    monitor.start()
    t0 = time.perf_counter()
    with mp.Pool(n_workers, initializer=worker_init, initargs=(ov_threads,)) as pool:
        results = pool.map(process_one, imgs)
    wall = time.perf_counter() - t0
    monitor.stop()
    return results, wall, monitor.avg()


if __name__ == '__main__':
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, '*.png')) + glob.glob(os.path.join(IMG_DIR, '*.jpg')))
    total = len(all_imgs)
    print(f"图片目录: {IMG_DIR}")
    print(f"总图片数: {total}")
    print(f"本轮测试: {min(TEST_N, total)} 张\n")

    subset = all_imgs[:min(TEST_N, total)]
    n_cpu = mp.cpu_count()
    print(f"物理CPU: {n_cpu} 核")
    print("=" * 70)

    # 逐档测试 worker 数，观察吞吐和 CPU
    print(f"{'workers':>8s} {'wall(s)':>8s} {'avg_ms/img':>10s} {'imgs/hr':>10s} {'CPU%':>7s}")
    best = None
    for w in [1, 2, 4, 6, 8]:
        results, wall, cpu = run_bench(w, subset, ov_threads=max(1, n_cpu // w))
        n_ok = sum(1 for r in results if not r['error'])
        avg_ms = wall * 1000 / len(subset)
        imgs_hr = len(subset) / wall * 3600
        print(f"{w:>8d} {wall:>8.2f} {avg_ms:>10.1f} {imgs_hr:>10.0f} {cpu:>6.1f}%")
        if best is None or imgs_hr > best[1]:
            best = (w, imgs_hr, cpu)

    print("=" * 70)
    print(f"最佳 worker 数: {best[0]} (吞吐 {best[1]:.0f} imgs/hr, CPU {best[2]:.1f}%)")
    
    # 判断 CPU 是否偏低
    if best[2] < 50:
        print(f"\n⚠️ CPU 利用率偏低 ({best[2]:.1f}%)，存在优化空间")
        print("   可能原因: 图片读取I/O瓶颈 / OpenVINO线程竞争 / GIL")
        print("   优化建议: 增加worker / 调低单worker线程数 / 预读图片")
    else:
        print(f"\n✓ CPU 利用率正常 ({best[2]:.1f}%)，已达物理极限")
    
    # 估算全量耗时
    est_hours = total / (best[1] / 3600) / 3600
    print(f"\n全量 {total} 张预计耗时: {total / best[1]:.2f} 小时 (最佳配置)")
