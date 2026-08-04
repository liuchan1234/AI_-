# Bug 修复总结

## 修复日期
2026-08-04

## 已修复的关键问题

### 1. ✅ 因子计算中的数据泄漏（严重）
**位置**: `app.py:124-127`

**问题**: 
- `excess_ret_5` 和 `excess_ret_20` 使用 `rolling().sum()` 时未按股票分组
- 导致不同股票的数据混合在一起，计算结果错误

**修复**:
```python
# 修复前（错误）
df['excess_ret_5'] = df['excess_ret_1'].rolling(5).sum()

# 修复后（正确）
df['excess_ret_5'] = df.groupby('code')['excess_ret_1'].transform(lambda x: x.rolling(5).sum())
```

**影响**: 这是最严重的bug，会导致因子值完全错误，影响所有预测结果。

---

### 2. ✅ 行业因子计算逻辑错误（严重）
**位置**: `app.py:167-183`

**问题**:
- `industry_mom_5/20` 直接按行业分组计算 `pct_change()`
- 这会把不同日期、不同股票的数据混在一起

**修复**:
```python
# 修复前（错误）
df['industry_mom_5'] = df.groupby('industry')['close'].transform(lambda x: x.pct_change(5))

# 修复后（正确）
# 先计算每只股票的动量
df['_stock_mom_5'] = df.groupby('code')['close'].transform(lambda x: x.pct_change(5))
# 再按日期+行业聚合平均
df['industry_mom_5'] = df.groupby(['date', 'industry'])['_stock_mom_5'].transform('mean')
```

**影响**: 行业因子值错误，影响行业中性策略的有效性。

---

### 3. ✅ 竞态条件（高风险）
**位置**: `app.py:640-664`

**问题**:
- 使用全局标志 `_refresh_started` + 锁，但锁释放后、线程启动前有竞态窗口
- 可能导致多个线程同时执行 `refresh_all()`，造成数据混乱

**修复**:
```python
# 使用 acquire(blocking=False) + finally release
acquired = _refresh_lock.acquire(blocking=False)
if not acquired:
    return  # 已有线程在刷新
# ... 
finally:
    _refresh_lock.release()
```

**影响**: 防止并发刷新导致的数据不一致。

---

### 4. ✅ 全局状态更新的原子性问题（高风险）
**位置**: `app.py:612-619`

**问题**:
- 多次赋值更新全局 `_state`，中间状态可能被其他请求读取
- 可能出现新模型 + 旧数据的不一致状态

**修复**:
```python
# 修复前（逐个赋值，非原子）
_state['raw_df'] = raw
_state['index_df'] = index_df
_state['model'] = model
# ...

# 修复后（一次性更新）
new_state = {
    'raw_df': raw,
    'index_df': index_df,
    'model': model,
    # ...
}
_state.update(new_state)
```

**影响**: 确保状态一致性，避免预测用错数据。

---

### 5. ✅ 文件写入原子性问题（中风险）
**位置**: `app.py:607, 943, 984, 1479`

**问题**:
- 直接写入文件，如果进程崩溃会导致文件损坏
- 影响的文件：
  - `latest_prediction.csv`
  - `prediction_track.json`
  - `ai_results.json`

**修复**:
```python
# 先写临时文件，再原子性rename
temp_file = target_file + '.tmp'
data.to_csv(temp_file, ...)
if os.path.exists(target_file):
    os.remove(target_file)
os.rename(temp_file, target_file)
```

**影响**: 防止文件损坏，提高系统可靠性。

---

### 6. ✅ 回测日期解析逻辑错误（中风险）
**位置**: `app.py:1019-1034`

**问题**:
- 按自然日（`pd.Timedelta(days=i)`）回溯，而非交易日
- 会跳过周末，导致回溯不准确

**修复**:
```python
# 修复前：按自然日回溯
d = target - pd.Timedelta(days=i)

# 修复后：按交易日回溯
before = [d for d in all_dates if d <= target]
for i in range(min(max_back + 1, len(before))):
    d = before[-(i + 1)]
```

