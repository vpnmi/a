#!/usr/bin/env python3
"""
商品采集标签页：单商品 / 关键字 / 整店采集到数据库。
由主 UI 调用 build_collect_tab(main_window) 得到 QWidget，主窗口需提供 _log, _get_web_cookie_then, _need_cookie, cookie_str, cookie_dict, _extract_item_id。
"""

import json
import os
import sys
import random
import time
import asyncio
import re
import threading

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QMessageBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QComboBox, QCheckBox, QFrame, QGridLayout, QDialog, QListWidget, QListWidgetItem,
    QScrollArea, QSizePolicy, QButtonGroup, QMenu,
)
from PyQt6.QtGui import QTextCursor, QColor, QFontMetrics
from PyQt6.QtCore import QTimer, QObject, pyqtSignal, Qt, QEvent, QThread, QUrl, pyqtSlot

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebChannel import QWebChannel
except ImportError:
    QWebEngineView = None
    QWebChannel = None


class _EdgePublishBridge(QObject):
    """边采边发：工作线程 emit request_run，主线程 slot 执行一轮发布并设置 _edge_publish_done。rewrite_done 用于 AI 改写完成后在主线程执行发布。"""
    request_run = pyqtSignal()
    rewrite_done = pyqtSignal(object)  # rewritten_list


try:
    from ui_tab_collected_mgmt_pkg.common import get_pending_allowed_collector_usernames
except ImportError:
    get_pending_allowed_collector_usernames = None  # 未装商品管理页时仅超管可见全部

SERVER_BUSY_HINT = "服务器繁忙，请稍后再试，或退出重新登录后再试。"


def _collect_insert_user_id():
    """写入 collected_items.user_id：与商品管理「按软件登录账号隔离」一致；未登录返回 None。"""
    try:
        from ui_tab_settings import _get_current_user_id
        return _get_current_user_id()
    except Exception:
        return None


def _rec_collected_user_id(rec: dict):
    """批次/内存条目的 user_id：显式给出且非空则用记录值，否则用当前登录用户。"""
    if isinstance(rec, dict) and "user_id" in rec and rec.get("user_id") is not None:
        return rec.get("user_id")
    return _collect_insert_user_id()

# 分类树（与官网 goofish 发布闲置分类完全一致，从官网 HTML 复刻）
COLLECT_CATEGORY_TREE = [
    ("手机/数码/电脑", [
        ("手机", ["苹果手机", "三星手机", "华为手机", "小米手机", "一加", "荣耀手机", "OPPO手机", "vivo手机", "realme", "iQOO"]),
        ("电脑", ["笔记本电脑", "平板电脑", "游戏本", "轻薄本", "台式机", "二合一笔记本", "一体机", "闺蜜机"]),
        ("影音数码", ["蓝牙耳机", "有线耳机", "音响", "收音机", "录音笔", "麦克风", "随身听", "cd机"]),
        ("智能设备", ["智能手表", "智能音箱", "智能手环", "VR/AR设备", "无人机", "智能机器人", "电子词典", "翻译机", "点读笔", "电纸书", "学习机"]),
        ("摄影摄像", ["拍立得", "单反相机", "ccd", "数码相机", "微单相机", "胶卷相机", "镜头"]),
        ("电脑配件", ["键盘", "鼠标", "显示器", "CPU", "主板", "显卡", "硬盘", "内存", "机箱", "电源", "散热器", "U盘", "摄像头"]),
        ("数码配件", ["手机壳", "充电宝", "移动硬盘", "贴膜", "充电器", "数据线", "存储卡", "胶片胶卷", "相纸"]),
        ("办公设备", ["打印机", "投影仪", "传真机", "碎纸机", "保险柜", "标签机", "商用封口机", "打印纸", "墨盒", "硒鼓"]),
        ("网络设备", ["路由器", "宽带", "随身wifi", "交换机", "nas", "光纤跳线", "网卡"]),
    ]),
    ("服饰/箱包/运动", [
        ("女装", ["连衣裙", "半身裙", "女士T恤", "女士衬衫", "婚纱", "旗袍", "女士西装", "女士风衣", "女裤", "女士外套", "女士毛衣", "女士卫衣"]),
        ("女鞋", ["女士拖鞋", "女士老爹鞋", "高跟鞋", "女士凉鞋", "女士皮鞋", "女士休闲鞋", "女靴", "女士运动鞋"]),
        ("男装", ["男士卫衣", "男士T恤", "男士衬衫", "男士夹克", "男士西装", "男士棉衣", "男士裤装", "男士Polo衫", "男士休闲裤", "男士针织衫"]),
        ("男鞋", ["男士皮鞋", "男士休闲鞋", "男士运动鞋", "男士拖鞋", "男士雨鞋", "男靴"]),
        ("内衣", ["家居服", "睡衣", "船袜", "连裤袜", "吊带背心", "塑身衣"]),
        ("箱包手表", ["托特包", "旅行箱", "钱包", "双肩包", "斜挎包", "机械手表", "石英手表", "电子手表", "户外手表", "儿童手表"]),
        ("首饰配饰", ["太阳镜", "帽子", "胸针", "围巾", "手套", "项链", "项坠", "手镯", "手链", "戒指", "耳环", "耳钉", "腰带"]),
        ("运动服饰", ["羽毛球鞋", "足球鞋", "篮球鞋", "跑步鞋", "休闲鞋", "泳衣", "运动T恤", "运动短裤", "运动背心", "篮球服", "足球服", "棒球服", "瑜伽服"]),
        ("户外装备", ["天幕帐篷", "露营桌椅", "钓竿", "钓箱", "防晒衣", "冲锋衣", "水滴轮", "睡袋", "滑雪装备", "望远镜", "户外休闲鞋", "登山鞋"]),
        ("运动器械", ["羽毛球拍", "麻将机", "台球杆", "哑铃", "跑步机", "动感单车", "瑜伽垫", "椭圆机", "网球拍", "篮球", "筋膜枪", "滑板"]),
    ]),
    ("技能/卡券/潮玩", [
        ("家政服务", ["搬家", "家电维修", "家电清洗", "家政保洁", "保姆", "月嫂"]),
        ("跑腿代办", ["同城服务", "拼单助力", "代驾", "代排队"]),
        ("定制设计", ["修图", "ppt制作", "头像约稿", "平面设计", "文案撰写", "动画设计", "视频剪辑", "硬装设计", "海报设计", "服装设计", "建模"]),
        ("上门回收", ["黄金回收", "手机回收", "电脑回收", "废品回收", "家具回收", "旧衣回收"]),
        ("技能培训", ["ppt教学", "office教学", "绘画教学", "烹饪教学", "设计教学", "声乐指导", "书法教学", "养生指导", "形象管理", "健身指导"]),
        ("餐饮美食", ["麦当劳", "奶茶券", "咖啡券", "肯德基", "必胜客", "火锅券", "外卖券"]),
        ("会员账号", ["视频会员", "网盘会员", "音乐会员", "音频会员", "读书会员", "话费充值"]),
        ("便民服务", ["代金卡", "京东卡", "话费充值", "健身卡", "游泳卡", "加油卡", "美容卡", "电影票", "网约车券", "演出门票", "景点门票"]),
        ("手办模玩", ["手办", "盲盒", "高达模型", "BJD娃娃", "棉花娃娃", "棋牌桌游", "吧唧", "明星小卡", "车模", "人偶公仔", "扭蛋食玩", "痛包"]),
        ("四坑", ["Cosplay", "汉服", "Lolita", "JK"]),
    ]),
    ("母婴/美妆/个护", [
        ("婴儿用品", ["纸尿裤", "宝宝湿巾", "拉拉裤", "浴盆", "牙胶", "暖奶器", "奶瓶", "宝宝餐具", "面巾纸", "辅食机"]),
        ("孕妇用品", ["吸奶器", "妈咪包", "孕妇装", "孕妇裙", "储奶袋", "孕妇枕", "防溢乳垫", "月子服", "收腹带", "妊娠纹霜", "待产包"]),
        ("童装童鞋", ["校服", "儿童汉服", "儿童防晒衣", "儿童礼服", "儿童演出服", "儿童公主裙", "儿童防蚊裤", "儿童T恤", "儿童运动鞋", "儿童学步鞋", "儿童凉鞋", "儿童皮鞋"]),
        ("童车童床", ["婴儿车", "遛娃神器", "安全座椅", "宝宝餐椅", "腰凳", "儿童平衡车", "儿童自行车", "儿童滑板车", "学步车", "扭扭车", "定型枕", "婴儿床垫", "床围栏"]),
        ("玩具", ["积木", "毛绒玩具", "爬爬垫", "遥控车", "娃娃机", "奥特曼玩具", "电动玩具", "拼图", "陀螺", "滑梯", "立体书"]),
        ("彩妆", ["口红", "粉底液", "高光", "眼影", "腮红", "遮瑕", "粉饼", "气垫", "散粉", "卸妆油", "假睫毛", "唇釉", "化妆刷"]),
        ("香水", ["香水小样", "男士香水", "女士香水", "中性香水", "小众香水", "香水礼盒"]),
        ("护肤", ["面膜", "牙膏", "身体乳", "面霜", "水乳", "精华", "化妆水", "洗面奶", "眼霜", "卸妆", "防晒", "唇膏"]),
        ("美容美体", ["假发", "剃须刀", "吹风机", "卷发棒", "穿戴甲", "甲油胶", "体重秤", "直发梳", "电动牙刷", "体脂称", "洗漱包"]),
    ]),
    ("家具/家电/家装", [
        ("住宅家具", ["床", "沙发", "茶几", "衣柜", "椅子", "餐桌", "茶桌", "书桌", "电脑桌", "鞋柜", "折叠床", "床头柜", "电竞椅", "餐边柜"]),
        ("办公家具", ["货架", "摆摊车", "餐车", "小推车", "老板椅", "文件柜", "会议桌", "铁皮柜", "美容床", "办公椅", "办公桌", "收银台", "超市货架", "美甲桌", "课桌"]),
        ("生活电器", ["空气净化器", "吸尘器", "扫地机器人", "电风扇", "空调扇", "加湿器", "除湿机", "挂烫机", "吊扇"]),
        ("厨房电器", ["微波炉", "空气炸锅", "烤箱", "制冰机", "电饭煲", "电磁炉", "破壁机", "面包机", "和面机", "养生壶", "净水器", "饮水机", "电饼铛", "榨汁机", "高压锅"]),
        ("大家电", ["洗衣机", "冰箱", "电视", "空调", "热水器", "冷柜", "燃气灶", "油烟机", "消毒柜", "洗碗机", "烘干机", "煤气灶", "中央空调"]),
        ("厨房卫浴", ["马桶", "浴室柜", "浴霸", "洗手盆", "智能马桶盖", "水龙头", "花洒", "淋浴房", "角阀", "水槽", "地漏", "洗菜池"]),
        ("家装主材", ["灯", "台灯", "地板", "瓷砖", "吊灯", "吸顶灯", "灯具", "水管", "水泥", "油漆", "壁纸", "踢脚线", "墙纸", "砖", "板材", "玻璃"]),
        ("收纳整理", ["柜子", "置物架", "收纳箱", "衣架", "晾衣架", "储物柜", "化妆包", "帆布包", "鞋盒", "落地衣架", "桌面收纳", "皂盒", "纸巾盒", "防尘罩"]),
        ("厨具餐具", ["锅", "油壶", "锅铲", "不锈钢桶", "刀", "一次性餐盒", "保温杯", "咖啡机", "茶具", "量勺", "饭勺", "家用封口机"]),
        ("床上用品", ["蚊帐", "床垫", "凉席", "四件套", "被子", "枕头", "羽绒被", "夏凉被", "床帘", "蚕丝被"]),
        ("家居饰品", ["摆件", "油画", "蜡烛烛台", "钟表", "照片墙", "木雕", "壁饰", "冰箱贴", "相框", "香薰"]),
        ("居家布艺", ["窗帘", "地毯地垫", "缝纫机", "桌布", "十字绣", "沙发垫", "门帘"]),
        ("日用清洁", ["抽纸", "雨伞", "垃圾袋", "灭蚊灯", "洗脸巾", "洗衣液", "拖把", "洗洁精", "洁厕剂", "抹布"]),
    ]),
    ("文玩/珠宝/礼品", [
        ("钱币邮票", ["银元", "古钱币", "纪念币", "纪念钞", "铜元", "邮票"]),
        ("陶瓷紫砂", ["紫砂", "陶器", "陶罐", "瓷片", "茶壶", "茶宠", "茶杯", "景德镇", "仿古瓷", "回流瓷", "青花瓷"]),
        ("书画篆刻", ["印章", "书法", "版画", "国画", "素描", "墨盒墨匣", "墨锭", "宣纸", "毛笔", "毛边纸", "水彩"]),
        ("黄金珠宝", ["天然珍珠", "和田玉", "黄金制品", "钻石", "金条", "玛瑙", "翡翠", "蜜蜡", "绿松石"]),
        ("手工艺品", ["葫芦", "手串", "猴头", "菩提", "凤眼", "紫檀", "景泰蓝", "金刚", "佛珠手链", "佛手", "刺绣", "道家工艺品", "脸谱"]),
        ("礼品节庆", ["灯笼", "抓周道具", "钩织", "气球", "中国结", "拉花", "剪纸", "喷彩喷雪", "礼花礼炮", "请柬"]),
    ]),
    ("食品/宠物/花卉", [
        ("粮油米面", ["方便面", "挂面", "自热米饭", "酱油", "料酒", "杂粮", "食用油", "大米", "蚝油", "南北干货"]),
        ("酒类", ["啤酒", "白酒", "葡萄酒", "老酒", "果酒", "洋酒"]),
        ("休闲食品", ["饼干蛋糕", "面包", "卤味", "瓜子", "夏威夷果", "糖", "鸡胸肉", "牛肉干", "辣条", "巧克力"]),
        ("饮料冲调", ["牛奶", "咖啡", "功能饮料", "碳酸饮料", "豆奶豆浆", "麦片", "奶粉", "椰子水"]),
        ("生鲜水果", ["蛋", "海鲜", "榴莲", "荔枝", "杨梅", "樱桃", "玉米", "虾"]),
        ("茶", ["普洱茶", "花草茶", "乌龙茶", "绿茶", "白茶", "红茶"]),
        ("萌宠宠物", ["猫", "狗", "龟", "鹦鹉", "鸟", "龙猫", "仓鼠", "兔子", "鸽子"]),
        ("宠物用品", ["鱼缸", "宠物粘毛器", "猫粮狗粮", "猫窝狗窝", "猫爬架", "猫抓板", "猫砂", "猫砂盆", "猫笼狗笼", "仓鼠笼子", "鸟笼", "鱼缸灯"]),
        ("鲜花绿植", ["绿植", "鲜花", "多肉", "花盆", "花架", "永生花", "盆景"]),
    ]),
    ("图书/游戏/音像", [
        ("图书期刊", ["绘本", "小说", "漫画", "教材", "教辅", "报纸", "考公资料", "英语四六级", "课外读物"]),
        ("文化用品", ["卡册", "显微镜", "笔", "书法用品", "手账", "墨水瓶", "胶带", "计算器", "笔袋"]),
        ("游戏机", ["switch", "PS5", "PS4", "Xbox", "3DS", "switcholed", "xbox手柄", "ps4 pro", "psv", "psp", "steamdeck"]),
        ("游戏交易", ["账号", "租号", "代练", "自抽号", "首充号", "道具", "皮肤", "游戏充值", "点券", "装备"]),
        ("音像内容", ["专辑", "唱片", "动画片", "cd", "综艺", "短剧", "电影", "电视剧", "纪录片"]),
    ]),
    ("汽车/电动车/租房", [
        ("汽车整车", ["新能源", "福克斯", "宝马", "五菱", "奔驰", "捷达", "特斯拉", "大众", "比亚迪"]),
        ("摩托车", ["踏板摩托", "越野摩托车", "复古摩托车", "拉力摩托车", "三轮摩托车", "摩托车头盔", "摩托车尾箱"]),
        ("电动车", ["电动自行车", "电动车轮胎", "电动车电池", "头盔", "雨披", "电动三轮车", "电动平衡车"]),
        ("自行车", ["公路自行车", "山地自行车", "折叠自行车", "自行车头盔", "自行车锁", "自行车架", "骑行服", "骑行头盔", "码表"]),
        ("汽车内饰", ["汽车坐垫", "抱枕", "脚垫", "头枕", "后备箱收纳", "汽车摆件", "地胶", "腰靠", "车挂", "遮阳帘"]),
        ("车载电器", ["车载冰箱", "车载充气泵", "汽车音响", "汽车喇叭", "行车记录仪", "车载电台", "车载逆变器", "车载空调"]),
        ("汽车配件", ["洗车水枪", "轮毂", "汽车轮胎", "雨刮器", "车顶架", "空压机", "尾灯"]),
        ("租房/房产", ["住房出租", "二手房源", "新房", "转租", "合租", "整租", "车位", "办公", "仓库", "商铺"]),
    ]),
    ("五金/设备/农牧", [
        ("电子元器件", ["芯片", "监控", "电机", "变频器", "控制器", "电机马达"]),
        ("电子电工", ["插座", "排插", "开关", "电线", "电缆", "连接器", "电容器", "接线板", "转换器", "防盗报警", "布线箱", "断路器"]),
        ("五金工具", ["电钻", "五金工具箱", "扳手", "螺丝刀", "卡尺", "气钉枪", "钻头", "车刀", "铣刀", "螺丝"]),
        ("大型设备", ["叉车", "压缩机", "铲车", "集装箱", "发电机", "车床", "机床", "冷库", "吊车", "液压机"]),
        ("机电设备", ["PLC", "水泵", "气泵", "电热管", "冲击钻", "电焊机", "切割机", "雕刻机"]),
        ("农用物资", ["蔬菜种子", "水果种子", "农药", "杀虫剂", "除草剂", "肥料", "生长调节剂"]),
        ("材料面料", ["橡塑材料", "纺织面料", "胶粘", "泡沫", "离心机", "液压油"]),
        ("农机农具", ["拖拉机", "收割机", "农用车", "农用无人机", "旋耕机", "打药机", "割草机", "播种机", "农膜篷布"]),
    ]),
]


