<!-- auto-mas:i18n {"display_name_i18n":{"zh_CN":"SignFlow 抽卡记录","en":"SignFlow Gacha Records"},"description_i18n":{"zh_CN":"记录并展示抽卡结果，首批接入森空岛明日方舟，其他游戏按 tag 分页预留。","en":"Records and displays gacha results. Arknights via Skland first; other games are reserved behind per-game tabs."},"tags_i18n":{"zh_CN":["游戏社区","抽卡记录"],"en":["community","gacha"]}} -->

<h1 align="center">AUTO-MAS · SignFlow 抽卡记录</h1>

<p align="center">查看森空岛《明日方舟》抽卡记录，按账号和卡池筛选。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-gacha/"><img alt="PyPI" src="https://img.shields.io/pypi/v/auto-mas-signflow-gacha?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Lance0174](https://github.com/Lance0174)
<!-- maintainers:end -->

## 功能介绍

按账号 UID、游戏和卡池筛选本机记录，查看每个卡池的累计抽数，以及距离上次获得最高稀有度角色的抽数。当前支持森空岛《明日方舟》。

## 首次使用

1. 在插件中心先启用 [SignFlow 游戏社区](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow)，再启用「SignFlow 抽卡记录」。
2. 在核心插件中添加森空岛账号并配置凭据。
3. 打开「抽卡记录」，手动读取一次，再选择账号和卡池查看结果。

刷新列表只读本地存档 `data/signflow/gacha.json`。只有手动读取时才会访问官方接口，频繁请求可能触发风控。插件不会在启动或签到后自动读取。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。插件源码位于 [src](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow-gacha/src)，SDK 和第三方依赖见 [pyproject.toml](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/packages/signflow-gacha/pyproject.toml)。构建和发布步骤见[仓库首页](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow)。历次更新见[更新日志](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/CHANGELOG.md)。

## 关于

### 特别鸣谢

- 感谢 [Better-MAS-Tools](https://github.com/Lance0174/Better-MAS-Tools) 提供抽卡记录功能与界面参考。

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
