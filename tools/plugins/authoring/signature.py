"""Read a core `run` signature from source and render a typed `wrap.py` for it.

The wrapper must have the exact type of the core run (plugins2.md section 3), so the
signature is read from the core file itself: parameter names, kinds, annotations and
defaults, async-ness and the `contextlib` context-manager decorators. Annotation and default
names are imported exactly as the core `run.py` imports them; the wrapper module lives in
the same package (`P.run__wrap__<namespace>`), so relative imports resolve identically.
"""

import ast
import builtins
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

type RunStyle = Literal["sync", "async", "contextmanager", "asynccontextmanager"]
type ParameterKind = Literal[
    "positional_only", "positional_or_keyword", "var_positional", "keyword_only", "var_keyword"
]


class SignatureError(ValueError):
    """The core run cannot be wrapped by a generated module; the message says why."""


@dataclass(frozen=True)
class FromImport:
    level: int
    module: str | None
    name: str
    asname: str | None

    @property
    def bound(self) -> str:
        return self.asname or self.name


@dataclass(frozen=True)
class ModuleImport:
    module: str
    asname: str | None

    @property
    def bound(self) -> str:
        return self.asname or self.module.split(".")[0]


type ImportBinding = FromImport | ModuleImport


@dataclass(frozen=True)
class Parameter:
    name: str
    kind: ParameterKind
    annotation: str
    default: str | None


@dataclass(frozen=True)
class CoreRun:
    """`returns` is the source return annotation; `yields` the managed value of a CM run."""

    target: str
    style: RunStyle
    parameters: tuple[Parameter, ...]
    returns: str
    yields: str | None
    imports: tuple[ImportBinding, ...]


_ITERATORS = ("Iterator", "Generator", "AsyncIterator", "AsyncGenerator")
_CONTEXT_MANAGERS: dict[str, RunStyle] = {
    "contextmanager": "contextmanager",
    "asynccontextmanager": "asynccontextmanager",
}


def _bindings(module: ast.Module) -> dict[str, ImportBinding]:
    """Names bound by top-level imports; a later import of the same name wins, as in Python."""
    bound: dict[str, ImportBinding] = {}
    for node in module.body:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                binding: ImportBinding = FromImport(
                    node.level, node.module, alias.name, alias.asname
                )
                bound[binding.bound] = binding
        elif isinstance(node, ast.Import):
            for alias in node.names:
                binding = ModuleImport(alias.name, alias.asname)
                bound[binding.bound] = binding
    return bound


