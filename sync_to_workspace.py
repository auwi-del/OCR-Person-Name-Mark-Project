import sqlite3

ocr_db = sqlite3.connect('./ocr结果/ocr_results.db')
ws_db = sqlite3.connect('./ocr结果/工作空间.db')

# 获取ocr_results.db中02文档30页后的所有OCR文本
rows = ocr_db.execute('''
    SELECT ores.id as result_id, ot.seq, ot.text, ot.confidence
    FROM ocr_texts ot
    JOIN ocr_results ores ON ot.result_id = ores.id
    JOIN doc_images di ON ores.image_id = di.id
    WHERE di.doc_id = 17 AND di.seq_in_doc >= 30
    ORDER BY ores.image_id, ot.seq
''').fetchall()

print(f'需要同步 {len(rows)} 条OCR文本到工作空间.db')

# 获取工作空间.db中已有的最大id
max_id = ws_db.execute('SELECT MAX(id) FROM doc_17').fetchone()[0] or 0
print(f'工作空间.db中doc_17最大id: {max_id}')

# 获取已有的result_id
existing_result_ids = set([r[0] for r in ws_db.execute('SELECT result_id FROM doc_17').fetchall()])

# 按result_id分组
from collections import defaultdict
grouped = defaultdict(list)
for result_id, seq, text, confidence in rows:
    grouped[result_id].append((seq, text, confidence))

# 插入新数据
inserted = 0
current_id = max_id + 1
for result_id, texts in grouped.items():
    if result_id in existing_result_ids:
        continue
    
    for seq, text, confidence in texts:
        ws_db.execute('''
            INSERT INTO doc_17 (id, seq, result_id, text, person_name_confidence)
            VALUES (?, ?, ?, ?, 0)
        ''', (current_id, seq, result_id, text))
        current_id += 1
        inserted += 1

ws_db.commit()
ocr_db.close()
ws_db.close()
print(f'同步完成: 插入 {inserted} 条记录')
