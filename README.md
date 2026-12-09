# noblehost-renew

`https://game.noblehost.cc` 自动续期（GitHub Actions 定时执行）。

## 站点机制（从录制静态页面反推）

1. 进入站点先过 Cloudflare 整页托管挑战（中文“正在进行安全验证”），无交互，正常浏览器 10~20s 自动放行。
2. 登录页 `/login` 表单内还有第二道 Turnstile（`#turnstile-login`，非交互，自动发 token），提交时必须带 `cf-turnstile-response`，否则前端直接 alert 拦截。
3. 登录成功进入仪表盘 `/`，服务器卡片 `.server-card-full-bg[data-server-id]`，倒计时在 `[title="Expiration Countdown"]` 里（如 `6d 15h 20m`）。
4. 续期：点卡片上的 `Renew` → `renewServer(id)` 打开 `#renewModal` 并渲染第三道 Turnstile（`#turnstile-renew-server`）→ 拿到 token 后前端自动
   `POST /api/server/{id}/renew`，body `{"cf-turnstile-response": token}`；成功返回 `{"success":true,...}` 并 +7 天。
5. 认证是 Flask session-cookie（`session` + `remember_token`），没有 CSRF token。

## 脚本行为

- patchright + 真 Chrome + headful（CI 里用 xvfb），过整页盾；等登录表单出现后再填账号密码。
- 优先复用 `COOKIE`（storageState JSON）里的 cookie；未登录或过期才用 `EMAIL` / `PASSWORD` 登录，登录成功后回写 `state.json`。
- 仪表盘解析每台服务器的剩余时间，只有剩余 ≤ `RENEW_THRESHOLD_H`（默认 24h）才续期，否则直接退出（exit 0，不发 TG）。
- 续期后重新加载仪表盘，用“续期前后剩余时间差 ≥ 6 天”做业务验收，差值为 0 视为“续期未生效”。
- 三态：成功 / 未到时间 → exit 0；失败 → exit 1（Actions 里红）。
- 有实际续期结果才发 TG，文案对齐 eooce 风格（邮箱脱敏 + 续期前后到期时间）。
- 出错位置自动截图到 `screenshots/`（整页盾超时、登录失败、Turnstile 没 token、续期被拒、续期未生效、未捕获异常等）；`DEBUG=1` 时还会在过盾后、登录后、仪表盘、续期弹窗、续期后各截一张。Actions 会把 `screenshots/` 作为 artifact 上传。

## Secrets

| 名称 | 必填 | 说明 |
| --- | --- | --- |
| `EMAIL` | 是 | 登录邮箱 |
| `PASSWORD` | 是 | 登录密码 |
| `COOKIE` | 否 | storageState JSON，首次运行后可自动回写 |
| `TG_BOT_TOKEN` / `TG_CHAT_ID` | 否 | Telegram 通知 |
| `GH_PAT` | 否 | classic PAT，带 `repo` 权限，用于把 `state.json` 回写成 `COOKIE` |
| `NODE_LINK` | 否 | 代理节点链接，workflow 会起 sing-box 并导出 `IS_PROXY` / `PROXY_SERVER` |

> 变量名已去掉 `NH_` 前缀：`NH_STATE` → `COOKIE`、`NH_EMAIL` → `EMAIL`、`NH_PASSWORD` → `PASSWORD`、`NH_SERVER_IDS` → `SERVER_IDS`、`NH_BASE_URL` → `BASE_URL`。如果之前已按旧名建过 Secrets，需要按新名重建。

## 使用

1. 推到 GitHub 仓库，在 Settings → Secrets 里配好 `EMAIL` / `PASSWORD`。
2. 先手动跑一次 `workflow_dispatch`，把 `dry_run` 勾上：只登录、打印每台服务器剩余时间，不调用续期。
3. 确认日志里能看到服务器卡片和剩余时间后，再让定时任务（每天 03:17 UTC）自己跑；也可以不勾 `dry_run` 手动跑一次。

## 环境变量

`BASE_URL`、`SERVER_IDS`（逗号分隔，限定只续某几台）、`RENEW_THRESHOLD_H`、`SHIELD_TIMEOUT`、`DRY_RUN`、`HEADLESS`、`COOKIE`、`STATE_FILE`、`DEBUG`（`1` 时多截调试图）、`SHOT_DIR`（默认 `screenshots`）、`PROFILE_DIR`、`IS_PROXY`、`PROXY_SERVER`、`TG_BOT_TOKEN`、`TG_CHAT_ID`。

## 注意

- 整页盾对自动化环境敏感：必须真 Chrome + headful（xvfb），`HEADLESS=true` 基本过不去。
- 若 ubuntu 上整页盾 240s 仍不过（xvfb 软渲染指纹被 CF 判为 SwiftShader），把 `runs-on` 改成 `macos-latest`，并把运行命令改成 `python renew.py`（macOS 不需要 xvfb-run）。
- `as/` 目录是录制包，含真实 cookie，已被 `.gitignore` 排除，不要提交。
- 未在本地跑过登录（按要求避免触发风控），首次验证请用 `dry_run`。
- 平台是否只在到期前若干小时才允许续期尚未验证；脚本默认剩余 ≤24h 才动手，失败时会把接口原文发到 TG，便于调整 `RENEW_THRESHOLD_H`。
