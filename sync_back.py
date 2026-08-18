import sqlite3

ws_db = sqlite3.connect('./ocr结果/工作空间.db')
ocr_db = sqlite3.connect('./ocr结果/ocr_results.db')

# 从工作空间.db获取doc_17的人名标注结果
rows = ws_db.execute('''
    SELECT result_id, seq, person_name_confidence
    FROM doc_17
    WHERE person_name_confidence > 0
''').fetchall()

print(f'需要同步 {len(rows)} 条人名标注结果')

# 更新ocr_results.db
updated = 0
for result_id, seq, confidence in rows:
    ocr_db.execute('''
        UPDATE ocr_texts 
        SET person_name_confidence = ?
        WHERE result_id = ? AND seq = ?
    ''', (confidence, result_id, seq))
    updated += 1

ocr_db.commit()
ws_db.close()
ocr_db.close()
print(f'同步完成: 更新 {updated} 条记录')
