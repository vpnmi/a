# -*- coding: utf-8 -*-
"""将京东提取的关键字按属性分类，差额补全到 category-nav.html 对应一级类目。"""
import re
from pathlib import Path
from collections import defaultdict

BASE = Path(__file__).resolve().parent
JD_FILE = Path(r"c:\Users\li\Desktop\京东关键字.txt")
HTML_FILE = BASE / "category-nav.html"

# 一级类目名（与 HTML 中 cate1..cate10 对应）
PRIMARY_NAMES = [
    "电脑/配件/办公/文具",
    "工业品/商业/农业/定制",
    "家电/手机/通信/数码",
    "家具/家装/家居/厨具",
    "女装/男装/内衣/配饰",
    "女鞋/男鞋/运动/户外",
    "汽车/珠宝/文玩/箱包",
    "食品/生鲜/酒类/健康",
    "母婴/童装/玩具/宠物",
    "技能/卡券/潮玩",
]

def classify_keyword(kw):
    """返回 (cate_idx 0-9, sec_title) 或 None 表示跳过。"""
    k = kw.strip()
    if not k or len(k) > 50:
        return None
    # 跳过纯服务/金融类
    if k in ("支付", "白条", "保险", "企业金融", "房产", "计生情趣"):
        return None
    # 一级类目名本身跳过（已存在）
    if k in ("冰洗", "空调", "电视", "厨卫大电", "电脑", "办公", "文具用品", "手机", "运营商", "数码",
             "生活电器", "厨房小电", "个护健康", "食品", "酒类", "生鲜", "特产", "美妆", "个护清洁", "宠物",
             "元器件", "劳保物资", "五金机电", "家装", "建材", "家具", "家居日用", "厨具", "男鞋", "运动", "户外",
             "男装", "女装", "童装", "内衣", "汽车", "汽车用品", "图书", "文娱", "教育", "电子书", "女鞋", "箱包", "钟表", "珠宝",
             "母婴", "玩具乐器", "机票", "酒店", "旅游", "生活", "艺术", "礼品鲜花", "农牧园艺", "安装", "维修", "清洗", "二手",
             "冰箱/洗衣机", "电脑整机", "中外名酒", "教育培训课程", "酒店预订", "艺术品", "鲜花", "清洗服务"):
        return None

    # cate1 电脑/办公/文具
    if any(x in k for x in ["电脑", "办公", "打印机", "台式机", "一体机", "服务器", "工作站", "显示器", "USB分线器", "投屏器", "电脑支架", "笔记本散热", "笔记本电源",
                             "游戏设备", "办公设备", "3D打印机", "翻页笔", "教育教学一体机", "办公用纸", "铜版纸", "工程纸", "其他标签纸", "商务定制办公", "奖杯定制", "旗帜定制", "桌牌定制", "条幅定制",
                             "胶带定制", "笔定制", "凭证定制", "印章定制", "定制笔记本", "宣传单", "定制证书", "档案盒定制", "公文包定制", "出库单定制", "外卖小票定制", "不干胶商标", "价签定制",
                             "个人定制文具", "定制贺卡", "定制书签", "定制相册", "锦旗定制", "钢笔定制", "姓名贴打印纸"]) or k in ("二手电脑",):
        if "游戏" in k and "手机" not in k:
            return (0, "游戏设备")
        if "办公" in k or "打印机" in k or "翻页笔" in k or "一体机" in k and "教育" in k:
            return (0, "办公设备")
        if "纸" in k or "标签" in k:
            return (0, "办公耗材")
        if "定制" in k and ("奖杯" in k or "旗帜" in k or "桌牌" in k or "条幅" in k or "锦旗" in k or "凭证" in k or "印章" in k or "贺卡" in k or "书签" in k or "相册" in k or "档案" in k or "公文包" in k):
            return (0, "财务办公")
        return (0, "电脑整机") if ("台式机" in k or "服务器" in k or "工作站" in k) else (0, "外设产品")

    # cate2 工业/商业/农业
    if any(x in k for x in ["元器件", "劳保", "五金", "机械五金", "垃圾桶", "垃圾分类", "垃圾转运车", "垃圾袋", "布草车", "收餐车", "绝缘地垫", "滚塑箱", "吨桶",
                             "工业摄像头", "工业无人机", "监控方案", "警示牌", "指示牌", "应急疏散", "化学品柜", "逃生面具", "工业涂层", "螺栓", "螺纹保护套", "气缸", "电磁阀", "气管", "液压阀",
                             "农牧园艺", "园艺用品", "种子趣味种植", "园林用品", "大田种植", "农机农具", "畜牧养殖", "预混料", "浓缩料", "饲料添加剂", "全价料", "疫苗"]):
        if "畜牧" in k or "饲料" in k or "预混料" in k or "浓缩料" in k or "全价料" in k or "疫苗" in k:
            return (1, "畜牧养殖")
        if "农机" in k or "园艺" in k or "园林" in k or "大田" in k or "种子" in k:
            return (1, "农机百货")
        if "螺栓" in k or "气缸" in k or "电磁阀" in k or "液压阀" in k or "螺纹" in k:
            return (1, "零件耗材")
        return (1, "五金机电")

    # cate3 家电/手机/数码
    if any(x in k for x in ["冰箱", "洗衣机", "空调", "电视", "厨卫大电", "冷柜", "冰柜", "冰吧", "酒柜", "烟灶", "壁挂炉", "热水器", "家电配件", "电视配件", "空调配件", "洗衣机配件", "冰箱配件",
                             "视听影音", "KTV音响", "回音壁", "HIFI", "家庭影院", "功放", "吸顶音响", "播放器", "生活电器", "厨房小电", "个护健康", "电暖桌", "暖被机", "烘鞋器", "毛球修剪器",
                             "干衣机", "挂烫机", "宠物净化器", "软水机", "衣物消毒机", "衣物护理机", "气泡水机", "便携风扇", "净水滤芯", "新风系统", "壁挂管线机", "超声波清洗机", "潮流生活电器",
                             "电吹风", "按摩器", "按摩椅", "电动牙刷", "脱毛器", "直发器", "冲牙器", "足浴盆", "理发器", "电子秤", "足疗机", "直发梳", "黑头仪", "筋膜枪", "蒸脸仪", "洁面仪",
                             "刮痧板", "生发梳", "腹部按摩", "注氧仪", "腰部按摩", "眼部按摩", "艾灸仪", "修眉刀", "膝盖按摩", "LED化妆镜", "睫毛翘卷", "肩颈按摩", "磨脚器", "头部按摩",
                             "扫地机器人", "清洁机", "电动拖把", "擦窗机器人", "割草机器人", "泳池清洁", "家庭服务机器人", "扫地机清洁液", "洗地机清洁液"]):
        if "手机" in k and "配件" not in k and "维修" not in k:
            return (2, "手机")
        if "电视" in k:
            return (2, "电视")
        if "空调" in k:
            return (2, "中央空调") if "中央" in k else (2, "空调")
        if "洗衣机" in k:
            return (2, "洗衣机")
        if "冰箱" in k and "商用" not in k:
            return (2, "冰箱")
        if "冷柜" in k or "冰柜" in k or "冰吧" in k:
            return (2, "冷柜")
        if "个护" in k or "按摩" in k or "电动牙刷" in k or "剃须" in k or "足浴" in k or "理发器" in k or "电子秤" in k or "刮痧" in k or "筋膜枪" in k or "蒸脸" in k or "洁面" in k or "化妆镜" in k:
            return (2, "个护健康")
        if "扫地" in k or "清洁" in k or "拖把" in k or "擦窗" in k or "割草" in k or "泳池清洁" in k:
            return (2, "清洁电器")
        if "配件" in k and ("电视" in k or "空调" in k or "洗衣机" in k or "冰箱" in k or "厨卫" in k or "厨房小电" in k or "生活电器" in k or "个护" in k):
            return (2, "家电配件")
        if "视听" in k or "KTV" in k or "回音壁" in k or "功放" in k or "吸顶音响" in k:
            return (2, "视听影音")
        if "影音" in k or "音箱" in k or "黑胶" in k:
            return (2, "影音娱乐")
        if "智能" in k and ("机器人" in k or "无人车" in k or "机械臂" in k or "VR" in k or "AR" in k):
            return (2, "智能设备")
        if "摄影" in k or "相机" in k or "数码配件" in k:
            return (2, "摄影摄像")
        if "生活电器" in k or "电暖桌" in k or "暖被机" in k or "烘鞋器" in k or "净水" in k or "新风" in k or "茶饮机" in k or "便携饮水" in k:
            return (2, "环境电器")
        return (2, "厨电")

    if any(x in k for x in ["游戏手机", "拍照手机", "全面屏手机", "AI手机", "卫星通话手机", "高端旗舰手机", "合约机", "二手手机", "性价比手机", "老人机", "学生手机", "小时达手机"]):
        return (2, "手机")

    # cate4 家具/家装/家居/厨具
    if any(x in k for x in ["家具", "家装", "建材", "家居", "厨具", "床垫", "沙发", "床", "餐桌", "电脑桌", "折叠床", "茶几", "床头柜", "鞋柜", "电视柜", "梳妆台", "置物架", "儿童桌椅",
                             "客厅家具", "卧室家具", "餐边柜", "书房家具", "阳台", "收纳用品", "墙纸", "水具酒具", "进口家具", "实木家具", "零重力沙发", "雪尼尔沙发", "酒店同款床垫", "智能床", "儿童灯桌一体"]):
        if "建材" in k or "墙纸" in k:
            return (3, "建筑材料")
        if "收纳" in k:
            return (3, "收纳用品")
        if "水具" in k or "酒具" in k:
            return (3, "厨房厨具")
        if "儿童" in k and ("桌" in k or "椅" in k or "床" in k):
            return (3, "儿童家具")
        if "办公" in k and "家具" in k:
            return (3, "办公家具")
        return (3, "全屋家具")

    # cate5 女装/男装/内衣/配饰
    if any(x in k for x in ["男装", "女装", "童装", "内衣", "美妆", "个护清洁", "男士香水", "彩妆", "控油", "假发", "身体护理", "美颈", "纤体塑形", "手摸", "足膜", "护理除菌", "新品男装", "新品女装"]):
        if "香水" in k or "彩妆" in k or "控油" in k or "假发" in k or "身体护理" in k:
            return (4, "饰品专区")
        return (4, "流行女装") if "女装" in k else (4, "流行男装")

    # cate6 女鞋/男鞋/运动/户外
    if any(x in k for x in ["男鞋", "女鞋", "运动鞋", "健身训练", "运动护具", "轮滑", "滑板", "棋牌麻将", "民俗运动", "便携桌椅床", "滑雪", "流行男鞋", "新品男鞋", "正装鞋", "运动鞋包",
                             "鱼嘴鞋", "马丁靴女", "踝靴女", "松糕鞋女", "坡跟鞋女", "防水台女", "时尚女鞋"]):
        if "女" in k and ("鞋" in k or "靴" in k):
            return (5, "时尚女靴") if "靴" in k else (5, "女休闲鞋")
        if "正装" in k or "商务" in k:
            return (5, "男商务鞋")
        if "运动鞋" in k or "运动包" in k:
            return (5, "运动鞋包")
        if "健身" in k:
            return (5, "健身训练")
        if "轮滑" in k or "滑板" in k or "棋牌" in k or "麻将" in k or "民俗运动" in k:
            return (5, "体育用品")
        if "滑雪" in k or "便携桌椅床" in k:
            return (5, "户外装备")
        return (5, "男休闲鞋")

    # cate7 汽车/珠宝/文玩/箱包
    if any(x in k for x in ["汽车", "汽车用品", "微型车", "小型轿车", "中大型货车", "品牌汽车", "充电桩", "便携充电枪", "交流充电桩", "直流充电桩", "充电桩保护箱", "放电枪", "充电桩挂钩",
                             "钟表", "珠宝", "箱包", "萧邦", "西铁城", "天王手表", "阿玛尼", "珠宝首饰", "功能箱包", "油画", "版画", "水墨画", "书法", "雕塑", "艺术画册", "火机烟具", "礼品"]):
        if "汽车" in k or "车" in k and ("充电桩" in k or "微型" in k or "轿车" in k or "货车" in k):
            return (6, "车载电器") if "充电" in k else (6, "汽车配件")
        if "手表" in k or "萧邦" in k or "西铁城" in k or "天王" in k or "阿玛尼" in k or "珠宝" in k:
            return (6, "钟表专区") if "表" in k else (6, "珠宝首饰")
        if "箱包" in k:
            return (6, "功能箱包")
        if "油画" in k or "版画" in k or "水墨画" in k or "书法" in k or "雕塑" in k or "艺术画册" in k:
            return (6, "古董文玩")
        if "火机" in k or "烟具" in k or "礼品" in k:
            return (6, "潮流女包")  # 或单建 礼品 组，这里并到箱包相关

    # cate8 食品/生鲜/酒类/健康
    if any(x in k for x in ["食品", "酒类", "生鲜", "面", "有机食品", "榴莲", "椰子", "国产水果", "进口水果", "猪肉", "牛肉", "羊肉", "冷鲜肉", "内脏类", "冷藏熟食", "牛排", "牛腩", "鸡翅", "活鲜", "冷冻饮食", "白酒", "进口食品", "休闲食品", "茉莉花茶", "饮料冲调", "咖啡", "奶茶",
                             "中西药品", "营养健康", "缓解疲劳", "营养成分", "玛咖", "滋补养生", "青钱柳", "隐形眼镜", "日抛", "月抛", "半年抛", "润眼液", "眼镜配件", "文学小说", "童书", "教材教辅", "大中专教材", "中小学教辅", "考试用书", "外语学习", "字典词典", "人文图书", "经管励志", "科学技术", "生活类图书", "孕产胎教", "文娱图书", "教育培训", "青少年培训", "语言培训", "大学生培训", "考证培训", "职业技能培训", "邮币"]):
        if "药品" in k or "营养" in k or "缓解疲劳" in k or "玛咖" in k or "滋补" in k or "青钱柳" in k:
            return (7, "营养健康")
        if "隐形眼镜" in k or "日抛" in k or "月抛" in k or "半年抛" in k or "润眼液" in k or "眼镜配件" in k:
            return (7, "保健器械")
        if "文学" in k or "童书" in k or "教材" in k or "教辅" in k or "考试" in k or "外语" in k or "字典" in k or "人文" in k or "经管" in k or "科学" in k or "生活类图书" in k or "孕产胎教" in k or "文娱图书" in k or "培训" in k or "邮币" in k:
            return (7, "营养健康")  # 图书类可单独组，这里暂放
        if "水果" in k or "榴莲" in k or "椰子" in k:
            return (7, "新鲜水果")
        if "肉" in k or "牛排" in k or "牛腩" in k or "鸡翅" in k:
            return (7, "精选肉类")
        if "活鲜" in k or "冷冻" in k:
            return (7, "海鲜水产")
        if "酒" in k or "白酒" in k:
            return (7, "中外名酒")
        if "休闲食品" in k or "进口食品" in k:
            return (7, "休闲食品")
        if "茶" in k or "饮料" in k or "咖啡" in k or "奶茶" in k:
            return (7, "饮料冲调")
        if "面" in k:
            return (7, "粮油调味")
        return (7, "冷饮冻食")

    # cate9 母婴/童装/玩具/宠物
    if any(x in k for x in ["母婴", "玩具", "宠物", "尿裤湿巾", "童车童床", "潮玩", "潮流盲盒", "积木", "益智玩具", "军事积木", "玩具枪", "婴幼童玩具", "毛绒玩具", "娃娃玩具", "早教", "智能玩具", "静态模型", "仿真", "过家家", "遥控电动玩具", "响铃", "安抚玩具", "减压玩具", "跳舞毯", "魔方", "迷宫",
                             "钢琴", "电钢琴", "电子琴", "口琴", "吉他", "教学乐器", "西洋管弦", "民族打击", "民族弹拨", "民族拉弦", "乐器配件", "宠物生活", "成人纸尿裤", "成人拉拉裤", "成人护理垫", "成人纸尿片", "成人吸水巾", "家庭清洁"]):
        if "宠物" in k or "猫" in k or "狗" in k:
            return (8, "宠物日用")
        if "尿裤" in k or "湿巾" in k or "纸尿裤" in k or "拉拉裤" in k or "护理垫" in k:
            return (8, "尿裤湿巾")
        if "童车" in k or "童床" in k:
            return (8, "童车童床")
        if "钢琴" in k or "电子琴" in k or "口琴" in k or "吉他" in k or "乐器" in k:
            return (8, "玩具潮玩")
        if "积木" in k or "盲盒" in k or "潮玩" in k or "玩具枪" in k or "毛绒" in k or "娃娃" in k or "模型" in k or "遥控" in k or "减压" in k or "跳舞毯" in k or "魔方" in k:
            return (8, "玩具潮玩")
        return (8, "婴童洗护")

    # cate10 技能/卡券/潮玩
    if any(x in k for x in ["机票", "酒店", "旅游", "艺术", "礼品鲜花", "安装", "维修", "清洗", "二手", "维修服务", "手机维修", "清洗保养", "特色维修", "二手奢品", "二手苹果", "国内机票", "国际机票", "机票套餐", "旅游景点", "音乐会", "演出票务", "丽人", "养生", "游戏充值", "qq充值", "游戏周边", "酒店预订", "艺术品", "鲜花", "园艺"]):
        if "维修" in k or "清洗" in k or "保养" in k:
            return (9, "家政服务")
        if "二手" in k:
            return (9, "上门回收")
        if "机票" in k or "酒店" in k or "旅游" in k or "景点" in k or "音乐会" in k or "演出" in k:
            return (9, "便民服务")
        if "游戏" in k or "充值" in k:
            return (9, "会员账号")
        if "鲜花" in k or "艺术品" in k or "丽人" in k or "养生" in k:
            return (9, "便民服务")
        return (9, "家政服务")

    return None


