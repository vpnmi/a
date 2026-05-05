<template>
  <WbPageHeader title="市场营销与推广" subtitle="WB 广告 / 预算 / 统计 / 促销日历 / 价格折扣">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="refreshAll">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。广告/统计/搜索接口需要 Token 含 "Promotion(Продвижение)" 权限;价格折扣需 "Prices and Discounts" 权限。</span>
  </div>

  <!-- KPI 总览 -->
  <div class="wb-stat-grid" v-if="shop.currentSid">
    <WbStatCard
      label="账户余额"
      :value="balance.balance"
      unit="₽"
      icon="rub"
      tone="success"
      :formatter="fmtRub"
      :hint="balance.bonus != null ? ('奖励金 ' + fmtRub(balance.bonus) + ' ₽') : '—'"
    />
    <WbStatCard label="进行中广告" :value="counts.active" icon="bullhorn" tone="info" :hint="`暂停 ${counts.paused} · 已完 ${counts.done}`" />
    <WbStatCard label="待发布促销" :value="promoCalendar.length" icon="calendar" tone="warning" hint="点促销 Tab 提交商品" />
    <WbStatCard label="价格异常(隔离)" :value="quarantine.length" icon="exclamation-triangle" tone="danger" hint="前往价格 Tab 处理" />
  </div>

  <div class="wb-tabs">
    <button class="wb-tab" :class="{ 'is-active': tab === 'adverts' }" @click="switchTab('adverts')">
      <i class="fa fa-bullhorn" style="margin-right: 4px;"></i> 广告管理
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'finance' }" @click="switchTab('finance')">
      <i class="fa fa-money" style="margin-right: 4px;"></i> 财务流水
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'stats' }" @click="switchTab('stats')">
      <i class="fa fa-line-chart" style="margin-right: 4px;"></i> 广告统计
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'calendar' }" @click="switchTab('calendar')">
      <i class="fa fa-calendar" style="margin-right: 4px;"></i> 促销日历
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'prices' }" @click="switchTab('prices')">
      <i class="fa fa-tags" style="margin-right: 4px;"></i> 价格折扣
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'search' }" @click="switchTab('search')">
      <i class="fa fa-search" style="margin-right: 4px;"></i> 搜索加速
    </button>
  </div>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-bottom: 10px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <!-- ========== 广告管理 ========== -->
  <div v-if="tab === 'adverts'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">状态</label>
          <select v-model="adv.filterStatus" class="wb-input" style="width: 130px;" @change="loadAdverts">
            <option value="">全部</option>
            <option :value="9">运行中</option>
            <option :value="11">暂停</option>
            <option :value="7">结束</option>
            <option :value="8">拒绝</option>
            <option :value="4">已提交</option>
          </select>
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">类型</label>
          <select v-model="adv.filterType" class="wb-input" style="width: 130px;" @change="loadAdverts">
            <option value="">全部</option>
            <option :value="8">自动</option>
            <option :value="9">搜索+目录</option>
            <option :value="6">搜索</option>
            <option :value="7">目录</option>
          </select>
        </div>
        <div class="wb-toolbar-grow"></div>
        <div class="wb-toolbar-group">
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="loadAdverts">查询</button>
        </div>
      </div>
    </WbCard>

    <WbCard body-class="wb-card-body--flush" style="margin-top: 10px;">
      <WbEmpty v-if="!loading && !adv.items.length" icon="bullhorn" title="暂无广告" desc="在此店铺还没创建任何广告" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th style="width: 100px;">ID</th>
            <th>名称 / 类型</th>
            <th style="width: 110px;">状态</th>
            <th style="width: 110px;">CPM ₽</th>
            <th style="width: 140px;">预算 ₽</th>
            <th style="width: 100px;">商品数</th>
            <th style="width: 280px; text-align: right;">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in adv.items" :key="a.advertId">
            <td class="mono"><strong>{{ a.advertId }}</strong></td>
            <td>
              <div style="font-weight: 500;">{{ a.name || "—" }}</div>
              <div class="small text-muted">{{ advTypeLabel(a.type) }}</div>
            </td>
            <td>
              <span class="wb-badge" :class="advStatusBadge(a.status)">{{ advStatusLabel(a.status) }}</span>
            </td>
            <td><span class="mono">{{ a.cpm || "—" }}</span></td>
            <td><span class="mono">{{ fmtRub(a.dailyBudget) || "—" }}</span></td>
            <td>{{ (a.nms || a.params || []).length }}</td>
            <td style="text-align: right;">
              <button v-if="a.status === 11 || a.status === 4" class="wb-btn wb-btn--ghost wb-btn--sm" title="启动" @click="ctrlAdvert(a, 'start')">
                <i class="fa fa-play" style="color: var(--wb2-success);"></i>
              </button>
              <button v-if="a.status === 9" class="wb-btn wb-btn--ghost wb-btn--sm" title="暂停" @click="ctrlAdvert(a, 'pause')">
                <i class="fa fa-pause" style="color: var(--wb2-warning);"></i>
              </button>
              <button v-if="a.status === 9 || a.status === 11" class="wb-btn wb-btn--ghost wb-btn--sm" title="结束" @click="ctrlAdvert(a, 'stop')">
                <i class="fa fa-stop" style="color: var(--wb2-danger);"></i>
              </button>
              <button class="wb-btn wb-btn--ghost wb-btn--sm" title="改 CPM" @click="openCpmDialog(a)">
                <i class="fa fa-rub"></i>
              </button>
              <button class="wb-btn wb-btn--ghost wb-btn--sm" title="充值" @click="openDepositDialog(a)">
                <i class="fa fa-plus-circle"></i>
              </button>
              <button class="wb-btn wb-btn--ghost wb-btn--sm" title="查看统计" @click="loadAdvStats(a)">
                <i class="fa fa-bar-chart"></i>
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </WbCard>

    <p class="small text-muted" style="margin-top: 10px; text-align: center;">
      <i class="fa fa-info-circle"></i>
      状态码:4=已提交 · 7=结束 · 8=拒绝 · 9=进行中 · 11=暂停。类型:6=搜索 · 7=目录 · 8=自动 · 9=搜索+目录。
    </p>
  </div>

  <!-- ========== 财务流水 ========== -->
  <div v-else-if="tab === 'finance'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">起始</label>
          <input type="date" v-model="fin.from" class="wb-input" />
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">结束</label>
          <input type="date" v-model="fin.to" class="wb-input" />
        </div>
        <div class="wb-toolbar-grow"></div>
        <div class="wb-toolbar-group">
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="loadFinance">查询</button>
        </div>
      </div>
    </WbCard>

    <div class="wb-promo-grid" style="margin-top: 12px;">
      <WbCard title="充值记录" body-class="wb-card-body--flush">
        <WbEmpty v-if="!fin.payments.length" icon="money" title="无充值记录" />
        <table v-else class="wb-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>金额 ₽</th>
              <th>类型</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(p, i) in fin.payments" :key="i">
              <td class="small">{{ fmtTime(p.date) }}</td>
              <td class="mono">{{ fmtRub(p.sum) }}</td>
              <td class="small text-muted">{{ p.type || "—" }}</td>
            </tr>
          </tbody>
        </table>
      </WbCard>

      <WbCard title="扣费明细" body-class="wb-card-body--flush">
        <WbEmpty v-if="!fin.upd.length" icon="minus-circle" title="无扣费记录" />
        <table v-else class="wb-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>广告</th>
              <th>金额 ₽</th>
              <th>商品</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(u, i) in fin.upd" :key="i">
              <td class="small">{{ fmtTime(u.updTime || u.date) }}</td>
              <td class="mono">{{ u.advertId || "—" }}</td>
              <td class="mono">{{ fmtRub(u.updSum || u.sum) }}</td>
              <td class="mono small">{{ u.nmId || u.sku || "—" }}</td>
            </tr>
          </tbody>
        </table>
      </WbCard>
    </div>
  </div>

  <!-- ========== 广告统计 ========== -->
  <div v-else-if="tab === 'stats'">
    <WbCard title="按广告拉 fullstats">
      <p class="small text-muted">
        WB 对 <code class="mono">/adv/v2/fullstats</code> 限流 1 请求/分钟。勾选广告后点"拉统计"批量查询近期数据。
      </p>
      <div style="display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap;">
        <select v-model="stats.selectedId" class="wb-input" style="max-width: 380px;">
          <option value="">选择广告</option>
          <option v-for="a in adv.items" :key="a.advertId" :value="a.advertId">
            #{{ a.advertId }} · {{ a.name }}
          </option>
        </select>
        <button class="wb-btn wb-btn--primary" :disabled="!stats.selectedId || stats.loading" @click="fetchFullStats">
          <i class="fa" :class="stats.loading ? 'fa-spinner fa-spin' : 'fa-play'"></i>
          拉统计
        </button>
        <button class="wb-btn wb-btn--default" :disabled="!stats.selectedId" @click="fetchKeywordsDaily">
          <i class="fa fa-search"></i>
          按词统计(近 7 天)
        </button>
      </div>
    </WbCard>

    <WbCard v-if="stats.daily.length" title="日度趋势" style="margin-top: 12px;">
      <WbChart :option="trendChartOption" :height="280" />
    </WbCard>

    <WbCard v-if="stats.daily.length" title="按日明细" body-class="wb-card-body--flush" style="margin-top: 12px;">
      <table class="wb-table">
        <thead>
          <tr>
            <th>日期</th>
            <th>展示</th>
            <th>点击</th>
            <th>CTR</th>
            <th>CPC ₽</th>
            <th>花费 ₽</th>
            <th>订单</th>
            <th>成交 ₽</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(d, i) in stats.daily" :key="i">
            <td class="small">{{ d.date }}</td>
            <td class="mono">{{ fmtNum(d.views) }}</td>
            <td class="mono">{{ fmtNum(d.clicks) }}</td>
            <td><span class="mono">{{ d.ctr ? d.ctr.toFixed(2) + "%" : "—" }}</span></td>
            <td class="mono">{{ d.cpc ? d.cpc.toFixed(2) : "—" }}</td>
            <td class="mono">{{ fmtRub(d.sum) }}</td>
            <td class="mono">{{ fmtNum(d.orders) }}</td>
            <td class="mono">{{ fmtRub(d.sum_price) }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>

    <WbCard v-if="stats.keywords.length" title="关键词表现" body-class="wb-card-body--flush" style="margin-top: 12px;">
      <table class="wb-table">
        <thead>
          <tr>
            <th>日期</th>
            <th>关键词</th>
            <th>展示</th>
            <th>点击</th>
            <th>花费 ₽</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(k, i) in stats.keywords" :key="i">
            <td class="small">{{ k.date }}</td>
            <td>{{ k.keyword }}</td>
            <td class="mono">{{ fmtNum(k.views) }}</td>
            <td class="mono">{{ fmtNum(k.clicks) }}</td>
            <td class="mono">{{ fmtRub(k.sum) }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- ========== 促销日历 ========== -->
  <div v-else-if="tab === 'calendar'">
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loading && !promoCalendar.length" icon="calendar" title="暂无未来促销" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th style="width: 80px;">ID</th>
            <th>名称</th>
            <th>类型</th>
            <th>开始</th>
            <th>结束</th>
            <th style="width: 150px; text-align: right;">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in promoCalendar" :key="p.id">
            <td class="mono">{{ p.id }}</td>
            <td><strong>{{ p.name }}</strong></td>
            <td class="small text-muted">{{ p.type || "—" }}</td>
            <td class="small">{{ fmtTime(p.startDateTime) }}</td>
            <td class="small">{{ fmtTime(p.endDateTime) }}</td>
            <td style="text-align: right;">
              <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="loadPromoNomenclatures(p)">
                <i class="fa fa-list"></i> 可参与商品
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </WbCard>

    <WbCard v-if="promoNoms.items.length" :title="`促销 #${promoNoms.promoId} 可参与商品`" body-class="wb-card-body--flush" style="margin-top: 12px;">
      <template #extra>
        <button class="wb-btn wb-btn--primary wb-btn--sm" :disabled="!promoNoms.selected.size || uploading" @click="submitPromoNoms">
          <i class="fa" :class="uploading ? 'fa-spinner fa-spin' : 'fa-upload'"></i>
          提交 {{ promoNoms.selected.size }} 件参与
        </button>
      </template>
      <table class="wb-table">
        <thead>
          <tr>
            <th style="width: 40px;"></th>
            <th>nm ID</th>
            <th>当前价</th>
            <th>促销价</th>
            <th style="width: 130px;">折扣 (%)</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(n, i) in promoNoms.items" :key="i">
            <td><input type="checkbox" :checked="promoNoms.selected.has(n.id)" @change="togglePromoNom(n.id)" /></td>
            <td class="mono">{{ n.id }}</td>
            <td class="mono">{{ fmtRub(n.price) }}</td>
            <td class="mono">{{ fmtRub(n.planedNmInActionPrice) }}</td>
            <td>
              <input type="number" min="0" max="90" v-model.number="n._discount" class="wb-input" style="max-width: 100px;" />
            </td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- ========== 价格折扣 ========== -->
  <div v-else-if="tab === 'prices'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">nm 过滤</label>
          <input v-model="prices.filterNmId" class="wb-input" style="width: 160px;" @keyup.enter="loadPrices" />
        </div>
        <div class="wb-toolbar-grow"></div>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="prices.showUpload = true">
          <i class="fa fa-upload"></i> 批量设置
        </button>
        <button class="wb-btn wb-btn--primary wb-btn--sm" @click="loadPrices">查询</button>
      </div>
    </WbCard>

    <WbCard v-if="quarantine.length" title="⚠ 价格异常隔离" style="margin-top: 12px;" body-class="wb-card-body--flush">
      <table class="wb-table">
        <thead>
          <tr><th>nm ID</th><th>当前价</th><th>异常原因</th></tr>
        </thead>
        <tbody>
          <tr v-for="(q, i) in quarantine" :key="i">
            <td class="mono">{{ q.nmID }}</td>
            <td class="mono">{{ fmtRub(q.price) }}</td>
            <td class="small text-muted">{{ q.reason || "未知" }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>

    <WbCard body-class="wb-card-body--flush" style="margin-top: 12px;">
      <WbEmpty v-if="!loading && !prices.items.length" icon="tags" title="暂无商品" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>nm ID</th>
            <th>售价 ₽</th>
            <th>折扣 %</th>
            <th>Club 折扣 %</th>
            <th>vendorCode</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(p, i) in prices.items" :key="i">
            <td class="mono">{{ p.nmID }}</td>
            <td class="mono">{{ fmtRub((p.sizes || [])[0] && (p.sizes[0].price || p.sizes[0].discountedPrice)) }}</td>
            <td class="mono">{{ p.discount ?? "—" }}</td>
            <td class="mono">{{ p.clubDiscount ?? "—" }}</td>
            <td class="small text-muted">{{ p.vendorCode || "—" }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- ========== 搜索加速 ========== -->
  <div v-else-if="tab === 'search'">
    <WbCard title="固定关键词 (Search Boost)">
      <p class="small text-muted">
        固定关键词:在 type=6 搜索广告或 type=9 搜索+目录广告上强制展示指定词。
      </p>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px;">
        <label class="wb-label" style="margin: 0;">广告 ID</label>
        <input v-model="search.id" class="wb-input" style="width: 140px;" placeholder="advert id" />
        <label class="wb-label" style="margin: 0;">状态</label>
        <select v-model="search.fixed" class="wb-input" style="width: 120px;">
          <option :value="true">启用</option>
          <option :value="false">停用</option>
        </select>
        <button class="wb-btn wb-btn--primary wb-btn--sm" :disabled="!search.id" @click="toggleSearchFixed">
          <i class="fa fa-check"></i> 应用
        </button>
      </div>
      <div style="margin-top: 14px;">
        <label class="wb-label">关键词(每行一个)</label>
        <textarea v-model="search.pluseText" class="wb-input" rows="4" placeholder="连衣裙&#10;夏装&#10;女士法式"></textarea>
        <button class="wb-btn wb-btn--default wb-btn--sm" style="margin-top: 8px;" :disabled="!search.id" @click="submitSearchPlus">
          <i class="fa fa-save"></i> 保存固定词
        </button>
      </div>
    </WbCard>

    <WbCard title="负向词" style="margin-top: 12px;">
      <p class="small text-muted">排除不相关流量,提升投放精度。</p>
      <label class="wb-label" style="margin-top: 10px;">负向词(每行一个)</label>
      <textarea v-model="search.excludedText" class="wb-input" rows="4"></textarea>
      <div style="display: flex; gap: 8px; margin-top: 8px;">
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!search.id" @click="submitExcluded('search')">
          <i class="fa fa-ban"></i> 搜索负向词
        </button>
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!search.id" @click="submitExcluded('auto')">
          <i class="fa fa-ban"></i> 自动广告负向词
        </button>
      </div>
    </WbCard>
  </div>

  <!-- ========== CPM 修改对话框 ========== -->
  <div v-if="cpmDlg.open" class="wb-modal-overlay" @click.self="cpmDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>修改 CPM · 广告 #{{ cpmDlg.advertId }}</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="cpmDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <label class="wb-label">新 CPM (₽)</label>
        <input v-model.number="cpmDlg.cpm" type="number" min="1" class="wb-input" />
        <label class="wb-label" style="margin-top: 10px;">类型 (WB 官方类型码)</label>
        <input v-model.number="cpmDlg.type" type="number" class="wb-input" />
        <p class="small text-muted" style="margin-top: 6px;">
          常见:6=搜索 7=目录 8=自动 9=搜索+目录
        </p>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="cpmDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching || !cpmDlg.cpm" @click="submitCpm">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-check'"></i> 提交
        </button>
      </footer>
    </div>
  </div>

  <!-- ========== 充值对话框 ========== -->
  <div v-if="depositDlg.open" class="wb-modal-overlay" @click.self="depositDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>广告充值 · #{{ depositDlg.advertId }}</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="depositDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <label class="wb-label">金额 (₽, ≥ 500)</label>
        <input v-model.number="depositDlg.sum" type="number" min="500" step="100" class="wb-input" />
        <label class="wb-label" style="margin-top: 10px;">资金来源</label>
        <select v-model.number="depositDlg.type" class="wb-input">
          <option :value="0">Баланс (钱包)</option>
          <option :value="1">Расчёт (账户)</option>
          <option :value="3">Бонус (奖励金)</option>
        </select>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="depositDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching || !depositDlg.sum || depositDlg.sum < 500" @click="submitDeposit">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-plus'"></i> 充值
        </button>
      </footer>
    </div>
  </div>

  <!-- ========== 价格批量设置对话框 ========== -->
  <div v-if="prices.showUpload" class="wb-modal-overlay" @click.self="prices.showUpload = false">
    <div class="wb-modal" style="width: min(620px, 100%);">
      <header class="wb-modal-head">
        <h3>批量设置价格 / 折扣</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="prices.showUpload = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">每行一条,格式 <code class="mono">nmID 价格 折扣%</code>,用空格或制表符分隔。折扣可留空。</p>
        <textarea v-model="prices.uploadRaw" class="wb-input mono" rows="10" placeholder="304112345 1200 15&#10;304112346 890" />
        <label class="small" style="margin-top: 10px; display: inline-flex; gap: 4px;">
          <input type="checkbox" v-model="prices.uploadClub" /> 作为 WB Club 折扣(clubDiscount)
        </label>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="prices.showUpload = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching" @click="submitPriceUpload">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-upload'"></i> 提交
        </button>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbStatCard from "../../components/WbStatCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";
import WbChart from "../../components/WbChart.vue";

const shop = useShopStore();

const tab = ref("adverts");
const loading = ref(false);
const batching = ref(false);
const uploading = ref(false);
const msg = ref(null);

// KPI
const balance = reactive({ balance: 0, bonus: 0, net: 0 });
const counts = reactive({ active: 0, paused: 0, done: 0 });

// Adverts
const adv = reactive({
  items: [],
  filterStatus: "",
  filterType: "",
  rawCounts: null,
});

// Finance
const fin = reactive({
  from: "",
  to: "",
  payments: [],
  upd: [],
});

// Stats
const stats = reactive({
  selectedId: "",
  loading: false,
  daily: [],
  keywords: [],
});

// Promo Calendar
const promoCalendar = ref([]);
const promoNoms = reactive({ promoId: "", items: [], selected: new Set() });

// Prices
const prices = reactive({
  items: [],
  filterNmId: "",
  showUpload: false,
  uploadRaw: "",
  uploadClub: false,
});
const quarantine = ref([]);

// Search
const search = reactive({
  id: "",
  fixed: true,
  pluseText: "",
  excludedText: "",
});

// 对话框
const cpmDlg = reactive({ open: false, advertId: 0, cpm: 100, type: 8 });
const depositDlg = reactive({ open: false, advertId: 0, sum: 500, type: 0 });

function fmtRub(n) {
  if (n == null || n === "") return "—";
  const x = Number(n);
  if (!isFinite(x)) return String(n);
  return Math.round(x).toLocaleString("ru-RU");
}
function fmtNum(n) {
  if (n == null) return "—";
  const x = Number(n);
  return isFinite(x) ? x.toLocaleString() : String(n);
}
function fmtTime(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t);
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch (e) {
    return String(t);
  }
}

function advTypeLabel(t) {
  return { 4: "媒体", 5: "Banner", 6: "搜索", 7: "目录", 8: "自动", 9: "搜索+目录" }[t] || `#${t}`;
}
function advStatusLabel(s) {
  return { 4: "已提交", 7: "结束", 8: "拒绝", 9: "进行中", 11: "暂停" }[s] || `#${s}`;
}
function advStatusBadge(s) {
  if (s === 9) return "wb-badge--success";
  if (s === 11) return "wb-badge--warning";
  if (s === 7 || s === 8) return "wb-badge--danger";
  if (s === 4) return "wb-badge--info";
  return "";
}

const trendChartOption = computed(() => ({
  tooltip: { trigger: "axis", backgroundColor: "#fff", borderColor: "#e6e8ef", textStyle: { color: "#111827", fontSize: 12 }, axisPointer: { type: "cross" } },
  legend: { data: ["展示", "点击", "花费 ₽"], right: 10, top: 0, textStyle: { color: "#6b7280" } },
  grid: { left: 52, right: 52, top: 32, bottom: 36 },
  xAxis: { type: "category", data: stats.daily.map((d) => d.date), axisLine: { lineStyle: { color: "#e6e8ef" } }, axisLabel: { color: "#9ca3af", fontSize: 11 } },
  yAxis: [
    { type: "value", name: "量", splitLine: { lineStyle: { color: "#eef0f5" } }, axisLabel: { color: "#9ca3af", fontSize: 11 } },
    { type: "value", name: "₽", splitLine: { show: false }, axisLabel: { color: "#9ca3af", fontSize: 11 } },
  ],
  series: [
    { name: "展示", type: "line", smooth: true, itemStyle: { color: "#6d5bff" }, data: stats.daily.map((d) => d.views) },
    { name: "点击", type: "line", smooth: true, itemStyle: { color: "#16a34a" }, data: stats.daily.map((d) => d.clicks) },
    { name: "花费 ₽", type: "bar", yAxisIndex: 1, itemStyle: { color: "#f59e0b", borderRadius: [4, 4, 0, 0] }, barWidth: 12, data: stats.daily.map((d) => d.sum) },
  ],
}));

async function refreshCounts() {
  if (!shop.currentSid) return;
  try {
    const bRes = await http.get("/api/wb/promo/balance", { query: { seller_sid: shop.currentSid } });
    if (bRes.ok) {
      balance.balance = bRes.data.balance ?? 0;
      balance.bonus = bRes.data.bonus ?? 0;
      balance.net = bRes.data.net ?? 0;
    }
    const cRes = await http.get("/api/wb/promo/adv/count", { query: { seller_sid: shop.currentSid } });
    if (cRes.ok) {
      adv.rawCounts = cRes.data;
      let active = 0, paused = 0, done = 0;
      const groups = cRes.data.adverts || cRes.data.data || [];
      (Array.isArray(groups) ? groups : []).forEach((g) => {
        const st = g.status;
        const cnt = Number(g.count) || 0;
        if (st === 9) active += cnt;
        else if (st === 11) paused += cnt;
        else if (st === 7 || st === 8) done += cnt;
      });
      counts.active = active; counts.paused = paused; counts.done = done;
    }
  } catch (e) {}
}

function allAdvIds() {
  const groups = adv.rawCounts && (adv.rawCounts.adverts || adv.rawCounts.data) || [];
  const ids = [];
  (Array.isArray(groups) ? groups : []).forEach((g) => {
    (g.advert_list || g.adverts || []).forEach((a) => {
      const id = a.advertId || a.id;
      if (id && !ids.includes(id)) ids.push(id);
    });
  });
  return ids;
}

async function loadAdverts() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    if (!adv.rawCounts) await refreshCounts();
    const ids = allAdvIds().slice(0, 50);
    if (!ids.length) {
      adv.items = [];
      return;
    }
    const payload = { seller_sid: shop.currentSid, ids };
    if (adv.filterStatus !== "") payload.status = Number(adv.filterStatus);
    if (adv.filterType !== "") payload.type = Number(adv.filterType);
    const data = await http.post("/api/wb/promo/adv/adverts", payload);
    if (!data.ok) throw new Error(data.error || "加载失败");
    adv.items = Array.isArray(data.data) ? data.data : (data.data.adverts || data.data.data || []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    adv.items = [];
  } finally {
    loading.value = false;
  }
}

async function ctrlAdvert(a, action) {
  const actionLabel = { start: "启动", pause: "暂停", stop: "结束", delete: "删除" }[action];
  if (!confirm(`确认${actionLabel}广告 #${a.advertId}?`)) return;
  try {
    const data = await http.get(`/api/wb/promo/adv/${action}`, {
      query: { seller_sid: shop.currentSid, id: a.advertId },
    });
    if (!data.ok) throw new Error(data.error || "操作失败");
    msg.value = { err: false, text: `广告 ${a.advertId} 已${actionLabel}` };
    await loadAdverts();
  } catch (e) {
    msg.value = { err: true, text: e.message || "操作失败" };
  }
}

function openCpmDialog(a) {
  cpmDlg.advertId = a.advertId;
  cpmDlg.cpm = a.cpm || 100;
  cpmDlg.type = a.type || 8;
  cpmDlg.open = true;
}
async function submitCpm() {
  batching.value = true;
  try {
    const data = await http.post("/api/wb/promo/adv/cpm", {
      seller_sid: shop.currentSid,
      advertId: cpmDlg.advertId,
      type: cpmDlg.type,
      cpm: cpmDlg.cpm,
    });
    if (!data.ok) throw new Error(data.error || "改价失败");
    msg.value = { err: false, text: `广告 #${cpmDlg.advertId} CPM 已更新` };
    cpmDlg.open = false;
    await loadAdverts();
  } catch (e) {
    msg.value = { err: true, text: e.message || "改价失败" };
  } finally {
    batching.value = false;
  }
}

function openDepositDialog(a) {
  depositDlg.advertId = a.advertId;
  depositDlg.sum = 500;
  depositDlg.type = 0;
  depositDlg.open = true;
}
async function submitDeposit() {
  batching.value = true;
  try {
    const data = await http.post("/api/wb/promo/budget/deposit", {
      seller_sid: shop.currentSid,
      id: depositDlg.advertId,
      sum: depositDlg.sum,
      type: depositDlg.type,
    });
    if (!data.ok) throw new Error(data.error || "充值失败");
    msg.value = { err: false, text: `广告 #${depositDlg.advertId} 已充值 ${depositDlg.sum}₽` };
    depositDlg.open = false;
    await refreshCounts();
  } catch (e) {
    msg.value = { err: true, text: e.message || "充值失败" };
  } finally {
    batching.value = false;
  }
}

async function loadAdvStats(a) {
  stats.selectedId = a.advertId;
  tab.value = "stats";
}

async function fetchFullStats() {
  if (!stats.selectedId) return;
  stats.loading = true;
  msg.value = null;
  try {
    const today = new Date();
    const dates = [];
    for (let i = 6; i >= 0; i--) {
      const d = new Date(today);
      d.setDate(today.getDate() - i);
      dates.push(d.toISOString().slice(0, 10));
    }
    const data = await http.post("/api/wb/promo/stats/fullstats", {
      seller_sid: shop.currentSid,
      items: [{ id: Number(stats.selectedId), dates }],
    });
    if (!data.ok) throw new Error(data.error || "统计查询失败(可能 1/min 限流)");
    const inner = Array.isArray(data.data) ? data.data : (data.data.data || []);
    const first = inner[0] || {};
    const days = first.days || [];
    stats.daily = days.map((d) => ({
      date: (d.date || "").slice(0, 10),
      views: Number(d.views || 0),
      clicks: Number(d.clicks || 0),
      ctr: Number(d.ctr || 0),
      cpc: Number(d.cpc || 0),
      sum: Number(d.sum || 0),
      orders: Number(d.orders || 0),
      sum_price: Number(d.sum_price || 0),
    }));
  } catch (e) {
    msg.value = { err: true, text: e.message };
  } finally {
    stats.loading = false;
  }
}

async function fetchKeywordsDaily() {
  if (!stats.selectedId) return;
  try {
    const to = new Date().toISOString().slice(0, 10);
    const d = new Date(); d.setDate(d.getDate() - 6);
    const from = d.toISOString().slice(0, 10);
    const data = await http.get("/api/wb/promo/stats/keywords", {
      query: { seller_sid: shop.currentSid, id: stats.selectedId, from, to },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data.keywords || data.data.data || [];
    stats.keywords = Array.isArray(inner) ? inner.map((k) => ({
      date: (k.date || "").slice(0, 10),
      keyword: k.keyword,
      views: Number(k.views || 0),
      clicks: Number(k.clicks || 0),
      sum: Number(k.sum || 0),
    })) : [];
  } catch (e) {
    msg.value = { err: true, text: e.message };
  }
}

// ---- Finance ----
async function loadFinance() {
  if (!shop.currentSid) return;
  if (!fin.from || !fin.to) {
    const to = new Date();
    const from = new Date(); from.setDate(from.getDate() - 29);
    fin.from = fin.from || from.toISOString().slice(0, 10);
    fin.to = fin.to || to.toISOString().slice(0, 10);
  }
  loading.value = true;
  try {
    const [p, u] = await Promise.all([
      http.get("/api/wb/promo/payments", { query: { seller_sid: shop.currentSid, from: fin.from, to: fin.to } }),
      http.get("/api/wb/promo/upd", { query: { seller_sid: shop.currentSid, from: fin.from, to: fin.to } }),
    ]);
    fin.payments = Array.isArray(p.data) ? p.data : (p.data.payments || p.data.data || []);
    fin.upd = Array.isArray(u.data) ? u.data : (u.data.upd || u.data.data || []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
  } finally {
    loading.value = false;
  }
}

// ---- Promo Calendar ----
async function loadCalendar() {
  if (!shop.currentSid) return;
  loading.value = true;
  try {
    const today = new Date().toISOString();
    const later = new Date(Date.now() + 60 * 86400 * 1000).toISOString();
    const data = await http.get("/api/wb/promo/calendar/list", {
      query: { seller_sid: shop.currentSid, startDateTime: today, endDateTime: later, limit: 200 },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data.promotions || data.data.data || data.data || [];
    promoCalendar.value = Array.isArray(inner) ? inner : [];
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    promoCalendar.value = [];
  } finally {
    loading.value = false;
  }
}

async function loadPromoNomenclatures(p) {
  promoNoms.promoId = p.id;
  promoNoms.items = [];
  promoNoms.selected = new Set();
  try {
    const data = await http.get("/api/wb/promo/calendar/nomenclatures", {
      query: { seller_sid: shop.currentSid, promotionID: p.id, limit: 200 },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data.nomenclatures || data.data.data || data.data || [];
    promoNoms.items = (Array.isArray(inner) ? inner : []).map((n) => ({
      ...n,
      id: n.id || n.nmID,
      _discount: 15,
    }));
  } catch (e) {
    msg.value = { err: true, text: e.message };
  }
}
function togglePromoNom(id) {
  const s = new Set(promoNoms.selected);
  if (s.has(id)) s.delete(id); else s.add(id);
  promoNoms.selected = s;
}
async function submitPromoNoms() {
  if (!promoNoms.selected.size) return;
  uploading.value = true;
  try {
    const payload = {
      seller_sid: shop.currentSid,
      id: Number(promoNoms.promoId),
      nomenclatures: promoNoms.items
        .filter((n) => promoNoms.selected.has(n.id))
        .map((n) => ({
          id: n.id,
          price: Number(n.price),
          discountOnPromo: Number(n._discount) || 0,
        })),
    };
    const data = await http.post("/api/wb/promo/calendar/upload", payload);
    if (!data.ok) throw new Error(data.error || "提交失败");
    msg.value = { err: false, text: `已提交 ${payload.nomenclatures.length} 件到促销 #${promoNoms.promoId}` };
    promoNoms.selected = new Set();
  } catch (e) {
    msg.value = { err: true, text: e.message || "提交失败" };
  } finally {
    uploading.value = false;
  }
}

// ---- Prices ----
async function loadPrices() {
  if (!shop.currentSid) return;
  loading.value = true;
  try {
    const [p, qq] = await Promise.all([
      http.get("/api/wb/promo/prices/list", {
        query: { seller_sid: shop.currentSid, limit: 200, filterNmID: prices.filterNmId || undefined },
      }),
      http.get("/api/wb/promo/prices/quarantine", { query: { seller_sid: shop.currentSid, limit: 100 } }),
    ]);
    const pInner = p.data.data || p.data.goods || p.data || {};
    prices.items = Array.isArray(pInner) ? pInner : (pInner.listGoods || pInner.list || []);
    const qInner = qq.data.data || qq.data || {};
    quarantine.value = Array.isArray(qInner) ? qInner : (qInner.list || qInner.goods || []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    prices.items = []; quarantine.value = [];
  } finally {
    loading.value = false;
  }
}

async function submitPriceUpload() {
  batching.value = true;
  try {
    const rows = [];
    String(prices.uploadRaw || "").split(/\r?\n/).forEach((line) => {
      const t = line.trim();
      if (!t) return;
      const parts = t.split(/[\s\t]+/);
      const nmID = Number(parts[0]);
      if (!nmID) return;
      const r = { nmID };
      if (parts[1]) r.price = Number(parts[1]);
      if (parts[2]) {
        if (prices.uploadClub) r.clubDiscount = Number(parts[2]);
        else r.discount = Number(parts[2]);
      }
      rows.push(r);
    });
    if (!rows.length) throw new Error("无有效行");
    const path = prices.uploadClub ? "/api/wb/promo/prices/club-upload" : "/api/wb/promo/prices/upload";
    const data = await http.post(path, { seller_sid: shop.currentSid, data: rows });
    if (!data.ok) throw new Error(data.error || "提交失败");
    msg.value = { err: false, text: `已提交 ${rows.length} 条价格变更,任务 ID: ${data.data.id || data.data.taskID || "—"}` };
    prices.showUpload = false;
    prices.uploadRaw = "";
  } catch (e) {
    msg.value = { err: true, text: e.message || "提交失败" };
  } finally {
    batching.value = false;
  }
}

// ---- Search ----
async function toggleSearchFixed() {
  try {
    const data = await http.get("/api/wb/promo/search/set-fixed", {
      query: { seller_sid: shop.currentSid, id: search.id, fixed: search.fixed },
    });
    if (!data.ok) throw new Error(data.error);
    msg.value = { err: false, text: "已更新固定词状态" };
  } catch (e) {
    msg.value = { err: true, text: e.message };
  }
}
async function submitSearchPlus() {
  const words = String(search.pluseText || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  if (!words.length) return;
  try {
    const data = await http.post("/api/wb/promo/search/set-plus", {
      seller_sid: shop.currentSid,
      id: search.id,
      pluse: words,
    });
    if (!data.ok) throw new Error(data.error);
    msg.value = { err: false, text: `已保存 ${words.length} 个固定词` };
  } catch (e) {
    msg.value = { err: true, text: e.message };
  }
}
async function submitExcluded(kind) {
  const words = String(search.excludedText || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  if (!words.length) return;
  try {
    const path = kind === "auto" ? "/api/wb/promo/auto/set-excluded" : "/api/wb/promo/search/set-excluded";
    const data = await http.post(path, {
      seller_sid: shop.currentSid,
      id: search.id,
      excluded: words,
    });
    if (!data.ok) throw new Error(data.error);
    msg.value = { err: false, text: `已保存 ${words.length} 个负向词` };
  } catch (e) {
    msg.value = { err: true, text: e.message };
  }
}

function switchTab(v) {
  tab.value = v;
  msg.value = null;
  if (v === "adverts" && !adv.items.length) loadAdverts();
  else if (v === "finance" && !fin.payments.length) loadFinance();
  else if (v === "calendar" && !promoCalendar.value.length) loadCalendar();
  else if (v === "prices" && !prices.items.length) loadPrices();
}

async function refreshAll() {
  await refreshCounts();
  if (tab.value === "adverts") await loadAdverts();
  else if (tab.value === "finance") await loadFinance();
  else if (tab.value === "calendar") await loadCalendar();
  else if (tab.value === "prices") await loadPrices();
}

watch(() => shop.currentSid, () => {
  if (!shop.currentSid) return;
  adv.rawCounts = null;
  refreshAll();
});

onMounted(() => {
  if (shop.currentSid) refreshAll();
});
</script>

<style scoped>
.wb-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.wb-toolbar-group { display: flex; gap: 6px; align-items: center; }
.wb-toolbar-grow { flex: 1 1 auto; }

.wb-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.wb-table thead th {
  background: var(--wb2-bg-subtle);
  color: var(--wb2-text-3);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-border);
}
.wb-table tbody td {
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
}
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }

.wb-promo-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
@media (max-width: 900px) { .wb-promo-grid { grid-template-columns: 1fr; } }

.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }

.wb-empty { padding: 48px 20px; text-align: center; color: var(--wb2-text-3); }
.wb-empty i.fa { font-size: 38px; color: var(--wb2-text-4); margin-bottom: 10px; display: block; }
.wb-empty .title { font-size: 14px; }

.wb-modal-overlay {
  position: fixed; inset: 0;
  background: rgba(17, 24, 39, 0.4);
  z-index: 1050;
  display: flex; align-items: center; justify-content: center;
  padding: 40px;
}
.wb-modal {
  width: min(440px, 100%);
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--wb2-shadow-lg);
  overflow: hidden;
}
.wb-modal-head {
  padding: 14px 18px;
  border-bottom: 1px solid var(--wb2-border);
  display: flex; align-items: center; justify-content: space-between;
}
.wb-modal-head h3 { margin: 0; font-size: 15px; font-weight: 600; }
.wb-modal-body { padding: 18px; }
.wb-modal-foot {
  padding: 12px 18px;
  border-top: 1px solid var(--wb2-border);
  display: flex; gap: 8px; justify-content: flex-end;
}
</style>
