/* 量化选股助手 - 前端逻辑 */

/* ===== 常量 ===== */
const API = {
  select: '/api/select_stock',
  predict: '/api/predict',
  refresh: '/api/refresh',
  refreshAi: '/api/refresh_ai',
  report: '/api/report',
  aiAnalyze: '/api/ai/analyze',
  aiResults: '/api/ai/results',
  aiChat: '/api/ai/chat',
  indexTrend: '/api/charts/index_trend',
  icTrend: '/api/charts/ic_trend',
  kline: '/api/charts/kline',
  sparkline: '/api/charts/sparkline',
  verifyBacktest: '/api/verify/backtest',
  verifyDates: '/api/verify/available_dates',
  verifyTracking: '/api/verify/tracking',
  verifyStock: '/api/verify/stock',
  dataStatus: '/api/data_status',
  historicalPerformance: '/api/historical_performance'
};
let ALL_CODES = []; // 供预测搜索提示

/* ===== 工具 ===== */
function fmtPct(v) {
  v = parseFloat(v);
  if (isNaN(v)) return '--';
  const sign = v > 0 ? '+' : '';
  return `${sign}${v.toFixed(2)}%`;
}
function pctClass(v) {
  v = parseFloat(v);
  if (isNaN(v)) return '';
  return v >= 0 ? 'up' : 'down';
}
function getSignalStars(pred) {
  // 将预测收益转换为星级（1-5星）
  pred = parseFloat(pred);
  if (pred >= 15) return '★★★★★';
  if (pred >= 10) return '★★★★☆';
  if (pred >= 5) return '★★★☆☆';
  if (pred >= 2) return '★★☆☆☆';
  return '★☆☆☆☆';
}
function getSignalText(pred) {
  pred = parseFloat(pred);
  if (pred >= 15) return '强烈看好';
  if (pred >= 10) return '看好';
  if (pred >= 5) return '关注';
  if (pred >= 2) return '中性';
  return '谨慎';
}
function toast(msg, loading = false) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.className = 'toast show' + (loading ? ' loading' : '');
  if (!loading) {
    setTimeout(() => t.classList.remove('show'), 2500);
  }
  return {
    close: () => t.classList.remove('show')
  };
}
async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error('请求失败: ' + res.status);
  return res.json();
}

/* ===== 防抖函数 ===== */
function debounce(func, delay) {
  let timer = null;
  return function(...args) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      func.apply(this, args);
      timer = null;
    }, delay);
  };
}

/* ===== 数据缓存 ===== */
const DataCache = {
  select: null,
  report: null,
  verify: null,
  aiResults: null,
  timestamp: {},

  set(key, data) {
    this[key] = data;
    this.timestamp[key] = Date.now();
  },

  get(key, maxAge = 60000) { // 默认缓存60秒
    if (!this[key]) return null;
    const age = Date.now() - (this.timestamp[key] || 0);
    if (age > maxAge) return null;
    return this[key];
  },

  clear(key) {
    if (key) {
      this[key] = null;
      delete this.timestamp[key];
    } else {
      this.select = null;
      this.report = null;
      this.verify = null;
      this.timestamp = {};
    }
  }
};

/* ===== 预加载管理 ===== */
const Preloader = {
  loaded: {},

  async preloadSelect() {
    if (this.loaded.select) return;
    try {
      const url = `${API.select}?top_n=10&industry=全部&exclude=`;
      const [data, aiRes] = await Promise.all([
        fetchJson(url),
        fetchJson(API.aiResults).catch(() => ({ results: {} }))
      ]);
      const codes = data.map(r => r.code);
      const spark = await fetchJson(API.sparkline + '?' + codes.map(c => 'code=' + c).join('&')).catch(() => ({}));

      DataCache.set('select_10_全部_', { data, aiResults: aiRes.results || {}, spark });
      this.loaded.select = true;
      console.log('[Preload] 智能选股数据已预加载');
    } catch (e) {
      console.error('[Preload] 智能选股预加载失败:', e);
    }
  },

  async preloadReport() {
    if (this.loaded.report) return;
    try {
      const data = await fetchJson(API.report);
      DataCache.set('report', data);
      this.loaded.report = true;
      console.log('[Preload] 预测报告数据已预加载');
    } catch (e) {
      console.error('[Preload] 预测报告预加载失败:', e);
    }
  },

  async startAll() {
    // 首页加载完成后，延迟2秒开始预加载其他页面
    setTimeout(() => {
      this.preloadSelect();
      setTimeout(() => this.preloadReport(), 1000);
    }, 2000);
  }
};

/* ===== 页面切换 ===== */
function switchPage(name) {
  // 更新导航状态
  document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.page === name));

  // 切换页面（CSS transition会自动处理淡入淡出）
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  const targetPage = document.getElementById('page-' + name);
  targetPage.classList.add('active');

  // 看板娘提示
  KanbanMusume.onPageSwitch(name);

  // 懒加载：只在第一次进入或数据过期时加载
  if (name === 'select') loadSelectCached();
  if (name === 'report') loadReportCached();
  if (name === 'verify') initVerifyCached();
}

