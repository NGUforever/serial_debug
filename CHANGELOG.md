# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [1.5.0] — 2026-12-29

### 变更

- **产品入口收敛**：EDS 无参数启动只显示串口调试助手；工具菜单的“打开日志查看器”固定创建独立窗口。日志文件关联改为 `--log-view`，右键打开日志直接进入带筛选和数据监视功能的独立日志查看器。
- **主题一致性**：主窗口、AT 面板、独立日志查看器和数据监视器的跨进程主题同步轮询缩短到 1 秒；AT 面板增加显式主题重抛光，避免局部控件保留旧主题。
- **工具栏优化**：端口下拉框右侧新增刷新按钮；刷新保留手输端口并明确提示未检测端口。工具栏采用主题驱动的圆角、低对比边框、主操作层级和 hover/pressed 效果。

### 性能

- **日志查看器大文件**：首次打开改为后台读取、分类后再由 UI 渲染首批；筛选请求支持协作式取消；实时追加日志在数量较大或存在关键字时转后台筛选；加载更多单次上限从 5 万降为 1 千，避免构造大量树项导致桌面无响应。

## [1.4.0] — 2026-12-24

### 新增

- **主题跟随系统增强**：跟随系统模式下，选择某个具体主题会同时切换到对应深浅模式（系统深色时选浅色主题 → 即刻切换浅色模式，不再"无效"）；新增菜单栏「设置」（视图与帮助之间）→「跟随系统默认主题…」，可分别指定系统深色/浅色时使用的默认主题。
- **VSCode 主题导入**：自动扫描 ~/.vscode/extensions 下已安装主题扩展（含 One Dark Pro、Monokai Pro、MacOS Modern 等），转换为 EDS 主题并追加到主题菜单（"vscode:" 前缀），当前机器实测导入 35 套。
- **关于对话框重做**：显示当前版本号；技术栈信息可折叠；release note 按 CHANGELOG 版本逐条折叠展示（默认展开当前版本）。

### 修复

- 文件关联右键打开默认走集成日志查看器（Tab 内打开，筛选/数据监视功能完整），独立模式自动切换，嵌入失败才回退子进程。
- 嵌入日志查看器筛选/全局搜索面板转挂主窗口（非顶层 QMainWindow 的 DockWidget 不渲染问题），嵌入后筛选功能与独立窗口一致。
- AT 命令面板嵌入侧栏不显示（QSplitter 无 removeWidget 导致异常被吞、面板宽 0）。
- __version__ 版本号错误（1.0.0 → 与发布同步）。

## [1.3.0] — 2026-12-16

### 新增

- **串口调试 + 日志查看器集成工具**：主窗口中央改为 QTabWidget，两个 Tab——"串口调试"（原日志 + AT 侧栏布局原样保留）与"日志查看器"（QtLogViewerWindow 整窗嵌入，菜单/工具栏/状态栏/筛选/后台搜索等全部功能在 Tab 内原样可用）。工具菜单 Ctrl+L 在集成模式下直接切到日志 Tab；视图菜单新增"日志查看器"模式组（集成 Tab / 独立窗口），选择持久化到 config（`log_embedded`，默认集成）。独立窗口模式保留原子进程单实例启动路径（菜单项、`_run_log_viewer_only` 入口、双击文件关联均不变）。
- **品牌统一为 EDS（Embedded Develop Software）**：应用名 / 窗口标题 / 关于对话框 / 欢迎语 / 独立日志窗口标题统一改为 EDS；全新 EDS 图标（芯片 + 正弦波，圆角渐变底，Tabler Icons MIT 素材），生成 16→1024 全尺寸 PNG + Windows .ico + macOS .icns + 矢量 .svg，旧 icon_debug / icon_view 全系图标移除。
- **文件关联升级**：桌面入口合并为单一 EDS（`eds %F`，MimeType 覆盖 txt/log），双击 .txt/.log 启动集成窗口后自动加载文件并切到"日志查看器"Tab；独立模式回退路径保留。Linux install_linux.sh 重写为单命令 `eds` + 单 desktop 文件（旧 serial_debug/serial_debug_log 残留自动清理）；Windows 安装器改单"EDS"快捷方式 + 新 ProgId（升级安装自动清旧快捷方式/注册表）；macOS CFBundleName 改 EDS。

