#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                    OCR 基准测试 + 标注生成器
================================================================================

【功能说明】
    使用RapidOCR-OpenVINO引擎进行OCR识别，生成标注图片和坐标JSON。
    包含单线程基准测试和多进程吞吐量测试。

【技术原理】
    1. 使用RapidOCR-OpenVINO进行文字识别（CPU模式）
    2. 生成红色框标注图片，显示识别区域和序号
    3. 输出坐标JSON文件，包含多边形坐标和文本内容
    4. 测试不同worker数下的吞吐量

【使用方法】
    方式1 - 直接运行（使用默认路径）:
        python ocr_benchmark.py
    
    方式2 - 修改脚本中的路径常量:
        IMG_DIR = r'图片目录路径'
        OUT_DIR = r'输出目录路径'

【参数说明】
    脚本开头的常量定义：
    IMG_DIR     : 图片输入目录路径
    OUT_DIR     : 标注输出目录路径
    TEST_FILES  : 测试文件列表（可选）

【示例】
    # 修改脚本中的路径后运行
    python ocr_benchmark.py

【输出文件】
    输出目录结构：
        输出目录/
        ├── image_001.png           # 标注后的图片（红色框）
        ├── image_001.json          # 单张图片的OCR结果
        ├── image_002.png
        ├── image_002.json
        └── all_results.json        # 所有图片的OCR结果汇总
    
    JSON文件格式：
    {
        "file": "image_001.png",
        "nboxes": 15,
        "elapse_ms": 123.45,
        "boxes": [
            {
                "index": 0,
                "polygon": [[x1,y1], [x2,y2], [x3,y3], [x4,y4]],
                "bbox": [x_min, y_min, x_max, y_max],
                "text": "识别的文本",
                "score": 0.9876
            }
        ]
    }

【性能指标】
    - OCR引擎：RapidOCR-OpenVINO（CPU模式）
    - 单线程速度：取决于图片大小和文字数量
    - 多进程可显著提升吞吐量

【依赖库】
    - rapidocr_openvino: OCR识别引擎（pip install rapidocr-openvino）
    - numpy, PIL: 图像处理
    - multiprocessing: 多进程并行

【注意事项】
    1. 首次运行需要下载OCR模型文件
    2. CPU模式下，多进程可充分利用多核CPU
    3. 大图片（>2000px）可能需要更多内存
    4. 标注图片会覆盖原图，请注意备份

【版本信息】
    版本：1.0
    日期：2026-08-17
    作者：AI Assistant