/* ===== 首页看板 ===== */
async function renderDashboard() {
  const idxPct = parseFloat(document.body.dataset.indexPct || '0');
  const ic = parseFloat(document.body.dataset.ic || '0');
  document.getElementById('indexClose').textContent = document.body.dataset.indexClose;
  const idxPctEl = document.getElementById('indexPct');
  idxPctEl.textContent = fmtPct(idxPct);
  idxPctEl.className = 'card-sub ' + pctClass(idxPct);
  document.getElementById('marketState').textContent = document.body.dataset.marketState;

  // 显示最后更新时间
  const lastUpdate = document.body.dataset.lastUpdate;
  const updateInfoEl = document.getElementById('updateInfo');
  if (lastUpdate && updateInfoEl) {
    const updateTime = new Date(lastUpdate);
    const now = new Date();
    const diffMinutes = Math.floor((now - updateTime) / 60000);

    let timeText = '';
    if (diffMinutes < 1) {
      timeText = '刚刚更新';
    } else if (diffMinutes < 60) {
      timeText = `${diffMinutes}分钟前更新`;
    } else if (diffMinutes < 1440) {
      const hours = Math.floor(diffMinutes / 60);
      timeText = `${hours}小时前更新`;
    } else {
      const days = Math.floor(diffMinutes / 1440);
      timeText = `${days}天前更新`;
    }

    updateInfoEl.textContent = timeText;
  }

  // IC显示优化：改为"信号强度"
  const icValueEl = document.getElementById('icValue');
  const icLevelEl = document.getElementById('icLevel');
  icValueEl.textContent = ic.toFixed(3);

  const recentIc = document.body.dataset.recentIc ? parseFloat(document.body.dataset.recentIc) : null;
  const displayIc = recentIc !== null ? recentIc : ic;

  // 转换为星级显示
  let icStars = '';
  let icText = '';
  if (displayIc >= 0.08) {
    icStars = '★★★★★';
    icText = '很强';
  } else if (displayIc >= 0.05) {
    icStars = '★★★★☆';
    icText = '较强';
  } else if (displayIc >= 0.03) {
    icStars = '★★★☆☆';
    icText = '中等';
  } else if (displayIc >= 0.02) {
    icStars = '★★☆☆☆';
    icText = '偏弱';
  } else {
    icStars = '★☆☆☆☆';
    icText = '失效';
  }

  icLevelEl.innerHTML = `<span class="signal-stars">${icStars}</span> ${icText}`;

  document.getElementById('adviceValue').textContent = document.body.dataset.advice;
  document.getElementById('dashDate').textContent = '数据日期: ' + document.body.dataset.date;

  // 更新数据状态横幅
  await updateDataStatus();

  // 加载历史表现
  await loadHistoricalPerformance();

  // Top5 - 增加信号强度列
  const rows = JSON.parse(decodeURIComponent(document.body.dataset.top5 || '[]'));
  const tbody = document.querySelector('#dashTop5 tbody');
  tbody.innerHTML = rows.map((r, i) => `
    <tr onclick="searchCode('${r.code}')">
      <td><span class="rank-badge ${i === 0 ? 'top' : ''}">${r.rank}</span></td>
      <td>${r.code}</td>
      <td class="up">${r.name}</td>
      <td>${Number(r.close).toFixed(2)}</td>
      <td class="${pctClass(r.predicted_return)}">${fmtPct(r.predicted_return)}</td>
      <td><span class="signal-stars">${getSignalStars(r.predicted_return)}</span> ${getSignalText(r.predicted_return)}</td>
    </tr>`).join('');

  // 加载图表
  renderIndexChart();
  renderIcChart();
}

/* ===== 历史表现加载 ===== */
async function loadHistoricalPerformance() {
  try {
    const perf = await fetchJson(API.historicalPerformance);
    const panel = document.getElementById('performancePanel');

    if (!perf.has_data) {
      panel.style.display = 'none';
      return;
    }

    panel.style.display = 'block';

    // 胜率
    const hitRate = perf.hit_rate;
    document.getElementById('perfHitRate').textContent = `${hitRate}%`;
    document.getElementById('perfHitRate').className = 'card-value ' + (hitRate >= 60 ? 'up' : hitRate >= 50 ? '' : 'down');
    document.getElementById('perfHitSub').textContent = `${perf.total_predictions}次预测`;

    // 平均收益
    const avgReturn = perf.avg_actual;
    document.getElementById('perfAvgReturn').textContent = fmtPct(avgReturn);
    document.getElementById('perfAvgReturn').className = 'card-value ' + pctClass(avgReturn);

    // 跑赢大盘
    const outperform = perf.outperform;
    document.getElementById('perfOutperform').textContent = fmtPct(outperform);
    document.getElementById('perfOutperform').className = 'card-value ' + pctClass(outperform);

    // 样本数
    document.getElementById('perfSample').textContent = `${perf.period_days}天`;
    const latest = perf.latest_verify;
    document.getElementById('perfPeriod').textContent = `最近: ${latest.date} (${latest.hit_rate}%)`;

  } catch (e) {
    console.error('加载历史表现失败:', e);
    document.getElementById('performancePanel').style.display = 'none';
  }
}

/* ===== 数据状态更新 ===== */
async function updateDataStatus() {
  try {
    const status = await fetchJson(API.dataStatus);
    const banner = document.getElementById('dataStatusBanner');

    let html = '';
    let className = 'data-status-banner ';

    if (status.market_state === 'trading') {
      // 交易中
      html = `
        <span class="status-icon">⏰</span>
        <span class="status-text">
          <b>当前交易时段 (${status.current_time})</b> ·
          数据基于 <b>${status.latest_date}</b> 收盘 ·
          新数据将在 <b>${status.next_update}</b> 自动更新
        </span>
      `;
      className += 'warning';
    } else if (status.is_fresh) {
      // 数据新鲜
      html = `
        <span class="status-icon">✅</span>
        <span class="status-text">
          <b>数据已更新</b> ·
          最新收盘: <b>${status.latest_date}</b> ·
          下次更新: <b>${status.next_update}</b> ·
          ${status.market_state === 'post_market' ? '可根据推荐信号制定明日策略' : status.status_text}
        </span>
      `;
      className += 'success';
    } else {
      // 数据延迟
      html = `
        <span class="status-icon">⚠️</span>
        <span class="status-text">
          <b>数据延迟 ${status.data_lag_days} 天</b> ·
          最新数据: ${status.latest_date} ·
          建议手动刷新
        </span>
      `;
      className += 'error';
    }

    banner.innerHTML = html;
    banner.className = className;
  } catch (e) {
    console.error('更新数据状态失败:', e);
  }
}

