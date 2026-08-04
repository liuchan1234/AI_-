# -*- coding: utf-8 -*-
"""
量化选股助手 - Flask 后端
功能：
  - 每日自动更新数据
  - 智能选股（基于LightGBM）
  - 个股预测
  - 持仓跟踪
"""
import os
import sys
import json
import pickle
import shutil
import datetime
import threading

import pandas as pd
import numpy as np

# AI 新闻分析（模块在 ai_news.py）
try:
    import ai_news
    AI_ENABLED = bool(ai_news.AI_API_KEY)  # 无API key则禁用
    if not AI_ENABLED:
        print("[AI] 未配置 DEEPSEEK_API_KEY，AI新闻分析已禁用")
except Exception as e:
    print(f"[AI] 新闻分析模块导入失败: {e}")
    AI_ENABLED = False

sys.stdout.reconfigure(line_buffering=True)

# ============ 路径 ============
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 支持 Railway Volume 挂载：设置 DATA_DIR 环境变量指向持久卷
# 默认本地用 ./data
DATA_DIR = os.environ.get('DATA_DIR', os.path.join(BASE_DIR, 'data'))
FEATURES_DIR = os.path.join(DATA_DIR, 'features')
MODEL_DIR = os.path.join(DATA_DIR, 'models')

# 数据文件
RAW_DATA_FILE = os.path.join(DATA_DIR, 'hs300_daily.csv.gz')
INDEX_FILE = os.path.join(DATA_DIR, 'index_hs300.csv')
INDUSTRY_FILE = os.path.join(DATA_DIR, 'stock_industry.csv')
FEATURES_FILE = os.path.join(FEATURES_DIR, 'features_enhanced.csv')
MODEL_FILE = os.path.join(MODEL_DIR, 'lgbm_model_enhanced.pkl')

# ============ 因子列表 ============
BASE_FACTORS = [
    'momentum_5', 'momentum_10', 'momentum_20', 'momentum_60',
    'reversal_1', 'reversal_3',
    'volatility_5', 'volatility_20', 'volatility_60', 'atr_20',
    'volume_ratio_5', 'volume_ratio_20',
    'turnover_mean_5', 'turnover_mean_20',
    'price_position_20', 'price_position_60',
    'ma_ratio_5', 'ma_ratio_20', 'ma_ratio_60'
]
EXTRA_FACTORS = [
    'idx_mom_5', 'idx_mom_20', 'idx_mom_60', 'idx_above_ma20', 'idx_above_ma60',
    'idx_market_state', 'idx_vol_20',
    'excess_ret_1', 'excess_ret_5', 'excess_ret_20', 'beta_60',
    'industry_ret_today', 'industry_mom_5', 'industry_mom_20',
    'stock_vs_industry', 'stock_vs_industry_5', 'neutral_mom_20'
]
ALL_FACTORS = BASE_FACTORS + EXTRA_FACTORS

# 行业因子（依赖 industry 列，数据可能缺失）
INDUSTRY_FACTORS = ['industry_ret_today', 'industry_mom_5', 'industry_mom_20',
                    'stock_vs_industry', 'stock_vs_industry_5', 'neutral_mom_20']
# 回测用因子：排除行业因子（回测数据可能无行业列）
BACKTEST_FACTORS = [f for f in ALL_FACTORS if f not in INDUSTRY_FACTORS]


# ================================================================
# 数据计算核心
# ================================================================
def compute_factors(df, index_df):
    """计算所有技术因子 + 指数因子 + 行业因子"""
    df = df.copy()
    df['date'] = pd.to_datetime(df['date'])
    for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'turn', 'pctChg']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')
    # 防御：去重 (code, date)，防止重复行导致因子错乱
    df = df.drop_duplicates(subset=['code', 'date'], keep='last')
    df = df.sort_values(['code', 'date'])

    # --- 指数因子 ---
    idx = index_df.copy()
    idx['date'] = pd.to_datetime(idx['date'])
    for col in ['close', 'pctChg']:
        idx[col] = pd.to_numeric(idx[col], errors='coerce')
    # 防御：去重指数日期（防止merge爆行）
    idx = idx.drop_duplicates(subset='date', keep='last')
    idx = idx.set_index('date')[['close', 'pctChg']].copy()
    idx = idx.sort_index()
    idx['idx_mom_5'] = idx['close'].pct_change(5)
    idx['idx_mom_20'] = idx['close'].pct_change(20)
    idx['idx_mom_60'] = idx['close'].pct_change(60)
    idx['idx_ma20'] = idx['close'].rolling(20).mean()
    idx['idx_ma60'] = idx['close'].rolling(60).mean()
    idx['idx_above_ma20'] = (idx['close'] > idx['idx_ma20']).astype(float)
    idx['idx_above_ma60'] = (idx['close'] > idx['idx_ma60']).astype(float)
    idx['idx_market_state'] = np.where(
        idx['close'] > idx['idx_ma20'], 1.0,
        np.where(idx['close'] > idx['idx_ma60'], 0.5, 0.0)
    )
    idx['idx_vol_20'] = idx['pctChg'].rolling(20).std()
    idx_daily = idx['pctChg'].rename('idx_daily_ret')

    idx_factors = ['idx_mom_5', 'idx_mom_20', 'idx_mom_60', 'idx_above_ma20',
                   'idx_above_ma60', 'idx_market_state', 'idx_vol_20']

    # 关键：按股票日期索引对齐指数因子，缺失的用前值填充（保证日期连续）
    idx_aligned = idx[idx_factors + ['pctChg']].reindex(df['date'].unique()).ffill()
    idx_aligned = idx_aligned.rename(columns={'pctChg': 'idx_daily_ret'})
    df = df.set_index('date').join(idx_aligned).reset_index()

    # 若指数仍缺失（最早日期），用0填充避免全NaN
    for col in idx_factors + ['idx_daily_ret']:
        if col in df.columns:
            df[col] = df[col].fillna(0)

    # 超额收益（必须按股票分组计算，避免不同股票数据混合）
    df['excess_ret_1'] = df['pctChg'] - df['idx_daily_ret']
    df['excess_ret_5'] = df.groupby('code')['excess_ret_1'].transform(lambda x: x.rolling(5).sum())
    df['excess_ret_20'] = df.groupby('code')['excess_ret_1'].transform(lambda x: x.rolling(20).sum())

    # --- 技术因子（按股票） ---
    all_stocks = []
    for code in df['code'].unique():
        s = df[df['code'] == code].sort_values('date').copy()
        s['momentum_5'] = s['close'].pct_change(5)
        s['momentum_10'] = s['close'].pct_change(10)
        s['momentum_20'] = s['close'].pct_change(20)
        s['momentum_60'] = s['close'].pct_change(60)
        s['reversal_1'] = s['close'].pct_change(1)
        s['reversal_3'] = s['close'].pct_change(3)
        s['volatility_5'] = s['close'].pct_change().rolling(5).std()
        s['volatility_20'] = s['close'].pct_change().rolling(20).std()
        s['volatility_60'] = s['close'].pct_change().rolling(60).std()
        s['atr_20'] = s['pctChg'].abs().rolling(20).mean()
        s['volume_ratio_5'] = s['volume'] / s['volume'].rolling(5).mean()
        s['volume_ratio_20'] = s['volume'] / s['volume'].rolling(20).mean()
        s['turnover_mean_5'] = s['turn'].rolling(5).mean()
        s['turnover_mean_20'] = s['turn'].rolling(20).mean()
        s['high_20'] = s['high'].rolling(20).max()
        s['low_20'] = s['low'].rolling(20).min()
        s['price_position_20'] = (s['close'] - s['low_20']) / (s['high_20'] - s['low_20'] + 1e-9)
        s['high_60'] = s['high'].rolling(60).max()
        s['low_60'] = s['low'].rolling(60).min()
        s['price_position_60'] = (s['close'] - s['low_60']) / (s['high_60'] - s['low_60'] + 1e-9)
        s['ma_5'] = s['close'].rolling(5).mean()
        s['ma_20'] = s['close'].rolling(20).mean()
        s['ma_60'] = s['close'].rolling(60).mean()
        s['ma_ratio_5'] = s['close'] / s['ma_5'] - 1
        s['ma_ratio_20'] = s['close'] / s['ma_20'] - 1
        s['ma_ratio_60'] = s['close'] / s['ma_60'] - 1
        # beta（先填充NaN，避免协方差计算失败）
        pct_filled = s['pctChg'].fillna(0)
        idx_filled = s['idx_daily_ret'].fillna(0)
        cov = pct_filled.rolling(60).cov(idx_filled)
        var = idx_filled.rolling(60).var()
        s['beta_60'] = cov / (var + 1e-9)  # 避免除零
        all_stocks.append(s)

    df = pd.concat(all_stocks, ignore_index=True)

    # --- 行业因子（需 industry 列） ---
    if 'industry' in df.columns:
        df['industry'] = df['industry'].fillna('未知')
        # 当日行业平均收益（按日期+行业聚合）
        df['industry_ret_today'] = df.groupby(['date', 'industry'])['pctChg'].transform('mean')

        # 行业动量：先计算每只股票的动量，再按日期+行业聚合平均
        df['_stock_mom_5'] = df.groupby('code')['close'].transform(lambda x: x.pct_change(5))
        df['_stock_mom_20'] = df.groupby('code')['close'].transform(lambda x: x.pct_change(20))
        df['industry_mom_5'] = df.groupby(['date', 'industry'])['_stock_mom_5'].transform('mean')
        df['industry_mom_20'] = df.groupby(['date', 'industry'])['_stock_mom_20'].transform('mean')
        df = df.drop(columns=['_stock_mom_5', '_stock_mom_20'])

        df['stock_vs_industry'] = df['pctChg'] - df['industry_ret_today']
        df['stock_vs_industry_5'] = df.groupby('code')['stock_vs_industry'].transform(
            lambda x: x.rolling(5).sum()
        )
        df['neutral_mom_20'] = df['momentum_20'] - df['industry_mom_20']
    else:
        # 无行业数据时用0填充（避免行业因子全NaN导致回测失败）
        for c in ['industry_ret_today', 'industry_mom_5', 'industry_mom_20',
                  'stock_vs_industry', 'stock_vs_industry_5', 'neutral_mom_20']:
            df[c] = 0

    # 预测标签
    if 'future_return_10' not in df.columns:
        df['future_return_10'] = df.groupby('code')['close'].pct_change(10).shift(-10)

    return df


