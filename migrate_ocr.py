import sqlite3

temp_db = sqlite3.connect('./temp_reocr/ocr结果/ocr_results.db')
main_db = sqlite3.connect('./ocr结果/ocr_results.db')

# 建立rel_path到main_image_id的映射
main_image_map = {}
for row in main_db.execute('SELECT id, rel_path FROM doc_images WHERE doc_id=17 AND seq_in_doc >= 30').fetchall():
    main_image_map[row[1]] = row[0]

# 从临时数据库获取OCR结果
temp_results = temp_db.execute('SELECT id, rel_path, nboxes, elapsed_ms FROM ocr_results').fetchall()

inserted = 0
for temp_result_id, rel_path, nboxes, elapsed_ms in temp_results:
    if rel_path not in main_image_map:
        continue
    
    main_img_id = main_image_map[rel_path]
    img_path = 'C:\\Users\\Linyi\\Desktop\\OCR工程\\word图片\\' + rel_path
    
    # 插入新的ocr_results
    main_db.execute('''
        INSERT INTO ocr_results (image_id, source, rel_path, file, path, success, nboxes, elapsed_ms, processed_at) 
        VALUES (?, 'word图片', ?, ?, ?, 1, ?, ?, datetime('now','localtime'))
    ''', (main_img_id, rel_path, rel_path, img_path, nboxes, elapsed_ms))
    new_result_id = main_db.execute('SELECT last_insert_rowid()').fetchone()[0]
    
    # 获取并插入ocr_texts
    texts = temp_db.execute('''
        SELECT seq, text, confidence, x1, y1, x2, y2, x3, y3, x4, y4
        FROM ocr_texts WHERE result_id=? ORDER BY seq
    ''', (temp_result_id,)).fetchall()
    
    for t in texts:
        main_db.execute('''
            INSERT INTO ocr_texts (result_id, seq, text, confidence, 
                                   x1, y1, x2, y2, x3, y3, x4, y4, person_name_confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        ''', (new_result_id, t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7], t[8], t[9], t[10]))
        inserted += 1

main_db.commit()
temp_db.close()
main_db.close()
print(f'迁移完成: 插入 {inserted} 条OCR文本记录')
