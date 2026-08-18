#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
################################################################################
#                                                                              #
#             LAC 人名标注方案 v2.2（LAC 神经网络 + 规则融合）                   #
#                                                                              #
################################################################################

┌────────────────────────────────────────────────────────────────────────────┐
│ 一、项目背景                                                                │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  【项目】北京市顺义区医院2020年度信息化建设提升项目（验收材料 OCR 工程）        │
│  【数据库】工作空间.db（17 张表 doc_01 ~ doc_17，106,339 行 OCR 文本）        │
│  【表结构】统一范式: id, seq, result_id, text, person_name_confidence       │
│  【任务】对 doc_XX.text 字段做人名标注，命中人名的行写入 person_name_confidence│
│          （0~1，数值越大越可能是人名），用于后续人名马赛克处理。               │
│                                                                            │
│  【数据特点】                                                               │
│    1. OCR 碎片化短文本：界面截图文字被切成 2~10 字的小块，无完整句子上下文      │
│    2. 医疗领域词噪声大：过敏/麻醉/查体/既往史/卡介苗/舒巴坦… 全是"姓氏开头"    │
│    3. 软件 UI 词噪声：查看/全选/安全控制/申请日期/平均值… 极易误判为 2字人名   │
│    4. 脱敏姓名常见：王*、薛**、刁*女/82岁/2017093017（* 号遮蔽）              │
│    5. 人名出现形态：姓名：张三 / 医师签名：景素芬 / 2020-08-07景素芬          │
│                    / 董海涛（医生名单截图）/ 老年患者陈某，男，92岁            │
│                                                                            │
│  【难点】通用 NER（人名识别）模型依赖句子上下文，在碎片化 OCR 短文本上精度崩盘； │
│          纯词典规则（jieba nr）误报率极高（医疗术语/UI 词都是"疑似人名"）。     │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 二、方案选型对比（已实测/调研）                                              │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  ┌────────────┬──────────────┬──────────┬────────────────────────────────┐ │
│  │ 方案        │ 精度(本场景)  │ 速度     │ 结论                            │ │
│  ├────────────┼──────────────┼──────────┼────────────────────────────────┤ │
│  │ 百度 LAC    │ 高（PER 标签， │ CPU 单线程│ ✅ 主引擎：提取即几乎正确，       │ │
│  │ (paddle)   │ 宁缺毋滥）     │ ~1850条/s │    但漏脱敏/标签字段            │ │
│  ├────────────┼──────────────┼──────────┼────────────────────────────────┤ │
│  │ jieba posseg│ 低（nr 词性，  │ 极快     │ ⚠️ 兜底引擎：误报多，需黑名单     │ │
│  │            │ 词典+规则）    │          │    补漏                        │ │
│  ├────────────┼──────────────┼──────────┼────────────────────────────────┤ │
│  │ 哈工大 LTP  │ 中规中矩      │ 快       │ ✖ 无逻辑短文本效果一般           │ │
│  ├────────────┼──────────────┼──────────┼────────────────────────────────┤ │
│  │ HanLP      │ 依赖上下文最弱 │ 中       │ ✖ 需 Java/大模型，碎片文本垫底   │ │
│  ├────────────┼──────────────┼──────────┼────────────────────────────────┤ │
│  │ LLM 大模型  │ 最高          │ 慢/贵    │ ✖ 10万行×0.5~2分钱≈500~2000元， │ │
│  │ (Qwen等)   │              │          │    序列标注不稳定，医疗数据出本地 │ │
│  │            │              │          │    有合规风险，仅适合抽样复核      │ │
│  └────────────┴──────────────┴──────────┴────────────────────────────────┘ │
│                                                                            │
│  【最终结论】LAC 主识别 + 规则补漏（T1 标签 / T2 脱敏 / T5 称呼）＝ 互补最优    │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 三、融合打分体系（T0~T6 多级证据）                                           │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  分值        证据来源                      命中示例                          │
│  ─────      ────────────────────────       ────────────────────────────     │
│  1.00  T1   标签上下文（规则正则）          姓名：张三 / 医师签名：景素芬      │
│  1.00  T1   患者：柳长卿…（病历头）         患者：柳长卿病历号：20181123003    │
│  0.95  T2   脱敏姓名（姓+星号）             王*|男26岁 / 刘** / 刁*女/82岁    │
│  0.95  T1   医生字段（规则正则）            主管医生：杜俊华 / 申请医生：吴际鸣 │
│  0.85  T3   LAC PER + 纯中文 + 姓氏开头     景素芬 / 赵保静 / 董海涛          │
│  0.82  T4   LAC PER + 纯中文 + 姓不在表     岳增花（"岳"不在姓氏表）           │
│  0.80  T6   LAC PER + 上下文词 + 重复       2020-08-07景素芬                  │
│  0.75  T5   姓+称呼                        李医生 / 欧阳医生 / 姚医生         │
│  0.70  T6   含数字/括号变体                 张三2 / [王五] / 【于峰】          │
│  0.65  T6   jieba 长文本兜底                （仅无 LAC 时）                   │
│  0.50  T1   姓名标签但值为拼音/账号          姓名：wyl_1（低置信度保留）        │
│  0.00  —    未命中                          —                                │
│                                                                            │
│  【加分项】+0.10 上下文词（医生/患者/姓名/签名/主刀…）                        │
│            +0.05 跨记录重复 >=3 次（同一人名多次出现更可信）                   │
│            +0.08 同图名单 >=3 个候选（医生/护士名单截图，多人并列出现）        │
│            封顶 0.85（除 T1/T2 强证据外）                                    │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 四、LAC PER 过滤规则（降噪）                                                 │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 黑名单子串命中 → 排除（约 100 个实测噪声词：                            │
│     卫宁/金仕达/费别/素锦芬/元华/关津/阿萨/衍道/蓉告/妞妞/平七/田出/陶外/     │
│     段萧/纪叠/方对方/陈小配/卡马西平/阿莫西/米祥/关健/文存/危重抢救/单病种/   │
│     应用场景/相似患者/皮试结果/全景设置… 见 LAC_BLACKLIST / BLACKLIST_SUBSTR）│
│  2. 纯拉丁单词 → 拼音/变量/账号（多词英文人名如 'Mark R. Amaya' 保留）       │
│  3. 单字 → 排除（避免 李/王/卡 等单姓误报）                                   │
│  4. 尾部拉丁字母/数字 → 排除（张全A / 沙蓉A1 / 陈小配A1 / 卢体A / T平七）    │
│  5. 含数字 → 降分 0.70（张三2 / 李四5 可能为测试数据）                       │
│  6. 机构/地名后缀 → 排除（镇/村/路/公司/集团/系统/平台…见 SUFFIXES）         │
│  7. 系统词前缀 → 排除（管理/查询/患者/统计/设置…见 PREFIXES）                 │
│  8. 姓氏表前置判定（SURNAMES 400+ 单姓 + COMPOUND_SURNAMES 复姓）           │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 五、环境安装（重要）                                                        │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  Python 3.12 + Windows 实测可行：                                           │
│                                                                            │
│  # 1. 安装 LAC 及 paddle（2.6.2 是最后一个带 fluid 的版本）                  │
│  pip install setuptools<81                     # 旧版 LAC 需要 pkg_resources │
│  pip install lac --no-build-isolation           # 2.1.2                     │
│  pip install "paddlepaddle==2.6.2"              # 2.6.2 支持 cp312          │
│                                                                            │
│  # 2. 关键 patch：paddle 2.6 移除了 paddle.fluid，LAC 2.1.2 仍引用它          │
│  #    将 site-packages/LAC/ 下所有 .py 中的 paddle.fluid 替换为 paddle.base  │
│  #    （本机已 patch 完成，脚本无需处理）                                     │
│  #    cd <Python>/Lib/site-packages/LAC                                        │
│  #    sed -i 's/paddle\.fluid/paddle.base/g' *.py                            │
│                                                                            │
│  # 3. 验证                                                                  │
│  python -c "from LAC import LAC; lac=LAC(mode='lac'); print(lac.run('张三'))" │
│                                                                            │
│  # 若未安装 LAC，脚本自动降级为纯规则引擎（仅 T1/T2/T5 + jieba 兜底）         │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 六、用法示例                                                                │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  python lac方案.py --mode hybrid --dry-run            # 融合方案预览（不写库）│
│  python lac方案.py --mode hybrid --write              # 正式写库 doc_01      │
│  python lac方案.py --mode hybrid --write --table doc_02  # 指定表            │
│  python lac方案.py --mode hybrid --all --dry-run      # 预览全部 17 张表      │
│  python lac方案.py --mode hybrid --write --all        # 批量写库（每表独立备份）│
│  python lac方案.py --mode diff                        # 三方案差异对比        │
│  python lac方案.py --mode rule --dry-run              # 纯规则方案预览        │
│  python lac方案.py --mode lac  --dry-run              # 纯 LAC 方案预览       │
│  python lac方案.py --mode hybrid --report             # 生成 Markdown 报告    │
│  python lac方案.py --mode hybrid --export out.json    # 导出结果 JSON         │
│  python lac方案.py --mode hybrid --threshold 0.8      # 只保留 >=0.8 的命中   │
│  python lac方案.py --verify                           # 校验库中已标注数据    │
│  python lac方案.py --benchmark                        # 性能基准测试          │
│  python lac方案.py --mode hybrid --show 20            # 显示前 20 条命中      │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 七、迭代历史（版本）                                                        │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  v1.0  2026-08-18  纯规则方案（doc01人名标注.py）：jieba nr + 多级证据打分，  │
│                     命中 362（含大量 UI 噪声）                               │
│  v1.1  2026-08-18  引入同图名单（roster）判定 + 词典词排除，噪声降到 159      │
│  v2.0  2026-08-18  集成百度 LAC（PER 标签）为主引擎，规则 T1/T2/T5 补漏       │
│                     长文本 LAC 识别误报约 30 条（危重抢救/单病种…）           │
│  v2.1  2026-08-18  实测 doc_01 补充 LAC 长文本误报黑名单 + 后缀/前缀过滤，     │
│                     融合命中 165，0.80 段误报清零                             │
│  v2.2  2026-08-18  正式写库 doc_01（165 行），增加报告/导出/批量/验证/基准功能 │
│                                                                            │
│  【实测效果】doc_01 共 11,940 行，最终标注 165 行：                           │
│    1.00×13 / 0.95×34 / 0.85×89 / 0.82×2 / 0.80×13 / 0.75×6 / 0.70×4        │
│    / 0.65×2 / 0.50×2                                                        │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 八、备份与回滚                                                              │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  每次 --write 前自动备份：工作空间.db.bak_lac_<时间戳>                        │
│  回滚：将备份文件覆盖回 工作空间.db 即可                                     │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────┐
│ 九、FAQ / 注意事项                                                          │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  1. 为什么保留 0.50 的拼音账号？ 姓名：wyl_1 表示姓名字段确实存在，只是 OCR   │
│     把值识别成了拼音/账号，保留低分供下游判断。                               │
│  2. 人名标注是"宁缺毋滥"任务：低分宁可保留也不误报（马赛克误伤 UI 文字更糟）   │
│  3. --all 批量写库时每张表独立生成备份，互不影响。                            │
│  4. 新表适配：不同文档类型（如合同/实施方案）人名出现形态可能不同，建议先      │
│     --dry-run 检查命中样本再 --write。                                       │
│  5. 若要降低阈值：--threshold 0.8 会丢弃 0.65/0.7/0.75 的弱证据命中。         │
│  6. LAC 首次加载会输出 Deprecated 警告，属正常现象，不影响结果。              │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘
"""

import os
import re
import sys
import json
import time
import shutil
import sqlite3
import argparse
import datetime
from collections import Counter

import jieba.posseg as pseg

# ================================================================
# 路径常量
# ================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "ocr结果", "工作空间.db")
REPORT_DIR = os.path.join(BASE_DIR, "ocr结果", "人名标注报告")
ALL_TABLES = [f"doc_{i:02d}" for i in range(1, 18)]

# ================================================================
# LAC 引擎（主引擎）
# ================================================================
LAC_AVAILABLE = False
_lac = None


def init_lac(quiet=False):
    """加载百度 LAC 引擎（PER 标签人名识别），失败时返回 False（降级规则）"""
    global LAC_AVAILABLE, _lac
    if LAC_AVAILABLE:
        return True
    try:
        from LAC import LAC
        _lac = LAC(mode="lac")
        LAC_AVAILABLE = True
        if not quiet:
            print("[LAC] 引擎已加载 (mode=lac)")
    except Exception as e:
        if not quiet:
            print(f"[LAC] 不可用: {e}（自动降级为纯规则引擎）")
    return LAC_AVAILABLE


# LAC PER 误报黑名单（实测 doc_01，逐条人工复核）
LAC_BLACKLIST = {
    # ---- 公司/产品名 ----
    "卫宁", "金仕达", "金山", "和仁堂", "贵州百灵",
    # ---- 医疗/UI/统计噪声 ----
    "费别", "素锦芬", "纪叠", "田出", "陶外", "段萧", "方对方", "元华",
    "关津", "阿萨", "衍道", "蓉告", "妞妞", "平七", "T平七", "00健",
    "住院", "卡马西平", "阿莫西", "米祥", "关健", "文存", "卡", "李", "王",
    "陈木林", "张全", "沙蓉", "陈小配", "卢体A", "宁健康", "陈小", "策",
    # ---- 医疗词误报 ----
    "药敏",
    # ---- 拉丁/变量/拼音/账号 ----
    "HEALTH", "BIU", "TESTDOxy", "kqk", "ket", "sjnk", "uuyu", "kkmt",
    "yut", "uuyut", "yfh", "aexw", "tiuwyu", "eiu", "euyu", "keiu",
    "ypsyb", "ys", "timekey", "yykey", "yskey", "0A", "BANK", "TJGL",
    "YNKH", "YBKH", "YHKH", "SBKH", "UpdatePatient", "MergePatient",
    "DNHAT", "HHAD", "YE", "ean", "YYCJ", "YF", "YS", "zhanwanting",
    "zhaozhifang", "peng", "Mark", "ZenithUS", "安微",
}

# 英文多词人名（保留）：Mark R. Amaya
MULTI_WORD_EN_RE = re.compile(r"[A-Za-z]+[ .'-][A-Za-z]+")
# 中文字符后紧跟拉丁字母/数字（OCR 垃圾）：张全A、沙蓉A1、T平七
TRAILING_LATIN_RE = re.compile(r"[\u4e00-\u9fff][A-Za-z0-9]+$")
HAS_DIGIT_RE = re.compile(r"\d")

_lac_cache = {}


def lac_names(text: str):
    """LAC PER 识别 → 过滤后的 [(人名, 含数字低分标记)] 列表"""
    if not LAC_AVAILABLE or not text:
        return []
    if text in _lac_cache:
        return _lac_cache[text]
    try:
        words, tags = _lac.run(text)
    except Exception:
        return []
    out = []
    for w, tg in zip(words, tags):
        if tg != "PER":
            continue
        # 过滤 1: 黑名单子串
        if any(b in w for b in LAC_BLACKLIST):
            continue
        # 过滤 2: 纯拉丁单词 → 拼音/变量（多词英文人名保留）
        if re.fullmatch(r"[A-Za-z][A-Za-z'-]{1,}", w) and not MULTI_WORD_EN_RE.search(w):
            continue
        # 过滤 3: 单字
        if len(w) < 2:
            continue
        # 过滤 4: 尾部拉丁字母/数字（张全A / 沙蓉A1 / T平七）
        if TRAILING_LATIN_RE.search(w) and not MULTI_WORD_EN_RE.search(w):
            continue
        # 含数字 → 低分标记
        low = bool(HAS_DIGIT_RE.search(w))
        out.append((w, low))
    _lac_cache[text] = out
    return out


# ================================================================
# 姓氏表（规则引擎用）
# ================================================================
SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀羊於惠甄麹家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘斜厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴鬱胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍郤璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)

COMPOUND_SURNAMES = {
    "欧阳", "上官", "司马", "诸葛", "东方", "皇甫", "尉迟", "公孙", "慕容",
    "长孙", "宇文", "司徒", "鲜于", "司空", "闾丘", "子车", "亓官", "司寇",
    "巫马", "公西", "颛孙", "端木", "漆雕", "乐正", "壤驷", "公良", "拓跋",
    "夹谷", "宰父", "谷梁", "段干", "百里", "东郭", "南门", "呼延", "归海",
    "羊舌", "微生", "梁丘", "左丘", "东门", "西门", "南宫", "第五", "申屠",
    "赫连", "轩辕", "令狐", "钟离", "万俟", "独孤", "东野", "仲孙", "淳于",
    "单于", "太叔", "即墨", "达奚", "澹台", "公羊", "公冶", "宗政", "濮阳",
}

# 通用黑名单（规则 + 融合共用；含 LAC 长文本误报）
BLACKLIST_SUBSTR = {
    "卫宁", "金仕达", "金山", "和仁堂", "贵州百灵",
    "大师傅", "家床", "时问", "高优", "对方", "沙沙", "纪叠", "高低值",
    "项结果", "左边距", "平均值", "符号选择", "支部书记", "通过门诊",
    "连续查看", "明确诊断", "单区间", "安全控制", "申请日期", "方对方",
    "田出", "陶外", "过敏", "麻醉", "查体", "既往史", "病史", "西医",
    "中医", "体格检查", "卡介苗", "舒巴坦", "白蛋白", "白扁豆", "丹参",
    "牛膝", "荆芥", "泽兰", "克雷白", "温开水", "维生素", "脱敏", "巴结",
    "子宫", "克隆", "谷丙", "司琼", "查香", "哈炎", "皮增厚", "静杰",
    "曾用青", "青霉素", "青香素", "索引", "张数", "周转", "居保", "雷达",
    "桑基", "帕累", "宋体", "段长度", "严重者", "同比增加", "静默", "显隐",
    "银行卡", "米祥", "关健", "续溪路", "安微", "普华永", "余井镇", "涂庄",
    "王水", "王冰人", "梁入医", "卢体", "张全", "沙蓉", "陈小配", "段萧",
    "平七", "宁健康", "张口", "章第", "称堂", "预防供建", "住提全要",
    # LAC 长文本误报（实测）
    "危重抢救", "单病种", "文字医瞩", "时血管切", "安异情况", "时医难",
    "应用申请", "段落格式", "宣删除", "应用场景", "相似规则", "相似患者",
    "查看消息", "山西北", "全部患者", "关注患者", "皮试结果", "全景设置",
    "陈木林", "家庭地址", "家庭电话",
    # 跨表实测 UI/OCR 噪声（doc_02/10/13 等）
    "籍贯", "常用语", "安全性", "文件路径", "连接婴婴", "单症状",
    "义保景", "信辰", "星期", "常见",
    # LAC 医疗词误报
    "药敏", "相关检查",
}

# 机构/地名/系统后缀（token 以这些结尾 → 排除）
SUFFIXES = {
    "镇", "村", "组", "街", "路", "巷", "县", "市", "省", "科", "室", "部",
    "局", "所", "站", "院", "图", "表", "单", "册", "号", "公司", "集团",
    "股份", "有限", "记录", "字典", "指标", "名称", "时间", "编号", "号码",
    "卡号", "系统", "平台", "模块", "目录", "清单", "列表", "面板", "窗口",
    "界面", "页面", "屏幕", "菜单", "按钮", "标签", "图标", "状态", "信息",
    "数据", "文件", "文档", "分类", "类型", "类别", "版本", "编码", "序号",
    "标题", "主题", "摘要", "内容", "详情", "明细", "汇总", "合计", "总计",
    "金额", "费用", "价格", "单价", "数量", "次数", "人次", "人数", "张数",
    "份数", "比率", "占比", "比例", "排行", "排名", "趋势", "统计", "分析",
    "报告", "说明", "方案", "制度", "规定", "办法", "标准", "规范", "流程",
    "检查", "检验",
}

# 系统词前缀（token 以这些开头 → 排除）
PREFIXES = {
    "管理", "系统", "平台", "数据", "信息", "知识", "基础", "高级", "查询",
    "报表", "统计", "患者", "病人", "医生", "医师", "医院", "门诊", "住院",
    "药品", "病历", "处方", "诊断", "治疗", "用药", "检查", "检验", "手术",
    "护理", "单位", "金额", "费用", "医保", "挂号", "预约", "排班", "病种",
    "项目", "类别", "类型", "名称", "编号", "序号", "流水", "显示", "设置",
    "配置", "参数", "角色", "权限", "部门", "机构", "登录", "退出", "保存",
    "删除", "新增", "编辑", "修改", "检索", "搜索", "菜单", "按钮", "窗口",
    "界面", "页面", "功能", "操作", "流程", "审批", "审核", "监控", "日志",
    "消息", "通知", "帮助", "版本", "版权", "欢迎", "输入", "选择", "确认",
    "导出", "导入", "打印", "预览", "生成", "汇总", "分析", "评估", "考核",
    "指标", "公式", "规则", "策略", "模板", "样例", "示例", "说明", "提示",
    "警告", "错误", "成功", "失败", "等待", "加载", "智能", "临床", "中心",
    "全院", "科室", "护理部", "医务", "院感", "科教", "人事", "财务",
    "相关",
}

# 上下文词（T6 加分证据）
CONTEXT_WORDS = {
    "医生", "医师", "患者", "病人", "姓名", "签名", "主刀", "主管", "申请",
    "实验", "手术", "住院", "门诊", "报告", "主治", "上级", "检验", "检查",
    "就诊", "病历", "处方", "开单", "床号", "护士", "主任", "院长", "会诊",
}

# 标签正则（T1，规则强证据，优先级最高）
LABEL_PATTERNS = [
    (re.compile(r"(?:姓名|患者姓名|病人姓名|姓名拼音)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00),
    (re.compile(r"患者\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00),
    (re.compile(r"(?:姓)?名\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00),
    (re.compile(r"(?:医师|医生)?签名\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00),
    (re.compile(r"(?:主管|主刀|申请|报告|开单|处方|上级|主管医师|主治|接诊)?医生\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95),
    (re.compile(r"(?:手术一助|一助)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95),
    (re.compile(r"(?:实验人|操作人|报告人|检验人|记录人)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95),
]

# 脱敏姓名（T2）：王*、薛**、刁*女/82岁
MASKED_RE = re.compile(r"([\u4e00-\u9fff])([*＊]{1,3})")
CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
MASKED_AFTER_OK = set("|/：:，,、 男女岁()（）0123456789０１２３４５６７８９一二三四五六七八九十")
# 姓+称呼（T5）：李医生 / 欧阳医生
T5_RE = re.compile(r"^([\u4e00-\u9fff]{1,4})(医生|医师|主任|院长|护士长?|老师)$")
# 纯中文 2~4 字
PURE_CN_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")


def is_surname_prefix(name):
    """是否以姓氏开头（含复姓）"""
    if not name:
        return False
    if len(name) >= 2 and name[:2] in COMPOUND_SURNAMES:
        return True
    return name[0] in SURNAMES


def has_suffix(t):
    return any(t.endswith(s) for s in SUFFIXES)


def has_prefix(t):
    return any(t.startswith(p) for p in PREFIXES)


def blacklisted(t):
    return any(b in t for b in BLACKLIST_SUBSTR)


# ================================================================
# jieba 规则引擎（兜底）
# ================================================================
jieba_nr_full = set()
_cut_cache = {}


def cached_cut(text):
    if text not in _cut_cache:
        _cut_cache[text] = list(pseg.cut(text))
    return _cut_cache[text]


def is_known_word(tok):
    """jieba 将整词切为单个词典词（非人名）→ 大概率普通词"""
    toks = cached_cut(tok)
    return len(toks) == 1 and toks[0].word == tok


def preprocess(texts, result_ids=None):
    """
    第一遍预处理：
      - 收集整词 nr 命中（jieba_nr_full）
      - token 全局计数（重复人名 +0.05）
      - 同图名单统计（同一 result_id 中 >=3 个纯中文姓氏词 → 名单照片）
    """
    token_counter = Counter()
    roster_counter = Counter()
    for i, t in enumerate(texts):
        if not t:
            continue
        tokens = cached_cut(t)
        if len(tokens) == 1 and tokens[0].flag in ("nr", "nrfg"):
            jieba_nr_full.add(t.strip())
        for w in tokens:
            if w.flag in ("nr", "nrfg") and len(w.word) >= 2:
                token_counter[w.word] += 1
        if result_ids is not None:
            for w in tokens:
                if (PURE_CN_RE.fullmatch(w.word) and not blacklisted(w.word)
                        and not has_suffix(w.word) and not has_prefix(w.word)
                        and is_surname_prefix(w.word)):
                    roster_counter[result_ids[i]] += 1
    return token_counter, roster_counter


def rule_score(text, token_counts, roster_counter, rid):
    """纯规则打分（jieba nr + 多级证据，无 LAC 时使用）"""
    if not text:
        return 0.0, None
    s = text.strip()
    # T1 标签
    for pat, base in LABEL_PATTERNS:
        m = pat.search(s)
        if m:
            val = m.group(1).strip()
            if val:
                if re.fullmatch(r"[\u4e00-\u9fff*＊]{1,6}", val):
                    return base, val
                return 0.5, val
    m = re.search(r"(?:姓名|患者姓名|病人姓名)\s*[:：]\s*(.+)$", s)
    if m and m.group(1).strip():
        return 0.5, m.group(1).strip()
    # T2 脱敏
    for m in MASKED_RE.finditer(s):
        ch = m.group(1)
        if ch in SURNAMES:
            # 前置字符为汉字（药房*）→ UI词非脱敏姓名
            if m.start() > 0 and CJK_CHAR.match(s[m.start() - 1]):
                continue
            after = s[m.end():]
            if not after or after[0] in MASKED_AFTER_OK:
                return 0.95, m.group(0)
    # T5 称呼
    m = T5_RE.fullmatch(s)
    if m and is_surname_prefix(m.group(1)):
        return 0.75, m.group(0)
    # T3/T4 纯中文
    if PURE_CN_RE.fullmatch(s):
        if blacklisted(s) or has_suffix(s) or has_prefix(s):
            return 0.0, None
        if is_surname_prefix(s):
            if s in jieba_nr_full:
                return 0.85, s
            if is_known_word(s):
                return 0.0, None
            if len(s) >= 3:
                if roster_counter.get(rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                    return 0.80, s
                return 0.0, None
            score = 0.72
            if roster_counter.get(rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                score = 0.80
            return score, s
        return 0.0, None
    # T6 长文本 jieba
    best, best_name = 0.0, None
    for w in cached_cut(s):
        if w.flag not in ("nr", "nrfg") or len(w.word) < 2:
            continue
        tok = w.word
        if blacklisted(tok) or has_suffix(tok) or has_prefix(tok) or not is_surname_prefix(tok):
            continue
        idx = s.find(tok)
        if idx >= 0:
            nxt = s[idx + len(tok): idx + len(tok) + 1]
            if nxt and nxt.isascii() and nxt.isalpha():
                continue
        sc = 0.65
        if any(cw in s for cw in CONTEXT_WORDS):
            sc += 0.10
        if token_counts.get(tok, 0) >= 3:
            sc += 0.05
        sc = min(sc, 0.85)
        if sc > best:
            best, best_name = sc, tok
    return best, best_name


# ================================================================
# 融合打分（推荐方案，doc_01 已实测 165 行标注）
# ================================================================
def hybrid_score(text, token_counts, roster_counter, rid):
    """LAC 主识别 + 规则补漏（T1 标签 / T2 脱敏 / T5 称呼）"""
    if not text:
        return 0.0, None
    s = text.strip()

    # ---- T1 标签（规则，优先级最高）----
    for pat, base in LABEL_PATTERNS:
        m = pat.search(s)
        if m:
            val = m.group(1).strip()
            if val:
                if re.fullmatch(r"[\u4e00-\u9fff*＊]{1,6}", val):
                    return base, val
                return 0.5, val
    m = re.search(r"(?:姓名|患者姓名|病人姓名)\s*[:：]\s*(.+)$", s)
    if m and m.group(1).strip():
        return 0.5, m.group(1).strip()

    # ---- T2 脱敏（规则）----
    for m in MASKED_RE.finditer(s):
        ch = m.group(1)
        if ch in SURNAMES:
            # 前置字符为汉字（药房*）→ UI词非脱敏姓名
            if m.start() > 0 and CJK_CHAR.match(s[m.start() - 1]):
                continue
            after = s[m.end():]
            if not after or after[0] in MASKED_AFTER_OK:
                return 0.95, m.group(0)

    # ---- T5 称呼（规则）----
    m = T5_RE.fullmatch(s)
    if m and is_surname_prefix(m.group(1)):
        return 0.75, m.group(0)

    # ---- 以下交给 LAC（无 LAC 时退化为 jieba 规则）----
    names = lac_names(s) if LAC_AVAILABLE else []

    # ---- T3/T4 纯中文整词 ----
    if PURE_CN_RE.fullmatch(s):
        if blacklisted(s) or has_suffix(s) or has_prefix(s):
            return 0.0, None
        if names:
            nm = names[0][0]
            if is_surname_prefix(nm):
                return (0.85, nm) if not names[0][1] else (0.70, nm)
            return 0.82, nm  # 姓不在姓氏表（如岳增花）
        # LAC 未命中 → jieba 兜底
        if is_surname_prefix(s):
            if s in jieba_nr_full:
                return 0.85, s
            if is_known_word(s):
                return 0.0, None
            if len(s) >= 3:
                if roster_counter.get(rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                    return 0.80, s
                return 0.0, None
            score = 0.72
            if roster_counter.get(rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                score = 0.80
            return score, s
        return 0.0, None

    # ---- T6 长文本 / 其他 → LAC ----
    if names:
        best, best_name = 0.0, None
        for nm, low in names:
            if blacklisted(nm) or has_suffix(nm) or has_prefix(nm):
                continue
            sc = 0.70 if low else 0.72
            if any(cw in s for cw in CONTEXT_WORDS):
                sc += 0.10
            if token_counts.get(nm, 0) >= 3:
                sc += 0.05
            if is_surname_prefix(nm):
                sc = max(sc, 0.80)
            if MULTI_WORD_EN_RE.search(nm):  # 英文人名
                sc = max(sc, 0.70)
            sc = min(sc, 0.85)
            if sc > best:
                best, best_name = sc, nm
        return best, best_name

    # ---- 无 LAC 命中 → jieba 长文本兜底 ----
    best, best_name = 0.0, None
    for w in cached_cut(s):
        if w.flag not in ("nr", "nrfg") or len(w.word) < 2:
            continue
        tok = w.word
        if blacklisted(tok) or has_suffix(tok) or has_prefix(tok) or not is_surname_prefix(tok):
            continue
        idx = s.find(tok)
        if idx >= 0:
            nxt = s[idx + len(tok): idx + len(tok) + 1]
            if nxt and nxt.isascii() and nxt.isalpha():
                continue
        sc = 0.65
        if any(cw in s for cw in CONTEXT_WORDS):
            sc += 0.10
        if token_counts.get(tok, 0) >= 3:
            sc += 0.05
        sc = min(sc, 0.85)
        if sc > best:
            best, best_name = sc, tok
    return best, best_name


# ================================================================
# 工具函数
# ================================================================
def load_rows(conn, tb):
    """读取表数据；表不存在返回 None"""
    try:
        return conn.execute(f"SELECT id, text, result_id FROM {tb}").fetchall()
    except sqlite3.OperationalError:
        return None


def backup_db(conn, tag="lac"):
    """备份数据库（SQLite 在线备份）"""
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = f"{DB_PATH}.bak_{tag}_{ts}"
    dst = sqlite3.connect(bak)
    conn.backup(dst)
    dst.close()
    return bak


def write_db(conn, tb, result):
    """写库：result = {id: (score, name)}"""
    updates = [(sc, rid) for rid, (sc, _) in result.items()]
    bak = backup_db(conn, "lac")
    print(f"[备份] {bak}")
    conn.executemany(f"UPDATE {tb} SET person_name_confidence=? WHERE id=?", updates)
    conn.commit()
    print(f"[写入] {tb} 更新 {len(updates)} 行")


def export_result(rows, result, path):
    """导出 JSON：含 id/text/score/name/result_id"""
    text_of = {r[0]: r[1] for r in rows}
    rid_of = {r[0]: r[2] for r in rows}
    data = [
        {"id": rid, "result_id": rid_of[rid], "text": text_of[rid],
         "score": round(sc, 4), "name": nm}
        for rid, (sc, nm) in sorted(result.items(), key=lambda x: -x[1][0])
    ]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"[导出] {path}（{len(data)} 条）")


def generate_report(tb, rows, result, mode, elapsed, out_dir=REPORT_DIR):
    """生成 Markdown 报告"""
    os.makedirs(out_dir, exist_ok=True)
    text_of = {r[0]: r[1] for r in rows}
    dist = Counter(round(sc, 2) for sc, _ in result.values())
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# 人名标注报告：{tb}",
        "",
        f"- 生成时间：{ts}",
        f"- 模式：{mode}（{'LAC 已启用' if LAC_AVAILABLE else '纯规则降级'}）",
        f"- 表行数：{len(rows)}，命中：{len(result)}",
        f"- 耗时：{elapsed:.1f}s",
        "",
        "## 分值分布",
        "",
        "| 分值 | 数量 |",
        "|------|------|",
    ]
    for sc, cnt in sorted(dist.items(), reverse=True):
        lines.append(f"| {sc:.2f} | {cnt} |")
    lines += ["", "## 命中明细", "", "| 分值 | id | 人名 | 原文 |", "|------|----|------|------|"]
    for rid, (sc, nm) in sorted(result.items(), key=lambda x: -x[1][0]):
        t = text_of[rid]
        lines.append(f"| {sc:.2f} | {rid} | {nm} | {t[:80].replace('|', '\\|')} |")
    path = os.path.join(out_dir, f"{tb}_人名标注报告.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[报告] {path}")


# ================================================================
# 主流程
# ================================================================
def main():
    ap = argparse.ArgumentParser(
        description="LAC 人名标注方案 v2.2（LAC 神经网络 + 规则融合）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("八、")[0],  # 只展示前半段文档
    )
    ap.add_argument("--mode", default="hybrid", choices=["lac", "rule", "hybrid", "diff"],
                    help="打分模式：hybrid(推荐) / lac / rule / diff 对比")
    ap.add_argument("--table", default="doc_01", help="目标表名（默认 doc_01）")
    ap.add_argument("--all", action="store_true", help="批量处理全部 doc_01~doc_17")
    ap.add_argument("--dry-run", action="store_true", help="只预览不写库")
    ap.add_argument("--write", action="store_true", help="写库（自动备份）")
    ap.add_argument("--show", type=int, default=0, help="显示前 N 条命中")
    ap.add_argument("--threshold", type=float, default=0.0, help="最低保留分值（默认 0）")
    ap.add_argument("--report", action="store_true", help="生成 Markdown 报告")
    ap.add_argument("--export", metavar="PATH", help="导出结果 JSON 到文件")
    ap.add_argument("--verify", action="store_true", help="校验库中已标注数据")
    ap.add_argument("--benchmark", action="store_true", help="性能基准测试")
    args = ap.parse_args()

    # ---- 校验模式 ----
    if args.verify:
        verify_db(args.table, args.all)
        return
    if args.benchmark:
        benchmark()
        return

    # ---- 参数检查 ----
    if args.all and args.table != "doc_01":
        print("[警告] --all 会覆盖 --table，忽略 --table")
    tables = ALL_TABLES if args.all else [args.table]

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA busy_timeout=30000")
    t0 = time.time()

    for tb in tables:
        rows = load_rows(conn, tb)
        if rows is None:
            print(f"[跳过] 表 {tb} 不存在")
            continue

        # ---- 预处理 ----
        token_counts, roster = Counter(), Counter()
        if args.mode in ("rule", "hybrid", "diff"):
            jieba_nr_full.clear()
            _cut_cache.clear()
            token_counts, roster = preprocess([r[1] for r in rows], [r[2] for r in rows])
        if args.mode in ("lac", "hybrid", "diff"):
            init_lac(quiet=len(tables) > 1)

        # ---- 打分 ----
        result = {}  # id -> (score, name)
        for rid, text, r2 in rows:
            if args.mode == "lac":
                names = lac_names(text)
                if names:
                    nm, low = names[0]
                    sc = 0.80 if not low else 0.70
                    if MULTI_WORD_EN_RE.search(nm):
                        sc = max(sc, 0.70)
                    result[rid] = (sc, nm)
            elif args.mode == "rule":
                sc, nm = rule_score(text, token_counts, roster, r2)
                if sc > 0:
                    result[rid] = (sc, nm)
            else:  # hybrid
                sc, nm = hybrid_score(text, token_counts, roster, r2)
                if sc > 0:
                    result[rid] = (sc, nm)

        # ---- 阈值过滤 ----
        if args.threshold > 0:
            result = {rid: (sc, nm) for rid, (sc, nm) in result.items() if sc >= args.threshold}

        dist = Counter(round(sc, 2) for sc, _ in result.values())
        elapsed = time.time() - t0
        print(f"\n===== {tb} | 模式 {args.mode} | 命中 {len(result)}/{len(rows)} =====")
        print("分值分布:", dict(sorted(dist.items(), reverse=True)))

        # ---- 展示 ----
        if args.show > 0:
            text_of = {r[0]: r[1] for r in rows}
            for rid, (sc, nm) in sorted(result.items(), key=lambda x: -x[1][0])[:args.show]:
                print(f"  {sc:.2f}\t{rid}\t{nm}\t{text_of[rid]}")

        # ---- 报告 / 导出 ----
        if args.report:
            generate_report(tb, rows, result, args.mode, time.time() - t0)
        if args.export:
            export_result(rows, result, args.export)

        # ---- 写库 ----
        if args.write and result:
            write_db(conn, tb, result)
        elif args.write:
            print(f"[写入] {tb} 无命中，跳过")

    conn.close()
    print(f"\n[完成] 总耗时 {time.time() - t0:.1f}s")


# ================================================================
# 校验模式：检查库中已标注数据
# ================================================================
def verify_db(table="doc_01", all_tables=False):
    conn = sqlite3.connect(DB_PATH)
    tables = ALL_TABLES if all_tables else [table]
    print(f"{'表':<10} {'总行数':>8} {'已标注':>8} {'占比':>8}")
    print("-" * 40)
    total_nonzero = 0
    for tb in tables:
        rows = load_rows(conn, tb)
        if rows is None:
            print(f"{tb:<10} 不存在")
            continue
        n = len(rows)
        nonz = conn.execute(
            f"SELECT COUNT(*) FROM {tb} WHERE person_name_confidence > 0").fetchone()[0]
        total_nonzero += nonz
        print(f"{tb:<10} {n:>8} {nonz:>8} {nonz/n*100:>7.2f}%")
    print("-" * 40)
    print(f"合计已标注: {total_nonzero} 行")
    conn.close()


# ================================================================
# 基准测试：识别速度
# ================================================================
def benchmark():
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("SELECT text FROM doc_01").fetchall()
    conn.close()
    texts = [r[0] for r in rows]
    uniq = list(dict.fromkeys(texts))
    init_lac()
    print(f"[基准] doc_01 共 {len(texts)} 行，唯一文本 {len(uniq)} 条")

    t0 = time.time()
    if LAC_AVAILABLE:
        _lac.run(uniq)
        dt = time.time() - t0
        print(f"[LAC] 批量 {len(uniq)} 条耗时 {dt:.1f}s，速度 {len(uniq)/dt:.0f} 条/s")
    else:
        print("[LAC] 未安装，跳过")

    t0 = time.time()
    for t in uniq:
        cached_cut(t)
    dt = time.time() - t0
    print(f"[jieba] 批量 {len(uniq)} 条耗时 {dt:.1f}s，速度 {len(uniq)/dt:.0f} 条/s")


if __name__ == "__main__":
    main()
