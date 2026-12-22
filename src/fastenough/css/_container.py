"""Container queries: ``@container`` condition parsing and evaluation (CSS Conditional 5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import _calc, _registered, media, parser, properties, tokenizer, values

REQ_W = 1
REQ_H = 2
REQ_I = 4
REQ_B = 8

_CONTAINER_NAME_EXCLUDED = properties.CSS_WIDE_KEYWORDS | {
    "default",
    "none",
    "and",
    "not",
    "or",
}

_STRAY_CLOSERS = (
    tokenizer.CloseParenToken,
    tokenizer.CloseSquareToken,
    tokenizer.CloseCurlyToken,
    tokenizer.BadStringToken,
    tokenizer.BadURLToken,
)

_RANGE_OPERATORS = frozenset({"<", "<=", "=", ">", ">="})


def _is_declaration_value(tokens, *, reject_comparison: bool = False) -> bool:
    """Whether ``tokens`` is a valid ``<declaration-value>`` (iteratively)."""
    stack = [(tokens, True)]
    while stack:
        current, top_level = stack.pop()
        for item in current:
            if isinstance(item, _STRAY_CLOSERS):
                return False
            if isinstance(item, tokenizer.DelimToken):
                if item.value == "!":
                    return False
                if reject_comparison and top_level and item.value in ("<", ">", "="):
                    return False
            elif (
                top_level
                and reject_comparison
                and isinstance(item, tokenizer.ColonToken)
            ):
                # Reject colons at top level inside range operands so ``a: b < c`` is invalid.
                pass
            elif isinstance(item, parser.SimpleBlock):
                stack.append((item.content, False))
            elif isinstance(item, parser.Function):
                stack.append((item.arguments, False))
    return True


def _format_length_math(item: parser.Function) -> str | None:
    """Simplify and serialize a math function inside a valid size feature."""
    from . import serialize

    parsed = _calc.parse(item, _calc.LENGTH)
    if parsed is None:
        return None
    if isinstance(parsed, values.Calc):
        return serialize.serialize_math_function(parsed)
    return None


@dataclass(slots=True)
class _SizeEvalContext:
    width: float
    height: float
    vertical: bool
    compute_ctx: properties.ComputeContext


def _resolve_container_length(length: Any, eval_ctx: _SizeEvalContext) -> float:
    if isinstance(length, values.Calc):
        return _calc.compute(
            length, properties._length_resolver(eval_ctx.compute_ctx), None
        )
    return properties.length_to_pixels(length, eval_ctx.compute_ctx)


_SIZE_FEATURES = {
    "width": media._FeatureDef(
        "range",
        media._parse_length_value,
        lambda c: c.width,
        media._numeric_boolean,
        _resolve_container_length,
    ),
    "height": media._FeatureDef(
        "range",
        media._parse_length_value,
        lambda c: c.height,
        media._numeric_boolean,
        _resolve_container_length,
    ),
    "inline-size": media._FeatureDef(
        "range",
        media._parse_length_value,
        lambda c: c.height if c.vertical else c.width,
        media._numeric_boolean,
        _resolve_container_length,
    ),
    "block-size": media._FeatureDef(
        "range",
        media._parse_length_value,
        lambda c: c.width if c.vertical else c.height,
        media._numeric_boolean,
        _resolve_container_length,
    ),
    "aspect-ratio": media._FeatureDef(
        "range",
        media._parse_ratio_value,
        media._ratio_current,
        media._numeric_boolean,
    ),
    "orientation": media._FeatureDef(
        "discrete",
        media._parse_keyword_value(("portrait", "landscape")),
        media._orientation_current,
        media._keyword_boolean,
    ),
}

_DISCRETE_SIZE_FEATURES = frozenset({"orientation"})


class _SizeFeature(media._Feature):
    """A container size feature inside parentheses."""

    __slots__ = ()
    _features = _SIZE_FEATURES
    _operators = ()


class _ScrollStateTerm:
    """``scroll-state(...)`` query term; kept and always unknown."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"_ScrollStateTerm({self.text!r})"

    def evaluate(self, _ctx: Any) -> None:
        return None