/* ===== ECharts 通用配置 ===== */
function echartBase() {
  const colors = ['#3987e5', '#eb6834', '#1baf7a', '#eda100', '#e87ba4'];
  return {
    textStyle: { color: '#a8b3c5', fontFamily: 'system-ui, sans-serif' },
    grid: { left: 50, right: 16, top: 24, bottom: 28 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#1a2230',
      borderColor: '#2a3648',
      textStyle: { color: '#e8ecf2' }
    },
    color: colors
  };
}

async function renderIndexChart() {
  const el = document.getElementById('indexChart');
  if (!el || typeof echarts === 'undefined') return;
  try {
    const data = await fetchJson(API.indexTrend);
    const chart = echarts.init(el);
    chart.setOption({
      ...echartBase(),
      xAxis: { type: 'category', data: data.dates, axisLine: { lineStyle: { color: '#2a3648' } }, axisLabel: { color: '#6b7686', fontSize: 10 }, axisTick: { show: false } },
      yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { color: '#1a2230' } }, axisLabel: { color: '#6b7686', fontSize: 10 } },
      series: [{
        type: 'line', data: data.values, smooth: true, symbol: 'none',
        lineStyle: { width: 2, color: '#3987e5' },
        areaStyle: { color: {
          type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [{ offset: 0, color: 'rgba(57,135,229,0.25)' }, { offset: 1, color: 'rgba(57,135,229,0)' }]
        }}
      }]
    });
    window.addEventListener('resize', () => chart.resize());
  } catch (e) {}
}

async function renderIcChart() {
  const el = document.getElementById('icChart');
  if (!el || typeof echarts === 'undefined') return;
  try {
    const data = await fetchJson(API.icTrend);
    const ic = data.rank_ic || 0;
    const chart = echarts.init(el);
    chart.setOption({
      ...echartBase(),
      xAxis: { type: 'category', data: ['当前'], axisLine: { lineStyle: { color: '#2a3648' } }, axisLabel: { color: '#6b7686', fontSize: 10 } },
      yAxis: { type: 'value', min: 0, max: 0.1, splitLine: { lineStyle: { color: '#1a2230' } }, axisLabel: { color: '#6b7686', fontSize: 10 } },
      series: [{
        type: 'bar', data: [ic],
        barWidth: 60,
        itemStyle: {
          borderRadius: [6, 6, 0, 0],
          color: ic >= 0.05 ? '#199e70' : ic >= 0.03 ? '#3987e5' : '#eda100'
        },
        label: { show: true, position: 'top', formatter: ic.toFixed(3), color: '#e8ecf2' }
      }]
    });
    window.addEventListener('resize', () => chart.resize());
  } catch (e) {}
}

/* ===== 智能选股（带缓存） ===== */
// 防抖版本的加载函数（300ms延迟）
const debouncedLoadSelect = debounce(function() {
  loadSelectCached();
}, 300);

async function loadSelectCached() {
  const topN = document.getElementById('fTopN').value;
  const industry = document.getElementById('fIndustry').value;
  const exclude = document.getElementById('fExcludeST').checked ? 'st' : '';

  const cacheKey = `select_${topN}_${industry}_${exclude}`;
  const cached = DataCache.get(cacheKey, 300000); // 缓存5分钟

  if (cached) {
    renderSelectTable(cached.data, cached.aiResults, cached.spark);
    return;
  }

  await loadSelect();
}

async function loadSelect() {
  const topN = document.getElementById('fTopN').value;
  const industry = document.getElementById('fIndustry').value;
  const exclude = document.getElementById('fExcludeST').checked ? 'st' : '';
  const url = `${API.select}?top_n=${topN}&industry=${encodeURIComponent(industry)}&exclude=${exclude}`;
  const tbody = document.querySelector('#selectTable tbody');

  // 骨架屏加载状态
  tbody.innerHTML = Array(5).fill(0).map(() => `
    <tr>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
    </tr>
  `).join('');

  try {
    // 并行获取选股结果 + AI分析结果
    const [data, aiRes] = await Promise.all([
      fetchJson(url),
      fetchJson(API.aiResults).catch(() => ({ results: {} }))
    ]);
    const aiResults = aiRes.results || {};
    // 并行获取迷你趋势数据
    const codes = data.map(r => r.code);
    let spark = {};
    try {
      spark = await fetchJson(API.sparkline + '?' + codes.map(c => 'code=' + c).join('&'));
    } catch (e) {}

    // 缓存数据
    const cacheKey = `select_${topN}_${industry}_${exclude}`;
    DataCache.set(cacheKey, { data, aiResults, spark });

    renderSelectTable(data, aiResults, spark);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" style="text-align:center;color:var(--critical);padding:40px">加载失败: ${e.message}</td></tr>`;
  }
}

