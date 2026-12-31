# -*- coding: utf-8 -*-
"""tests/gtk_stub/cairo.py —— 无显示测试环境的最小 cairo 占位模块。

只保证 `import cairo` 成功（augus-island 在 Wayland 降级判定前会先完成顶层 import）；
测试不会真正调用绘制方法。若测试需要检查绘制逻辑，请显式 monkeypatch。
"""


class Context:
    pass


class Surface:
    pass
