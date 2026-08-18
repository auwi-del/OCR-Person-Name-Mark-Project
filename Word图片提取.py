#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
            Word文档图片提取器（智能版 v3 - 原生登记图片资产）
================================================================================

【功能说明】
    智能提取目录中所有Word文档的图片，支持.doc和.docx格式。
    自动识别文档格式（OLE2/ZIP），递归处理子目录。

    v3 核心升级：提取时原生登记"图片资产档案"，贯穿全生命周期溯源：
      - 每个Word文档登记一条 documents 记录（路径/hash/格式/Data流长度）
      - 每张图片登记一条 doc_images 记录（UID/字节区间/内容hash/尺寸/序号）
      - 之后图片被拷贝到哪、OCR出什么、画框、打码写回，都能靠这些字段溯源
      - 写回（打码塞回）时靠 data_start/data_end 精确定位，靠 file_hash 校验文档未被改动

【使用方法】
    python Word图片提取.py <路径> [选项]

【参数说明】
    <路径>              : Word文档路径或包含Word文档的目录（必需）
    -o, --output        : 输出根目录（默认：./word图片）
    -w, --workers       : 并行线程数（默认：4）
    --no-subdir         : 不递归子目录
    --flat              : 所有图片放在同一目录（不按文档分组）
    --db                : 资产数据库路径（默认：./ocr结果/ocr_results.db）
    --no-register       : 只提取不登记（跳过documents/doc_images写入）

【输出结构】
    word图片/
    ├── 报告1/
    │   ├── 报告1_img0000.png
    │   └── 报告1_img0001.jpg
    └── 子目录/报告2/
        └── 报告2_img0000.png

【防伪说明】
    OLE2文档的二进制流中，PNG压缩数据可能恰好出现 'ff d8 ff'
    字节序列，会被误判为JPEG起点，切出内部藏有完整PNG的假JPG。
    本工具已原生屏蔽：先精确解析所有完整PNG并记录区间，扫描JPEG时
    跳过PNG区间，再用PIL验证JPEG完整性，从根源上避免假图片。

【资产登记说明】
    documents 表：每个被扫描的Word文档一行
        id, doc_path(绝对路径), file_hash(文档MD5), file_size, file_mtime,
        format(ole2/zip), stream_len(Data流长度), image_count, extract_version, last_extracted_at

    doc_images 表：每张被提取的图片一行
        id, doc_id(→documents), uid(文档内16字节UID hex), content_hash(图片字节MD5),
        rel_path(提取文件名,与ocr_results关联), ext, data_start, data_end, size_bytes,
        width, height, seq_in_doc, ref_count, extract_version, status(active/replaced/removed),
        source_page(图片在文档中的来源页码,通过COM自动化获取,NULL表示未知), extracted_at

    唯一键说明：同一文档内 (uid, data_start, data_end) 唯一。
    部分老格式文档同一UID会被多次引用（同一张图在文档中重复出现），
    这些实例区间不同、内容hash相同，需逐实例登记以便分别写回。

【依赖库】
    - olefile: pip install olefile（必需）
    - pillow:  pip install pillow（推荐，用于JPEG完整性验证与尺寸解析）
    - OCR数据库工具.py：同目录下（提供init_db/create_task等）