def prepare_features(df):
    """生成可直接训练/预测的特征表"""
    output_cols = ['date', 'code', 'name', 'industry', 'close'] + ALL_FACTORS + ['future_return_10']
    available = [c for c in output_cols if c in df.columns]
    clean = df[available].copy()
    clean = clean.dropna(subset=ALL_FACTORS)
    return clean


def train_model(features_df, factors=ALL_FACTORS):
    """训练LightGBM模型（用2020-2024训练，保留完整历史特征）"""
    import lightgbm as lgb
    train = features_df[features_df['date'] <= '2024-12-31']
    test = features_df[features_df['date'] >= '2025-01-01']
    if len(train) == 0 or len(test) == 0:
        return None

    X_train = train[factors]
    y_train = train['future_return_10']
    X_test = test[factors]
    y_test = test['future_return_10']

    model = lgb.LGBMRegressor(
        n_estimators=200, max_depth=5, num_leaves=31,
        learning_rate=0.05, min_child_samples=100,
        subsample=0.8, colsample_bytree=0.8,
        reg_alpha=0.1, reg_lambda=0.1,
        random_state=42, n_jobs=-1, verbose=-1
    )
    model.fit(X_train, y_train)

    # 记录测试期IC
    pred = model.predict(X_test)
    test_copy = test.copy()
    test_copy['pred'] = pred
    rank_ics = []
    for date, grp in test_copy.groupby('date'):
        if len(grp) >= 5:
            r = grp['pred'].rank().corr(grp['future_return_10'].rank(), method='spearman')
            if not np.isnan(r):
                rank_ics.append(r)
    rank_ic = float(np.mean(rank_ics)) if rank_ics else 0.0

    # 近期IC（最近30个交易日）——更能反映模型当前状态
    recent_ic = rank_ic
    try:
        # 按日期算每日IC，取最近30天
        daily = []
        for date, grp in test_copy.groupby('date'):
            if len(grp) >= 5:
                r = grp['pred'].rank().corr(grp['future_return_10'].rank(), method='spearman')
                if not np.isnan(r):
                    daily.append((date, r))
        daily.sort(key=lambda x: x[0])
        if len(daily) >= 5:
            recent_days = daily[-min(30, len(daily)):]
            recent_ic = float(np.mean([r for _, r in recent_days]))
    except Exception as e:
        print(f"[IC] 近期IC计算失败: {e}")

    # 计算训练期因子范围（用于置信度评估）
    factor_ranges = {}
    for f in factors:
        factor_ranges[f] = {
            'min': float(train[f].min()),
            'max': float(train[f].max()),
            'mean': float(train[f].mean()),
            'std': float(train[f].std())
        }
    return model, rank_ic, factor_ranges, recent_ic


# ================================================================
# 全局状态
# ================================================================
_state = {
    'raw_df': None,
    'index_df': None,
    'model': None,
    'last_prediction': None,
    'last_update': None,
    'rank_ic': None,
    'recent_ic': None,
    'factor_ranges': None,
    'ai_results': None,      # AI新闻分析结果 {code: {...}}
    'ai_status': '未分析',   # AI分析状态
}


def load_data():
    """加载原始数据"""
    raw = pd.read_csv(RAW_DATA_FILE, encoding='utf-8-sig') if os.path.exists(RAW_DATA_FILE) else None
    index_df = pd.read_csv(INDEX_FILE, encoding='utf-8-sig') if os.path.exists(INDEX_FILE) else None
    return raw, index_df


# ================================================================
# 持久卷数据初始化
# ================================================================
# 数据已改为 Railway 首次部署时全量拉取，不再使用 bootstrap
GIT_DATA_DIR = os.path.join(BASE_DIR, 'bootstrap')  # 保留定义（无文件）
GIT_MODEL_FILE = os.path.join(GIT_DATA_DIR, 'models', 'lgbm_model_enhanced.pkl')