def _locally_defined(module: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
    return names


def _style(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    bindings: dict[str, ImportBinding],
    where: str,
) -> RunStyle:
    is_async = isinstance(node, ast.AsyncFunctionDef)
    if not node.decorator_list:
        return "async" if is_async else "sync"
    if len(node.decorator_list) > 1:
        raise SignatureError(f"{where}: run has several decorators; write wrap.py by hand")
    decorator = node.decorator_list[0]
    style: RunStyle | None = None
    if isinstance(decorator, ast.Name):
        binding = bindings.get(decorator.id)
        if (
            isinstance(binding, FromImport)
            and binding.level == 0
            and binding.module == "contextlib"
        ):
            style = _CONTEXT_MANAGERS.get(binding.name)
    elif isinstance(decorator, ast.Attribute) and isinstance(decorator.value, ast.Name):
        binding = bindings.get(decorator.value.id)
        if isinstance(binding, ModuleImport) and binding.module == "contextlib":
            style = _CONTEXT_MANAGERS.get(decorator.attr)
    if style is None:
        raise SignatureError(
            f"{where}: run is decorated with {ast.unparse(decorator)}; only contextlib's "
            "contextmanager/asynccontextmanager are derived, write wrap.py by hand"
        )
    if (style == "asynccontextmanager") != is_async:
        raise SignatureError(f"{where}: {style} decorates a function of the wrong kind")
    return style


def _yielded(returns: ast.expr, where: str) -> ast.expr:
    """The managed value type: first argument of the (Async)Iterator/Generator annotation."""
    if isinstance(returns, ast.Subscript):
        base = returns.value
        name = base.id if isinstance(base, ast.Name) else None
        if isinstance(base, ast.Attribute):
            name = base.attr
        if name in _ITERATORS:
            arguments = returns.slice
            return arguments.elts[0] if isinstance(arguments, ast.Tuple) else arguments
    raise SignatureError(
        f"{where}: a context-manager run must be annotated as (Async)Iterator[T] or "
        f"(Async)Generator[T, ...], not {ast.unparse(returns)}"
    )


def _names(nodes: list[ast.expr]) -> list[str]:
    names: list[str] = []
    for node in nodes:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id not in names:
                names.append(sub.id)
    return names


def read_core_run(core_root: Path, target: str) -> CoreRun:
    """Parse `<core_root>/<target as path>/run.py` and describe its top-level `run`."""
    relative = Path(*target.split(".")) / "run.py"
    where = str(relative)
    path = core_root / relative
    if not path.is_file():
        raise SignatureError(f"{target}: the core has no {relative} to wrap")
    module = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    runs = [
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "run"
    ]
    if not runs:
        raise SignatureError(f"{where}: no top-level run is defined")
    node = runs[-1]
    if node.type_params:
        raise SignatureError(f"{where}: run is generic; write wrap.py by hand")
    bindings = _bindings(module)
    style = _style(node, bindings, where)

    arguments = node.args
    positional = [*arguments.posonlyargs, *arguments.args]
    # `defaults` belong to the last positional parameters; `kw_defaults` align with kwonly.
    padded: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults))
    positional_defaults = [*padded, *arguments.defaults]
    described: list[tuple[ast.arg, ParameterKind, ast.expr | None]] = []
    for index, argument in enumerate(positional):
        kind: ParameterKind = (
            "positional_only" if index < len(arguments.posonlyargs) else "positional_or_keyword"
        )
        described.append((argument, kind, positional_defaults[index]))
    if arguments.vararg is not None:
        described.append((arguments.vararg, "var_positional", None))
    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        described.append((argument, "keyword_only", default))
    if arguments.kwarg is not None:
        described.append((arguments.kwarg, "var_keyword", None))

    referenced: list[ast.expr] = []
    parameters: list[Parameter] = []
    for argument, kind, default in described:
        if argument.annotation is None:
            raise SignatureError(f"{where}: parameter {argument.arg} has no annotation")
        referenced.append(argument.annotation)
        if default is not None:
            referenced.append(default)
        parameters.append(
            Parameter(
                name=argument.arg,
                kind=kind,
                annotation=ast.unparse(argument.annotation),
                default=None if default is None else ast.unparse(default),
            )
        )
    if node.returns is None:
        raise SignatureError(f"{where}: run has no return annotation")
    referenced.append(node.returns)
    yields = None
    if style in ("contextmanager", "asynccontextmanager"):
        yields = ast.unparse(_yielded(node.returns, where))

    local = _locally_defined(module)
    needed: list[ImportBinding] = []
    for name in _names(referenced):
        binding = bindings.get(name)
        if binding is not None:
            if binding not in needed:
                needed.append(binding)
        elif name in local:
            # At runtime the wrapper loads after `P.run`; in the workspace `P.run` is the
            # generated composition. No import of a run.py-local name works in both.
            raise SignatureError(
                f"{where}: the signature uses {name}, defined in run.py itself; a wrapper "
                "module cannot import it in both projections, write wrap.py by hand"
            )
        elif not hasattr(builtins, name):
            raise SignatureError(f"{where}: {name} is not imported at the top of run.py")
    order = list(bindings.values())
    needed.sort(key=order.index)
    return CoreRun(
        target=target,
        style=style,
        parameters=tuple(parameters),
        returns=ast.unparse(node.returns),
        yields=yields,
        imports=tuple(needed),
    )


def _signature(parameters: tuple[Parameter, ...], *, stub_defaults: bool) -> list[str]:
    """Parameter source in order, with `/` and a bare `*` where the kinds require them."""
    rendered: list[str] = []
    previous: ParameterKind | None = None
    for item in parameters:
        if previous == "positional_only" and item.kind != "positional_only":
            rendered.append("/")
        if item.kind == "keyword_only" and previous not in ("keyword_only", "var_positional"):
            rendered.append("*")
        prefix = {"var_positional": "*", "var_keyword": "**"}.get(item.kind, "")
        text = f"{prefix}{item.name}: {item.annotation}"
        if item.default is not None:
            text += " = ..." if stub_defaults else f" = {item.default}"
        rendered.append(text)
        previous = item.kind
    if previous == "positional_only":
        rendered.append("/")
    return rendered


def _forwarded(parameters: tuple[Parameter, ...]) -> str:
    arguments: list[str] = []
    for item in parameters:
        match item.kind:
            case "positional_only" | "positional_or_keyword":
                arguments.append(item.name)
            case "var_positional":
                arguments.append(f"*{item.name}")
            case "keyword_only":
                arguments.append(f"{item.name}={item.name}")
            case "var_keyword":
                arguments.append(f"**{item.name}")
    return ", ".join(arguments)


