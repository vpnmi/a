wb_subject_catalog.json: id, parent_id, name_ru/name_zh, parent_name_ru/parent_name_zh（机翻后）
parent_index.json: roots + children_by_parent_id（父子 id 索引，名称仍以 catalog 为准）
subject_id_zh_auto.json: id -> 中文（机翻）
subject_id_name_ru.json: id -> 俄文
可与项目 wb/subject_id_zh.json 合并（手工表优先覆盖同 id）。
