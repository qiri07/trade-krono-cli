"""step 启用集合解析与基于 depends_on 的拓扑排序。"""

from __future__ import annotations

from scripts.flow_steps import STEPS, Step


def all_step_names() -> list[str]:
    return [s.name for s in STEPS]


def resolve_enabled_steps(
    enable: list[str] | None = None,
    disable: list[str] | None = None,
    market: str = "all",
) -> list[Step]:
    """根据 --enable/--disable/--market 计算最终要执行的 step 列表（拓扑序）。

    规则：
      · 默认纳入 `enabled_by_default=True` 的 step
      · `--enable X` 强制纳入 X（即使默认禁用）
      · `--disable X` 强制排除 X（优先于 --enable）
      · `--market a/hk/all`：保留 market in {"all", <目标市场>} 的 step
    """
    enable_set = set(enable or [])
    disable_set = set(disable or [])

    step_names = {s.name for s in STEPS}
    selected: dict[str, Step] = {}
    for s in STEPS:
        if s.name in disable_set:
            continue
        if market != "all" and s.market not in ("all", market):
            continue
        if s.enabled_by_default or s.name in enable_set:
            selected[s.name] = s

    order: list[Step] = []
    placed: set[str] = set()
    remaining = dict(selected)
    while remaining:
        progressed = False
        for name in list(remaining.keys()):
            deps = remaining[name].depends_on
            if all(d in placed or d not in step_names for d in deps):
                order.append(remaining[name])
                placed.add(name)
                del remaining[name]
                progressed = True
                break
        if not progressed:
            order.extend(remaining.values())
            break
    return order


def _topo_layers(steps: list[Step]) -> list[list[Step]]:
    """基于 depends_on 进行拓扑分层；同层步骤可并行，层间串行。"""
    step_map = {s.name: s for s in steps}
    in_degree = {s.name: 0 for s in steps}
    dependents: dict[str, list[str]] = {s.name: [] for s in steps}
    for s in steps:
        for d in s.depends_on:
            if d in step_map:
                in_degree[s.name] += 1
                dependents[d].append(s.name)

    layers: list[list[Step]] = []
    current = [name for name, deg in in_degree.items() if deg == 0]
    while current:
        layers.append([step_map[name] for name in current])
        next_current: list[str] = []
        for name in current:
            for dep_name in dependents[name]:
                in_degree[dep_name] -= 1
                if in_degree[dep_name] == 0:
                    next_current.append(dep_name)
        current = next_current

    placed = {s.name for layer in layers for s in layer}
    remaining = [s for s in steps if s.name not in placed]
    if remaining:
        layers.append(remaining)

    return layers
