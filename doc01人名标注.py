#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
                        doc_XX 人名标注工具 v1.0
================================================================================

【功能】
    对 工作空间.db 中指定表（默认 doc_01）的 text 字段进行人名识别，
    命中人名的行写入 person_name_confidence（0~1，越大越可能是人名）。

【打分策略（多级证据）】
    T1  标签上下文（姓名：X / 医师签名：X / 主管医生：X / 手术一助：X…）  -> 1.00 / 0.95
    T2  脱敏姓名（王*、薛**、刁*女/82岁…）                               -> 0.95
    T3  纯中文2~4字 + 姓氏开头 + jieba(nr) 整词命中                       -> 0.85
    T4  纯中文2~4字 + 姓氏开头 + 词典外组合（未知词）                     -> 0.72
        +0.08 同图名单（同 result_id >=3 个候选）或 跨记录重复(>=3次)；上限 0.80
    T5  姓+称呼（李医生 / 欧阳医生）                                      -> 0.75
    T6  长文本中 jieba(nr) 2~4字人名片段                                   -> 0.65
        +0.10 上下文词（医生/患者/姓名/签名…）；+0.05 跨记录重复(>=3次)；上限0.85

【过滤】
    单字token、黑名单词（医疗术语/药品/公司名/UI词）、
    机构后缀（科/室/镇/路/公司…）、系统词前缀（管理/查询/数据…）、
    人名后紧跟英文字母（垃圾OCR）。

【用法】
    python doc01人名标注.py                # 处理 doc_01 并写入
    python doc01人名标注.py --dry-run      # 只预览不写入
    python doc01人名标注.py --table doc_02 # 指定表
    python doc01人名标注.py --all          # 处理全部 doc_XX
