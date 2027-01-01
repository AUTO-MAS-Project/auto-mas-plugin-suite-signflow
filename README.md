<h1 align="center">AUTO-MAS · SignFlow 游戏社区套件</h1>

<p align="center">在同一个工作台管理游戏社区账号、签到、日常便笺和抽卡记录。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow/"><img alt="signflow" src="https://img.shields.io/pypi/v/auto-mas-signflow?label=signflow&amp;style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-notes/"><img alt="signflow-notes" src="https://img.shields.io/pypi/v/auto-mas-signflow-notes?label=signflow-notes&amp;style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-gacha/"><img alt="signflow-gacha" src="https://img.shields.io/pypi/v/auto-mas-signflow-gacha?label=signflow-gacha&amp;style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow-token/"><img alt="signflow-token" src="https://img.shields.io/pypi/v/auto-mas-signflow-token?label=signflow-token&amp;style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Lance0174](https://github.com/Lance0174)
<!-- maintainers:end -->

## 功能介绍

[核心插件](packages/signflow/README.md) 负责账号管理、自动签到、结果保存和通知。只需要签到时，安装核心插件即可。

想查看体力和委托进度，可以加装[日常便笺](packages/signflow-notes/README.md)。[抽卡记录](packages/signflow-gacha/README.md) 支持按账号和卡池查看《明日方舟》记录。[Token 获取](packages/signflow-token/README.md) 提供扫码、短信等登录方式，需要先在「神秘入口」解锁。三个附属插件都依赖核心插件。

## 首次使用

1. 从插件中心安装并启用「SignFlow 游戏社区」，打开「工具」中的 SignFlow。
2. 新建社区账号并填入凭据，使用「立即签到」核对结果。
3. 按需设置自动签到与兜底时间，安装需要的附属插件。

### 从旧版升级

跨版本升级只补装核心和便笺。旧版自动签到开启时恢复签到计划，旧版便笺开启且有可用账号时恢复便笺。单独开启便笺不会开启签到。抽卡与凭据工具按需安装，凭据工具仍需解锁。
社区账号数据由插件自己的 `data/signflow/accounts.json` 持有（凭据加密保存）。宿主不再
写入或调度社区数据，旧版 `GameSign_Accounts` 字段暂作一次性只读迁移来源保留，待旧数据
迁移完成后的版本移除。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。各包的依赖、代码和测试说明见 [packages](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages)。

<details>
<summary>开发、测试与发布说明</summary>

### 插件与服务

| 目录 | 发行包 | 插件 ID | 作用 |
| --- | --- | --- | --- |
| `packages/signflow` | `auto-mas-signflow` | `signflow` | 游戏社区核心插件：签到、账号、平台协议与社区数据门面 |
| `packages/signflow-notes` | `auto-mas-signflow-notes` | `signflow_notes` | 日常便笺（游戏内体力、委托、派遣等完整内容） |
| `packages/signflow-gacha` | `auto-mas-signflow-gacha` | `signflow_gacha` | 抽卡记录（首批仅森空岛明日方舟） |
| `packages/signflow-token` | `auto-mas-signflow-token` | `signflow_token` | Token 获取（扫码 / 短信 / 账密），受神秘入口授权门禁 |

附属插件按服务名依赖核心插件，核心插件未启用时它们无法启用：

| 附属插件 | 依赖的服务 | 说明 |
| --- | --- | --- |
| 日常便笺 | `signflow.community` | 只读便笺查询：自带采集实现，只借账号投影与凭据字段名 |
| 抽卡记录 | `signflow.community` | 需要账号与平台凭据 |
| Token 获取 | `signflow.community` | 需要读写账号与凭据 |

签到执行、定时调度与通知都在核心插件内，并对外暴露 `signflow.sign`
（方法 `run_sign_in(force)`），供工具页触发器与宿主接线调用；六个平台协议
实现也随核心插件分发（`signflow/protocols/`），宿主不再内置社区协议。

### 工具页工作台

核心插件以工具插件身份接入 AUTO-MAS：启用后在「工具」页出现一个 SignFlow 标签页，
标题旁的 TAG 显示当天签到状态（未配置账号、今日待签到、已签到 N/M、签到异常、
待验证、自动签到已关闭等）。

