<!-- auto-mas:i18n {"display_name_i18n":{"zh_CN":"SignFlow 日常便笺","en":"SignFlow Daily Notes"},"description_i18n":{"zh_CN":"在游戏社区页面补充展示各游戏日常便笺的完整内容，不干扰 AUTO-MAS 自带的活动展示。","en":"Shows the full in-game daily note content on the community page without interfering with AUTO-MAS activity feeds."},"tags_i18n":{"zh_CN":["游戏社区","日常便笺"],"en":["community","daily-note"]}} -->

<h1 align="center">AUTO-MAS · SignFlow 日常便笺</h1>

<p align="center">在游戏社区中查看体力、委托和派遣进度。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-notes/"><img alt="PyPI" src="https://img.shields.io/pypi/v/auto-mas-signflow-notes?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Lance0174](https://github.com/Lance0174)
<!-- maintainers:end -->

## 功能介绍

在 SignFlow 工作台按账号查看各游戏的日常便笺。插件沿用核心插件的账号和凭据，单独查询并缓存便笺内容，保留 AUTO-MAS 原有的活动展示。

## 首次使用

1. 在插件中心先启用 [SignFlow 游戏社区](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow)，再启用「SignFlow 日常便笺」。
2. 在工作台添加游戏社区账号并填入对应平台的凭据。
3. 打开便笺页面，核对角色和体力等信息。更新有延迟时，可等缓存过期后再查询。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。插件源码位于 [src](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow-notes/src)，SDK 和第三方依赖见 [pyproject.toml](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/packages/signflow-notes/pyproject.toml)。构建和发布步骤见[仓库首页](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow)。历次更新见[更新日志](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/CHANGELOG.md)。

<details>
<summary>开发、测试与发布说明</summary>

依赖核心插件「SignFlow 游戏社区」提供的服务 `signflow.community`（账号投影、凭据字段名与代理地址）；核心插件未启用时，本插件无法启用。
采集实现（平台协议、角色发现、并发请求、串行锁与 240s / 30s 两级缓存）在本插件内，不向宿主转发。
本插件自己不开 HTTP 端点，查询由核心插件代发 `POST /api/plugin/signflow/notes/query`。

</details>

## 关于

### 特别鸣谢

- 感谢 [Better-MAS-Tools](https://github.com/Lance0174/Better-MAS-Tools) 提供日常便笺功能与界面参考。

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