function renderSelectTable(data, aiResults, spark) {
  const tbody = document.querySelector('#selectTable tbody');
  tbody.innerHTML = data.map((r, i) => {
    const ai = aiResults[r.code] || {};
    const aiTag = ai.verdict
      ? `<span class="ai-tag ai-${ai.verdict}">${ai.verdict}</span>`
      : '<span style="color:var(--text-muted)">--</span>';
    const aiReason = ai.reason
      ? `<div style="color:var(--text-muted);font-size:11px;max-width:180px;line-height:1.4">${ai.reason}</div>`
      : '';
    const newsBtn = (ai.news_summary && ai.news_summary.length > 0)
      ? `<button class="ai-btn-detail" onclick="event.stopPropagation();openNews('${r.code}','${r.name}')">📰 新闻</button>`
      : '';
    const sparkData = spark[r.code] || [];
    const signalStars = getSignalStars(r.predicted_return);
    const signalText = getSignalText(r.predicted_return);
    return `
    <tr onclick="searchCode('${r.code}')">
      <td><span class="rank-badge ${i === 0 ? 'top' : ''}">${r.rank}</span></td>
      <td class="code-cell">${r.code}</td>
      <td class="stock-name">${r.name}</td>
      <td>${r.industry || '--'}</td>
      <td>${r.close}</td>
      <td class="${pctClass(r.predicted_return)}">
        ${fmtPct(r.predicted_return)}
        <div style="color:var(--text-muted);font-size:11px">
          <span class="signal-stars">${signalStars}</span> ${signalText}
        </div>
      </td>
      <td style="color:${r.confidence >= 80 ? 'var(--good)' : r.confidence >= 60 ? 'var(--warning)' : 'var(--down)'}">${r.confidence}</td>
      <td><div class="spark-cell" data-spark="${r.code}"></div></td>
      <td>${aiTag}${aiReason}</td>
      <td><div style="display:flex;gap:4px">${newsBtn}<button class="ai-btn-detail" onclick="event.stopPropagation();openChat('${r.code}','${r.name}')">💬 追问</button></div></td>
    </tr>`;
  }).join('');

  // 渲染迷你趋势图
  if (typeof echarts !== 'undefined') {
    data.forEach(r => {
      const sparkData = spark[r.code] || [];
      const cell = document.querySelector(`.spark-cell[data-spark="${r.code}"]`);
      if (cell && sparkData.length > 1) {
        const c = echarts.init(cell);
        c.setOption({
          grid: { left: 2, right: 2, top: 4, bottom: 4 },
          xAxis: { type: 'category', show: false, data: sparkData.map((_, i) => i) },
          yAxis: { type: 'value', show: false },
          series: [{
            type: 'line', data: sparkData, symbol: 'none', smooth: true,
            lineStyle: { width: 1.5, color: sparkData[sparkData.length-1] >= sparkData[0] ? '#e34948' : '#199e70' }
          }]
        });
      }
    });
  }

  ALL_CODES = data.map(r => ({ code: r.code, name: r.name }));
  const aiStatusEl = document.getElementById('aiStatus');
  if (aiResults && Object.keys(aiResults).length > 0) {
    aiStatusEl.textContent = '🤖 AI新闻分析：已完成';
  }
}

/* ===== AI 新闻分析 ===== */
async function runAiAnalyze() {
  const btn = document.getElementById('btnAiAnalyze');
  const st = document.getElementById('aiStatus');
  btn.disabled = true;
  st.textContent = '🤖 AI 正在分析 Top 10 新闻（约1-2分钟）...';
  try {
    await fetch(API.aiAnalyze + '?top_n=10', { method: 'POST' });
    toast('AI分析已开始，稍后自动刷新');
    setTimeout(loadSelect, 15000);
    setTimeout(loadSelect, 40000);
    setTimeout(loadSelect, 90000);
  } catch (e) {
    st.textContent = 'AI分析触发失败';
  }
  btn.disabled = false;
}

/* ===== 一键：更新数据 + 重新选股 + AI分析 ===== */
async function runFullRefresh() {
  const btn = document.getElementById('btnFullRefresh');
  const st = document.getElementById('aiStatus');
  if (btn.disabled) return;
  btn.disabled = true;
  st.textContent = '🔄 正在更新数据 + 重新选股（约1-3分钟）...';
  toast('正在更新数据并重新选股，请稍候...');
  KanbanMusume.say('开始更新数据啦~ 请稍等一下哦！(๑•̀ㅂ•́)و✧');
  try {
    await fetch(API.refreshAi, { method: 'POST' });
    // 清空缓存
    DataCache.clear();
    // 数据更新完 → 重新选股 → 触发AI分析（后端自动串联）
    setTimeout(() => { loadSelect(); st.textContent = '🔄 数据更新中，正在重新选股...'; }, 5000);
    setTimeout(() => { loadSelect(); st.textContent = '🤖 已更新，正在AI分析新闻...'; KanbanMusume.say('模型重新训练完成！正在分析新闻~'); }, 60000);
    setTimeout(() => { loadSelect(); st.textContent = '✅ 刷新完成'; }, 120000);
    setTimeout(() => { loadSelect(); KanbanMusume.say('全部完成啦~ 快来看看今天的推荐吧！(≧▽≦)/'); }, 200000);
  } catch (e) {
    st.textContent = '一键刷新触发失败';
    toast('刷新失败');
  }
  btn.disabled = false;
}

async function openNews(code, name) {
  // 展示已保存的新闻概述
  try {
    const aiRes = await fetchJson(API.aiResults);
    const ai = (aiRes.results || {})[code] || {};
    const news = ai.news_summary || [];
    currentChatCode = code;
    currentChatName = name;
    document.getElementById('chatStockName').textContent = `${name} - 新闻记录`;
    const box = document.getElementById('chatBox');
    if (news.length === 0) {
      box.innerHTML = '<div class="chat-msg ai">暂无已保存的新闻记录。可点击"🤖 AI新闻分析"抓取。</div>';
    } else {
      box.innerHTML = news.map((n, i) => `
        <div class="chat-msg ai">
          <b>${n.title}</b><br>
          <span style="color:var(--text-dim);font-size:11px">${n.time} | ${n.source}</span><br>
          ${n.content || ''}
        </div>`).join('');
    }
    document.getElementById('chatModal').style.display = 'flex';
  } catch (e) {
    toast('加载新闻失败');
  }
}

