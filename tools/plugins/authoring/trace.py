"""Text rendering of a prepared injection plan: per target, each mode and its layers in order."""

from backend_logic.plugins.package.contracts import AdmittedPackage

from .planning import Prepared


def _label(package: AdmittedPackage) -> str:
    manifest = package.manifest
    return f"{manifest.plugin_id} {manifest.version} [{manifest.namespace}]"


def render_trace(prepared: Prepared) -> list[str]:
    plan = prepared.plan
    lines = [f"plugin {_label(prepared.package)} at {prepared.package.root}"]
    lines.append("plan order (requirements first; wrappers compose inner to outer):")
    accepted = {package.manifest.plugin_id for package in plan.plugins}
    for index, package in enumerate(prepared.ordered, start=1):
        state = "" if package.manifest.plugin_id in accepted else "  (excluded by the planner)"
        lines.append(f"  {index}. {_label(package)}{state}")

    targets: dict[str, list[str]] = {}
    for add in plan.adds:
        targets.setdefault(add.target, []).append(f"    add: {add.plugin_id}")
    for override in plan.overrides:
        entries = targets.setdefault(override.target, [])
        modules = sorted({module for layer in override.layers for module in layer.modules})
        for module in modules:
            providers = [layer.plugin_id for layer in override.layers if module in layer.modules]
            shadowed = ", ".join(providers[:-1])
            suffix = f" (shadows {shadowed})" if shadowed else ""
            entries.append(f"    override {module}.py: {providers[-1]}{suffix}")
    for wrap in plan.wraps:
        entries = targets.setdefault(wrap.target, [])
        entries.append("    wrap run (inner to outer):")
        entries.extend(
            f"      {index}. {layer.plugin_id}  {layer.module_basename}  on_error={layer.on_error}"
            for index, layer in enumerate(wrap.layers, start=1)
        )
    lines.append("targets:" if targets else "targets: none")
    for target in sorted(targets):
        lines.append(f"  {target}")
        lines.extend(targets[target])

    problems = prepared.problems()
    lines.append("exclusions and conflicts:" if problems else "exclusions and conflicts: none")
    lines.extend(f"  {problem}" for problem in problems)
    return lines