## [1.2.2] — 2026-11-30

### 新增

- **模糊筛选多关键词**：日志查看器筛选关键字支持空格分隔多词（AND 语义，所有词都命中才显示），单词行为不变；regex 模式不受影响。

### 性能（架构优化专项）

- **实时模式空闲 CPU 趋近 0**：数据监视 40ms 刷新定时器加数据代数门控——无新数据跳过全量重画（实测空闲单次 0.48ms vs 全量 5.7ms），新数据到达才刷曲线。
- **大日志加载不再冻结 UI**：监视窗口 load_log 移到后台线程（30 万行：旧版主线程全冻结 → 新版全程响应），状态栏实时进度，连续加载自动取消旧任务。
- **内存减半**：load_log 完成后数据统一转 numpy (xs, ys) 元组，同一数据从 3 份存储降为 1 份。

## [1.2.1] — 2026-11-13

### 新增

- **对话框统一最大化/还原**：全部自定义对话框（解析器配置/编辑图表/添加图表/连接串口/统计信息/AT 命令窗口等 7 处）标题栏带最大/还原按钮，双击标题栏切换。注意：客户区空白双击不再触发最大化（防表单误触）。
- **解析器源码+日志自动推导**：解析器配置中贴设备源码（C/C++/Python/Java/Rust/JS）+ 对应原始日志 → 一键生成 parse_line，回放样本日志预览每个变量（出现次数 + 前 10 命中行号）后保存生效。支持封装日志宏（LOG_TS/LOGI/LOGD/ESP_LOGI，宏注册表可扩展）、%x 十六进制值、级别/TAG 前缀自动跳过。
- **解析器发现的变量进图表列表**：保存解析器后新变量自动出现在"添加/编辑图表"可选变量列表（持久化，重启可用）。
- **解析器代码/设备源码区可折叠**：解析器配置对话框两个代码区可收起/展开。

### 变更

- **解析模式不再限制**：移除"内置/仅自定义/同时"单选——内置解析器始终运行，自定义代码保存后即生效（并集，同名变量自定义优先）。旧配置的 mode 字段忽略。
- **格式校验不限扫描行数**：校验时扫描整份日志/串口缓冲，"扫描行数"上限移除（保留启用开关与最低成功条数）。

### 修复

- **数据监视曲线加载性能**：日志查看器调数据监视后，大数据量加载从分钟级到秒级（replay 分批期间不再全量重画，O(n²)→O(n)；pyqtgraph 峰值降采样+视野裁剪；关闭全局抗锯齿）。实测 30 万行 3 曲线 0.85s。
- **replay 并发安全**：写入持数据锁与串口线程互斥；关窗/重置数据时旧 replay 链自动取消，不再双写。
- **图例曲线名光标**恢复箭头（此前误继承标题栏拖拽手型）。
- **解析器推导 skip_names**：多 print 语句混合源码不再错用最后一条的跳过列表。

## [1.2.0] — 2026-11-06

### 新增

- **原始数据显示模式**：主程序底栏新增「原始模式」checkbox，开启后串口收到的行原样追加到日志区，不解析 LOG_TS、不识别响应、不过滤。专为开机阶段固件 printf 打印的纯文本日志设计——此时 RTOS 还未启动 ringbuffer+DMA 异步传输，日志无 13 位 ms 时间戳和类型前缀，解析模式会丢失可读性。新增 `core/raw_renderer.py`（`RawBuffer` 有界缓冲 + `format_raw_line` 行尾归一化 + `decode_chunk` utf-8 兜底解码），配置 schema 新增 `raw_display_enabled`。落盘 log_writer 在两种模式下都正常工作，开机日志可追溯。
- **筛选面板三种匹配模式**：支持模糊/精确/正则切换。
- **端口下拉选择**：数据监视窗口与主程序的串口端口框改为下拉菜单（枚举串口 + CH343/CH340 默认选中 + 可手填），QComboBox 下拉箭头明显化。

