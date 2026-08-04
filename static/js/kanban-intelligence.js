/* ============================================================
   看板娘智能对话系统 - Kawaii量化交易助理
   特点：可爱 + 智能 + 专业
   ============================================================ */

const IntelligentKanban = {
  // 上次说话时间（避免刷屏）
  lastSpeakTime: 0,
  lastMessage: '',

  // 情绪状态（根据表现调整）
  mood: 'happy', // happy, normal, sad, excited

  // 说话（带去重和冷却）
  say(message, priority = false) {
    const now = Date.now();
    const timeSinceLastSpeak = now - this.lastSpeakTime;

    console.log('=== say() 调用 ===');
    console.log('消息:', message);
    console.log('优先级:', priority);
    console.log('上次消息:', this.lastMessage);
    console.log('距上次说话:', timeSinceLastSpeak + 'ms');

    // 相同消息不重复
    if (message === this.lastMessage) {
      console.log('❌ 消息与上次相同，跳过');
      return;
    }

    // 普通消息需要冷却3秒（降低冷却时间）
    if (!priority && timeSinceLastSpeak < 3000) {
      console.log('❌ 冷却时间未到，跳过');
      return;
    }

    if (typeof showMessage !== 'undefined') {
      // 标记这是智能对话，传递特殊标记
      showMessage(message, 5000, '__INTELLIGENT__');
      this.lastMessage = message;
      this.lastSpeakTime = now;
      console.log('✅ 消息已发送');
    } else {
      console.warn('⚠️ showMessage未定义，无法显示对话');
    }
  },

  // 获取当前上下文数据
  getContext() {
    const body = document.body.dataset;
    const now = new Date();

    return {
      // 核心数据
      ic: parseFloat(body.recentIc || body.ic || 0),
      indexPct: parseFloat(body.indexPct || 0),
      indexClose: parseFloat(body.indexClose || 0),
      marketState: body.marketState || '未知',
      advice: body.advice || '',

      // Top股票
      top5: this.safeParseJson(body.top5),

      // 时间相关
      hour: now.getHours(),
      minute: now.getMinutes(),
      day: now.getDay(), // 0=周日
      date: now.getDate(),

      // 交易状态
      isTrading: this.isTradingTime(now),
      isWeekend: now.getDay() === 0 || now.getDay() === 6,
      timeSession: this.getTimeSession(now)
    };
  },

  safeParseJson(str) {
    try {
      return JSON.parse(decodeURIComponent(str || '[]'));
    } catch {
      return [];
    }
  },

  // 判断是否交易时间
  isTradingTime(date) {
    const day = date.getDay();
    if (day === 0 || day === 6) return false; // 周末

    const hour = date.getHours();
    const minute = date.getMinutes();
    const time = hour * 100 + minute;

    // 9:30-11:30, 13:00-15:00
    return (time >= 930 && time <= 1130) || (time >= 1300 && time <= 1500);
  },

  // 获取时段
  getTimeSession(date) {
    const hour = date.getHours();
    const minute = date.getMinutes();
    const time = hour * 100 + minute;
    const day = date.getDay();

    if (day === 0 || day === 6) return 'weekend';

    if (time >= 0 && time < 600) return 'midnight';
    if (time >= 600 && time < 915) return 'beforeOpen';
    if (time >= 915 && time < 930) return 'preOpen';
    if (time >= 930 && time < 1000) return 'earlyTrade';
    if (time >= 1000 && time < 1130) return 'morningTrade';
    if (time >= 1130 && time < 1300) return 'lunch';
    if (time >= 1300 && time < 1430) return 'afternoonTrade';
    if (time >= 1430 && time < 1500) return 'closingSoon';
    if (time >= 1500 && time < 1605) return 'afterClose';
    if (time >= 1605 && time < 1700) return 'updateTime';
    if (time >= 1700 && time < 2200) return 'evening';
    return 'lateNight';
  },

  // 核心：生成智能对话
  generateMessage(context, trigger = 'general') {
    // 优先级：紧急警告 > 时段提示 > 数据解读 > 常规对话

    // 1. 紧急风险警告
    const warning = this.checkRisks(context);
    if (warning) return warning;

    // 2. 时段相关提示
    if (trigger === 'welcome' || trigger === 'pageLoad') {
      return this.getTimeGreeting(context);
    }

    // 3. 页面切换提示
    if (trigger === 'pageSwitch') {
      return this.getPageSwitchMessage(context);
    }

    // 4. 数据更新解读
    if (trigger === 'dataUpdate') {
      return this.getDataUpdateMessage(context);
    }

    // 5. 股票特征提示
    if (trigger === 'stockFeature') {
      return this.getStockFeatureMessage(context);
    }

    // 默认
    return this.getDefaultMessage(context);
  },

  // 风险检查（最高优先级）
  checkRisks(ctx) {
    // 极度危险：低IC + 大跌
    if (ctx.ic < 0.02 && ctx.indexPct < -2) {
      return "⚠️⚠️⚠️ 主人注意！大盘暴跌又模型失效了...今天千万别乱买，空仓最安全哦~ (｡•́︿•̀｡)";
    }

    // 严重警告：极低IC
    if (ctx.ic < 0.015) {
      return "⚠️ 呜呜...今天模型信号超级弱 ★☆☆☆☆ IC才" + ctx.ic.toFixed(3) + "...主人今天还是看看就好，别真的买~ (´；ω；`)";
    }

    // 大盘暴跌
    if (ctx.indexPct < -3) {
      return "༼ ༎ຶ ෴ ༎ຶ༽ 大盘狂跌" + Math.abs(ctx.indexPct).toFixed(2) + "%...好可怕~ 主人要保护好自己的钱包哦！现在不是抄底的时候~";
    }

    // 周末提醒
    if (ctx.isWeekend && ctx.hour >= 9 && ctx.hour < 16) {
      return "主人~ 今天是周末啦！股市休息中~ (～￣▽￣)～ 好好放松一下，下周继续赚钱！";
    }

    return null;
  },

  // 时段问候
  getTimeGreeting(ctx) {
    const { timeSession, ic, indexPct, marketState } = ctx;

    // IC等级emoji
    const icStars = this.getIcStars(ic);
    const icEmoji = this.getIcEmoji(ic);

    switch (timeSession) {
      case 'midnight':
        return "Σ(ﾟдﾟ;) 主人这么晚还不睡觉！！熬夜对身体不好哦~ 赶紧去睡觉啦！股票明天再看~";

      case 'beforeOpen':
        const greetings = [
          `早上好主人~ (｡･ω･｡) 新的一天开始啦！今天的信号强度是 ${icStars} ${icEmoji}`,
          `早安~ ☀️ 今天要加油哦！模型给出的信号是 ${icStars} ${icEmoji}`,
          `(*^▽^*) 早上好呀~ 看看今天市场会给我们什么惊喜！信号 ${icStars}`
        ];
        return this.randomPick(greetings);

      case 'preOpen':
        if (ic >= 0.08) {
          return `⚡⚡⚡ 主人主人！快看！今天信号超强 ${icStars} IC高达${ic.toFixed(3)}！！准备好接收财富密码了吗？(๑•̀ㅂ•́)و✧`;
        } else if (ic >= 0.05) {
          return `嘿嘿~ 快开盘啦！今天信号不错哦 ${icStars} 可以重点关注推荐的股票~ (≧▽≦)/`;
        } else {
          return `唔...快开盘了~ 不过今天信号有点弱 ${icStars} 主人要谨慎一些哦~ (｡•́︿•̀｡)`;
        }

      case 'earlyTrade':
        if (ic >= 0.06 && indexPct > 0.5) {
          return `哇！开盘就涨${indexPct.toFixed(2)}%！！而且信号强 ${icStars} 今天可能是个好日子~ (ﾉ>ω<)ﾉ`;
        } else if (indexPct < -1) {
          return `啊呀~ 开盘就跌了...别慌张！观察一下有没有逆势股~ ${icStars}`;
        }
        return `刚开盘~ 观察一下走势吧！别急着追高哦~ ${icStars}`;

      case 'morningTrade':
        return `上午盘进行中~ (｡･ω･｡)ﾉ゛ 如果推荐的股票有回调，可以考虑轻仓试试~ ${icStars}`;

      case 'lunch':
        if (indexPct > 2) {
          return `午休时间~ ✿ 早盘涨得不错呢！${indexPct.toFixed(2)}%！吃个饭休息一下，下午继续~ (～￣▽￣)～`;
        } else if (indexPct < -2) {
          return '午休啦~ 早盘有点惨...吃点好吃的安慰一下自己吧~ (っ´ω\'c)';
        }
        return `午休时间~ (～￣▽￣)～ 吃饱了下午才有力气赚钱哦！`;

      case 'afternoonTrade':
        return `下午盘开始！(๑•̀ㅂ•́)و✧ 保持理性，按计划操作~ ${icStars}`;

      case 'closingSoon':
        if (Math.abs(indexPct) > 2) {
          return `快收盘了！今天波动好大 ${indexPct > 0 ? '⬆️' : '⬇️'}${Math.abs(indexPct).toFixed(2)}%！记得做好止盈止损准备~ (｡•ˇ‸ˇ•｡)`;
        }
        return `快收盘啦~ 该止盈止盈，该止损止损，别拖到最后一秒哦~ (•̀ᴗ•́)و`;

      case 'afterClose':
        if (indexPct > 1) {
          return `收盘啦！今天涨${indexPct.toFixed(2)}% ⬆️⬆️ 赚钱了吧~ (✿◡‿◡) 记得落袋为安！`;
        } else if (indexPct < -1) {
          return '收盘了~ 今天跌了' + Math.abs(indexPct).toFixed(2) + '% ...别难过~ (っ´ω\'c) 明天继续努力！亏损只是暂时的！';
        }
        return `收盘啦~ 今天表现一般般 ${indexPct > 0 ? '⬆️' : '⬇️'}${Math.abs(indexPct).toFixed(2)}% 明天再战！`;

      case 'updateTime':
        return `✨ 现在是数据更新时间！点击"更新全部数据"就能看到明天的推荐啦~ 主人快去试试吧！(≧▽≦)/`;

      case 'evening':
        const eveningMsgs = [
          `晚上好~ (｡･ω･｡)ﾉ゛ 来复盘一下今天的交易吧！总结经验很重要哦~`,
          `晚安时光~ ✨ 今天大盘${indexPct > 0 ? '涨了' : '跌了'}${Math.abs(indexPct).toFixed(2)}%，明天会更好的！`,
          `傍晚啦~ 研究一下明天的推荐股票？准备功课做足才能赚钱~ (๑•̀ㅂ•́)و✧`
        ];
        return this.randomPick(eveningMsgs);

      case 'lateNight':
        return '夜深了~ (つω-｀)｡o○ 早点休息吧！熬夜看股票对身体不好~ 明天还要继续赚钱呢！';

      case 'weekend':
        return `周末啦~ (～￣▽￣)～ 股市休息，人也要休息哦！出去玩玩，下周精神饱满地继续战斗！`;

      default:
        return this.getIcBasedGreeting(ctx);
    }
  },

  // 基于IC的问候
  getIcBasedGreeting(ctx) {
    const { ic, marketState } = ctx;
    const stars = this.getIcStars(ic);

    if (ic >= 0.08) {
      return `欢迎回来主人~ (≧▽≦)/ 今天信号超强 ${stars} IC高达${ic.toFixed(3)}！这可是难得的好机会呢！`;
    } else if (ic >= 0.05) {
      return `主人好~ (｡･ω･｡)ﾉ゛ 今天信号不错 ${stars} 可以适当加大仓位试试~`;
    } else if (ic >= 0.03) {
      return `嗨~ 今天信号中等 ${stars} 精选几只重点关注就好~ (•̀ᴗ•́)و`;
    } else if (ic >= 0.02) {
      return `主人...今天信号有点弱 ${stars} 建议小仓位试探，别投太多哦~ (｡•́︿•̀｡)`;
    } else {
      return '呜呜...今天模型信号很弱 ' + stars + ' IC只有' + ic.toFixed(3) + '...主人今天还是观望吧~ (´；ω；`)';
    }
  },

  // IC星级
  getIcStars(ic) {
    if (ic >= 0.08) return '⭐⭐⭐⭐⭐';
    if (ic >= 0.05) return '⭐⭐⭐⭐';
    if (ic >= 0.03) return '⭐⭐⭐';
    if (ic >= 0.02) return '⭐⭐';
    return '⭐';
  },

  // IC表情
  getIcEmoji(ic) {
    if (ic >= 0.08) return '(ﾉ>ω<)ﾉ 超强！';
    if (ic >= 0.05) return '(๑•̀ㅂ•́)و✧ 不错！';
    if (ic >= 0.03) return '(•̀ᴗ•́)و 还行~';
    if (ic >= 0.02) return '(｡•́︿•̀｡) 偏弱...';
    return '(´；ω；`) 失灵...';
  },

  // 页面切换消息
  getPageSwitchMessage(context, pageName) {
    const { ic, top5 } = context;
    const stars = this.getIcStars(ic);

    const messages = {
      dashboard: [
        `回到总览啦~ (｡･ω･｡)ﾉ゛ 让我看看今天市场怎么样！`,
        `总览看板！这里能看到市场全貌~ ${stars}`,
        `欢迎回到首页~ 今天信号 ${stars}`
      ],

      select: [
        `✨ 智能选股页面！今天有${top5.length}只推荐~ 准备好发现宝藏股票了吗？(๑•̀ㅂ•́)و✧`,
        `选股功能！${stars} 这些都是模型精挑细选的哦~`,
        `来选股啦~ (≧▽≦)/ 筛选一下找到最适合的！`
      ],

      predict: [
        `🔮 个股预测！输入股票代码，我帮主人分析~ (｡･ω･｡)ﾉ゛`,
        `想查哪只股票呀？告诉我代码，我用模型算算~`,
        `个股预测功能~ 输入代码就能看到未来10天的预测哦！`
      ],

      report: [
        `📋 操作建议报告！这里有详细的止损止盈价格~ 记得严格执行哦！(•̀ᴗ•́)و`,
        `预测报告~ 目标价、止损价都给主人算好啦！`,
        `来看看操作建议~ 按计划操作才能赚钱哦~ (ﾉ>ω<)ﾉ`
      ],

      verify: [
        `✅ 预测验证！来看看我之前的预测准不准~ 不许笑我哦！(っ´ω\'c)`,
        `验证页面~ 模型的真实表现都在这里，透明公开！`,
        `回测验证！看看历史胜率，检验模型实力~ (๑•̀ㅂ•́)و✧`
      ]
    };

    const msgList = messages[pageName] || [this.getIcBasedGreeting(context)];
    return this.randomPick(msgList);
  },

  // 数据更新消息
  getDataUpdateMessage(ctx) {
    const { ic, indexPct } = ctx;
    const stars = this.getIcStars(ic);

    if (ic >= 0.08 && indexPct > 1) {
      return `✨✨✨ 更新完成！大盘涨${indexPct.toFixed(2)}% + 信号超强${stars} 今天简直是黄金时刻！！快去看推荐吧！(ﾉ>ω<)ﾉ`;
    } else if (ic >= 0.08) {
      return `⚡ 数据更新好啦！信号超强 ${stars} IC高达${ic.toFixed(3)}！！主人快去智能选股页看看吧！(≧▽≦)/`;
    } else if (ic >= 0.05) {
      return `✓ 更新完成~ 今天信号不错 ${stars} 新鲜出炉的推荐来啦！(｡･ω･｡)ﾉ゛`;
    } else if (ic >= 0.03) {
      return `数据更新好了~ 信号中等 ${stars} 选几只重点关注就好~ (•̀ᴗ•́)و`;
    } else {
      return `更新完成...不过今天信号偏弱 ${stars} 主人要谨慎操作哦~ (｡•́︿•̀｡)`;
    }
  },

  // 股票特征消息
  getStockFeatureMessage(stock) {
    if (!stock) return null;

    const { name, predicted_return, code } = stock;
    // predicted_return 已经是百分比数值（如8.01），不需要再乘100
    const returnPct = predicted_return.toFixed(2);

    if (predicted_return >= 15) {
      return `⚡⚡⚡ 发现超级大黑马！${name}(${code}) 预期收益竟然有${returnPct}%！！不过记得做好止损哦~ (ﾉ>ω<)ﾉ`;
    } else if (predicted_return >= 10) {
      return `✨ ${name}看起来很不错哦~ 预期收益${returnPct}%！可以重点关注~ (๑•̀ㅂ•́)و✧`;
    } else if (predicted_return >= 5) {
      return `${name}是个稳健的选择~ ${returnPct}%的收益，风险也相对小一些~ (｡･ω･｡)ﾉ゛`;
    }

    return null;
  },

  // 默认消息
  getDefaultMessage(ctx) {
    const msgs = [
      `主人在研究什么呀？需要我帮忙分析吗~ (｡･ω･｡)ﾉ゛`,
      `(*^▽^*) 有什么想问的尽管问我~`,
      `要不要看看今天的推荐股票呀~ (≧▽≦)/`,
      `主人要记得分散投资，不要把鸡蛋放在一个篮子里哦~ (•̀ᴗ•́)و`
    ];
    return this.randomPick(msgs);
  },

  // 随机选择
  randomPick(array) {
    return array[Math.floor(Math.random() * array.length)];
  },

  // 对外接口：欢迎消息
  welcome() {
    setTimeout(() => {
      const ctx = this.getContext();
      const msg = this.generateMessage(ctx, 'welcome');
      this.say(msg, true);
    }, 3000);
  },

  // 对外接口：页面切换
  onPageSwitch(pageName) {
    setTimeout(() => {
      const ctx = this.getContext();
      const msg = this.getPageSwitchMessage(ctx, pageName);
      this.say(msg, true); // 设置为优先消息，忽略冷却
    }, 500);
  },

  // 对外接口：数据更新
  onDataUpdate() {
    setTimeout(() => {
      const ctx = this.getContext();
      const msg = this.generateMessage(ctx, 'dataUpdate');
      this.say(msg, true);
    }, 1000);
  },

  // 对外接口：股票特征
  onStockFeature(stock) {
    console.log('📊 onStockFeature 调用:', stock);

    // 先用规则快速响应
    const msg = this.getStockFeatureMessage(stock);
    if (msg) this.say(msg, true); // 优先消息

    // 然后异步调用AI生成更智能的评论
    console.log('🤖 准备调用AI评论...');
    this.getAiStockComment(stock);
  },

  // AI增强：个股智能评论
  async getAiStockComment(stock) {
    console.log('🤖 getAiStockComment 开始:', stock);

    if (!stock || !stock.code) {
      console.log('❌ 股票信息不完整，跳过AI评论');
      return;
    }

    try {
      console.log('📡 发送AI评论请求...');
      const response = await fetch('/api/kanban/smart_comment', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          scenario: 'stock_predict',
          context: {
            code: stock.code,
            name: stock.name,
            predicted_return: stock.predicted_return
          }
        })
      });

      console.log('📡 AI评论响应状态:', response.status);

      if (!response.ok) {
        console.log('❌ AI评论API失败，使用规则对话');
        return;
      }

      const data = await response.json();
      console.log('📡 AI评论数据:', data);

      if (data.comment) {
        console.log('⏰ 3.5秒后将显示AI评论:', data.comment);
        // 等待3秒后说AI生成的话（避免和规则对话冲突）
        setTimeout(() => {
          console.log('🤖 显示AI评论');
          this.say(data.comment, true);
        }, 3500);
      }
    } catch (e) {
      console.log('❌ AI评论调用失败:', e);
    }
  },

  // 对外接口：闲聊（定时触发）
  idle() {
    const ctx = this.getContext();
    const msg = this.getDefaultMessage(ctx);
    this.say(msg);
  }
};

// 导出为全局变量（兼容旧代码）
window.KanbanMusume = IntelligentKanban;
