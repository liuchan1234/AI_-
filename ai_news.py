# -*- coding: utf-8 -*-
"""
AI 新闻分析模块
- 抓取个股新闻（akshare 东方财富）
- 调 DeepSeek AI 分析新闻，生成风险标签 + 理由
"""
import os
import json
import sys
import time
import datetime
import urllib.request
import urllib.error

import pandas as pd

# 配置：优先用环境变量（Railway），回退到 ai_config.py（本地，含key）
def _env(key, default):
    val = os.environ.get(key)
    if val:
        return val
    try:
        from ai_config import (AI_API_KEY as K, AI_BASE_URL as B, AI_MODEL as M,
                               NEWS_PER_STOCK as N, NEWS_LOOKBACK_DAYS as L)
        return {'DEEPSEEK_API_KEY': K, 'DEEPSEEK_BASE_URL': B, 'DEEPSEEK_MODEL': M,
                'NEWS_PER_STOCK': N, 'NEWS_LOOKBACK_DAYS': L}[key]
    except Exception:
        return default

AI_API_KEY = _env('DEEPSEEK_API_KEY', '')
AI_BASE_URL = _env('DEEPSEEK_BASE_URL', 'https://api.deepseek.com/anthropic')
AI_MODEL = _env('DEEPSEEK_MODEL', 'deepseek-v4-flash')
NEWS_PER_STOCK = int(_env('NEWS_PER_STOCK', 10))
NEWS_LOOKBACK_DAYS = int(_env('NEWS_LOOKBACK_DAYS', 7))


def _flog(msg):
    """带刷新的日志"""
    print(msg)
    sys.stdout.flush()


# ================================================================
# 新闻抓取
# ================================================================
def fetch_news(code, max_news=NEWS_PER_STOCK):
    """
    抓取个股新闻（东方财富）
    code: 6位数字代码，如 '600588'
    返回: [{'title','time','source','content'}, ...]
    """
    # 提取6位数字代码（去掉 sz/sh 前缀）
    digits = ''.join(filter(str.isdigit, code))[:6]
    if not digits:
        return []
    try:
        import akshare as ak
        df = ak.stock_news_em(symbol=digits)
        if df is None or len(df) == 0:
            return []

        news = []
        cutoff = datetime.datetime.now() - datetime.timedelta(days=NEWS_LOOKBACK_DAYS)
        for _, row in df.head(max_news).iterrows():
            item = {
                'title': str(row.get('新闻标题', '')),
                'time': str(row.get('发布时间', '')),
                'source': str(row.get('文章来源', '')),
                'content': str(row.get('新闻内容', ''))[:600],  # 抓取时存更多，供保存/追溯
                'url': str(row.get('新闻链接', '')),
            }
            # 时间过滤
            try:
                t = pd.to_datetime(item['time'])
                if t < cutoff:
                    continue
            except Exception:
                pass
            news.append(item)
        return news
    except Exception as e:
        _flog(f"[新闻] {code} 抓取失败: {e}")
        return []


def fetch_article_full(url, fallback_text='', timeout=15):
    """
    抓取新闻页面全文（东方财富）
    成功返回: 完整正文文本
    失败返回: fallback_text（摘要兜底，不中断分析）
    """
    if not url:
        return fallback_text
    try:
        import requests
        from bs4 import BeautifulSoup
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        r = requests.get(url, headers=headers, timeout=timeout)
        if r.status_code != 200:
            return fallback_text
        soup = BeautifulSoup(r.text, 'html.parser')
        # 东方财富正文通常在 .txtinfos 或 .article-content
        content = (soup.select_one('.txtinfos')
                   or soup.select_one('.article-content')
                   or soup.select_one('#ContentBody'))
        if content:
            text = content.get_text(strip=True)
            # 过滤广告/免责声明等
            text = text.replace('免责声明：本文基于公开信息', '')
            text = text.replace('以上内容与数据仅供参考，不构成投资建议', '')
            text = text.strip()
            if len(text) > 50:  # 有实际内容才算成功
                return text[:800]  # 限制长度，控制token
        return fallback_text
    except Exception:
        return fallback_text


def fetch_news_with_full(code, max_news=NEWS_PER_STOCK):
    """
    抓取个股新闻 + 尝试抓取全文
    返回: [{'title','time','source','content','url','full_text'}, ...]
    full_text: 全文（失败则与content相同）
    """
    news = fetch_news(code, max_news)
    for n in news:
        n['full_text'] = fetch_article_full(n.get('url', ''), n.get('content', ''))
        time.sleep(0.3)  # 控制频率，避免反爬
    return news


# ================================================================
# DeepSeek AI 调用
# ================================================================
def call_deepseek(prompt, max_tokens=500, retries=3):
    """
    调用 DeepSeek（Anthropic 兼容协议）
    返回: AI 的文本回复
    加固：空响应/连接失败自动重试，超时保护
    """
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                f"{AI_BASE_URL}/v1/messages",
                data=json.dumps({
                    'model': AI_MODEL,
                    'max_tokens': max_tokens,
                    'messages': [{'role': 'user', 'content': prompt}]
                }).encode(),
                headers={
                    'x-api-key': AI_API_KEY,
                    'anthropic-version': '2023-06-01',
                    'content-type': 'application/json'
                }
            )
            resp = urllib.request.urlopen(req, timeout=60)
            data = json.loads(resp.read().decode())
            texts = [c for c in data.get('content', []) if c.get('type') == 'text']
            if texts and texts[0].get('text'):
                return texts[0]['text']
            # 空响应，重试
            last_err = 'AI返回空内容'
            _flog(f"[AI] 第{attempt+1}次调用返回空，重试...")
            time.sleep(2)
        except urllib.error.URLError as e:
            last_err = str(e)
            _flog(f"[AI] 第{attempt+1}次连接失败: {e}，重试...")
            time.sleep(3)
        except Exception as e:
            last_err = str(e)
            _flog(f"[AI] 第{attempt+1}次调用异常: {e}，重试...")
            time.sleep(2)
    raise RuntimeError(f"DeepSeek调用失败({retries}次): {last_err}")