def _import_lines(imports: list[ImportBinding]) -> list[str]:
    """One statement per module, in first-use order; ruff sorts them afterwards."""
    statements: list[ModuleImport | tuple[int, str | None]] = []
    grouped: dict[tuple[int, str | None], list[FromImport]] = {}
    for binding in imports:
        if isinstance(binding, ModuleImport):
            statements.append(binding)
            continue
        key = (binding.level, binding.module)
        if key not in grouped:
            grouped[key] = []
            statements.append(key)
        grouped[key].append(binding)
    lines: list[str] = []
    for statement in statements:
        if isinstance(statement, ModuleImport):
            alias = f" as {statement.asname}" if statement.asname else ""
            lines.append(f"import {statement.module}{alias}")
            continue
        level, module = statement
        names = ", ".join(
            item.name if item.asname is None else f"{item.name} as {item.asname}"
            for item in grouped[statement]
        )
        lines.append(f"from {'.' * level}{module or ''} import {names}")
    return lines


# Names the generated module defines itself; its imports are merged and checked separately.
_RESERVED = frozenset({"original_run", "wrap", "Run"})


def render_wrap(core: CoreRun, *, plugin_id: str) -> str:
    """A `wrap.py` whose `wrap(original_run: Run) -> Run` forwards every argument unchanged."""
    names = {item.name for item in core.parameters} | {item.bound for item in core.imports}
    clashes = sorted(_RESERVED & names)
    if clashes:
        raise SignatureError(f"{core.target}.run: the names {clashes} clash with wrap.py's own")
    # A contextlib-decorated run's exact type returns contextlib's private manager class
    # (typeshed). The projection assigns the composition to the name the core `run` already
    # has, so the broader Abstract(Async)ContextManager would not type-check there.
    manager = {
        "contextmanager": "_GeneratorContextManager",
        "asynccontextmanager": "_AsyncGeneratorContextManager",
    }.get(core.style)
    own: list[ImportBinding] = [FromImport(0, "typing", "Protocol", None)]
    if manager is not None:
        own += [
            FromImport(0, "contextlib", manager, None),
            FromImport(0, "contextlib", core.style, None),
        ]
    imports = list(core.imports)
    for binding in own:
        existing = next((item for item in imports if item.bound == binding.bound), None)
        if existing is None:
            imports.append(binding)
        elif existing != binding:
            raise SignatureError(
                f"{core.target}.run: its signature imports {binding.bound} from elsewhere; "
                "write wrap.py by hand"
            )

    parameters = core.parameters
    stub = ", ".join(["self", *_signature(parameters, stub_defaults=True)])
    full = ", ".join(_signature(parameters, stub_defaults=False))
    forwarded = _forwarded(parameters)
    protocol_returns = core.returns if manager is None else f"{manager}[{core.yields}]"
    protocol_def = "async def" if core.style == "async" else "def"
    inner_def = "async def" if core.style in ("async", "asynccontextmanager") else "def"

    value = "value"
    while value in {item.name for item in parameters}:
        value += "_"
    body: list[str] = []
    if manager is not None:
        body.append(f"    @{core.style}")
    body.append(f"    {inner_def} run({full}) -> {core.returns}:")
    if manager is not None:
        enter = "async with" if core.style == "asynccontextmanager" else "with"
        body += [
            f"        {enter} original_run({forwarded}) as {value}:",
            f"            yield {value}",
        ]
    else:
        call = f"original_run({forwarded})"
        if core.style == "async":
            call = f"await {call}"
        # A None-returning call used as a value is a mypy error (func-returns-value).
        body.append(f"        {call}" if core.returns == "None" else f"        return {call}")

    lines = [
        f'"""{plugin_id}: wraps `{core.target}.run`.',
        "",
        "`Run` is the exact type of the core run (parameters, kinds and async-ness), derived",
        "from the core source by `tools/plugins/cli.py scaffold`; `tools/plugins/cli.py check`",
        "type-checks this wrapper against the real core run in a compiled workspace. What this",
        "seam receives and may change: docs/design/plugin-seams.md.",
        '"""',
        "",
        *_import_lines(imports),
        "",
        "",
        "class Run(Protocol):",
        f"    {protocol_def} __call__({stub}) -> {protocol_returns}: ...",
        "",
        "",
        "def wrap(original_run: Run) -> Run:",
        *body,
        "",
        "    return run",
        "",
    ]
    return "\n".join(lines)