界面是单页面工作台里的模块化页面：`packages/signflow/src/signflow/ui/` 只保留
`panel.js`、`panel.css`、`manifest.json` 与便笺背景素材 `assets/community-notes/`，由清单
登记为 `tools` 表面的 `workbench` 页面（`panelApi: 2`），不再提供插件设置页或独立的整页
界面。工作台用导航在六个模块间切换、一次只渲染当前模块：签到结果、社区账号、日常便笺、
抽卡记录、凭据维护、签到设置；控件复用宿主注入的 Ant Design Vue 与图标（`globalThis.__AUTO_MAS_HOST__.antd/icons`），
数据经宿主面板桥调用 `/api/plugin/signflow/*`。

- 签到设置（启用游戏社区、签到时间、兜底开关与兜底时间、完成后通知、启动后立即签到）
  保存在工具配置的 `Sign` 分组，工作台经宿主面板的 `panel.values` / `panel.saveConfig`
  读写，走宿主统一保存队列；面板不另存一份配置，也不在插件设置页重复展示。停用插件会
  清空工具配置，因此插件配置 `plugins/signflow.yaml` 的 `Sign` 分组保留为恢复镜像：
  插件在运行期与停用前把工具配置里的签到计划写回镜像，重启用时再播种回新建的工具配置，
  不会丢失签到计划。
- 兜底时间晚于签到时间且启用时，到点检查当天仍未完成的启用账号：成功以账号的签到完成
  日期为准，早上自动轮失败只记「今天已尝试」，不会冒充完成；兜底只重跑存在可重试必做失败
  的账号，已完成或只剩人工处理项的平台不重复请求，全部签完则安静跳过。只有「待验证」
  （需人工处理）、「跳过」（没有可签角色）或仅可选阶段失败的账号不会因为别的账号失败被
  捎带重跑；可选阶段（如米游币）的失败/待验证既不触发兜底，也不阻塞必做签到的完成判定。
  兜底按本日较早一轮结果合并判断并保留未解决项，避免其它平台成功把原失败冲掉。主签到因
  耗时过长跨过兜底时刻时，会在同一业务日内补做一次兜底检查。所有签到轮次串行执行；兜底
  等锁结束后会重新读取当天日报与补跑计划，若期间手动轮已经完成当天签到则静默结束，不会
  用旧失败覆盖新成功，也不发送重复通知。只有本轮实际产生新结果时才更新报告并触发通知，
  历史行继续留在原日报；报告保存按账号与平台合并：普通轮只更新部分账号时保留同日其它
  账号的结果，同账号重跑的平台才替换旧结果。启用兜底时兜底时间必须晚于
  签到时间，否则保存会被拒绝；旧配置或手工配置里无效的兜底时间由调度器按关闭处理，回退
  状态也不会展示不会执行的兜底计划。
- 社区账号列表提供「立即签到」「新建账号」与「填入凭证」。立即签到后结果区重新读取
  日报，空跑或只处理部分账号时不会用本轮返回遮住当天已有记录。扫码、账密、短信等 Token
  获取渠道都收进「填入凭证」弹窗；安装提供 Cookie 获取能力的插件后，对应凭据旁会
  多出「获取 Cookie」按钮（见下）。
- 库街区短信登录默认走自动验证（插件配置 Captcha.Mode 默认为 yunma；滑块本机识别，
  图标题填云码密钥后识别）；自动识别不可用时，「填入凭证」弹窗会弹出极验 v4 验证框，
  用户在弹窗内完成滑块/点选后自动带结果发送短信，无需修改插件配置。
- 存量账号若在旧版本被停用或关闭过个别游戏，账号卡上会直接给出「启用账号」和
  「恢复全部游戏」恢复入口；不恢复逐项开关，也不会默认改用户设置。
- 日常便笺按游戏分卡片展示，每款游戏可独立下拉切换账号；卡片标题区使用随包离线保存的
  五张原便笺背景（明日方舟、终末地、原神、星穹铁道、绝区零，见
  `ui/assets/community-notes/ATTRIBUTION.md`），资源以进度条+数值展示，状态与原因就地提示。
- 抽卡记录只接通明日方舟：查询已入库记录与卡池保底统计，或从已保存账号读取一位角色的
  记录；游戏列表由后端 `/gacha/games` 返回，不在前端写死。凭据维护按账号盘点各平台凭据
  的配置/格式状态并支持刷新可续期凭据。
