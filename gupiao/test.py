#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
可转债持仓实时涨跌 + 加权值计算 + 债券基金估算（合并版）
数据源：腾讯财经（qt.gtimg.cn）
功能：
  1. 每 60 秒自动运行一次，结果打印到终端（不保存 CSV）
  2. 每轮运行前询问是否打印每只转债的明细
  3. 可转债部分按三季报前43只持仓实时计算，整体放大到 6.21%
  4. 债券基金部分用 ETF 代理估算，覆盖全部债券品种至104.74%
  5. 最后做加权核算，估算基金净值涨跌
"""

import os
import re
import sys
import time
import urllib.request

try:
    import select
except ImportError:
    select = None

# ============================ 持仓数据（三季报前43只） ============================
HOLDINGS_TEXT = """
1 113052 兴业转债 131,234,993.71 0.51
2 110086 精工转债 71,963,374.80 0.28
3 127108 太能转债 68,649,654.19 0.27
4 123216 科顺转债 66,300,896.66 0.26
5 118034 晶能转债 58,647,471.94 0.23
6 113661 福22转债 51,940,994.67 0.20
7 118022 锂科转债 50,443,413.45 0.20
8 123225 翔丰转债 45,774,690.88 0.18
9 123252 银邦转债 44,606,409.34 0.17
10 127082 亚科转债 43,806,915.04 0.17
11 127110 广核转债 41,750,622.95 0.16
12 118031 天23转债 35,961,403.04 0.14
13 113058 友发转债 35,792,083.83 0.14
14 123257 安克转债 35,179,751.57 0.14
15 127056 中特转债 34,754,789.52 0.14
16 113696 伯25转债 34,289,304.74 0.13
17 113688 国检转债 32,548,196.79 0.13
18 123150 九强转债 29,994,775.89 0.12
19 113691 和邦转债 29,693,978.90 0.12
20 113054 绿动转债 26,277,702.53 0.10
21 113692 保隆转债 21,864,680.52 0.09
22 118030 睿创转债 20,785,213.73 0.08
23 113648 巨星转债 18,379,213.94 0.07
24 113652 伟22转债 18,151,203.53 0.07
25 127102 浙建转债 17,516,104.16 0.07
26 113666 爱玛转债 16,902,104.22 0.07
27 127103 东南转债 16,606,553.91 0.06
28 113067 燃23转债 15,466,907.58 0.06
29 123165 回天转债 15,280,382.80 0.06
30 110097 天润转债 14,299,354.83 0.06
31 111018 华康转债 13,922,417.52 0.05
32 111021 奥锐转债 12,822,838.82 0.05
33 118066 统联转债 12,689,248.64 0.05
34 123176 精测转2 12,441,008.74 0.05
35 118060 瑞可转债 11,612,602.53 0.05
36 113694 清源转债 10,993,117.86 0.04
37 113678 中贝转债 10,828,823.28 0.04
38 127084 柳工转2 10,213,784.36 0.04
39 113070 渝水转债 9,566,770.26 0.04
40 111020 合顺转债 9,144,466.95 0.04
41 110090 爱迪转债 8,783,253.58 0.03
42 123149 通裕转债 8,739,784.29 0.03
43 127068 顺博转债 8,658,841.96 0.03
"""

# ============================ 配置 ============================
INTERVAL = 60
ASK_TIMEOUT = 15
DEFAULT_VERBOSE = False

INDEX_SYMBOLS = [
    ('sh000001', '上证指数'),
    ('sz399006', '创业板'),
    ('sh000300', '沪深300'),
    ('sh000688', '科创50'),
    ('sh600036', '招商银行'),
    ('sh600900', '长江电力'),
    ('sh515880', '通信ETF'),
    ('sz159516', '半导体'),
    ('sh517900', '银行AH'),
]

ROW_RE = re.compile(r'(\d{6})\s+(.+?)\s+([\d,]+\.\d+)\s+([\d.]+)')

# ============================ 债券基金配置（三季报口径，全覆盖） ============================
# 三季报债券投资合计占净值 104.74%
# 可转债部分在 HOLDINGS_TEXT 中单独计算，放大到 6.21%
# 其余非转债债券合计 98.52%：
#   国家债券 5.03
#   金融债券 48.42（含政策性金融债16.49 + 其他金融债31.93）
#   企业债券 30.16
#   中期票据 10.28
#   同业存单 4.63
# 用 ETF 代理，其中其他金融债、企业债券都用信用债ETF近似
BOND_FUND = [
    ('国家债券',      5.03,  'sh511010'),   # 国债ETF
    ('政策性金融债', 16.49,  'sh511520'),   # 政金债ETF
    ('其他金融债',   31.93,  'sh511190'),   # 商业银行债/券商债等，信用债ETF代理
    ('企业债券',     30.16,  'sh511190'),   # 信用债ETF
    ('中期票据',     10.28,  'sh511020'),   # 活跃国债ETF（中票近似代理）
    ('同业存单',      4.63,  'sz159649'),   # 同业存单ETF
]
# 非转债债券合计 = 5.03+16.49+31.93+30.16+10.28+4.63 = 98.52%
# 加可转债 6.21% = 104.73% ≈ 104.74%

CB_TOTAL_WEIGHT = 6.21   # 三季报可转债占净值比例
LEVERAGE = 1.0474        # 总资产/净值（三季报合计 104.74%）

# ============================ 颜色 ============================
RED = '\033[91m'
GREEN = '\033[92m'
RESET = '\033[0m'

# ============================ 工具函数 ============================
def now_str():
    return time.strftime('%Y-%m-%d %H:%M:%S')

def disp_width(s):
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in s)

def pad(s, width):
    s = str(s)
    return s + ' ' * max(0, width - disp_width(s))

def colorize(text, val):
    if val is None:
        return text
    if val > 0:
        return f'{RED}{text}{RESET}'
    elif val < 0:
        return f'{GREEN}{text}{RESET}'
    return text

def ask_detail(timeout=ASK_TIMEOUT, default=DEFAULT_VERBOSE):
    if select is None or not sys.stdin or not sys.stdin.isatty():
        return default

    prompt = (f'是否打印每只转债明细？'
              f'[{("Y/n" if default else "y/N")}]（{timeout}s 无输入按默认）：')
    sys.stdout.write(prompt)
    sys.stdout.flush()

    try:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
    except Exception:
        print()
        return default

    if not ready:
        print('（超时，默认不打印明细）')
        return default

    answer = sys.stdin.readline().strip().lower()
    if answer == '':
        print(f'（默认：{"打印" if default else "不打印"}明细）')
        return default
    return answer in ('y', 'yes', '是', '1', 'true', 't')

def parse_holdings(text):
    rows = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        m = ROW_RE.search(line)
        if not m:
            print(f'[警告] 无法解析：{line}', file=sys.stderr)
            continue
        code, name, amount, weight = m.groups()
        rows.append({
            'code': code,
            'name': name.replace(' ', ''),
            'amount': float(amount.replace(',', '')),
            'weight': float(weight),
        })
    return rows

def to_symbol(code):
    if code[:3] in ('110', '111', '113', '118'):
        return 'sh' + code
    if code[:3] in ('123', '127', '128'):
        return 'sz' + code
    return None

def fetch_quotes(symbols, batch=60, timeout=15, retry=2, tag='行情'):
    quotes = {}
    total = len(symbols)
    if total == 0:
        return quotes

    batch_cnt = (total + batch - 1) // batch

    for i in range(0, total, batch):
        chunk = symbols[i:i + batch]
        batch_no = i // batch + 1
        url = 'https://qt.gtimg.cn/q=' + ','.join(chunk)

        t0 = time.time()
        raw = None
        for attempt in range(retry + 1):
            try:
                req = urllib.request.Request(url, headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
                    'Referer': 'https://gu.qq.com/',
                })
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode('gbk', errors='ignore')
                break
            except Exception as e:
                if attempt == retry:
                    print(f'[错误] {now_str()} 行情请求失败：{e}', file=sys.stderr)
                else:
                    time.sleep(1)

        if not raw:
            print(f'【获取】{now_str()} {tag} 第{batch_no}/{batch_cnt}批 请求失败 '
                  f'耗时 {time.time() - t0:.2f}s', file=sys.stderr)
            continue

        for sym, payload in re.findall(r'v_([a-z]{2}\d{6})="([^"]*)"', raw):
            f = payload.split('~')
            if len(f) < 6:
                continue
            try:
                price = float(f[3])
                prev = float(f[4])
            except ValueError:
                continue
            if price <= 0 or prev <= 0:
                continue
            chg = price - prev
            quotes[sym] = {
                'name': f[1],
                'price': price,
                'prev': prev,
                'chg': chg,
                'pct': chg / prev * 100.0,
            }

    return quotes

# ============================ 单次运行 ============================
def run_once(verbose=False):
    t_start = time.time()
    run_time = now_str()
    print(f'\n{run_time}')

    # ---------- 可转债部分 ----------
    rows = parse_holdings(HOLDINGS_TEXT)
    cb_symbols = [s for s in (to_symbol(r['code']) for r in rows) if s]
    quotes = fetch_quotes(cb_symbols, tag='转债')

    total_w = 0.0
    weighted_sum = 0.0
    up = down = flat = 0
    details = []

    for r in rows:
        sym = to_symbol(r['code'])
        q = quotes.get(sym) if sym else None
        if q is None:
            details.append((r['name'], r['code'], None, None, r['weight'], None))
            continue

        pct = q['pct']
        w = r['weight']
        total_w += w
        weighted_sum += w * pct

        if pct > 0:
            up += 1
        elif pct < 0:
            down += 1
        else:
            flat += 1

        details.append((r['name'], r['code'], q['price'], pct, w, w * pct / 100.0))

    # 明细（按需打印）
    if verbose:
        print('【明细】')
        head = (pad('名称', 12) + pad('代码', 8) + pad('现价', 10) +
                pad('涨跌幅%', 11) + pad('权重%', 8) + pad('贡献%', 10))
        print(head)
        print('-' * disp_width(head))
        for name, code, price, pct, w, c in details:
            if price is None:
                print(pad(name, 12) + pad(code, 8) + '行情缺失')
                continue
            pct_str = colorize(pad(f'{pct:+.3f}', 11), pct)
            c_str = colorize(pad(f'{c:+.4f}', 10), c)
            print(pad(name, 12) + pad(code, 8) +
                  pad(f'{price:.3f}', 10) +
                  pct_str + pad(f'{w:.2f}', 8) + c_str)
        print('-' * disp_width(head))

    # 可转债统计（放大到 6.21%）
    avg_pct = None
    cb_contrib = 0.0
    if total_w > 0:
        avg_pct = weighted_sum / total_w
        cb_contrib = avg_pct * CB_TOTAL_WEIGHT / 100.0
        print(f'【统计】上涨 {up} 只 / 下跌 {down} 只 / 平盘 {flat} 只')
        print(f'【权重】披露覆盖：{total_w:.2f}%，放大到三季报实际 {CB_TOTAL_WEIGHT:.2f}%')
        print('【加权平均涨跌幅】：' + colorize(f'{avg_pct:+.3f}%', avg_pct))
        print('【对组合净值贡献】：' + colorize(f'{cb_contrib:+.4f}%', cb_contrib))
    else:
        print('未获取到有效转债行情')

    # ---------- 债券基金部分（ETF 代理估算，全覆盖） ----------
    print('=' * 60)
    bond_codes = [code for _, _, code in BOND_FUND]
    bond_quotes = fetch_quotes(bond_codes, tag='债券ETF')

    bond_total_contrib = 0.0
    bond_total_weight = 0.0
    for name, weight, code in BOND_FUND:
        bond_total_weight += weight
        q = bond_quotes.get(code)
        if q:
            chg = q['pct']
            c = weight * chg / 100.0
            bond_total_contrib += c
            line = (pad(name, 14) + pad(f'{weight:.2f}', 10) +
                    pad(q['name'], 18) +
                    colorize(pad(f'{chg:+.3f}', 12), chg) +
                    colorize(pad(f'{c:+.4f}', 12), c))
        else:
            line = (pad(name, 14) + pad(f'{weight:.2f}', 10) +
                    pad('行情缺失', 18) + pad('--', 12) + pad('--', 12))
        print(line)

    print(f'{"合计":<16}{bond_total_weight:>10.2f}%  '
          f'{"债券ETF代理贡献":>22}'
          f'{bond_total_contrib:+.4f}%')

    # ---------- 加权核算 ----------
    total_asset_chg = cb_contrib + bond_total_contrib
    net_chg = total_asset_chg / LEVERAGE

    total_coverage = CB_TOTAL_WEIGHT + bond_total_weight

    print('\n加权核算计算')
    print('-' * 40)
    print(f'  可转债权重          ：{CB_TOTAL_WEIGHT:.2f}%')
    print(f'  非转债债券权重      ：{bond_total_weight:.2f}%')
    print(f'  总资产覆盖权重      ：{total_coverage:.2f}% (目标104.74%)')
    print('  可转债贡献          ：' + colorize(f'{cb_contrib:+.4f}%', cb_contrib))
    print('  债券基金贡献        ：' + colorize(f'{bond_total_contrib:+.4f}%', bond_total_contrib))
    print('  总资产估算涨跌      ：' + colorize(f'{total_asset_chg:+.4f}%', total_asset_chg))
    print(f'  杠杆率              ：{LEVERAGE:.4f}')
    print('  基金净值估算涨跌    ：' + colorize(f'{net_chg:+.4f}%', net_chg))
    print('-' * 40)

    # ---------- 指数行情 ----------
    idx_quotes = fetch_quotes([s for s, _ in INDEX_SYMBOLS], tag='指数')
    idx_result = {}
    for sym, label in INDEX_SYMBOLS:
        q = idx_quotes.get(sym)
        if q:
            pct_str = colorize(f'{q["pct"]:+.2f}%', q['pct'])
            print(f'{label:6s} {q["price"]:>10.2f}  {pct_str}')
            idx_result[label] = (q['price'], q['pct'])
        else:
            print(f'{label:6s} {"--":>10s}  {"--":>6s}')
            idx_result[label] = (None, None)

    print(f'\n  本轮耗时 {time.time() - t_start:.2f}s')

# ============================ 主循环 ============================
def main():
    try:
        while True:
            verbose = ask_detail()
            cycle_start = time.time()
            try:
                run_once(verbose=verbose)
            except Exception as e:
                print(f'[错误] {now_str()} 本轮运行失败：{e}', file=sys.stderr)

            elapsed = time.time() - cycle_start
            wait = max(0.0, INTERVAL - elapsed)
            next_time = time.strftime('%Y-%m-%d %H:%M:%S',
                                      time.localtime(time.time() + wait))
            print(f'【等待】下次运行：{next_time}  (Ctrl+C 退出)\n')

            try:
                time.sleep(wait)
            except KeyboardInterrupt:
                raise
    except KeyboardInterrupt:
        print('\n【退出】用户中断，已停止定时任务。')

if __name__ == '__main__':
    main()