class _StyleUnsupported:
    """Non-custom property in ``style()``; unsupported feature (unknown)."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"_StyleUnsupported({self.text!r})"

    def evaluate(self, _ctx: Any) -> None:
        return None


@dataclass(slots=True)
class _StyleEvalContext:
    container: Any
    c_style: Any
    parent_style: Any
    compute_ctx: properties.ComputeContext
    resolver: Any

    def custom_text(self, element: Any, style: Any, name: str) -> str:
        return self.resolver._container_custom_text(element, style, name)

    def initial_text(self, name: str, tokens) -> str:
        return self.resolver._container_custom_text(None, None, name, tokens)


def _custom_tokens_text(tokens) -> str:
    from . import serialize

    return serialize.component_values_text(tokens, trim=True)


def _has_var_or_env(tokens) -> bool:
    """Whether ``tokens`` contains any ``var()`` or ``env()`` function."""
    stack = [tokens]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                if media._lower(item.name) in ("var", "env"):
                    return True
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return False


def _lookup_custom(c_style, name: str):
    if name not in c_style:
        return None
    val = c_style[name]
    sizes = getattr(c_style, "_custom_sizes", None)
    size = sizes.get(name) if sizes is not None else None
    if size is None:
        size = properties.component_size(val)
    return val, size


class _StyleBoolean:
    """``style(--custom)``."""

    __slots__ = ("name", "text")

    def __init__(self, name: str, text: str) -> None:
        self.name = name
        self.text = text

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"_StyleBoolean({self.text!r})"

    def evaluate(self, ctx: _StyleEvalContext) -> bool:
        prop_rule = ctx.resolver.registered_property(self.name)
        if prop_rule is None or prop_rule.initial_value is None:
            return self.name in ctx.c_style
        initial = ctx.resolver._registry.initials[self.name]
        if self.name not in ctx.c_style:
            return False
        return ctx.custom_text(
            ctx.container, ctx.c_style, self.name
        ) != ctx.initial_text(self.name, initial)


class _StylePlain:
    """``style(--custom: value)``."""

    __slots__ = ("_has_var", "_static_text", "name", "text", "value_tokens")

    def __init__(self, name: str, value_tokens: tuple, text: str) -> None:
        self.name = name
        self.value_tokens = value_tokens
        self.text = text
        self._has_var: bool | None = None
        self._static_text: str | None = None

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"_StylePlain({self.text!r})"

    def evaluate(self, ctx: _StyleEvalContext) -> bool:
        c_style = ctx.c_style
        prop_rule = ctx.resolver.registered_property(self.name)
        is_typed = (
            prop_rule is not None and prop_rule._definition != _registered.UNIVERSAL
        )

        # Check CSS-wide keywords when the raw value is a single identifier.
        if len(self.value_tokens) == 1 and isinstance(
            self.value_tokens[0], tokenizer.IdentToken
        ):
            kw = media._lower(self.value_tokens[0].value)
            if kw in ("revert", "revert-layer"):
                return False
            if kw in ("initial", "inherit", "unset"):
                if kw == "unset":
                    kw = (
                        "inherit"
                        if (prop_rule is None or prop_rule.inherits)
                        else "initial"
                    )
                if kw == "initial":
                    if prop_rule is None or prop_rule.initial_value is None:
                        return self.name not in c_style
                    target = ctx.resolver._registry.initials[self.name]
                    if self.name not in c_style:
                        return False
                    return ctx.custom_text(
                        ctx.container, c_style, self.name
                    ) == ctx.initial_text(self.name, target)
                # inherit
                if ctx.parent_style is None:
                    if prop_rule is None or prop_rule.initial_value is None:
                        return self.name not in c_style
                    target = ctx.resolver._registry.initials[self.name]
                    if self.name not in c_style:
                        return False
                    return ctx.custom_text(
                        ctx.container, c_style, self.name
                    ) == ctx.initial_text(self.name, target)
                p_present = self.name in ctx.parent_style
                c_present = self.name in c_style
                if not p_present and not c_present:
                    return True
                if p_present != c_present:
                    return False
                return ctx.custom_text(
                    ctx.container, c_style, self.name
                ) == ctx.custom_text(
                    ctx.container.parent_element, ctx.parent_style, self.name
                )

        if self._has_var is None:
            self._has_var = _has_var_or_env(self.value_tokens)

        if not self._has_var:
            if not is_typed:
                if self.name not in c_style:
                    return False
                if self._static_text is None:
                    self._static_text = _custom_tokens_text(self.value_tokens)
                return self._static_text == ctx.custom_text(
                    ctx.container, c_style, self.name
                )
            resolved_tokens = self.value_tokens
        else:
            # Substitute var()/env() against the container.
            if not properties._valid_var_syntax(self.value_tokens):
                return False
            substituted = properties.substitute_vars(
                self.value_tokens, lambda k: _lookup_custom(c_style, k)
            )
            if substituted is None:
                # Guaranteed-invalid query value: matches absent unregistered only.
                if prop_rule is None or prop_rule.initial_value is None:
                    return self.name not in c_style
                return False
            resolved_tokens = tuple(properties._strip(list(substituted[0])))

            if not is_typed:
                if self.name not in c_style:
                    return False
                return _custom_tokens_text(resolved_tokens) == ctx.custom_text(
                    ctx.container, c_style, self.name
                )

        matched = _registered.match(prop_rule._definition, resolved_tokens)
        if matched is None:
            return False
        computed_query = _registered.compute(matched, ctx.compute_ctx)
        if self.name not in c_style:
            return False
        return _custom_tokens_text(computed_query) == ctx.custom_text(
            ctx.container, c_style, self.name
        )


def _parse_style_range_scalar(
    tokens, compute_ctx: properties.ComputeContext
) -> tuple[str, float] | None:
    """Parse one resolved ``<style-range-value>`` into ``(kind, float)``."""
    items = [t for t in tokens if getattr(t, "type", None) != "whitespace"]
    if len(items) != 1:
        return None
    item = items[0]
    resolver = properties._length_resolver(compute_ctx)

    num_val = values.parse_number([item])
    if num_val is not None:
        if isinstance(num_val, values.Calc):
            num_val = _calc.compute(num_val, resolver, None)
        return "number", float(num_val)

    pct_val = _registered._match_percentage(item)
    if pct_val is not None:
        if isinstance(pct_val, values.Calc):
            pct_val = _calc.compute(pct_val, resolver, None)
        return "percentage", float(
            pct_val.value if isinstance(pct_val, values.Percentage) else pct_val
        )

    len_val = values.parse_length([item])
    if len_val is not None:
        if isinstance(len_val, values.Calc):
            px = _calc.compute(len_val, resolver, None)
        else:
            px = properties.length_to_pixels(len_val, compute_ctx)
        return "length", float(px)

    ang_val = _registered._match_angle(item)
    if ang_val is not None:
        if isinstance(ang_val, values.Calc):
            deg = _calc.compute(ang_val, resolver, None)
        else:
            deg = values.angle_to_degrees(ang_val)
        return "angle", float(deg)

    time_val = values.parse_time([item])
    if time_val is not None:
        if isinstance(time_val, values.Calc):
            sec = _calc.compute(time_val, resolver, None)
        else:
            sec = values.time_to_seconds(time_val)
        return "time", float(sec)

    return None


class _StyleRange:
    """``style(--x > 3)`` or ``style(3 < --x < 10)``."""

    __slots__ = ("operands", "operators", "text")

    def __init__(self, operands: tuple, operators: tuple[str, ...], text: str) -> None:
        # Each operand is either str (custom property name) or tuple of tokens.
        self.operands = operands
        self.operators = operators
        self.text = text

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"_StyleRange({self.text!r})"

    def evaluate(self, ctx: _StyleEvalContext) -> bool:
        c_style = ctx.c_style
        parsed: list[tuple[str, float]] = []
        for operand in self.operands:
            if isinstance(operand, str):
                if operand not in c_style:
                    return False
                tokens = c_style[operand]
            else:
                if not properties._valid_var_syntax(operand):
                    return False
                substituted = properties.substitute_vars(
                    operand, lambda k: _lookup_custom(c_style, k)
                )
                if substituted is None:
                    return False
                tokens = substituted[0]
            scalar = _parse_style_range_scalar(tokens, ctx.compute_ctx)
            if scalar is None:
                return False
            parsed.append(scalar)

        kinds = {k for k, _ in parsed}
        if len(kinds) > 1:
            if kinds != {"number", "length"}:
                return False
            if any(k == "number" and v != 0.0 for k, v in parsed):
                return False

        for idx, op in enumerate(self.operators):
            left = parsed[idx][1]
            right = parsed[idx + 1][1]
            if not media._compare(left, op, right):
                return False
        return True


class _StyleWrapper:
    """``style( <style-query> )`` wrapper inside a container query."""

    __slots__ = ("query",)

    def __init__(self, query: Any) -> None:
        self.query = query

    def __str__(self) -> str:
        return f"style({self.query})"

    def __repr__(self) -> str:
        return f"_StyleWrapper({self.query!r})"

    def evaluate(self, ctx: _StyleEvalContext) -> bool | None:
        return self.query.evaluate(ctx)


def _parse_style_feature(raw) -> Any:
    """Parse ``<style-feature>`` from component values, or ``None``."""
    stripped = properties._strip(list(raw))
    if not stripped:
        return None
    items = media._split_operators(stripped)
    if not items:
        return None

    # <style-feature-boolean>: single ident
    if len(items) == 1 and isinstance(items[0], tokenizer.IdentToken):
        name = items[0].value
        if name.startswith("--"):
            return _StyleBoolean(name, name)
        return _StyleUnsupported(media._lower(name))

    # <style-feature-plain>: <ident> : <declaration-value>?
    if (
        len(items) >= 2
        and isinstance(items[0], tokenizer.IdentToken)
        and isinstance(items[1], tokenizer.ColonToken)
    ):
        name = items[0].value
        # Find the first ColonToken in stripped so internal whitespace is kept.
        colon_pos = next(
            i for i, t in enumerate(stripped) if isinstance(t, tokenizer.ColonToken)
        )
        raw_val = properties._strip(stripped[colon_pos + 1 :])
        if not _is_declaration_value(raw_val, reject_comparison=True):
            return None
        prop_text = name if name.startswith("--") else media._token_text(items[0])
        if raw_val:
            val_text = media._serialize_feature_items(raw_val)
            text = f"{prop_text}: {val_text}"
        else:
            text = f"{prop_text}: "
        if not name.startswith("--"):
            return _StyleUnsupported(text)
        return _StylePlain(name, tuple(raw_val), text)

    # <style-range>
    op_positions = [
        i
        for i, item in enumerate(items)
        if isinstance(item, str) and item in _RANGE_OPERATORS
    ]
    if len(op_positions) == 1:
        pos = op_positions[0]
        operands_raw = (items[:pos], items[pos + 1 :])
        operators = (items[pos],)
    elif len(op_positions) == 2:
        first, second = op_positions
        op1, op2 = items[first], items[second]
        if not (
            (op1.startswith("<") and op2.startswith("<"))
            or (op1.startswith(">") and op2.startswith(">"))
        ):
            return None
        operands_raw = (items[:first], items[first + 1 : second], items[second + 1 :])
        operators = (op1, op2)
    else:
        return None

    operands = []
    for part in operands_raw:
        if not part:
            return None
        if any(isinstance(t, tokenizer.ColonToken) for t in part):
            return None
        if not _is_declaration_value(part, reject_comparison=True):
            return None
        if (
            len(part) == 1
            and isinstance(part[0], tokenizer.IdentToken)
            and part[0].value.startswith("--")
        ):
            operands.append(part[0].value)
        else:
            operands.append(tuple(part))

    text = media._serialize_feature_items(stripped)
    return _StyleRange(tuple(operands), operators, text)


def _parse_style_in_parens(item, depth: int = 0) -> Any:
    if depth > media.MAX_CONDITION_DEPTH:
        return media._TOO_DEEP
    if isinstance(item, parser.SimpleBlock) and item.type == "()":
        feature = _parse_style_feature(item.content)
        if feature is not None:
            return media._Parens(feature)
        sig = media._significant(item.content)
        sub = _parse_style_query(sig, depth)
        if sub is media._TOO_DEEP:
            return media._TOO_DEEP
        if sub is not None:
            return media._Parens(sub)
        return media._GeneralEnclosed(media._normalized_source([item]))
    if isinstance(item, parser.Function):
        return media._GeneralEnclosed(media._normalized_source([item]))
    return None


def _parse_style_query(raw_items, depth: int = 0) -> Any:
    items = media._significant(raw_items)
    if not items:
        return None
    cond = media._parse_condition_with(items, True, _parse_style_in_parens, depth)
    if cond is media._TOO_DEEP:
        return media._TOO_DEEP
    if cond is not None:
        return cond
    return _parse_style_feature(raw_items)


def _parse_size_feature(raw) -> _SizeFeature | None:
    return media._parse_feature_from(
        raw,
        _SIZE_FEATURES,
        _DISCRETE_SIZE_FEATURES,
        feature_cls=_SizeFeature,
        format_function=_format_length_math,
    )


def _parse_container_function(item: parser.Function, depth: int) -> Any:
    name = media._lower(item.name)
    if name == "style":
        if depth > media.MAX_CONDITION_DEPTH:
            return media._TOO_DEEP
        query = _parse_style_query(item.arguments, depth)
        if query is media._TOO_DEEP:
            return media._TOO_DEEP
        if query is not None:
            return _StyleWrapper(query)
        return media._GeneralEnclosed(media._normalized_source([item]))
    if name == "scroll-state":
        return _ScrollStateTerm(media._normalized_source([item]))
    return media._GeneralEnclosed(media._normalized_source([item]))


def _parse_container_in_parens(item, depth: int = 0) -> Any:
    return media._parse_in_parens_with(
        item,
        depth,
        _parse_size_feature,
        _parse_container_function,
    )


def _parse_container_query(items, depth: int = 0) -> Any:
    return media._parse_condition_with(items, True, _parse_container_in_parens, depth)


def _analyze_query(query: Any) -> tuple[int, bool, bool, bool, frozenset[str]]:
    """Iteratively compute ``(req_mask, has_unknown, has_range, uses_parent, custom_names)``."""
    req_mask = 0
    has_unknown = False
    has_range = False
    uses_parent = False
    custom_names: set[str] = set()
    stack = [query]
    while stack:
        node = stack.pop()
        if isinstance(node, _SizeFeature):
            if node.invalid:
                has_unknown = True
            elif node.name == "width":
                req_mask |= REQ_W
            elif node.name == "height":
                req_mask |= REQ_H
            elif node.name == "inline-size":
                req_mask |= REQ_I
            elif node.name in ("block-size", "aspect-ratio", "orientation"):
                req_mask |= REQ_W | REQ_H | REQ_B
        elif isinstance(node, _StyleBoolean):
            custom_names.add(node.name)
        elif isinstance(node, _StylePlain):
            custom_names.add(node.name)
            if (
                len(node.value_tokens) == 1
                and isinstance(node.value_tokens[0], tokenizer.IdentToken)
                and media._lower(node.value_tokens[0].value) in ("inherit", "unset")
            ):
                uses_parent = True
        elif isinstance(node, _StyleRange):
            has_range = True
            for op in node.operands:
                if isinstance(op, str):
                    custom_names.add(op)
        elif isinstance(
            node, (media._GeneralEnclosed, _ScrollStateTerm, _StyleUnsupported)
        ):
            has_unknown = True
        elif isinstance(node, media._Parens):
            stack.append(node.child)
        elif isinstance(node, media._Not):
            stack.append(node.term)
        elif isinstance(node, (media._And, media._Or)):
            stack.extend(node.terms)
        elif isinstance(node, _StyleWrapper):
            stack.append(node.query)
    return req_mask, has_unknown, has_range, uses_parent, frozenset(custom_names)


class ContainerCondition:
    """One ``<container-condition>``: optional name and optional query."""

    __slots__ = (
        "_key",
        "custom_names",
        "has_range",
        "has_unknown",
        "name",
        "query",
        "req_mask",
        "uses_parent",
    )

    def __init__(
        self,
        name: str | None,
        query: Any,
        req_mask: int,
        has_unknown: bool,
        has_range: bool = False,
        uses_parent: bool = False,
        custom_names: frozenset[str] = frozenset(),
    ) -> None:
        self.name = name
        self.query = query
        self.req_mask = req_mask
        self.has_unknown = has_unknown
        self.has_range = has_range
        self.uses_parent = uses_parent
        self.custom_names = custom_names
        self._key: Any = None

    def __str__(self) -> str:
        if self.name is not None and self.query is not None:
            return f"{media._serialize_identifier(self.name)} {self.query}"
        if self.name is not None:
            return media._serialize_identifier(self.name)
        return str(self.query)

    def __repr__(self) -> str:
        return f"ContainerCondition({self!s})"


class ContainerConditionList:
    """Comma-separated ``<container-query-list>``."""

    __slots__ = ("conditions",)

    def __init__(
        self, conditions: list[ContainerCondition] | tuple[ContainerCondition, ...]
    ) -> None:
        self.conditions = tuple(conditions)

    def __len__(self) -> int:
        return len(self.conditions)

    def __iter__(self):
        return iter(self.conditions)

    def __getitem__(self, index):
        return self.conditions[index]

    def __str__(self) -> str:
        return ", ".join(str(condition) for condition in self.conditions)

    def __repr__(self) -> str:
        return f"ContainerConditionList({self!s})"


def _condition_key(cond: ContainerCondition):
    """Hashable structural key for canonicalizing identical conditions."""
    if cond._key is not None:
        return cond._key
    if cond.query is None:
        key = (cond.name, cond.req_mask, cond.has_unknown, None)
        cond._key = key
        return key
    out: list[Any] = []
    work: list[tuple[Any, bool]] = [(cond.query, False)]
    while work:
        node, ready = work.pop()
        if isinstance(node, media._Parens):
            if ready:
                out.append(("()", out.pop()))
            else:
                work.append((node, True))
                work.append((node.child, False))
        elif isinstance(node, media._Not):
            if ready:
                out.append(("not", out.pop()))
            else:
                work.append((node, True))
                work.append((node.term, False))
        elif isinstance(node, (media._And, media._Or)):
            tag = "and" if isinstance(node, media._And) else "or"
            if ready:
                n = len(node.terms)
                children = tuple(out[-n:])
                del out[-n:]
                out.append((tag, children))
            else:
                work.append((node, True))
                for term in reversed(node.terms):
                    work.append((term, False))
        elif isinstance(node, _StyleWrapper):
            if ready:
                out.append(("style", out.pop()))
            else:
                work.append((node, True))
                work.append((node.query, False))
        elif isinstance(node, _SizeFeature):
            out.append(("size", node.text))
        elif isinstance(node, _StyleBoolean):
            out.append(("sbool", node.name))
        elif isinstance(node, _StylePlain):
            out.append(("splain", node.name, node.text))
        elif isinstance(node, _StyleRange):
            out.append(("srange", node.operators, node.text))
        else:
            out.append((type(node).__name__, str(node)))
    key = (cond.name, cond.req_mask, cond.has_unknown, out[-1])
    cond._key = key
    return key


def parse_container_prelude(prelude) -> ContainerConditionList | None:
    """Parse an ``@container`` prelude, returning ``None`` if invalid."""
    items = properties._strip(list(prelude))
    if not items:
        return None
    if isinstance(items[0], tokenizer.CommaToken) or isinstance(
        items[-1], tokenizer.CommaToken
    ):
        return None
    groups = parser.parse_comma_separated_component_values(items)
    if not groups:
        return None
    conditions = []
    for group in groups:
        sig = media._significant(group)
        if not sig:
            return None
        first = sig[0]
        if (
            isinstance(first, tokenizer.IdentToken)
            and media._lower(first.value) != "not"
        ):
            low = media._lower(first.value)
            if low in _CONTAINER_NAME_EXCLUDED:
                return None
            name = first.value
            rest = sig[1:]
            if not rest:
                conditions.append(ContainerCondition(name, None, 0, False))
                continue
        else:
            name = None
            rest = sig
        query = _parse_container_query(rest)
        if query is None or query is media._TOO_DEEP:
            return None
        req_mask, has_unknown, has_range, uses_parent, custom_names = _analyze_query(
            query
        )
        conditions.append(
            ContainerCondition(
                name,
                query,
                req_mask,
                has_unknown,
                has_range,
                uses_parent,
                custom_names,
            )
        )
    return ContainerConditionList(conditions)


def evaluate_query_tree(
    query: Any,
    size_ctx: _SizeEvalContext | None,
    style_ctx: _StyleEvalContext,
) -> bool | None:
    """Evaluate a parsed ``<container-query>`` iteratively (3-valued Kleene)."""
    # Iterative post-order evaluation so deeply nested queries (if ever built)
    # cannot recurse.
    values_stack: list[bool | None] = []
    work: list[tuple[Any, bool]] = [(query, False)]
    while work:
        node, ready = work.pop()
        if isinstance(node, media._Parens):
            work.append((node.child, False))
        elif isinstance(node, media._Not):
            if ready:
                val = values_stack.pop()
                values_stack.append(media._not(val))
            else:
                work.append((node, True))
                work.append((node.term, False))
        elif isinstance(node, media._And):
            if ready:
                count = len(node.terms)
                res: bool | None = True
                for _ in range(count):
                    res = media._and(res, values_stack.pop())
                values_stack.append(res)
            else:
                work.append((node, True))
                for term in node.terms:
                    work.append((term, False))
        elif isinstance(node, media._Or):
            if ready:
                count = len(node.terms)
                res = False
                for _ in range(count):
                    res = media._or(res, values_stack.pop())
                values_stack.append(res)
            else:
                work.append((node, True))
                for term in node.terms:
                    work.append((term, False))
        elif isinstance(node, _SizeFeature):
            values_stack.append(None if size_ctx is None else node.evaluate(size_ctx))
        elif isinstance(node, _StyleWrapper):
            values_stack.append(node.query.evaluate(style_ctx))
        elif isinstance(node, (_StyleBoolean, _StylePlain, _StyleRange)):
            values_stack.append(node.evaluate(style_ctx))
        elif isinstance(
            node, (media._GeneralEnclosed, _ScrollStateTerm, _StyleUnsupported)
        ):
            values_stack.append(None)
        else:
            values_stack.append(None)
    return values_stack[-1]