let currentChatCode = '';
let currentChatName = '';
function openChat(code, name) {
  currentChatCode = code;
  currentChatName = name;
  document.getElementById('chatStockName').textContent = `${name} - AI 新闻问答`;
  document.getElementById('chatBox').innerHTML = '<div class="chat-msg ai">我是AI新闻助手，可以追问这只股票的具体风险或利好。例如："有什么利空？"</div>';
  document.getElementById('chatModal').style.display = 'flex';
  setTimeout(() => document.getElementById('chatInput').focus(), 100);
}
function closeChat() {
  document.getElementById('chatModal').style.display = 'none';
}
async function sendChat() {
  const input = document.getElementById('chatInput');
  const q = input.value.trim();
  if (!q) return;
  const box = document.getElementById('chatBox');
  box.innerHTML += `<div class="chat-msg user">${q}</div>`;
  input.value = '';
  box.innerHTML += `<div class="chat-msg ai" style="color:var(--text-dim)">思考中...</div>`;
  box.scrollTop = box.scrollHeight;
  const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error('请求超时')), 90000));
  try {
    const fetchPromise = fetch(API.aiChat, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: currentChatCode, question: q })
    });
    const res = await Promise.race([fetchPromise, timeout]);
    const data = await res.json();
    box.querySelector('.chat-msg:last-child').remove();
    if (data.answer) {
      box.innerHTML += `<div class="chat-msg ai">${data.answer}</div>`;
    } else if (data.error) {
      box.innerHTML += `<div class="chat-msg ai" style="color:var(--danger)">⚠️ 回答失败：${data.error}</div>`;
    } else {
      box.innerHTML += '<div class="chat-msg ai" style="color:var(--danger)">⚠️ AI无响应，请重试</div>';
    }
  } catch (e) {
    box.querySelector('.chat-msg:last-child').remove();
    box.innerHTML += `<div class="chat-msg ai" style="color:var(--danger)">⚠️ 请求失败：${e.message || '网络错误'}</div>`;
  }
  box.scrollTop = box.scrollHeight;
}

/* ===== 预测 ===== */
async function loadPredict() {
  const q = document.getElementById('searchInput').value.trim();
  if (!q) { toast('请输入代码或名称'); return; }
  const el = document.getElementById('predictResult');
  el.style.display = 'none';
  try {
    const d = await fetchJson(`${API.predict}?code=${encodeURIComponent(q)}`);
    document.getElementById('pName').textContent = d.name;
    document.getElementById('pCode').textContent = d.code;
    document.getElementById('pIndustry').textContent = d.industry || '';
    const close = Number(d.close);
    document.getElementById('pClose').textContent = close.toFixed(2);
    const pct = document.getElementById('pPct');
    pct.textContent = fmtPct(d.predicted_return);
    pct.className = 'predict-pct ' + pctClass(d.predicted_return);
    document.getElementById('pTarget').textContent = d.target;
    document.getElementById('pOptimistic').textContent = d.optimistic;
    document.getElementById('pConservative').textContent = d.conservative;
    document.getElementById('pStop').textContent = d.stop_loss;
    document.getElementById('pTake').textContent = d.take_profit;
    renderPriceLadder(d);
    renderKline(d.code);
    el.style.display = 'block';
  } catch (e) {
    toast('未找到该股票，请检查代码或名称');
  }
}

async function renderKline(code) {
  const el = document.getElementById('klineChart');
  if (!el || typeof echarts === 'undefined') return;
  try {
    const d = await fetchJson(`${API.kline}?code=${encodeURIComponent(code)}`);
    if (d.error || !d.k || d.k.length === 0) return;
    const chart = echarts.init(el);
    chart.setOption({
      ...echartBase(),
      backgroundColor: 'transparent',
      grid: { left: 60, right: 16, top: 16, bottom: 28 },
      xAxis: { type: 'category', data: d.dates, axisLine: { lineStyle: { color: '#2a3648' } }, axisLabel: { color: '#6b7686', fontSize: 10 }, axisTick: { show: false } },
      yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { color: '#1a2230' } }, axisLabel: { color: '#6b7686', fontSize: 10 } },
      dataZoom: [{ type: 'inside', start: 40, end: 100 }],
      series: [{
        type: 'candlestick',
        data: d.k,
        itemStyle: {
          color: '#e34948', color0: '#199e70',
          borderColor: '#e34948', borderColor0: '#199e70'
        }
      }]
    });
    window.addEventListener('resize', () => chart.resize());
  } catch (e) {}
}

function renderPriceLadder(d) {
  const container = document.getElementById('priceLadder');
  container.innerHTML = '';
  const vals = [
    { label: '止损', v: d.stop_loss, color: 'var(--down)' },
    { label: '保守', v: d.conservative, color: 'var(--text-dim)' },
    { label: '当前', v: d.close, color: 'var(--accent)' },
    { label: '目标', v: d.target, color: 'var(--up)' },
    { label: '乐观', v: d.optimistic, color: 'var(--gold)' }
  ];
  const min = Math.min(...vals.map(x => x.v));
  const max = Math.max(...vals.map(x => x.v));
  const range = (max - min) || 1;
  vals.forEach(dd => {
    const div = document.createElement('div');
    const pos = ((dd.v - min) / range) * 100;
    div.style.left = pos + '%';
    div.className = 'ladder-mark';
    div.innerHTML = `<span>${dd.label}<br>${Number(dd.v).toFixed(2)}</span>`;
    div.style.borderColor = dd.color;
    div.style.color = dd.color;
    container.appendChild(div);
  });
}

