<!-- auto-mas:i18n {"display_name_i18n":{"zh_CN":"SignFlow Token 获取","en":"SignFlow Token Access"},"description_i18n":{"zh_CN":"通过扫码、短信或账密获取各游戏社区 Token，凭据仅保存在本机。","en":"Obtains game community tokens via QR code, SMS or credentials. Credentials stay on this machine."},"tags_i18n":{"zh_CN":["游戏社区","Token 获取"],"en":["community","token"]}} -->

# SignFlow Token 获取

通过扫码、短信或账密获取各游戏社区 Token，凭据仅保存在本机。

依赖核心插件「SignFlow 游戏社区」（服务名 `signflow.community`）；核心插件未启用时，本插件无法启用。

## 能力

- 盘点账号组里各平台凭据的配置与格式状态（不输出凭据原文）。
- 刷新并写回凭据：森空岛（换 token）、米游社（派生 cookie_token 后合并回原 Cookie）、塔吉多（refreshToken 轮换）。
- 库街区、云原神暂不支持自动刷新，会如实提示去重新获取。
- 获取凭据：森空岛与米游社扫码登录、塔吉多账密登录、库街区短信登录都在本插件内完成，
  并写回账号组；核心插件只代理转发，不直接调用上游协议。
- 库街区短信登录由本插件自己完成极验、发码、换凭据，是全仓唯一一处需要人机验证的登录。

上述能力通过核心插件「填入凭证」弹窗里的按钮使用；若另装了 Cookie 获取插件，
弹窗会在其支持的凭据旁显示「获取 Cookie」按钮。

## 极验与云码

库街区登录前必须过极验。两种走法：

- 自动验证（默认）：插件配置里 `Captcha.Mode` 默认是 `yunma`，由本插件跑极验的滑块或图标识别。
  滑块识别用 numpy / opencv 本地算，不联网；图标识别会把验证图转发给云码，只在填了 `Captcha.YunmaToken` 时启用。
  自动识别不可用时，前端会弹出手动极验，让用户完成后再发短信。
- 手动验证：把 `Captcha.Mode` 设为 `manual` 后，前端把验证材料交给 `POST /api/plugin/signflow/token/login/send` 的 `verification`。

## 分发

本插件与其他三个包一起通过 `publish.yml` 发布到 PyPI，四个发行包使用同一版本号。
它同时命中主程序的受控插件名单：没有在「神秘入口」解锁时，市场里既看不到条目，
绕过市场安装也会被宿主拒绝启用——这是宿主的有意门禁，不是插件故障。

## 许可证

AGPL-3.0-or-later。第三方来源与许可见仓库根目录 [NOTICE.md](https://github.com/AUTO-MAS-Project/SignFlow/blob/main/NOTICE.md)。