- 工具配置保存 `Sign` 签到计划、隐藏的状态快照与「立即签到」触发器；TAG 用词条
  （`plugins.signflow.tool.*`）按当前语言生成，只读取快照，不在宿主的列表查询里扫描账号
  或启动签到。
- 宿主主程序的 `frontend/src/views/gamesign` 已随社区迁移删除。

#### 可选：Cookie 获取插件

核心插件不内置任何 Cookie 获取渠道。另装一个提供 `signflow.cookie` 服务的插件后：

- 该插件在启用时注册 `signflow.cookie` 服务；可通过可调用对象或 `.acquire` 方法接收
  凭据字段名（`SklandToken`、`MiyousheToken` 等），返回该字段的 Cookie 字符串或
  `{字段名: 值}` 字典（只采用本次请求的字段），支持异步。获取失败时统一提示
  「获取 Cookie 失败，请稍后重试」，不把第三方异常原文或凭据写入日志。
- 可选注册 `signflow.cookie.fields` 服务，返回该插件支持的字段列表；不注册时默认
  所有凭据字段都显示按钮；声明了字段清单就只在这些字段上开放获取动作和接口，声明读取
  失败或格式不对时按不可用处理，不会退回全字段。
- `/metadata` 会返回 `features.cookie = "ready"` 并在对应字段的 `actions` 中带上
  `"cookie"`；「填入凭证」弹窗据此显示「获取 Cookie」按钮，调用
  `POST /api/plugin/signflow/cookie/acquire` 把结果写入当前账号草稿，保存前不会落盘。

### 源码联调

```powershell
python scripts/link_dev.py --auto-mas D:\path\to\AUTO-MAS
```

`--auto-mas` 指向**宿主仓库根目录**（该目录下应能看到 `app/` 与 `plugins/`），
不是本仓库。脚本会把本仓库整体以目录联接挂到 `AUTO-MAS/plugins/AUTO-MAS-SignFlow`（宿主按多包仓库
自动展开 `packages/<子包>`；该目录已被主仓 `.gitignore` 忽略），并清理指向各子包的旧联接。
用 `--unlink` 撤销；目标目录不是联接时会报错而不是删除用户文件。

### 构建

```powershell
python -m pip install "build==1.6.1" "twine==7.0.0"
python -m build --outdir dist packages/signflow
```

四个包分别构建、分别发布到 PyPI；附属包通过 `auto-mas-signflow>=0.1.1,<0.2` 依赖核心包。
构建产物里已带 `LICENSE`、三语 `i18n/*.json` 与 `py.typed`，可用
`python -m twine check --strict dist/*` 自检。

### 发布

手动运行 `publish.yml` 会验收全部发行包，不上传 PyPI，也不创建 GitHub Release。

四个包同版本发布（lockstep）：先把四个 `packages/*/pyproject.toml` 的 `version` 与
`CHANGELOG.md` 一起改到同一版本，再打 `vX.Y.Z` 标签推送，`.github/workflows/publish.yml`
会在一次作业里依次构建四个包，校验元数据后用 PyPI 受信发布统一上传。

首次发布按 `auto-mas-signflow`、`auto-mas-signflow-notes`、`auto-mas-signflow-gacha`、
`auto-mas-signflow-token` 的顺序逐个登记 PyPI 受信发布者（工作流 `publish.yml`，Environment 填 `pypi`）。
先登记核心包再推标签。每个包上传成功后，登记下一个包，在同一次工作流中仅重新运行「发布到 PyPI」作业，
复用已验收的制品（保留 7 天）。四包齐全后创建 GitHub Release。后续版本一次上传四包，无需重新登记。

</details>

## 关于

### 特别鸣谢

- 感谢 [AUTO-MAS](https://github.com/AUTO-MAS-Project/AUTO-MAS) 社区维护原有的游戏社区账号和签到实现。
- 感谢 [Better-MAS-Tools](https://github.com/Lance0174/Better-MAS-Tools) 为日常便笺、抽卡记录和 Token 获取提供实现与界面参考。

更多来源及授权说明见 [NOTICE.md](NOTICE.md)。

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