class _KeywordDblClickFilter(QObject):
    """事件过滤器：仅双击关键字按钮时填入关键字采集，单击无反应。"""
    def __init__(self, parent_btn, mw, kw):
        super().__init__(parent_btn)
        self.mw, self.kw = mw, kw

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.MouseButtonDblClick:
            if getattr(self.mw, "collect_keyword_input", None):
                self.mw.collect_keyword_input.setText(self.kw)
            return True
        return super().eventFilter(obj, ev)


class _CategoryButtonDblClickFilter(QObject):
    """事件过滤器：用于左侧一级类目按钮。按钮文字形如「图书/游戏/音像」，双击某一段时将该段填入关键字采集。"""
    # 按钮内容区左侧偏移（与样式 padding 一致，便于命中文字区域）
    _TEXT_LEFT = 10

    def __init__(self, parent_btn, mw):
        super().__init__(parent_btn)
        self.mw = mw

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Type.MouseButtonDblClick:
            return super().eventFilter(obj, ev)
        btn = self.parent()
        if not btn or not isinstance(btn, QPushButton):
            return super().eventFilter(obj, ev)
        text = btn.text().strip()
        if "/" not in text:
            # 无斜杠则整段视为一个关键字
            seg = text
        else:
            parts = [p.strip() for p in text.split("/") if p.strip()]
            if not parts:
                return super().eventFilter(obj, ev)
            fm = QFontMetrics(btn.font())
            slash_w = fm.horizontalAdvance("/")
            # 从 _TEXT_LEFT 起按顺序算每段文字的 x 范围
            x = self._TEXT_LEFT
            segments = []
            for i, part in enumerate(parts):
                w = fm.horizontalAdvance(part)
                segments.append((x, x + w, part))
                x += w
                if i < len(parts) - 1:
                    x += slash_w
            click_x = ev.position().x() if hasattr(ev, "position") else ev.pos().x()
            seg = None
            for start, end, part in segments:
                if start <= click_x < end:
                    seg = part
                    break
            if seg is None:
                # 落在缝隙或外侧，取最近的一段
                for start, end, part in segments:
                    if click_x < end:
                        seg = part
                        break
                if seg is None:
                    seg = parts[-1]
        if getattr(self.mw, "collect_keyword_input", None) and seg:
            self.mw.collect_keyword_input.setText(seg)
        return True


class _RegionLoadedNotifier(QObject):
    """用于从子线程安全地通知主线程显示区域对话框及下级区域列表。"""
    region_loaded = pyqtSignal(dict)
    region_children_loaded = pyqtSignal(str, list, int, int)  # parent_na, divisionArea list, level_from, division_id(用于忽略过期响应)


def _db(main_window):
    """当前用户对应的 DB（多用户数据隔离）。"""
    if getattr(main_window, "get_current_db", None):
        return main_window.get_current_db()
    from db import db_manager
    return db_manager


class _CollectTaskApplyReceiver(QObject):
    """主线程对象：接收子线程的 result_ready，在主线程中填表并结束线程。"""
    def __init__(self, main_window, thread, parent=None):
        super().__init__(parent or main_window)
        self._main_window = main_window
        self._thread = thread

    def on_result(self, tasks: list):
        _apply_tasks_to_table(self._main_window, tasks)
        self._thread.quit()
        setattr(self._main_window, "_collect_task_refresh_thread", None)