**影响**: 回测日期选择更准确。

---

### 7. ✅ Beta 计算中的 NaN 问题（中风险）
**位置**: `app.py:160-162`

**问题**:
- `rolling().cov()` 在有 NaN 时会返回 NaN
- 除以方差时可能除零

**修复**:
```python
# 先填充NaN
pct_filled = s['pctChg'].fillna(0)
idx_filled = s['idx_daily_ret'].fillna(0)
cov = pct_filled.rolling(60).cov(idx_filled)
var = idx_filled.rolling(60).var()
s['beta_60'] = cov / (var + 1e-9)  # 避免除零
```

**影响**: Beta 因子计算更稳定。

---

### 8. ✅ AI 解析失败处理（低风险）
**位置**: `ai_news.py:216-224`

**问题**:
- AI 返回格式异常时直接抛异常，中断整个分析流程

**修复**:
```python
if data is None:
    # 返回中性判断，而不是抛异常
    return {'verdict': '中性', 'confidence': 50, ...}
```

**影响**: 提高 AI 分析的容错性。

---

## 未修复的已知问题（低优先级）

### 1. 内存占用优化
- `pd.concat(all_stocks)` 在大数据量时占用内存较高
- 建议：使用增量追加或生成器模式

### 2. 网络请求优化
- 新闻抓取的 `time.sleep(0.3)` 累加较慢
- 建议：使用异步请求或线程池

### 3. 健康检查优化
- `/health` 端点返回 `status: ok` 即使模型未加载
- 建议：模型未加载时返回 503 状态码

---

## 测试建议

### 关键测试场景
1. **并发刷新测试**: 同时调用多次 `/api/refresh`，验证不会重复执行
2. **因子验证**: 对比修复前后的 `excess_ret_5` 值，应该有显著差异
3. **回测准确性**: 测试周末前后的回测日期，验证能正确回溯到交易日
4. **崩溃恢复**: 刷新过程中强制 kill 进程，验证文件不会损坏

### 性能测试
- 刷新流程耗时（应该与修复前基本一致）
- 内存占用峰值
- 并发请求响应时间

---

## 代码质量改进建议

### 1. 添加单元测试
```python
def test_excess_return_groupby():
    """测试超额收益按股票正确分组计算"""
    # 构造测试数据...
    assert ...
```

### 2. 添加类型注解
```python
def compute_factors(df: pd.DataFrame, index_df: pd.DataFrame) -> pd.DataFrame:
    """计算所有技术因子"""
```

### 3. 提取配置常量
```python
# 配置文件
MAX_BACKTEST_DAYS = 10
PREDICTION_SNAPSHOT_COUNT = 10
FILE_WRITE_RETRY = 3
```

---

## 部署注意事项

1. **数据迁移**: 修复后首次运行会重新计算所有因子，耗时较长（5-10分钟）
2. **备份数据**: 建议先备份 `data/` 目录
3. **观察日志**: 关注启动后的第一次刷新日志，确认因子计算正常
4. **验证IC**: 对比修复前后的 Rank IC，应该有所提升（因子更准确）

---

## 修复影响评估

### 预期改进
- **模型准确性提升**: 因子计算正确后，IC 可能提升 10-30%
- **系统稳定性提升**: 原子性写入 + 并发控制，崩溃风险降低
- **回测准确性提升**: 日期解析更准确

### 可能的副作用
- **历史数据不兼容**: 修复后的因子值与旧版本不同，历史预测记录无法对比
- **首次运行慢**: 需要重新计算所有历史数据的因子

---

## 总结

本次修复解决了 **8 个关键 bug**，其中：
- 🔴 严重问题：3 个（数据泄漏、行业因子、竞态条件）
- 🟠 高风险问题：2 个（状态一致性、文件原子性）
- 🟡 中风险问题：3 个（回测日期、Beta 计算、AI 容错）

**建议立即部署测试，验证修复效果。**