# ================================================================
# AI 新闻分析
# ================================================================
def analyze_stock_news(code, name, news_list):
    """
    分析一只股票的新闻，返回风险判断
    返回: {'verdict','confidence','reason','detail'}
    """
    if not news_list:
        return {'verdict': '中性', 'confidence': 50,
                'reason': '近7天无相关新闻，暂无风险信号',
                'detail': '未抓到新闻'}

    # 构造新闻文本（优先用全文，失败用摘要）
    news_text = ''
    for i, n in enumerate(news_list[:8], 1):
        title = n.get('title', '')
        content = n.get('full_text') or n.get('content', '')
        news_text += f"{i}. 【{title}】{content}\n"

    prompt = f'''你是资深A股分析师，擅长识别上市公司风险。请分析以下新闻，判断该股票近期有无重大风险。

股票：{name}（{code}）
近期新闻：
{news_text}

请严格输出以下 JSON 格式（不要输出其他内容）：
{{
  "verdict": "回避" 或 "关注" 或 "中性",
  "confidence": 0到100的整数,
  "reason": "一句话核心判断",
  "detail": "2-3句详细分析，指出具体风险点或利好点"
}}

判断规则：
- 出现利空（立案调查、业绩暴雷、大股东减持、ST风险、违规等）→ 回避
- 明显利好（业绩预增、大订单、回购、政策支持等）→ 关注
- 无关紧要（常规新闻、市场数据）→ 中性
- 如果利空和利好都有，按最严重的利空判断'''
    try:
        result = call_deepseek(prompt, max_tokens=400)
        data = _parse_ai_json(result)
        if data is None:
            # 解析失败，重试一次（AI偶发返回非JSON）
            result2 = call_deepseek(prompt, max_tokens=400)
            data = _parse_ai_json(result2)
        if data is None:
            # 两次解析都失败，返回中性（优雅降级，不中断流程）
            _flog(f"[AI] {code} 两次解析都失败，返回中性")
            return {'verdict': '中性', 'confidence': 50,
                    'reason': 'AI返回格式异常，无法解析',
                    'detail': ''}
        # 规范 verdict
        v = data.get('verdict', '中性')
        if '回避' in v:
            verdict = '回避'
        elif '关注' in v:
            verdict = '关注'
        else:
            verdict = '中性'
        return {
            'verdict': verdict,
            'confidence': int(data.get('confidence', 50)),
            'reason': data.get('reason', ''),
            'detail': data.get('detail', ''),
        }
    except Exception as e:
        _flog(f"[AI] {code} 分析失败: {e}")
        return {'verdict': '中性', 'confidence': 50,
                'reason': f'AI分析异常: {e}',
                'detail': ''}


def _parse_ai_json(text):
    """
    解析 AI 返回的 JSON。
    DeepSeek 可能返回：纯JSON / 带```代码块 / 带前后说明文字。
    """
    if not text:
        return None
    text = text.strip()
    # 去掉 markdown 代码块 ```json ... ```
    if text.startswith('```'):
        lines = text.split('\n')
        lines = [l for l in lines if not l.strip().startswith('```')]
        text = '\n'.join(lines).strip()
    # 提取最外层大括号内容
    start = text.find('{')
    end = text.rfind('}') + 1
    if start >= 0 and end > start:
        text = text[start:end]
    try:
        return json.loads(text)
    except Exception:
        return None


def analyze_top_stocks(stock_list):
    """
    分析一组股票的新闻
    stock_list: [{'code','name'}, ...]
    返回: {code: {'verdict','confidence','reason','detail','news_count','news_summary'}}
    news_summary: 新闻概述（标题+摘要，保存供追溯/对话）
    """
    results = {}
    for item in stock_list:
        code = item.get('code', '')
        name = item.get('name', '')
        _flog(f"[AI] 分析 {name}({code}) ...")
        # 抓取新闻 + 全文（失败回退摘要）
        news = fetch_news_with_full(code)
        analysis = analyze_stock_news(code, name, news)
        analysis['news_count'] = len(news)
        # 保存新闻概述（标题 + 全文/摘要，供对话追溯）
        analysis['news_summary'] = _build_news_summary(news)
        results[code] = analysis
        time.sleep(0.5)  # 避免请求过快
    return results


def _build_news_summary(news):
    """
    从新闻列表生成概述（标题 + 摘要）
    用于保存到 ai_results.json，供追溯和AI对话引用
    """
    if not news:
        return []
    summary = []
    for n in news[:8]:
        # 优先保存全文（抓取成功时），否则用摘要
        content = n.get('full_text') or n.get('content', '')
        summary.append({
            'title': n.get('title', ''),
            'time': n.get('time', ''),
            'source': n.get('source', ''),
            'content': content[:800],  # 保存全文/摘要，供追溯
            'url': n.get('url', ''),
        })
    return summary