/* ===== 预测报告（带缓存） ===== */
async function loadReportCached() {
  const cached = DataCache.get('report', 300000); // 缓存5分钟
  if (cached) {
    renderReportTable(cached);
    return;
  }
  await loadReport();
}

async function loadReport() {
  const tbody = document.querySelector('#reportTable tbody');

  // 骨架屏加载状态
  tbody.innerHTML = Array(10).fill(0).map(() => `
    <tr>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text medium"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
      <td><div class="skeleton skeleton-text short"></div></td>
    </tr>
  `).join('');

  try {
    const data = await fetchJson(API.report);
    DataCache.set('report', data);
    renderReportTable(data);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:var(--critical);padding:40px">加载失败: ${e.message}</td></tr>`;
  }
}

function renderReportTable(data) {
  const tbody = document.querySelector('#reportTable tbody');
  tbody.innerHTML = data.map(r => `
    <tr>
      <td><span class="rank-badge">${r.rank}</span></td>
      <td class="code-cell">${r.code}</td>
      <td class="stock-name">${r.name}</td>
      <td>${r.industry || '--'}</td>
      <td>${r.close}</td>
      <td class="${pctClass(r.predicted_return)}">${r.target}</td>
      <td class="${pctClass(r.predicted_return)}">${fmtPct(r.predicted_return)}</td>
      <td class="down">${r.stop_loss}</td>
      <td class="up">${r.take_profit}</td>
    </tr>
  `).join('');
}

/* ===== 预测验证（带缓存） ===== */
async function initVerifyCached() {
  const cached = DataCache.get('verify_dates', 600000); // 缓存10分钟
  if (cached) {
    renderVerifyDates(cached);
    return;
  }
  await initVerify();
}

/* ===== 预测验证 ===== */
let verifyLoaded = false;
async function initVerify() {
  if (!verifyLoaded) {
    try {
      const data = await fetchJson(API.verifyDates);
      DataCache.set('verify_dates', data);
      renderVerifyDates(data);
      verifyLoaded = true;
    } catch (e) {
      console.error('初始化验证页失败:', e);
    }
  }
  loadTracking();
}

function renderVerifyDates(data) {
  // 用原生日期选择器，限制范围（最早/最晚交易日）
  const picker = document.getElementById('vDate');
  if (data.dates && data.dates.length) {
    picker.min = data.dates[0];
    picker.max = data.latest_data;
    picker.value = data.latest_data;
  }
  // 个股回测的日期默认值
  const stockDate = document.getElementById('stockDate');
  if (stockDate && data.latest_data) stockDate.max = data.latest_data;
  // 显示数据状态
  const info = document.getElementById('verifyInfo');
  const hint = document.getElementById('vDateHint');
  if (data.latest_data && data.today) {
    const stale = data.latest_data < data.today ? ' ⚠️数据未更新到今日' : '';
    info.textContent = `数据最新: ${data.latest_data} | 今日: ${data.today}${stale} | 共${data.available_count}个交易日可选`;
    hint.textContent = '选最新日期将显示"待验证"';
  }
  loadVerify();
}

async function loadTracking() {
  const el = document.getElementById('trackList');
  if (!el) return;

  // 检查缓存
  const cached = DataCache.get('verify_tracking', 300000); // 缓存5分钟
  if (cached) {
    renderTracking(cached);
    return;
  }

  try {
    const data = await fetchJson(API.verifyTracking);
    DataCache.set('verify_tracking', data);
    renderTracking(data);
  } catch (e) {
    el.innerHTML = '<div class="predict-note" style="color:var(--critical)">加载失败</div>';
  }
}

