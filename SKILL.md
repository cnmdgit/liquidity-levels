---
name: liquidity-levels
description: >-
  流动性交易法找点位策略 (Liquidity Levels & Microstructure Analyzer)。当用户要求"找流动性点位"、
  "看清算池"、"看期权压制区/Gamma墙"、"流判法"、"流动性交易区间"、
  或查询 BTC/HYPE/UNI 等币种的上方阻力流动性池、下方支撑流动性池和分档挂单区时，使用此技能。
  支持：通过免费公开 API（OKX、Hyperliquid、Binance、Deribit）实时抓取衍生品微观结构，
  自动输出上下方 3~5 档共振流动性点位、合约/现货主导度评分、估算爆仓不对称度及逻辑止损提示。
---

# 流动性交易法找点位策略 (Liquidity Levels)

> **核心逻辑**：K 线只是结果，仓位结构才是原因。围绕**对手盘被迫爆仓/止损的流动性密集区**与**期权 Gamma 压制区**，提前标出上下 3～5 档共振区间，在合约主导的高流动性环境中做分档限价埋伏，并以“逻辑证伪 + 定额保证金隔离”控制尾部风险。

---

## 快速使用

```powershell
# 运行默认监控列表（config.json 中的 BTC、HYPE、UNI）
python ~/.gemini/config/skills/liquidity-levels/scripts\analyze_liquidity.py

# 指定单个或多个币种
python ~/.gemini/config/skills/liquidity-levels/scripts\analyze_liquidity.py BTC
python ~/.gemini/config/skills/liquidity-levels/scripts\analyze_liquidity.py BTC HYPE UNI
```

> **提示**：脚本调用外部公开行情 API，在受限网络沙箱内若请求失败，需在允许网络的环境中运行。

---

## 四维点位定位体系

| 维度 | 数据源（免费公开 API） | 作用 |
|------|------------------------|------|
| **① 估算清算池** | OKX / Hyperliquid / Binance 4H 成交密集成交区 + 跨所 OI | 结合 10x/20x/25x/50x 杠杆推算上下方理论爆仓密集区，并评估 ±3% / ±6% 多空爆仓不对称度 |
| **② 期权 Gamma 压制** | Deribit 公开期权链（BTC / ETH） | 识别近月加权 **Call Wall（上方强压制）**、**Put Wall（下方强支撑）**、**Max Pain** 及 **ATM IV** 波动率状态 |
| **③ 结构流动性 & 盘口墙** | OKX 4H K 线 + 400 档深度盘口 | 识别未触碰的 4H 前高（BSL）/ 前低（SSL）止损池 + 盘口异常大额挂单墙 + ±2% 深度（检测流动性真空） |
| **④ 衍生品主导度 & 成本锚** | 合约/现货成交比、资金费率、期现基差、7D VWAP | 评估策略适配度、是否出现拥挤费率，以及单边现货趋势风险 |

共振打分规则：多个独立信号（例如「估算清算池 + Deribit Call Wall + 4H 前高 BSL」）落在同一价格带内时自动合并，按信号数量标出 `★` / `★★` / `★★★` 优先级。

---

## 配置文件

编辑 [`config.json`](~/.gemini/config/skills/liquidity-levels/config.json) 修改默认监控币种：

```json
{
  "symbols": ["BTC", "HYPE", "UNI"],
  "default_exchange": "okx",
  "kline_interval": "4H",
  "kline_limit": 120,
  "max_levels_per_side": 5,
  "coinglass_api_key_env": "COINGLASS_API_KEY"
}
```

---

## 定时监控（可选）

当用户要求“定时盯 BTC/HYPE/UNI 的流动性点位”时，可使用 `schedule` 工具设置周期任务（例如每 4 小时 `0 */4 * * *`）运行 `analyze_liquidity.py`，重点关注：
- 现价逼近 `★★` / `★★★` 强共振流动性池（距离 ≤ 1.5%）；
- 资金费率极端化或 ±6% 估算爆仓池严重失衡；
- Deribit ATM IV 压缩至低位（预警即将变盘）。

---

## 执行与风控原则（必读）

1. **宁缺毋滥**：若脚本提示**低适配**或 **±2% 盘口深度偏薄（流动性真空）**，暂停在该币种上用区间接针法。
2. **非对称过滤**：高正费率/弱势环境下慎在下方硬接飞刀，优先在上方清算池/期权墙做反弹空；负费率空头拥挤时反之。
3. **逻辑止损 + 仓位隔离**：本策略以低杠杆分档限价挂单为主，若放量突破最外层强共振区（如期权 Call/Put Wall）且现货基差转强，说明开单逻辑失效，应果断止损；同时建议采用**固定小额保证金上限 + 盈利定期提现**的隔离风控。

---

## OKX 模拟盘交易执行（Demo Trading）

脚本 [`okx_demo_trade.py`](~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py) 强制写死 `x-simulated-trading: 1` 且仅读取 `OKX_DEMO_*` 环境变量，**不会触碰实盘资金**。

### 1. 配置模拟盘环境变量（PowerShell）

```powershell
$env:OKX_DEMO_API_KEY    = "你的模拟盘API_KEY"
$env:OKX_DEMO_API_SECRET = "你的模拟盘SECRET_KEY"
$env:OKX_DEMO_PASSPHRASE = "你的模拟盘PASSPHRASE"
```

### 2. 常用命令

```powershell
# 查看模拟盘余额、持仓和当前挂单
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py status

# 初始化双向持仓 + 低杠杆（默认 3x）
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py setup --symbol BTC --lever 3

# 在多个流动性点位分档挂限价单（先加 --dry-run 预演，确认后再去掉 --dry-run 提交）
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py ladder `
  --symbol BTC --side short --prices 62068,64834 --usdt-each 2000 --tp 60000 --sl 66500 --dry-run

# 单笔限价挂单（附带服务器托管的止盈止损）
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py limit `
  --symbol BTC --side long --price 57837 --usdt 2000 --tp 61300 --sl 56200

# 撤销该币种全部挂单 / 市价平仓
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py cancel --symbol BTC
python ~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py close --symbol BTC --side short
```

---

## 脚本目录

| 文件 | 说明 |
|------|------|
| [`analyze_liquidity.py`](~/.gemini/config/skills/liquidity-levels/scripts\analyze_liquidity.py) | 核心多维度流动性点位分析脚本（支持任意 OKX/Hyperliquid 合约币种） |
| [`okx_demo_trade.py`](~/.gemini/config/skills/liquidity-levels/scripts\okx_demo_trade.py) | OKX 模拟盘永续合约执行脚本（写死模拟盘 Header，支持分档挂单与 TP/SL） |
| [`config.json`](~/.gemini/config/skills/liquidity-levels/config.json) | 默认币种与参数配置 |