class _CollectTaskQueryWorker(QObject):
    """在子线程中用独立连接查 collect_task_queue，结果通过 result_ready 传回主线程。仅支持远程 MySQL（子线程内新建连接）。"""
    result_ready = pyqtSignal(list)

    def __init__(self, main_window):
        super().__init__()
        self._main_window = main_window

    def run(self):
        from loguru import logger
        try:
            db = _db(self._main_window)
            import pymysql
            conn = pymysql.connect(**db.mysql_config)
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, status, sort_order, created_at, filter_condition
                    FROM collect_task_queue ORDER BY sort_order ASC, id ASC
                """)
                rows = cur.fetchall()
                result = []
                for r in rows:
                    d = {"id": r[0], "keyword": r[1], "max_pages": r[2], "pause_sec": r[3], "status": r[6], "sort_order": r[7], "created_at": r[8]}
                    d["pause_sec_max"] = r[4] if len(r) > 4 and r[4] is not None else d.get("pause_sec")
                    d["pause_every_items"] = r[5] if len(r) > 5 and r[5] is not None else 30
                    d["filter_condition"] = r[9] if len(r) > 9 and r[9] else ""
                    result.append(d)
                self.result_ready.emit(result)
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"采集任务队列查询失败: {e}")
            self.result_ready.emit([])


def _apply_tasks_to_table(main_window, tasks: list):
    """主线程：将任务列表填入采集任务表格，填表期间关闭重绘以减少卡顿。边采边发任务多一列「发布状态」。"""
    table = getattr(main_window, "collect_task_table", None)
    if not table:
        return
    status_text = {"pending": "正在排队", "running": "正在执行", "done": "采集完成", "failed": "失败"}
    red = QColor(200, 0, 0)
    table.setUpdatesEnabled(False)
    try:
        table.setRowCount(len(tasks))
        for row, t in enumerate(tasks):
            table.setItem(row, 0, QTableWidgetItem(str(t.get("id", ""))))
            table.setItem(row, 1, QTableWidgetItem(t.get("keyword", "")))
            table.setItem(row, 2, QTableWidgetItem((t.get("collector_username") or "").strip() or ""))
            table.setItem(row, 3, QTableWidgetItem(str(t.get("max_pages", 1))))
            p_min, p_max = t.get("pause_sec", 20), t.get("pause_sec_max", t.get("pause_sec", 20))
            every = t.get("pause_every_items", 30)
            pause_display = f"每{every}条 {p_min}-{p_max}秒" if p_max and p_max != p_min else f"每{every}条 {p_min}秒"
            table.setItem(row, 4, QTableWidgetItem(pause_display))
            status = t.get("status", "")
            display = status_text.get(status, status or "正在排队")
            status_item = QTableWidgetItem(display)
            if display in ("采集完成", "正在排队"):
                status_item.setForeground(red)
            table.setItem(row, 5, status_item)
            # 发布状态：仅边采边发任务显示，采集完成=已完成，采集中=采集中，其余=-
            edge = t.get("edge_publish", 0)
            if edge:
                if status == "done":
                    pub_status = "已完成"
                elif status == "running":
                    pub_status = "采集中"
                else:
                    pub_status = "-"
            else:
                pub_status = "-"
            table.setItem(row, 6, QTableWidgetItem(pub_status))
            table.setItem(row, 7, QTableWidgetItem(str(t.get("created_at", ""))[:19]))
            table.setItem(row, 8, QTableWidgetItem(t.get("filter_condition", "") or ""))
        # 不再调用 resizeColumnsToContents()，与商品管理一致，避免任务多时全表扫描列宽导致卡顿
    finally:
        table.setUpdatesEnabled(True)


def _parse_pause_range(text: str) -> tuple:
    """解析「采集1页暂停」输入：'30-60' -> (30, 60)，'20' -> (20, 20)。返回 (min_sec, max_sec)，无效时 (20, 20)。"""
    raw = (text or "").strip()
    if not raw:
        return 20, 20
    if "-" in raw:
        parts = raw.split("-", 1)
        try:
            a = max(0, min(600, int(parts[0].strip())))
            b = max(0, min(600, int(parts[1].strip())))
            return (min(a, b), max(a, b))
        except (TypeError, ValueError):
            return 20, 20
    try:
        s = max(0, min(600, int(raw)))
        return s, s
    except (TypeError, ValueError):
        return 20, 20


def _is_server_busy_error(err: str) -> bool:
    """判断是否为服务器挤爆/限流类错误（RGV587_ERROR 等）"""
    if not err:
        return False
    s = str(err)
    return "RGV587" in s or "被挤爆" in s


def _apply_current_im_tab_cookie(main_window):
    """采集前将主窗口 cookie 切为当前选中 IM 标签的 cookie 与 uid，保证「当前在什么标签就用什么 cookie 采集」。"""
    users = getattr(main_window, "_im_users", None) or []
    if not users:
        return
    idx = getattr(main_window, "_current_im_index", None)
    if idx is None or idx < 0 or idx >= len(users):
        idx = 0
    u = users[idx]
    cookie_dict = u.get("cookie_dict") or {}
    if isinstance(cookie_dict, dict) and cookie_dict:
        main_window.cookie_dict = dict(cookie_dict)
        main_window.cookie_str = "; ".join(f"{k}={v}" for k, v in main_window.cookie_dict.items())
    elif getattr(main_window, "cookie_dict", None):
        main_window.cookie_str = "; ".join(f"{k}={v}" for k, v in main_window.cookie_dict.items())


def _collect_log(main_window, msg: str):
    """写入商品采集页日志，并保持滚动条在最新一行（最下面）"""
    if getattr(main_window, "collect_result", None):
        te = main_window.collect_result
        te.append(msg)
        c = te.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        te.setTextCursor(c)
        te.ensureCursorVisible()
    main_window._log(msg)


def _collect_batch_dir():
    """采集批次本地 JSON 所在目录（与 .browser_data 一致）。打包 exe 时用 exe 同目录，否则用脚本目录，避免写入 _MEIPASS 导致丢失或权限问题。"""
    if getattr(sys, "frozen", False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, ".browser_data")


def _start_collect_batch(keyword: str, task_id=None) -> str:
    """开始一个采集批次：创建本地 JSON 文件并写入空列表。返回 batch_path。"""
    d = _collect_batch_dir()
    os.makedirs(d, exist_ok=True)
    safe_kw = re.sub(r"[^\w\-]", "_", (keyword or "")[:40])
    if task_id is not None:
        batch_id = f"task_{task_id}_{safe_kw}_{int(time.time() * 1000)}"
    else:
        batch_id = f"{int(time.time() * 1000)}_{safe_kw}"
    batch_path = os.path.join(d, f"collect_batch_{batch_id}.json")
    with open(batch_path, "w", encoding="utf-8") as f:
        json.dump([], f, ensure_ascii=False)
    return batch_path


def _append_to_collect_batch(batch_path: str, item: dict) -> None:
    """将一条采集记录追加到批次 JSON 文件（先读后写回）。"""
    try:
        with open(batch_path, "r", encoding="utf-8") as f:
            lst = json.load(f)
        if not isinstance(lst, list):
            lst = []
        lst.append(item)
        with open(batch_path, "w", encoding="utf-8") as f:
            json.dump(lst, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _sync_collect_batch_to_db(db, batch_path: str, main_window, sig, max_retries: int = 3) -> tuple:
    """将批次 JSON 同步到数据库：逐条 insert 并重试，成功后再做远程同步并删除本地 JSON。返回 (成功条数, 是否全部成功)。"""
    if not os.path.isfile(batch_path):
        return (0, True)
    try:
        with open(batch_path, "r", encoding="utf-8") as f:
            items = json.load(f)
    except Exception as e:
        if sig:
            sig.emit(f"[采集同步] 读取本地批次失败: {e}")
        return (0, False)
    if not isinstance(items, list) or not items:
        try:
            os.remove(batch_path)
        except Exception:
            pass
        return (0, True)
    collector_username = _get_current_collector_username(main_window) if main_window else ""
    saved_row_ids = []
    for i, rec in enumerate(items):
        if not isinstance(rec, dict):
            continue
        for attempt in range(max_retries):
            try:
                row_id = db.insert_collected_item(
                    source_shop_id=rec.get("source_shop_id", ""),
                    source_item_id=rec.get("source_item_id", ""),
                    my_shop_id=rec.get("my_shop_id", ""),
                    title=rec.get("title", "")[:256],
                    source_json=rec.get("source_json") or "{}",
                    mine_json=rec.get("mine_json") or "{}",
                    user_id=_rec_collected_user_id(rec),
                    keyword_category=rec.get("keyword_category") or "",
                    collector_username=collector_username,
                )
                saved_row_ids.append(row_id)
                break
            except Exception as e:
                if attempt == max_retries - 1:
                    if sig:
                        sig.emit(f"[采集同步] 入库失败(已重试{max_retries}次): {e}")
                    return (len(saved_row_ids), False)
    try:
        if saved_row_ids:
            n = db.sync_collected_rows_to_remote(saved_row_ids)
            if n and sig:
                sig.emit(f"[采集同步] 本任务 {n} 条已同步到远程数据库")
            rows = db.get_collected_items_by_ids(saved_row_ids)
            source_item_ids = [str(r.get("source_item_id") or "").strip() for r in rows if r.get("source_item_id")]
            unb = str(main_window.cookie_dict.get("unb") or "").strip()
            cookie_id = None
            if unb:
                all_cookies = db.get_all_cookies()
                for cid, val in (all_cookies or {}).items():
                    if val and unb in str(val):
                        cookie_id = str(cid)
                        break
            if cookie_id and source_item_ids:
                ni = db.sync_item_info_batch_to_remote(cookie_id, source_item_ids)
                if ni and sig:
                    sig.emit(f"[采集同步] 本任务 {ni} 条商品详情已同步到远程数据库")
        os.remove(batch_path)
    except Exception as e:
        if sig:
            sig.emit(f"[采集同步] 同步到远程或删除本地批次失败: {e}")
        return (len(saved_row_ids), False)
    return (len(saved_row_ids), True)


def _flush_collect_batch_to_db(db, items: list, main_window, sig, max_retries: int = 3) -> tuple:
    """将内存中的一批采集记录直接写入数据库（不经过 JSON 文件）。逻辑与 _sync_collect_batch_to_db 的插入与远程同步一致。返回 (本批入库的 row id 列表, 是否全部成功)。"""
    if not items:
        return ([], True)
    collector_username = _get_current_collector_username(main_window) if main_window else ""
    saved_row_ids = []
    for i, rec in enumerate(items):
        if not isinstance(rec, dict):
            continue
        for attempt in range(max_retries):
            try:
                row_id = db.insert_collected_item(
                    source_shop_id=rec.get("source_shop_id", ""),
                    source_item_id=rec.get("source_item_id", ""),
                    my_shop_id=rec.get("my_shop_id", ""),
                    title=rec.get("title", "")[:256],
                    source_json=rec.get("source_json") or "{}",
                    mine_json=rec.get("mine_json") or "{}",
                    user_id=_rec_collected_user_id(rec),
                    keyword_category=rec.get("keyword_category") or "",
                    collector_username=collector_username,
                )
                saved_row_ids.append(row_id)
                break
            except Exception as e:
                if attempt == max_retries - 1:
                    if sig:
                        sig.emit(f"[采集同步] 入库失败(已重试{max_retries}次): {e}")
                    return (saved_row_ids, False)
    try:
        if saved_row_ids:
            n = db.sync_collected_rows_to_remote(saved_row_ids)
            if n and sig:
                sig.emit(f"[采集同步] 本批 {n} 条已同步到远程数据库")
            rows = db.get_collected_items_by_ids(saved_row_ids)
            source_item_ids = [str(r.get("source_item_id") or "").strip() for r in rows if r.get("source_item_id")]
            unb = str(main_window.cookie_dict.get("unb") or "").strip()
            cookie_id = None
            if unb:
                all_cookies = db.get_all_cookies()
                for cid, val in (all_cookies or {}).items():
                    if val and unb in str(val):
                        cookie_id = str(cid)
                        break
            if cookie_id and source_item_ids:
                ni = db.sync_item_info_batch_to_remote(cookie_id, source_item_ids)
                if ni and sig:
                    sig.emit(f"[采集同步] 本批 {ni} 条商品详情已同步到远程数据库")
    except Exception as e:
        if sig:
            sig.emit(f"[采集同步] 同步到远程失败: {e}")
        return (saved_row_ids, False)
    return (saved_row_ids, True)


def _get_collect_filter_params(main_window):
    """从条件筛选 UI 读取参数，返回 dict：sort_field, sort_value, search_filter, extra_filter_value。供 do_fetch_search_results 使用。"""
    sort_field = ""
    sort_value = ""
    idx = getattr(main_window, "collect_filter_sort", None)
    if idx is not None and isinstance(idx, QComboBox):
        i = idx.currentIndex()
        if i == 1:
            sort_field, sort_value = "modify", "desc"   # 最近活跃
        elif i == 2:
            sort_field, sort_value = "distance", "asc"  # 离我最近
        elif i == 3:
            sort_field, sort_value = "credit", "desc"   # 信用排序
        elif i == 4:
            sort_field, sort_value = "newPrice", "desc" # 新降价
        elif i == 5:
            sort_field, sort_value = "price", "asc"     # 价格从低到高
        elif i == 6:
            sort_field, sort_value = "price", "desc"    # 价格从高到低
    parts = []
    # 新发布：不限/最新 不传；1/3/7/14天内 传 publishDays
    pub = getattr(main_window, "collect_filter_publish", None)
    if pub is not None and isinstance(pub, QComboBox) and pub.currentIndex() >= 2:
        days = ["", "", "1", "3", "7", "14"][pub.currentIndex()]
        if days:
            parts.append("publishDays:%s;" % days)
    # 价格区间
    pmin = getattr(main_window, "collect_filter_price_min", None)
    pmax = getattr(main_window, "collect_filter_price_max", None)
    try:
        min_v = int((pmin.text() or "").strip()) if pmin else None
        max_v = int((pmax.text() or "").strip()) if pmax else None
        if min_v is not None and max_v is not None and min_v <= max_v:
            parts.append("priceRange:%s,%s;" % (min_v, max_v))
        elif min_v is not None:
            parts.append("priceRange:%s,;" % min_v)
        elif max_v is not None:
            parts.append("priceRange:,%s;" % max_v)
    except (TypeError, ValueError):
        pass
    # 勾选 quickFilter
    quick = []
    if getattr(main_window, "collect_filter_personal", None) and main_window.collect_filter_personal.isChecked():
        quick.append("filterPersonal")
    if getattr(main_window, "collect_filter_appraise", None) and main_window.collect_filter_appraise.isChecked():
        quick.append("filterAppraise")
    if getattr(main_window, "collect_filter_insurance", None) and main_window.collect_filter_insurance.isChecked():
        quick.append("gameAccountInsurance")
    if getattr(main_window, "collect_filter_baoyou", None) and main_window.collect_filter_baoyou.isChecked():
        quick.append("filterFreePostage")
    if getattr(main_window, "collect_filter_yxp", None) and main_window.collect_filter_yxp.isChecked():
        quick.append("filterHighLevelYxpSeller")
    if getattr(main_window, "collect_filter_new", None) and main_window.collect_filter_new.isChecked():
        quick.append("filterNew")
    if getattr(main_window, "collect_filter_resell", None) and main_window.collect_filter_resell.isChecked():
        quick.append("filterOneKeyResell")
    if quick:
        parts.append("quickFilter:%s;" % ",".join(quick))
    search_filter = "".join(parts)
    # 区域 extraFilterValue：优先用弹窗选择结果，否则用输入框
    division_list = getattr(main_window, "collect_region_division_list", None)
    extra_division = getattr(main_window, "collect_region_extra_division", None)
    if division_list is not None and isinstance(division_list, list) and len(division_list) > 0:
        extra = json.dumps({"divisionList": division_list, "excludeMultiPlacesSellers": "0", "extraDivision": (extra_division or "")}, ensure_ascii=False)
    elif extra_division and str(extra_division).strip():
        extra = json.dumps({"divisionList": [], "excludeMultiPlacesSellers": "0", "extraDivision": str(extra_division).strip()}, ensure_ascii=False)
    else:
        region = (getattr(main_window, "collect_filter_region", None) and main_window.collect_filter_region.text() or "").strip()
        if region:
            extra = json.dumps({"divisionList": [], "excludeMultiPlacesSellers": "0", "extraDivision": region}, ensure_ascii=False)
        else:
            extra = "{}"
    return {"sort_field": sort_field, "sort_value": sort_value, "search_filter": search_filter, "extra_filter_value": extra}


def _get_collect_filter_summary(main_window) -> str:
    """从条件筛选 UI 生成简短摘要，用于任务列表显示。如：综合|不限||全国 或 价格从低到高|7天内|10-100|江苏-南京|包邮 全新。"""
    sort_names = ["综合", "最近活跃", "离我最近", "信用排序", "新降价", "价格从低到高", "价格从高到低"]
    pub_names = ["不限", "最新", "1天内", "3天内", "7天内", "14天内"]
    sort_idx = getattr(main_window, "collect_filter_sort", None)
    try:
        sort_str = sort_names[sort_idx.currentIndex()] if sort_idx and isinstance(sort_idx, QComboBox) else "综合"
    except (IndexError, TypeError):
        sort_str = "综合"
    pub_idx = getattr(main_window, "collect_filter_publish", None)
    pub_str = pub_names[pub_idx.currentIndex()] if pub_idx and isinstance(pub_idx, QComboBox) else "不限"
    pmin = getattr(main_window, "collect_filter_price_min", None)
    pmax = getattr(main_window, "collect_filter_price_max", None)
    try:
        min_v = (pmin.text() or "").strip() if pmin else ""
        max_v = (pmax.text() or "").strip() if pmax else ""
        price_str = (min_v + "-" + max_v) if (min_v or max_v) else ""
    except Exception:
        price_str = ""
    lbl = getattr(main_window, "collect_region_display_label", None)
    if lbl and lbl.text():
        raw = (lbl.text() or "").replace("当前:", "").replace("当前：", "").strip()
        region_str = raw if raw else "全国"
    else:
        region_str = "全国"
    quick = []
    if getattr(main_window, "collect_filter_personal", None) and main_window.collect_filter_personal.isChecked():
        quick.append("个人闲置")
    if getattr(main_window, "collect_filter_baoyou", None) and main_window.collect_filter_baoyou.isChecked():
        quick.append("包邮")
    if getattr(main_window, "collect_filter_new", None) and main_window.collect_filter_new.isChecked():
        quick.append("全新")
    if getattr(main_window, "collect_filter_appraise", None) and main_window.collect_filter_appraise.isChecked():
        quick.append("验货宝")
    if getattr(main_window, "collect_filter_insurance", None) and main_window.collect_filter_insurance.isChecked():
        quick.append("验号担保")
    if getattr(main_window, "collect_filter_yxp", None) and main_window.collect_filter_yxp.isChecked():
        quick.append("超赞鱼小铺")
    if getattr(main_window, "collect_filter_resell", None) and main_window.collect_filter_resell.isChecked():
        quick.append("转卖")
    quick_str = " ".join(quick) if quick else ""
    parts = [sort_str, pub_str, price_str, region_str]
    if quick_str:
        parts.append(quick_str)
    return "|".join(parts)


def _build_source_json_from_detail(result: dict) -> tuple:
    """从 fetch_item_detail 返回构建 source_json 字符串和 source_shop_id。返回 (source_shop_id, source_json_str)。"""
    data = result.get("data") or {}
    raw = result.get("raw") or {}
    api_data = raw.get("data") or {}
    item_do = api_data.get("itemDO") or {}
    track = item_do.get("trackParams") or {}
    source_shop_id = str(track.get("sellerId") or "")
    if not source_shop_id and api_data.get("sellerDO"):
        seller = api_data.get("sellerDO") or {}
        source_shop_id = str(seller.get("sellerId") or seller.get("userId") or "")
    addr = data.get("itemAddrDTO") or {}
    location = data.get("itemAddrResolvedKeyword") or (addr.get("poiName") or addr.get("city") or addr.get("area") or "")
    if isinstance(location, dict):
        location = location.get("poiName") or location.get("city") or ""
    payload = {
        "seller_id": source_shop_id,
        "seller_nick": data.get("sellerNick") or "",
        "title": (data.get("title") or data.get("subject") or item_do.get("title") or "").strip()[:200],
        "desc": data.get("desc") or "",
        "main_pic": data.get("mainPic") or "",
        "image_urls": data.get("imageUrls") or [],
        "price": data.get("price"),
        "max_price": data.get("maxPrice"),
        "location": location,
        "category_id": data.get("categoryId"),
        "category_name": data.get("categoryName") or "",
        "publish_time": item_do.get("GMT_CREATE_DATE_KEY") or "",
        "gmt_create": item_do.get("gmtCreate"),
        "is_online": (item_do.get("itemStatusStr") or "").strip() == "在线",
        "sold_cnt": data.get("soldCnt"),
        "want_cnt": data.get("wantCnt"),
        "browse_cnt": data.get("browseCnt"),
        "collect_cnt": data.get("collectCnt"),
        "quantity": data.get("quantity"),
        "item_addr_dto": data.get("itemAddrDTO"),
        "item_cat_dto": data.get("itemCatDTO"),
        "sku_list": data.get("skuList"),
        "raw_idle_item_sku_for_publish": data.get("rawIdleItemSkuForPublish"),
        "publish_item_properties": data.get("publishItemProperties"),
        "publish_item_sku_list": data.get("publishItemSkuList"),
        "url": data.get("url") or "",
        "item_label_ext_list": data.get("itemLabelExtList"),
        "item_post_fee_dto": data.get("itemPostFeeDTO"),
    }
    return source_shop_id, json.dumps(payload, ensure_ascii=False)


def _do_collect_single(main_window):
    """单商品采集到数据库"""
    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        item_arg = main_window.collect_single_input.text().strip()
        item_id = main_window._extract_item_id(item_arg)
        if not item_id:
            QMessageBox.warning(main_window, "提示", "请输入有效的商品 ID 或 URL")
            return
        _collect_log(main_window, f"[单商品采集] 开始 item_id={item_id}")
        try:
            from fetch_item_detail import fetch_item_detail_with_fallback
            db = _db(main_window)
            result = fetch_item_detail_with_fallback(
                item_id, main_window.cookie_str, main_window=main_window,
                log_fn=lambda m: _collect_log(main_window, m)
            )
            if not result.get("success"):
                err = result.get("error", "未知")
                _collect_log(main_window, f"[单商品采集] 失败: {err}")
                if _is_server_busy_error(err):
                    QMessageBox.warning(main_window, "提示", SERVER_BUSY_HINT)
                return
            data = result.get("data", {})
            source_shop_id, source_json_str = _build_source_json_from_detail(result)
            my_shop_id = str(main_window.cookie_dict.get("unb") or "")
            title = (data.get("title") or "")[:256]
            mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
            mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
            uid = _collect_insert_user_id()
            row_id = db.insert_collected_item(
                source_shop_id=source_shop_id, source_item_id=item_id, my_shop_id=my_shop_id,
                title=title, source_json=source_json_str, mine_json=mine_json_str, user_id=uid,
                collector_username=_get_current_collector_username(main_window),
            )
            _collect_log(main_window, f"[单商品采集] 已入库 id={row_id} 标题={title[:40]}...")
            QMessageBox.information(main_window, "成功", f"已采集到数据库，记录 id={row_id}")
        except Exception as e:
            _collect_log(main_window, f"[单商品采集] 异常: {type(e).__name__}: {e}")
            QMessageBox.warning(main_window, "错误", str(e))
    main_window._get_web_cookie_then(after)


def _run_one_keyword_collect(keyword, max_pages, pause_min_sec, pause_max_sec, pause_every_items, main_window, sig, fin, keyword_category=None, emit_fin=True, task_id=None, edge_publish_callback=None):
    """执行单次关键字采集。按设定条数采集到内存，每满 N 条在暂停时直接提交数据库（不经过 JSON）；边采边发时在暂停空隙发布。返回 (total_items, total_saved)。"""
    from xianyu_browser_helpers import do_fetch_search_results
    from fetch_item_detail import fetch_item_detail
    db = _db(main_window)
    if not sig or not fin:
        return (0, 0)
    kw_display = keyword_category if keyword_category is not None else keyword
    skip_ids = db.get_all_collected_item_ids_to_skip()
    sig.emit(f"[关键字采集] 关键字={keyword} 开始采集 {max_pages} 页，已加载 {len(skip_ids)} 条历史ID（已采集/本店商品将跳过）")
    my_shop_id = str(main_window.cookie_dict.get("unb") or "")
    mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
    mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
    uid = _collect_insert_user_id()
    total_items = 0
    total_skipped = 0
    total_saved = 0
    detail_count = 0
    current_batch = []  # 内存批次，每满 pause_every_items 条在暂停时直接提交数据库
    cookie_str = main_window.cookie_str
    filter_params = _get_collect_filter_params(main_window) if getattr(main_window, "collect_filter_sort", None) else {}
    for page in range(1, max_pages + 1):
        sig.emit(f"[关键字采集] 关键字={keyword} 第 {page}/{max_pages} 页")
        search_result = asyncio.run(do_fetch_search_results(
            keyword, page, cookie_str,
            sort_field=filter_params.get("sort_field", ""),
            sort_value=filter_params.get("sort_value", ""),
            search_filter=filter_params.get("search_filter", ""),
            extra_filter_value=filter_params.get("extra_filter_value", "{}"),
        ))
        if not search_result.get("success"):
            err = search_result.get("error", "未知")
            sig.emit(f"[关键字采集] 关键字={keyword} 第{page}页搜索失败: {err}")
            if _is_server_busy_error(err):
                sig.emit(f"[关键字采集] 关键字={keyword} 检测到服务器繁忙，已终止采集")
                if current_batch:
                    saved_row_ids, _ = _flush_collect_batch_to_db(db, current_batch, main_window, sig)
                    total_saved += len(saved_row_ids)
                if emit_fin:
                    fin.emit({"ok": False, "error": SERVER_BUSY_HINT})
                return (total_items, total_saved)
            continue
        items = search_result.get("items") or []
        if not items:
            sig.emit(f"[关键字采集] 关键字={keyword} 第{page}页无结果")
            continue
        total_items += len(items)
        for i, it in enumerate(items):
            item_id = str(it.get("itemId") or "")
            if not item_id:
                continue
            if item_id in skip_ids:
                total_skipped += 1
                sig.emit(f"[关键字采集] 关键字={keyword} 第{page}页 ({i+1}/{len(items)}) 跳过 item_id={item_id}（已采集或本店商品）")
                continue
            detail_count += 1
            sig.emit(f"[关键字采集] 关键字={keyword} 第{page}页 ({i+1}/{len(items)}) 获取详情 item_id={item_id}")
            try:
                result = asyncio.run(fetch_item_detail(item_id, cookie_str))
                if not result.get("success"):
                    err = result.get("error", "未知")
                    sig.emit(f"  详情接口失败 item_id={item_id}: {err}")
                    if _is_server_busy_error(err):
                        sig.emit(f"[关键字采集] 关键字={keyword} 检测到服务器繁忙，已终止采集")
                        if current_batch:
                            saved_row_ids, _ = _flush_collect_batch_to_db(db, current_batch, main_window, sig)
                            total_saved += len(saved_row_ids)
                        if emit_fin:
                            fin.emit({"ok": False, "error": SERVER_BUSY_HINT})
                        return (total_items, total_saved)
                    continue
                data = result.get("data", {})
                source_shop_id, source_json_str = _build_source_json_from_detail(result)
                title = (data.get("title") or it.get("title") or "")[:256]
                item_rec = {
                    "source_shop_id": source_shop_id,
                    "source_item_id": item_id,
                    "my_shop_id": my_shop_id,
                    "title": title,
                    "source_json": source_json_str,
                    "mine_json": mine_json_str,
                    "user_id": uid,
                    "keyword_category": kw_display or "",
                }
                current_batch.append(item_rec)
                skip_ids.add(item_id)
            except Exception as e:
                sig.emit(f"  采集写入失败 item_id={item_id}: {type(e).__name__}: {e}")
            # 每满 N 条：直接提交本批到数据库，再利用暂停时间（边采边发则发布一轮）
            if pause_every_items > 0 and pause_max_sec > 0 and len(current_batch) >= pause_every_items:
                saved_row_ids, _ = _flush_collect_batch_to_db(db, current_batch, main_window, sig)
                total_saved += len(saved_row_ids)
                current_batch = []
                pause_sec = random.randint(pause_min_sec, pause_max_sec)
                if edge_publish_callback:
                    setattr(main_window, "_edge_publish_ids", saved_row_ids)
                    sig.emit(f"[关键字采集] 关键字={keyword} 已采集 {detail_count} 条，本批 {len(saved_row_ids)} 条已入库，边采边发：发布本批后继续（至少 {pause_sec} 秒）")
                    edge_publish_callback(pause_sec, len(saved_row_ids))
                else:
                    sig.emit(f"[关键字采集] 关键字={keyword} 已采集 {detail_count} 条，本批 {len(saved_row_ids)} 条已入库，暂停 {pause_sec} 秒 防止挤爆")
                    time.sleep(pause_sec)
            time.sleep(0.3)
    # 剩余条数直接提交数据库
    if current_batch:
        saved_row_ids, sync_ok = _flush_collect_batch_to_db(db, current_batch, main_window, sig)
        total_saved += len(saved_row_ids)
        if edge_publish_callback:
            setattr(main_window, "_edge_publish_ids", saved_row_ids)
    else:
        sync_ok = True
    failed = total_items - total_saved - total_skipped
    sig.emit(f"[关键字采集] 关键字={keyword} 完成 共 {total_items} 条，成功入库 {total_saved} 条，跳过 {total_skipped} 条，失败 {failed} 条（详见上方日志）")
    # 边采边发：任务结束时再触发一轮发布，发布本批刚采集的（若有剩余未发的一批）
    if edge_publish_callback:
        sig.emit("[边采边发] 采集完成 即将发布商品…")
        edge_publish_callback(pause_min_sec or 30, len(getattr(main_window, "_edge_publish_ids", None) or []))
    if emit_fin:
        fin.emit({"ok": sync_ok, "total_items": total_items, "total_saved": total_saved})
    return (total_items, total_saved)


def _do_collect_by_keyword(main_window):
    """按关键字立即采集：从界面读取关键字、页数、暂停秒数，后台执行一次。"""
    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        if not main_window._need_cookie():
            return
        keyword = main_window.collect_keyword_input.text().strip()
        if not keyword:
            QMessageBox.warning(main_window, "提示", "请输入搜索关键字")
            return
        try:
            pages_raw = (main_window.collect_keyword_pages_input.text() or "1").strip()
            max_pages = max(1, min(100, int(pages_raw)))
        except (TypeError, ValueError):
            max_pages = 1
        pause_input = getattr(main_window, "collect_keyword_pause_input", None)
        pause_min_sec, pause_max_sec = _parse_pause_range(pause_input.text() if pause_input else "30-40")
        every_input = getattr(main_window, "collect_keyword_pause_every_input", None)
        try:
            pause_every_items = max(0, min(1000, int((every_input.text() or "30").strip()))) if every_input else 30
        except (TypeError, ValueError):
            pause_every_items = 30

        try:
            db = _db(main_window)
            pushed, pulled = db.merge_amap_poi_cache_with_remote()
            if pushed or pulled:
                _collect_log(main_window, f"[POI 合并] 启用采集时已与远程增量合并：推送 {pushed} 条，拉取 {pulled} 条")
        except Exception:
            pass
        try:
            from fetch_item_detail import load_poi_cache_for_collect
            load_poi_cache_for_collect()
        except Exception:
            pass

        def run_in_thread():
            sig = getattr(main_window, "collect_log_msg", None)
            fin = getattr(main_window, "collect_finished", None)
            try:
                _run_one_keyword_collect(keyword, max_pages, pause_min_sec, pause_max_sec, pause_every_items, main_window, sig, fin, keyword_category=keyword)
            except Exception as e:
                sig.emit(f"[关键字采集] 关键字={keyword} 异常: {type(e).__name__}: {e}")
                fin.emit({"ok": False, "error": str(e)})

        pause_desc = f"{pause_min_sec}-{pause_max_sec}秒" if pause_min_sec != pause_max_sec else f"{pause_min_sec}秒"
        _collect_log(main_window, f"[关键字采集] 关键字={keyword} 后台开始 共 {max_pages} 页，每 {pause_every_items} 条暂停 {pause_desc}（随机）")
        threading.Thread(target=run_in_thread, daemon=True).start()

    main_window._get_web_cookie_then(after)


class _ImportKeywordsWorker(QObject):
    """后台线程：批量插入采集任务，避免主线程卡顿。"""
    finished = pyqtSignal(int, str)  # (成功数量, 错误信息，空串表示无错误)

    def __init__(self, db, keywords: list, max_pages: int, pause_min_sec: int, pause_max_sec: int, pause_every_items: int, filter_summary: str, collector_username: str = ""):
        super().__init__()
        self.db = db
        self.keywords = keywords
        self.max_pages = max_pages
        self.pause_min_sec = pause_min_sec
        self.pause_max_sec = pause_max_sec
        self.pause_every_items = pause_every_items
        self.filter_summary = filter_summary or ""
        self.collector_username = (collector_username or "").strip()[:128] or ""

    def do_work(self):
        try:
            added = self.db.insert_collect_tasks_batch(
                self.keywords,
                max_pages=self.max_pages,
                pause_sec=self.pause_min_sec,
                pause_sec_max=self.pause_max_sec,
                pause_every_items=self.pause_every_items,
                filter_condition=self.filter_summary,
                collector_username=self.collector_username,
            )
            self.finished.emit(added, "")
        except Exception as e:
            self.finished.emit(0, str(e))


def _open_import_keywords_dialog(main_window):
    """弹窗输入多个关键字（每行一个或空格分隔），提交后按当前页采集标准批量加入队列（后台执行，不卡界面）。"""
    dlg = QDialog(main_window)
    dlg.setWindowTitle("导入采集")
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("每行一个关键字，空格也视为分隔符（一个关键字=一个队列任务），将按当前页的采集标准（页数、暂停、筛选条件）加入任务队列："))
    te = QTextEdit()
    te.setPlaceholderText("例如：\n手机壳 笔记本电脑 机械键盘\n或每行一个：\n手机壳\n笔记本电脑")
    te.setMinimumHeight(180)
    te.setMaximumHeight(280)
    layout.addWidget(te)
    btn_row = QHBoxLayout()
    btn_row.addStretch()
    btn_ok = QPushButton("提交")
    btn_ok.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 16px; }")
    btn_cancel = QPushButton("取消")
    btn_cancel.setStyleSheet("QPushButton { padding: 6px 16px; }")

    def _on_submit():
        raw = te.toPlainText().strip()
        if not raw:
            QMessageBox.warning(dlg, "提示", "请输入至少一个关键字")
            return
        keywords = [w for w in raw.split() if w]
        if not keywords:
            QMessageBox.warning(dlg, "提示", "请输入至少一个关键字")
            return
        try:
            pages_raw = (main_window.collect_keyword_pages_input.text() or "1").strip()
            max_pages = max(1, min(100, int(pages_raw)))
        except (TypeError, ValueError):
            max_pages = 1
        pause_input = getattr(main_window, "collect_keyword_pause_input", None)
        pause_min_sec, pause_max_sec = _parse_pause_range(pause_input.text() if pause_input else "30-40")
        every_input = getattr(main_window, "collect_keyword_pause_every_input", None)
        try:
            pause_every_items = max(0, min(1000, int((every_input.text() or "30").strip()))) if every_input else 30
        except (TypeError, ValueError):
            pause_every_items = 30
        filter_summary = _get_collect_filter_summary(main_window)
        collector_username = _get_current_collector_username(main_window)
        db = _db(main_window)

        btn_ok.setEnabled(False)
        btn_ok.setText("添加中…")
        thread = QThread(main_window)
        worker = _ImportKeywordsWorker(db, keywords, max_pages, pause_min_sec, pause_max_sec, pause_every_items, filter_summary, collector_username)
        worker.moveToThread(thread)

        def _on_finished(added: int, err: str):
            thread.quit()
            thread.finished.connect(thread.deleteLater)
            worker.deleteLater()
            btn_ok.setEnabled(True)
            btn_ok.setText("提交")
            if err:
                QMessageBox.warning(main_window, "提示", f"加入队列失败：{err}")
                return
            _collect_log(main_window, f"[采集队列] 已批量加入 {added} 个关键字任务（页数={max_pages}，按当前页采集标准）")
            _refresh_collect_task_table_sync(main_window, use_main_connection=True)
            dlg.accept()
            QMessageBox.information(main_window, "提示", "已提交 %d 个关键字到任务队列。" % added)

        thread.started.connect(worker.do_work)
        worker.finished.connect(_on_finished)
        thread.start()

    btn_ok.clicked.connect(_on_submit)
    btn_cancel.clicked.connect(dlg.reject)
    btn_row.addWidget(btn_ok)
    btn_row.addWidget(btn_cancel)
    layout.addLayout(btn_row)
    dlg.exec()


def _get_current_collector_username(main_window):
    """当前采集账号 = 启动软件时登录的账号（auth_local 的 username），不是闲鱼/店铺账号。用于写入 collect_task_queue.collector_username、collected_items.collector_username。"""
    try:
        from auth_local import get_current_username
        return get_current_username()
    except Exception:
        return ""


def _add_keyword_to_queue(main_window):
    """将当前关键字、页数、暂停秒数加入采集任务队列。"""
    keyword = main_window.collect_keyword_input.text().strip()
    if not keyword:
        QMessageBox.warning(main_window, "提示", "请输入搜索关键字")
        return
    try:
        pages_raw = (main_window.collect_keyword_pages_input.text() or "1").strip()
        max_pages = max(1, min(100, int(pages_raw)))
    except (TypeError, ValueError):
        max_pages = 1
    pause_input = getattr(main_window, "collect_keyword_pause_input", None)
    pause_min_sec, pause_max_sec = _parse_pause_range(pause_input.text() if pause_input else "30-40")
    every_input = getattr(main_window, "collect_keyword_pause_every_input", None)
    try:
        pause_every_items = max(0, min(1000, int((every_input.text() or "30").strip()))) if every_input else 30
    except (TypeError, ValueError):
        pause_every_items = 30
    filter_summary = _get_collect_filter_summary(main_window)
    collector_username = _get_current_collector_username(main_window)
    try:
        task_id = _db(main_window).insert_collect_task(keyword, max_pages, pause_min_sec, pause_max_sec, pause_every_items, filter_summary, collector_username=collector_username)
        pause_desc = f"{pause_min_sec}-{pause_max_sec}秒" if pause_min_sec != pause_max_sec else f"{pause_min_sec}秒"
        _collect_log(main_window, f"[采集队列] 已加入任务 id={task_id} 关键字={keyword} 页数={max_pages} 每{pause_every_items}条暂停{pause_desc}")
        _refresh_collect_task_table_sync(main_window, use_main_connection=True)
    except Exception as e:
        QMessageBox.warning(main_window, "提示", f"加入队列失败: {e}")


def _refresh_collect_task_table_sync(main_window, use_main_connection: bool = False):
    """主线程同步刷新队列表。按角色过滤：超管看全部，代理商看自己+名下用户，普通用户只看自己创建的。"""
    table = getattr(main_window, "collect_task_table", None)
    if not table:
        return
    try:
        db = _db(main_window)
        allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
        if use_main_connection:
            tasks = db.get_collect_task_queue_all(allowed_collector_usernames=allowed)
        else:
            tasks = db.get_collect_task_queue_all_ro(allowed_collector_usernames=allowed) if getattr(db, "get_collect_task_queue_all_ro", None) else db.get_collect_task_queue_all(allowed_collector_usernames=allowed)
    except Exception:
        tasks = []
    setattr(main_window, "_collect_task_list_cache", tasks)
    _apply_tasks_to_table(main_window, tasks)


def _refresh_collect_task_table(main_window):
    """切到采集页时调用：用缓存渲染；无缓存时用只读连接查队列表，按角色过滤（谁创建的谁可见）。"""
    table = getattr(main_window, "collect_task_table", None)
    if not table:
        return
    cache = getattr(main_window, "_collect_task_list_cache", None)
    if cache is None:
        try:
            db = _db(main_window)
            allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
            tasks = db.get_collect_task_queue_all_ro(allowed_collector_usernames=allowed) if getattr(db, "get_collect_task_queue_all_ro", None) else db.get_collect_task_queue_all(allowed_collector_usernames=allowed)
        except Exception:
            tasks = []
        setattr(main_window, "_collect_task_list_cache", tasks)
        _apply_tasks_to_table(main_window, tasks)
    else:
        _apply_tasks_to_table(main_window, cache)


def _delete_collect_task(main_window, task_id: int):
    """删除一条采集任务（仅能删自己有权的任务）。"""
    try:
        db = _db(main_window)
        allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
        if db.delete_collect_task(task_id, allowed_collector_usernames=allowed):
            _collect_log(main_window, f"[采集队列] 已删除任务 id={task_id}")
            _refresh_collect_task_table_sync(main_window, use_main_connection=True)
        else:
            QMessageBox.warning(main_window, "提示", "无权限删除该任务或任务不存在。")
    except Exception as e:
        QMessageBox.warning(main_window, "提示", f"删除失败: {e}")


def _on_collect_task_table_context_menu(main_window, pos):
    """采集任务表格右键菜单：删除选中的队列任务。"""
    table = getattr(main_window, "collect_task_table", None)
    if not table:
        return
    row = table.rowAt(pos.y())
    if row < 0:
        return
    item_id = table.item(row, 0)
    if not item_id:
        return
    try:
        task_id = int(item_id.text())
    except ValueError:
        return
    menu = QMenu(table)
    act = menu.addAction("删除该队列任务")
    action = menu.exec(table.viewport().mapToGlobal(pos))
    if action == act:
        _delete_collect_task(main_window, task_id)


def _run_next_queue_task(main_window, edge_callback=None, sig=None, fin=None, refresh=None):
    """取下一条队列任务：先从浏览器取当前最新 Cookie，再在线程中执行该任务；完成后再通过 collect_queue_continue 信号在主线程取下一个。保证每次执行都用最新 Cookie。"""
    if edge_callback is None:
        edge_callback = getattr(main_window, "_collect_queue_edge_callback", None)
    if sig is None:
        sig = getattr(main_window, "collect_log_msg", None)
    if fin is None:
        fin = getattr(main_window, "collect_finished", None)
    if refresh is None:
        refresh = getattr(main_window, "collect_queue_updated", None)
    if not sig or not fin:
        return
    db = _db(main_window)
    allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
    if getattr(main_window, "collect_queue_stop_requested", False):
        sig.emit("[采集队列] 已暂停（用户点击暂停列队）")
        if refresh:
            refresh.emit()
        return
    task = db.get_next_pending_collect_task(allowed_collector_usernames=allowed)
    if not task:
        sig.emit("[采集队列] 队列已空或全部完成")
        if refresh:
            refresh.emit()
        return
    tid = task["id"]
    kw = task["keyword"]
    max_pages = task["max_pages"]
    p_min = task.get("pause_sec", 20)
    p_max = task.get("pause_sec_max", p_min)
    every = task.get("pause_every_items", 30)
    mode_hint = " 边采边发" if edge_callback else ""

    def after_cookie():
        _apply_current_im_tab_cookie(main_window)
        if not main_window._need_cookie():
            sig.emit("[采集队列] 未获取到 Cookie，请先在消息页扫码登录后再执行队列")
            fin.emit({"ok": False, "error": "未获取到 Cookie"})
            return
        setattr(main_window, "_collect_queue_edge_callback", edge_callback)
        sig.emit(f"[采集队列] 开始执行任务 id={tid} keyword={kw} 页数={max_pages} 每{every}条暂停{p_min}-{p_max}秒（随机）{mode_hint}")
        if refresh:
            refresh.emit()
        if edge_callback:
            try:
                db.update_collect_task_set_edge_publish(tid, 1)
            except Exception:
                pass

        def one_task():
            try:
                ti, ts = _run_one_keyword_collect(
                    kw, max_pages, p_min, p_max, every, main_window, sig, fin,
                    keyword_category=kw, emit_fin=False, task_id=tid, edge_publish_callback=edge_callback
                )
                db.update_collect_task_status(tid, "done")
                fin.emit({"ok": True, "total_items": ti, "total_saved": ts})
            except Exception as e:
                sig.emit(f"[采集队列] 任务 id={tid} 异常: {type(e).__name__}: {e}")
                db.update_collect_task_status(tid, "failed")
            if refresh:
                refresh.emit()
            # 必须在主线程执行下一项；子线程里 QTimer.singleShot 不会在主线程执行，故用信号
            main_window.collect_queue_continue.emit()

        threading.Thread(target=one_task, daemon=True).start()

    main_window._get_web_cookie_then(after_cookie)


def _do_run_collect_queue(main_window):
    """按队列顺序执行采集任务：每条任务执行前先取当前最新 Cookie，再执行。"""
    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        if not main_window._need_cookie():
            return
        sig = getattr(main_window, "collect_log_msg", None)
        fin = getattr(main_window, "collect_finished", None)
        refresh = getattr(main_window, "collect_queue_updated", None)
        if not sig or not fin:
            return
        main_window.collect_queue_stop_requested = False
        try:
            db = _db(main_window)
            pushed, pulled = db.merge_amap_poi_cache_with_remote()
            if pushed or pulled:
                _collect_log(main_window, f"[POI 合并] 启用采集时已与远程增量合并：推送 {pushed} 条，拉取 {pulled} 条")
        except Exception as e:
            _collect_log(main_window, f"[POI 合并] 跳过: {e}")
        try:
            from fetch_item_detail import load_poi_cache_for_collect
            load_poi_cache_for_collect()
        except Exception:
            pass
        _collect_log(main_window, "[采集队列] 开始按队列顺序执行（每任务执行前会取当前最新 Cookie）")
        _run_next_queue_task(main_window, edge_callback=None, sig=sig, fin=fin, refresh=refresh)

    main_window._get_web_cookie_then(after)


def _do_run_collect_queue_edge(main_window):
    """边采边发：先弹出二次确认（发布选项 + 选择发布店铺），确认后按队列执行，每 N 条延时空隙执行一轮发布，等待 max(延时, 发布用时)。"""
    try:
        from ui_tab_collected_mgmt import _show_collect_and_publish_confirm_dialog, run_edge_publish_round
    except ImportError:
        QMessageBox.warning(main_window, "边采边发", "依赖本店商品管理模块，请确认已启用。")
        return

    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        result = _show_collect_and_publish_confirm_dialog(main_window)
        if result is None:
            return
        opts, im_index = result
        _do_run_collect_queue(main_window, edge_opts=opts, edge_im_index=im_index)

    main_window._get_web_cookie_then(after)


def _do_run_collect_queue(main_window, edge_opts=None, edge_im_index=None):
    """按队列顺序执行采集任务。edge_opts/edge_im_index 非空时为边采边发：每 N 条延时空隙执行一轮发布，等待 max(延时, 发布用时)。"""
    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        if not main_window._need_cookie():
            return
        sig = getattr(main_window, "collect_log_msg", None)
        fin = getattr(main_window, "collect_finished", None)
        refresh = getattr(main_window, "collect_queue_updated", None)
        if not sig or not fin:
            return

        edge_callback = None
        if edge_opts is not None and edge_im_index is not None:
            bridge = getattr(main_window, "_edge_publish_bridge", None)
            if bridge is None:
                bridge = _EdgePublishBridge()
                main_window._edge_publish_bridge = bridge
                def _on_request_run():
                    req = getattr(main_window, "_edge_publish_request", None)
                    if req is None:
                        return
                    im_idx, opts = req
                    edge_limit = getattr(main_window, "_edge_publish_limit", None)
                    try:
                        from ui_tab_collected_mgmt import run_edge_publish_round
                        run_edge_publish_round(main_window, im_idx, opts, on_done=lambda: setattr(main_window, "_edge_publish_done", True), edge_publish_limit=edge_limit)
                    except Exception as e:
                        _collect_log(main_window, f"[边采边发] 本轮回发异常: {e}")
                        setattr(main_window, "_edge_publish_done", True)
                def _on_rewrite_done(rewritten_list):
                    try:
                        from ui_tab_collected_mgmt import _edge_publish_start_with_rewritten
                        _edge_publish_start_with_rewritten(main_window, rewritten_list)
                    except Exception as e:
                        _collect_log(main_window, f"[边采边发] 改写完成后发布异常: {e}")
                        setattr(main_window, "_edge_publish_done", True)
                bridge.request_run.connect(_on_request_run)
                bridge.rewrite_done.connect(_on_rewrite_done)
            def _edge_publish_callback(pause_sec, publish_limit=None):
                setattr(main_window, "_edge_publish_request", (edge_im_index, edge_opts))
                setattr(main_window, "_edge_publish_limit", publish_limit)
                setattr(main_window, "_edge_publish_done", False)
                start = time.time()
                main_window._edge_publish_bridge.request_run.emit()
                while not getattr(main_window, "_edge_publish_done", True):
                    if time.time() - start > 600:
                        break
                    time.sleep(0.5)
                elapsed = time.time() - start
                if elapsed < pause_sec:
                    time.sleep(pause_sec - elapsed)
            edge_callback = _edge_publish_callback

        main_window.collect_queue_stop_requested = False
        try:
            db = _db(main_window)
            pushed, pulled = db.merge_amap_poi_cache_with_remote()
            if pushed or pulled:
                _collect_log(main_window, f"[POI 合并] 启用采集时已与远程增量合并：推送 {pushed} 条，拉取 {pulled} 条")
        except Exception as e:
            _collect_log(main_window, f"[POI 合并] 跳过: {e}")
        try:
            from fetch_item_detail import load_poi_cache_for_collect
            load_poi_cache_for_collect()
        except Exception:
            pass
        _collect_log(main_window, "[采集队列] 开始按队列顺序执行" + ("（边采边发）" if edge_callback else "") + "（每任务执行前会取当前最新 Cookie）")
        _run_next_queue_task(main_window, edge_callback=edge_callback, sig=sig, fin=fin, refresh=refresh)

    if edge_opts is not None and edge_im_index is not None:
        after()
    else:
        main_window._get_web_cookie_then(after)


def _do_pause_collect_queue(main_window):
    """请求暂停采集队列：当前正在执行的任务会继续跑完，之后不再取下一项。"""
    main_window.collect_queue_stop_requested = True
    _collect_log(main_window, "[采集队列] 已请求暂停，当前任务完成后生效")


def _do_clear_collect_queue(main_window):
    """清空采集任务队列（需确认）。按权限仅清空当前账号可见的任务。"""
    reply = QMessageBox.question(
        main_window,
        "确认清空",
        "确定要清空当前队列中的任务吗？正在执行中的任务也会被清除。（仅清空您有权限的任务）",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if reply != QMessageBox.StandardButton.Yes:
        return
    try:
        db = _db(main_window)
        allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
        n = db.delete_all_collect_tasks(allowed_collector_usernames=allowed)
        setattr(main_window, "_collect_task_list_cache", None)
        _refresh_collect_task_table_sync(main_window, use_main_connection=True)
        _collect_log(main_window, f"[采集队列] 已从数据库清空，共删除 {n} 条任务（重启后不会恢复）")
    except Exception as e:
        QMessageBox.warning(main_window, "提示", f"清空失败: {e}")


def _do_collect_shop_all(main_window):
    """整店采集：根据店铺链接或 user_id 拉取在售商品并逐个采集到数据库（后台线程执行，避免 UI 阻塞）"""
    from xianyu_browser_helpers import do_fetch_shop_item_list

    def after():
        if not main_window._need_cookie():
            return
        _apply_current_im_tab_cookie(main_window)
        raw = main_window.collect_shop_input.text().strip()
        user_id = raw
        if "userId=" in raw or "user_id=" in raw:
            m = re.search(r"userId=(\d+)", raw, re.I) or re.search(r"user_id=(\d+)", raw, re.I)
            if m:
                user_id = m.group(1)
        if not user_id or not str(user_id).isdigit():
            QMessageBox.warning(main_window, "提示", "请输入有效的店铺链接或 user_id（数字）")
            return

        def run_in_thread():
            sig = getattr(main_window, "collect_log_msg", None)
            fin = getattr(main_window, "collect_finished", None)
            if not sig or not fin:
                return
            try:
                from fetch_item_detail import load_poi_cache_for_collect
                load_poi_cache_for_collect()
            except Exception:
                pass
            # 复用关键字采集的「每 N 条暂停」防挤爆参数
            pause_input = getattr(main_window, "collect_keyword_pause_input", None)
            pause_min_sec, pause_max_sec = _parse_pause_range(pause_input.text() if pause_input else "30-40")
            every_input = getattr(main_window, "collect_keyword_pause_every_input", None)
            try:
                pause_every_items = max(0, min(1000, int((every_input.text() or "30").strip()))) if every_input else 30
            except (TypeError, ValueError):
                pause_every_items = 30
            try:
                from fetch_item_detail import fetch_item_detail
                db = _db(main_window)

                def thread_log(msg):
                    sig.emit(msg)

                skip_ids = db.get_all_collected_item_ids_to_skip()
                sig.emit(f"[整店采集] 开始 user_id={user_id}，已加载 {len(skip_ids)} 条历史ID（已采集/本店商品将跳过）")
                if pause_every_items > 0 and pause_max_sec > 0:
                    thread_log(f"[整店采集] 每 {pause_every_items} 条暂停 {pause_min_sec}-{pause_max_sec} 秒（与关键字采集共用设置）")
                batch_path = _start_collect_batch(f"shop_{user_id}", task_id=None)
                cookie_str = main_window.cookie_str
                shop_result = asyncio.run(do_fetch_shop_item_list(user_id, cookie_str, log_callback=thread_log, max_count=0))
                if not shop_result.get("success"):
                    err = shop_result.get("error", "未知")
                    sig.emit(f"[整店采集] 店铺列表失败: {err}")
                    if _is_server_busy_error(err):
                        fin.emit({"ok": False, "error": SERVER_BUSY_HINT})
                    else:
                        fin.emit({"ok": False, "error": err})
                    return
                all_items = shop_result.get("items") or shop_result.get("list") or []
                if not all_items:
                    sig.emit("[整店采集] 店铺在售商品数为 0")
                    try:
                        if os.path.isfile(batch_path):
                            os.remove(batch_path)
                    except Exception:
                        pass
                    fin.emit({"ok": True, "total_items": 0, "total_saved": 0})
                    return
                my_shop_id = str(main_window.cookie_dict.get("unb") or "")
                mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
                mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
                uid = _collect_insert_user_id()
                skipped = 0
                detail_count = 0
                total = len(all_items)
                for i, it in enumerate(all_items):
                    item_id = str(it.get("itemId") or "")
                    if not item_id:
                        continue
                    if item_id in skip_ids:
                        skipped += 1
                        sig.emit(f"[整店采集] ({i+1}/{total}) 跳过 item_id={item_id}（已采集或本店商品）")
                        continue
                    detail_count += 1
                    sig.emit(f"[整店采集] ({i+1}/{total}) item_id={item_id}")
                    try:
                        result = asyncio.run(fetch_item_detail(item_id, cookie_str))
                        if not result.get("success"):
                            err = result.get("error", "未知")
                            sig.emit(f"  详情接口失败 item_id={item_id}: {err}")
                            if _is_server_busy_error(err):
                                sig.emit("[整店采集] 检测到服务器繁忙，已终止采集")
                                fin.emit({"ok": False, "error": SERVER_BUSY_HINT})
                                return
                            continue
                        data = result.get("data", {})
                        source_shop_id, source_json_str = _build_source_json_from_detail(result)
                        if not source_shop_id:
                            source_shop_id = user_id
                        title = (data.get("title") or it.get("title") or "")[:256]
                        item_rec = {
                            "source_shop_id": source_shop_id,
                            "source_item_id": item_id,
                            "my_shop_id": my_shop_id,
                            "title": title,
                            "source_json": source_json_str,
                            "mine_json": mine_json_str,
                            "user_id": uid,
                            "keyword_category": "",
                        }
                        _append_to_collect_batch(batch_path, item_rec)
                        skip_ids.add(item_id)
                    except Exception as e:
                        sig.emit(f"  写入本地批次失败 item_id={item_id}: {type(e).__name__}: {e}")
                    time.sleep(0.3)
                    # 每 N 条暂停防挤爆（复用关键字采集的同一设置）
                    if pause_every_items > 0 and pause_max_sec > 0 and detail_count % pause_every_items == 0:
                        pause_sec = random.randint(pause_min_sec, pause_max_sec)
                        sig.emit(f"[整店采集] 已采集 {detail_count} 条，暂停 {pause_sec} 秒 防止挤爆")
                        time.sleep(pause_sec)
                saved, sync_ok = _sync_collect_batch_to_db(db, batch_path, main_window, sig)
                failed = total - saved - skipped
                sig.emit(f"[整店采集] 完成 共 {total} 条，成功入库 {saved} 条，跳过 {skipped} 条，失败 {failed} 条（详见上方日志）")
                fin.emit({"ok": sync_ok, "total_items": total, "total_saved": saved})
            except Exception as e:
                sig.emit(f"[整店采集] 异常: {type(e).__name__}: {e}")
                fin.emit({"ok": False, "error": str(e)})

        _collect_log(main_window, f"[整店采集] 后台开始 user_id={user_id}")
        threading.Thread(target=run_in_thread, daemon=True).start()

    main_window._get_web_cookie_then(after)


def _show_region_dialog_with_data(main_window, result: dict):
    """主线程：三栏联动 省|市|区，点击一级出现二级、点击二级出现三级；右侧为区域组合。"""
    if not result.get("success"):
        QMessageBox.warning(main_window, "区域", result.get("error", "获取区域列表失败"))
        return
    dlg = QDialog(main_window)
    dlg.setWindowTitle("选择区域")
    dlg.setMinimumSize(650, 380)
    root_division = result.get("divisionArea") or []
    root_extra = result.get("extraArea") or []
    dlg._root_division_area = root_division
    dlg._root_extra_area = root_extra
    dlg._parent_province_na = None
    dlg._parent_city_na = None
    dlg._city_list = []   # 当前中栏市列表（raw）
    dlg._district_list = []  # 当前右栏区列表（raw）

    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("点击一级出现二级、点击二级出现三级；双击某项即选中"))
    h = QHBoxLayout()
    list_province = QListWidget()
    list_city = QListWidget()
    list_district = QListWidget()
    list_extra = QListWidget()
    for item in root_division:
        na = item.get("na") or ""
        wi = QListWidgetItem(na)
        wi.setData(Qt.ItemDataRole.UserRole, item)
        list_province.addItem(wi)
    for item in root_extra:
        na = item.get("na") or ""
        list_extra.addItem(na)
    list_province.setMinimumWidth(60)
    list_city.setMinimumWidth(60)
    list_district.setMinimumWidth(60)
    list_extra.setMinimumWidth(50)
    h.addWidget(list_province)
    h.addWidget(list_city)
    h.addWidget(list_district)
    h.addWidget(QLabel("区域组合"))
    h.addWidget(list_extra)
    layout.addLayout(h)
    btn_row = QHBoxLayout()
    btn_reset = QPushButton("重置")
    btn_reset.clicked.connect(lambda: _region_dialog_apply(main_window, dlg, None, None, True))
    btn_row.addWidget(btn_reset)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    def on_children_loaded(parent_na, area_list, level_from, response_division_id):
        if not dlg.isVisible():
            return
        if getattr(dlg, "_region_pending_division_id", None) != response_division_id:
            return
        if level_from == 1:
            list_city.clear()
            list_district.clear()
            dlg._district_list = []
            list_city.addItem("全" + parent_na)
            for it in area_list:
                na = it.get("na") or ""
                if na == "全" + parent_na:
                    continue
                wi = QListWidgetItem(na)
                wi.setData(Qt.ItemDataRole.UserRole, it)
                list_city.addItem(wi)
            dlg._parent_province_na = parent_na
            dlg._parent_city_na = None
            dlg._city_list = area_list
        else:
            list_district.clear()
            list_district.addItem("全" + parent_na)
            for it in area_list:
                na = it.get("na") or ""
                if na == "全" + parent_na:
                    continue
                wi = QListWidgetItem(na)
                wi.setData(Qt.ItemDataRole.UserRole, it)
                list_district.addItem(wi)
            dlg._parent_city_na = parent_na
            dlg._district_list = area_list

    notifier = getattr(main_window, "_region_loaded_notifier", None)
    if notifier:
        conn = notifier.region_children_loaded.connect(on_children_loaded)
        dlg._children_conn = (notifier, conn)

    def request_children(clicked_item, level_from, list_widget, skip_row0_name):
        if not clicked_item:
            return
        row = list_widget.row(clicked_item)
        if row < 0 or (skip_row0_name and row == 0):
            return
        item = clicked_item.data(Qt.ItemDataRole.UserRole)
        if not item:
            return
        if level_from == 1 and not item.get("hasChild"):
            return
        division_id = item.get("id")
        if division_id is None or division_id == -1:
            return
        try:
            division_id = int(division_id)
        except (TypeError, ValueError):
            return
        cookie_str = getattr(main_window, "_region_cookie_str", None) or ""
        dlg._region_pending_division_id = division_id

        def run():
            res = {"divisionArea": []}
            try:
                from xianyu_browser_helpers import do_fetch_division_all
                res = asyncio.run(do_fetch_division_all(division_id, cookie_str))
            except Exception:
                pass
            parent_na = item.get("na") or ""
            areas = res.get("divisionArea") or []
            if notifier:
                notifier.region_children_loaded.emit(parent_na, areas, level_from, division_id)
        threading.Thread(target=run, daemon=True).start()

    def on_province_clicked(wi):
        request_children(wi, 1, list_province, False)

    def on_city_clicked(wi):
        request_children(wi, 2, list_city, True)

    def apply_province(wi):
        if not wi:
            return
        item = wi.data(Qt.ItemDataRole.UserRole)
        if not item:
            return
        na = item.get("na") or ""
        if na == "全国":
            _region_dialog_apply(main_window, dlg, [], "", True)
        else:
            _region_dialog_apply(main_window, dlg, [{"province": na}], "", False)

    def apply_city(wi):
        if not wi:
            return
        row = list_city.row(wi)
        province_na = dlg._parent_province_na or ""
        if row == 0:
            _region_dialog_apply(main_window, dlg, [{"province": province_na}], "", False)
            return
        idx = row - 1
        if idx < 0 or idx >= len(dlg._city_list):
            return
        city_na = dlg._city_list[idx].get("na") or ""
        _region_dialog_apply(main_window, dlg, [{"province": province_na, "area": city_na}], "", False)

    def apply_district(wi):
        if not wi:
            return
        row = list_district.row(wi)
        province_na = dlg._parent_province_na or ""
        city_na = dlg._parent_city_na or ""
        if row == 0:
            _region_dialog_apply(main_window, dlg, [{"province": province_na, "area": city_na}], "", False)
            return
        idx = row - 1
        if idx < 0 or idx >= len(dlg._district_list):
            return
        area_na = dlg._district_list[idx].get("na") or ""
        _region_dialog_apply(main_window, dlg, [{"province": province_na, "city": city_na, "area": area_na}], "", False)

    def on_extra_double_click():
        row = list_extra.currentRow()
        if row < 0 or row >= len(dlg._root_extra_area or []):
            return
        na = (dlg._root_extra_area or [])[row].get("na") or ""
        if na == "全国":
            _region_dialog_apply(main_window, dlg, [], "", True)
        else:
            _region_dialog_apply(main_window, dlg, [], na, False)

    list_province.itemClicked.connect(on_province_clicked)
    list_city.itemClicked.connect(on_city_clicked)
    list_province.itemDoubleClicked.connect(apply_province)
    list_city.itemDoubleClicked.connect(apply_city)
    list_district.itemDoubleClicked.connect(apply_district)
    list_extra.doubleClicked.connect(on_extra_double_click)
    dlg.resize(650, 380)  # 打开时固定为 650×380，保证宽度生效
    dlg.raise_()
    dlg.activateWindow()
    dlg.exec()

def _region_dialog_apply(main_window, dlg, division_list, extra_division, is_reset):
    """应用区域选择并更新界面标签、关闭对话框。"""
    t = getattr(dlg, "_children_conn", None)
    if t:
        notifier, conn = t
        try:
            notifier.region_children_loaded.disconnect(conn)
        except Exception:
            pass
        delattr(dlg, "_children_conn")
    if is_reset:
        setattr(main_window, "collect_region_division_list", [])
        setattr(main_window, "collect_region_extra_division", "")
        display = "全国"
    else:
        setattr(main_window, "collect_region_division_list", division_list or [])
        setattr(main_window, "collect_region_extra_division", extra_division or "")
        if division_list and len(division_list) > 0:
            d0 = division_list[0]
            p = d0.get("province") or ""
            c = d0.get("city") or ""
            a = d0.get("area") or ""
            parts = [p]
            if c:
                parts.append(c)
            if a:
                parts.append(a)
            display = "-".join(parts)
        else:
            display = (extra_division or "").strip() or "全国"
    lbl = getattr(main_window, "collect_region_display_label", None)
    if lbl is not None:
        lbl.setText("当前: " + display)
    dlg.accept()

def _open_region_dialog(main_window):
    """点击「选择区域」：先取 Cookie，再异步拉取区域列表，通过信号在主线程弹出对话框。"""
    def after():
        cookie_str = getattr(main_window, "cookie_str", None) or ""
        if not cookie_str or not cookie_str.strip():
            QMessageBox.warning(main_window, "区域", "请先在左侧浏览器扫码登录闲鱼，再点击「获取 Cookie」后重试。")
            return

        main_window._region_cookie_str = cookie_str  # 供弹窗内请求下级区域使用

        def run_fetch():
            result = {"success": False, "error": "未知错误", "divisionArea": [], "extraArea": []}
            try:
                from xianyu_browser_helpers import do_fetch_division_all
                result = asyncio.run(do_fetch_division_all(1, cookie_str))
            except Exception as e:
                result["error"] = str(e)
            # 通过信号回到主线程显示对话框（子线程里 QTimer.singleShot 不会在主线程执行）
            notifier = getattr(main_window, "_region_loaded_notifier", None)
            if notifier:
                notifier.region_loaded.emit(result)
            else:
                QTimer.singleShot(0, lambda: _show_region_dialog_with_data(main_window, result))

        threading.Thread(target=run_fetch, daemon=True).start()

    if hasattr(main_window, "_get_web_cookie_then") and callable(main_window._get_web_cookie_then):
        main_window._get_web_cookie_then(after)
    else:
        after()


class _CollectKeywordBridge(QObject):
    """供内嵌 category-nav.html 通过 QWebChannel 调用：双击关键字时加入采集队列并沿用当前采集条件。"""
    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self._main_window = main_window

    @pyqtSlot(str)
    def addKeywordToQueue(self, keyword):
        if not keyword or not getattr(self._main_window, "collect_keyword_input", None):
            return
        # 确保在主线程执行
        mw = self._main_window
        QTimer.singleShot(0, lambda: _bridge_add_keyword(mw, keyword))


def _bridge_add_keyword(main_window, keyword):
    """主线程：将关键字填入输入框并加入采集队列（沿用当前页数、暂停、筛选条件）。"""
    main_window.collect_keyword_input.setText(keyword)
    _add_keyword_to_queue(main_window)


def _build_category_nav_html(categories_list):
    """根据 JSON 结构（列表，每项 id/name/groups，groups 为 [{title, items}]）生成分类导航页完整 HTML。"""
    import html as h
    primary_btns = []
    panels = []
    for i, cat in enumerate(categories_list):
        cid = cat.get("id") or ("cate%d" % (i + 1))
        name = cat.get("name") or ""
        groups = cat.get("groups") or []
        primary_btns.append(
            '<button type="button" class="primary-btn" data-id="%s">%s</button>' % (h.escape(cid), h.escape(name))
        )
        parts = []
        for g in groups:
            title = g.get("title") or ""
            items = g.get("items") or []
            spans = "".join("<span>%s</span>" % h.escape(str(kw)) for kw in items)
            parts.append(
                '<div class="sec-group"><div class="sec-title">%s</div><div class="sec-items">%s</div></div>'
                % (h.escape(title), spans)
            )
        parts.append('<div class="bottom-placeholder" aria-hidden="true"></div>')
        panels.append('<div class="panel" id="%s">%s</div>' % (h.escape(cid), "\n        ".join(parts)))
    primary_html = "\n      ".join(primary_btns)
    panels_html = "\n      ".join(panels)
    css_script = """    * { margin: 0; padding: 0; box-sizing: border-box; }
    html, body { height: 100%; overflow: hidden; }
    body { font: 14px/1.5 "Microsoft YaHei", sans-serif; background: #f0f2f5; padding: 0; }
    .nav-wrap { display: flex; width: 100%; height: 100%; min-height: 480px; background: #f5f6f8; border-radius: 0; overflow: hidden; }
    .primary-col { width: 200px; flex-shrink: 0; padding: 12px; display: grid; grid-template-columns: 1fr 1fr; gap: 8px; align-content: start; }
    .primary-btn { padding: 10px 8px; background: #e8eaed; border: none; border-radius: 8px; font-size: 12px; color: #333; cursor: pointer; text-align: center; line-height: 1.35; }
    .primary-btn:hover, .primary-btn.active { background: #cce5ff; color: #1a73e8; }
    .secondary-col { flex: 1; min-width: 0; height: 100%; max-height: 100%; background: #f0f2f5; border-radius: 0; padding: 16px; overflow-y: auto; overflow-x: hidden; }
    .panel { display: none; } .panel.active { display: block; }
    .sec-group { margin-bottom: 16px; }
    .sec-title { display: inline-block; padding: 6px 12px; background: #e8eaed; border-radius: 8px; font-size: 13px; font-weight: 600; color: #333; margin-bottom: 10px; }
    .sec-items { display: flex; flex-wrap: wrap; gap: 8px; }
    .sec-items span { display: inline-block; padding: 6px 12px; background: #e8eaed; border-radius: 8px; font-size: 12px; color: #333; cursor: default; }
    .sec-items span:hover { background: #d2d5da; }
    .bottom-placeholder { height: 100px; min-height: 100px; flex-shrink: 0; }"""
    js = """    (function() {
      var primary = document.querySelectorAll('.primary-btn');
      var panels = document.querySelectorAll('.panel');
      primary[0].classList.add('active');
      if (panels[0]) panels[0].classList.add('active');
      primary.forEach(function(btn) {
        btn.addEventListener('click', function() {
          var id = this.getAttribute('data-id');
          primary.forEach(function(b) { b.classList.remove('active'); });
          panels.forEach(function(p) { p.classList.remove('active'); });
          this.classList.add('active');
          var panel = document.getElementById(id);
          if (panel) panel.classList.add('active');
        });
      });
      function initChannel() {
        if (typeof qt === 'undefined' || !qt.webChannelTransport) { setTimeout(initChannel, 50); return; }
        try {
          new QWebChannel(qt.webChannelTransport, function(channel) { window.collectBridge = channel.objects.collectBridge; });
        } catch (e) {}
      }
      initChannel();
      document.querySelectorAll('.sec-items span, .sec-title').forEach(function(el) {
        el.setAttribute('title', '双击加入采集队列');
        el.style.cursor = 'pointer';
        el.addEventListener('dblclick', function() {
          var kw = this.textContent.trim();
          if (kw && window.collectBridge) { try { window.collectBridge.addKeywordToQueue(kw); } catch (e) {} }
        });
      });
    })();"""
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>分类关键字</title>
  <style>
%s
  </style>
</head>
<body>
  <div class="nav-wrap">
    <div class="primary-col">
      %s
    </div>
    <div class="secondary-col">
      %s
    </div>
  </div>
  <script src="qrc://qtwebchannel/qwebchannel.js"></script>
  <script>%s</script>
</body>
</html>""" % (css_script, primary_html, panels_html, js)


def _get_category_nav_html(collect_root):
    """优先从同目录 categories.json（需为 9 个一级分类）加载并生成 HTML；若无或失败则读取 category-nav.html。返回完整 HTML 字符串，供 setHtml 使用。"""
    json_path = os.path.join(collect_root, "categories.json")
    if os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and len(data) == 9:
                return _build_category_nav_html(data)
        except Exception:
            pass
    html_path = os.path.join(collect_root, "category-nav.html")
    if os.path.isfile(html_path):
        try:
            with open(html_path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


def _load_category_nav_data(collect_root):
    """加载分类数据供纯 PyQt 使用。返回 list of (primary_name, [(sec_title, [kw1,kw2,...]), ...])。
    优先从 categories.json（9～12 个一级）读取，否则解析 category-nav.html。"""
    json_path = os.path.join(collect_root, "categories.json")
    if os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and 9 <= len(data) <= 12:
                out = []
                for cat in data:
                    name = cat.get("name") or ""
                    groups = cat.get("groups") or []
                    out.append((name, [(g.get("title") or "", g.get("items") or []) for g in groups if (g.get("title") or "").strip() != "热门推荐"]))
                return out
        except Exception:
            pass
    html_path = os.path.join(collect_root, "category-nav.html")
    if not os.path.isfile(html_path):
        return []
    try:
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception:
        return []
    # 解析 HTML：一级名称 + 各 panel 内的 sec-group
    primary_names = re.findall(r'class="primary-btn"[^>]*>([^<]+)<', html)
    if len(primary_names) != 9:
        primary_names = re.findall(r'<button[^>]*class="primary-btn"[^>]*data-id="[^"]*"[^>]*>([^<]+)</button>', html)
    parts = html.split('<div class="panel" id="cate')
    result = []
    for i in range(1, min(len(parts), 11)):
        block = parts[i]
        # 去掉开头的 "N">，并截断到下一个 panel 之前
        if len(block) >= 3 and block[1:3] == '">':
            block = block[3:]
        idx_next = block.find('<div class="panel" id="cate')
        if idx_next != -1:
            block = block[:idx_next]
        secs = re.findall(
            r'<div class="sec-title">([^<]*)</div><div class="sec-items">(.*?)</div></div>',
            block,
            re.DOTALL
        )
        groups = []
        for title, items_html in secs:
            if title.strip() == "热门推荐":
                continue
            items = re.findall(r"<span>([^<]*)</span>", items_html)
            if title.strip() or items:
                groups.append((title.strip(), items))
        name = primary_names[i - 1] if i - 1 < len(primary_names) else ("分类%d" % i)
        result.append((name, groups))
    return result if 9 <= len(result) <= 12 else []


def build_collect_tab(main_window):
    """构建商品采集标签页，返回 QWidget。会设置 main_window.collect_single_input, collect_keyword_input, collect_shop_input, collect_result。"""
    # 区域弹窗选择结果（供 _get_collect_filter_params 使用）
    main_window.collect_region_division_list = []
    main_window.collect_region_extra_division = ""
    # 区域列表加载完成后用信号在主线程弹窗（子线程不能直接弹窗）
    main_window._region_loaded_notifier = _RegionLoadedNotifier(main_window)
    main_window._region_loaded_notifier.region_loaded.connect(
        lambda result: _show_region_dialog_with_data(main_window, result)
    )
    collect_widget = QWidget()
    collect_layout = QVBoxLayout(collect_widget)
    collect_layout.setContentsMargins(8, 8, 8, 24)
    _tip = QLabel("双击列表关键字会自动根据你下方设置的条件加入到列队任务，点击开始采集就可以了")
    _tip.setWordWrap(True)
    collect_layout.addWidget(_tip)

    # ---------- 分类关键字：纯 PyQt 控件，左侧一级分类、右侧二三级关键字；双击关键字/二级标题直接加入采集队列 ----------
    # 打包 exe 时从 _MEIPASS（onedir/onefile 解压目录）或 exe 同目录读；源码时与 ui_tab_collect.py 同目录
    if getattr(sys, "frozen", False):
        _collect_root = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        _collect_root = os.path.dirname(os.path.abspath(__file__))
    _cat_data = _load_category_nav_data(_collect_root)
    if _cat_data:
        _cat_container = QWidget()
        _cat_layout = QHBoxLayout(_cat_container)
        _cat_layout.setContentsMargins(0, 4, 0, 0)
        _cat_left = QWidget()
        _cat_left.setMinimumWidth(220)
        _cat_left.setMaximumWidth(260)
        _cat_left_ly = QGridLayout(_cat_left)
        _cat_left_ly.setSpacing(4)

        class _PrimaryCateItem(QFrame):
            """一级类目项：QFrame+QLabel，用 QLabel 的 line-height 控制两行字间距；按钮做矮一点，列排 6 个。"""
            def __init__(self, name, display_text, parent=None):
                super().__init__(parent)
                self._name = name
                self._checked = False
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.setToolTip(name)
                self.setMaximumHeight(40)
                self.setStyleSheet("QFrame { border: none; border-radius: 8px; background: #e8eaed; } QFrame:hover { background: #d2d5da; }")
                ly = QVBoxLayout(self)
                ly.setContentsMargins(4, 0, 4, 0)
                self._lbl = QLabel(display_text)
                self._lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self._lbl.setWordWrap(True)
                self._lbl.setStyleSheet("QLabel { font-size: 12px; color: #333; line-height: 1.1; background: transparent; border: none; }")
                ly.addWidget(self._lbl)

            def setChecked(self, on):
                self._checked = bool(on)
                if self._checked:
                    self.setStyleSheet("QFrame { border: none; border-radius: 8px; background: #cce5ff; } QFrame:hover { background: #b8daff; }")
                    self._lbl.setStyleSheet("QLabel { font-size: 12px; color: #1a73e8; line-height: 1.1; background: transparent; border: none; }")
                else:
                    self.setStyleSheet("QFrame { border: none; border-radius: 8px; background: #e8eaed; } QFrame:hover { background: #d2d5da; }")
                    self._lbl.setStyleSheet("QLabel { font-size: 12px; color: #333; line-height: 1.1; background: transparent; border: none; }")

            def isChecked(self):
                return self._checked

        def _wrap_primary_name(name):
            """一级类目过长时在斜杠处插入换行，显示两行。"""
            parts = name.split("/")
            if len(parts) >= 3:
                mid = (len(parts) + 1) // 2
                return "/".join(parts[:mid]) + "\n" + "/".join(parts[mid:])
            return name
        _kw_style = (
            "QPushButton { background: #e8eaed; border: none; border-radius: 8px; padding: 6px 12px; font-size: 12px; }"
            " QPushButton:hover { background: #d2d5da; }"
        )
        _sec_style = (
            "QPushButton { background: #e8eaed; border: none; border-radius: 8px; padding: 6px 12px; font-size: 13px; font-weight: bold; }"
            " QPushButton:hover { background: #d2d5da; }"
        )
        _primary_items = []

        def _on_primary_clicked(idx):
            for _j, _w in enumerate(_primary_items):
                _w.setChecked(_j == idx)
            _fill_right(idx)

        for _i, (_name, _groups) in enumerate(_cat_data):
            _display_name = _wrap_primary_name(_name)
            _item = _PrimaryCateItem(_name, _display_name)
            _item.setChecked(_i == 0)
            _primary_items.append(_item)
            # 列排 6 个一级类目：第一列 6 个、第二列 3 个
            _cat_left_ly.addWidget(_item, _i % 6, _i // 6)

        def _make_primary_click_handler(idx, w):
            def _handler(ev):
                if ev.button() == Qt.MouseButton.LeftButton:
                    _on_primary_clicked(idx)
                else:
                    QFrame.mousePressEvent(w, ev)
            return _handler
        for _i, _item in enumerate(_primary_items):
            _item.mousePressEvent = _make_primary_click_handler(_i, _item)

        _cat_right = QScrollArea()
        _cat_right.setWidgetResizable(True)
        _cat_right.setMinimumHeight(420)
        _cat_right.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        _cat_right.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        _cat_right_w = QWidget()
        _cat_right_ly = QVBoxLayout(_cat_right_w)
        _cat_right_ly.setAlignment(Qt.AlignmentFlag.AlignTop)
        _cat_right_ly.setSpacing(12)

        def _clear_right():
            while _cat_right_ly.count():
                it = _cat_right_ly.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
                elif it.layout():
                    def _clear_ly(layout):
                        while layout.count():
                            i2 = layout.takeAt(0)
                            if i2.widget():
                                i2.widget().deleteLater()
                            elif i2.layout():
                                _clear_ly(i2.layout())
                    _clear_ly(it.layout())

        class _DblClickFilter(QObject):
            def __init__(self, parent_btn, mw, keyword):
                super().__init__(parent_btn)
                self._mw, self._kw = mw, keyword

            def eventFilter(self, obj, ev):
                if ev.type() == QEvent.Type.MouseButtonDblClick:
                    _bridge_add_keyword(self._mw, self._kw)
                    return True
                return super().eventFilter(obj, ev)

        _KW_PER_ROW = 12

        def _fill_right(index):
            _clear_right()
            if index < 0 or index >= len(_cat_data):
                return
            _, _groups = _cat_data[index]
            for _title, _items in _groups:
                _row = QHBoxLayout()
                _row.setSpacing(8)
                _sec_btn = QPushButton(_title)
                _sec_btn.setStyleSheet(_sec_style)
                _sec_btn.setToolTip("双击加入采集队列")
                _sec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                _sec_btn.installEventFilter(_DblClickFilter(_sec_btn, main_window, _title))
                _row.addWidget(_sec_btn)
                for _kw in _items[: _KW_PER_ROW - 1]:
                    _b = QPushButton(_kw)
                    _b.setStyleSheet(_kw_style)
                    _b.setToolTip("双击加入采集队列")
                    _b.setCursor(Qt.CursorShape.PointingHandCursor)
                    _b.installEventFilter(_DblClickFilter(_b, main_window, _kw))
                    _row.addWidget(_b)
                _row.addStretch()
                _cat_right_ly.addLayout(_row)
                for _start in range(_KW_PER_ROW - 1, len(_items), _KW_PER_ROW):
                    _r2 = QHBoxLayout()
                    _r2.setSpacing(8)
                    for _kw in _items[_start : _start + _KW_PER_ROW]:
                        _b = QPushButton(_kw)
                        _b.setStyleSheet(_kw_style)
                        _b.setToolTip("双击加入采集队列")
                        _b.setCursor(Qt.CursorShape.PointingHandCursor)
                        _b.installEventFilter(_DblClickFilter(_b, main_window, _kw))
                        _r2.addWidget(_b)
                    _r2.addStretch()
                    _cat_right_ly.addLayout(_r2)
            _cat_right_ly.addStretch()

        _fill_right(0)
        _cat_right.setWidget(_cat_right_w)
        _cat_layout.addWidget(_cat_left)
        _cat_layout.addWidget(_cat_right, 1)
        collect_layout.addWidget(_cat_container)
    else:
        collect_layout.addWidget(QLabel("未找到 category-nav.html 或 categories.json（需 9 个一级分类），请放在与 ui_tab_collect.py 同目录。"))

    # ---------- 条件筛选（关键字采集时生效）----------
    filter_frame = QFrame()
    filter_frame.setFrameShape(QFrame.Shape.StyledPanel)
    filter_frame.setStyleSheet("QFrame { background-color: #f8f9fa; border: 1px solid #dee2e6; border-radius: 6px; padding: 8px; }")
    filter_layout = QVBoxLayout(filter_frame)
    row1 = QHBoxLayout()
    row1.addWidget(QLabel("综合排序:"))
    main_window.collect_filter_sort = QComboBox()
    main_window.collect_filter_sort.addItems(["综合", "最近活跃", "离我最近", "信用排序", "新降价", "价格从低到高", "价格从高到低"])
    main_window.collect_filter_sort.setMinimumWidth(100)
    row1.addWidget(main_window.collect_filter_sort)
    row1.addWidget(QLabel("  新发布:"))
    main_window.collect_filter_publish = QComboBox()
    main_window.collect_filter_publish.addItems(["不限", "最新", "1天内", "3天内", "7天内", "14天内"])
    main_window.collect_filter_publish.setMinimumWidth(72)
    row1.addWidget(main_window.collect_filter_publish)
    row1.addWidget(QLabel("  价格区间(元):"))
    main_window.collect_filter_price_min = QLineEdit()
    main_window.collect_filter_price_min.setPlaceholderText("最低")
    main_window.collect_filter_price_min.setMaximumWidth(56)
    row1.addWidget(main_window.collect_filter_price_min)
    row1.addWidget(QLabel("-"))
    main_window.collect_filter_price_max = QLineEdit()
    main_window.collect_filter_price_max.setPlaceholderText("最高")
    main_window.collect_filter_price_max.setMaximumWidth(56)
    row1.addWidget(main_window.collect_filter_price_max)
    row1.addWidget(QLabel("  区域:"))
    main_window.collect_region_display_label = QLabel("当前: 全国")
    main_window.collect_region_display_label.setStyleSheet("color: #333; min-width: 80px;")
    row1.addWidget(main_window.collect_region_display_label)
    btn_region = QPushButton("选择区域")
    btn_region.clicked.connect(lambda: _open_region_dialog(main_window))
    btn_region.setToolTip("从 API 加载区域列表，左侧省份、右侧珠三角/江浙沪等")
    row1.addWidget(btn_region)
    main_window.collect_filter_region = QLineEdit()
    main_window.collect_filter_region.setPlaceholderText("或直接填如江浙沪")
    main_window.collect_filter_region.setMaximumWidth(90)
    row1.addWidget(main_window.collect_filter_region)
    row1.addStretch()
    filter_layout.addLayout(row1)
    row2 = QHBoxLayout()
    main_window.collect_filter_personal = QCheckBox("个人闲置")
    main_window.collect_filter_baoyou = QCheckBox("包邮")
    main_window.collect_filter_new = QCheckBox("全新")
    main_window.collect_filter_appraise = QCheckBox("验货宝")
    main_window.collect_filter_insurance = QCheckBox("验号担保")
    main_window.collect_filter_yxp = QCheckBox("超赞鱼小铺")
    main_window.collect_filter_resell = QCheckBox("转卖")
    for cb in (main_window.collect_filter_personal, main_window.collect_filter_baoyou, main_window.collect_filter_new,
               main_window.collect_filter_appraise, main_window.collect_filter_insurance, main_window.collect_filter_yxp, main_window.collect_filter_resell):
        row2.addWidget(cb)
    row2.addStretch()
    filter_layout.addLayout(row2)
    collect_layout.addWidget(filter_frame)
    # 关键字采集
    kw_row = QHBoxLayout()
    kw_row.addWidget(QLabel("关键字采集:"))
    main_window.collect_keyword_input = QLineEdit()
    main_window.collect_keyword_input.setPlaceholderText("例如: 螺丝刀")
    kw_row.addWidget(main_window.collect_keyword_input)
    kw_row.addWidget(QLabel("  采集多少页"))
    main_window.collect_keyword_pages_input = QLineEdit()
    main_window.collect_keyword_pages_input.setPlaceholderText("1")
    main_window.collect_keyword_pages_input.setText("1")
    main_window.collect_keyword_pages_input.setMaximumWidth(50)
    main_window.collect_keyword_pages_input.setToolTip("采集多少页，默认 1 页")
    kw_row.addWidget(main_window.collect_keyword_pages_input)
    kw_row.addWidget(QLabel("  每采集"))
    main_window.collect_keyword_pause_every_input = QLineEdit()
    main_window.collect_keyword_pause_every_input.setPlaceholderText("30")
    main_window.collect_keyword_pause_every_input.setText("30")
    main_window.collect_keyword_pause_every_input.setMaximumWidth(42)
    main_window.collect_keyword_pause_every_input.setToolTip("每采集多少条商品后暂停一次，如 30、40；0 表示不按条数暂停")
    kw_row.addWidget(main_window.collect_keyword_pause_every_input)
    kw_row.addWidget(QLabel("条暂停"))
    main_window.collect_keyword_pause_input = QLineEdit()
    main_window.collect_keyword_pause_input.setPlaceholderText("30-40")
    main_window.collect_keyword_pause_input.setText("30-40")
    main_window.collect_keyword_pause_input.setMaximumWidth(80)
    main_window.collect_keyword_pause_input.setToolTip("暂停秒数：填范围如 30-40 表示随机30到40秒，或填单数如 20；0 表示不暂停")
    kw_row.addWidget(main_window.collect_keyword_pause_input)
    kw_row.addWidget(QLabel("秒"))
    btn_import_kw = QPushButton("导入采集")
    btn_import_kw.clicked.connect(lambda: _open_import_keywords_dialog(main_window))
    btn_import_kw.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    btn_import_kw.setToolTip("弹窗输入多个关键字，每行一个或空格分隔，提交后按当前页采集标准加入队列")
    kw_row.addWidget(btn_import_kw)
    btn_add_queue = QPushButton("加入队列")
    btn_add_queue.clicked.connect(lambda: _add_keyword_to_queue(main_window))
    btn_add_queue.setStyleSheet("QPushButton { background: #9E9E9E; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_add_queue)
    # 队列执行按钮（同一行，在加入队列后面）
    btn_run_queue = QPushButton("开始采集")
    btn_run_queue.clicked.connect(lambda: _do_run_collect_queue(main_window))
    btn_run_queue.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_run_queue)
    btn_pause_queue = QPushButton("暂停列队")
    btn_pause_queue.clicked.connect(lambda: _do_pause_collect_queue(main_window))
    btn_pause_queue.setStyleSheet("QPushButton { background: #f44336; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_pause_queue)
    btn_clear_queue = QPushButton("清空列队")
    btn_clear_queue.clicked.connect(lambda: _do_clear_collect_queue(main_window))
    btn_clear_queue.setStyleSheet("QPushButton { background: #ff5722; color: white; padding: 6px 12px; }")
    btn_clear_queue.setToolTip("清空列队（含正在排队与执行中的）")
    kw_row.addWidget(btn_clear_queue)
    btn_edge_publish = QPushButton("边采边发")
    btn_edge_publish.setToolTip("采集队列执行时在延时空隙按「发布确认」设置发布待发商品，需先选择发布店铺")
    btn_edge_publish.setStyleSheet("QPushButton { background: #673AB7; color: white; padding: 6px 12px; }")
    btn_edge_publish.clicked.connect(lambda: _do_run_collect_queue_edge(main_window))
    kw_row.addWidget(btn_edge_publish)
    kw_row.addStretch()
    collect_layout.addLayout(kw_row)
    main_window.collect_task_table = QTableWidget()
    main_window.collect_task_table.setColumnCount(9)
    main_window.collect_task_table.setHorizontalHeaderLabels(["ID", "关键字", "采集账号", "页数", "暂停(秒)", "状态", "发布状态", "创建时间", "筛选条件"])
    # 与商品管理一致：关键字/筛选条件用 Stretch，其余用 Interactive，避免 ResizeToContents 全表扫描导致卡顿
    for col in (0, 2, 3, 4, 5, 6):
        main_window.collect_task_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
    main_window.collect_task_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    main_window.collect_task_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
    main_window.collect_task_table.horizontalHeader().setMinimumSectionSize(80)
    main_window.collect_task_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    main_window.collect_task_table.setMaximumHeight(160)
    main_window.collect_task_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    main_window.collect_task_table.customContextMenuRequested.connect(
        lambda pos: _on_collect_task_table_context_menu(main_window, pos)
    )
    collect_layout.addWidget(main_window.collect_task_table)
    # 列队任务列表使用缓存：切到本页时用缓存渲染不查表；加入队列/删除/清空时查库并更新缓存
    main_window._collect_task_list_cache = None
    # 仅当用户点击侧栏「商品采集」切到该页时由 main_stack.currentChanged(2) 触发显示（用缓存或首次加载）
    # 单商品采集 / 整店复制：下拉框选择，共用输入框与执行按钮
    merge_row = QHBoxLayout()
    combo_mode = QComboBox()
    combo_mode.setMinimumWidth(120)
    combo_mode.addItems(["单商品采集", "整店复制"])
    main_window.collect_single_or_shop_combo = combo_mode
    merge_row.addWidget(combo_mode)
    main_window.collect_single_input = QLineEdit()
    main_window.collect_single_input.setPlaceholderText("例如: 847577715204 或 https://www.goofish.com/item?id=xxx")
    main_window.collect_shop_input = main_window.collect_single_input  # 共用同一输入框，_do_collect_shop_all 读此处
    main_window.collect_single_input.setMinimumWidth(320)
    merge_row.addWidget(main_window.collect_single_input)
    def _on_collect_mode_changed():
        if combo_mode.currentIndex() == 0:
            main_window.collect_single_input.setPlaceholderText("例如: 847577715204 或 https://www.goofish.com/item?id=xxx")
        else:
            main_window.collect_single_input.setPlaceholderText("例如: https://www.goofish.com/personal?userId=2218785343347 或 2218785343347")
    combo_mode.currentIndexChanged.connect(lambda _: _on_collect_mode_changed())
    btn_go = QPushButton("采集到数据库")
    btn_go.clicked.connect(lambda: _do_collect_single(main_window) if combo_mode.currentIndex() == 0 else _do_collect_shop_all(main_window))
    btn_go.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    merge_row.addWidget(btn_go)
    btn_clear_input = QPushButton("清空")
    btn_clear_input.setToolTip("清空输入框")
    btn_clear_input.clicked.connect(lambda: main_window.collect_single_input.clear())
    btn_clear_input.setStyleSheet("QPushButton { background: #FF9800; color: white; padding: 6px 12px; }")
    merge_row.addWidget(btn_clear_input)
    collect_layout.addLayout(merge_row)
    main_window.collect_result = QTextEdit()
    main_window.collect_result.setReadOnly(True)
    main_window.collect_result.setMaximumHeight(200)
    main_window.collect_result.setPlaceholderText("采集结果与日志将显示在此处")
    collect_layout.addWidget(main_window.collect_result)
    return collect_widget