function renderTracking(data) {
  const el = document.getElementById('trackList');
  const records = data.records || [];
  if (records.length === 0) {
    el.innerHTML = '<div class="predict-note">暂无追踪记录。每天16:05更新时会自动记录Top10预测，10天后自动验证。</div>';
    return;
  }
  el.innerHTML = records.map((rec, ri) => {
    const verified = rec.verified;
    const hitCount = rec.stocks.filter(s => s.hit === true).length;
    const total = rec.stocks.length;
    const statusBadge = verified
      ? `<span class="ai-tag ${hitCount/total >= 0.6 ? 'ai-关注' : 'ai-回避'}">命中 ${hitCount}/${total}</span>`
      : `<span class="ai-tag ai-中性">待验证</span>`;
    const rows = rec.stocks.map((s, i) => `
      <tr>
        <td>${i + 1}</td>
        <td class="code-cell">${s.code}</td>
        <td class="stock-name">${s.name}</td>
        <td>${s.close}</td>
        <td class="${pctClass(s.predicted)}">${fmtPct(s.predicted)}</td>
        <td>${s.target}</td>
        <td>${s.actual !== null && s.actual !== undefined ? `<span class="${pctClass(s.actual)}">${fmtPct(s.actual)}</span>` : '<span style="color:var(--text-muted)">待到期</span>'}</td>
        <td>${s.hit === true ? '<span class="ai-tag ai-关注">✓</span>' : s.hit === false ? '<span class="ai-tag ai-回避">✗</span>' : '<span style="color:var(--text-muted)">-</span>'}</td>
      </tr>`).join('');
    return `
      <div style="margin-bottom:20px">
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
          <b>预测日 ${rec.date}</b>
          <span style="color:var(--text-muted);font-size:12px">到期 ${rec.target_date || '待计算'}</span>
          ${statusBadge}
        </div>
        <table class="data-table" style="font-size:12.5px">
          <thead><tr><th>#</th><th>代码</th><th>名称</th><th>现价</th><th>预测</th><th>目标价</th><th>实际</th><th>命中</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }).join('');
}

async function loadVerify() {
  const date = document.getElementById('vDate').value;
  if (!date) return;

  // 检查缓存
  const cacheKey = `verify_backtest_${date}`;
  const cached = DataCache.get(cacheKey, 600000); // 缓存10分钟
  if (cached) {
    renderVerifyResults(cached);
    return;
  }

  const tbody = document.querySelector('#verifyTable tbody');
  tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted)">验证中（需要计算因子，请稍候）...</td></tr>';
  try {
    const data = await fetchJson(`${API.verifyBacktest}?date=${date}&top_n=10`);
    DataCache.set(cacheKey, data); // 保存到缓存
    renderVerifyResults(data);
  } catch (e) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--critical)">验证失败</td></tr>';
  }
}

function renderVerifyResults(data) {
  const tbody = document.querySelector('#verifyTable tbody');
  if (data.error) {
    tbody.innerHTML = `<tr><td colspan="7" style="color:var(--critical)">${data.error}</td></tr>`;
    return;
  }

  document.getElementById('vHitRate').textContent = data.hit_rate + '%';
  document.getElementById('vHitCount').textContent = data.pending_count > 0
    ? `已验 ${data.verified_count}（${data.hit_count}命中）+ ${data.pending_count}待验证`
    : `命中 ${data.hit_count}/${data.top_n}`;
  document.getElementById('vAvgPred').textContent = data.avg_predicted + '%';
  document.getElementById('vAvgAct').textContent = data.avg_actual + '%';
  const diff = (data.avg_actual - data.avg_predicted).toFixed(2);
  const diffEl = document.getElementById('vDiff');
  diffEl.textContent = diff + '%';
  diffEl.className = 'card-value small ' + (diff >= 0 ? 'up' : 'down');

  tbody.innerHTML = data.results.map((r, i) => {
    if (r.pending) {
      return `
      <tr onclick="searchCode('${r.code}')">
        <td><span class="rank-badge">${i + 1}</span></td>
        <td class="code-cell">${r.code}</td>
        <td class="stock-name">${r.name}</td>
        <td>${r.close}</td>
        <td class="${pctClass(r.predicted)}">${fmtPct(r.predicted)}</td>
        <td><span style="color:var(--text-muted)">待到期</span></td>
        <td><span class="ai-tag ai-中性">待验证</span></td>
      </tr>`;
    }
    return `
    <tr onclick="searchCode('${r.code}')">
      <td><span class="rank-badge ${i === 0 ? 'top' : ''}">${i + 1}</span></td>
      <td class="code-cell">${r.code}</td>
      <td class="stock-name">${r.name}</td>
      <td>${r.close}</td>
      <td class="${pctClass(r.predicted)}">${fmtPct(r.predicted)}</td>
      <td class="${pctClass(r.actual)}">${fmtPct(r.actual)}</td>
      <td>${r.hit ? '<span class="ai-tag ai-关注">命中</span>' : '<span class="ai-tag ai-回避">未中</span>'}</td>
    </tr>`;
  }).join('');
}

/* ===== 个股回测 ===== */
async function loadStockVerify() {
  const code = document.getElementById('stockCode').value.trim();
  const date = document.getElementById('stockDate').value;
  if (!code || !date) { toast('请输入股票代码和日期'); return; }
  const el = document.getElementById('stockResult');
  el.innerHTML = '<div class="predict-note">回测中（需要计算因子，请稍候）...</div>';
  try {
    const data = await fetchJson(`${API.verifyStock}?code=${encodeURIComponent(code)}&date=${date}`);
    if (data.error) { el.innerHTML = `<div class="predict-note" style="color:var(--critical)">${data.error}</div>`; return; }
    // 命中状态
    let hitHtml = '';
    if (data.pending) {
      hitHtml = '<span class="ai-tag ai-中性">待验证</span>';
    } else if (data.hit) {
      hitHtml = '<span class="ai-tag ai-关注">命中 ✓</span>';
    } else {
      hitHtml = '<span class="ai-tag ai-回避">未中 ✗</span>';
    }
    const f = data.factors || {};
    el.innerHTML = `
      <div class="predict-head" style="margin-bottom:16px">
        <div>
          <h2 style="font-size:18px">${data.name}</h2>
          <span class="predict-code">${data.code}</span>
          <span style="color:var(--text-muted);font-size:12px"> 回测日 ${data.date}，收盘 ${data.close}</span>
        </div>
        <div style="text-align:right">
          <div>模型预测 <b style="color:${pctClass(data.predicted)}">${fmtPct(data.predicted)}</b></div>
          <div style="margin-top:4px">实际收益 <b style="color:${pctClass(data.actual)}">${data.actual !== null ? fmtPct(data.actual) : '待到期'}</b></div>
          <div style="margin-top:8px">${hitHtml}</div>
        </div>
      </div>
      <div class="predict-metrics">
        <div class="metric"><div class="m-label">近20日涨跌</div><div class="m-value">${f.momentum_20 !== undefined && f.momentum_20 !== null ? (f.momentum_20*100).toFixed(1) + '%' : '--'}</div></div>
        <div class="metric"><div class="m-label">近60日涨跌</div><div class="m-value">${f.momentum_60 !== undefined && f.momentum_60 !== null ? (f.momentum_60*100).toFixed(1) + '%' : '--'}</div></div>
        <div class="metric"><div class="m-label">20日价格位置</div><div class="m-value">${f.price_position_20 !== undefined && f.price_position_20 !== null ? f.price_position_20.toFixed(2) : '--'}</div></div>
        <div class="metric"><div class="m-label">量比</div><div class="m-value">${f.volume_ratio_20 !== undefined && f.volume_ratio_20 !== null ? f.volume_ratio_20.toFixed(2) : '--'}</div></div>
      </div>
      <div class="predict-note" style="margin-top:12px">📌 预测的是该日期起未来<b>10个交易日</b>的累计收益。${data.pending ? '该日期距今不足10个交易日，暂无法验证实际收益，10天后自动补上。' : ''}</div>
    `;
  } catch (e) {
    el.innerHTML = '<div class="predict-note" style="color:var(--critical)">回测失败</div>';
  }
}

/* ===== 工具：跳转预测 ===== */
function searchCode(code) {
  const clean = code.replace(/^(sz|sh)\./, '');
  document.getElementById('searchInput').value = clean;
  switchPage('predict');
  loadPredict();
}

/* ===== 导出CSV ===== */
function exportCsv() {
  const tbody = document.querySelector('#selectTable tbody');
  const rows = [...tbody.querySelectorAll('tr')];
  const csv = rows.map(tr =>
    [...tr.querySelectorAll('td')].map(td => td.textContent.trim()).join(',')
  ).join('\n');
  download('选股结果.csv', csv);
}
function exportReport() {
  const tbody = document.querySelector('#reportTable tbody');
  const rows = [...tbody.querySelectorAll('tr')];
  const csv = rows.map(tr =>
    [...tr.querySelectorAll('td')].map(td => td.textContent.trim()).join(',')
  ).join('\n');
  download('预测报告.csv', csv);
}
function download(name, content) {
  const blob = new Blob(["﻿" + content], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* ===== 看板娘对话管理 ===== */
const KanbanMusume = {
  say(message) {
    // stevenjoezhang/live2d-widget 使用 showMessage 方法
    if (typeof showMessage !== 'undefined') {
      showMessage(message, 4000, 9);
    }
  },

  // 根据数据状态智能提示
  onDataUpdate(state) {
    const ic = state.recent_ic || state.rank_ic;
    if (ic >= 0.08) {
      this.say('哇！今天信号超强！有很多好机会哦~ ⭐⭐⭐⭐⭐');
    } else if (ic >= 0.05) {
      this.say('主人，今天的信号不错呢~ 可以关注一下推荐股票！');
    } else if (ic < 0.02) {
      this.say('唔...今天模型信号比较弱，要谨慎操作哦~ (｡•́︿•̀｡)');
    } else {
      this.say('数据更新完成啦~ 主人快来看看今天的推荐吧！(≧▽≦)/');
    }
  },

  onPageSwitch(pageName) {
    const messages = {
      dashboard: '欢迎回到总览看板~ 让我看看今天市场怎么样！',
      select: '智能选股页面！准备好发现好股票了吗？(๑•̀ㅂ•́)و✧',
      predict: '个股预测功能~ 输入股票代码我帮你分析！',
      report: '这里是操作建议报告~ 记得要做好止损止盈哦！',
      verify: '来验证一下模型准不准~ 胜率挺高的呢！'
    };
    if (messages[pageName]) {
      setTimeout(() => this.say(messages[pageName]), 500);
    }
  },

  onGoodStock(stockName, returnRate) {
    if (returnRate >= 0.15) {
      this.say(`${stockName} 的预期收益超过15%了！这可是超强信号呢！⚡⚡⚡⚡⚡`);
    } else if (returnRate >= 0.10) {
      this.say(`发现了好股票 ${stockName}！预期收益 ${(returnRate*100).toFixed(2)}%~`);
    }
  },

  onWelcome() {
    const hour = new Date().getHours();
    let greeting = '';
    if (hour < 6) {
      greeting = '这么晚还不睡觉吗？要注意休息哦~ (｡•́︿•̀｡)';
    } else if (hour < 9) {
      greeting = '早上好主人~ 新的一天要加油哦！(≧▽≦)/';
    } else if (hour < 12) {
      greeting = '上午好~ 市场开盘了呢！';
    } else if (hour < 15) {
      greeting = '下午好~ 盘中要保持理性哦！';
    } else if (hour < 18) {
      greeting = '收盘啦~ 今天收获如何呢？';
    } else if (hour < 22) {
      greeting = '晚上好~ 来复盘一下今天的交易吧！';
    } else {
      greeting = '夜深了~ 早点休息，明天继续加油！';
    }
    setTimeout(() => this.say(greeting), 3000);
  }
};

/* ===== 初始化 ===== */
document.querySelectorAll('.nav-item').forEach(n => {
  n.addEventListener('click', () => switchPage(n.dataset.page));
});
document.getElementById('searchInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') loadPredict();
});
document.getElementById('chatInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') sendChat();
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeChat();
});

// 行业下拉
try {
  const industries = JSON.parse(decodeURIComponent(document.body.dataset.industries || '[]'));
  const sel = document.getElementById('fIndustry');
  industries.forEach(ind => {
    const opt = document.createElement('option');
    opt.value = ind; opt.textContent = ind;
    sel.appendChild(opt);
  });
} catch (e) {}

window.addEventListener('DOMContentLoaded', async () => {
  await renderDashboard();
  // 启动预加载
  Preloader.startAll();
  // 看板娘欢迎
  KanbanMusume.onWelcome();
});

// 每分钟更新一次数据状态（动态显示市场状态）
setInterval(() => {
  if (document.querySelector('.page.active')?.id === 'page-dashboard') {
    updateDataStatus();
  }
}, 60000); // 60秒刷新一次
