# VowTune（AI 定制专属情歌）15 分钟上线 + `$300` 个体户精准投流军规手册

> **项目源码目录**：`F:\FL\vowtune-song-funnel`
> **本地体验入口**：`http://127.0.0.1:7895`（老板 `$300` 止损 ROAS 总控台：`http://127.0.0.1:7895/admin`，默认密码 `vowtune2026`）
> **商业模式**：零阴间订阅 · 45 秒免费听 2 版带对方真名的 35 秒高潮试听 → **`$29` 一次性标准礼盒** / **`$41` 一次性双曲风+1080p 动图 MV 完整礼盒**（全自动进入你已过审的 Creem 支付宝通道）。

---

## 第一步：你本人只需做这 3 件小事（总耗时 ~10 分钟，**前期基建硬成本降到 `$0`！**）

### 1. 直接零成本复用你已有的 `music.terraeo.com` + Cloudflare（省 `$10` 域名费！）
- **完全不用再买新域名！** 直接在你已接入 Cloudflare 的 `terraeo.com` 下新增 1 条 `CNAME` 解析：`music` → 指向新部署的独立 Render 容器（与 `terraeo.com` 和 `optics.terraeo.com` 100% 物理隔离，互不影响，Cloudflare 自动签发全球 HTTPS 证书）。
- 底部客服邮箱直接配 `support@terraeo.com`，和域名完全一致，过 Google Ads 审核极其顺滑！（等第 1 轮 `$100` 跑通正 ROAS，以后想买独立 `.com` 随时 5 分钟切换。）

### 2. 用 1 把 Google AI Studio 的 `GEMINI_API_KEY` 直连 Google Flow 同源底模 `Lyria 3 Pro / Lyria 4`！
- **绝不把网页端 `flow.google.com` 拿来挂后端**（网页端会掉登录/弹人机校验，无法 7×24 睡后运行）；
- **正确黄金组合（双吃 Google 生态）**：
  1. **网页端 Google Flow（`flow.google.com`）免费点数** → 用来一次生成 **3 首录音室级英文真人唱腔展示样曲**，直接存为 `data\samples\sample_anniversary.mp3` / `sample_christmas.mp3` / `sample_wedding.mp3` 放进首页展示，让老外一进页面就被音质震撼！
  2. **后端 24h 自动给老外实时出歌** → 直接去 `https://aistudio.google.com/apikey` 拿 1 把官方 **`GEMINI_API_KEY`**（按量付费、零月租），这一把 Key 同时干两件事：
     - 用 `gemini-2.5-flash` 写走心去 AI 味歌词（每首 `< $0.0005`）；
     - 用 Google Flow 完全同源的官方 **`lyria-3-pro-preview`（~$0.08/首）或 `lyria-4`（~$0.10/首）** 实时生成 48kHz 真人唱腔完整母带，再由 `ffmpeg` 自动截出前 35 秒高潮试听！（彻底省掉注册 `fal.ai` 和 OpenAI 的麻烦！）

### 3. 在你已经过审的 Creem 后台建 2 个一次性商品（2 分钟，直通支付宝提现！）
登录你已过审的 Creem（`PulseData Labs`）：
1. **商品 1（One-Time `$29.00`）**：`VowTune Standard Custom Song Gift (Full MP3 + Printable Lyric Poster)` → 复制 Checkout URL 填入 `CREEM_CHECKOUT_29_URL`；
2. **商品 2（One-Time `$41.00`）**：`VowTune Complete Keepsake Bundle (Both Versions + 1080p Video + Poster)` → 复制 Checkout URL 填入 `CREEM_CHECKOUT_41_URL`；
3. 在 Creem Webhooks 添加：`https://music.terraeo.com/api/webhooks/creem`，勾选 `checkout.completed`，把 Signing Secret 填入 `CREEM_WEBHOOK_SECRET`。

### 4. 部署到独立 Render 免费容器（`$0/月`）
- 本目录自带 `Dockerfile`（已内置 `ffmpeg` 与字体），推到新 GitHub 仓库 → 在你的独立 Render 免费号部署为 Docker Web Service → 填入 `.env.example` 里的 `GEMINI_API_KEY` + Creem 变量 → 在 Cloudflare 给 `music.terraeo.com` 加 CNAME 即全球 HTTPS 上线！

---

## 第二步：中国个体户营业执照开通 Google Ads 防封与验证流程

