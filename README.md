# liquidity-levels

流动性交易法找点位策略（**Liquidity Levels & Microstructure Analyzer**）Skill + OKX 模拟盘执行工具。

基于衍生品微观结构（免费公开 API，零第三方依赖），自动定位上下方 3～5 档共振流动性池，并支持通过 OKX 模拟盘（`x-simulated-trading: 1`）进行低杠杆分档限价挂单测试。

## 核心能力

1. **四维流动性点位分析 (`scripts/analyze_liquidity.py`)**
   - **估算清算池**：结合 OKX / Hyperliquid / Binance 跨所 OI 与 4H 成交密集区，推算 10x / 20x / 25x / 50x 杠杆多空爆仓密集带及 ±3% / ±6% 爆仓不对称度；
   - **期权 Gamma 压制（BTC / ETH）**：通过 Deribit 免费公开期权链 API 识别近月加权 **Call Wall**、**Put Wall**、**Max Pain** 与 **ATM IV**；
   - **结构流动性 & 盘口墙**：识别未触碰的 4H 前高（BSL）/ 前低（SSL）、OKX 400 档异常挂单墙及 ±2% 深度；
   - **衍生品主导度 & 成本锚**：计算合约/现货成交比、资金费率、期现基差与 7D VWAP，自动共振打分（`★` / `★★` / `★★★`）。

2. **OKX 模拟盘安全执行 (`scripts/okx_demo_trade.py`)**
   - 代码强制写死 `x-simulated-trading: 1`，仅连 OKX 模拟盘，绝不触碰实盘资金；
   - 支持双向持仓 + 低杠杆初始化（`setup`）、单笔/分档限价挂单并附带服务器托管止盈止损（`limit` / `ladder`）、预演模式（`--dry-run`）、查询模拟盘可交易合约（`pairs`）、查状态（`status`）、撤单（`cancel`）与平仓（`close`）。

3. **本地 DPAPI 加密凭证表单 (`scripts/setup_demo_creds.py`)**
   - Windows 桌面密码遮罩弹窗，调用 Windows 原生 DPAPI（`CryptProtectData`）将模拟盘 API Key 绑定当前用户加密保存为 `demo_creds.dpapi`，不落盘明文。

## 快速开始

### 1. 安装为全局 Skill
将本仓库克隆或复制到 `~/.gemini/config/skills/liquidity-levels/`（Windows 路径为 `C:\Users\<你的用户名>\.gemini\config\skills\liquidity-levels\`）。

### 2. 运行流动性点位分析（无需 API Key）
```bash
# 使用 config.json 默认列表 (BTC, HYPE, UNI)
python scripts/analyze_liquidity.py

# 指定币种
python scripts/analyze_liquidity.py BTC ETH
```

### 3. 配置并运行 OKX 模拟盘（可选）
1. 在 OKX 网页端切换至 **模拟交易**，创建模拟盘 V5 API Key（勾选「交易 → 永续合约」，交易币种选择全部或包含 `BTC` + `USDT`）。
2. Windows 下双击 `打开加密表单.bat`（或运行 `python scripts/setup_demo_creds.py`）加密保存模拟盘凭证，或设置环境变量 `OKX_DEMO_API_KEY` / `OKX_DEMO_API_SECRET` / `OKX_DEMO_PASSPHRASE`。
3. 查看账户与挂单：
```bash
python scripts/okx_demo_trade.py status
python scripts/okx_demo_trade.py setup --symbol BTC --lever 3
python scripts/okx_demo_trade.py ladder --symbol BTC --side short --prices 62000,64800 --usdt-each 1000 --tp 59800 --sl 66600 --dry-run
```

## 风险提示
- 本工具仅用于衍生品微观结构数据分析与模拟盘策略研究，不构成任何投资建议。
- 切勿将 `demo_creds.dpapi` 或任何真实 API 密钥提交至代码仓库。