### 修复

- **数据监视曲线加载性能（本版重点）**：日志查看器调用数据监视后，大数据量加载曲线从分钟级优化到秒级——replay 分批期间不再每次全量重画（O(n²)→O(n)），开启 pyqtgraph 峰值降采样+视野裁剪，关闭全局抗锯齿。实测 30 万行 3 曲线加载+渲染 0.85s。
- 日志查看器搜索跳转异步分批渲染，不再冻结 UI；筛选大文件不再卡死（signal 不再深拷贝整个 lines 列表）。
- 日志查看器设为只读并关闭未保存提示，防止误改原始日志。

## [Unreleased]

### 新增

- **原始数据显示模式**：主程序底栏新增「原始模式」checkbox，开启后串口收到的行原样追加到日志区，不解析 LOG_TS、不识别响应、不过滤。专为开机阶段固件 printf 打印的纯文本日志设计——此时 RTOS 还未启动 ringbuffer+DMA 异步传输，日志无 13 位 ms 时间戳和类型前缀，解析模式会丢失可读性。新增 `core/raw_renderer.py`（`RawBuffer` 有界缓冲 + `format_raw_line` 行尾归一化 + `decode_chunk` utf-8 兜底解码），配置 schema 新增 `raw_display_enabled`。落盘 log_writer 在两种模式下都正常工作，开机日志可追溯。

## [1.1.0] — 2026-08-18

### 变更

- **移除 tkinter 兼容路径**：v1.0.x 双轨 `SERIAL_DEBUG_TK=1` 回退在 v1.1.0 全量废弃，仅保留 Qt (PySide6) 入口。删除 tkinter 主程序 / 数据监视窗口 / AT 命令面板 / 日志查看器 / AutoCombobox 共 4 个文件 ~6700 行；`app.py` 从 1769 行收缩到 137 行纯入口路由；`infra/themes.py` 剥离 `apply_theme` / `apply_menu_theme` 等 tkinter-only 函数；移除 `SERIAL_DEBUG_TK` 环境变量与所有 `import tkinter` / `from tkinter` 引用。
- **解析器模块抽出**：原 tkinter `ui/monitor_window.py` 的 motor / BMS / IMU Panel 解析器（`_parse_tagged_line` + `DEFAULT_VARS` + `_extract_log_ts`）抽到 `core/panel_vars.py` (470 行) + `core/log_parser.py` (37 行)，无 GUI 依赖，Qt 路径与新测试共用。`qt_monitor_window.py` 改从新模块 import，调用面零改动。
- **pyproject.toml**：version `1.0.0` → `1.1.0`；keywords 删除 `tkinter`、新增 `PySide6`。
- **README / docs/README**：删除 `tkinter` 依赖提及，更新为 PySide6 / pyqtgraph / numpy / PyOpenGL。

### 测试与覆盖率

- 测试用例：519 → 603（+84，新增 `test_app.py` 入口路由 7 + `test_qt_app.py` 路由/timestamp/drain/append_log 55 + `test_panel_vars.py` 解析器 34；删除 tkinter 旧测试 12）
- 整体覆盖率：35% → 65%（达 65-70% 目标区间下界）
- 目标文件覆盖率：`core/panel_vars.py` 97% / `core/log_parser.py` 90% / `infra/themes.py` 100% / `app.py` 51% / `qt_app.py` 0%→38%
- 静态分析：ruff P0 (E9/F) 清零，P2 (B007/E741) 7 项沿用 v1.0.1 延后策略

## [1.0.0] — 2026-08-15

首个稳定版本发布。经过 33 个 commit 的商业化收尾（feature/at-command-window-theme 分支），核心串口调试 + 日志查看 + 数据监视 + AT 命令 + Qt 迁移全部落地，三平台打包脚本就绪。