1. **开户与绑卡**：用干净固定网络访问 `https://ads.google.com` 创建广告账号，账单国家选中国大陆（或按美元 Visa 卡账单地一致），绑定你的美元 Visa 卡。
2. **立即完成「广告客户验证（Advertiser Verification）」**：
   - 后台点击 **结算 → 广告客户验证 → 开始**；
   - 问是否广告代理：选 **否**；谁付款：选 **自己直接付款**；
   - 主体类型：选 **组织（Organization）**（中国个体户带统一社会信用代码，在 Google 体系按组织提交）；
   - 上传你的 **个体户营业执照清晰彩色照片**（里面正好有 `数字内容制作服务`、`文艺创作`、`软件开发`，与 VowTune 100% 一致！）+ **经营者身份证正反面**；
   - 通常 **3–5 个工作日**（快则几小时）过审，过审后再开跑广告最稳！
3. **网站合规体检（已在代码中全部替你写好）**：
   - 首页/结账页明码标价 `$29` / `$41` 一次性买断、无隐藏扣费；
   - 底部已齐备 `/terms`、`/privacy`、`/refund`（14 天满意退款保障）、`/contact` 完整英文法律页。

---

## 第三步：`$300` 军规第 1 轮（`$100` = `$20/天 × 5 天`）精准投流包（直接照抄！）

> **铁律**：新建 **纯搜索广告（Search Only）**，**关闭**展示网络（Display Network）与搜索合作伙伴（Search Partners），**地区只选**：`United States`、`United Kingdom`、`Canada`、`Australia`，语言：`English`，出价策略先选 **Maximize Clicks（尽可能争取更多点击）并设单次点击上限 Max CPC = `$1.80`**！

### 1. 高意向精准买单关键词（全部用 `[完全匹配]` 和 `"词组匹配"`，绝不开广泛匹配！）
```text
[songfinch alternative]
[custom song gift]
[personalized song gift]
"custom anniversary song"
"personalized song for wife"
"personalized song for husband"
"instant custom song gift"
"last minute anniversary song"
"custom christmas song gift"
"custom valentines day song"
"make a personalized song for someone"
```

### 2. 必须提前加好的「否定关键词防烧钱护盾」（Negative Keywords — 挡掉所有白嫖党！）
```text
free
suno
udio
download
mp3
ringtone
karaoke
lyrics only
chords
sheet music
youtube
spotify
tiktok
app
generator free
ai music free
```

### 3. 直接照抄的 3 组高点击英文搜索广告文案（Responsive Search Ad）
- **Headlines（标题）**：
  - `Custom Song Gift in 2 Minutes`
  - `Hear 2 Free Previews First`
  - `$29 One-Time (vs $199 Studios)`
  - `Sing Their Real Name & Story`
  - `No Subscriptions · Zero Wait`
  - `Instant MP3 + Printable Lyrics`
  - `Best Last-Minute Anniversary Gift`
  - `14-Day 100% Guarantee`
- **Descriptions（描述）**：
  - `Skip the $199 price tag and 7-day wait. Share 3 real memories & hear 2 studio previews FREE in 2 mins.`
  - `Unlock full 3-min studio MP3, interactive gift reveal link & printable framed lyric poster. One-time $29.`
  - `Love both musical vibes? Upgrade to Both Versions + 1080p Keepsake Lyric Video for $41 one-time.`

---

## 第四步：每天 10 分钟操盘止损纪律（看 `/admin` 信号灯执行）

- **每天晚上花 2 分钟**：打开 Google Ads 看当天花费和点击，录入 `http://你的域名/admin`（同时每天看一眼 Google Ads「搜索字词 Search Terms」，把不相关的垃圾词立刻拉进否定关键词！）。
- **第 5 天花满 `$100` 铁血裁决**：
  - 🔴 **红灯止损**：`0` 成交且付费墙点击率 `< 3%` → **立刻暂停广告！** 剩下的 `$180` 一分不亏，咱们立刻分析掉率改落地页或切方案 2；
  - 🟡 **黄灯调优**：出了 `1` 单或付费墙点击率 `>= 6%` → 修掉率最高的一步再测 `$40`；
  - 🟢 **绿灯放量**：出了 **`>= 2` 单真美金（实收 `$58–$82+`）** → 关掉不出单的词，把剩余 **`$180`** 全部砸向胜出词，并同步开 **Microsoft Bing Ads（CPC 低 30%–70%）** 和 **Meta 反应视频流**，冲击 **`ROAS >= 1.3x`** 正式启动睡后印钞飞轮！
