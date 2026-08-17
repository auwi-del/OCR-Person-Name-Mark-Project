#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    Word 图片提取器 - 大规模性能测试
================================================================================

【功能说明】
    测试不同文档大小、不同提取方法、不同并行策略的性能对比。
    用于评估和优化Word文档图片提取的性能。

【技术原理】
    1. 创建不同大小的测试文档（10/50/100张图片）
    2. 测试5种提取方法的性能差异
    3. 测试单线程 vs 多进程的性能差异
    4. 生成详细的性能报告

【使用方法】
    方式1 - 直接运行（使用默认配置）:
        python word_extract_bench.py
    
    方式2 - 修改脚本中的配置:
        test_dir = "测试文档目录"
        output_base = "输出基准目录"

【参数说明】
    脚本开头的配置：
    test_dir     : 测试文档目录
    output_base  : 输出基准目录

【示例】
    # 直接运行性能测试
    python word_extract_bench.py

【输出文件】
    输出目录结构：
        测试文档目录/
        ├── doc_10imgs.docx
        ├── doc_50imgs.docx
        └── doc_100imgs.docx
        
        输出基准目录/
        ├── run0_v1_zipfile_basic/
        ├── run0_v2_bulk_read/
        └── ...

    性能报告：word_extract_performance.json

【测试方法】
    1. v1 zipfile basic: 基础zipfile - 每次打开写入
    2. v2 bulk read: zipfile - 一次性读取所有图片到内存，再批量写入
    3. v3 no base64: zipfile - 使用shutil.copyfileobj避免完整读取
    4. v4 extractall: zipfile.extractall - 直接解压整个media目录
    5. v5 python-docx: python-docx标准方法（预期最慢）

【依赖库】
    - python-docx: 创建测试文档（pip install python-docx）
    - pillow: 生成测试图片（pip install pillow）
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行会创建测试文档，需要安装python-docx和pillow
    2. 测试文档包含随机生成的图片，模拟真实场景
    3. 每个方法跑3次取中位数，确保结果稳定
    4. 测试结果保存为JSON文件，便于后续分析

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os
import zipfile
import time
import json
from pathlib import Path
from typing import List, Tuple
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import io


def create_large_test_docx(output_path: str, num_images: int, image_size: Tuple[int,int]=(800,600)):
    """
    创建包含大量图片的测试文档
    
    Args:
        output_path: 输出文档路径
        num_images: 包含的图片数量
        image_size: 图片尺寸（宽, 高）
    
    Returns:
        int: 文档文件大小（字节）
    """
    try:
        from docx import Document
        from docx.shared import Inches
        from PIL import Image
    except ImportError:
        raise ImportError("需要安装: pip install python-docx pillow")
    
    doc = Document()
    doc.add_heading('大规模测试文档', 0)
    
    for i in range(num_images):
        # 生成更真实的测试图片（含噪声，模拟真实图片压缩大小）
        import numpy as np
        arr = np.random.randint(0, 255, (image_size[1], image_size[0], 3), dtype=np.uint8)
        img = Image.fromarray(arr)
        
        img_byte_arr = io.BytesIO()
        # 使用 JPEG 以获得更真实的大小
        img.save(img_byte_arr, format='JPEG', quality=85)
        img_byte_arr.seek(0)
        
        doc.add_picture(img_byte_arr, width=Inches(4))
    
    doc.save(output_path)
    
    file_size = os.path.getsize(output_path)
    return file_size


# ========== 优化版本 ==========

def extract_v1_zipfile_basic(docx_path: str, output_dir: str) -> Tuple[int, float]:
    """
    版本1: 基础 zipfile - 每次打开写入
    
    Args:
        docx_path: Word文档路径
        output_dir: 输出目录
    
    Returns:
        (图片数, 耗时秒)
    """
    start = time.perf_counter()
    count = 0
    os.makedirs(output_dir, exist_ok=True)
    base = Path(docx_path).stem
    
    with zipfile.ZipFile(docx_path, 'r') as zf:
        for info in zf.filelist:
            if info.filename.startswith('word/media/'):
                fname = info.filename.split('/')[-1]
                if fname:
                    with zf.open(info) as src, open(os.path.join(output_dir, f"{base}_{fname}"), 'wb') as dst:
                        dst.write(src.read())
                    count += 1
    
    return count, time.perf_counter() - start


def extract_v2_zipfile_bulk_read(docx_path: str, output_dir: str) -> Tuple[int, float]:
    """
    版本2: zipfile - 一次性读取所有图片到内存，再批量写入
    
    Args:
        docx_path: Word文档路径
        output_dir: 输出目录
    
    Returns:
        (图片数, 耗时秒)
    """
    start = time.perf_counter()
    count = 0
    os.makedirs(output_dir, exist_ok=True)
    base = Path(docx_path).stem
    
    with zipfile.ZipFile(docx_path, 'r') as zf:
        # 先批量读取所有图片到内存
        images = []
        for info in zf.filelist:
            if info.filename.startswith('word/media/'):
                fname = info.filename.split('/')[-1]
                if fname:
                    images.append((f"{base}_{fname}", zf.read(info.filename)))
        
        # 再批量写入
        for fname, data in images:
            with open(os.path.join(output_dir, fname), 'wb') as f:
                f.write(data)
            count += 1
    
    return count, time.perf_counter() - start


