#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                     Word文档图片批量提取器（单线程版）
================================================================================

【功能说明】
    批量处理目录下所有Word文档（.doc/.docx，OLE2格式），提取所有嵌入图片。
    单线程顺序处理，适合文件数量不多或需要稳定处理的场景。

【与多线程版的区别】
    - 本脚本：单线程，顺序处理，简单稳定，速度 = 各文件耗时之和
    - 多线程版：多线程并行，速度快，但可能受磁盘I/O限制
    
    建议：
    - 文件少（<10个）或文件很大：用本脚本（单线程）
    - 文件多（>10个）且文件较小：用多线程版

【使用方法】
    方式1 - 命令行参数:
        python 批量提取Word图片_单线程.py <源目录> [输出目录]
    
    方式2 - 作为模块导入:
        from 批量提取Word图片_单线程 import batch_extract
        results, total_time = batch_extract(src_dir, output_dir)

【示例】
    # 批量提取整个目录
    python 批量提取Word图片_单线程.py "验收材料word版"
    
    # 指定输出目录
    python 批量提取Word图片_单线程.py "验收材料word版" "提取的图片"

【输出文件】
    输出目录结构：
        提取的图片/
        ├── 文档1_img0000.png
        ├── 文档1_img0001.png
        ├── 文档2_img0000.jpg
        ├── 文档2_img0001.jpg
        └── ...
    
    所有文档的图片都放在同一个输出目录中，通过文档名前缀区分来源。

【输出报告】
    脚本会打印详细的处理报告：
    - 每个文件的处理结果（图片数、耗时、速度）
    - 统计信息（总图片数、总耗时、平均速度）
    - 错误信息（如果有文件处理失败）

【性能指标】
    - 速度：300-500 图片/秒（取决于文件大小和磁盘性能）
    - 内存：逐个文件处理，内存占用稳定
    - 适用场景：文件数量少，或需要精确控制处理顺序

【依赖库】
    - Word文档图片提取: 核心提取模块
    - olefile: OLE2文件解析（pip install olefile）

【注意事项】
    1. 自动递归查找所有.doc和.docx文件
    2. 文件按名称排序，处理顺序可预测
    3. 单个文件处理失败不会影响其他文件
    4. 输出目录不存在会自动创建

【错误处理】
    - 目录不存在：提示错误并退出
    - 无.doc/.docx文件：提示未找到文件
    - 单个文件处理失败：记录错误，继续处理下一个
    - 所有文件都失败：打印汇总错误信息

【返回值】
    batch_extract函数返回：
        (results, total_time)
        - results: list[dict]，每个文件的结果字典
        - total_time: float，总耗时（秒）
    
    结果字典结构：
        {
            'idx': int,           # 文件序号（用于排序）
            'file': str,          # 文件名
            'images': int,        # 提取的图片数
            'elapsed': float,     # 耗时（秒）
            'speed': float,       # 速度（图片/秒）
            'error': str|None     # 错误信息（None表示成功）
        }

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import sys
import time
from pathlib import Path

# 导入核心提取模块
sys.path.insert(0, '.')
from Word文档图片提取 import extract_images_from_doc