================================================================================
"""

import os, sys, time, json, glob
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import multiprocessing as mp

# ========== 配置常量 ==========
IMG_DIR = r'C:\Users\Linyi\Desktop\北京市顺义区医院图片'
OUT_DIR = r'C:\Users\Linyi\Desktop\ocr_output'
os.makedirs(OUT_DIR, exist_ok=True)

# 测试文件列表（可选）
TEST_FILES = [
    'image_008.png','image_009.png','image_010.png','image_014.png','image_015.png',
    'image_016.png','image_017.png','image_018.png','image_019.png','image_020.png',
    'image_021.png'
]


def ocr_one(path):
    """
    对单张图片进行OCR识别
    
    Args:
        path: 图片文件路径
    
    Returns:
        dict: 包含识别结果的字典
            - file: 文件名
            - nboxes: 识别的文本框数量
            - elapse_ms: 识别耗时（毫秒）
            - boxes: 文本框列表，每个包含多边形坐标和文本
    """
    # 延迟导入以支持多进程spawn模式
    from rapidocr_openvino import RapidOCR
    ocr = RapidOCR()
    img = np.array(Image.open(path).convert('RGB'))
    t0 = time.perf_counter()
    result, elapse = ocr(img, use_cls=False)
    ms = (time.perf_counter() - t0) * 1000
    nboxes = len(result) if result is not None else 0
    out = {
        'file': os.path.basename(path),
        'nboxes': nboxes,
        'elapse_ms': round(ms, 2),
        'boxes': [],
    }
    if result:
        for i, row in enumerate(result):
            box = row[0]  # 4角多边形 [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
            txt = row[1]
            score = float(row[2]) if len(row) > 2 else None
            # 转换为轴对齐边界框
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            out['boxes'].append({
                'index': i,
                'polygon': [[float(p[0]), float(p[1])] for p in box],
                'bbox': [float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))],
                'text': txt,
                'score': round(score, 4) if score else None,
            })
    return out


def annotate_image(path, ocr_result):
    """
    在图片上绘制红色框和序号标注
    
    Args:
        path: 原始图片路径
        ocr_result: OCR识别结果字典
    
    Returns:
        str: 标注后的图片保存路径
    """
    img = Image.open(path).convert('RGB')
    draw = ImageDraw.Draw(img)
    # 尝试使用合适的字体
    try:
        font = ImageFont.truetype("arial.ttf", 16)
    except:
        font = ImageFont.load_default()
    for item in ocr_result['boxes']:
        poly = item['polygon']
        # 绘制红色多边形
        draw.polygon([tuple(p) for p in poly], outline=(255,0,0), width=2)
        # 在框的左上角绘制序号
        x0, y0 = item['bbox'][0], item['bbox'][1]
        idx = str(item['index'])
        # 绘制红色背景矩形
        draw.rectangle([x0-1, y0-18, x0+30, y0-1], fill=(255,0,0))
        draw.text((x0, y0-17), idx, fill=(255,255,255), font=font)
    out_path = os.path.join(OUT_DIR, os.path.basename(path))
    img.save(out_path)
    return out_path


def worker(paths):
    """
    处理多张图片的worker函数
    
    Args:
        paths: 图片路径列表
    
    Returns:
        list: OCR结果列表
    """
    results = []
    for p in paths:
        results.append(ocr_one(p))
    return results


def main():
    """主函数：运行基准测试"""
    print("=" * 60)
    print("OCR 基准测试 + 标注生成")
    print("引擎: RapidOCR-OpenVINO (CPU)")
    print("=" * 60)

    # 1. 单线程基准测试
    print("\n--- 单线程基准测试 (测试文件) ---")
    st_results = []
    st_times = []
    for fname in TEST_FILES:
        path = os.path.join(IMG_DIR, fname)
        if not os.path.exists(path):
            print(f"  跳过 {fname} (文件不存在)")
            continue
        r = ocr_one(path)
        st_results.append(r)
        st_times.append(r['elapse_ms'])
        print(f"  {fname}: {r['elapse_ms']:.1f} ms, {r['nboxes']} 个文本框")
    avg = np.mean(st_times)
    print(f"\n  平均: {avg:.1f} ms/张")
    print(f"  吞吐量: {3600000/avg:.0f} 张/小时 (单线程)")
    for W in [4, 8, 16]:
        print(f"  预计 {W} workers: {3600000/avg*W:.0f} 张/小时")
    print(f"  400,000 张 @ 16 workers: {400000/(3600000/avg*16):.1f} 小时")

    # 2. 生成标注图片和JSON
    print("\n--- 生成标注输出 ---")
    all_json = []
    for r in st_results:
        path = os.path.join(IMG_DIR, r['file'])
        out_path = annotate_image(path, r)
        print(f"  标注完成: {out_path}")
        all_json.append(r)
        # 保存单张图片的JSON
        json_path = os.path.join(OUT_DIR, r['file'].replace('.png', '.json'))
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    # 保存汇总JSON
    combined_path = os.path.join(OUT_DIR, 'all_results.json')
    with open(combined_path, 'w', encoding='utf-8') as f:
        json.dump(all_json, f, ensure_ascii=False, indent=2)
    print(f"\n  汇总JSON: {combined_path}")

    # 3. 多进程吞吐量测试
    print("\n--- 多进程吞吐量测试 ---")
    all_imgs = sorted(glob.glob(os.path.join(IMG_DIR, 'image_*.png')))
    print(f"  目录中总图片数: {len(all_imgs)}")
    # 取子集进行测试
    subset = all_imgs[:20]
    for n_workers in [1, 4, 8, 16]:
        with mp.Pool(n_workers) as pool:
            t0 = time.perf_counter()
            results = pool.map(ocr_one, subset)
            t1 = time.perf_counter()
        total_ms = (t1 - t0) * 1000
        avg_ms = total_ms / len(subset)
        total_boxes = sum(r['nboxes'] for r in results)
        imgs_per_hour = 3600000 / total_ms * len(subset)
        print(f"  workers={n_workers:2d}: {total_ms:8.0f}ms 总计, 平均 {avg_ms:6.1f}ms/张, {imgs_per_hour:.0f} 张/小时")
        if n_workers == 16:
            print(f"  => 400,000 张 @ 16 workers: {400000 / imgs_per_hour:.1f} 小时")

    print("\n" + "=" * 60)
    print("完成。输出目录:", OUT_DIR)
    print("=" * 60)


if __name__ == '__main__':
    main()