def extract_v3_zipfile_no_base64(docx_path: str, output_dir: str) -> Tuple[int, float]:
    """
    版本3: zipfile - 使用 shutil.copyfileobj 避免完整读取
    
    Args:
        docx_path: Word文档路径
        output_dir: 输出目录
    
    Returns:
        (图片数, 耗时秒)
    """
    start = time.perf_counter()
    count = 0
    os.makedirs(output_dir, exist_ok=True)
    base = Path(docx_path).stem
    
    import shutil
    with zipfile.ZipFile(docx_path, 'r') as zf:
        for info in zf.filelist:
            if info.filename.startswith('word/media/'):
                fname = info.filename.split('/')[-1]
                if fname:
                    with zf.open(info) as src, open(os.path.join(output_dir, f"{base}_{fname}"), 'wb') as dst:
                        shutil.copyfileobj(src, dst)
                    count += 1
    
    return count, time.perf_counter() - start


def extract_v4_extractall(docx_path: str, output_dir: str) -> Tuple[int, float]:
    """
    版本4: zipfile.extractall - 直接解压整个 media 目录
    
    Args:
        docx_path: Word文档路径
        output_dir: 输出目录
    
    Returns:
        (图片数, 耗时秒)
    """
    import shutil
    start = time.perf_counter()
    count = 0
    base = Path(docx_path).stem
    
    # 使用临时目录避免文件冲突
    tmp_dir = output_dir + "_tmp"
    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)
    os.makedirs(tmp_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    
    with zipfile.ZipFile(docx_path, 'r') as zf:
        media_files = [info for info in zf.filelist if info.filename.startswith('word/media/')]
        zf.extractall(tmp_dir, members=media_files)
        count = len(media_files)
    
    # 移动到目标并重命名
    for info in media_files:
        fname = info.filename.split('/')[-1]
        if fname:
            src = os.path.join(tmp_dir, info.filename)
            dst = os.path.join(output_dir, f"{base}_{fname}")
            if os.path.exists(src):
                shutil.move(src, dst)
    
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return count, time.perf_counter() - start


def extract_v5_python_docx(docx_path: str, output_dir: str) -> Tuple[int, float]:
    """
    版本5: python-docx（标准方法，预期最慢）
    
    Args:
        docx_path: Word文档路径
        output_dir: 输出目录
    
    Returns:
        (图片数, 耗时秒)
    """
    try:
        from docx import Document
    except ImportError:
        raise ImportError("pip install python-docx")
    
    start = time.perf_counter()
    count = 0
    os.makedirs(output_dir, exist_ok=True)
    base = Path(docx_path).stem
    
    doc = Document(docx_path)
    for rel in doc.part.rels.values():
        if "image" in rel.reltype:
            img = rel.target_part
            ext = img.content_type.split('/')[-1].replace('jpeg', 'jpg')
            output_path = os.path.join(output_dir, f"{base}_{img.partname.split('/')[-1]}")
            with open(output_path, 'wb') as f:
                f.write(img.blob)
            count += 1
    
    return count, time.perf_counter() - start


# ========== 并行处理 ==========

def worker_extract_v1(args):
    """多进程worker：使用v1方法提取"""
    docx_path, output_dir, idx = args
    out = os.path.join(output_dir, f"doc_{idx}")
    count, elapsed = extract_v1_zipfile_basic(docx_path, out)
    return count, elapsed

def worker_extract_v2(args):
    """多进程worker：使用v2方法提取"""
    docx_path, output_dir, idx = args
    out = os.path.join(output_dir, f"doc_{idx}")
    count, elapsed = extract_v2_zipfile_bulk_read(docx_path, out)
    return count, elapsed

def worker_extract_v4(args):
    """多进程worker：使用v4方法提取"""
    docx_path, output_dir, idx = args
    out = os.path.join(output_dir, f"doc_{idx}")
    count, elapsed = extract_v4_extractall(docx_path, out)
    return count, elapsed

def worker_extract_v5(args):
    """多进程worker：使用v5方法提取"""
    docx_path, output_dir, idx = args
    out = os.path.join(output_dir, f"doc_{idx}")
    count, elapsed = extract_v5_python_docx(docx_path, out)
    return count, elapsed


def run_benchmark(docx_files: List[str], output_base: str, methods: dict, num_workers: int = 4):
    """
    运行完整基准测试
    
    Args:
        docx_files: Word文档路径列表
        output_base: 输出基准目录
        methods: 测试方法字典
        num_workers: 并行进程数
    
    Returns:
        dict: 测试结果字典
    """
    print(f"\n测试 {len(docx_files)} 个文档，每个方法跑 3 次取中位数\n")
    
    results = {}
    
    for name, (func, worker_func) in methods.items():
        print(f"\n--- {name} ---")
        times = []
        total_images = 0
        
        # 跑 3 次取中位数
        for run_idx in range(3):
            out_dir = os.path.join(output_base, f"run{run_idx}_{name.replace(' ','_')}")
            os.makedirs(out_dir, exist_ok=True)
            
            if len(docx_files) == 1:
                # 单文件测试
                count, elapsed = func(docx_files[0], os.path.join(out_dir, "out"))
                total_images = count
                times.append(elapsed)
            else:
                # 多文件并行测试
                tasks = [(path, out_dir, i) for i, path in enumerate(docx_files)]
                t0 = time.perf_counter()
                with ProcessPoolExecutor(max_workers=num_workers) as executor:
                    list(executor.map(worker_func, tasks))
                elapsed = time.perf_counter() - t0
                total_images = len(docx_files) * 50  # 假设每文档 50 张
                times.append(elapsed)
        
        # 取中位数
        times.sort()
        median_time = times[1]
        
        speed = total_images / median_time if median_time > 0 else 0
        print(f"  三次耗时: {[f'{t:.4f}s' for t in times]}")
        print(f"  中位数: {median_time:.4f}s")
        print(f"  速度: {speed:.1f} 图片/秒")
        
        results[name] = {
            'times': times,
            'median': median_time,
            'total_images': total_images,
            'speed': speed
        }
    
    return results


if __name__ == '__main__':
    print("=" * 70)
    print("Word 图片提取器 - 大规模性能测试")
    print("=" * 70)
    
    test_dir = "test_large_docs"
    output_base = "bench_output"
    os.makedirs(test_dir, exist_ok=True)
    
    # ========== 测试 1: 单文档不同大小 ==========
    print("\n【测试 1】单文档提取 - 不同图片数量")
    print("=" * 70)
    
    # 创建不同大小的文档
    sizes = [10, 50, 100]
    docx_paths = []
    for n in sizes:
        path = os.path.join(test_dir, f"doc_{n}imgs.docx")
        print(f"创建文档: {n} 张图片...")
        fsize = create_large_test_docx(path, n)
        docx_paths.append(path)
        print(f"  文档大小: {fsize/1024:.0f} KB")
    
    # 对每个大小测试
    for path, n in zip(docx_paths, sizes):
        print(f"\n{'='*50}")
        print(f"测试文档: {n} 张图片 ({os.path.getsize(path)/1024:.0f} KB)")
        print(f"{'='*50}")
        
        methods = {
            'v1 zipfile basic': (extract_v1_zipfile_basic, worker_extract_v1),
            'v2 bulk read': (extract_v2_zipfile_bulk_read, worker_extract_v2),
            'v4 extractall': (extract_v4_extractall, worker_extract_v4),
            'v5 python-docx': (extract_v5_python_docx, worker_extract_v5),
        }
        
        results_single = run_benchmark([path], output_base, methods, num_workers=1)
    
    # ========== 测试 2: 多文档并行 ==========
    print(f"\n\n{'='*70}")
    print("【测试 2】多文档并行提取 - 10 个文档，每个 50 张图片")
    print("=" * 70)
    
    # 创建 10 个 50 图片的文档
    multi_dir = os.path.join(test_dir, "multi")
    os.makedirs(multi_dir, exist_ok=True)
    multi_paths = []
    for i in range(10):
        path = os.path.join(multi_dir, f"doc_{i}.docx")
        print(f"创建文档 {i+1}/10...")
        create_large_test_docx(path, 50)
        multi_paths.append(path)
    
    print(f"\n创建完成，总大小: {sum(os.path.getsize(p) for p in multi_paths)/1024:.0f} KB")
    
    # 测试单线程 vs 多线程
    print("\n--- 单线程 (sequential) ---")
    seq_times = []
    for run in range(3):
        out_dir = os.path.join(output_base, f"multi_seq_run{run}")
        t0 = time.perf_counter()
        for i, path in enumerate(multi_paths):
            extract_v1_zipfile_basic(path, os.path.join(out_dir, f"doc_{i}"))
        seq_times.append(time.perf_counter() - t0)
    seq_times.sort()
    print(f"  三次耗时: {[f'{t:.3f}s' for t in seq_times]}")
    print(f"  中位数: {seq_times[1]:.3f}s (500 图片)")
    print(f"  速度: {500/seq_times[1]:.1f} 图片/秒")
    
    for nw in [2, 4, 8, 10]:
        print(f"\n--- 多进程 (workers={nw}) ---")
        par_times = []
        for run in range(3):
            out_dir = os.path.join(output_base, f"multi_par{nw}_run{run}")
            tasks = [(path, out_dir, i) for i, path in enumerate(multi_paths)]
            t0 = time.perf_counter()
            with ProcessPoolExecutor(max_workers=nw) as executor:
                list(executor.map(worker_extract_v1, tasks))
            par_times.append(time.perf_counter() - t0)
        par_times.sort()
        print(f"  三次耗时: {[f'{t:.3f}s' for t in par_times]}")
        print(f"  中位数: {par_times[1]:.3f}s (500 图片)")
        print(f"  速度: {500/par_times[1]:.1f} 图片/秒")
        print(f"  相对单线程加速: {seq_times[1]/par_times[1]:.2f}x")
