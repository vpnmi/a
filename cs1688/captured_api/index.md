# 抓包业务 API 请求结果索引

offerId=951787412622, sellerMemberId=b2b-2551014980ay6rf

| 序号 | 简短名 | 接口 | 状态码 | 文件 | 摘要 |
|------|--------|------|--------|------|------|
| 1 | detail_html | GET detail.1688.com/offer/{id}.html | 200 | 01_detail_html.json | HTML 已存 01_detail_html.html |
| 2 | mtop_offerdetail_cert | mtop.1688.mmga.offerdetail.service | 200 | 02_mtop_offerdetail_cert.json | ['SUCCESS::调用成功'] |
| 3 | mtop_offerdetail_saleRank | mtop.1688.mmga.offerdetail.service | 200 | 03_mtop_offerdetail_saleRank.json | ['SUCCESS::调用成功'] |
| 4 | mtop_shop_data | mtop.1688.shop.data.get | 200 | 04_mtop_shop_data.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数dataTy |
| 5 | mtop_freight | mtop.1688.freightinfoservice.getfreighti | 200 | 05_mtop_freight.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数sendAd |
| 6 | mtop_dsr | mtop.1688.trade.service.mtoprateservice. | 200 | 06_mtop_dsr.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数scene' |
| 7 | mtop_favorite | mtop.com.alibaba.china.buy.service.favor | 200 | 07_mtop_favorite.json | ['FAIL_SYS_API_NOT_FOUNDED::请求API不存在'] |
| 8 | mtop_live | mtop.alibaba.wireless.live.offer.getlive | 200 | 08_mtop_live.json | ['SUCCESS::调用成功'] |
| 9 | mtop_distribute_tag | mtop.alibaba.cbu.distribute.distributeof | 200 | 09_mtop_distribute_tag.json | ['FAIL_SYS_API_NOT_FOUNDED::请求API不存在'] |
| 10 | mtop_proxy_advice | mtop.alibaba.cbu.distribute.proxyadvice. | 200 | 10_mtop_proxy_advice.json | ['SUCCESS::调用成功'] |
| 11 | mtop_offer_creation | mtop.1688.new.find.factory.ic.buyer.offe | 200 | 11_mtop_offer_creation.json | ['SUCCESS::调用成功'] |
| 12 | mtop_placement | mtop.1688.pc.plugin.placement.decision.b | 200 | 12_mtop_placement.json | ['EXCEPTION::内部异常'] |
| 13 | mtop_distribution_shop | mtop.com.alibaba.cbu.distribution.shop.q | 200 | 13_mtop_distribution_shop.json | ['SUCCESS::调用成功'] |
| 14 | mtop_widget | mtop.taobao.widgetservice.getjsoncompone | 200 | 14_mtop_widget.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数method |
| 15 | mtop_widget_login | mtop.taobao.widgetservice.getjsoncompone | 200 | 15_mtop_widget_login.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数method |
| 16 | mtop_ltpp | mtop.cbu.user.undertake.common.ltpp | 200 | 16_mtop_ltpp.json | ['FAIL_SYS_BIZPARAM_MISSED::缺少业务参数params |

后面可逐个打开 JSON 看内容，有用的留下、无用的忽略或删。
