

def get_item1688_by_ids(db, ids: List[int]) -> List[Dict]:
    """根据ID列表获取1688商品完整数据（含source_json等所有字段）。用于发布前拉取完整数据。"""
    if not ids:
        return []
    # 去重并过滤无效ID
    valid_ids = []
    for i in ids:
        try:
            valid_ids.append(int(i))
        except (TypeError, ValueError):
            pass
    if not valid_ids:
        return []
    
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in valid_ids)
            sql = f"""SELECT id, offer_id, vendor_id, vendor_name, keyword, search_url, 
                    collector_username, user_id, title, price, location, category_id, 
                    top_category_id, main_image_url, image_urls_json, video_urls_json, 
                    sku_map_json, product_attributes_json, detail_desc, target_my_shop_id, 
                    my_item_id, publish_status, source_json, sync_version, is_shared, 
                    created_at, updated_at 
                    FROM item1688 
                    WHERE id IN ({placeholders}) AND is_deleted = 0"""
            db._execute_sql(cursor, sql, tuple(valid_ids))
            rows = cursor.fetchall()
            columns = [desc[0] for desc in cursor.description]
            results = []
            for row in rows:
                item = dict(zip(columns, row))
                item["_is_1688"] = True  # 标记为1688数据
                results.append(item)
            return results
        except Exception as e:
            logger.error(f"get_item1688_by_ids 失败: {e}")
            _invalidate_main_conn_on_error(db, e)
            return []


def get_collected_items_by_ids(db, ids: List[int]) -> List[Dict]:
    """根据ID列表获取闲鱼采集商品完整数据（含source_json等所有字段）。用于发布前拉取完整数据。"""
    if not ids:
        return []
    # 去重并过滤无效ID
    valid_ids = []
    for i in ids:
        try:
            valid_ids.append(int(i))
        except (TypeError, ValueError):
            pass
    if not valid_ids:
        return []
    
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in valid_ids)
            sql = f"""SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, 
                    title, desc, price, max_price, original_price, original_max_price,
                    sold, cover_img, images, video, city, category, item_addr_dto,
                    item_properties, item_sku_list, raw_idle_item_sku_for_publish,
                    product_properties, product_attributes, detail_desc, keyword_category,
                    ai_rewritten, relay_chat, collector_username, user_id, 
                    sync_version, source_json, created_at, updated_at, is_deleted
                    FROM collected_items 
                    WHERE id IN ({placeholders})"""
            db._execute_sql(cursor, sql, tuple(valid_ids))
            rows = cursor.fetchall()
            columns = [desc[0] for desc in cursor.description]
            results = []
            for row in rows:
                item = dict(zip(columns, row))
                item["_is_1688"] = False  # 标记为非1688数据
                results.append(item)
            return results
        except Exception as e:
            logger.error(f"get_collected_items_by_ids 失败: {e}")
            _invalidate_main_conn_on_error(db, e)
            return []