================================================================================
"""

import os
import sys
import time
import hashlib
import bisect
import zipfile
import olefile
import struct
import argparse
from pathlib import Path
from typing import List, Tuple, Optional, Dict
from concurrent.futures import ThreadPoolExecutor, as_completed

import OCR数据库工具 as dbmod


# ========== 核心提取函数 ==========

def find_png_boundary(data: bytes, offset: int) -> Optional[int]:
    """解析PNG块结构，返回IEND后的位置"""
    pos = offset + 8
    while pos + 8 <= len(data):
        length = struct.unpack('>I', data[pos:pos+4])[0]
        chunk_type = data[pos+4:pos+8]
        end = pos + 12 + length
        if end > len(data):
            return None
        if chunk_type == b'IEND':
            return end
        pos = end
    return None


def find_jpeg_boundary(data: bytes, offset: int) -> Optional[int]:
    """解析JPEG标记结构，返回EOI后的位置"""
    pos = offset + 2
    while pos < len(data) - 1:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos+1]
        if marker == 0xD9:
            return pos + 2
        if marker == 0x00 or (0xD0 <= marker <= 0xD7):
            pos += 2
            continue
        if marker == 0xFF:
            pos += 1
            continue
        if pos + 4 > len(data):
            return None
        length = struct.unpack('>H', data[pos+2:pos+4])[0]
        pos += 2 + length
    return None


# PIL是否可用（用于JPEG完整性验证，可选依赖）
_PIL_OK = False
try:
    from PIL import Image
    import io as _io
    _PIL_OK = True
except ImportError:
    pass


def _is_valid_jpeg(blob: bytes) -> bool:
    """验证JPEG是否完整可解码

    优先用PIL真实解码；PIL不可用时退化为结构检查：
    JPEG内部不应再包含PNG头或另一个JPEG起点（说明是截断/嵌套的伪数据）。
    """
    if _PIL_OK:
        try:
            img = Image.open(_io.BytesIO(blob))
            img.load()
            return True
        except Exception:
            return False
    # 无PIL时结构兑底
    if b'\x89PNG\r\n\x1a\n' in blob:
        return False
    return blob.find(b'\xff\xd8\xff', 3) == -1


# ========== 图片元信息解析 ==========

# PIL是否可用（用于JPEG完整性验证与尺寸解析，可选依赖）
_PIL_OK = False
try:
    from PIL import Image
    import io as _io
    _PIL_OK = True
except ImportError:
    pass


def get_image_info(blob: bytes) -> Tuple[int, int, str]:
    """解析图片宽高（像素）与格式

    返回:
        (width, height, format) 或 (0, 0, '')（解析失败时）
    """
    if not _PIL_OK:
        return 0, 0, ''
    try:
        img = Image.open(_io.BytesIO(blob))
        w, h = img.size
        fmt = (img.format or '').lower()
        img.close()
        return w, h, fmt
    except Exception:
        return 0, 0, ''


def _find_uid_before(data: bytes, img_start: int) -> Optional[str]:
    """在图片数据之前最近的ESCHER FBSE记录中提取16字节UID

    OLE2文档中每张图片前通常紧跟一条FBSE记录（recType=0xF007），
    其载荷偏移8处是16字节UID（.docx格式与老.doc格式的ft字段都是0606）。
    从图片起点向前最多回看150字节，取最后一个FBSE记录。

    返回:
        UID的hex字符串（32字符），找不到时返回None
    """
    ctx = data[max(0, img_start - 150):img_start]
    base = max(0, img_start - 150)
    pos = 0
    last = None
    while True:
        p = ctx.find(b'\x07\xf0', pos)
        if p == -1:
            break
        last = p
        pos = p + 1
    if last is None:
        return None
    rec = base + last
    # FBSE: [recVer+recInst(2)][recType F007(2)][recLen(4)][ft(2)=0606][uid(16)]
    if rec + 24 <= len(data):
        uid = data[rec + 8:rec + 24]
        # 排除全0或全ff的伪UID
        if uid != b'\x00' * 16 and uid != b'\xff' * 16:
            return uid.hex()
    return None


def scan_ole2_images(doc_path: str) -> Tuple[bytes, List[dict]]:
    """扫描OLE2文档Data流中的所有图片，返回流数据和图片区间列表

    每张图:
        {start, end, ext, uid, content_hash, size_bytes, width, height}

    防伪原理：先精确解析所有完整PNG并记录区间，扫描JPEG时跳过这些区间，
    从根源上屏蔽假数据；再用PIL验证JPEG完整性，双保险。
    """
    ole = olefile.OleFileIO(doc_path)
    data = ole.openstream('Data').read()
    ole.close()

    images = []
    png_starts = []  # 用于二分查找的PNG起点列表

    # ===== 1. 精确扫描PNG（块结构解析，必然完整，同时记录区间） =====
    idx = 0
    while True:
        idx = data.find(b'\x89PNG\r\n\x1a\n', idx)
        if idx == -1:
            break
        end = find_png_boundary(data, idx)
        if end:
            png_starts.append(idx)
            images.append((idx, end, 'png'))
            idx = end  # 跳到PNG尾部继续，避免重复扫描
        else:
            idx += 1  # 假PNG头，继续

    # ===== 2. 扫描JPEG，跳过PNG区间（原生屏蔽假数据） =====
    idx = 0
    while True:
        idx = data.find(b'\xff\xd8\xff', idx)
        if idx == -1:
            break
        # 二分查找：该位置是否落在某个PNG区间内（PNG压缩数据中的ffd8ff）
        i = bisect.bisect_right(png_starts, idx) - 1
        in_png = i >= 0 and idx < images[i][1]
        if not in_png:
            end = find_jpeg_boundary(data, idx)
            if end:
                blob = data[idx:end]
                if _is_valid_jpeg(blob):  # PIL验证完整性（第二道防线）
                    images.append((idx, end, 'jpg'))
        idx += 1

    images.sort()

    result = []
    for i, (start, end, ext) in enumerate(images):
        blob = data[start:end]
        w, h, fmt = get_image_info(blob)
        result.append({
            'start': start,
            'end': end,
            'ext': ext,
            'uid': _find_uid_before(data, start),
            'content_hash': hashlib.md5(blob).hexdigest(),
            'size_bytes': end - start,
            'width': w,
            'height': h,
            'format': fmt,
            'seq_in_doc': i,
        })
    return data, result


def extract_ole2(doc_path: str, output_dir: str) -> Tuple[int, List[str], List[dict]]:
    """从OLE2格式的.doc文件提取图片（PNG/JPEG原生防伪）

    返回:
        (张数, 文件路径列表, 图片资产信息列表)
    """
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    doc_name = Path(doc_path).stem

    data, imgs = scan_ole2_images(doc_path)

    extracted = []
    for i, info in enumerate(imgs):
        start, end = info['start'], info['end']
        ext = info['ext']
        out_file = Path(output_dir) / f"{doc_name}_img{i:04d}.{ext}"
        out_file.write_bytes(data[start:end])
        info['rel_path'] = out_file.name
        info['out_path'] = str(out_file)
        extracted.append(str(out_file))

    return len(extracted), extracted, imgs


def extract_zip(docx_path: str, output_dir: str) -> Tuple[int, List[str], List[dict]]:
    """从ZIP格式的.docx文件提取图片

    返回:
        (张数, 文件路径列表, 图片资产信息列表)
    """
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    doc_name = Path(docx_path).stem

    extracted = []
    infos = []
    with zipfile.ZipFile(docx_path, 'r') as zf:
        for info in zf.filelist:
            if info.filename.startswith('word/media/'):
                fname = info.filename.split('/')[-1]
                if fname:
                    out_path = Path(output_dir) / f"{doc_name}_{fname}"
                    blob = zf.read(info)
                    with open(out_path, 'wb') as dst:
                        dst.write(blob)
                    w, h, fmt = get_image_info(blob)
                    infos.append({
                        'start': None, 'end': None,  # ZIP无字节区间
                        'ext': Path(fname).suffix.lstrip('.').lower(),
                        'uid': None,  # ZIP无UID
                        'content_hash': hashlib.md5(blob).hexdigest(),
                        'size_bytes': len(blob),
                        'width': w, 'height': h, 'format': fmt,
                        'seq_in_doc': len(infos),
                        'rel_path': out_path.name,
                        'out_path': str(out_path),
                    })
                    extracted.append(str(out_path))

    return len(extracted), extracted, infos


# OLE2复合文档魔数（d0cf11e0a1b11ae1）
OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
# ZIP魔数（PK\x03\x04）
ZIP_MAGIC = b'PK\x03\x04'


def detect_format(doc_path: str) -> str:
    """通过文件头魔数检测文档真实格式（更可靠）
    
    注意：zipfile.is_zipfile() 和 olefile.isOleFile() 对某些文件会误判，
    例如OLE2文件内部可能嵌入ZIP结构导致两个都返回True。
    直接读取文件头魔数判断最可靠。
    """
    try:
        with open(doc_path, 'rb') as f:
            head = f.read(8)
        if head.startswith(OLE2_MAGIC):
            return 'ole2'
        if head.startswith(ZIP_MAGIC):
            return 'zip'
    except:
        pass
    # 魔数无法判断时，用扩展名兜底
    return 'ole2' if Path(doc_path).suffix.lower() == '.doc' else 'zip'


def extract_word_images(doc_path: str, output_dir: str) -> Tuple[int, List[str], List[dict]]:
    """智能提取Word文档图片（自动识别格式）
    
    优先通过文件头魔数判断格式：
    - d0cf11e0... → OLE2格式（.doc）→ extract_ole2
    - PK\x03\x04   → ZIP格式（.docx）→ extract_zip
    
    如果首选方式提取到0张图片，会自动回退尝试另一种方式，
    避免误判导致漏提图片。

    返回:
        (张数, 文件路径列表, 图片资产信息列表)
    """
    fmt = detect_format(doc_path)
    
    if fmt == 'ole2':
        # 首选OLE2提取
        count, paths, imgs = extract_ole2(doc_path, output_dir)
        if count > 0:
            return count, paths, imgs
        # 回退：尝试ZIP格式（某些OLE2文件可能同时是合法ZIP）
        try:
            count, paths, imgs = extract_zip(doc_path, output_dir)
            if count > 0:
                return count, paths, imgs
        except:
            pass
        return 0, [], []
    else:
        # 首选ZIP提取
        try:
            count, paths, imgs = extract_zip(doc_path, output_dir)
            if count > 0:
                return count, paths, imgs
        except:
            pass
        # 回退：尝试OLE2格式（某些.docx实际是OLE2）
        try:
            count, paths, imgs = extract_ole2(doc_path, output_dir)
            if count > 0:
                return count, paths, imgs
        except:
            pass
        return 0, [], []


# ========== 资产登记（写入documents/doc_images表） ==========

# 提取器版本号（登记时写入，区分新旧逻辑产出的资产记录）
EXTRACT_VERSION = '3.0'


def register_document(
    conn,
    doc_path: str,
    file_hash: str,
    file_size: int,
    file_mtime: float,
    fmt: str,
    stream_len: Optional[int],
    image_count: int,
) -> int:
    """登记一个Word文档到documents表（按doc_path唯一，重复扫描时更新）

    返回:
        documents.id
    """
    doc_path_abs = str(Path(doc_path).resolve())
    conn.execute('''
        INSERT INTO documents (doc_path, file_hash, file_size, file_mtime, format, stream_len, image_count, extract_version, last_extracted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now','localtime'))
        ON CONFLICT(doc_path) DO UPDATE SET
            file_hash=excluded.file_hash,
            file_size=excluded.file_size,
            file_mtime=excluded.file_mtime,
            format=excluded.format,
            stream_len=excluded.stream_len,
            image_count=excluded.image_count,
            extract_version=excluded.extract_version,
            last_extracted_at=excluded.last_extracted_at
    ''', (doc_path_abs, file_hash, file_size, file_mtime, fmt, stream_len, image_count, EXTRACT_VERSION))
    row = conn.execute("SELECT id FROM documents WHERE doc_path = ?", (doc_path_abs,)).fetchone()
    return row[0]


def register_images(conn, doc_id: int, images: List[dict]) -> int:
    """登记一批图片到doc_images表（按(doc_id, uid, data_start, data_end)唯一）

    同一UID被多次引用的文档（word版_2等老格式），每个实例单独一行，
    以便分别写回。

    每个图片字典可包含可选的 'source_page' 键，表示该图片在文档中的来源页码。
    如果未提供，source_page 保持为 NULL（不影响已有数据）。

    返回:
        写入的行数
    """
    n = 0
    for info in images:
        # uid 可能为 None（ZIP格式无UID），用 content_hash 兜底保证唯一性
        uid_key = info.get('uid') or ('NOUID_' + info['content_hash'])
        source_page = info.get('source_page')  # 可选，None 表示未知
        conn.execute('''
            INSERT INTO doc_images
            (doc_id, uid, content_hash, rel_path, ext, data_start, data_end,
             size_bytes, width, height, seq_in_doc, ref_count, extract_version, status, source_page, extracted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'active', ?, datetime('now','localtime'))
            ON CONFLICT(doc_id, uid, data_start, data_end) DO UPDATE SET
                content_hash=excluded.content_hash,
                rel_path=excluded.rel_path,
                ext=excluded.ext,
                size_bytes=excluded.size_bytes,
                width=excluded.width,
                height=excluded.height,
                seq_in_doc=excluded.seq_in_doc,
                extract_version=excluded.extract_version,
                status='active',
                source_page=excluded.source_page
        ''', (
            doc_id,
            info.get('uid'),
            info['content_hash'],
            info['rel_path'],
            info['ext'],
            info.get('start'),
            info.get('end'),
            info['size_bytes'],
            info['width'],
            info['height'],
            info['seq_in_doc'],
            EXTRACT_VERSION,
            source_page,
        ))
        n += 1
    return n


# ========== 批量处理函数 ==========

def find_word_files(path: str, recursive: bool = True) -> List[str]:
    """查找目录中的所有Word文档"""
    path = Path(path)
    files = []
    
    if path.is_file():
        if path.suffix.lower() in ['.doc', '.docx']:
            files.append(str(path))
    elif path.is_dir():
        pattern = '**/*' if recursive else '*'
        for ext in ['.doc', '.docx']:
            files.extend(str(f) for f in path.glob(f'{pattern}{ext}'))
    
    return sorted(files)


def process_single_file(args: Tuple) -> dict:
    """处理单个文件（用于多线程）

    返回:
        {'file', 'success', 'count', 'paths', 'error', 'doc_id', 'imgs'}
    """
    doc_path, output_base, flat, db_path, register = args
    doc_name = Path(doc_path).stem
    rel_path = Path(doc_path).parent
    
    if flat:
        output_dir = output_base
    else:
        output_dir = str(Path(output_base) / doc_name)
    
    try:
        count, paths, imgs = extract_word_images(doc_path, output_dir)
        result = {
            'file': doc_path,
            'success': True,
            'count': count,
            'paths': paths,
            'error': None,
            'imgs': imgs,
        }
        # 资产登记（每个文档独立连接，避免线程间共享连接）
        if register and imgs:
            conn = dbmod.get_connection(db_path)
            try:
                doc_abs = str(Path(doc_path).resolve())
                file_hash = hashlib.md5(open(doc_path, 'rb').read()).hexdigest()
                file_size = os.path.getsize(doc_path)
                file_mtime = os.path.getmtime(doc_path)
                fmt = detect_format(doc_path)
                # 取Data流长度（OLE2才有）
                stream_len = None
                if fmt == 'ole2':
                    try:
                        ole = olefile.OleFileIO(doc_path)
                        stream_len = ole.get_size('Data') if ole.exists('Data') else None
                        ole.close()
                    except Exception:
                        stream_len = None
                doc_id = register_document(conn, doc_abs, file_hash, file_size, file_mtime, fmt, stream_len, count)
                register_images(conn, doc_id, imgs)
                conn.commit()
                result['doc_id'] = doc_id
            except Exception as e:
                conn.rollback()
                result['register_error'] = str(e)
            finally:
                conn.close()
        return result
    except Exception as e:
        return {
            'file': doc_path,
            'success': False,
            'count': 0,
            'paths': [],
            'error': str(e),
            'imgs': []
        }


def main():
    parser = argparse.ArgumentParser(
        description='Word文档图片提取器（智能版 v3 - 原生登记图片资产）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python Word图片提取.py 报告.docx
  python Word图片提取.py ./文档目录
  python Word图片提取.py ./文档目录 -o ./输出 -w 8
  python Word图片提取.py ./文档目录 --db ./ocr结果/ocr_results.db --no-register
        """
    )
    parser.add_argument('path', help='Word文档路径或目录路径')
    parser.add_argument('-o', '--output', default='./word图片', help='输出根目录（默认：./word图片）')
    parser.add_argument('-w', '--workers', type=int, default=4, help='并行线程数（默认：4）')
    parser.add_argument('--no-subdir', action='store_true', help='不递归子目录')
    parser.add_argument('--flat', action='store_true', help='所有图片放在同一目录')
    parser.add_argument('--db', default='./ocr结果/ocr_results.db', help='资产数据库路径（默认：./ocr结果/ocr_results.db）')
    parser.add_argument('--no-register', action='store_true', help='只提取不登记资产档案')
    
    args = parser.parse_args()
    
    # 查找Word文件
    files = find_word_files(args.path, recursive=not args.no_subdir)
    
    if not files:
        print(f"未找到Word文档: {args.path}")
        sys.exit(1)
    
    print(f"找到 {len(files)} 个Word文档")
    print(f"输出目录: {args.output}")
    print(f"线程数: {args.workers}")
    if not args.no_register:
        print(f"资产登记: 是（DB: {args.db}）")
    else:
        print(f"资产登记: 否（--no-register）")
    print()
    
    # 确保数据库表结构存在（含新表documents/doc_images）
    if not args.no_register:
        conn = dbmod.get_connection(args.db)
        dbmod.init_db(conn)
        conn.close()
    
    # 准备任务
    tasks = [(f, args.output, args.flat, args.db, not args.no_register) for f in files]
    
    # 多线程处理
    total_images = 0
    total_time = 0
    success_count = 0
    error_count = 0
    register_count = 0
    
    start_time = time.perf_counter()
    
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_single_file, task): task[0] for task in tasks}
        
        for future in as_completed(futures):
            result = future.result()
            doc_path = result['file']
            doc_name = Path(doc_path).name
            
            if result['success']:
                reg = ''
                if not args.no_register:
                    if result.get('doc_id'):
                        reg = f" 登记doc_id={result['doc_id']}"
                        register_count += 1
                    elif result.get('register_error'):
                        reg = f"  ⚠登记失败: {result['register_error'][:60]}"
                print(f"✓ {doc_name:<40s} {result['count']:>4d} 张图片{reg}")
                total_images += result['count']
                success_count += 1
            else:
                print(f"✗ {doc_name:<40s} 错误: {result['error']}")
                error_count += 1
    
    total_time = time.perf_counter() - start_time
    
    # 打印汇总
    print()
    print("=" * 60)
    print(f"处理完成！")
    print(f"  成功: {success_count} 个文档")
    print(f"  失败: {error_count} 个文档")
    print(f"  提取: {total_images} 张图片")
    if not args.no_register:
        print(f"  登记: {register_count} 个文档（documents/doc_images表）")
    print(f"  耗时: {total_time:.2f} 秒")
    if total_time > 0:
        print(f"  速度: {total_images/total_time:.1f} 张/秒")
    print("=" * 60)


if __name__ == '__main__':
    main()
