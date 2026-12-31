Augus OS 27 January — Augus Shift 插件规范（V1.0.0，GPL-2.0-or-later）
======================================================================

一、插件目录（按优先级从高到低，同 id 高优先级覆盖低优先级，低优先级记录为 shadowed）
----------------------------------------------------------------------
1. 用户插件：~/.config/augusos/shift/plugins/<id>/
   环境变量 AUGUS_SHIFT_USER_PLUGINS 可覆盖该路径。
2. 追加插件：AUGUS_SHIFT_PLUGINS 环境变量给出的路径列表，os.pathsep（: 或 ;）分隔，
   列表内从左到右优先级递减。
3. 系统插件：/etc/augusos/shift/plugins/<id>/
   环境变量 AUGUS_SHIFT_SYSTEM_PLUGINS 可覆盖该路径。

每个插件独占一个子目录，目录名即插件 id。

二、id 规则
----------------------------------------------------------------------
^[a-z0-9][a-z0-9_-]{1,31}$：小写字母/数字开头，仅含小写字母、数字、下划线、短横线，
长度 2~32 字符。非法 id 的目录会被跳过并在错误清单中记录。

三、manifest.json 字段
----------------------------------------------------------------------
必填：
  name       字符串，插件显示名。
  version    字符串，版本号（示例插件使用 1.0.0）。
  entry      字符串，相对插件目录的 .py 入口文件；禁止绝对路径、禁止路径穿越（..），
             文件必须真实存在于插件目录内。
  function   字符串，入口函数名，合法 Python 标识符（字母/下划线开头）。

可选：
  description        字符串，一句话说明，供 decide/CLI/GUI 展示。
  author             字符串，作者。
  license            字符串，必须是允许的开源许可证之一：
                     GPL-2.0-or-later、GPL-3.0-or-later、LGPL-2.1-or-later、
                     LGPL-3.0-or-later、MIT、Apache-2.0、BSD-2-Clause、
                     BSD-3-Clause、ISC、MPL-2.0、Python-2.0。
  min_augus_version  字符串，要求的最低 Augus OS 版本（当前仅记录，不阻断加载）。
  features           对象，负载画像，供 decide 决策：
                       workload       字符串，负载类别标签。
                       kind           字符串，负载简述。
                       gpu_capable    布尔值，是否声明支持 GPU 后端（纯 CPU 必须写 false）。
                       parallel_ratio 数字，并行度估计（0~1）。
                       branchiness    字符串，分支发散程度（none/low/medium/high）。
                       arithmetic_intensity 字符串，算术强度。
                       memory_estimate 字符串，内存占用估计。
  sizes              对象，各档位尺寸表：档位名（small/medium/large 等）→ 正数。
                     未指定 size 时取 medium，其次 default/small/large。

四、入口函数契约
----------------------------------------------------------------------
签名：def run(size: int, backend: str) -> dict
  · size    由调用方按 sizes 表解析出的正整数。
  · backend "cpu" / "gpu"；插件未声明 gpu_capable 时永远收到 cpu。
  · 返回值必须是 dict，引擎据此记录 detail；返回非 dict 会被判定为错误。
  · 函数必须真实计算，禁止伪造校验和/结果；内部抛出的异常会被引擎如实捕获并记录，
    不会伪装成成功。
  · 插件只允许使用 Python 标准库；入口文件通过 importlib 按路径隔离加载，
    模块名互不干扰；不得 import 插件目录之外的相对文件。

五、安全边界
----------------------------------------------------------------------
  · entry 路径经规范化后必须仍位于插件目录内，越界（含符号链接、..）直接拒绝。
  · 清单 JSON 解析失败、缺字段、类型错误、非法许可证、非法函数名均跳过该插件，
    错误进入 discover_plugins()["errors"]，不影响其他插件与内置负载。
  · 加载期/执行期异常向上抛出为 ValueError/RuntimeError，由 CLI/GUI 展示中文信息。
  · 内置负载（hash / matmul / textindex）行为保持不变；插件记录在 state 中只增
    字段：source="plugin"、plugin、plugin_name、plugin_version。

六、示例插件（随 ISO 安装于本目录）
----------------------------------------------------------------------
  hash-throughput  SHA-256 吞吐压测：纯 CPU，返回真实 sha256 摘要、迭代次数、字节数。
  prime-count      埃氏筛素数计数：纯 CPU，返回 [2, size] 内素数个数，结果确定性。

七、CLI 用法
----------------------------------------------------------------------
  augus-shift plugin list [--json]
  augus-shift plugin info <id> [--json]
  augus-shift plugin run <id> [--size S] [--backend cpu|auto|gpu] [--json]
  augus-shift plugin dirs [--json]
  augus-shift plugin doctor [--json]
既有 status / analyze / run / bench / list / gui 命令与内置负载用法保持不变。