def ensure_data_dir():
    """
    确保数据目录存在。
    数据缺失时不再从 bootstrap 复制（已废弃），
    由 refresh_all 触发全量下载。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(MODEL_DIR, exist_ok=True)
    os.makedirs(FEATURES_DIR, exist_ok=True)
    return True


def download_new_data(raw, index_df):
    """
    增量下载最新行情数据（baostock，免费）
    - 只拉取现有数据最后一天之后的新交易日
    - 下载失败/无新数据 → 返回原数据（优雅降级，不影响预测）
    - 成功 → 更新 raw 和 index_df，并保存到磁盘
    """
    try:
        import baostock as bs
        lg = bs.login()
        if lg.error_code != '0':
            print(f"[下载] baostock登录失败: {lg.error_msg}")
            return raw, index_df, False

        # 确定每个股票最后日期
        raw['date'] = pd.to_datetime(raw['date'])
        last_by_code = raw.groupby('code')['date'].max()
        today_str = datetime.datetime.now().strftime('%Y-%m-%d')

        # 收集每只股票需要下载的起始日（最后日期+1天）
        new_rows = []
        for code, last_date in last_by_code.items():
            start = (last_date + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
            if start > today_str:
                continue
            try:
                rs = bs.query_history_k_data_plus(
                    code,
                    "date,code,open,high,low,close,volume,amount,adjustflag,turn,pctChg",
                    start_date=start, end_date=today_str,
                    frequency="d", adjustflag="2"
                )
                data_list = []
                while (rs.error_code == '0') & rs.next():
                    data_list.append(rs.get_row_data())
                if data_list:
                    new_df = pd.DataFrame(data_list, columns=rs.fields)
                    # 补名称
                    name = raw.loc[raw['code'] == code, 'name'].iloc[0] if len(raw[raw['code'] == code]) else ''
                    new_df['name'] = name
                    new_rows.append(new_df)
            except Exception as e:
                print(f"[下载] {code} 失败: {e}")

        # 增量下载沪深300指数
        index_df['date'] = pd.to_datetime(index_df['date'])
        index_last = index_df['date'].max()
        idx_start = (index_last + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        if idx_start <= today_str:
            try:
                rs = bs.query_history_k_data_plus(
                    "sh.000300",
                    "date,code,open,high,low,close,volume,amount,pctChg",
                    start_date=idx_start, end_date=today_str,
                    frequency="d", adjustflag="2"
                )
                idx_list = []
                while (rs.error_code == '0') & rs.next():
                    idx_list.append(rs.get_row_data())
                if idx_list:
                    new_idx = pd.DataFrame(idx_list, columns=rs.fields)
                    for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'pctChg']:
                        new_idx[col] = pd.to_numeric(new_idx[col], errors='coerce')
                    new_idx['date'] = pd.to_datetime(new_idx['date'])
                    index_df = pd.concat([index_df, new_idx], ignore_index=True).drop_duplicates(subset='date', keep='last')
                    index_df = index_df.sort_values('date').reset_index(drop=True)
                    index_df.to_csv(INDEX_FILE, index=False, encoding='utf-8-sig')
                    print(f"[下载] 指数新增 {len(new_idx)} 条")
            except Exception as e:
                print(f"[下载] 指数下载失败: {e}")

        bs.logout()

        if new_rows:
            new_data = pd.concat(new_rows, ignore_index=True)
            for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'turn', 'pctChg']:
                new_data[col] = pd.to_numeric(new_data[col], errors='coerce')
            new_data['date'] = pd.to_datetime(new_data['date'])
            # 合并并去重
            raw_updated = pd.concat([raw, new_data], ignore_index=True).drop_duplicates(subset=['code', 'date'], keep='last')
            raw_updated = raw_updated.sort_values(['code', 'date']).reset_index(drop=True)
            # 保存
            raw_updated.to_csv(RAW_DATA_FILE, index=False, encoding='utf-8-sig')
            print(f"[下载] 新增 {len(new_data)} 条行情记录")
            return raw_updated, index_df, True

        print(f"[下载] 无新数据（数据已是最新）")
        return raw, index_df, False
    except Exception as e:
        print(f"[下载] 下载异常（继续用旧数据）: {e}")
        return raw, index_df, False


def _flog(msg):
    """带强制刷新的日志（后台线程用）"""
    print(msg)
    sys.stdout.flush()


def _load_industry_map():
    """
    加载行业分类映射 {code: industry}
    优先从本地 stock_industry.csv，否则从 baostock 获取
    """
    # 尝试本地文件
    industry_file = os.path.join(DATA_DIR, 'stock_industry.csv')
    if os.path.exists(industry_file):
        try:
            df = pd.read_csv(industry_file, encoding='utf-8-sig')
            if 'code' in df.columns and 'industry' in df.columns:
                return dict(zip(df['code'].astype(str), df['industry'].astype(str)))
        except Exception:
            pass

    # 从 baostock 获取
    try:
        import baostock as bs
        bs.login()
        rs = bs.query_hs300_stocks()
        stocks = []
        while (rs.error_code == '0') & rs.next():
            stocks.append(rs.get_row_data())
        result = {}
        for row in stocks:
            code = row[1] if len(row) > 1 else ''
            if not code:
                continue
            ind_rs = bs.query_stock_industry(code=code)
            while (ind_rs.error_code == '0') & ind_rs.next():
                r = ind_rs.get_row_data()
                if len(r) > 3 and r[3]:
                    result[code] = r[3]
        bs.logout()
        # 保存到本地
        if result:
            pd.DataFrame([{'code': k, 'industry': v} for k, v in result.items()]
                         ).to_csv(industry_file, index=False, encoding='utf-8-sig')
        return result
    except Exception as e:
        _flog(f"[行业] 获取失败: {e}")
        return {}


def full_download():
    """
    全量下载：从 baostock 拉取 HS300 全部数据（首次部署/无数据时用）
    返回: True=成功, False=失败
    改进：流式保存 + 进度日志，避免看起来卡死
    """
    import baostock as bs
    # 设置全局 socket 超时（防止 baostock 请求挂死）
    import socket
    original_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(20)  # 20秒超时
    try:
        lg = bs.login()
        if lg.error_code != '0':
            _flog(f"[全量下载] baostock登录失败: {lg.error_msg}")
            return False
    finally:
        socket.setdefaulttimeout(original_timeout)

    try:
        # 获取 HS300 成分股（也加超时保护）
        socket.setdefaulttimeout(30)
        rs = bs.query_hs300_stocks()
        stocks = []
        while (rs.error_code == '0') & rs.next():
            stocks.append(rs.get_row_data())
        hs300 = pd.DataFrame(stocks, columns=rs.fields)
        n_stocks = len(hs300)
        _flog(f"[全量下载] 获取 {n_stocks} 只 HS300 成分股")
        socket.setdefaulttimeout(20)  # 下载每只股票用20秒超时

        today_str = datetime.datetime.now().strftime('%Y-%m-%d')
        all_data = []
        ok_count = 0
        fail_count = 0
        for i, (_, row) in enumerate(hs300.iterrows()):
            code = row['code']
            name = row['code_name']
            try:
                rs = bs.query_history_k_data_plus(
                    code,
                    "date,code,open,high,low,close,volume,amount,adjustflag,turn,pctChg",
                    start_date='2019-01-01', end_date=today_str,
                    frequency="d", adjustflag="2"
                )
                data_list = []
                while (rs.error_code == '0') & rs.next():
                    data_list.append(rs.get_row_data())
                if data_list:
                    df = pd.DataFrame(data_list, columns=rs.fields)
                    df['name'] = name
                    all_data.append(df)
                    ok_count += 1
                else:
                    fail_count += 1
            except Exception as e:
                fail_count += 1
                if fail_count <= 5:  # 只打印前几个错误，避免刷屏
                    _flog(f"[全量下载] {code} 失败: {e}")
            # 每50只打印一次进度
            if (i + 1) % 50 == 0:
                _flog(f"[全量下载] 进度: {i+1}/{n_stocks}, 成功{ok_count}, 失败{fail_count}")

        _flog(f"[全量下载] 完成: 成功{ok_count}, 失败{fail_count}")

        if not all_data:
            _flog("[全量下载] 未获取到任何数据")
            return False

        raw = pd.concat(all_data, ignore_index=True)
        for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'turn', 'pctChg']:
            raw[col] = pd.to_numeric(raw[col], errors='coerce')
        raw['date'] = pd.to_datetime(raw['date'])
        raw = raw.dropna(subset=['close'])
        raw = raw.sort_values(['code', 'date']).reset_index(drop=True)

        # 合并行业分类（缺失行业会导致行业因子全NaN，回测失败）
        if 'industry' not in raw.columns:
            try:
                industry_map = _load_industry_map()
                if industry_map:
                    raw['industry'] = raw['code'].map(industry_map)
                    _flog(f"[全量下载] 已合并行业分类: {raw['industry'].notna().sum()} 条有行业")
            except Exception as e:
                _flog(f"[全量下载] 行业合并失败: {e}")
                raw['industry'] = '未知'

        raw.to_csv(RAW_DATA_FILE, index=False, encoding='utf-8-sig')
        _flog(f"[全量下载] 个股数据已保存: {len(raw)} 条, {raw['code'].nunique()} 只")

        # 下载指数
        rs = bs.query_history_k_data_plus(
            "sh.000300",
            "date,code,open,high,low,close,volume,amount,pctChg",
            start_date='2019-01-01', end_date=today_str,
            frequency="d", adjustflag="2"
        )
        idx_list = []
        while (rs.error_code == '0') & rs.next():
            idx_list.append(rs.get_row_data())
        if idx_list:
            idx = pd.DataFrame(idx_list, columns=rs.fields)
            for col in ['open', 'high', 'low', 'close', 'volume', 'amount', 'pctChg']:
                idx[col] = pd.to_numeric(idx[col], errors='coerce')
            idx['date'] = pd.to_datetime(idx['date'])
            idx = idx.dropna(subset=['close'])
            idx.to_csv(INDEX_FILE, index=False, encoding='utf-8-sig')
            _flog(f"[全量下载] 指数数据: {len(idx)} 条")
        return True
    except Exception as e:
        _flog(f"[全量下载] 异常: {e}")
        return False
    finally:
        try:
            bs.logout()
        except Exception:
            pass


def refresh_all():
    """核心：下载新数据→计算因子→训练模型→预测"""
    try:
        raw, index_df = load_data()
        # 无数据 → 全量下载（首次部署）
        if raw is None or index_df is None:
            print("[刷新] 无数据，尝试全量下载（首次部署）")
            ok = full_download()
            if not ok:
                print("[刷新] 全量下载失败，无法继续")
                return False
            raw, index_df = load_data()
            if raw is None or index_df is None:
                return False

        # 第一步：增量下载最新行情（失败则回退旧数据，不影响预测）
        raw, index_df, downloaded = download_new_data(raw, index_df)

        features_df = compute_factors(raw, index_df)
        # 重新训练（每次更新都用全量数据训练）
        result = train_model(features_df)
        if result is None:
            return False
        model, rank_ic, factor_ranges, recent_ic = result

        # 最新一天预测
        latest_date = features_df['date'].max()
        latest = features_df[features_df['date'] == latest_date]
        X = latest[ALL_FACTORS]
        preds = model.predict(X)
        latest = latest.copy()
        latest['predicted_return'] = preds
        latest = latest.sort_values('predicted_return', ascending=False).reset_index(drop=True)
        latest['rank'] = latest.index + 1

        # 保存模型和数据（不保存 features_enhanced.csv，避免388MB占用）
        os.makedirs(MODEL_DIR, exist_ok=True)
        with open(MODEL_FILE, 'wb') as f:
            pickle.dump(model, f)

        # 原子性写入预测结果：先写临时文件，再rename
        pred_file = os.path.join(DATA_DIR, 'latest_prediction.csv')
        temp_file = pred_file + '.tmp'
        latest.to_csv(temp_file, index=False, encoding='utf-8-sig')
        if os.path.exists(pred_file):
            os.remove(pred_file)
        os.rename(temp_file, pred_file)

        # 保存预测追踪快照（Top10，供10天后验证）
        _save_prediction_snapshot(latest, latest_date)

        # 原子性更新全局状态：使用新字典，一次性替换
        new_state = {
            'raw_df': raw,
            'index_df': index_df,
            'model': model,
            'last_prediction': latest,
            'last_update': datetime.datetime.now(),
            'rank_ic': rank_ic,
            'recent_ic': recent_ic,
            'factor_ranges': factor_ranges,
            'ai_results': _state.get('ai_results'),  # 保留AI结果
            'ai_status': _state.get('ai_status', '未分析'),
        }
        _state.update(new_state)

        # 缓存到文件（便于下次启动恢复）
        try:
            with open(os.path.join(DATA_DIR, 'rank_ic.txt'), 'w') as f:
                f.write(str(rank_ic))
            with open(os.path.join(DATA_DIR, 'recent_ic.txt'), 'w') as f:
                f.write(str(recent_ic))
            with open(os.path.join(DATA_DIR, 'last_update.txt'), 'w') as f:
                f.write(_state['last_update'].strftime('%Y-%m-%d %H:%M:%S'))
            # 保存因子范围（置信度用）
            with open(os.path.join(DATA_DIR, 'factor_ranges.json'), 'w') as f:
                json.dump(factor_ranges, f)
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"[ERROR] refresh_all: {e}")
        return False


_refresh_lock = threading.Lock()


def _start_background_refresh():
    """后台线程执行refresh_all，不阻塞请求。防止重复启动。"""
    # 用锁保护整个检查-启动过程，确保线程安全
    acquired = _refresh_lock.acquire(blocking=False)
    if not acquired:
        # 已有线程在刷新，直接返回
        return

    def worker():
        try:
            ok = refresh_all()
            _flog(f"[后台] 数据刷新完成: {ok}")
        except Exception as e:
            _flog(f"[后台] 数据刷新异常: {e}")
        finally:
            _refresh_lock.release()

    t = threading.Thread(target=worker, daemon=True)
    t.start()


def calculate_confidence(row, factor_ranges):
    """
    计算真正的预测置信度（0-100）
    原理：检查当前特征是否在训练数据范围内
    - 在范围内 → 高置信（模型熟悉的情况）
    - 超出范围 → 低置信（模型在"没见过的情况"里预测）
    """
    if not factor_ranges:
        return 50  # 无因子范围数据，给个中性值

    scores = []
    for f, stats in factor_ranges.items():
        if f not in row.index:
            continue
        value = row[f]
        if pd.isna(value):
            continue
        fmin = stats['min']
        fmax = stats['max']
        fmean = stats['mean']
        fstd = stats['std']

        # 范围检查：是否在训练范围内
        if fmin <= value <= fmax:
            range_score = 100
        else:
            # 超出范围，按超出多少个标准差扣分
            if value < fmin:
                distance = (fmin - value) / (fstd if fstd > 0 else 1)
            else:
                distance = (value - fmax) / (fstd if fstd > 0 else 1)
            range_score = max(0, 100 - distance * 25)  # 每超出1个std扣25分

        # 极端值检查：远离均值（即使范围内也降低置信）
        z_score = abs(value - fmean) / (fstd if fstd > 0 else 1)
        extreme_penalty = max(0, z_score - 3) * 10  # 超过3个std开始扣分

        scores.append(min(range_score, max(0, 100 - extreme_penalty)))

    if not scores:
        return 50
    return round(float(np.mean(scores)), 0)


def ensure_ready():
    """确保数据/模型已加载，若没有则刷新"""
    if _state['model'] is None and os.path.exists(MODEL_FILE):
        try:
            with open(MODEL_FILE, 'rb') as f:
                _state['model'] = pickle.load(f)
        except Exception as e:
            print(f"[ERROR] 模型加载失败: {e}")
            _state['model'] = None

    if _state['model'] is not None:
        # 加载因子范围（置信度用）
        ranges_file = os.path.join(DATA_DIR, 'factor_ranges.json')
        if os.path.exists(ranges_file):
            try:
                with open(ranges_file, 'r') as f:
                    _state['factor_ranges'] = json.load(f)
            except Exception:
                _state['factor_ranges'] = None
        # 加载AI新闻分析结果（如有）
        ai_file = os.path.join(DATA_DIR, 'ai_results.json')
        if os.path.exists(ai_file):
            try:
                with open(ai_file, 'r', encoding='utf-8') as f:
                    ai_data = json.load(f)
                _state['ai_results'] = ai_data.get('results', {})
                _state['ai_status'] = ai_data.get('status', '已完成')
            except Exception:
                _state['ai_results'] = None
        # 加载预测结果（损坏则置空，触发刷新）
        pred_file = os.path.join(DATA_DIR, 'latest_prediction.csv')
        try:
            _state['last_prediction'] = pd.read_csv(
                pred_file, encoding='utf-8-sig')
        except Exception as e:
            print(f"[ERROR] latest_prediction.csv 无法读取: {e}")
            _state['last_prediction'] = None
        # 加载原始数据
        _state['raw_df'], _state['index_df'] = load_data()
        # 从缓存恢复IC（若无缓存，用特征表重算）
        _state['rank_ic'] = _load_cached_rank_ic()
        _state['recent_ic'] = _load_cached_recent_ic()
        _state['last_update'] = _load_last_update()
    # 数据缺失 或 无因子范围（旧版本数据）时，触发后台刷新重建
    if (_state['model'] is None or _state['last_prediction'] is None
            or _state.get('factor_ranges') is None):
        _start_background_refresh()
    return _state['model'] is not None and _state['last_prediction'] is not None


def _file_encoding_bad(path):
    """检查CSV文件是否能正常UTF-8解码"""
    if not os.path.exists(path):
        return True
    try:
        pd.read_csv(path, encoding='utf-8-sig', nrows=3)
        return False
    except Exception:
        return True


def _load_cached_rank_ic():
    """从缓存文件读取Rank IC"""
    ic_file = os.path.join(DATA_DIR, 'rank_ic.txt')
    if os.path.exists(ic_file):
        try:
            with open(ic_file, 'r') as f:
                return float(f.read().strip())
        except Exception:
            pass
    return None


def _load_cached_recent_ic():
    """从缓存文件读取近期IC"""
    ic_file = os.path.join(DATA_DIR, 'recent_ic.txt')
    if os.path.exists(ic_file):
        try:
            with open(ic_file, 'r') as f:
                return float(f.read().strip())
        except Exception:
            pass
    return None


def _load_last_update():
    """读取上次更新时间"""
    ts_file = os.path.join(DATA_DIR, 'last_update.txt')
    if os.path.exists(ts_file):
        try:
            with open(ts_file, 'r') as f:
                return datetime.datetime.strptime(f.read().strip(), '%Y-%m-%d %H:%M:%S')
        except Exception:
            pass
    return None


# ================================================================
# Flask App
# ================================================================
from flask import Flask, render_template, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# 确保启动时数据就绪
# 注意：before_request 不做重活，避免阻塞健康检查
@app.before_request
def before_request():
    # 健康检查直接放行
    if request.path == '/health':
        return None
    # 快速检查：只在没数据时尝试加载（从缓存，不触发下载/训练）
    if _state['model'] is None:
        ensure_ready()  # 从磁盘/缓存快速加载，不阻塞太久

@app.route('/health')
def health():
    """健康检查：立即返回，不触发重活"""
    return jsonify({'status': 'ok', 'ready': _state['model'] is not None})


@app.route('/api/data_status')
def api_data_status():
    """返回数据状态和下次更新时间"""
    if _state['last_prediction'] is None:
        return jsonify({'error': 'no data'}), 500

    latest = _state['last_prediction']
    latest_date = pd.to_datetime(latest['date'].iloc[0])
    now = datetime.datetime.now()

    # 判断市场状态
    weekday = now.weekday()  # 0=Monday, 6=Sunday
    hour = now.hour

    if weekday >= 5:  # 周末
        market_state = 'closed_weekend'
        next_update = '下周一 16:05'
        status_text = '休市中'
        status_class = 'info'
    elif hour < 9 or (hour == 9 and now.minute < 30):
        market_state = 'pre_market'
        next_update = '今日 16:05'
        status_text = '开盘前'
        status_class = 'info'
    elif hour < 15:
        market_state = 'trading'
        next_update = '今日 16:05'
        status_text = '交易中'
        status_class = 'warning'
    else:
        market_state = 'post_market'
        next_update = '明日 16:05'
        status_text = '已收盘'
        status_class = 'success'

    data_lag = (now.date() - latest_date.date()).days
    is_fresh = data_lag <= 1

    return jsonify({
        'latest_date': latest_date.strftime('%Y-%m-%d'),
        'data_lag_days': data_lag,
        'market_state': market_state,
        'status_text': status_text,
        'status_class': status_class,
        'next_update': next_update,
        'is_fresh': is_fresh,
        'current_time': now.strftime('%H:%M')
    })


@app.route('/api/historical_performance')
def api_historical_performance():
    """
    返回模型历史表现统计
    基于预测追踪记录，计算近期胜率和平均收益
    """
    try:
        if not os.path.exists(TRACK_FILE):
            return jsonify({
                'has_data': False,
                'message': '暂无历史验证数据'
            })

        with open(TRACK_FILE, 'r', encoding='utf-8') as f:
            history = json.load(f)

        # 只统计已验证的记录
        verified = [h for h in history if h.get('verified')]
        if not verified:
            return jsonify({
                'has_data': False,
                'message': '暂无已验证的预测记录'
            })

        # 取最近30天的记录
        recent = verified[-min(30, len(verified)):]

        # 统计指标
        total_predictions = 0
        total_hits = 0
        predicted_returns = []
        actual_returns = []

        for rec in recent:
            for stock in rec.get('stocks', []):
                if stock.get('actual') is not None:
                    total_predictions += 1
                    pred = stock.get('predicted', 0)
                    actual = stock.get('actual', 0)

                    predicted_returns.append(pred)
                    actual_returns.append(actual)

                    # 方向命中：预测和实际同涨同跌
                    if (pred > 0 and actual > 0) or (pred < 0 and actual < 0):
                        total_hits += 1

        if total_predictions == 0:
            return jsonify({
                'has_data': False,
                'message': '暂无完整的验证数据'
            })

        # 计算统计指标
        hit_rate = round(total_hits / total_predictions * 100, 1)
        avg_predicted = round(sum(predicted_returns) / len(predicted_returns), 2)
        avg_actual = round(sum(actual_returns) / len(actual_returns), 2)

        # 与大盘对比（简化：假设大盘平均0%，实际应该从指数数据计算）
        # TODO: 从index_df计算同期大盘收益
        outperform = avg_actual  # 简化版本

        # 最近一次验证
        latest = verified[-1]
        latest_date = latest.get('date', '')
        latest_stocks = latest.get('stocks', [])
        latest_verified_count = len([s for s in latest_stocks if s.get('actual') is not None])
        latest_hit_count = len([s for s in latest_stocks if s.get('hit') is True])

        return jsonify({
            'has_data': True,
            'total_predictions': total_predictions,
            'hit_rate': hit_rate,
            'avg_predicted': avg_predicted,
            'avg_actual': avg_actual,
            'outperform': outperform,
            'period_days': len(recent),
            'latest_verify': {
                'date': latest_date,
                'hit_rate': round(latest_hit_count / latest_verified_count * 100, 1) if latest_verified_count > 0 else 0,
                'verified_count': latest_verified_count
            }
        })
    except Exception as e:
        print(f"[ERROR] 历史表现统计失败: {e}")
        return jsonify({
            'has_data': False,
            'message': f'统计失败: {str(e)}'
        }), 500


@app.route('/api/charts/index_trend')
def api_charts_index_trend():
    """首页：沪深300近期走势（近120个交易日）"""
    if _state['index_df'] is None:
        return jsonify({'dates': [], 'values': []})
    idx = _state['index_df'].copy()
    idx['date'] = pd.to_datetime(idx['date'])
    idx = idx.sort_values('date').tail(120)
    return jsonify({
        'dates': [d.strftime('%m-%d') for d in idx['date']],
        'values': [round(float(v), 2) for v in idx['close']],
    })


@app.route('/api/charts/ic_trend')
def api_charts_ic_trend():
    """首页：模型IC趋势"""
    # 用预测数据的RankIC时序（若已计算）
    return jsonify({'dates': [], 'values': [], 'rank_ic': _state.get('rank_ic')})


@app.route('/api/charts/kline')
def api_charts_kline():
    """个股预测页：K线 + 预测区间"""
    code = request.args.get('code', '')
    if _state['raw_df'] is None:
        return jsonify({'error': 'no data'}), 500
    raw = _state['raw_df']
    match = raw[raw['code'] == code]
    if len(match) == 0:
        return jsonify({'error': 'not found'}), 404
    k = match.sort_values('date').tail(60)
    k['date'] = pd.to_datetime(k['date'])
    return jsonify({
        'dates': [d.strftime('%m-%d') for d in k['date']],
        'k': [[round(float(r['open']), 2), round(float(r['close']), 2),
               round(float(r['low']), 2), round(float(r['high']), 2)]
              for _, r in k.iterrows()],
    })


@app.route('/api/charts/sparkline')
def api_charts_sparkline():
    """选股页：Top N股票近20日迷你走势"""
    if _state['raw_df'] is None:
        return jsonify({})
    raw = _state['raw_df']
    result = {}
    for code in request.args.getlist('code'):
        match = raw[raw['code'] == code].sort_values('date').tail(20)
        if len(match) > 0:
            result[code] = [round(float(v), 2) for v in match['close']]
    return jsonify(result)


# ================================================================
# 预测验证
# ================================================================
TRACK_FILE = os.path.join(DATA_DIR, 'prediction_track.json')


def _save_prediction_snapshot(latest, latest_date):
    """
    保存预测快照（Top10）：记录预测日期、股票、预测收益、目标价
    供10天后自动验证
    """
    try:
        track_file = TRACK_FILE
        # 加载已有追踪记录
        history = []
        if os.path.exists(track_file):
            try:
                with open(track_file, 'r', encoding='utf-8') as f:
                    history = json.load(f)
            except Exception:
                history = []

        top10 = latest.head(10)
        snapshot_date = str(pd.Timestamp(latest_date).date())
        # 防止重复（同一天只存一次）
        history = [h for h in history if h.get('date') != snapshot_date]

        snapshot = {
            'date': snapshot_date,
            'target_date': None,  # 10个交易日后，稍后计算
            'verified': False,
            'stocks': []
        }
        for _, r in top10.iterrows():
            cur = float(r['close'])
            pred = float(r['predicted_return'])
            snapshot['stocks'].append({
                'code': str(r['code']),
                'name': str(r['name']),
                'close': round(cur, 2),
                'predicted': round(pred * 100, 2),
                'target': round(cur * (1 + pred), 2),
                'actual': None,
                'hit': None,
            })

        # 计算10个交易日后的日期（用真实交易日数据）
        raw = _state['raw_df']
        raw['date'] = pd.to_datetime(raw['date'])
        dates = sorted(raw['date'].unique())
        after = [d for d in dates if d > pd.Timestamp(snapshot_date)]
        if len(after) >= 10:
            snapshot['target_date'] = str(after[9].date())

        history.append(snapshot)
        # 只保留最近60条
        history = history[-60:]

        # 原子性写入：先写临时文件，再rename
        temp_file = track_file + '.tmp'
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False, indent=1)
        if os.path.exists(track_file):
            os.remove(track_file)
        os.rename(temp_file, track_file)
    except Exception as e:
        print(f"[追踪] 保存快照失败: {e}")


def _verify_snapshots():
    """检查是否有已到期的预测快照需要验证"""
    try:
        if not os.path.exists(TRACK_FILE):
            return
        with open(TRACK_FILE, 'r', encoding='utf-8') as f:
            history = json.load(f)

        raw = _state['raw_df']
        changed = False
        for snap in history:
            if snap.get('verified'):
                continue
            target_date = snap.get('target_date')
            if not target_date:
                continue
            # 检查目标日期是否有数据（已到期）
            tdt = pd.Timestamp(target_date)
            has_data = (raw['date'] >= tdt).any()
            if not has_data:
                continue
            # 验证每只股票
            for stock in snap['stocks']:
                actual = _future_return(stock['code'], snap['date'])
                if actual is not None:
                    stock['actual'] = round(actual * 100, 2)
                    stock['hit'] = bool((stock['predicted'] > 0) == (actual > 0))
            snap['verified'] = True
            changed = True

        if changed:
            # 原子性写入：先写临时文件，再rename
            temp_file = TRACK_FILE + '.tmp'
            with open(temp_file, 'w', encoding='utf-8') as f:
                json.dump(history, f, ensure_ascii=False, indent=1)
            if os.path.exists(TRACK_FILE):
                os.remove(TRACK_FILE)
            os.rename(temp_file, TRACK_FILE)
    except Exception as e:
        print(f"[追踪] 验证快照失败: {e}")


@app.route('/api/verify/tracking')
def api_verify_tracking():
    """获取预测追踪记录"""
    _verify_snapshots()
    if not os.path.exists(TRACK_FILE):
        return jsonify({'records': []})
    try:
        with open(TRACK_FILE, 'r', encoding='utf-8') as f:
            history = json.load(f)
        return jsonify({'records': list(reversed(history))})
    except Exception:
        return jsonify({'records': []})


def _future_return(code, date, days=10):
    """计算某股票在date之后的days个交易日的实际收益"""
    raw = _state['raw_df']
    stock = raw[raw['code'] == code].copy()
    stock['date'] = pd.to_datetime(stock['date'])
    stock = stock.sort_values('date')
    target = pd.Timestamp(date)
    after = stock[stock['date'] > target]
    if len(after) >= days:
        start = stock[stock['date'] <= target]['close'].iloc[-1]
        end = after.iloc[days - 1]['close']
        return (end - start) / start
    return None


def _resolve_valid_date(features, target, max_back=10):
    """
    解析有效的回测日期：若目标日无数据，向前回溯到最近有完整因子的交易日
    改进：按交易日回溯，而非自然日
    """
    all_dates = sorted(features['date'].unique())

    # 找到目标日期或之前最近的交易日作为起点
    before = [d for d in all_dates if d <= target]
    if not before:
        return None

    # 从起点开始，向前查找最多 max_back 个交易日
    for i in range(min(max_back + 1, len(before))):
        d = before[-(i + 1)]  # 从最近的交易日向前查找
        day = features[features['date'] == d]
        if len(day.dropna(subset=BACKTEST_FACTORS)) >= 5:
            return d

    # 兜底：返回最近的交易日（即使因子不全）
    return before[-1]


@app.route('/api/verify/backtest')
def api_verify_backtest():
    """
    历史回测验证：模拟历史某天用模型选股，看10天后实际收益
    参数: date=YYYY-MM-DD, top_n=10
    """
    if _state['model'] is None or _state['raw_df'] is None:
        return jsonify({'error': 'no data'}), 500

    date_str = request.args.get('date', '')
    top_n = int(request.args.get('top_n', 10))
    if not date_str:
        return jsonify({'error': '需要date参数'}), 400

    try:
        target = pd.Timestamp(date_str)
    except Exception:
        return jsonify({'error': '日期格式错误'}), 400

    try:
        # 用截止到目标日期的数据计算因子
        raw = _state['raw_df'].copy()
        raw['date'] = pd.to_datetime(raw['date'])
        idx = _state['index_df'].copy()
        idx['date'] = pd.to_datetime(idx['date'])

        # 只取目标日期及之前的数据（避免未来函数）
        raw_cut = raw[raw['date'] <= target]
        idx_cut = idx[idx['date'] <= target]

        if len(raw_cut) == 0:
            r_min = str(raw['date'].min().date())
            r_max = str(raw['date'].max().date())
            return jsonify({'error': f'该日期无数据。数据范围: {r_min} 至 {r_max}'}), 404

        # 计算因子（用历史数据，无未来信息）
        features = compute_factors(raw_cut, idx_cut)

        # 解析目标日期：若目标日无因子数据，向前回溯最近的有数据交易日（最多10天）
        target = _resolve_valid_date(features, target)
        if target is None:
            n_dates = int(features['date'].nunique())
            return jsonify({'error': f'该日期附近无有效数据。features日期数: {n_dates}'}), 404

        day_full = features[features['date'] == target].copy()
        day = day_full.dropna(subset=ALL_FACTORS)
        if len(day) < 5:
            # 详细诊断：目标日原始行数 + 关键因子NaN情况
            n_raw = len(day_full)
            n_dates_f = int(features['date'].nunique())
            nan_info = {}
            for f in ALL_FACTORS[:6]:
                if f in day_full.columns:
                    nan_info[f] = round(float(day_full[f].isna().mean()), 2)
            _flog(f"[回测] {str(target.date())} 有效{len(day)}只/原始{n_raw}只, raw_cut={len(raw_cut)}, 日期{n_dates_f}, 股票数{raw_cut['code'].nunique()}, 因子NaN: {nan_info}")
            r_min = str(raw['date'].min().date())
            r_max = str(raw['date'].max().date())
            return jsonify({'error': f'{str(target.date())} 有效数据不足({len(day)}只)，数据范围 {r_min}~{r_max}'}), 404

        # 预测
        X = day[ALL_FACTORS]
        preds = _state['model'].predict(X)
        day = day.copy()
        day['predicted_return'] = preds

        # 排序取TopN
        day = day.sort_values('predicted_return', ascending=False).head(top_n)

        # 计算实际收益（未到期股票标记为待验证，不丢弃）
        results = []
        hit = 0
        pending = 0
        for _, r in day.iterrows():
            actual = _future_return(r['code'], target)
            pred = float(r['predicted_return'])
            if actual is None:
                pending += 1
                results.append({
                    'code': str(r['code']),
                    'name': str(r['name']),
                    'close': round(float(r['close']), 2),
                    'predicted': round(pred * 100, 2),
                    'actual': None,
                    'hit': None,
                    'pending': True,
                })
                continue
            correct = bool((pred > 0) == (actual > 0))  # 方向一致即命中
            if correct:
                hit += 1
            results.append({
                'code': str(r['code']),
                'name': str(r['name']),
                'close': round(float(r['close']), 2),
                'predicted': round(pred * 100, 2),
                'actual': round(actual * 100, 2),
                'hit': correct,
                'pending': False,
            })

        verified = [r for r in results if not r.get('pending')]
        total = len(verified)
        hit_rate = round(hit / total * 100, 1) if total > 0 else 0
        avg_pred = round(sum(r['predicted'] for r in verified) / total, 2) if total > 0 else 0
        avg_actual = round(sum(r['actual'] for r in verified) / total, 2) if total > 0 else 0

        return jsonify({
            'date': str(target.date()),
            'top_n': len(results),
            'verified_count': total,
            'pending_count': pending,
            'hit_rate': hit_rate,
            'hit_count': hit,
            'avg_predicted': avg_pred,
            'avg_actual': avg_actual,
            'results': results,
        })
    except Exception as e:
        print(f"[ERROR] 回测验证失败: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/verify/stock')
def api_verify_stock():
    """
    个股回测验证：指定股票+日期，看模型预测 vs 实际收益
    参数: code=股票代码, date=YYYY-MM-DD
    """
    if _state['model'] is None or _state['raw_df'] is None:
        return jsonify({'error': 'no data'}), 500

    code = request.args.get('code', '')
    date_str = request.args.get('date', '')
    if not code or not date_str:
        return jsonify({'error': '需要code和date参数'}), 400

    # 规范化股票代码（兼容 600588 / sh.600588 / 300476 / sz.300476）
    code_clean = code.strip()
    if '.' not in code_clean:
        if code_clean.startswith(('6', '5', '9')):
            code_clean = 'sh.' + code_clean
        else:
            code_clean = 'sz.' + code_clean
    raw = _state['raw_df']
    if code_clean not in raw['code'].astype(str).values:
        return jsonify({'error': f'未找到股票 {code}'}), 404

    try:
        target = pd.Timestamp(date_str)
    except Exception:
        return jsonify({'error': '日期格式错误'}), 400

    try:
        # 用截止到目标日期的数据计算因子（避免未来函数）
        raw_df = raw.copy()
        raw_df['date'] = pd.to_datetime(raw_df['date'])
        idx = _state['index_df'].copy()
        idx['date'] = pd.to_datetime(idx['date'])

        raw_cut = raw_df[raw_df['date'] <= target]
        idx_cut = idx[idx['date'] <= target]

        # 找到该股在目标日期及之前的数据
        stock_raw = raw_cut[raw_cut['code'] == code_clean]
        if len(stock_raw) == 0:
            return jsonify({'error': '该日期无此股票数据'}), 404

        # 计算该股在目标日期的因子
        features = compute_factors(raw_cut, idx_cut)
        day = features[features['code'] == code_clean].copy()
        # 取目标日期或之前的最近一天
        day = day[day['date'] <= target].sort_values('date')
        if len(day) == 0:
            return jsonify({'error': '该日期无因子数据'}), 404
        latest_row = day.iloc[-1]
        actual_target = latest_row['date']

        # 检查因子是否完整
        missing = [f for f in ALL_FACTORS if pd.isna(latest_row[f])]
        if len(missing) > 5:
            return jsonify({'error': f'该日期因子不完整，缺失{len(missing)}个'}), 404

        # 模型预测
        X = latest_row[ALL_FACTORS].values.reshape(1, -1)
        pred = float(_state['model'].predict(X)[0])

        # 实际收益（10天后）
        actual = _future_return(code_clean, actual_target)

        # 因子快照（供展示）
        factor_snapshot = {}
        for f in ['momentum_20', 'momentum_60', 'price_position_20', 'volume_ratio_20']:
            if f in latest_row.index:
                v = latest_row[f]
                factor_snapshot[f] = round(float(v), 4) if pd.notna(v) else None

        return jsonify({
            'code': code_clean,
            'name': str(latest_row.get('name', code_clean)),
            'date': str(pd.Timestamp(actual_target).date()),
            'close': round(float(latest_row['close']), 2),
            'predicted': round(pred * 100, 2),
            'actual': round(actual * 100, 2) if actual is not None else None,
            'hit': bool((pred > 0) == (actual > 0)) if actual is not None else None,
            'pending': actual is None,
            'factors': factor_snapshot,
        })
    except Exception as e:
        print(f"[ERROR] 个股回测失败: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/verify/available_dates')
def api_verify_available_dates():
    """返回可用于回测的历史日期（最近100个交易日）"""
    if _state['raw_df'] is None:
        return jsonify({'dates': []})
    raw = _state['raw_df']
    raw['date'] = pd.to_datetime(raw['date'])
    dates = sorted(raw['date'].unique())

    # 返回所有交易日（最新到数据最后一天），用户可选任意日期
    # 未到期（10天后无数据）的日期，回测会标记为"待验证"
    n_days = len(dates)
    return jsonify({
        'dates': [d.strftime('%Y-%m-%d') for d in dates[-200:]],  # 最近200个交易日
        'latest_data': str(dates[-1].date()),
        'today': str(pd.Timestamp.now().date()),
        'total_trading_days': n_days,
        'available_count': min(n_days, 200),
    })


# 全局各页面共享的 data
def get_summary():
    """首页看板数据"""
    if _state['last_prediction'] is None or _state['index_df'] is None:
        return {}
    latest = _state['last_prediction']
    idx = _state['index_df']
    idx_d = idx.copy()
    idx_d['date'] = pd.to_datetime(idx_d['date'])
    idx_d = idx_d.sort_values('date')
    last_idx_row = idx_d.iloc[-1]

    # 用近期IC（最近30天）判断模型当前状态，更准确
    # 近期IC波动大，阈值相应放宽
    recent_ic = _state.get('recent_ic')
    overall_ic = _state.get('rank_ic') or 0
    if recent_ic is not None:
        ic = recent_ic
        if ic >= 0.10:
            advice = "可加大仓位(5-10只)"
            adv_level = "high"
        elif ic >= 0.05:
            advice = "正常仓位(3-5只)"
            adv_level = "mid"
        elif ic >= 0.02:
            advice = "轻仓试探(1-2只)"
            adv_level = "low"
        else:
            advice = "建议观望/空仓"
            adv_level = "danger"
    else:
        # 无近期IC时用历史平均IC
        ic = overall_ic
        if ic >= 0.05:
            advice = "可加大仓位(5-10只)"
            adv_level = "high"
        elif ic >= 0.03:
            advice = "正常仓位(3-5只)"
            adv_level = "mid"
        elif ic >= 0.02:
            advice = "轻仓试探(1-2只)"
            adv_level = "low"
        else:
            advice = "建议观望/空仓"
            adv_level = "danger"

    # 大盘状态
    if last_idx_row.get('close', 0) > (idx_d['close'].rolling(20).mean().iloc[-1] if len(idx_d)>20 else 0):
        market_state = "牛 (指数在20日线上)"
    else:
        market_state = "熊/震荡 (指数在20日线下)"

    top5 = latest.head(5)[['rank', 'code', 'name', 'close', 'predicted_return']].to_dict('records')

    return {
        'date': idx_d['date'].max().strftime('%Y-%m-%d'),
        'index_close': round(float(last_idx_row['close']), 2),
        'index_pct': round(float(last_idx_row.get('pctChg', 0)), 2),
        'market_state': market_state,
        'ic': round(ic, 4),
        'recent_ic': round(recent_ic, 4) if recent_ic is not None else None,
        'advice': advice,
        'adv_level': adv_level,
        'last_update': _state['last_update'].strftime('%Y-%m-%d %H:%M') if _state['last_update'] else '-',
        'top5': top5,
    }


@app.route('/')
def index():
    s = get_summary()
    import json as _json
    # 行业列表（供筛选下拉）
    industries = []
    if _state['raw_df'] is not None and 'industry' in _state['raw_df'].columns:
        industries = sorted(_state['raw_df']['industry'].dropna().unique().tolist())
    kwargs = {
        'date': s.get('date', ''),
        'index_close': s.get('index_close', '--'),
        'index_pct': s.get('index_pct', 0),
        'market_state': s.get('market_state', '--'),
        'ic': s.get('ic', 0),
        'recent_ic': s.get('recent_ic'),
        'advice': s.get('advice', '--'),
        'last_update': s.get('last_update', '-'),
        'top5_json': _json.dumps(s.get('top5', []), ensure_ascii=False),
        'industries_json': _json.dumps(industries, ensure_ascii=False),
    }
    return render_template('index.html', **kwargs)


@app.route('/api/select_stock')
def api_select_stock():
    """智能选股API"""
    if _state['last_prediction'] is None:
        return jsonify({'error': 'no data'}), 500
    latest = _state['last_prediction']
    top_n = int(request.args.get('top_n', 10))
    min_conf = float(request.args.get('min_conf', 0.0))
    industry = request.args.get('industry', '')
    exclude = request.args.get('exclude', '')

    df = latest.copy()
    if industry and industry != '全部':
        df = df[df['industry'] == industry]
    if exclude == 'st' and 'name' in df.columns:
        df = df[~df['name'].astype(str).str.contains('ST', na=False)]

    df = df.head(top_n)
    # 真正的置信度：检查特征是否在训练范围内
    factor_ranges = _state.get('factor_ranges')
    records = [{
        'rank': i + 1,
        'code': r['code'],
        'name': r['name'],
        'close': round(float(r['close']), 2),
        'predicted_return': round(float(r['predicted_return']) * 100, 2),
        'confidence': int(calculate_confidence(r, factor_ranges)),
        'industry': r.get('industry', ''),
    } for i, (idx, r) in enumerate(df.iterrows())]

    return jsonify(records)


@app.route('/api/predict')
def api_predict():
    """个股预测API"""
    code = request.args.get('code', '')
    if _state['last_prediction'] is None:
        return jsonify({'error': 'no data'}), 500
    latest = _state['last_prediction']
    match = latest[latest['code'].astype(str).str.contains(code, na=False)]
    if len(match) == 0:
        match = latest[latest['name'].astype(str).str.contains(code, na=False)]
    if len(match) == 0:
        return jsonify({'error': 'not found'}), 404
    row = match.iloc[0]
    cur = float(row['close'])
    pred = float(row['predicted_return'])
    target = cur * (1 + pred)
    optimistic = cur * (1 + pred * 1.3)
    conservative = cur * (1 + pred * 0.5)
    stop_loss = cur * 0.95
    take_profit = cur * 1.08

    return jsonify({
        'code': row['code'],
        'name': row['name'],
        'industry': row.get('industry', ''),
        'close': round(cur, 2),
        'predicted_return': round(pred * 100, 2),
        'target': round(target, 2),
        'optimistic': round(optimistic, 2),
        'conservative': round(conservative, 2),
        'stop_loss': round(stop_loss, 2),
        'take_profit': round(take_profit, 2),
    })


@app.route('/api/refresh', methods=['POST'])
def api_refresh():
    ok = refresh_all()
    if ok:
        return jsonify({'status': 'ok', 'rank_ic': _state['rank_ic']})
    return jsonify({'status': 'error'}), 500


@app.route('/api/refresh_ai', methods=['POST'])
def api_refresh_ai():
    """一键：更新数据 + 重新选股 + AI新闻分析（后台线程，不阻塞）"""
    def worker():
        try:
            _flog("[一键刷新] 开始更新数据...")
            ok = refresh_all()
            _flog(f"[一键刷新] 数据更新完成: {ok}")
            if ok and AI_ENABLED and _state['last_prediction'] is not None:
                _flog("[一键刷新] 开始AI新闻分析...")
                _ai_analyze_top(10)
                _flog("[一键刷新] AI新闻分析已启动")
        except Exception as e:
            _flog(f"[一键刷新] 异常: {e}")

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return jsonify({'status': 'started'})


# ================================================================
# AI 新闻分析接口
# ================================================================
def _ai_analyze_top(top_n=10):
    """后台分析Top N股票新闻（不阻塞请求）"""
    if not AI_ENABLED:
        _state['ai_status'] = 'AI模块不可用'
        return

    def worker():
        if _state['last_prediction'] is None:
            _state['ai_status'] = '无预测数据'
            return
        try:
            _state['ai_status'] = '分析中...'
            top = _state['last_prediction'].head(top_n)
            stock_list = [{'code': r['code'], 'name': r['name']}
                          for _, r in top.iterrows()]
            results = ai_news.analyze_top_stocks(stock_list)
            _state['ai_results'] = results
            _state['ai_status'] = '已完成'
            # 持久化到磁盘（卷），重启不丢 - 原子性写入
            try:
                ai_file = os.path.join(DATA_DIR, 'ai_results.json')
                temp_file = ai_file + '.tmp'
                with open(temp_file, 'w', encoding='utf-8') as f:
                    json.dump({'results': results, 'status': '已完成'}, f, ensure_ascii=False)
                if os.path.exists(ai_file):
                    os.remove(ai_file)
                os.rename(temp_file, ai_file)
            except Exception as e:
                _flog(f"[AI] 保存结果失败: {e}")
            _flog(f"[AI] Top{top_n}新闻分析完成")
        except Exception as e:
            _state['ai_status'] = f'分析失败: {e}'
            _flog(f"[AI] 分析异常: {e}")

    t = threading.Thread(target=worker, daemon=True)
    t.start()


@app.route('/api/ai/analyze', methods=['POST'])
def api_ai_analyze():
    """触发AI分析Top N股票新闻"""
    top_n = int(request.args.get('top_n', 10))
    _ai_analyze_top(top_n)
    return jsonify({'status': 'started'})


@app.route('/api/ai/results')
def api_ai_results():
    """获取AI分析结果"""
    return jsonify({
        'status': _state.get('ai_status', '未分析'),
        'results': _state.get('ai_results') or {}
    })


@app.route('/api/ai/chat', methods=['POST'])
def api_ai_chat():
    """AI对话：追问某只股票的新闻分析"""
    if not AI_ENABLED:
        return jsonify({'error': 'AI不可用'}), 500
    data = request.get_json() or {}
    code = data.get('code', '')
    question = data.get('question', '')
    if not code or not question:
        return jsonify({'error': '缺少参数'}), 400

    # 抓取该股新闻 + 已有分析结果做上下文
    name = ''
    if _state['last_prediction'] is not None:
        match = _state['last_prediction'][_state['last_prediction']['code'] == code]
        if len(match) > 0:
            name = match.iloc[0]['name']

    prev = (_state.get('ai_results') or {}).get(code, {})

    # 优先用已保存的新闻概述（追溯用），否则实时抓取
    saved_summary = prev.get('news_summary', [])
    if saved_summary:
        news_text = ''
        for i, n in enumerate(saved_summary[:8], 1):
            news_text += f"{i}. 【{n.get('title','')}】{n.get('content','')}\n"
        news_source = '已保存的新闻记录'
    else:
        news = ai_news.fetch_news(code)
        news_text = ''
        for i, n in enumerate(news[:8], 1):
            news_text += f"{i}. 【{n.get('title','')}】{n.get('content','')}\n"
        news_source = '实时抓取的新闻'

    prompt = f'''你是资深A股分析师。以下是一只股票的新闻记录，用户会追问问题，请基于这些新闻回答。

股票：{name}（{code}）
新闻来源：{news_source}
新闻记录：
{news_text}
先前AI分析：{prev.get('verdict','中性')} - {prev.get('reason','')}

用户问题：{question}

请用中文简洁回答（150字以内），基于新闻事实，不要臆测。'''

    try:
        answer = ai_news.call_deepseek(prompt, max_tokens=300)
        return jsonify({'answer': answer})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/kanban/smart_comment', methods=['POST'])
def api_kanban_smart_comment():
    """看板娘智能评论：根据场景生成个性化对话"""
    if not AI_ENABLED:
        return jsonify({'error': 'AI不可用'}), 500

    data = request.get_json() or {}
    scenario = data.get('scenario', '')  # stock_predict, news_summary, etc.
    context = data.get('context', {})

    if scenario == 'stock_predict':
        # 个股预测评论
        code = context.get('code', '')
        name = context.get('name', '')
        predicted_return = context.get('predicted_return', 0)  # 已经是百分比数值（如8.01）

        prompt = f'''你是一个可爱的量化交易助手看板娘，性格活泼、关心用户、专业但不失可爱。

用户刚查询了股票：{name}（{code}）
模型预测10天收益：{predicted_return:.2f}%

请用1句话评论这个预测结果（30-50字），要求：
1. 符合看板娘人设（可爱但专业）
2. 包含emoji表情和颜文字
3. 给出实用建议（根据收益高低）
4. 如果收益>15%提醒风险，5-15%积极看好，<5%谨慎观望

直接输出对话内容，不要前缀。'''

    elif scenario == 'news_risk':
        # 新闻风险评论
        stock_name = context.get('name', '')
        verdict = context.get('verdict', '中性')
        reason = context.get('reason', '')

        prompt = f'''你是可爱的量化交易助手看板娘。

AI刚分析了 {stock_name} 的新闻：
判断：{verdict}
原因：{reason}

请用1句话评论（30字内），要符合看板娘人设（可爱+专业），包含emoji。

直接输出对话，不要前缀。'''

    else:
        return jsonify({'error': '未知场景'}), 400

    try:
        comment = ai_news.call_deepseek(prompt, max_tokens=100)
        # 去除可能的引号
        comment = comment.strip().strip('"').strip("'")
        return jsonify({'comment': comment})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/report')
def api_report():
    """生成预测报告（目标价/止损止盈）"""
    if _state['last_prediction'] is None:
        return jsonify({'error': 'no data'}), 500
    latest = _state['last_prediction']
    records = []
    for i, (idx, row) in enumerate(latest.head(10).iterrows()):
        cur = float(row['close'])
        pred = float(row['predicted_return'])
        records.append({
            'rank': i + 1,
            'code': row['code'],
            'name': row['name'],
            'industry': row.get('industry', ''),
            'close': round(cur, 2),
            'target': round(cur * (1 + pred), 2),
            'predicted_return': round(pred * 100, 2),
            'stop_loss': round(cur * 0.95, 2),
            'take_profit': round(cur * 1.08, 2),
        })
    return jsonify(records)


def make_data_ready():
    """尝试准备好数据（首次运行生成）"""
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(FEATURES_DIR, exist_ok=True)
    os.makedirs(MODEL_DIR, exist_ok=True)


# ============ 每日自动更新（定时器） ============
def start_scheduler():
    """启动每日自动更新调度器
    每天 16:05 更新数据（A股15:00收盘后，数据源结算完成）
    若部署到 Railway，也可改用 Railway 自带 cron
    """
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger

        sched = BackgroundScheduler()

        # 每个交易日 16:05 自动更新数据 + 训练 + 预测
        def _daily_job():
            refresh_all()
            # 更新完成后，自动触发 AI 新闻分析
            if AI_ENABLED and _state['last_prediction'] is not None:
                _flog("[AI] 每日更新完成，开始AI新闻分析...")
                _ai_analyze_top(10)

        sched.add_job(
            _daily_job,
            CronTrigger(day_of_week='mon-fri', hour=16, minute=5),
            id='daily_refresh',
            replace_existing=True,
            max_instances=1
        )
        # 启动时如果没数据，延迟5秒在后台刷新（不阻塞）
        def _startup_refresh_job():
            _start_background_refresh()
        sched.add_job(
            _startup_refresh_job,
            'date',
            run_date=datetime.datetime.now() + datetime.timedelta(seconds=5),
            id='startup_refresh',
            max_instances=1
        )
        sched.start()
        print("[定时器] 已启动：每天16:05自动更新数据 + AI新闻分析")
        return sched
    except Exception as e:
        print(f"[定时器] 启动失败（可忽略，不影响手动更新）: {e}")
        return None


if __name__ == '__main__':
    # 确保持久卷有数据（Railway Volume 首次挂载为空时，从 git 数据复制）
    ensure_data_dir()
    # 启动时先尝试准备数据（如果已有缓存就直接用）
    try:
        ensure_ready()
        print(f"[就绪] 已加载模型，Rank IC = {_state.get('rank_ic')}")
    except Exception as e:
        print(f"[WARN] 启动数据准备失败: {e}")

    # 启动定时自动更新
    scheduler = start_scheduler()

    print("\n" + "="*50)
    print("量化选股助手已启动")
    port = int(os.environ.get('PORT', 5000))
    print(f"访问端口: {port}")
    print("="*50)
    # Railway 用 $PORT 环境变量，本地默认 5000
    app.run(host='0.0.0.0', port=port, debug=False)
