"""combined_stock_markdown ASCII 雷达图渲染。"""

from __future__ import annotations


def _draw_line(
    grid: list[list[str]],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    ch: str = "*",
) -> None:
    """在字符网格上画一条直线（Bresenham），用于雷达图多边形边。"""
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
            if grid[y][x] in (" ", "·"):
                grid[y][x] = ch
        if x == x1 and y == y1:
            break
        err2 = 2 * err
        if err2 > -dy:
            err += -dy
            x += sx
        if err2 < dx:
            err += dx
            y += sy


def render_cluster_radar(
    scores: dict[str, float],
    size: int = 13,
) -> list[str]:
    """渲染 4 轴 ASCII 雷达图（上=价值/质量，右=趋势动量，下=结构形态，左=资金筹码）。

    Args:
        scores: 因子簇 -> 0-1 得分。
        size: 画布边长（奇数，默认 13）。

    Returns:
        逐行字符串列表，可直接写入 Markdown 代码块。
    """
    size = max(7, size | 1)  # 保证奇数，便于定位中心
    center = size // 2
    radius = center
    grid = [[" " for _ in range(size)] for _ in range(size)]

    # 四条轴线（上/右/下/左）
    for i in range(1, radius + 1):
        grid[center - i][center] = "·"
        grid[center + i][center] = "·"
        grid[center][center - i] = "·"
        grid[center][center + i] = "·"
    grid[center][center] = "+"

    axes = [
        ("value_quality", -1, 0),  # 上
        ("trend_momentum", 0, 1),  # 右
        ("structure", 1, 0),  # 下
        ("capital_flow", 0, -1),  # 左
    ]
    points: list[tuple[int, int]] = []
    for key, dy, dx in axes:
        score = max(0.0, min(1.0, scores.get(key, 0.0)))
        dist = max(1, int(round(score * radius)))
        points.append((center + dx * dist, center + dy * dist))

    # 连接 4 个顶点，形成蛛网多边形
    for idx in range(len(points)):
        x0, y0 = points[idx]
        x1, y1 = points[(idx + 1) % len(points)]
        _draw_line(grid, x0, y0, x1, y1)

    for x, y in points:
        grid[y][x] = "●"

    return ["".join(row).rstrip() for row in grid]
