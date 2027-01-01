<!-- auto-mas:i18n {"display_name_i18n":{"zh_CN":"SignFlow Token 获取","en":"SignFlow Token Access"},"description_i18n":{"zh_CN":"通过扫码、短信或账密获取各游戏社区 Token，凭据仅保存在本机。","en":"Obtains game community tokens via QR code, SMS or credentials. Credentials stay on this machine."},"tags_i18n":{"zh_CN":["游戏社区","Token 获取"],"en":["community","token"]}} -->

<h1 align="center">AUTO-MAS · SignFlow Token 获取</h1>

<p align="center">在 SignFlow 中获取和更新游戏社区登录凭据。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-token/"><img alt="PyPI" src="https://img.shields.io/pypi/v/auto-mas-signflow-token?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Lance0174](https://github.com/Lance0174)
<!-- maintainers:end -->

## 功能介绍

按平台使用扫码、短信或账号密码登录，将凭据写回所选账号组。你可以检查凭据是否已配置、格式是否正确，并为支持的平台刷新凭据。

## 首次使用

1. 先启用 SignFlow 核心插件。此工具需要在「神秘入口」解锁后才能在市场中看到和启用。
2. 打开游戏社区账号的「填入凭证」窗口，选择对应平台支持的登录方式。
3. 完成验证，核对账号组和凭据状态。库街区和云原神暂不支持自动刷新，过期时需重新获取。

### 验证方式与数据发送

库街区登录前必须过极验。两种走法：

- 自动验证（默认）：插件配置里 `Captcha.Mode` 默认是 `yunma`，由本插件跑极验的滑块或图标识别。
  滑块识别用 numpy / opencv 本地算，不联网；图标识别会把验证图转发给云码，只在填了 `Captcha.YunmaToken` 时启用。
  自动识别不可用时，前端会弹出手动极验，让用户完成后再发短信。
- 手动验证：把 `Captcha.Mode` 设为 `manual` 后，前端把验证材料交给 `POST /api/plugin/signflow/token/login/send` 的 `verification`。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。插件源码位于 [src](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow-token/src)，SDK 和第三方依赖见 [pyproject.toml](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/packages/signflow-token/pyproject.toml)。构建和发布步骤见[仓库首页](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow)。历次更新见[更新日志](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/CHANGELOG.md)。

<details>
<summary>开发、测试与发布说明</summary>

- 盘点账号组里各平台凭据的配置与格式状态（不输出凭据原文）。
- 刷新并写回凭据：森空岛（换 token）、米游社（派生 cookie_token 后合并回原 Cookie）、塔吉多（refreshToken 轮换）。
- 库街区、云原神暂不支持自动刷新，会如实提示去重新获取。
- 获取凭据：森空岛与米游社扫码登录、塔吉多账密登录、库街区短信登录都在本插件内完成，
  并写回账号组；核心插件只代理转发，不直接调用上游协议。
- 库街区短信登录由本插件自己完成极验、发码、换凭据，是全仓唯一一处需要人机验证的登录。

上述能力通过核心插件「填入凭证」弹窗里的按钮使用；若另装了 Cookie 获取插件，
弹窗会在其支持的凭据旁显示「获取 Cookie」按钮。

本插件与其他三个包一起通过 `publish.yml` 发布到 PyPI，四个发行包使用同一版本号。
它同时命中主程序的受控插件名单：没有在「神秘入口」解锁时，市场里既看不到条目，
绕过市场安装也会被宿主拒绝启用——这是宿主的有意门禁，不是插件故障。

</details>

## 关于

### 特别鸣谢

- 感谢 [Better-MAS-Tools](https://github.com/Lance0174/Better-MAS-Tools) 提供社区凭据管理功能与界面参考。

第三方来源与授权说明见 [NOTICE.md](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/NOTICE.md)。

### 贡献者

感谢以下贡献者对本项目做出的贡献

<a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors">

  <img src="https://contrib.rocks/image?repo=AUTO-MAS-Project/auto-mas-plugin-suite-signflow" />

</a>

### Star History

[![仓库 Star 趋势](https://api.star-history.com/chart?repos=AUTO-MAS-Project/auto-mas-plugin-suite-signflow&type=date)](https://www.star-history.com/?repos=AUTO-MAS-Project/auto-mas-plugin-suite-signflow&type=date)

### 官方社区

欢迎加入 AUTO-MAS 项目组官方社群！

- QQ 交流群：[957750551](https://qm.qq.com/q/bd9fISNoME)
- QQ 开发者交流群：[1094208135](https://qm.qq.com/q/MJYbfjwScM)
- Telegram：[@AUTO_MAS_top](https://t.me/AUTO_MAS_top)