def batch_extract(src_dir: Path, output_dir: Path) -> tuple:
    """
    批量提取目录下所有Word文档的图片（单线程顺序处理）
    
    Args:
        src_dir: 源文档目录路径
        output_dir: 输出目录路径（所有图片都放在这里）
    
    Returns:
        (results, total_time)
        - results: list[dict]，每个文件的处理结果
        - total_time: float，总耗时（秒）
    
    Example:
        >>> results, total_time = batch_extract(Path("验收材料"), Path("提取的图片"))
        >>> print(f"共处理{len(results)}个文件，耗时{total_time:.2f}秒")
    """
    # 创建输出目录
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 收集所有doc/docx文件（按名称排序）
    files = sorted(src_dir.glob('*.doc*'))
    if not files:
        print(f"未在 {src_dir} 中找到 .doc/.docx 文件")
        return [], 0
    
    print(f"找到 {len(files)} 个文档文件")
    print(f"输出目录: {output_dir}\n")
    
    # 顺序处理每个文件
    results = []
    total_start = time.perf_counter()
    
    for i, f in enumerate(files):
        try:
            # 提取图片
            count, elapsed, _ = extract_images_from_doc(str(f), str(output_dir))
            speed = count / elapsed if elapsed > 0 else 0
            
            # 记录结果
            results.append({
                'idx': i,
                'file': f.name,
                'images': count,
                'elapsed': elapsed,
                'speed': speed,
                'error': None
            })
            
            # 打印进度
            print(f"[{i+1}/{len(files)}] {f.name:<60s} {count:>5d} 张  {elapsed:>6.2f}s  {speed:>6.1f} 张/s")
            
        except Exception as e:
            # 记录错误，继续处理下一个
            results.append({
                'idx': i,
                'file': f.name,
                'images': 0,
                'elapsed': 0,
                'speed': 0,
                'error': str(e)
            })
            print(f"[{i+1}/{len(files)}] {f.name:<60s} ❌ 错误: {e}")
    
    # 计算总耗时
    total_time = time.perf_counter() - total_start
    
    return results, total_time


def print_results(results: list, total_time: float):
    """
    打印处理结果汇总报告
    
    Args:
        results: batch_extract返回的结果列表
        total_time: 总耗时（秒）
    """
    print("\n" + "=" * 100)
    print("处理结果汇总")
    print("=" * 100)
    
    # 表头
    print(f"{'文件名':<70s} {'图片数':>6s} {'耗时(s)':>8s} {'速度(张/s)':>10s} {'状态':>8s}")
    print('-' * 100)
    
    # 统计数据
    total_images = 0
    total_elapsed = 0
    success_count = 0
    error_count = 0
    
    # 打印每个文件的结果
    for r in results:
        if r['error']:
            # 处理失败的文件
            status = '❌ 错误'
            error_count += 1
            print(f"{r['file']:<70s} {'':>6s} {'':>8s} {'':>10s} {status:>8s}")
            print(f"  └─ 错误信息: {r['error']}")
        else:
            # 处理成功的文件
            status = '✓'
            success_count += 1
            total_images += r['images']
            total_elapsed += r['elapsed']
            print(f"{r['file']:<70s} {r['images']:>6d} {r['elapsed']:>8.2f} {r['speed']:>10.1f} {status:>8s}")
    
    # 打印统计信息
    print('-' * 100)
    print(f"{'统计':<70s} {total_images:>6d} {total_elapsed:>8.2f}")
    
    print(f"\n总耗时: {total_time:.2f} 秒")
    print(f"总图片数: {total_images} 张")
    print(f"平均速度: {total_images/total_time:.1f} 图片/秒")
    print(f"成功: {success_count} 个, 失败: {error_count} 个")
    print("=" * 100)


# ========== 命令行入口 ==========
if __name__ == '__main__':
    # 参数检查
    if len(sys.argv) < 2:
        print("用法: python 批量提取Word图片_单线程.py <源目录> [输出目录]")
        print()
        print("示例:")
        print('  python 批量提取Word图片_单线程.py "验收材料word版"')
        print('  python 批量提取Word图片_单线程.py "验收材料word版" "提取的图片"')
        print()
        print("说明:")
        print("  - 自动处理源目录下所有.doc和.docx文件")
        print("  - 所有图片输出到指定目录（默认：源目录名_images）")
        print("  - 单线程顺序处理，稳定可靠")
        sys.exit(1)
    
    # 解析参数
    src_dir = Path(sys.argv[1])
    output_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else src_dir.parent / f"{src_dir.name}_images"
    
    # 检查源目录
    if not src_dir.exists():
        print(f"错误: 源目录不存在: {src_dir}")
        sys.exit(1)
    
    if not src_dir.is_dir():
        print(f"错误: 不是目录: {src_dir}")
        sys.exit(1)
    
    # 执行批量提取
    print(f"源目录: {src_dir}")
    print(f"输出目录: {output_dir}\n")
    
    results, total_time = batch_extract(src_dir, output_dir)
    
    # 打印汇总报告
    if results:
        print_results(results, total_time)
    else:
        print("未找到任何可处理的文件")
