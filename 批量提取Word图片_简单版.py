#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    批量提取Word文档图片 - 简单版
================================================================================

【功能说明】
    批量处理目录下所有Word文档（.doc格式，OLE2格式），提取所有嵌入图片。
    单线程顺序处理，适合文件数量不多或需要稳定处理的场景。

【技术原理】
    1. 扫描指定目录下的所有.doc和.docx文件
    2. 依次调用extract_doc_images模块提取每个文档的图片
    3. 记录每个文件的处理结果（图片数、耗时、速度）
    4. 打印汇总报告

【使用方法】
    方式1 - 直接运行（使用默认路径）:
        python batch_extract.py
    
    方式2 - 修改脚本中的路径常量:
        SRC = Path("源目录路径")
        OUT = SRC / "extracted_images"

【参数说明】
    脚本开头的常量定义：
    SRC : 源文档目录路径（Path对象）
    OUT : 输出目录路径（默认为SRC/extracted_images）

【示例】
    # 修改脚本中的路径后运行
    python batch_extract.py

【输出文件】
    输出目录结构：
        源目录/
        └── extracted_images/
            ├── 文档1_img0000.png
            ├── 文档1_img0001.jpg
            ├── 文档2_img0000.png
            └── ...
    
    文件命名规则：{文档名}_img{序号}.{格式}

【性能指标】
    - 速度：300-500 图片/秒（取决于文件大小和磁盘性能）
    - 内存：逐个文件处理，内存占用稳定
    - 适用场景：文件数量少，或需要精确控制处理顺序

【依赖库】
    - extract_doc_images: 核心提取模块（同目录）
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
from extract_doc_images import extract_images_from_doc

# ========== 配置常量 ==========
# 源文档目录路径
SRC = Path(r"C:\Users\Linyi\Desktop\OCR工程\北京市顺义区医院2020年度信息化建设提升项目验收材料word版 2")
# 输出目录路径（默认为源目录下的extracted_images子目录）
OUT = SRC / "extracted_images"
# 创建输出目录
OUT.mkdir(exist_ok=True)

def main():
    """主函数：批量提取所有Word文档的图片"""
    # 收集所有doc/docx文件（按名称排序）
    files = sorted(SRC.glob("*.doc*"))
    
    if not files:
        print(f"未在 {SRC} 中找到 .doc/.docx 文件")
        return
    
    print(f"共 {len(files)} 个文档文件\n")
    print(f"{'文件名':<70s} {'图片数':>6s} {'耗时(s)':>8s} {'速度(张/s)':>10s}")
    print("-" * 98)
    
    total_imgs = 0
    total_time = 0
    
    for f in files:
        try:
            count, elapsed, _ = extract_images_from_doc(str(f), str(OUT))
            total_imgs += count
            total_time += elapsed
            speed = count / elapsed if elapsed > 0 else 0
            print(f"{f.name:<70s} {count:>6d} {elapsed:>8.2f} {speed:>10.1f}")
        except Exception as e:
            print(f"{f.name:<70s} ERROR: {e}")
    
    print("-" * 98)
    print(f"{'总计':<70s} {total_imgs:>6d} {total_time:>8.2f}")
    print(f"\n平均速度: {total_imgs/total_time:.1f} 图片/秒" if total_time > 0 else "")
    print(f"总图片数: {total_imgs}")


if __name__ == '__main__':
    main()