### 新增

- **Qt 主程序 Stage 4.3-4.5**：底栏正则筛选 + LogWriter 独立线程落盘 + 日志查看器子进程入口 + 默认 Qt 入口
- **Qt 主程序 Stage 4.1 / 4.2**：串口连接 + 日志显示 + 发送骨架；AT 命令面板 QTableWidget + 行内编辑 + 批量执行
- **Qt 监视窗口 Stage 1-3**：多 plot 子图 + 配置持久化 + 变量列表侧栏 + 统计对话框 + CSV 导出
- **Qt 日志查看器 Phase 1-5**：多 Tab + 行号 + 50k 批渲染 + 滚动加载 + 文件内 / 全局搜索 + 筛选面板 DockWidget + 实时刷新 + 几何持久化 + popout 单图
- **Qt 试点曲线窗口 + LTTB 降采样**：10w 点 → 2000 点 12.9ms，50 个尖峰全保留；统计/hover 仍用全量数据
- **Qt 性能基准达标**：100w 点 × 3 条曲线渲染 55ms（PyOpenGL + numpy 向量化 + PlotDataItem 复用 setData）
- **数据监视布局持久化**：曲线布局 / 图例 checkbox / LOG_TS 推导
- **数据监视导入/导出曲线图配置 + 拖拽宽高**
- **AT 命令面板流式布局**：窄屏自动换行
- **install_source 源码模式安装**：用 uv 加速（比 venv + pip 快 10-100 倍）
- **verify + ship 命令**：Docker offscreen smoke test 验证通过才覆盖稳定版
- **fix_ch340_driver.sh / fix_ch343_driver.sh 一键修复**：build + install + udev + rebind
- **跨平台安装 + 依赖自动解决**：pip 兼容 PEP 668（Ubuntu 24.04+ externally-managed-environment）

### 变更

- **Development Status**：从 Beta（4）升级到 Production/Stable（5）
- **默认入口迁到 Qt**：tkinter 版保留为 `SERIAL_DEBUG_TK=1` 回退；监视窗口解析器（`_parse_tagged_line` + `DEFAULT_VARS`）继续复用不重写
- **AGENT.md / SOUL.md 角色定义重写**：删除冗余 USER.md

### 修复

- 日志查看器左侧空白列（行号区从未绘制）
- 图例颜色方框与曲线颜色对应
- AT 面板 splitter 拖动跳变 + 底栏按钮被压缩文字截断
- 实时串口 feed 不生成曲线（`_iter_panel_vars` 提取不到 ts 直接 return）
- AT 命令导出 JSON 漏最后一行（编辑器未 commit）
- 悬停 HTML 不生效 + 曲线只标 max/min
- 监视窗口图例消失 + 曲线缺失 + 悬停不显示

### 已知限制

- Windows / macOS 实测打包尚未在真实环境验证（仅 Linux 完成 Docker 内 PyInstaller build 实测），见 [packaging/README.md](packaging/README.md)
- 单元测试覆盖仍偏薄（仅 smoke 层骨架），下一步扩充解析器 / 串口封装 / CSV 导出测试
- 静态分析 ruff/mypy P1/P2 warning 待后续迭代修复

### 商业化方向

v1.0.0 起，仓库采用 **核心开源（MIT）+ 商业增强版闭源** 双轨策略，闭源部分位于 `commercial/` 目录（v1.0.0 仅占位骨架）。详见 [commercial/COMMERCIAL.md](commercial/COMMERCIAL.md)。

## Roadmap

- 信号线状态显示 (RTS/CTS/DCD/DTR/RI)
- 端口热插拔检测
- 大文件 mmap 流式加载
- 布尔组合搜索 (AND/OR/NOT)
- 双 Y 轴 / 阈值线 / 游标差值
- 会话录制到 SQLite + 回放
- 插件机制（用户脚本）
- TCP/HTTP API + MCP bridge