def parse_html(html):
    """解析 category-nav.html，返回 list of list of (sec_title, set of items)。"""
    parts = html.split('<div class="panel" id="cate')
    result = []
    for i in range(1, min(len(parts), 11)):
        block = parts[i]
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
            items = set(re.findall(r"<span>([^<]*)</span>", items_html))
            groups.append((title.strip(), items))
        result.append(groups)
    return result


def render_panel(groups):
    """将 (sec_title, set of items) 列表渲染成 HTML 片段。"""
    lines = []
    for title, items in groups:
        items_sorted = sorted(items, key=lambda x: (len(x), x))
        spans = "".join(f"<span>{s}</span>" for s in items_sorted)
        lines.append(f'        <div class="sec-group"><div class="sec-title">{title}</div><div class="sec-items">{spans}</div></div>')
    return "\n".join(lines)


def main():
    keywords = [ln.strip() for ln in JD_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
    html = HTML_FILE.read_text(encoding="utf-8")
    panels = parse_html(html)

    # 为每个 (cate_idx, sec_title) 收集要添加的关键字（去重、差额）
    to_add = defaultdict(set)  # (cate_idx, sec_title) -> set of kw
    for kw in keywords:
        if "  " in kw:
            for part in kw.split():
                part = part.strip()
                if part:
                    res = classify_keyword(part)
                    if res:
                        to_add[res].add(part)
        else:
            res = classify_keyword(kw)
            if res:
                to_add[res].add(kw)

    # 合并到现有 panels
    for (cate_idx, sec_title), kws in to_add.items():
        if cate_idx >= len(panels):
            continue
        found = False
        for i, (title, items) in enumerate(panels[cate_idx]):
            if title == sec_title:
                items.update(kws)
                found = True
                break
        if not found:
            panels[cate_idx].append((sec_title, set(kws)))

    # 重新生成 HTML：替换每个 panel 的 sec-groups 部分
    parts = html.split('<div class="panel" id="cate')
    new_html_parts = [parts[0]]
    for i in range(1, min(len(parts), 11)):
        block = parts[i]
        # block 形如 "1">\n 或 "10">\n
        idx_q = block.find('">')
        prefix_len = idx_q + 2 if idx_q != -1 else 3
        if len(block) < prefix_len:
            new_html_parts.append('<div class="panel" id="cate' + block)
            continue
        idx_placeholder = block.find('<div class="bottom-placeholder')
        if idx_placeholder == -1:
            tail = ""
            body_end = len(block)
        else:
            tail = block[idx_placeholder:]
            body_end = idx_placeholder
        # 从 prefix_len 到 body_end 是原来的 sec-groups，替换为 render_panel
        if i - 1 < len(panels):
            new_body = render_panel(panels[i - 1])
        else:
            new_body = block[prefix_len:body_end].strip()
        new_block = block[:prefix_len] + "\n" + new_body + "\n" + tail
        new_html_parts.append('<div class="panel" id="cate' + new_block)
    new_html = "".join(new_html_parts)
    if len(parts) > len(new_html_parts):
        new_html += "".join(parts[len(new_html_parts):])
    HTML_FILE.write_text(new_html, encoding="utf-8")
    print(f"已差额补全到 {HTML_FILE}，共处理 {len(keywords)} 个京东关键字。")


if __name__ == "__main__":
    main()
