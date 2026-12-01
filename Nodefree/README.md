# Nodefree — Clash 免费节点分享（放在 Yevora/Euorg 仓库的 Nodefree/ 目录）

仓库：**Yevora/Euorg**，项目在 `Nodefree/` 下面。
域名：以后再加（计划用 clash.fastkj.eu.org）。没绑域名之前，先用 Vercel
给的默认域名访问，订阅地址就是 `https://<默认域名>/clash/all.yaml`。
订阅（Clash）：**/clash/all.yaml**
通用订阅：**/clash/v2ray.txt**

独立静态页（`index.html`），不用 Vite 构建。Vercel 直接部署 Euorg 这个
仓库就行，根目录 `vercel.json` 会把 `/` 和 `/clash/*` 转到 `Nodefree/` 下面。
域名以后在 Vercel 控制台加上就行，代码不用改——首页的订阅地址
是按当前域名自动生成的。

## 它怎么工作（不用手动下载上传）

```
上游公开免费源 (scripts/sources.json, 10 个)
        ↓  GitHub Actions, 每天 22:00 UTC = 次日 06:00 北京时间
scripts/fetch_nodes.py
        ↓  解析 Clash YAML / 明文链接 / base64 订阅，去重，清理脏数据
clash/all.yaml        ← 完整 Clash 配置，最多 800 个节点
clash/v2ray.txt       ← 明文节点链接，给 v2rayNG 用
clash/manifest.json   ← 更新时间、节点数、国家分布、各源状态
        ↓  push 到本仓库，Vercel 自动部署
https://clash.fastkj.eu.org/clash/all.yaml   ← 订阅地址永远不变
```

## 旧节点怎么自动删除

- 每次运行都**覆盖写**同一个 `all.yaml`，不按日期堆文件。
- 脚本会删掉 `clash/` 里除 `all.yaml`、`v2ray.txt`、`manifest.json` 外的所有旧文件（包括 v1 的 `Neat_config*`）。
- 兜底：如果解析出的节点少于 20 个，本次不写文件、不提交，保留昨天那份，不会把空订阅发出去。
- 死源不会写进文件：HTTP 非 200、内容小于 1000 字节、内容是 `404: Not Found` 的源直接跳过（v1 的 bug 就是把 404 正文存成了节点文件）。

## 本地运行

```bash
pip install pyyaml
python3 scripts/fetch_nodes.py
```

## 手动触发一次更新

GitHub 仓库 → Actions → “Update free nodes (daily)” → Run workflow。

## 加 / 换上游源

改 `scripts/sources.json`，一行一个 `{name, url}`，下次定时任务自动生效。

## v1 删掉的东西

- 浏览器里同步、GitHub Token 存 localStorage、写死在前端的后台密码：全部删掉。
  同步只在 GitHub Actions 里跑，用仓库自带的 `GITHUB_TOKEN` 写回本仓库，不需要任何个人 Token。
- 后台管理页 `AdminDashboard`、浏览器同步服务 `githubService`、整套 Vite/React 前端：
  不再使用，改成一个静态 `index.html`（和 youzi 一样），只读同域的 `/clash/manifest.json`，
  不调 GitHub API，不用构建。

## 注意

免费节点基本都是机房 IP，不是原生住宅 IP，寿命几小时到几天，速度不保证，
不要用来登录银行、支付。仅供学习研究。