================================================================================
"""

import os
import re
import sys
import shutil
import sqlite3
import argparse
import datetime
from collections import Counter

import jieba.posseg as pseg

# ---------------- LAC 引擎（可选，增强人名识别） ----------------
# 百度 LAC 神经网络模型，PER 标签精度远高于 jieba 的 nr。
# 未安装时自动降级为纯规则引擎（T1~T5）。
LAC_AVAILABLE = False
_lac = None
try:
    from LAC import LAC as _LacCls
    _lac = _LacCls(mode='lac')
    LAC_AVAILABLE = True
except Exception as e:
    print(f"[提示] LAC 不可用（{e}），降级为纯规则引擎")

# LAC 误报黑名单（实测 doc_01）
LAC_BLACKLIST = {
    "卫宁", "费别", "素锦芬", "纪叠", "田出", "陶外", "段萧", "方对方",
    "元华", "关津", "阿萨", "衍道", "蓉告", "妞妞", "平七", "T平七",
    "00健", "住院", "HEALTH", "BIU", "TESTDOxy", "kqk", "ket", "sjnk",
    "uuyu", "kkmt", "yut", "uuyut", "yfh", "aexw", "tiuwyu", "eiu",
    "euyu", "keiu", "ypsyb", "ys", "timekey", "yykey", "yskey", "0A",
    "BANK", "TJGL", "YNKH", "YBKH", "YHKH", "SBKH", "UpdatePatient",
    "MergePatient", "DNHAT", "HHAD", "YE", "ean", "YYCJ", "YF", "YS",
    "zhanwanting", "zhaozhifang", "peng", "卡马西平", "阿莫西", "米祥",
    "关健", "卡", "李", "王", "陈木林", "张全", "沙蓉", "陈小配",
    "卢体A", "宁健康", "陈小", "策", "文存", "Mark", "ZenithUS",
    "安微", "素锦芬", "HEALTH",
}

# ---------------- 路径 ----------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "ocr结果", "工作空间.db")

# ---------------- 姓氏 ----------------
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
    "漆雕", "壤驷", "公良", "夹谷", "宰父", "谷梁", "晋楚", "闫法", "汝鄢",
    "钦韩", "段干", "百里", "东郭", "南门", "呼延", "归海", "羊舌", "微生",
    "岳帅", "缑亢", "况后", "有琴", "梁丘", "左丘", "东门", "西门", "商牟",
    "佘佴", "伯赏", "南宫", "墨哈", "谯笪", "年爱", "阳佟", "第五", "言福",
}

# ---------------- 黑名单（子串命中即排除） ----------------
# 来源：doc_01 实测误报 + 医疗/系统领域常见词
BLACKLIST_SUBSTR = {
    # 公司/产品
    "卫宁", "金仕达", "金山", "和仁堂", "贵州百灵",
    # UI/测试/OCR噪声词
    "大师傅", "家床", "时问", "高优", "对方", "沙沙", "纪叠", "高低值",
    "项结果", "左边距", "平均值", "符号选择", "支部书记", "通过门诊",
    "连续查看", "明确诊断", "单区间", "安全控制", "申请日期", "方对方",
    "田出", "陶外",
    # 医疗术语 / 检查 / 麻醉
    "过敏", "麻醉", "查体", "既往史", "病史", "西医", "中医", "体格检查",
    "卡介苗", "舒巴坦", "白蛋白", "白扁豆", "丹参", "牛膝", "荆芥", "泽兰",
    "克雷白", "温开水", "维生素", "脱敏", "巴结", "子宫", "克隆", "谷丙",
    "司琼", "查香", "哈炎", "皮增厚", "静杰", "曾用青", "青霉素", "青香素",
    # 病历/UI/统计词
    "索引", "张数", "周转", "居保", "雷达", "桑基", "帕累", "宋体", "段长度",
    "严重者", "同比增加", "静默", "显隐", "银行卡", "米祥", "关健", "续溪路",
    "安微", "普华永", "余井镇", "涂庄", "王水", "王冰人", "梁入医", "卢体",
    "张全", "沙蓉", "陈小配", "段萧", "平七", "宁健康", "张口", "章第",
    # 垃圾OCR
    "称堂", "预防供建", "住提全要",
}

# ---------------- 机构/地名后缀（token 以这些结尾则排除） ----------------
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
}

# ---------------- 系统词前缀（token 以这些开头则排除） ----------------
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
}

# ---------------- 上下文词（T6 加分证据） ----------------
CONTEXT_WORDS = {
    "医生", "医师", "患者", "病人", "姓名", "签名", "主刀", "主管", "申请",
    "实验", "手术", "住院", "门诊", "报告", "主治", "上级", "检验", "检查",
    "就诊", "病历", "处方", "开单", "床号", "护士", "主任", "院长", "会诊",
}

# ---------------- 标签模式（T1） ----------------
LABEL_PATTERNS = [
    # (正则, 基础分, 标签中文名)
    (re.compile(r"(?:姓名|患者姓名|病人姓名|姓名拼音)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,6})"), 1.00, "姓名"),
    (re.compile(r"患者\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00, "患者"),
    (re.compile(r"(?:姓)?名\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00, "姓名(截断)"),
    (re.compile(r"(?:医师|医生)?签名\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 1.00, "签名"),
    (re.compile(r"(?:主管|主刀|申请|报告|开单|处方|上级|主管医师|主治|接诊)?医生\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95, "医生"),
    (re.compile(r"(?:手术一助|一助)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95, "手术一助"),
    (re.compile(r"(?:实验人|操作人|报告人|检验人|记录人)\s*[:：]\s*([\u4e00-\u9fff*＊]{1,4})"), 0.95, "实验人"),
]

MASKED_RE = re.compile(r"([\u4e00-\u9fff])([*＊]{1,3})")
MASKED_AFTER_OK = set("|/：:，,、 男女岁()（）0123456789０１２３４５６７８９一二三四五六七八九十")

T5_RE = re.compile(r"^([\u4e00-\u9fff]{1,4})(医生|医师|主任|院长|护士长?|老师)$")
PURE_CN_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")


def is_surname_prefix(name: str) -> bool:
    """判断 name 是否以姓氏开头（含复姓）"""
    if not name:
        return False
    if len(name) >= 2 and name[:2] in COMPOUND_SURNAMES:
        return True
    return name[0] in SURNAMES


def has_suffix(token: str) -> bool:
    for s in SUFFIXES:
        if token.endswith(s):
            return True
    return False


def has_prefix(token: str) -> bool:
    for p in PREFIXES:
        if token.startswith(p):
            return True
    return False


def blacklisted(token: str) -> bool:
    return any(b in token for b in BLACKLIST_SUBSTR)


_cur_rid = None
roster_counter = Counter()
token_counts = Counter()


def score_text(text: str, token_counts_in: Counter, rid: int = None) -> float:
    """返回 (置信度, 命中名称)"""
    global _cur_rid, token_counts, roster_counter
    token_counts = token_counts_in
    _cur_rid = rid
    if not text:
        return 0.0, None
    s = text.strip()

    # ---------- T0 英文人名（LAC 特有） ----------
    if LAC_AVAILABLE:
        for nm in lac_person_names(s):
            if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{3,}", nm):
                return 0.70, nm

    # ---------- T1 标签上下文 ----------
    for pat, base, label in LABEL_PATTERNS:
        m = pat.search(s)
        if m:
            val = m.group(1).strip()
            if val:
                if re.fullmatch(r"[\u4e00-\u9fff*＊]{1,6}", val):
                    return base, val
                return 0.5, val  # 姓名字段但值为拼音/账号等
    # 姓名标签但值非中文（弱证据）
    m = re.search(r"(?:姓名|患者姓名|病人姓名)\s*[:：]\s*(.+)$", s)
    if m and m.group(1).strip():
        return 0.5, m.group(1).strip()

    # ---------- T2 脱敏姓名（姓+星号） ----------
    for m in MASKED_RE.finditer(s):
        ch = m.group(1)
        if ch in SURNAMES:
            after = s[m.end():]
            if not after or after[0] in MASKED_AFTER_OK:
                return 0.95, m.group(0)

    # ---------- T5 姓+称呼 ----------
    m = T5_RE.fullmatch(s)
    if m:
        prefix = m.group(1)
        if is_surname_prefix(prefix):
            return 0.75, m.group(0)

    # ---------- T3 / T4 纯中文整词 ----------
    if PURE_CN_RE.fullmatch(s):
        if blacklisted(s) or has_suffix(s) or has_prefix(s):
            return 0.0, None
        if is_surname_prefix(s):
            if s in jieba_nr_full:
                return 0.85, s
            # 词典词（非nr）→ 大概率是普通词/UI词，跳过
            if is_known_word(s):
                # LAC 引擎支持则给低分（模型判定），否则跳过
                if LAC_AVAILABLE and lac_person_names(s):
                    return 0.72, s
                return 0.0, None
            # 未知组合（词典外）→ 人名候选
            if len(s) >= 3:
                # 3~4字：仅在同图名单或跨记录重复时才给分（避免 UI 噪声）
                if roster_counter.get(_cur_rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                    return 0.80, s
                return 0.0, None
            # 2字：姓氏开头 + 词典外组合
            score = 0.72
            if roster_counter.get(_cur_rid, 0) >= 3 or token_counts.get(s, 0) >= 3:
                score = 0.80
            return score, s
        return 0.0, None

    # ---------- T6 长文本中的人名片段 ----------
    best, best_name = 0.0, None
    # 先用 LAC（若可用）识别长文本中的 PER
    if LAC_AVAILABLE:
        for nm in lac_person_names(s):
            sc = 0.72 if s in jieba_nr_full else 0.70
            if any(cw in s for cw in CONTEXT_WORDS):
                sc += 0.10
            if token_counts.get(nm, 0) >= 3:
                sc += 0.05
            sc = min(sc, 0.85)
            if sc > best:
                best, best_name = sc, nm
        return best, best_name
    for w in cached_cut(s):
        if w.flag not in ("nr", "nrfg"):
            continue
        tok = w.word
        if len(tok) < 2:
            continue
        if blacklisted(tok) or has_suffix(tok) or has_prefix(tok):
            continue
        if not is_surname_prefix(tok):
            continue
        # 人名后紧跟英文字母 → 垃圾OCR（如 张全A)、沙蓉A1）
        idx = s.find(tok)
        if idx >= 0:
            nxt = s[idx + len(tok): idx + len(tok) + 1]
            if nxt and nxt.isascii() and nxt.isalpha():
                continue
        score = 0.65
        if any(cw in s for cw in CONTEXT_WORDS):
            score += 0.10
        if token_counts.get(tok, 0) >= 3:
            score += 0.05
        score = min(score, 0.85)
        if score > best:
            best, best_name = score, tok
    return best, best_name


# 缓存：text -> jieba 切词结果（doc_01 大量重复文本，避免重复分词）
_cut_cache = {}


def cached_cut(text: str):
    if text not in _cut_cache:
        _cut_cache[text] = list(pseg.cut(text))
    return _cut_cache[text]


# jieba 整词命中集合：text 本身被切为单个 nr 词
jieba_nr_full = set()


def is_candidate_name(tok: str) -> bool:
    """纯中文2~4字 + 姓氏开头 + 非黑名单/后缀/前缀"""
    if not PURE_CN_RE.fullmatch(tok):
        return False
    if blacklisted(tok) or has_suffix(tok) or has_prefix(tok):
        return False
    return is_surname_prefix(tok)


def is_known_word(tok: str) -> bool:
    """jieba 将整词切为单个词典词（非人名）"""
    toks = cached_cut(tok)
    return len(toks) == 1 and toks[0].word == tok


def lac_person_names(text: str):
    """LAC 引擎：返回过滤后的人名列表（无则空表）"""
    if not LAC_AVAILABLE or not text:
        return []
    key = text
    if key in _lac_cache:
        return _lac_cache[key]
    try:
        words, tags = _lac.run(text)
    except Exception:
        return []
    names = []
    for w, tg in zip(words, tags):
        if tg != "PER":
            continue
        if re.search(r"[A-Za-z]", w):
            continue
        if len(w) < 2:
            continue
        if any(b in w for b in LAC_BLACKLIST):
            continue
        if w in BLACKLIST_SUBSTR:
            continue
        names.append(w)
    _lac_cache[key] = names
    return names


_lac_cache = {}


def preprocess(texts, result_ids=None):
    """第一遍：分词组词，收集整词nr命中 + token全局计数 + 同图名单统计"""
    token_counter = Counter()
    roster_counter = Counter()  # result_id -> 候选姓名字数
    for i, t in enumerate(texts):
        if not t:
            continue
        tokens = cached_cut(t)
        if len(tokens) == 1 and tokens[0].flag in ("nr", "nrfg"):
            jieba_nr_full.add(t.strip())
        for w in tokens:
            if w.flag in ("nr", "nrfg") and len(w.word) >= 2:
                token_counter[w.word] += 1
        # 同图名单：纯中文姓氏词候选（用于名单照片判定）
        if result_ids is not None:
            for w in tokens:
                if is_candidate_name(w.word):
                    roster_counter[result_ids[i]] += 1
    return token_counter, roster_counter


def main():
    ap = argparse.ArgumentParser(description="doc_XX 人名标注工具")
    ap.add_argument("--table", default="doc_01", help="表名（默认 doc_01）")
    ap.add_argument("--all", action="store_true", help="处理全部 doc_XX 表")
    ap.add_argument("--dry-run", action="store_true", help="只预览不写入")
    args = ap.parse_args()

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA busy_timeout=30000")
    cur = conn.cursor()

    tables = [f"doc_{i:02d}" for i in range(1, 18)]
    if not args.all:
        tables = [args.table]

    for tb in tables:
        try:
            cur.execute(f"SELECT COUNT(*) FROM {tb}")
        except sqlite3.OperationalError:
            print(f"[跳过] 表 {tb} 不存在")
            continue
        rows = cur.execute(f"SELECT id, text, result_id FROM {tb}").fetchall()
        print(f"\n===== 表 {tb}：{len(rows)} 行 =====")

        global jieba_nr_full, roster_counter
        jieba_nr_full = set()
        _cut_cache.clear()
        token_counts, roster_counter = preprocess([r[1] for r in rows], [r[2] for r in rows])

        updates = []  # (score, id)
        for rid, text, result_id in rows:
            sc, _ = score_text(text, token_counts, rid=result_id)
            if sc > 0:
                updates.append((sc, rid))

        # 统计
        dist = Counter(round(sc, 2) for sc, _ in updates)
        print(f"命中 {len(updates)} 行 / {len(rows)} 行")
        print("分值分布:", dict(sorted(dist.items(), reverse=True)))

        if args.dry_run:
            # 打印样本
            shown = 0
            for sc, rid in sorted(updates, key=lambda x: -x[0]):
                txt = dict((r[0], r[1]) for r in rows)[rid]
                print(f"  {sc:.2f}\t{rid}\t{txt[:60]}")
                shown += 1
                if shown >= 40:
                    break
            continue

        # 正式写入
        if updates:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            bak = f"{DB_PATH}.bak_personname_{ts}"
            dst = sqlite3.connect(bak)
            conn.backup(dst)
            dst.close()
            print(f"[备份] {bak}")

            cur.executemany("UPDATE {tb} SET person_name_confidence=? WHERE id=?".format(tb=tb), [(sc, rid) for sc, rid in updates])
            conn.commit()
            print(f"[写入] {tb} 已更新 {len(updates)} 行")
        else:
            print("[写入] 无命中，跳过")

    conn.close()


if __name__ == "__main__":
    main()
